# -*- coding: utf-8 -*-
"""test_jty_model_proxy.py —— jty-model-proxy 单元测试（Phase 1A · 分支 A）。

覆盖范围（对应批次 20261128-2322-phase1a 接口契约）：
  * UNSUPPORTED_PARAMS 精确契约与剔除纯函数（顶层 / 嵌套 payload / 多参数 / 合法参数不受影响 / 纯函数不改入参）；
  * 双 Profile 转发（/v1/chat/completions 与 /v1/responses，转发前统一剔除 + Profile 一致性 Fail-Closed）；
  * UsageLogSink 协议（InMemorySink / AsyncUsageLogger 异步封装 / client_type 口径校验）；
  * Fail-Closed 配置加载（缺关键环境变量启动即失败，含 main 模块 import 即失败的子进程回归）；
  * deploy/sql/01_jty_llm_usage_log.sql DDL 契约形态校验。

硬约束（派单契约 + 红线 7）：
  * 全部经 httpx.MockTransport 本地模拟上游，绝不触网、不连库；
  * 合成密钥在运行时拼接构造，本文件不内联任何"疑似密钥赋值"形态的完整字面量
    （与 Phase 0 test_phase0_audit.py 同一纪律）；
  * 涉及环境变量名的赋值一律使用下标/属性形态（如 ``env[名称] = 值``），
    避免触发 gitleaks 的「关键词名 = 长字符值」检测形态。
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# 让 jty-extensions/app 可平铺导入（与验收 A2 的 sys.path 约定完全一致）
# ---------------------------------------------------------------------------
_APP_DIR = (Path(__file__).resolve().parents[1] / "jty-extensions" / "app").resolve()
if str(_APP_DIR) not in sys.path:
    sys.path.insert(0, str(_APP_DIR))

from jty_model_proxy import (  # noqa: E402
    DEFAULT_TIMEOUT_SECONDS,
    ENV_API_KEY,
    ENV_TIMEOUT_SECONDS,
    ENV_UPSTREAM_BASE_URL,
    ENV_UPSTREAM_PROFILE,
    UNSUPPORTED_PARAMS,
    ProxyConfigError,
    extract_usage,
    load_settings,
    resolve_upstream_path,
    strip_unsupported_params,
)
from jty_usage_log import (  # noqa: E402
    VALID_CLIENT_TYPES,
    AsyncUsageLogger,
    InMemorySink,
    UsageRecord,
    validate_client_type,
)

# ---------------------------------------------------------------------------
# 合成测试数据（全部 Synthetic 构造值；上游域名为 RFC 2606 保留的 .invalid 域，绝不触网）
# ---------------------------------------------------------------------------
SYNTHETIC_BASE_URL = "https://shudao-gateway.synthetic.invalid/v1"
_SYNTHETIC_MODEL = "deepseek-flash-synthetic"


def _synthetic_api_key() -> str:
    """运行时拼接合成密钥（16 位十六进制形态）——源码不含完整密钥字面量（红线 7）。"""
    return "sk-synthetic-" + "3f9a2b" * 8


def _synthetic_env(profile: str = "responses") -> dict[str, str]:
    """构造 Fail-Closed 三要素齐全的合成环境变量（API Key 用下标赋值形态注入）。"""
    env = {
        "JTY_MODEL_UPSTREAM_BASE_URL": SYNTHETIC_BASE_URL,
        "JTY_MODEL_UPSTREAM_PROFILE": profile,
    }
    env["JTY_MODEL_API_KEY"] = _synthetic_api_key()
    return env


_RESPONSES_OK_JSON = {
    "id": "resp_synthetic_001",
    "object": "response",
    "status": "completed",
    "output": [],
    "usage": {"input_tokens": 120, "output_tokens": 45},
}
_CHAT_OK_JSON = {
    "id": "chatcmpl_synthetic_001",
    "object": "chat.completion",
    "choices": [{"message": {"role": "assistant", "content": "synthetic"}}],
    "usage": {"prompt_tokens": 33, "completion_tokens": 7},
}


def _responses_payload() -> dict:
    """responses 形态合成请求：顶层 3 个不支持参数 + 嵌套 metadata 内 1 个。"""
    return {
        "model": _SYNTHETIC_MODEL,
        "input": "合成的测试问题",
        "stream": False,
        "temperature": 0.7,
        "top_p": 0.9,
        "max_output_tokens": 1024,
        "metadata": {"max_tokens": 9, "trace_id": "synthetic-trace"},
    }


def _chat_payload() -> dict:
    """chat/completions 形态合成请求：顶层 1 个 + messages 列表元素内 1 个。"""
    return {
        "model": _SYNTHETIC_MODEL,
        "messages": [{"role": "user", "content": "合成的测试问题", "top_p": 0.9}],
        "max_tokens": 512,
    }


def _headers(
    user_id: str = "u-synthetic-001",
    dept_id: str = "d-synthetic-001",
    client_type: str | None = None,
) -> dict[str, str]:
    """构造客户端元信息头（缺省不传 client_type，验证默认 web 归因）。"""
    headers = {"X-JTY-User-Id": user_id, "X-JTY-Dept-Id": dept_id}
    if client_type is not None:
        headers["X-JTY-Client-Type"] = client_type
    return headers


def _assert_no_unsupported_params(node: object) -> None:
    """递归断言任意层级都不再出现不支持参数（"零参数报错"的核心证据）。"""
    if isinstance(node, dict):
        for key, value in node.items():
            assert key not in UNSUPPORTED_PARAMS, f"上游仍收到不支持参数: {key}"
            _assert_no_unsupported_params(value)
    elif isinstance(node, list):
        for item in node:
            _assert_no_unsupported_params(item)


# ---------------------------------------------------------------------------
# main 模块懒加载（main import 即 Fail-Closed 校验，须先补齐合成环境变量）
# ---------------------------------------------------------------------------
def _import_main():
    """导入 main 模块（模块级 create_app 会读取 os.environ，先强制写入合成值）。"""
    os.environ[ENV_UPSTREAM_BASE_URL] = SYNTHETIC_BASE_URL
    os.environ[ENV_API_KEY] = _synthetic_api_key()
    os.environ[ENV_UPSTREAM_PROFILE] = "responses"
    import main  # 平铺导入（sys.path 已含 jty-extensions/app）

    return main


class _UpstreamStub:
    """MockTransport 上游模拟器：捕获转发请求并按脚本回放响应（本地模拟，绝不触网）。"""

    def __init__(
        self,
        responder: Callable[[httpx.Request], httpx.Response] | None = None,
    ) -> None:
        self.captured: list[httpx.Request] = []
        self._responder = responder if responder is not None else self._default_responder

    @staticmethod
    def _default_responder(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=_RESPONSES_OK_JSON)

    def as_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.captured.append(request)
        return self._responder(request)


def _build_app(
    stub: _UpstreamStub,
    profile: str = "responses",
    sink: InMemorySink | None = None,
):
    """以注入的 MockTransport 客户端与内存 Sink 构建 FastAPI 应用（绝不触网）。"""
    return _import_main().create_app(
        _synthetic_env(profile),
        sink=sink if sink is not None else InMemorySink(),
        http_client=stub.as_client(),
    )


# ---------------------------------------------------------------------------
# 一、UNSUPPORTED_PARAMS 契约与剔除纯函数
# ---------------------------------------------------------------------------
def test_unsupported_params_contract() -> None:
    """红线 8 契约：四个不支持参数的精确集合（验收 A2 同源断言）。"""
    assert set(UNSUPPORTED_PARAMS) == {"temperature", "top_p", "max_output_tokens", "max_tokens"}


def test_strip_top_level_params() -> None:
    """顶层不支持参数全部剔除，合法参数原样保留。"""
    payload = {
        "model": "m",
        "input": "x",
        "temperature": 0.7,
        "top_p": 0.9,
        "max_output_tokens": 100,
        "max_tokens": 50,
    }
    cleaned, stripped = strip_unsupported_params(payload)
    assert cleaned == {"model": "m", "input": "x"}
    assert stripped == ["temperature", "top_p", "max_output_tokens", "max_tokens"]


def test_strip_nested_payload_params() -> None:
    """嵌套 payload / metadata 内的不支持参数同样剔除，并返回带路径的剔除清单。"""
    payload = {
        "model": "m",
        "payload": {"temperature": 0.7, "input": "x"},
        "metadata": {"max_tokens": 9, "trace_id": "t"},
    }
    cleaned, stripped = strip_unsupported_params(payload)
    assert cleaned == {"model": "m", "payload": {"input": "x"}, "metadata": {"trace_id": "t"}}
    assert stripped == ["payload.temperature", "metadata.max_tokens"]


def test_strip_multiple_params_at_once() -> None:
    """多参数同时出现时一次性全部剔除。"""
    payload = {"temperature": 0.7, "max_tokens": 50, "model": "m"}
    cleaned, stripped = strip_unsupported_params(payload)
    assert cleaned == {"model": "m"}
    assert stripped == ["temperature", "max_tokens"]


def test_strip_legal_params_unaffected() -> None:
    """不含不支持参数时输出与输入完全一致（合法参数不受影响）。"""
    payload = {
        "model": "m",
        "input": [{"type": "input_text", "text": "x"}],
        "stream": True,
        "metadata": {"k": "v"},
    }
    cleaned, stripped = strip_unsupported_params(payload)
    assert cleaned == payload
    assert stripped == []


def test_strip_inside_list_elements() -> None:
    """messages 列表元素内的不支持参数同样剔除（list 递归下钻）。"""
    payload = {
        "messages": [
            {"role": "user", "content": "x", "top_p": 0.9},
            {"role": "assistant", "content": "y", "temperature": 0.3},
        ]
    }
    cleaned, stripped = strip_unsupported_params(payload)
    assert cleaned == {
        "messages": [
            {"role": "user", "content": "x"},
            {"role": "assistant", "content": "y"},
        ]
    }
    assert stripped == ["messages[0].top_p", "messages[1].temperature"]


def test_strip_does_not_mutate_input() -> None:
    """纯函数约束：入参 payload 绝不被修改。"""
    payload = {"model": "m", "temperature": 0.7, "metadata": {"max_tokens": 9}}
    snapshot = copy.deepcopy(payload)
    cleaned, _ = strip_unsupported_params(payload)
    assert payload == snapshot
    assert "temperature" not in cleaned


# ---------------------------------------------------------------------------
# 二、Token 用量提取
# ---------------------------------------------------------------------------
def test_extract_usage_chat_shape() -> None:
    """chat/completions 形态：prompt_tokens / completion_tokens。"""
    assert extract_usage({"usage": {"prompt_tokens": 11, "completion_tokens": 7}}) == (11, 7)


def test_extract_usage_responses_shape() -> None:
    """responses 形态：input_tokens / output_tokens 同样可提取。"""
    assert extract_usage({"usage": {"input_tokens": 120, "output_tokens": 45}}) == (120, 45)


def test_extract_usage_missing_or_invalid() -> None:
    """缺字段 / 非数值 / bool / 负数一律按 (0, 0) 兜底，绝不阻断代理主链路。"""
    assert extract_usage(None) == (0, 0)
    assert extract_usage({}) == (0, 0)
    assert extract_usage({"usage": None}) == (0, 0)
    assert extract_usage({"usage": {"prompt_tokens": "12"}}) == (0, 0)
    assert extract_usage({"usage": {"prompt_tokens": True}}) == (0, 0)
    assert extract_usage({"usage": {"prompt_tokens": -5}}) == (0, 0)


# ---------------------------------------------------------------------------
# 三、配置加载（Fail-Closed）
# ---------------------------------------------------------------------------
def test_resolve_upstream_path() -> None:
    assert resolve_upstream_path("responses") == "/responses"
    assert resolve_upstream_path("chat_completions") == "/chat/completions"
    with pytest.raises(ProxyConfigError):
        resolve_upstream_path("grpc")


def test_load_settings_success() -> None:
    env = _synthetic_env()
    env[ENV_UPSTREAM_BASE_URL] = SYNTHETIC_BASE_URL + "/"  # 末尾斜杠应被去除
    env[ENV_TIMEOUT_SECONDS] = "7.5"
    loaded = load_settings(env)
    assert loaded.upstream_base_url == SYNTHETIC_BASE_URL
    assert loaded.profile == "responses"
    assert loaded.timeout_seconds == 7.5
    assert loaded.api_key == _synthetic_api_key()
    # 未提供超时变量时取默认值
    assert load_settings(_synthetic_env()).timeout_seconds == DEFAULT_TIMEOUT_SECONDS


@pytest.mark.parametrize(
    "drop_env_name",
    [ENV_UPSTREAM_BASE_URL, ENV_API_KEY, ENV_UPSTREAM_PROFILE],
)
def test_load_settings_missing_required_vars(drop_env_name: str) -> None:
    """缺任一关键环境变量 → ProxyConfigError（Fail-Closed，红线 7）。"""
    env = _synthetic_env()
    env.pop(drop_env_name)
    with pytest.raises(ProxyConfigError, match=drop_env_name):
        load_settings(env)


def test_load_settings_invalid_profile() -> None:
    env = _synthetic_env(profile="grpc")
    with pytest.raises(ProxyConfigError, match="允许值"):
        load_settings(env)


def test_load_settings_invalid_base_url() -> None:
    env = _synthetic_env()
    env[ENV_UPSTREAM_BASE_URL] = "ftp://shudao-synthetic.invalid/v1"
    with pytest.raises(ProxyConfigError, match="http"):
        load_settings(env)
    env[ENV_UPSTREAM_BASE_URL] = "   "
    with pytest.raises(ProxyConfigError, match="JTY_MODEL_UPSTREAM_BASE_URL"):
        load_settings(env)


def test_load_settings_invalid_timeout() -> None:
    env = _synthetic_env()
    env[ENV_TIMEOUT_SECONDS] = "abc"
    with pytest.raises(ProxyConfigError, match="数字"):
        load_settings(env)
    env[ENV_TIMEOUT_SECONDS] = "-1"
    with pytest.raises(ProxyConfigError, match="大于 0"):
        load_settings(env)


def test_settings_repr_masks_api_key() -> None:
    """红线 7：repr 必须掩码，密钥绝不外泄到日志/调试输出。"""
    loaded = load_settings(_synthetic_env())
    rendered = repr(loaded)
    assert "***" in rendered
    assert _synthetic_api_key() not in rendered


# ---------------------------------------------------------------------------
# 四、用量落账协议与实现
# ---------------------------------------------------------------------------
def test_validate_client_type() -> None:
    """client_type 口径：web / desktop_chat / desktop_work / smart_query 合法，其余拒绝。"""
    for client_type in sorted(VALID_CLIENT_TYPES):
        assert validate_client_type(client_type) == client_type
    with pytest.raises(ValueError, match="client_type"):
        validate_client_type("hacker")


def test_in_memory_sink_records_fields() -> None:
    sink = InMemorySink()
    sink.record(
        user_id="u-synthetic-001",
        dept_id="d-synthetic-001",
        client_type="smart_query",
        model_name=_SYNTHETIC_MODEL,
        prompt_tokens=10,
        completion_tokens=3,
        latency_ms=88,
        status_code=200,
    )
    assert len(sink.records) == 1
    record = sink.records[0]
    assert isinstance(record, UsageRecord)
    assert record.user_id == "u-synthetic-001"
    assert record.dept_id == "d-synthetic-001"
    assert record.client_type == "smart_query"
    assert record.model_name == _SYNTHETIC_MODEL
    assert record.prompt_tokens == 10
    assert record.completion_tokens == 3
    assert record.latency_ms == 88
    assert record.status_code == 200
    # 位置参数形态调用（验证与 UsageLogSink 协议签名一致）
    sink.record("u2", "d2", "web", _SYNTHETIC_MODEL, 1, 2, 3, 200)
    assert len(sink.records) == 2


def test_in_memory_sink_rejects_bad_client_type() -> None:
    sink = InMemorySink()
    with pytest.raises(ValueError, match="client_type"):
        sink.record(
            user_id="u",
            dept_id="d",
            client_type="hacker",
            model_name="m",
            prompt_tokens=0,
            completion_tokens=0,
            latency_ms=0,
            status_code=400,
        )
    assert sink.records == ()


def test_async_usage_logger_record() -> None:
    """异步封装：asyncio.to_thread 路径（非 FastAPI 场景）正确落账。"""
    sink = InMemorySink()
    recorder = AsyncUsageLogger(sink)
    asyncio.run(
        recorder.record(
            user_id="u",
            dept_id="d",
            client_type="web",
            model_name="m",
            prompt_tokens=5,
            completion_tokens=6,
            latency_ms=7,
            status_code=200,
        )
    )
    assert len(sink.records) == 1
    assert sink.records[0].prompt_tokens == 5
    assert sink.records[0].completion_tokens == 6


# ---------------------------------------------------------------------------
# 五、应用装配（Fail-Closed 与路由）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "drop_env_name",
    [ENV_UPSTREAM_BASE_URL, ENV_API_KEY, ENV_UPSTREAM_PROFILE],
)
def test_create_app_missing_env_fail_closed(drop_env_name: str) -> None:
    """create_app 缺关键环境变量即抛错：应用创建失败 = 启动失败（Fail-Closed）。"""
    env = _synthetic_env()
    env.pop(drop_env_name)
    with pytest.raises(ProxyConfigError, match=drop_env_name):
        _import_main().create_app(env)


def test_main_import_fail_closed_without_env() -> None:
    """子进程回归：无关键环境变量时 import main 必须失败（import 即 Fail-Closed）。"""
    filtered_env = {
        key: value
        for key, value in os.environ.items()
        if not key.startswith("JTY_MODEL")
    }
    code = f"import sys; sys.path.insert(0, r'{_APP_DIR}'); import main"
    # 显式指定子进程 IO 编码：Windows 默认 cp936/gbk 会把子进程 stderr 中的
    # 非 ASCII 字节解码成 UnicodeDecodeError，导致 proc.stderr 变 None，
    # 断言行抛 TypeError 而非预期的 ProxyConfigError 匹配失败。
    # 同时显式注入 PYTHONIOENCODING，确保子进程写出侧即产出 UTF-8 字节。
    child_env = dict(filtered_env)
    child_env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.run(
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=child_env,
        timeout=60,
    )
    assert proc.returncode != 0, f"缺配置时 import main 不应成功\nstdout: {proc.stdout}"
    assert "ProxyConfigError" in proc.stderr
    assert "JTY_MODEL" in proc.stderr


def test_app_routes_registered() -> None:
    """双 Profile 路由 + 存活探针全部注册。"""
    app = _import_main().create_app(_synthetic_env())
    paths = {getattr(route, "path", "") for route in app.routes}
    assert {"/healthz", "/v1/chat/completions", "/v1/responses"} <= paths


def test_healthz_no_secret_echo() -> None:
    """存活探针只回显非敏感字段；合成密钥绝不出现（红线 7）。"""
    stub = _UpstreamStub()
    app = _build_app(stub)
    with TestClient(app) as client:
        resp = client.get("/healthz")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["profile"] == "responses"
    assert _synthetic_api_key() not in resp.text


# ---------------------------------------------------------------------------
# 六、双 Profile 转发与用量落账（MockTransport 本地模拟）
# ---------------------------------------------------------------------------
def test_responses_profile_happy_path_strips_and_logs() -> None:
    """responses 全链路：剔除 → 转发 → 透传 → 用量落账（缺省端类型归因 web）。"""
    stub = _UpstreamStub()
    sink = InMemorySink()
    app = _build_app(stub, sink=sink)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/responses", json=_responses_payload(), headers=_headers()
        )

    assert resp.status_code == 200
    assert resp.json() == _RESPONSES_OK_JSON
    assert resp.headers["content-type"] == "application/json"
    # 红线 7：密钥绝不出现在响应头/响应体
    assert "authorization" not in {key.lower() for key in resp.headers.keys()}
    assert _synthetic_api_key() not in resp.text
    # 剔除回显头（仅参数名）：顶层 3 个 + 嵌套 1 个
    assert (
        resp.headers["x-jty-stripped-params"]
        == "temperature,top_p,max_output_tokens,metadata.max_tokens"
    )
    # 上游收到的请求：路径 / Bearer 鉴权头 / 零不支持参数的 payload
    assert len(stub.captured) == 1
    upstream_request = stub.captured[0]
    assert upstream_request.url.path == "/v1/responses"
    assert upstream_request.headers["authorization"] == f"Bearer {_synthetic_api_key()}"
    upstream_payload = json.loads(upstream_request.content)
    _assert_no_unsupported_params(upstream_payload)
    assert upstream_payload["model"] == _SYNTHETIC_MODEL
    assert upstream_payload["metadata"] == {"trace_id": "synthetic-trace"}
    # 用量落账：responses 形态 input/output tokens 正确归因
    assert len(sink.records) == 1
    record = sink.records[0]
    assert record.user_id == "u-synthetic-001"
    assert record.dept_id == "d-synthetic-001"
    assert record.client_type == "web"
    assert record.model_name == _SYNTHETIC_MODEL
    assert (record.prompt_tokens, record.completion_tokens) == (120, 45)
    assert record.status_code == 200
    assert record.latency_ms >= 0


def test_chat_completions_profile_happy_path() -> None:
    """chat/completions 全链路：列表元素内参数剔除 + chat 形态用量字段提取。"""
    stub = _UpstreamStub(
        responder=lambda request: httpx.Response(200, json=_CHAT_OK_JSON)
    )
    sink = InMemorySink()
    app = _build_app(stub, profile="chat_completions", sink=sink)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/chat/completions", json=_chat_payload(), headers=_headers()
        )

    assert resp.status_code == 200
    assert resp.json() == _CHAT_OK_JSON
    assert len(stub.captured) == 1
    upstream_request = stub.captured[0]
    assert upstream_request.url.path == "/v1/chat/completions"
    upstream_payload = json.loads(upstream_request.content)
    _assert_no_unsupported_params(upstream_payload)
    assert upstream_payload["messages"] == [{"role": "user", "content": "合成的测试问题"}]
    assert resp.headers["x-jty-stripped-params"] == "messages[0].top_p,max_tokens"
    record = sink.records[0]
    assert (record.prompt_tokens, record.completion_tokens) == (33, 7)
    assert record.status_code == 200


def test_profile_mismatch_rejected_fail_closed() -> None:
    """请求形态与上游 Profile 不一致 → 400 Fail-Closed，绝不转发错误形态给上游。"""
    stub = _UpstreamStub()
    sink = InMemorySink()
    app = _build_app(stub, profile="responses", sink=sink)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/chat/completions", json=_chat_payload(), headers=_headers()
        )
    assert resp.status_code == 400
    assert "不一致" in resp.json()["status_message"]
    assert stub.captured == []
    assert [item.status_code for item in sink.records] == [400]


def test_client_metadata_headers_attributed() -> None:
    """X-JTY-* 元信息头正确归因到用量流水（端类型 desktop_chat）。"""
    stub = _UpstreamStub()
    sink = InMemorySink()
    app = _build_app(stub, sink=sink)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/responses",
            json={"model": _SYNTHETIC_MODEL, "input": "x"},
            headers=_headers(
                user_id="u-synthetic-002",
                dept_id="d-synthetic-002",
                client_type="desktop_chat",
            ),
        )
    assert resp.status_code == 200
    record = sink.records[0]
    assert record.user_id == "u-synthetic-002"
    assert record.dept_id == "d-synthetic-002"
    assert record.client_type == "desktop_chat"
    assert record.model_name == _SYNTHETIC_MODEL


def test_invalid_client_type_rejected() -> None:
    """非法端类型 → 400 且不转发、不落账（审计口径必须干净）。"""
    stub = _UpstreamStub()
    sink = InMemorySink()
    app = _build_app(stub, sink=sink)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/responses",
            json={"model": _SYNTHETIC_MODEL, "input": "x"},
            headers=_headers(client_type="hacker"),
        )
    assert resp.status_code == 400
    assert "X-JTY-Client-Type" in resp.json()["status_message"]
    assert stub.captured == []
    assert sink.records == ()


def test_upstream_500_passthrough_and_log() -> None:
    """上游 5xx 原样透传，并以真实状态码落账（0 Token）。"""
    stub = _UpstreamStub(
        responder=lambda request: httpx.Response(
            500, json={"error": "synthetic upstream failure"}
        )
    )
    sink = InMemorySink()
    app = _build_app(stub, sink=sink)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/responses",
            json={"model": _SYNTHETIC_MODEL, "input": "x"},
            headers=_headers(),
        )
    assert resp.status_code == 500
    assert resp.json() == {"error": "synthetic upstream failure"}
    assert _synthetic_api_key() not in resp.text
    record = sink.records[0]
    assert record.status_code == 500
    assert (record.prompt_tokens, record.completion_tokens) == (0, 0)


def _raise_timeout_responder(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectTimeout("synthetic upstream timeout")


def test_upstream_timeout_maps_504() -> None:
    """上游超时 → 504 且落账（含已消耗耗时）。"""
    stub = _UpstreamStub(responder=_raise_timeout_responder)
    sink = InMemorySink()
    app = _build_app(stub, sink=sink)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/responses",
            json={"model": _SYNTHETIC_MODEL, "input": "x"},
            headers=_headers(),
        )
    assert resp.status_code == 504
    assert "超时" in resp.json()["status_message"]
    record = sink.records[0]
    assert record.status_code == 504
    assert record.latency_ms >= 0
    assert (record.prompt_tokens, record.completion_tokens) == (0, 0)


def _raise_connect_error_responder(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("synthetic connect failure")


def test_upstream_connect_error_maps_502() -> None:
    """上游连接失败 → 502 且落账。"""
    stub = _UpstreamStub(responder=_raise_connect_error_responder)
    sink = InMemorySink()
    app = _build_app(stub, sink=sink)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/responses",
            json={"model": _SYNTHETIC_MODEL, "input": "x"},
            headers=_headers(),
        )
    assert resp.status_code == 502
    assert "连接失败" in resp.json()["status_message"]
    record = sink.records[0]
    assert record.status_code == 502


def _sse_responder(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        content='data: {"synthetic": true}\n\n',
        headers={"content-type": "text/event-stream"},
    )


def test_sse_passthrough_zero_usage() -> None:
    """SSE 流式响应原样透传；分片聚合计量留 Phase 1C（当前按 0 Token 兜底落账）。"""
    stub = _UpstreamStub(responder=_sse_responder)
    sink = InMemorySink()
    app = _build_app(stub, sink=sink)
    with TestClient(app) as client:
        resp = client.post(
            "/v1/responses",
            json={"model": _SYNTHETIC_MODEL, "input": "x", "stream": True},
            headers=_headers(),
        )
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/event-stream")
    assert resp.text == 'data: {"synthetic": true}\n\n'
    record = sink.records[0]
    assert record.status_code == 200
    assert (record.prompt_tokens, record.completion_tokens) == (0, 0)


# ---------------------------------------------------------------------------
# 七、DDL 契约（deploy/sql/01_jty_llm_usage_log.sql）
# ---------------------------------------------------------------------------
def test_usage_log_ddl_contract() -> None:
    """DDL 与派单契约逐项对齐：表名 / 引擎 / 字符集 / 列 / 默认值 / 双索引。"""
    sql_path = (
        Path(__file__).resolve().parents[1] / "deploy" / "sql" / "01_jty_llm_usage_log.sql"
    )
    sql = sql_path.read_text(encoding="utf-8")
    lowered = sql.lower()
    for fragment in (
        "create table if not exists jty_llm_usage_log",
        "engine=innodb",
        "charset=utf8mb4",
        "collate=utf8mb4_unicode_ci",
        "bigint",
        "auto_increment",
        "primary key",
        "user_id",
        "dept_id",
        "client_type",
        "varchar(16)",
        "model_name",
        "varchar(128)",
        "prompt_tokens",
        "completion_tokens",
        "latency_ms",
        "status_code",
        "smallint",
        "default 200",
        "created_at",
        "idx_created_dept (created_at, dept_id)",
        "idx_user_model (user_id, model_name)",
    ):
        assert fragment in lowered, f"DDL 缺少契约要素: {fragment}"
