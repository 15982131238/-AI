#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/smoke_ext_api.py —— 扩展服务对外接口冒烟（批次 20261210-2100-deploy-smoke · 分支 C）。

对一个**正在运行**的扩展服务逐个检查全部对外接口。每个检查项输出「通过 / 失败」及
原因；任一项失败即退出码非 0；服务连不上时**以非 0 退出并说明原因**，绝不空转通过。

覆盖面：

- 健康检查（三个探针）；
- 未登录访问各受保护接口 → 401；
- 普通员工身份访问管理员 / 领导专属接口 → 403；
- 管理员身份访问成员列表、元数据 → 200 且形态合约；
- 非法令牌（伪造签名 / 篡改声明）→ 401；
- 问数校验：合法语句通过、违规语句拦截；
- 成员新建、修改、启停、重置密码、导入预检、导入确认各调用一次并检查结果；
- 知识库按页路由与分块（无鉴权的确定性接口）。

**不触达**模型代理两端点（``/v1/chat/completions``、``/v1/responses``）：它们会真实
转发上游，本批红线 8「不新增模型调用」。冒烟会检查这两个端点**确实存在于路由表**
（经 ``/openapi.json``），但不发请求。

登录态与密钥（红线 7）：

- 冒烟自己签发登录令牌，验签密钥取自环境变量 ``JTY_SMOKE_JWT_SECRET``。该密钥的来源
  与用法：

  - **来源**：由一键启动脚本 ``scripts/run_local_smoke.py`` 在**运行期**用 ``secrets``
    生成（恰 64 位）。同一个值既写进扩展服务进程的 ``BISHENG_JWT_SECRET``，也作为本
    脚本的 ``JTY_SMOKE_JWT_SECRET``——两边必须相同，冒烟签发的令牌才能被服务验签；
  - **用法**：只经**环境变量**传给本脚本，不进命令行参数（命令行会出现在进程列表里）；
    缺失或长度不是 64 位时本脚本以退出码 2 结束，且不回显密钥；
  - **不在任何地方写死**：仓库里没有它的字面值，本脚本**不生成、不打印、不保存**密钥。
    手动运行时请在运行期自行生成，不要把值写进命令历史或文件；
- 冒烟不依赖成员后端的任何预置数据：写操作的目标成员由冒烟自己新建。

用法（推荐用一键脚本：它生成运行期密钥，并同时交给扩展服务与本脚本）::

    python scripts/run_local_smoke.py --check

手动运行（扩展服务已在运行；``<64 位密钥>`` 须与该服务的 ``BISHENG_JWT_SECRET`` 相同）::

    JTY_SMOKE_JWT_SECRET=<64 位密钥> python scripts/smoke_ext_api.py --ext http://127.0.0.1:8090
    JTY_SMOKE_JWT_SECRET=<64 位密钥> python scripts/smoke_ext_api.py --ext http://127.0.0.1:8090 --timeout 5

对端异常时的处理（一律记为「检查失败」，输出是哪一项、什么原因，以非 0 退出，
**不输出未处理的回溯**）：

- 连不上（连接被拒、超时、连接被重置），或**返回畸形响应**（状态行非法、
  ``Content-Length`` 与实际不符、分块损坏等传输层异常）：该组检查记为失败并中止该组；
  连健康探针都拿不到时以退出码 2 结束，不执行任何检查项；
- 响应体不是合法 JSON：同样记为该组检查失败并说明原因。

退出码：``0`` 全部通过；``1`` 有检查项失败；``2`` 服务连不上 / 验签密钥缺失或不合法 /
用法错误。
"""

from __future__ import annotations

import argparse
import hashlib
import http.client
import json
import os
import re
import secrets
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import jwt

#: 存放验签密钥的环境变量名（本脚本只读不写；密钥由启动方运行期生成）
ENV_NAME_SMOKE_JWT_SECRET = "JTY_SMOKE_JWT_SECRET"
#: 验签密钥长度（红线 7 逐字：64 位）
REQUIRED_SECRET_LENGTH = 64
#: 令牌算法（与 core/auth.py 缺省一致）
JWT_ALG = "HS256"
#: 与基座同域的登录态 Cookie 名（core/auth.py 的 ``ACCESS_TOKEN_COOKIE`` 常量）
ACCESS_TOKEN_COOKIE = "access_token_cookie"

#: 每次请求超时秒数（经验阈值；调参入口即 ``--timeout`` 参数与本常量，回退路径为改回 5.0）
DEFAULT_TIMEOUT_SECONDS = 5.0
#: 连通性探测次数与间隔（经验阈值；回退路径为改回 20 次 × 0.25 秒）
CONNECT_ATTEMPTS = 20
CONNECT_INTERVAL_SECONDS = 0.25

#: 冒烟身份（全部为合成身份；``employee`` 不在任何路由的允许角色内）
ADMIN_PAYLOAD = {
    "user_id": 9901,
    "user_name": "合成冒烟管理员",
    "tenant_id": 1,
    "roles": ["admin"],
    "dept_ids": [6],
}
LEADER_PAYLOAD = {
    "user_id": 9902,
    "user_name": "合成冒烟院领导",
    "tenant_id": 1,
    "roles": ["leader_academy"],
    "dept_ids": [1],
}
EMPLOYEE_PAYLOAD = {
    "user_id": 9903,
    "user_name": "合成冒烟普通员工",
    "tenant_id": 1,
    "roles": ["employee"],
    "dept_ids": [2],
}

#: 问数样本（与既有单测同口径，见 tests/test_smart_query_api.py）
SQL_LEGAL = "SELECT dept_id, COUNT(*) AS cnt FROM v_jty_contract_summary GROUP BY dept_id"
SQL_ILLEGAL = "SELECT * FROM mysql.user"
SQL_ILLEGAL_CODES = {"E_SELECT_STAR", "E_UNAUTHORIZED_TABLE"}

#: 审计只读视图白名单（宪法红线 6 逐字 4 个）
AUDIT_VIEWS = (
    "v_jty_daily_chat_metrics",
    "v_jty_dept_token_usage",
    "v_jty_kb_asset_summary",
    "v_jty_audit_events",
)

#: 成员接口 9 个端点（契约 K2；未登录 / 员工身份的 401 / 403 检查对象）
MEMBER_PROTECTED: tuple[tuple[str, str], ...] = (
    ("GET", "/v1/admin/members/members"),
    ("GET", "/v1/admin/members/members/meta"),
    ("GET", "/v1/admin/members/members/import-template"),
    ("POST", "/v1/admin/members/members"),
    ("POST", "/v1/admin/members/members/import-preview"),
    ("POST", "/v1/admin/members/members/import"),
    ("PATCH", "/v1/admin/members/members/1"),
    ("POST", "/v1/admin/members/members/1/status"),
    ("POST", "/v1/admin/members/members/1/reset-password"),
)
#: 问数与审计的受保护端点
QUERY_PROTECTED: tuple[tuple[str, str], ...] = (
    ("POST", "/v1/smart-query/validate"),
    ("POST", "/v1/smart-query/ask"),
    ("GET", "/v1/audit/views/v_jty_audit_events"),
)

#: 鉴权探测时随请求带上的**形态合法**的请求体（键 = ``"方法 路径"``）。
#:
#: 成员写端点**必须带**：它们把鉴权依赖（``AdminIdentity``）与请求体依赖
#: （``JSONObjectBody`` / ``MultipartForm``）**并列**声明（符号名定位：
#: ``admin_members.py`` 的 ``_json_object_body``/``JSONObjectBody`` 与
#: ``_multipart_form``/``MultipartForm``，即各写端点签名中的请求体依赖用点），
#: 不带请求体时请求体依赖先抛 422，得到的就不是鉴权结论。带上合法
#: 请求体后，请求体依赖通过（服务端把请求体读走），响应才由鉴权决定。这一口径与既有
#: 单测 ``tests/test_admin_members_api.py`` 的 401/403 用例一致。
#:
#: 问数路由两端点（``validate`` / ``ask``）**刻意不带**：该路由的鉴权依赖先于请求体解析
#: （符号名定位：``smart_query.py`` 的 ``validate_sql`` / ``ask`` 端点函数），
#: 未登录 / 无权限时服务端在读请求体**之前**就应答并关闭
#: 连接。此时若客户端仍发送请求体，会与服务端关闭连接发生时序竞争，Windows 上表现为
#: ``ConnectionAbortedError``（实测 200 次中 28~34 次；不带请求体则 200 次全部正常，
#: 见 ``_branch_products/gate/G1_early_response_evidence.log``）。
_AUTH_PROBE_BODY_CREATE = {
    "username": "smoke_auth_probe_never_created",
    "display_name": "合成鉴权探针",
    "dept_id": 2,
    "role": "member",
}
#: 鉴权探测用请求体：``("json", 对象)`` 或 ``("multipart", (文件名, 类型, 内容))``
AUTH_PROBE_BODIES: dict[str, tuple[str, Any]] = {
    "POST /v1/admin/members/members": ("json", _AUTH_PROBE_BODY_CREATE),
    "POST /v1/admin/members/members/import": ("json", {"confirm_token": "x" * 32}),
    "POST /v1/admin/members/members/import-preview": ("multipart", ("synthetic.csv", "text/csv", b"probe")),
    "PATCH /v1/admin/members/members/1": ("json", {"display_name": "合成鉴权探针"}),
    "POST /v1/admin/members/members/1/status": ("json", {"status": "disabled"}),
}


def _auth_probe_kwargs(method: str, path: str) -> dict[str, Any]:
    """按端点取鉴权探测用的请求体参数。"""
    spec = AUTH_PROBE_BODIES.get(f"{method} {path}")
    if spec is None:
        return {}
    kind, value = spec
    return {"json_body": value} if kind == "json" else {"multipart": value}


def build_import_csv(stamp: str) -> bytes:
    """导入预检用的合成 CSV（UTF-8 BOM；用户名带 ``stamp`` 后缀，保证冒烟可重复跑）。"""
    return (
        "用户名,姓名,部门,角色,邮箱,手机号\r\n"
        f"smoke_import_alpha_{stamp},合成导入甲,路线一所,普通成员,,\r\n"
        f"smoke_import_beta_{stamp},合成导入乙,桥隧所,只读成员,,\r\n"
    ).encode("utf-8-sig")

#: 导入模板表头（契约 K2 逐字）
TEMPLATE_HEADER = "用户名,姓名,部门,角色,邮箱,手机号"

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_UNREACHABLE = 2


# ---------------------------------------------------------------------------
# 结果与输出
# ---------------------------------------------------------------------------
@dataclass
class Check:
    """一个检查项的结果。"""

    name: str
    ok: bool
    detail: str = ""


@dataclass
class Report:
    """全部检查项的汇总。"""

    checks: list[Check] = field(default_factory=list)

    def add(self, name: str, ok: bool, detail: str = "") -> bool:
        self.checks.append(Check(name=name, ok=ok, detail=detail))
        print(
            f"[{'通过' if ok else '失败'}] {name}" + (f" —— {detail}" if detail and not ok else ""),
            flush=True,
        )
        return ok

    @property
    def failed(self) -> list[Check]:
        return [item for item in self.checks if not item.ok]

    def section(self, title: str, fn: Any, *args: Any) -> bool:
        """执行一组检查项；该组中途拿不到可判定的响应时记为**失败**并继续下一组。

        「拿不到可判定的响应」有两种：连不上服务或对端返回畸形响应（:class:`Unreachable`），
        以及响应体无法解析（:class:`MalformedResponse`）。两者都记为该组失败并写明原因，
        不输出未处理的回溯。不吞掉其它异常（真实缺陷照常抛出，便于定位）。
        """
        print(f"—— {title} ——", flush=True)
        try:
            return bool(fn(*args))
        except Unreachable as exc:
            prefix = "对端响应异常：" if exc.malformed else "服务连不上："
            self.add(f"{title}（整组）", False, prefix + str(exc))
            return False
        except MalformedResponse as exc:
            self.add(f"{title}（整组）", False, f"对端返回了无法解析的响应：{exc}")
            return False


# ---------------------------------------------------------------------------
# HTTP 与令牌
# ---------------------------------------------------------------------------
class MalformedResponse(ValueError):
    """响应体不是合法的 JSON / UTF-8，无法按约定解析。

    继承 ``ValueError``：既有「解析失败按该项不通过处理」的写法（``except ValueError``）
    不必改动；没有兜底的调用点由 ``Report.section`` 统一记为该组失败。
    """


@dataclass
class Response:
    status: int
    body: bytes
    headers: dict[str, str]

    def json(self) -> Any:
        """把响应体解析成 JSON；不是合法 JSON / UTF-8 时抛 :class:`MalformedResponse`。"""
        try:
            return json.loads(self.body.decode("utf-8"))
        except ValueError as exc:
            raise MalformedResponse(f"{type(exc).__name__}：响应体不是合法的 JSON / UTF-8") from None


class Unreachable(Exception):
    """拿不到可判定的响应：连不上服务（连接被拒 / 超时 / 连接被重置），或对端返回的
    响应在传输层就是坏的（状态行非法、长度不符、分块损坏等）。

    ``malformed`` 为真表示后一种情形，输出时用「对端响应异常」而不是「服务连不上」。
    """

    def __init__(self, message: str, *, malformed: bool = False) -> None:
        super().__init__(message)
        self.malformed = malformed


def request(
    base: str,
    method: str,
    path: str,
    *,
    token: str | None = None,
    json_body: Any = None,
    multipart: tuple[str, str, bytes] | None = None,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    use_bearer: bool = False,
) -> Response:
    """发一次请求；连接层失败与传输层的畸形响应都抛 :class:`Unreachable`，HTTP 错误码原样返回。

    「畸形响应」指状态行非法、``Content-Length`` 与实际长度不符、分块损坏等
    ``http.client.HTTPException``：连接是通的，但拿不到一份完整、可判定的响应。
    目标地址只允许 ``http`` / ``https``：``--ext`` 来自命令行，``urlopen`` 对 ``file:`` 等
    协议同样会打开，故在此处对最终 URL 做协议白名单（不合规抛 :class:`Unreachable`）。
    """
    url = base.rstrip("/") + path
    scheme = urlsplit(url).scheme
    if scheme not in ("http", "https"):
        raise Unreachable(f"目标地址只允许 http / https，实际协议 {scheme!r}")
    headers = {"Accept": "application/json"}
    data = None
    if json_body is not None:
        data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if multipart is not None:
        # boundary 只用 token 字符（RFC 2046：不得含空格等需引号的字符）
        boundary = "----jtySmokeBoundary" + secrets.token_hex(8)
        filename, content_type, content = multipart
        data = (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
            f"Content-Type: {content_type}\r\n\r\n"
        ).encode("utf-8") + content + f"\r\n--{boundary}--\r\n".encode("utf-8")
        headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
    if token is not None:
        if use_bearer:
            headers["Authorization"] = f"Bearer {token}"
        else:
            headers["Cookie"] = f"{ACCESS_TOKEN_COOKIE}={token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as raw:  # nosec B310 - 协议白名单已在本函数开头校验（仅 http/https，其余抛 Unreachable），file:/ftp: 等协议不可达
            return Response(raw.status, raw.read(), dict(raw.headers.items()))
    except urllib.error.HTTPError as exc:
        # 错误码响应原样返回。它的响应体即使读不完整也不影响「按状态码判定」：读失败按空体处理
        try:
            error_body = exc.read()
        except (OSError, http.client.HTTPException):
            error_body = b""
        return Response(exc.code, error_body, dict(exc.headers.items()))
    except (urllib.error.URLError, OSError) as exc:
        raise Unreachable(f"{method} {path} 连接失败：{type(exc).__name__}") from None
    except http.client.HTTPException as exc:
        # 传输层的另一类失败：连接是通的，但对端返回的响应本身是坏的（``IncompleteRead``
        # 长度不符、``BadStatusLine`` 状态行非法、``LineTooLong`` 等）。它们不是 ``OSError``
        # 的子类，不在这里接住就会以未处理的回溯终止整个冒烟
        raise Unreachable(
            f"{method} {path} 对端返回了畸形的响应（{type(exc).__name__}）", malformed=True
        ) from None


def load_secret(environ: dict[str, str] | None = None) -> str:
    """从环境变量读取验签密钥；缺失或长度非 64 位即报错退出（不回显密钥）。"""
    source = os.environ if environ is None else environ
    secret = source.get(ENV_NAME_SMOKE_JWT_SECRET) or ""
    if not secret:
        raise SystemExit(
            f"缺少环境变量 {ENV_NAME_SMOKE_JWT_SECRET}（冒烟用的验签密钥，须由启动方在运行期生成，"
            "且与扩展服务的 BISHENG_JWT_SECRET 相同）"
        )
    if len(secret) != REQUIRED_SECRET_LENGTH:
        raise SystemExit(
            f"环境变量 {ENV_NAME_SMOKE_JWT_SECRET} 长度必须为 {REQUIRED_SECRET_LENGTH} 位"
        )
    return secret


def issue_token(payload: dict[str, Any], secret: str) -> str:
    """用给定密钥签发一枚登录令牌。"""
    return jwt.encode(payload, secret, algorithm=JWT_ALG)


def _sha256_prefix(text: str) -> str:
    """稳定短摘要：让每次冒烟新建的成员用户名互不冲突（可重复跑）。"""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:10]


# ---------------------------------------------------------------------------
# 检查项
# ---------------------------------------------------------------------------
def check_health(base: str, report: Report) -> bool:
    """健康检查：三个探针 + 路由表里存在模型代理端点（不发请求，红线 8）。"""
    ok = True
    response = request(base, "GET", "/healthz")
    ok &= report.add(
        "健康检查 GET /healthz",
        response.status == 200 and response.json().get("status") == "ok",
        f"HTTP {response.status}，响应 {response.body[:200]!r}",
    )
    response = request(base, "GET", "/api/v1/kb/pdf/healthz")
    ok &= report.add(
        "健康检查 GET /api/v1/kb/pdf/healthz",
        response.status == 200 and response.json().get("status") == "ok",
        f"HTTP {response.status}",
    )
    response = request(base, "GET", "/api/v1/kb/sse/healthz")
    ok &= report.add(
        "健康检查 GET /api/v1/kb/sse/healthz",
        response.status == 200 and response.json().get("status") == "ok",
        f"HTTP {response.status}",
    )
    response = request(base, "GET", "/openapi.json")
    try:
        paths = response.json().get("paths", {})
    except ValueError:
        paths = {}
    ok &= report.add(
        "路由表含模型代理端点（仅核对存在，不发请求；红线 8）",
        response.status == 200 and {"/v1/chat/completions", "/v1/responses"} <= set(paths),
        f"HTTP {response.status}，路径数 {len(paths)}",
    )
    return ok


def check_unauthenticated(base: str, report: Report, timeout: float) -> bool:
    """未登录访问各受保护接口 → 401（带形态合法的请求体，见 :data:`AUTH_PROBE_BODIES`）。"""
    ok = True
    for method, path in MEMBER_PROTECTED + QUERY_PROTECTED:
        response = request(base, method, path, timeout=timeout, **_auth_probe_kwargs(method, path))
        ok &= report.add(
            f"未登录 {method} {path} → 401",
            response.status == 401,
            f"实际 HTTP {response.status}，响应 {response.body[:200]!r}",
        )
    return ok


def check_forbidden(base: str, report: Report, employee: str) -> bool:
    """普通员工身份访问管理员 / 领导专属接口 → 403。"""
    ok = True
    for method, path in MEMBER_PROTECTED + QUERY_PROTECTED:
        response = request(
            base, method, path, token=employee, **_auth_probe_kwargs(method, path)
        )
        ok &= report.add(
            f"普通员工 {method} {path} → 403",
            response.status == 403,
            f"实际 HTTP {response.status}，响应 {response.body[:200]!r}",
        )
    return ok


def check_invalid_tokens(base: str, report: Report, secret: str) -> bool:
    """非法令牌 → 401：伪造签名、篡改声明、乱串。"""
    ok = True
    forged = jwt.encode(ADMIN_PAYLOAD, secrets.token_hex(32), algorithm=JWT_ALG)
    response = request(base, "GET", "/v1/admin/members/members", token=forged)
    ok &= report.add("伪造签名的令牌 → 401", response.status == 401, f"实际 HTTP {response.status}")
    tampered = issue_token(ADMIN_PAYLOAD, secret)[:-3] + ("aaa" if issue_token(ADMIN_PAYLOAD, secret)[-3:] != "aaa" else "bbb")
    response = request(base, "GET", "/v1/admin/members/members", token=tampered)
    ok &= report.add("篡改签名段的令牌 → 401", response.status == 401, f"实际 HTTP {response.status}")
    response = request(base, "GET", "/v1/admin/members/members", token="not-a-token")
    ok &= report.add("乱串令牌 → 401", response.status == 401, f"实际 HTTP {response.status}")
    return ok


def check_admin_read(base: str, report: Report, admin: str) -> bool:
    """管理员身份访问成员列表与元数据 → 200 且形态合约。"""
    ok = True
    response = request(base, "GET", "/v1/admin/members/members?page=1&page_size=50", token=admin)
    body: Any = None
    try:
        body = response.json()
    except ValueError:
        body = None
    items = body.get("items") if isinstance(body, dict) else None
    ok &= report.add(
        "管理员 GET 成员列表 → 200",
        response.status == 200 and isinstance(body, dict)
        and {"total", "page", "page_size", "items"} <= set(body),
        f"实际 HTTP {response.status}，响应 {response.body[:300]!r}",
    )
    if not isinstance(items, list) or not items:
        ok &= report.add(
            "成员列表只出脱敏手机号（无原始号码键）",
            False,
            "成员列表为空或未取到，无法核对脱敏形态",
        )
    else:
        no_raw_key = all("phone" not in item for item in items)
        masked_values = [item.get("phone_masked") for item in items]
        masked_shape = all(
            value is None or re.fullmatch(r"1\d{2}\*{4}\d{4}", str(value))
            for value in masked_values
        )
        has_masked = any(value is not None for value in masked_values)
        ok &= report.add(
            "成员列表只出脱敏手机号（无原始号码键）",
            no_raw_key and masked_shape and has_masked,
            f"含原始 phone 键={not no_raw_key}，脱敏形态合规={masked_shape}，存在脱敏号码={has_masked}",
        )
        ok &= report.add(
            "成员列表响应体不含 11 位手机号明文",
            re.search(r"1[0-9]{10}", response.body.decode("utf-8", "replace")) is None,
            "响应体里出现了 11 位数字串（疑似手机号明文）",
        )
    response = request(base, "GET", "/v1/admin/members/members/meta", token=admin)
    try:
        meta = response.json()
    except ValueError:
        meta = None
    ok &= report.add(
        "管理员 GET 成员元数据 → 200",
        response.status == 200 and isinstance(meta, dict)
        and {"roles", "departments", "statuses"} <= set(meta)
        and all(isinstance(meta[key], list) for key in ("roles", "departments", "statuses")),
        f"实际 HTTP {response.status}",
    )
    response = request(base, "GET", "/v1/admin/members/members/import-template", token=admin)
    ok &= report.add(
        "管理员 GET 导入模板 → 200 且表头合约",
        response.status == 200
        and response.body.startswith(b"\xef\xbb\xbf")
        # 解码用 replace：模板不是合法 UTF-8 时应得到「表头不符」的检查失败，而不是解码异常
        and TEMPLATE_HEADER in response.body.decode("utf-8-sig", errors="replace"),
        f"实际 HTTP {response.status}",
    )
    return ok


def check_query(base: str, report: Report, admin: str, leader: str) -> bool:
    """问数校验：合法通过 / 违规拦截；``ask`` 预留端点恒 501；审计视图可读。"""
    ok = True
    response = request(base, "POST", "/v1/smart-query/validate", token=leader, json_body={"sql": SQL_LEGAL})
    try:
        data = response.json()
    except ValueError:
        data = None
    ok &= report.add(
        "问数校验：合法语句通过",
        response.status == 200 and isinstance(data, dict)
        and data.get("ok") is True and data.get("violations") == []
        and isinstance(data.get("safe_sql"), str),
        f"实际 HTTP {response.status}，响应 {response.body[:300]!r}",
    )
    response = request(base, "POST", "/v1/smart-query/validate", token=leader, json_body={"sql": SQL_ILLEGAL})
    try:
        data = response.json()
    except ValueError:
        data = None
    codes = {str(item).split(":", 1)[0] for item in (data or {}).get("violations", [])} if isinstance(data, dict) else set()
    ok &= report.add(
        "问数校验：违规语句拦截",
        response.status == 200 and isinstance(data, dict)
        and data.get("ok") is False and data.get("safe_sql") is None
        and SQL_ILLEGAL_CODES <= codes,
        f"实际 HTTP {response.status}，违规码 {sorted(codes)}",
    )
    # 不带请求体：问数路由的鉴权先于请求体解析，该端点恒 501，服务端在读请求体之前就应答并
    # 关闭连接；带请求体会与之发生时序竞争（实测 200 次中 34 次连接中止，不带则 0 次）
    response = request(base, "POST", "/v1/smart-query/ask", token=leader)
    ok &= report.add(
        "问数 ask 预留端点 → 501（未接模型）",
        response.status == 501,
        f"实际 HTTP {response.status}",
    )
    response = request(base, "GET", "/v1/audit/views/v_jty_audit_events", token=leader)
    try:
        view = response.json()
    except ValueError:
        view = None
    ok &= report.add(
        "审计只读视图 → 200 且形态合约",
        response.status == 200 and isinstance(view, dict)
        and {"columns", "rows", "truncated"} <= set(view),
        f"实际 HTTP {response.status}",
    )
    response = request(base, "GET", "/v1/audit/views/not_a_view", token=leader)
    ok &= report.add(
        "审计视图白名单外 → 404",
        response.status == 404,
        f"实际 HTTP {response.status}",
    )
    return ok


def check_kb(base: str, report: Report) -> bool:
    """知识库按页路由与分块（确定性接口，无鉴权）。"""
    ok = True
    response = request(
        base, "GET", "/api/v1/kb/pdf/pages",
        json_body={
            "pages": [
                {"page_index": 0, "char_count": 1200, "text_layer_ratio": 0.9, "width": 1000, "height": 1400},
                {"page_index": 1, "char_count": 0, "text_layer_ratio": 0.0, "width": 1000, "height": 1400},
            ]
        },
    )
    try:
        routes = response.json()
    except ValueError:
        routes = None
    ok &= report.add(
        "按页路由 GET /api/v1/kb/pdf/pages",
        response.status == 200 and isinstance(routes, dict)
        and {"DIGITAL", "LAYOUT", "SCANNED"} <= set(routes)
        and 1 in routes.get("SCANNED", []),
        f"实际 HTTP {response.status}，响应 {response.body[:200]!r}",
    )
    response = request(
        base, "POST", "/api/v1/kb/pdf/chunk",
        json_body={"text": "合成页文本。", "blocks": []},
    )
    ok &= report.add(
        "结构保护分块 POST /api/v1/kb/pdf/chunk",
        response.status == 200 and response.json().get("count", 0) >= 1,
        f"实际 HTTP {response.status}",
    )
    return ok


def check_members_write(base: str, report: Report, admin: str) -> bool:
    """成员写操作全链路：新建 → 修改 → 启停 → 重置密码 → 导入预检 → 导入确认。"""
    ok = True
    stamp = _sha256_prefix(f"{time.time_ns()}:{secrets.token_hex(4)}")
    username = f"smoke_{stamp}"
    response = request(
        base, "POST", "/v1/admin/members/members", token=admin,
        json_body={
            "username": username,
            "display_name": "合成冒烟成员",
            "dept_id": 2,
            "role": "member",
            "email": None,
            "phone": None,
        },
    )
    try:
        created = response.json()
    except ValueError:
        created = None
    ok &= report.add(
        "成员新建 → 200 且返回 id / username / initial_password",
        response.status == 200 and isinstance(created, dict)
        and {"id", "username", "initial_password"} <= set(created)
        and created["username"] == username and len(created["initial_password"]) >= 8,
        f"实际 HTTP {response.status}，响应键 {sorted(created) if isinstance(created, dict) else created}",
    )
    if not (isinstance(created, dict) and isinstance(created.get("id"), int)):
        report.add("成员后续写操作（依赖新建成功）", False, "新建失败，后续写操作无法进行")
        return False
    member_id = created["id"]
    path = f"/v1/admin/members/members/{member_id}"

    response = request(base, "PATCH", path, token=admin, json_body={"display_name": "合成冒烟成员改"})
    ok &= report.add(
        "成员修改 → 200 且 updated 含 display_name",
        response.status == 200 and response.json().get("updated") == ["display_name"],
        f"实际 HTTP {response.status}，响应 {response.body[:200]!r}",
    )
    response = request(base, "POST", f"{path}/status", token=admin, json_body={"status": "disabled"})
    ok &= report.add(
        "成员停用 → 200 且 status=disabled",
        response.status == 200 and response.json().get("status") == "disabled",
        f"实际 HTTP {response.status}",
    )
    response = request(base, "POST", f"{path}/status", token=admin, json_body={"status": "active"})
    ok &= report.add(
        "成员启用 → 200 且 status=active",
        response.status == 200 and response.json().get("status") == "active",
        f"实际 HTTP {response.status}",
    )
    response = request(base, "POST", f"{path}/reset-password", token=admin)
    try:
        reset = response.json()
    except ValueError:
        reset = None
    ok &= report.add(
        "重置密码 → 200 且返回新的 initial_password",
        response.status == 200 and isinstance(reset, dict)
        and reset.get("id") == member_id and len(reset.get("initial_password", "")) >= 8,
        f"实际 HTTP {response.status}",
    )
    response = request(
        base, "POST", "/v1/admin/members/members/import-preview", token=admin,
        multipart=("synthetic_smoke.csv", "text/csv", build_import_csv(stamp)),
    )
    try:
        preview = response.json()
    except ValueError:
        preview = None
    ok &= report.add(
        "导入预检 → 200 且 total/passed/failed/confirm_token 齐全",
        response.status == 200 and isinstance(preview, dict)
        and {"total", "passed", "failed", "confirm_token", "rows"} <= set(preview)
        and preview["total"] == 2 and preview["failed"] == 0,
        f"实际 HTTP {response.status}，响应 {response.body[:300]!r}",
    )
    token_value = preview.get("confirm_token") if isinstance(preview, dict) else None
    if not token_value:
        ok &= report.add("导入确认（依赖预检成功）", False, "预检未返回 confirm_token")
    else:
        response = request(
            base, "POST", "/v1/admin/members/members/import", token=admin,
            json_body={"confirm_token": token_value},
        )
        try:
            imported = response.json()
        except ValueError:
            imported = None
        ok &= report.add(
            "导入确认 → 200 且 created=2",
            response.status == 200 and isinstance(imported, dict) and imported.get("created") == 2,
            f"实际 HTTP {response.status}，响应 {response.body[:200]!r}",
        )
    # 清理不是冒烟的职责（模拟后端数据随进程消失）；此处仅确认该成员可在列表中查到
    response = request(base, "GET", f"/v1/admin/members/members?keyword={username}", token=admin)
    ok &= report.add(
        "新建成员可在列表中按用户名查到",
        response.status == 200 and response.json().get("total") == 1,
        f"实际 HTTP {response.status}",
    )
    return ok


def check_bearer(base: str, report: Report, admin: str) -> bool:
    """``Authorization: Bearer`` 头同样被接受（零二次登录的次选载体）。"""
    response = request(base, "GET", "/v1/admin/members/members", token=admin, use_bearer=True)
    return report.add("Bearer 头载体 → 200", response.status == 200, f"实际 HTTP {response.status}")


# ---------------------------------------------------------------------------
# 主流程
# ---------------------------------------------------------------------------
def wait_until_up(
    base: str,
    attempts: int = CONNECT_ATTEMPTS,
    interval: float = CONNECT_INTERVAL_SECONDS,
) -> str | None:
    """轮询健康探针直到可用；返回失败原因（``None`` 表示已就绪）。

    只要拿到 HTTP 200 的健康探针响应即视为就绪；连接被拒、超时、非 200 都继续重试，
    重试耗尽后返回失败原因文本。
    """
    last: str = "尚未探测"
    for _ in range(attempts):
        try:
            response = request(base, "GET", "/healthz", timeout=interval)
        except Unreachable as exc:
            last = str(exc)
        else:
            if response.status == 200:
                return None
            last = f"健康探针返回 HTTP {response.status}"
        time.sleep(interval)
    return f"在 {attempts} 次探测内未能在 {base} 得到健康探针响应（最后一次：{last}）"


def run(base: str, secret: str, timeout: float = DEFAULT_TIMEOUT_SECONDS) -> Report:
    """执行全部检查组，返回汇总（不退出、不打印密钥）。"""
    report = Report()
    admin = issue_token(ADMIN_PAYLOAD, secret)
    leader = issue_token(LEADER_PAYLOAD, secret)
    employee = issue_token(EMPLOYEE_PAYLOAD, secret)
    report.section("健康检查", check_health, base, report)
    report.section("未登录访问受保护接口", check_unauthenticated, base, report, timeout)
    report.section("普通员工身份访问受保护接口", check_forbidden, base, report, employee)
    report.section("非法令牌", check_invalid_tokens, base, report, secret)
    report.section("管理员读取成员接口", check_admin_read, base, report, admin)
    report.section("问数校验与审计视图", check_query, base, report, admin, leader)
    report.section("知识库按页路由与分块", check_kb, base, report)
    report.section("成员写操作全链路", check_members_write, base, report, admin)
    report.section("登录态载体", check_bearer, base, report, admin)
    return report


def main(argv: list[str] | None = None) -> int:
    """命令行入口；返回退出码（0 全通过 / 1 有失败 / 2 连不上或用法错误）。"""
    parser = argparse.ArgumentParser(prog="smoke_ext_api.py", description="扩展服务对外接口冒烟")
    parser.add_argument("--ext", default="http://127.0.0.1:8090", help="扩展服务地址（默认 http://127.0.0.1:8090）")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT_SECONDS, help="单请求超时秒数")
    args = parser.parse_args(argv)
    print(f"冒烟目标：{args.ext}", flush=True)
    reason = wait_until_up(args.ext)
    if reason is not None:
        print(f"[失败] 扩展服务连不上：{reason}", file=sys.stderr, flush=True)
        print("冒烟结论：未通过（服务不可达，未执行任何检查项）", file=sys.stderr, flush=True)
        return EXIT_UNREACHABLE
    try:
        secret = load_secret()
    except SystemExit as exc:
        print(f"[失败] {exc}", file=sys.stderr, flush=True)
        return EXIT_UNREACHABLE
    report = run(args.ext, secret, args.timeout)
    failed = report.failed
    total = len(report.checks)
    print(
        f"冒烟结论：共 {total} 项，通过 {total - len(failed)} 项，失败 {len(failed)} 项",
        flush=True,
    )
    return EXIT_OK if not failed else EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
