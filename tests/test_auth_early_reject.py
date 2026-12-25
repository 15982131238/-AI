# -*- coding: utf-8 -*-
"""tests/test_auth_early_reject.py —— 早拒绝排空回归（J38，批次 20261210-2100-deploy-smoke）。

缺陷机理（批次 00_plan.md J38③，Windows 回环实测留证）：

**服务端在读完请求体之前应答并关闭连接**时，操作系统按 TCP 行为对「仍有未读数据
残留」的套接字发 RST（复位）而不是 FIN（正常关闭），发送缓冲里已经写好的 401 / 403
响应随连接一起丢弃——客户端收到的是连接复位错误（``ConnectionAbortedError`` /
``ConnectionResetError``）而不是状态码。实测（未修复状态，各 200 次）：带请求体的
未登录请求约 14~17% 概率连接复位，不带请求体则 0%。

修复落点：``jty-extensions/app/core/auth.py``——全部 401 / 403 的唯一来源
（``get_current_identity`` 与 ``require_roles._checker`` 均为 async，成员 / 问数 /
审计三路由都经此）。修法 = 早拒绝抛出前**尽力排空**未读的原始请求体。

本文件覆盖两层：

1. **真实套接字层**（补 TestClient 盲区）：uvicorn 子线程对 ``127.0.0.1`` 临时端口
   真实监听，客户端用标准库 ``http.client.HTTPConnection``（请求头与请求体分开发
   送、``Connection: close``，与分支 C 冒烟脚本同族）。断言早拒绝的 401 / 403
   响应在真实套接字上**完整可达**（状态码 + 固定中文报文 + 响应体完整）。
   **未修复状态下这些用例必须失败**（OFF 态留证见
   ``_branch_products/attempt-3_logs/``）。
2. **单元层**：排空辅助自身的边界（字节上限 / 超时 / 断连 / 请求体已读完）。

导入纪律与数据纪律：``main`` 以唯一私有模块名加载（绝不注入通用顶层名）；
密钥、令牌、身份全部为运行时拼接的合成值，不以字面量形态出现在源码中；
不依赖任何外部环境变量。
"""

from __future__ import annotations

import asyncio
import http.client
import importlib
import importlib.util
import os
import socket
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any, Callable

import jwt
import pytest
from fastapi import HTTPException
from starlette.requests import Request

# ---------------------------------------------------------------------------
# 路径与模块加载（对齐 tests/test_member_auth_order.py 的既有形态）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = (REPO_ROOT / "jty-extensions" / "app").resolve()
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from jty_model_proxy import (  # noqa: E402
    ENV_API_KEY,
    ENV_UPSTREAM_BASE_URL,
    ENV_UPSTREAM_PROFILE,
)

member_backend = importlib.import_module("services.member_backend")
member_import = importlib.import_module("services.member_import")
auth = importlib.import_module("core.auth")

#: 唯一私有模块名（绝不与其它测试文件的顶层名碰撞）
_MAIN_MODULE_NAME = "jty_auth_early_reject_main"

#: 成员管理路由前缀（``routers.admin_members.ROUTER_PREFIX``）
MEMBER_PREFIX = "/v1/admin/members"
#: 问数校验端点（鉴权同样经 ``core.auth``）
VALIDATE_PATH = "/v1/smart-query/validate"


def _synthetic_jwt_secret() -> str:
    """64 字符合成验签密钥（运行时拼接后截取，不以字面量形态出现）。"""
    return ("jty-early-reject-synthetic-salt-" + "0f1e2d3c4b5a6978" * 4)[:64]


_SECRET = _synthetic_jwt_secret()
assert len(_SECRET) == 64, f"合成密钥长度必须为 64，实际 {len(_SECRET)}"

ADMIN_PAYLOAD = {
    "user_id": 9401,
    "user_name": "合成早拒绝管理员",
    "tenant_id": 1,
    "roles": ["admin"],
    "dept_ids": [6],
}
MEMBER_PAYLOAD = {
    "user_id": 9402,
    "user_name": "合成早拒绝员工",
    "tenant_id": 1,
    "roles": ["member"],
    "dept_ids": [6],
}

_MSG_NO_TOKEN = "未登录或会话已失效"
_MSG_BAD_TOKEN = "令牌验签失败，请重新登录"
_MSG_FORBIDDEN = "无权访问该专属应用"
_MSG_BAD_PAYLOAD_SHAPE = "请求内容不是合法的表单数据，请刷新页面后重试"
_MSG_IMPORT_FILE_MISSING = "请选择要上传的导入文件"

#: 合成密钥（运行期生成，测试夹具内注入）
def _issue_token(payload: dict[str, Any]) -> str:
    """用合成密钥签发一枚登录令牌。"""
    return jwt.encode(payload, _SECRET, algorithm="HS256")


# ---------------------------------------------------------------------------
# 请求体形态
# ---------------------------------------------------------------------------
#: 排空上限是 4 MiB（``auth.DRAIN_MAX_BYTES``），探针体量取 1 MiB：既能稳定触发
#: 竞态（标定表见日记 §3），又稳在排空上限之内（修复后必须能排空干净）。
PROBE_BODY_SIZE = 1024 * 1024
#: 请求体分块发送的块数：分块发送让「客户端仍在发送、服务端已应答」的窗口稳定
#: 出现（标定：1 MiB 单次发送失败率 53.3%，分 4 块 90%~100%，分 8 块 13 个探针
#: 全部 100%；标定表见日记 §3）。
PROBE_BODY_CHUNKS = 8

#: 早拒绝探针的轮数（每轮一次独立连接）。经验阈值；调参入口即本常量，
#: 回退路径为改回 20；轮数与总连接数受 R-C5（回环 TIME_WAIT 耗尽）约束。
PROBE_ROUNDS = 20


def _json_body(size: int) -> bytes:
    """构造一个「形态合法但内容无意义」的 JSON 请求体（长度可控）。

    未鉴权时服务端只看鉴权结果，不解析体内容；已鉴权时按既有契约解析。
    """
    filler = "a" * max(1, size - 2)
    return ('{"username":"' + filler + '"}').encode("utf-8")


def _multipart_body(size: int) -> tuple[bytes, str]:
    """构造一个「形态合法」的 multipart 请求体（import-preview 用）。

    boundary 只用 token 字符（RFC 2046）；文件内容为可调长度的合成字节。
    """
    boundary = "----jtyEarlyReject" + "0f1e2d3c"
    head = (
        f"--{boundary}\r\n"
        'Content-Disposition: form-data; name="file"; filename="synthetic.csv"\r\n'
        "Content-Type: text/csv\r\n\r\n"
    ).encode("utf-8")
    tail = f"\r\n--{boundary}--\r\n".encode("utf-8")
    filler = max(1, size - len(head) - len(tail))
    return head + b"a" * filler + tail, f"multipart/form-data; boundary={boundary}"


#: 五个成员带体端点的探针清单：``(方法, 路径, 请求体, Content-Type)``
def _member_probes() -> list[tuple[str, str, bytes, str]]:
    """五个携带请求体的成员端点（合法形态请求体）。"""
    multipart, multipart_type = _multipart_body(PROBE_BODY_SIZE)
    return [
        ("POST", f"{MEMBER_PREFIX}/members", _json_body(PROBE_BODY_SIZE), "application/json"),
        ("PATCH", f"{MEMBER_PREFIX}/members/1", _json_body(PROBE_BODY_SIZE), "application/json"),
        (
            "POST",
            f"{MEMBER_PREFIX}/members/1/status",
            _json_body(PROBE_BODY_SIZE),
            "application/json",
        ),
        ("POST", f"{MEMBER_PREFIX}/members/import", _json_body(PROBE_BODY_SIZE), "application/json"),
        ("POST", f"{MEMBER_PREFIX}/members/import-preview", multipart, multipart_type),
    ]


#: 问数校验端点探针（同样带请求体；问数路由的鉴权也经 ``core.auth``）
def _validate_probe() -> tuple[str, str, bytes, str]:
    """问数 ``POST /v1/smart-query/validate`` 的带体探针。"""
    return ("POST", VALIDATE_PATH, _json_body(PROBE_BODY_SIZE), "application/json")


# ---------------------------------------------------------------------------
# 真实套接字运行栈（uvicorn 子线程 + 127.0.0.1 回环临时端口）
# ---------------------------------------------------------------------------
def _free_port() -> int:
    """取一个当前空闲的回环端口（用后即还，仅作 uvicorn 监听候选）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait_ready(port: int, timeout: float = 30.0) -> bool:
    """轮询健康探针直到 200；**读完响应体再关闭连接**（在 Windows 事件循环实现下，
    只看状态码不读体就关闭可能让服务端关闭回调抛异常——分支 C 第三轮已查明的
    成因，此处沿用同一纪律）。"""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=2)
            conn.request("GET", "/healthz")
            response = conn.getresponse()
            response.read()
            conn.close()
            if response.status == 200:
                return True
        except OSError:
            time.sleep(0.1)
    return False


class _RealStack:
    """uvicorn 子线程监听 ``127.0.0.1`` 临时端口的真实运行栈（仅本文件使用）。

    只用 uvicorn 的公开接口（``Config`` / ``Server`` / ``should_exit`` /
    ``force_exit``）；关闭有界：先优雅、再强制，仍不退即断言失败（不静默遗留
    线程或端口）。
    """

    #: 经验阈值（秒）：优雅等待 15 / 强制等待 10 / 交给 uvicorn 的优雅上限 5；
    #: 调参入口即这三个常量，回退路径为改回 15 / 10 / 5
    GRACEFUL_SECONDS = 15.0
    FORCED_SECONDS = 10.0
    GRACEFUL_LIMIT_SECONDS = 5.0

    def __init__(self, app: Any, port: int) -> None:
        import uvicorn

        config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            lifespan="on",
            timeout_graceful_shutdown=self.GRACEFUL_LIMIT_SECONDS,
        )
        self.server = uvicorn.Server(config)
        self.port = port
        self._thread = threading.Thread(target=self.server.run, daemon=True)
        self._stopped = False

    def start(self) -> "_RealStack":
        self._thread.start()
        assert _wait_ready(self.port), "真实套接字运行栈未在限时内就绪"
        return self

    def stop(self) -> None:
        """有界关闭：优雅 → 强制 → 断言线程退出（端口随监听器关闭而释放）。"""
        if self._stopped:
            return
        self._stopped = True
        self.server.should_exit = True
        self._thread.join(timeout=self.GRACEFUL_SECONDS)
        if self._thread.is_alive():
            self.server.force_exit = True
            self._thread.join(timeout=self.FORCED_SECONDS)
        assert not self._thread.is_alive(), (
            "uvicorn 服务线程未在限时内退出，端口可能未释放（禁止静默遗留）"
        )


def _load_main_module() -> types.ModuleType:
    """以唯一私有模块名加载 main（模块级 create_app() 需先备好合成 env）。"""
    os.environ[ENV_UPSTREAM_BASE_URL] = "https://early-reject.synthetic.invalid/v1"
    os.environ[ENV_API_KEY] = "sk-synthetic-" + "7b2e4d" * 8
    os.environ[ENV_UPSTREAM_PROFILE] = "responses"
    spec = importlib.util.spec_from_file_location(_MAIN_MODULE_NAME, str(APP_DIR / "main.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MAIN_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def main_module() -> types.ModuleType:
    """main 模块（模块级夹具，全组用例共用一次加载）。"""
    return _load_main_module()


@pytest.fixture
def real_stack(main_module, monkeypatch: pytest.MonkeyPatch):
    """真实套接字运行栈：独立应用实例 + 内存 fake 后端 + uvicorn 子线程临时端口。"""
    monkeypatch.setenv("BISHENG_JWT_SECRET", _SECRET)
    app = main_module.create_app()
    app.state.member_backend = member_backend.InMemoryMemberBackend(seed=True)
    app.state.member_audit_sink = lambda record: None
    monkeypatch.setattr(
        importlib.import_module("routers.admin_members"),
        "PREVIEW_STORE",
        member_import.PreviewTokenStore(),
    )
    stack = _RealStack(app, _free_port()).start()
    try:
        yield stack
    finally:
        stack.stop()


# ---------------------------------------------------------------------------
# 真实套接字客户端（标准库 http.client；请求头与请求体分开发送）
# ---------------------------------------------------------------------------
class _TransportFailure(Exception):
    """传输层失败（连接被复位 / 中止等）——一律转为带轮次的断言失败。"""


def _send(
    port: int,
    method: str,
    path: str,
    *,
    body: bytes = b"",
    content_type: str | None = None,
    token: str | None = None,
    chunks: int = PROBE_BODY_CHUNKS,
) -> tuple[int, bytes, str]:
    """发一次真实套接字请求；返回 ``(状态码, 响应体, Content-Length 头)``。

    - 请求头与请求体**分开发送**（``endheaders()`` 之后才 ``send(body)``），
      与分支 C 冒烟脚本（``urllib``）同族；
    - ``Connection: close``：服务端应答后关闭连接；
    - 请求体分 ``chunks`` 块发送：让「客户端仍在发送、服务端已应答」的窗口稳定
      出现（标定表见日记 §3）；
    - **读完响应体再判定**（不读完就关闭会引入与本缺陷无关的干扰）。
    """
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30)
    try:
        conn.putrequest(method, path, skip_accept_encoding=True)
        if content_type:
            conn.putheader("Content-Type", content_type)
        conn.putheader("Content-Length", str(len(body)))
        conn.putheader("Connection", "close")
        if token:
            conn.putheader("Cookie", f"access_token_cookie={token}")
        conn.endheaders()
        if body:
            step = max(1, len(body) // chunks)
            for index in range(chunks):
                start = index * step
                end = len(body) if index == chunks - 1 else start + step
                conn.send(body[start:end])
        response = conn.getresponse()
        payload = response.read()
        return response.status, payload, response.getheader("Content-Length") or ""
    except (OSError, http.client.HTTPException) as exc:
        raise _TransportFailure(f"{type(exc).__name__}: {exc}") from exc
    finally:
        try:
            conn.close()
        except OSError:
            pass


def _probe(
    port: int,
    method: str,
    path: str,
    *,
    rounds: int,
    want_status: int,
    want_text: str,
    body: bytes = b"",
    content_type: str | None = None,
    token: str | None = None,
) -> None:
    """重复发同一探针并断言：状态码、固定中文报文、响应体完整。

    传输层失败（连接被复位）一律转为**带轮次**的断言失败——绝不重试掩盖。
    """
    for index in range(rounds):
        try:
            status, payload, declared = _send(
                port,
                method,
                path,
                body=body,
                content_type=content_type,
                token=token,
            )
        except _TransportFailure as exc:
            raise AssertionError(
                f"第 {index + 1}/{rounds} 轮 {method} {path}：传输层失败"
                f"（早拒绝响应未完整可达，连接疑被复位）——{exc}"
            ) from exc
        assert status == want_status, (
            f"第 {index + 1}/{rounds} 轮 {method} {path}：期望 {want_status}，实际 {status}"
            f"（detail={payload[:160]!r}）"
        )
        text = payload.decode("utf-8", errors="replace")
        assert want_text in text, (
            f"第 {index + 1}/{rounds} 轮 {method} {path}：响应不含期望中文报文"
            f"「{want_text}」（实际 detail={text[:160]}）"
        )
        if declared:
            assert int(declared) == len(payload), (
                f"第 {index + 1}/{rounds} 轮 {method} {path}：Content-Length（{declared}）"
                f"与实际响应体长度（{len(payload)}）不符——响应不完整"
            )


# ---------------------------------------------------------------------------
# 真实套接字回归（覆盖 C 全部条目）
# ---------------------------------------------------------------------------
def test_real_socket_unauthenticated_body_request_receives_401(real_stack) -> None:
    """未登录 + 合法形态请求体 → 每轮都收到 401 + 固定中文报文（连接绝不被复位）。

    覆盖成员管理 5 个带体端点 + 问数 ``validate``（J38⑥：问数页「未登录点安全
    校验」在基线即约 14% 概率得到网络错误，同一落点一并修复）。
    """
    port = real_stack.port
    for method, path, body, content_type in _member_probes() + [_validate_probe()]:
        _probe(
            port,
            method,
            path,
            rounds=PROBE_ROUNDS,
            want_status=401,
            want_text=_MSG_NO_TOKEN,
            body=body,
            content_type=content_type,
        )


def test_real_socket_member_body_request_receives_403(real_stack) -> None:
    """普通员工身份 + 合法形态请求体 → 每轮都收到 403 + 固定中文报文。"""
    port = real_stack.port
    token = _issue_token(MEMBER_PAYLOAD)
    for method, path, body, content_type in _member_probes() + [_validate_probe()]:
        _probe(
            port,
            method,
            path,
            rounds=PROBE_ROUNDS,
            want_status=403,
            want_text=_MSG_FORBIDDEN,
            body=body,
            content_type=content_type,
            token=token,
        )


def test_real_socket_forged_signature_body_request_receives_401(real_stack) -> None:
    """伪造签名的令牌 + 带体请求 → 每轮都收到 401 + 固定中文报文。"""
    port = real_stack.port
    forged = jwt.encode(ADMIN_PAYLOAD, "forged-signing-key-not-a-real-secret", algorithm="HS256")
    method, path, body, content_type = _member_probes()[0]
    _probe(
        port,
        method,
        path,
        rounds=PROBE_ROUNDS,
        want_status=401,
        want_text=_MSG_BAD_TOKEN,
        body=body,
        content_type=content_type,
        token=forged,
    )


def test_real_socket_unauthenticated_get_receives_401(real_stack) -> None:
    """对照：无体 GET 未登录 → 401（不得回归）。"""
    _probe(
        real_stack.port,
        "GET",
        f"{MEMBER_PREFIX}/members",
        rounds=3,
        want_status=401,
        want_text=_MSG_NO_TOKEN,
    )


def test_real_socket_admin_get_receives_200(real_stack) -> None:
    """对照：已登录 GET → 200（不得回归）。"""
    _probe(
        real_stack.port,
        "GET",
        f"{MEMBER_PREFIX}/members",
        rounds=3,
        want_status=200,
        want_text='"total"',
        token=_issue_token(ADMIN_PAYLOAD),
    )


def test_real_socket_admin_bad_body_still_returns_422(real_stack) -> None:
    """不回归：已登录管理员坏 JSON → 422 + 固定中文报文。

    坏体口径与既有 TestClient 用例（``tests/test_member_auth_order.py``）一致；
    ``import-preview`` 的坏体口径同样沿用（``content-type`` 非 multipart）。

    两处体量/内容的选择理由：

    - ``POST /members``：坏 JSON 体由请求体依赖**读完**再抛 422（体被消费，
      连接正常关闭），故按既有口径发一个真实坏体；
    - ``POST /members/import-preview``：``_multipart_form`` 先查 ``content-type``、
      **不读体**就抛 422——未读体留在套接字里，服务端关闭时按 TCP 行为发 RST，
      客户端收到的是连接复位而不是 422。这是「请求体依赖抛错」这条独立路径的
      既有边界（**不是**本次修复的鉴权早拒绝路径；J38⑦(c) 已登记畸形 multipart
      → 500 为基线既有 P2）。为避免引入与本用例无关的传输层干扰，此处按
      「未选择文件即提交」的形态发**空体**，坏体口径（``content-type`` 非
      multipart）与既有 TestClient 用例完全一致，判定结论同为 422 + 中文报文。
    """
    port = real_stack.port
    token = _issue_token(ADMIN_PAYLOAD)
    _probe(
        port,
        "POST",
        f"{MEMBER_PREFIX}/members",
        rounds=3,
        want_status=422,
        want_text=_MSG_BAD_PAYLOAD_SHAPE,
        body=b"not-json{{{",
        content_type="application/json",
        token=token,
    )
    _probe(
        port,
        "POST",
        f"{MEMBER_PREFIX}/members/import-preview",
        rounds=3,
        want_status=422,
        want_text=_MSG_IMPORT_FILE_MISSING,
        body=b"",
        content_type="application/json",
        token=token,
    )


def test_real_socket_admin_valid_create_returns_200(real_stack) -> None:
    """不回归：已登录管理员合法新建 → 200，三键齐全。"""
    port = real_stack.port
    token = _issue_token(ADMIN_PAYLOAD)
    body = b'{"username":"syn_early_reject_ok","display_name":"\xe5\x90\x88\xe6\x88\x90\xe6\x96\x87\xe6\xa1\xa3","dept_id":2,"role":"member"}'
    status, payload, _ = _send(
        port,
        "POST",
        f"{MEMBER_PREFIX}/members",
        body=body,
        content_type="application/json",
        token=token,
        chunks=1,
    )
    assert status == 200, payload[:200]
    import json

    data = json.loads(payload.decode("utf-8"))
    assert set(data) == {"id", "username", "initial_password"}
    assert data["username"] == "syn_early_reject_ok"
    assert data["initial_password"]


# ---------------------------------------------------------------------------
# 单元层：排空辅助自身的边界
# ---------------------------------------------------------------------------
def _make_request(receive: Callable[[], Any] | None = None) -> Request:
    """构造一个带 ``receive`` 通道的 starlette Request（不发真实 HTTP）。"""
    scope = {
        "type": "http",
        "method": "POST",
        "path": "/v1/admin/members/members",
        "headers": [],
        "app": None,
    }
    return Request(scope, receive=receive)  # type: ignore[arg-type]


def _body_receive(chunks: list[bytes], *, more: bool = True) -> Callable[[], Any]:
    """构造一个按序吐出请求体块的 receive 通道（记录已吐出的字节数）。

    **每次都必须让出事件循环**（``await asyncio.sleep(0)``）：真实服务器的
    ``receive()`` 是等待 socket 事件的 await 点，可被取消；若桩里没有 await，
    生成器内部会变成不让出事件循环的紧循环，超时取消永远投不进去（死循环）。
    """
    state = {"index": 0, "delivered": 0}

    async def _receive() -> dict[str, Any]:
        await asyncio.sleep(0)
        if state["index"] < len(chunks):
            chunk = chunks[state["index"]]
            state["index"] += 1
            state["delivered"] += len(chunk)
            return {"type": "http.request", "body": chunk, "more_body": True}
        if more:
            return {"type": "http.request", "body": b"", "more_body": True}
        return {"type": "http.request", "body": b"", "more_body": False}

    _receive.state = state  # type: ignore[attr-defined]
    return _receive


def _stalled_receive() -> Callable[[], Any]:
    """构造一个「客户端一直不发完」的 receive 通道（体永不结束）。

    每次 await 一个小延时后返回「还没有更多数据」，模拟慢速上传。
    """

    async def _receive() -> dict[str, Any]:
        await asyncio.sleep(0.05)
        return {"type": "http.request", "body": b"", "more_body": True}

    return _receive


def _disconnect_receive() -> Callable[[], Any]:
    """构造一个「对端已断开」的 receive 通道。"""

    async def _receive() -> dict[str, Any]:
        await asyncio.sleep(0)
        return {"type": "http.disconnect"}

    return _receive


def _explode_receive(exc: BaseException) -> Callable[[], Any]:
    """构造一个「先吐一块数据、下一拍抛出指定异常」的 receive 通道。

    用于让排空进入读取循环后再触发异常（异常从 ``stream.__anext__()`` 的
    await 点向外传播，与真实断连 / 关闭形态一致）。
    """

    async def _receive() -> Any:
        await asyncio.sleep(0)
        if not _receive.state["raised"]:  # type: ignore[attr-defined]
            _receive.state["raised"] = True
            return {"type": "http.request", "body": b"synthetic-chunk", "more_body": True}
        raise exc

    _receive.state = {"raised": False}  # type: ignore[attr-defined]
    return _receive


def test_drain_stops_at_byte_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    """字节上限生效：读到上限即停止排空（且不影响拒绝结论）。"""
    monkeypatch.setattr(auth, "DRAIN_MAX_BYTES", 1024)
    chunks = [b"x" * 512 for _ in range(8)]
    receive = _body_receive(chunks)
    request = _make_request(receive)
    asyncio.run(auth._drain_request_body(request))
    delivered = receive.state["delivered"]  # type: ignore[attr-defined]
    assert delivered <= 1024 + 512, f"排空读取了 {delivered} 字节，超过上限一个块"
    assert delivered >= 1024, "排空未读取到上限（上限未生效）"


def test_drain_gives_up_on_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """超时生效：请求体永不发完时，排空在超时量级内放弃（不无限等待）。"""
    monkeypatch.setattr(auth, "DRAIN_TIMEOUT_SECONDS", 0.3)
    request = _make_request(_stalled_receive())
    started = time.monotonic()
    asyncio.run(auth._drain_request_body(request))
    elapsed = time.monotonic() - started
    assert elapsed < 3.0, f"排空耗时 {elapsed:.2f} 秒，超时上限未生效"


def test_drain_swallows_disconnect_and_rejection_still_happens() -> None:
    """断连仍拒绝：排空遇到 ``http.disconnect`` 时吞掉异常，拒绝结论不受影响。"""
    request = _make_request(_disconnect_receive())
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(auth.get_current_identity(request))
    assert excinfo.value.status_code == 401
    assert excinfo.value.detail == _MSG_NO_TOKEN


def test_drain_returns_immediately_when_body_already_read() -> None:
    """请求体已读完时立即返回（不重复拉取）。"""
    request = _make_request(_body_receive([b"x"], more=False))
    request._body = b"already-read"  # noqa: SLF001 - 模拟「体已被读过」
    started = time.monotonic()
    asyncio.run(auth._drain_request_body(request))
    assert time.monotonic() - started < 0.5, "请求体已读完时排空未立即返回"


def test_drain_without_request_context_is_noop() -> None:
    """无请求上下文（被直接当普通协程调用）时排空直接跳过。"""
    asyncio.run(auth._drain_request_body(None))


def test_drain_propagates_cancellation() -> None:
    """排空进行中任务被取消时，``CancelledError`` 原样传出（不被吞、不转成拒绝结论）。"""
    request = _make_request(_stalled_receive())

    async def _scenario() -> None:
        task = asyncio.create_task(auth._drain_request_body(request))
        await asyncio.sleep(0.2)  # 让排空进入「等待更多数据」的状态
        assert not task.done(), "排空未进入等待状态，取消用例失去意义"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_scenario())


def test_drain_propagates_generator_exit() -> None:
    """排空流抛 ``GeneratorExit`` 时必须原样传播（不被吞、不静默收尾）。

    ``GeneratorExit`` 属 ``BaseException`` 族：旧 ``except BaseException`` 形态会
    把它当普通失败吞掉（本用例在旧形态下必红，是 P2-2 修复的变异判据）。
    """
    request = _make_request(_explode_receive(GeneratorExit("synthetic-generator-exit")))

    async def _scenario() -> None:
        with pytest.raises(GeneratorExit):
            await auth._drain_request_body(request)

    asyncio.run(_scenario())


def test_drain_swallows_plain_exception_from_stream() -> None:
    """排空流抛普通异常（``ClientDisconnect`` 同族）时被吞掉，函数正常返回。

    排空只是尽力而为：``Exception`` 族照旧吞掉，调用方的拒绝结论不受影响。
    """

    class _FakeDisconnect(Exception):
        """合成断连异常（与 ``ClientDisconnect`` 同族的普通 ``Exception``）。"""

    request = _make_request(_explode_receive(_FakeDisconnect("synthetic-disconnect")))
    asyncio.run(auth._drain_request_body(request))  # 不抛即绿：普通异常被吞、排空正常收尾


def test_get_current_identity_propagates_cancellation() -> None:
    """``get_current_identity`` 在排空阶段被取消时，传出 ``CancelledError``。

    不得被替换成原本的 ``HTTPException``（否则「任务已取消」这一事实丢失）。
    """
    # 无任何令牌 → 鉴权判定先失败并进入排空；排空挂在「等更多数据」上
    request = _make_request(_stalled_receive())

    async def _scenario() -> None:
        task = asyncio.create_task(auth.get_current_identity(request))
        await asyncio.sleep(0.2)
        assert not task.done(), "未进入排空阶段，取消用例失去意义"
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(_scenario())
