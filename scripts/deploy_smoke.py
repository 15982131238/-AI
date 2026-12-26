#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
deploy_smoke.py —— 部署机冒烟脚本（批次 20261210-2100-deploy-smoke · 分支 D · 契约 K8）。

整套服务在部署机启动后，一条命令对统一入口（Nginx 网关）跑完 HTTP 可脚本化的
冒烟清单（计划书 §4.2 中标注「部署机」的项）并留档。检查项编号与计划书 §4.2 逐条
对应；路由期望的唯一真源是 ``deploy/nginx/jty-ai.conf``。

检查项（16 项）：
  S1-1  网关根路径返回工作台页面（HTML）
  S1-2  /platform 返回管理后台页面（HTML，跟随重定向）
  S1-3  /apps/smart-query/ 页面与静态资产全部可达（无 404）
  S1-4  /apps/ops-dashboard/ 页面与静态资产全部可达
  S1-5  /apps/member-admin/ 页面与静态资产全部可达
  S1-6  技能执行类接口 403 且报文含 40301（jty-ai.conf 拦截规则 2 前缀 × 4 类 = 8 探针）
  S1-7  /ext-api/ 前缀剥离转发到扩展服务（/ext-api/healthz → 200 {"status":"ok",…}）
  S1-8  /api/ 转发基座后端（GET 打 POST 路由 /api/v1/user/login，基座应答非网关级错误）
  S1-9  扩展服务端口只绑回环：对本机全部非回环 IPv4 与 <base-url 主机> 的 8090 端口
        发起真实 TCP 连接，必须全部不可达
  S2-1  未登录访问成员接口 → 401 + 中文提示
  S2-2  普通员工访问成员接口 → 403 + 中文提示（需 --token-employee）
  S2-3  普通员工访问问数校验接口 → 403（需 --token-employee）
  S2-4  管理员访问成员接口 → 200（需 --token-admin）
  S2-5  伪造签名令牌 → 401（运行期构造的合成样例令牌，脚本内零硬编码令牌）
  S2-6  问数页未登录可达且为正常 HTML（无 500 / 无堆栈特征），登录提示话术随产物交付
  S4-3  三应用页面资产中文文案抽检（分支 B 交付源码的实际话术）

不在脚本范围（需真实浏览器，见 deploy/README.md 人工验收清单）：S3 按钮逐项点击、
S4-1 控制台 0 Error、S4-2 无横向滚动条。

用法：
  python scripts/deploy_smoke.py --base-url https://<网关地址> [选项]

选项：
  --timeout N          单请求超时秒数（默认 10）
  --token-admin JWT    管理员合成登录态（仅调试用；生产请用环境变量）；缺省读环境变量
                       JTY_SMOKE_TOKEN_ADMIN
  --token-employee JWT 普通员工合成登录态（仅调试用；生产请用环境变量）；缺省读环境变量
                       JTY_SMOKE_TOKEN_EMPLOYEE
  --ext-port N         S1-9 探测的扩展服务端口（默认 8090）
  --insecure           部署机自签证书时跳过 TLS 校验（企业内网证书不需要）
  --json PATH          结果写 JSON 留档（含每项 {name, title, passed, reason} 与总 verdict）

退出码：0 = 全部通过；1 = 任一失败（含缺令牌导致无法执行的项）。

安全纪律（红线 3 / 5 / 7）：
  * 脚本内零硬编码令牌：S2 的登录态一律经命令行参数或环境变量传入；
  * S2-5 的伪造令牌为**运行期构造**的合成样本（三段式 JWT，签名密钥运行期拼接），
    仅用于验证验签拒绝路径，不代表任何真实凭据；
  * 全文无真实内网 IP / 域名 / 密钥字面量（红线 7），示例一律占位符。
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import hmac
import json
import os
import re
import socket
import ssl
import sys
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urljoin, urlparse

EXIT_OK = 0
EXIT_FAIL = 1
#: 单请求超时默认值（部署机内网合理值；--timeout 可覆盖）
DEFAULT_TIMEOUT = 10
#: 扩展服务端口契约（deploy/docker-compose.jty.yml / jty-ai.conf upstream）
EXT_DEFAULT_PORT = 8090
#: 单页面最多抽检的静态资产数（防御异常页面产生海量请求）
MAX_ASSETS_PER_PAGE = 20

#: 令牌环境变量名（部署机经 .env / shell 注入；脚本内零令牌字面量）
ENV_TOKEN_ADMIN = "JTY_SMOKE_TOKEN_ADMIN"
ENV_TOKEN_EMPLOYEE = "JTY_SMOKE_TOKEN_EMPLOYEE"

#: 登录态 cookie 名（§6.1 权威形态：同域 HttpOnly cookie）
ACCESS_TOKEN_COOKIE = "access_token_cookie"

#: S1-6 探针：jty-ai.conf 拦截正则 ^/(workspace/)?api/v1/(linsight/tasks|linsight/skills|
#: mcp/stdio|validate/code) 的 2 前缀 × 4 类执行面 = 8 路径（分支 A 交付版逐字）
SKILL_PROBE_SEGMENTS: tuple[str, ...] = (
    "api/v1/linsight/tasks",
    "api/v1/linsight/skills",
    "api/v1/mcp/stdio",
    "api/v1/validate/code",
)
SKILL_PROBE_PREFIXES: tuple[str, ...] = ("/", "/workspace/")
#: 403 报文判定标记（jty-ai.conf return 403 的响应体逐字含 40301）
SKILL_BLOCK_MARKER = "40301"

#: S2 系列成员接口探针路径（verify-1 打回项修复：**两段结构**）——
#: 路由 = ROUTER_PREFIX ``/v1/admin/members``（routers/admin_members.py 的 ROUTER_PREFIX 常量）
#: + 端点装饰器 ``/members``（``@router.get("/members")``），
#: 经网关 ``/ext-api/`` 剥前缀后即为下值；URL 与输出文案同源本常量，禁止拆散。
MEMBERS_PROBE_PATH = "/ext-api/v1/admin/members/members"

#: S4-3 中文文案抽检：三应用核心话术（依据分支 B 交付源码的实际渲染文案）
ZH_SPOTCHECKS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("/apps/smart-query/", ("领导专属安全问数", "安全校验")),
    ("/apps/ops-dashboard/", ("敏感操作与安全审计记录", "知识空间明细")),
    ("/apps/member-admin/", ("新建成员", "搜索用户名或姓名")),
)

#: S2-6 页面异常特征（「报错堆栈」的 HTTP 可观测形态）
STACK_TRACE_MARKERS: tuple[str, ...] = ("Traceback (most recent call last)",)

_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_SCRIPT_SRC_RE = re.compile(r"<script[^>]+src=[\"']([^\"']+)[\"']", re.I)
_LINK_HREF_RE = re.compile(r"<link[^>]+href=[\"']([^\"']+)[\"']", re.I)
_ASSET_SKIP_PREFIXES = ("data:", "blob:", "mailto:", "javascript:")


@dataclass
class CheckItem:
    """一项冒烟结果（契约 K8：{name, passed, reason}，title 供人读）。"""

    name: str
    title: str
    passed: bool
    reason: str


# ---------------------------------------------------------------------------
# HTTP 与探测原语（仅标准库）
# ---------------------------------------------------------------------------
def _build_opener(insecure: bool) -> urllib.request.OpenerDirector:
    """构造 opener；insecure=True 时跳过证书校验（部署机自签证书场景）。"""
    if not insecure:
        return urllib.request.build_opener()
    context = ssl.create_default_context()
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    return urllib.request.build_opener(urllib.request.HTTPSHandler(context=context))


class SmokeClient:
    """极简 HTTP 客户端：返回 (状态码, 响应文本)；网络层异常收敛为 (0, 错误摘要)。"""

    def __init__(self, timeout: int, insecure: bool = False) -> None:
        self.timeout = timeout
        self.opener = _build_opener(insecure)

    def fetch(
        self,
        url: str,
        *,
        method: str = "GET",
        data: bytes | None = None,
        headers: dict[str, str] | None = None,
    ) -> tuple[int, str]:
        """发起请求；4xx/5xx 读取响应体后按 (状态码, 文本) 返回；连不上返回 (0, 原因)。"""
        request = urllib.request.Request(url, data=data, method=method)
        for key, value in (headers or {}).items():
            request.add_header(key, value)
        try:
            with self.opener.open(request, timeout=self.timeout) as response:
                body = response.read()
                return response.status, body.decode("utf-8", errors="replace")
        except urllib.error.HTTPError as exc:  # 4xx/5xx：先读完响应体再关（防挂起纪律）
            try:
                body = exc.read()
            finally:
                exc.close()
            return exc.code, body.decode("utf-8", errors="replace")
        except (urllib.error.URLError, OSError, ValueError) as exc:
            reason = getattr(exc, "reason", None) or exc
            return 0, f"连接失败：{reason}"


def _nonloopback_ipv4() -> list[str]:
    """枚举本机全部非回环 IPv4（S1-9 探测候选）；枚举不到返回空表。"""
    candidates: set[str] = set()
    try:
        host = socket.gethostname()
        for info in socket.getaddrinfo(host, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254."):
                candidates.add(ip)
    except OSError:
        pass
    return sorted(candidates)


def _tcp_reachable(host: str, port: int, timeout: float) -> tuple[bool, str]:
    """真实 TCP 连接探测：可达返回 (True, "")，不可达返回 (False, 原因)。"""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True, ""
    except OSError as exc:
        return False, str(exc) or exc.__class__.__name__


def _forged_token() -> str:
    """运行期构造三段式合成 JWT（S2-5 伪造签名样本；签名密钥运行期拼接）。"""
    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    payload = b64(
        json.dumps({"user_id": 1, "roles": ["admin"]}, separators=(",", ":")).encode()
    )
    signing_input = f"{header}.{payload}".encode("ascii")
    fake_key = ("deploy-smoke-" + "forged-sample").encode("ascii")  # 运行期拼接的假密钥
    signature = b64(hmac.new(fake_key, signing_input, hashlib.sha256).digest())
    return f"{header}.{payload}.{signature}"


def _cookie_header(token: str) -> dict[str, str]:
    """把登录态以 §6.1 权威形态（同域 cookie）随请求携带。"""
    return {"Cookie": f"{ACCESS_TOKEN_COOKIE}={token}"}


def _extract_asset_urls(page_url: str, html: str) -> list[str]:
    """从 HTML 提取静态资产绝对 URL（script src / link href），保序去重。"""
    urls: list[str] = []
    for match in _SCRIPT_SRC_RE.findall(html) + _LINK_HREF_RE.findall(html):
        candidate = match.strip()
        if not candidate or any(candidate.lower().startswith(p) for p in _ASSET_SKIP_PREFIXES):
            continue
        absolute = urljoin(page_url, candidate)
        if urlparse(absolute).scheme in ("http", "https") and absolute not in urls:
            urls.append(absolute)
        if len(urls) >= MAX_ASSETS_PER_PAGE:
            break
    return urls


def _has_cjk(text: str) -> bool:
    return bool(_CJK_RE.search(text))


# ---------------------------------------------------------------------------
# 检查项实现（每项返回 CheckItem；编号对齐计划书 §4.2）
# ---------------------------------------------------------------------------
def _check_page_html(
    client: SmokeClient, base_url: str, name: str, title: str, path: str
) -> tuple[CheckItem, str]:
    """S1-1 / S1-2 型检查：页面可达且为 HTML；返回 (结果, 页面 HTML) 供后续项复用。"""
    status, body = client.fetch(base_url + path)
    if status != 200:
        return (
            CheckItem(name, title, False, f"GET {path} 期望 200，实际 {status}（{body[:80]}）"),
            "",
        )
    if "<html" not in body.lower():
        return CheckItem(name, title, False, f"GET {path} 返回 200 但不是 HTML 页面"), ""
    return CheckItem(name, title, True, f"GET {path} → 200，HTML 页面正常返回"), body


def _check_app_assets(
    client: SmokeClient, base_url: str, app_path: str
) -> tuple[bool, str, str]:
    """S1-3/4/5 共用：应用页 200 HTML 且其静态资产逐个可达（无 404）。

    :return: (是否通过, 原因, 页面+资产合并文本)。合并文本供 S2-6 / S4-3 的
        话术抽检使用——构建产物（Vite）的界面文案位于 JS 资产而非 HTML 里。
    """
    page_url = base_url + app_path
    status, body = client.fetch(page_url)
    if status != 200:
        return False, f"GET {app_path} 期望 200，实际 {status}", ""
    if "<html" not in body.lower():
        return False, f"GET {app_path} 返回 200 但不是 HTML 页面", ""
    assets = _extract_asset_urls(page_url, body)
    if not assets:
        return False, f"GET {app_path} 200 但未解析到任何静态资产引用（部署产物可能不完整）", ""
    failures: list[str] = []
    texts: list[str] = [body]
    checked = 0
    for asset in assets:
        asset_status, asset_text = client.fetch(asset)
        checked += 1
        if asset_status != 200:
            failures.append(f"{asset} → {asset_status}")
        else:
            texts.append(asset_text)
    if failures:
        return False, f"{app_path} 资产可达性失败：{'；'.join(failures[:5])}", ""
    return True, f"GET {app_path} → 200，{checked} 个静态资产全部可达", "\n".join(texts)


def _check_s1_9(
    candidates: list[str], ext_port: int, timeout: int
) -> CheckItem:
    """S1-9：扩展服务端口只绑回环——对候选地址的端口真实 TCP 连接，必须全部不可达。

    :param candidates: 探测候选（部署形态 = 本机全部非回环 IPv4 + 非回环的
        base-url 主机）；空表 = 无法验证，按失败处理（Fail-Closed，不空转通过）。
    """
    if not candidates:
        return CheckItem(
            "S1-9",
            "扩展服务端口只绑回环",
            False,
            f"未枚举到任何非回环网络接口，端口 {ext_port} 的外部暴露无法验证（Fail-Closed）",
        )
    reachable: list[str] = []
    for host in candidates:
        ok_conn, detail = _tcp_reachable(host, ext_port, min(timeout, 3))
        if ok_conn:
            reachable.append(f"{host}:{ext_port} 可连接（{detail or 'TCP 握手成功'}）")
    return CheckItem(
        "S1-9",
        "扩展服务端口只绑回环",
        not reachable,
        (
            f"对 {len(candidates)} 个非回环地址的 {ext_port} 端口全部不可达（仅回环可连）"
            if not reachable
            else f"端口暴露：{'；'.join(reachable)}"
        ),
    )


def run_checks(
    base_url: str,
    *,
    timeout: int = DEFAULT_TIMEOUT,
    token_admin: str | None = None,
    token_employee: str | None = None,
    ext_port: int = EXT_DEFAULT_PORT,
    insecure: bool = False,
    probe_hosts: list[str] | None = None,
) -> list[CheckItem]:
    """跑完整冒烟清单，返回逐项结果（顺序 = S1-1…S1-9、S2-1…S2-6、S4-3）。"""
    client = SmokeClient(timeout=timeout, insecure=insecure)
    items: list[CheckItem] = []
    #: 各应用「页面 + 静态资产」合并文本（S2-6 / S4-3 话术抽检依据）
    page_texts: dict[str, str] = {}

    # ---- S1 入口与路径衔接 -------------------------------------------------
    item, _root_html = _check_page_html(client, base_url, "S1-1", "网关根路径返回工作台页面", "/")
    items.append(item)

    item, _platform_html = _check_page_html(
        client, base_url, "S1-2", "/platform 返回管理后台页面", "/platform"
    )
    items.append(item)

    for name, app_path, label in (
        ("S1-3", "/apps/smart-query/", "问数页"),
        ("S1-4", "/apps/ops-dashboard/", "看板页"),
        ("S1-5", "/apps/member-admin/", "成员页"),
    ):
        ok, reason, combined = _check_app_assets(client, base_url, app_path)
        items.append(CheckItem(name, f"{label}页面与静态资产可达", ok, reason))
        if ok:
            page_texts[app_path] = combined

    # S1-6：8 个技能执行面探针，全部 403 且报文含 40301
    probe_paths = [
        (prefix.rstrip("/") + "/" + segment) if prefix != "/" else ("/" + segment)
        for prefix in SKILL_PROBE_PREFIXES
        for segment in SKILL_PROBE_SEGMENTS
    ]
    bad_probes: list[str] = []
    for probe in probe_paths:
        status, body = client.fetch(base_url + probe)
        if status != 403 or SKILL_BLOCK_MARKER not in body:
            bad_probes.append(f"{probe} → {status or '连接失败'}")
    items.append(
        CheckItem(
            "S1-6",
            "技能执行类接口 403 且报文含 40301",
            not bad_probes,
            (
                f"{len(probe_paths)} 个探针全部 403(40301)，未被拦截前缀遗漏"
                if not bad_probes
                else f"拦截缺口：{'；'.join(bad_probes)}"
            ),
        )
    )

    # S1-7：/ext-api/ 前缀剥离转发（healthz → 200 {"status":"ok",…}）
    status, body = client.fetch(base_url + "/ext-api/healthz")
    ok = status == 200 and '"status"' in body and '"ok"' in body
    items.append(
        CheckItem(
            "S1-7",
            "/ext-api/ 剥前缀转发扩展服务",
            ok,
            f"GET /ext-api/healthz → {status}（{body[:60]}）" if ok or status else "扩展服务不可达",
        )
    )

    # S1-8：/api/ 转发基座（GET 打 POST 路由 /api/v1/user/login → 基座应答 405，
    # 非 502/503/504 即证明请求到达基座应用而非网关层失败）
    status, body = client.fetch(base_url + "/api/v1/user/login")
    gateway_fault = status in (502, 503, 504)
    blocked = SKILL_BLOCK_MARKER in body
    ok = status != 0 and not gateway_fault and not blocked
    items.append(
        CheckItem(
            "S1-8",
            "/api/ 转发基座后端",
            ok,
            f"GET /api/v1/user/login → {status or '连接失败'}（基座应答，网关转发链路通）"
            if ok
            else f"GET /api/v1/user/login → {status or '连接失败'}（网关级故障或被误拦：{body[:60]}）",
        )
    )

    # S1-9：扩展服务端口只绑回环——对本机全部非回环 IPv4 与 base-url 主机（若非回环）
    candidates = list(probe_hosts) if probe_hosts is not None else _nonloopback_ipv4()
    base_host = urlparse(base_url).hostname or ""
    if base_host and not base_host.startswith("127.") and base_host not in ("localhost",):
        if base_host not in candidates:
            candidates.append(base_host)
    items.append(_check_s1_9(candidates, ext_port, timeout))

    # ---- S2 鉴权与权限 ------------------------------------------------------
    members_url = base_url + MEMBERS_PROBE_PATH

    # S2-1：未登录 → 401 + 中文提示
    status, body = client.fetch(members_url)
    ok = status == 401 and _has_cjk(body)
    items.append(
        CheckItem(
            "S2-1",
            "未登录访问成员接口 401 + 中文提示",
            ok,
            f"GET {MEMBERS_PROBE_PATH}（无令牌）→ {status}（{body[:60]}）",
        )
    )

    # S2-2：普通员工 → 403 + 中文提示
    if not token_employee:
        items.append(
            CheckItem(
                "S2-2", "普通员工访问成员接口 403", False,
                f"未提供 --token-employee（或环境变量 {ENV_TOKEN_EMPLOYEE}），本项无法执行",
            )
        )
    else:
        status, body = client.fetch(members_url, headers=_cookie_header(token_employee))
        ok = status == 403 and _has_cjk(body)
        items.append(
            CheckItem(
                "S2-2", "普通员工访问成员接口 403", ok,
                f"GET {MEMBERS_PROBE_PATH}（员工令牌）→ {status}（{body[:60]}）",
            )
        )

    # S2-3：普通员工访问问数校验接口 → 403（鉴权依赖先于请求体解析，空体即可触发 403）
    if not token_employee:
        items.append(
            CheckItem(
                "S2-3", "普通员工访问问数校验接口 403", False,
                f"未提供 --token-employee（或环境变量 {ENV_TOKEN_EMPLOYEE}），本项无法执行",
            )
        )
    else:
        status, body = client.fetch(
            base_url + "/ext-api/v1/smart-query/validate",
            method="POST",
            data=b"{}",
            headers={"Content-Type": "application/json", **_cookie_header(token_employee)},
        )
        ok = status == 403
        items.append(
            CheckItem(
                "S2-3", "普通员工访问问数校验接口 403", ok,
                f"POST /ext-api/v1/smart-query/validate（员工令牌）→ {status}（{body[:60]}）",
            )
        )

    # S2-4：管理员 → 200
    if not token_admin:
        items.append(
            CheckItem(
                "S2-4", "管理员访问成员接口 200", False,
                f"未提供 --token-admin（或环境变量 {ENV_TOKEN_ADMIN}），本项无法执行",
            )
        )
    else:
        status, body = client.fetch(members_url, headers=_cookie_header(token_admin))
        ok = status == 200 and '"total"' in body
        items.append(
            CheckItem(
                "S2-4", "管理员访问成员接口 200", ok,
                f"GET {MEMBERS_PROBE_PATH}（管理员令牌）→ {status}（{body[:60]}）",
            )
        )

    # S2-5：伪造签名令牌 → 401
    status, body = client.fetch(members_url, headers=_cookie_header(_forged_token()))
    ok = status == 401
    items.append(
        CheckItem(
            "S2-5", "伪造签名令牌 401", ok,
            f"GET {MEMBERS_PROBE_PATH}（伪造签名样本）→ {status}（{body[:60]}）",
        )
    )

    # S2-6：问数页未登录可达且为正常 HTML（无 500 / 无堆栈特征），话术随产物交付
    sq_text = page_texts.get("/apps/smart-query/", "")
    if not sq_text:
        items.append(
            CheckItem(
                "S2-6", "问数页未登录可达且含登录提示话术", False,
                "GET /apps/smart-query/ 未得到正常页面与资产（先修 S1-3）",
            )
        )
    else:
        markers = [m for m in STACK_TRACE_MARKERS if m in sq_text]
        hint_ok = "安全问数" in sq_text
        ok = not markers and hint_ok
        items.append(
            CheckItem(
                "S2-6", "问数页未登录可达且含登录提示话术", ok,
                (
                    "页面与资产可达，无堆栈特征，登录提示话术随产物交付"
                    if ok
                    else f"堆栈特征：{markers}；话术缺失：{not hint_ok}"
                ),
            )
        )

    # ---- S4-3 中文文案抽检 --------------------------------------------------
    missing: list[str] = []
    for app_path, phrases in ZH_SPOTCHECKS:
        body = page_texts.get(app_path, "")
        if not body:
            missing.append(f"{app_path} 页面或资产不可达（先修 S1-3~S1-5）")
            continue
        for phrase in phrases:
            if phrase not in body:
                missing.append(f"{app_path} 缺话术「{phrase}」")
    items.append(
        CheckItem(
            "S4-3",
            "三应用页面中文文案抽检",
            not missing,
            "全部核心话术在页面资产中命中" if not missing else "；".join(missing),
        )
    )

    return items


# ---------------------------------------------------------------------------
# CLI（契约 K8：任一失败退出 1，全部通过退出 0；--json 留档）
# ---------------------------------------------------------------------------
def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deploy_smoke.py",
        description="部署机冒烟脚本（契约 K8）：对统一入口跑完 HTTP 可脚本化冒烟清单。",
    )
    parser.add_argument("--base-url", required=True, metavar="URL", help="网关入口地址（如 https://<网关地址>）")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, metavar="N", help=f"单请求超时秒数（默认 {DEFAULT_TIMEOUT}）")
    parser.add_argument("--token-admin", default=None, metavar="JWT", help=f"管理员合成登录态（仅调试用；生产请用环境变量）；缺省读环境变量 {ENV_TOKEN_ADMIN}")
    parser.add_argument("--token-employee", default=None, metavar="JWT", help=f"普通员工合成登录态（仅调试用；生产请用环境变量）；缺省读环境变量 {ENV_TOKEN_EMPLOYEE}")
    parser.add_argument("--ext-port", type=int, default=EXT_DEFAULT_PORT, metavar="N", help=f"S1-9 探测的扩展服务端口（默认 {EXT_DEFAULT_PORT}）")
    parser.add_argument("--insecure", action="store_true", help="部署机自签证书时跳过 TLS 校验")
    parser.add_argument("--json", dest="json_path", default=None, metavar="PATH", help="结果写 JSON 留档")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    base_url = args.base_url.rstrip("/")
    token_admin = args.token_admin or os.environ.get(ENV_TOKEN_ADMIN)
    token_employee = args.token_employee or os.environ.get(ENV_TOKEN_EMPLOYEE)

    items = run_checks(
        base_url,
        timeout=args.timeout,
        token_admin=token_admin,
        token_employee=token_employee,
        ext_port=args.ext_port,
        insecure=args.insecure,
    )
    verdict = "PASS" if all(item.passed for item in items) else "FAIL"

    width = max(len(item.name) for item in items)
    for item in items:
        mark = "通过" if item.passed else "失败"
        print(f"[{mark}] {item.name:<{width}}  {item.title} —— {item.reason}")
    print(f"冒烟结论：{verdict}（{sum(1 for i in items if i.passed)}/{len(items)} 项通过）")

    if args.json_path:
        report = {
            "base_url": base_url,
            "started_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "items": [asdict(item) for item in items],
            "verdict": verdict,
        }
        with open(args.json_path, "w", encoding="utf-8") as handle:
            json.dump(report, handle, ensure_ascii=False, indent=2)
            handle.write("\n")
        print(f"结果已留档：{args.json_path}")

    return EXIT_OK if verdict == "PASS" else EXIT_FAIL


if __name__ == "__main__":
    sys.exit(main())
