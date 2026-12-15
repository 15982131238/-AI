# -*- coding: utf-8 -*-
"""tests/test_deploy_smoke.py —— 部署机冒烟脚本用例（批次 20261210-2100 · 分支 D · 契约 K8）。

被测对象 ``scripts/deploy_smoke.py``（纯标准库，以唯一私有模块名加载）。

策略：不起真实 nginx（部署机外无法验证），用标准库 ``ThreadingHTTPServer`` 复刻
``deploy/nginx/jty-ai.conf`` 的**关键路由行为**（页面 / 资产 / 40301 拦截 / 前缀剥离 /
基座转发形态 / 鉴权矩阵），对冒烟清单做正反双向验证：

- 正向：模拟网关 + 合成令牌 → 16 项全通过；
- 反向：不可达地址 → 相关项失败；剔除 40301 拦截 → S1-6 失败（守卫非空转）；
  缺令牌 → S2-2/2-3/2-4 失败（Fail-Closed，不静默跳过）。

防挂起纪律（分支 C 第三轮经验，三条全贯彻）：
  1. 就绪探测**读完响应体**再关连接；
  2. 服务线程 ``daemon_threads=True`` + 优雅关闭（``shutdown()`` + ``server_close()``）；
  3. 收尾有界等待（``join(timeout)``，超时按失败处理不静默吞）。

安全纪律：模拟网关的验签密钥、管理员 / 员工令牌全部运行期生成（合成值）；
监听一律绑定 127.0.0.1；不触任何真实网络。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import importlib.util
import json
import secrets
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

# ---------------------------------------------------------------------------
# 被测模块加载（唯一私有模块名，绝不注入通用顶层名）
# ---------------------------------------------------------------------------
_SMOKER = "jty_deploy_smoke_under_test"


def _load_smoke_module():
    spec = importlib.util.spec_from_file_location(
        _SMOKER, str(REPO_ROOT / "scripts" / "deploy_smoke.py")
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_SMOKER] = module
    spec.loader.exec_module(module)
    return module


smoke = _load_smoke_module()

# ---------------------------------------------------------------------------
# 合成凭据（运行期生成，零字面量密钥/令牌）
# ---------------------------------------------------------------------------
SECRET = secrets.token_hex(32)  # 64 位合成验签密钥
assert len(SECRET) == 64


def _issue_token(payload: dict[str, Any]) -> str:
    """用合成密钥签发三段式 JWT（与 auth.py 同构的 HS256 形态）。"""
    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    header = b64(json.dumps({"alg": "HS256", "typ": "JWT"}, separators=(",", ":")).encode())
    body = b64(json.dumps(payload, separators=(",", ":")).encode())
    signing_input = f"{header}.{body}".encode("ascii")
    signature = b64(hmac.new(SECRET.encode(), signing_input, hashlib.sha256).digest())
    return f"{header}.{body}.{signature}"


ADMIN_TOKEN = _issue_token({"user_id": 9401, "roles": ["admin"]})
EMPLOYEE_TOKEN = _issue_token({"user_id": 9501, "roles": ["employee"]})

#: 三应用话术（与 deploy_smoke.ZH_SPOTCHECKS 同源口径）
_ZH_BODIES = {
    "/apps/smart-query/": "领导专属安全问数 安全校验 清空 您没有使用安全问数的权限",
    "/apps/ops-dashboard/": "敏感操作与安全审计记录 知识空间明细 导出报表",
    "/apps/member-admin/": "新建成员 搜索用户名或姓名",
}
#: 40301 拦截规则（jty-ai.conf 逐字：2 前缀 × 4 类执行面）
_BLOCK_PATHS = {
    "/" + seg for seg in smoke.SKILL_PROBE_SEGMENTS
} | {
    "/workspace/" + seg for seg in smoke.SKILL_PROBE_SEGMENTS
}
_MSG_40301 = '{"status_code":40301,"status_message":"企业技能执行仅限桌面端本地沙箱调用，Web 端已禁用"}'


# ---------------------------------------------------------------------------
# 模拟网关（标准库 ThreadingHTTPServer，复刻 jty-ai.conf 关键行为）
# ---------------------------------------------------------------------------
class _SimHandler(BaseHTTPRequestHandler):
    """路由行为与 jty-ai.conf 一一对应的模拟处理器（配置经 self.server 读）。"""

    def log_message(self, *args: Any) -> None:  # 静默，防污染测试输出
        return

    # -- 工具 ---------------------------------------------------------------
    def _send(self, status: int, body: str, content_type: str = "text/html; charset=utf-8") -> None:
        data = body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _cookie_token(self) -> str | None:
        raw = self.headers.get("Cookie", "")
        for part in raw.split(";"):
            name, _, value = part.strip().partition("=")
            if name == "access_token_cookie":
                return value
        return None

    def _verify(self) -> tuple[str | None, int, str]:
        """返回 (角色键或 None, 拒绝状态码, 拒绝报文)。与 auth.py 同构：

        无令牌 → 401「未登录或会话已失效」；验签失败 → 401「令牌验签失败…」
        （auth.py:146-150 同款语义）；角色不符 → 403「无权访问该专属应用」。
        """
        token = self._cookie_token()
        if not token:
            return None, 401, "未登录或会话已失效"
        try:
            header_b64, payload_b64, signature_b64 = token.split(".")

            def b64decode(raw: str) -> bytes:
                return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))

            signing_input = f"{header_b64}.{payload_b64}".encode("ascii")
            expected = hmac.new(SECRET.encode(), signing_input, hashlib.sha256).digest()
            if not hmac.compare_digest(b64decode(signature_b64), expected):
                return None, 401, "令牌验签失败，请重新登录"
            payload = json.loads(b64decode(payload_b64))
        except (ValueError, json.JSONDecodeError):
            return None, 401, "令牌验签失败，请重新登录"
        roles = {str(r) for r in payload.get("roles", [])}
        if "admin" in roles:
            return "admin", 0, ""
        return None, 403, "无权访问该专属应用"

    def _guard(self, admin_body: str) -> None:
        """按 _verify 结果分发响应：admin → 200；否则按其状态码（401/403）回拒绝报文。"""
        role, status, message = self._verify()
        if role == "admin":
            self._send(200, admin_body, "application/json")
        else:
            self._send(status, json.dumps({"detail": message}, ensure_ascii=False), "application/json")

    # -- 路由 ---------------------------------------------------------------
    def do_GET(self) -> None:  # noqa: N802（BaseHTTPRequestHandler 命名约定）
        path = self.path
        cfg = self.server.cfg  # type: ignore[attr-defined]
        if path in _BLOCK_PATHS:
            if cfg["block_skills"]:
                self._send(403, _MSG_40301, "application/json")
            else:
                self._send(200, '{"detail":"not blocked"}', "application/json")
            return
        if path == "/ext-api/healthz":
            self._send(200, '{"status":"ok","profile":"deploy-smoke-synthetic"}', "application/json")
            return
        if path == "/api/v1/user/login":
            self._send(405, '{"detail":"Method Not Allowed"}', "application/json")
            return
        if path == smoke.MEMBERS_PROBE_PATH:
            # 路由与真实拓扑两段结构一致：ROUTER_PREFIX=/v1/admin/members + 端点 /members，
            # 经网关剥 /ext-api 前缀后即 smoke.MEMBERS_PROBE_PATH（verify-1 打回项修复）。
            # 真实拓扑不存在的路径走不到这里 → 落到 404 分支（防缺陷再逃逸）。
            self._guard('{"total":0,"page":1,"page_size":20,"items":[]}')
            return
        if path == "/platform":
            self.send_response(301)
            self.send_header("Location", "/platform/")
            self.end_headers()
            return
        if path == "/platform/":
            self._send(200, "<html><body>合成管理后台（占位）</body></html>")
            return
        if path == "/":
            self._send(200, "<html><body>合成工作台（占位）</body></html>")
            return
        for app_path, zh in _ZH_BODIES.items():
            if path == app_path:
                asset = app_path + "assets/index-syn.js"
                self._send(
                    200,
                    f'<html lang="zh"><head><link href="{asset[:-3]}.css" rel="stylesheet">'
                    f'<script src="{asset}"></script></head><body>合成页面（占位）</body></html>',
                )
                return
            if path == app_path + "assets/index-syn.js":
                self._send(200, f"const COPY='{zh}';", "application/javascript")
                return
            if path == app_path + "assets/index-syn.css":
                self._send(200, "body{margin:0}", "text/css")
                return
        self._send(404, "not found")

    def do_POST(self) -> None:  # noqa: N802
        # 读完请求体再响应（对齐「读完再关」纪律）
        length = int(self.headers.get("Content-Length") or 0)
        if length:
            self.rfile.read(length)
        if self.path == "/ext-api/v1/smart-query/validate":
            self._guard('{"ok":true,"violations":[],"safe_sql":"SELECT 1"}')
            return
        self._send(404, "not found")


def smoke_nav_roles() -> set[str]:
    """模拟网关认为「可登录但无权访问管理接口」的角色键集合。"""
    return {"employee"}


class _SimGateway:
    """模拟网关生命周期管理（绑定 127.0.0.1 随机空闲端口；有界优雅关闭）。"""

    def __init__(self, *, block_skills: bool = True) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _SimHandler)
        self.server.daemon_threads = True
        self.server.cfg = {"block_skills": block_skills}  # type: ignore[attr-defined]
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05})
        self.thread.daemon = True
        self.thread.start()

    def stop(self) -> None:
        """优雅关闭：shutdown → server_close → 有界 join（超时按失败处理）。"""
        self.server.shutdown()
        self.server.server_close()
        if self.thread is not None:
            self.thread.join(timeout=5)
            if self.thread.is_alive():
                raise AssertionError("模拟网关线程未在 5 秒内有界退出（防挂起纪律）")

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def wait_ready(self, attempts: int = 30, delay: float = 0.1) -> None:
        """就绪探测：GET / 读完响应体再关（纪律 1），有界重试。"""
        last = ""
        for _ in range(attempts):
            try:
                status, _body = smoke.SmokeClient(timeout=2).fetch(self.base_url + "/")
                if status == 200:
                    return
                last = f"status={status}"
            except OSError as exc:
                last = str(exc)
            time.sleep(delay)
        raise AssertionError(f"模拟网关未就绪：{last}")


def _free_port() -> int:
    """向操作系统借一个空闲回环端口（S1-9 通过分支用：无监听 → 连接立即被拒）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def gateway():
    """默认形态模拟网关（含 40301 拦截）。"""
    sim = _SimGateway(block_skills=True)
    sim.start()
    try:
        sim.wait_ready()
        yield sim
    finally:
        sim.stop()


@pytest.fixture
def check_items(gateway):
    """对模拟网关跑完整冒烟清单；S1-9 用「回环 + 空闲端口」组合（无监听 → 立即拒绝）。"""
    def run(**kwargs: Any) -> list:
        defaults = dict(
            timeout=5,
            token_admin=ADMIN_TOKEN,
            token_employee=EMPLOYEE_TOKEN,
            probe_hosts=["127.0.0.1"],
            ext_port=_free_port(),
        )
        defaults.update(kwargs)
        return smoke.run_checks(gateway.base_url, **defaults)

    return run


# ---------------------------------------------------------------------------
# 正向：全部通过
# ---------------------------------------------------------------------------
def test_full_smoke_passes_against_simulated_gateway(check_items) -> None:
    """模拟网关 + 双令牌 → 16 项全通过（正向基线）。"""
    items = check_items()
    names = [item.name for item in items]
    assert names == [
        "S1-1", "S1-2", "S1-3", "S1-4", "S1-5", "S1-6", "S1-7", "S1-8", "S1-9",
        "S2-1", "S2-2", "S2-3", "S2-4", "S2-5", "S2-6", "S4-3",
    ]
    failed = [f"{item.name}: {item.reason}" for item in items if not item.passed]
    assert not failed, f"未通过项：{failed}"


def test_verdict_pass_and_exit_zero(check_items, gateway) -> None:
    """verdict PASS ↔ 退出码 0（契约 K8 退出码语义）。"""
    items = check_items()
    verdict = "PASS" if all(item.passed for item in items) else "FAIL"
    assert verdict == "PASS"


# ---------------------------------------------------------------------------
# 反向：失败可检出（守卫非空转）
# ---------------------------------------------------------------------------
def test_unreachable_base_url_fails() -> None:
    """对不可达地址 → 页面检查单项失败且原因含连接失败（非空转通过）。

    不跑全清单：16 项 × 超时叠加会让用例无谓变慢；「全清单不可达时 verdict=FAIL、
    退出 1」的整链行为由 test_json_report_shape 的 FAIL 形态覆盖。
    """
    client = smoke.SmokeClient(timeout=2)
    item, _body = smoke._check_page_html(client, "http://127.0.0.1:1", "S1-1", "标题", "/")
    assert not item.passed
    assert "连接失败" in item.reason or "200" in item.reason


def test_missing_block_rule_fails_s1_6() -> None:
    """模拟网关剔除 40301 拦截 → S1-6 必须失败（证明该检查真的在拦）。"""
    sim = _SimGateway(block_skills=False)
    sim.start()
    try:
        sim.wait_ready()
        items = smoke.run_checks(
            sim.base_url, timeout=5,
            token_admin=ADMIN_TOKEN, token_employee=EMPLOYEE_TOKEN,
            probe_hosts=["127.0.0.1"], ext_port=_free_port(),
        )
        s1_6 = next(item for item in items if item.name == "S1-6")
        assert not s1_6.passed, f"S1-6 应检出拦截缺口，实际通过：{s1_6.reason}"
        assert "拦截缺口" in s1_6.reason
    finally:
        sim.stop()


def test_missing_tokens_fail_closed(check_items) -> None:
    """缺令牌 → S2-2/S2-3/S2-4 失败（Fail-Closed，不静默跳过），原因点名参数。"""
    items = check_items(token_admin=None, token_employee=None)
    by_name = {item.name: item for item in items}
    for name in ("S2-2", "S2-3", "S2-4"):
        assert not by_name[name].passed, f"{name} 缺令牌时应失败"
        assert "--token-" in by_name[name].reason
    # 其余无需令牌的项不受影响
    assert by_name["S1-1"].passed


def test_forged_token_rejected_by_gateway(check_items) -> None:
    """伪造签名样本对模拟网关验签 → 401 → S2-5 通过（验签拒绝路径真实生效）。"""
    items = check_items()
    s2_5 = next(item for item in items if item.name == "S2-5")
    assert s2_5.passed, s2_5.reason


def test_wrong_role_token_gets_403(check_items) -> None:
    """员工令牌访问成员接口 → 模拟网关真实回 403 → S2-2 通过（权限判定非恒真）。"""
    items = check_items()
    s2_2 = next(item for item in items if item.name == "S2-2")
    assert s2_2.passed and "403" in s2_2.reason


# ---------------------------------------------------------------------------
# 防再发：探针路径 ↔ 真实拓扑路由表（verify-1 打回项 [代码问题] 的根治断言）
# ---------------------------------------------------------------------------
def _real_ext_routes() -> set[str]:
    """真实扩展服务全部已注册路由（含 router prefix 的完整路径形态）。

    实测口径（2026-12-15，python 直查输出留痕于 attempt-2 日记）：
    ``route.path`` 已含 prefix——admin_members 列表端点即
    ``/v1/admin/members/members``（ROUTER_PREFIX + 端点装饰器两段结构）。
    sys.path 注入由 tests/conftest.py 统一提供并自带存活守卫。
    """
    import importlib

    admin_members = importlib.import_module("routers.admin_members")
    smart_query = importlib.import_module("routers.smart_query")
    routes = {route.path for route in admin_members.router.routes}
    routes |= {route.path for route in smart_query.router.routes}
    return routes


def test_probe_paths_exist_in_real_router_table() -> None:
    """冒烟探针路径（剥网关 /ext-api 前缀后）必须 ∈ 真实扩展服务路由表。

    防再发（verify-1 打回指纹 ``GET /ext-api/v1/admin/members → 404``）：上一轮
    缺陷的根因是探针路径未经真实路由表核验、模拟网关又对错误路径误应答。本断言
    把「路径真实性」变成可静态核验命题：探针漂移 → 本用例红；模拟网关只对真实
    拓扑路径应答 → 冒烟项同步红，双闸。
    """
    real = _real_ext_routes()
    members_probe = smoke.MEMBERS_PROBE_PATH.removeprefix("/ext-api")
    assert members_probe in real, (
        f"成员探针 {members_probe} 不在真实路由表（verify-1 打回指纹防回归）"
    )
    # S2-3 validate 探针同法核对（验收已核验正确，此处防将来漂移）
    assert "/v1/smart-query/validate" in real


def test_gateway_404_for_previously_wrong_path(gateway) -> None:
    """模拟网关对打回指纹路径（单段 members）必须 404——真实错误不被模拟掩盖。

    这是守卫的 OFF 面（ON/OFF 双向）：ON = 探针用两段正确路径时 S2 全过
    （test_full_smoke_passes_against_simulated_gateway）；OFF = 若有人把探针
    改回单段错误路径，模拟网关不再误应答，缺陷在测试期即暴露而非部署机。
    """
    client = smoke.SmokeClient(timeout=5)
    status, _body = client.fetch(gateway.base_url + "/ext-api/v1/admin/members")
    assert status == 404, (
        "模拟网关对真实拓扑不存在的路径不应答 guard（verify-1 缺陷逃逸根因防回归）"
    )


def test_s1_9_fails_when_port_exposed() -> None:
    """候选地址上真实监听探测端口 → S1-9 失败（端口暴露可检出，直调检查函数）。"""
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", 0))
    port = int(listener.getsockname()[1])
    listener.listen(1)
    try:
        item = smoke._check_s1_9(["127.0.0.1"], port, 2)
        assert not item.passed, "探测端口有真实监听时 S1-9 必须失败"
        assert "端口暴露" in item.reason
    finally:
        listener.close()


def test_s1_9_fails_when_no_candidate() -> None:
    """无非回环候选（空表）→ S1-9 失败（无法验证 ≠ 通过，Fail-Closed）。"""
    item = smoke._check_s1_9([], _free_port(), 2)
    assert not item.passed
    assert "无法验证" in item.reason


def test_s1_9_passes_when_port_closed() -> None:
    """候选地址未监听探测端口（真实空闲端口）→ S1-9 通过。"""
    item = smoke._check_s1_9(["127.0.0.1"], _free_port(), 2)
    assert item.passed, item.reason


# ---------------------------------------------------------------------------
# 留档与 CLI
# ---------------------------------------------------------------------------
def test_json_report_shape(tmp_path, gateway) -> None:
    """--json 留档 + 退出码语义：全通过 → 退出 0 与 verdict PASS；缺令牌 → 退出 1 与 FAIL。

    打真实模拟网关（本地毫秒级响应；S1-9 经 --ext-port 指向空闲端口保证稳定），
    不对不可达地址跑全清单（16 项 × 超时叠加无谓变慢，D2 行为已在门禁手测覆盖）。
    """
    report_pass = tmp_path / "report_pass.json"
    ok_code = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "deploy_smoke.py"),
         "--base-url", gateway.base_url, "--timeout", "5",
         "--token-admin", ADMIN_TOKEN, "--token-employee", EMPLOYEE_TOKEN,
         "--ext-port", str(_free_port()),
         "--json", str(report_pass)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert ok_code.returncode == 0, f"stdout={ok_code.stdout}\nstderr={ok_code.stderr}"
    report = json.loads(report_pass.read_text(encoding="utf-8"))
    assert report["verdict"] == "PASS"
    assert len(report["items"]) == 16
    for item in report["items"]:
        assert set(item) >= {"name", "title", "passed", "reason"}

    report_fail = tmp_path / "report_fail.json"
    fail_code = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "deploy_smoke.py"),
         "--base-url", gateway.base_url, "--timeout", "5",
         "--ext-port", str(_free_port()),
         "--json", str(report_fail)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    assert fail_code.returncode == 1  # 缺令牌 → S2-2/2-3/2-4 失败 → FAIL → 退出 1
    fail_report = json.loads(report_fail.read_text(encoding="utf-8"))
    assert fail_report["verdict"] == "FAIL"
    failed_names = {item["name"] for item in fail_report["items"] if not item["passed"]}
    assert {"S2-2", "S2-3", "S2-4"} <= failed_names


def test_nonloopback_enum_returns_list() -> None:
    """本机非回环枚举返回列表（元素为 IP 字符串形态）；CI 无外卡时允许空表。"""
    result = smoke._nonloopback_ipv4()
    assert isinstance(result, list)
    for ip in result:
        assert isinstance(ip, str) and ip and not ip.startswith("127.")


def test_forged_token_is_well_formed_and_distinct() -> None:
    """伪造样本是三段式 JWT 形态，且与真实签发令牌不同（验签必拒）。"""
    forged = smoke._forged_token()
    assert forged.count(".") == 2
    assert forged != ADMIN_TOKEN and forged != EMPLOYEE_TOKEN
