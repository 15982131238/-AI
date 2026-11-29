# -*- coding: utf-8 -*-
"""tests/test_routers_mount.py —— Phase 1B · 分支 D · 路由挂载与契约用例。

覆盖四项验收：

- **D-1 路由挂载**：两个 router 的 prefix 逐字等于契约 C8 的字面量
  （``/api/v1/kb/pdf`` 与 ``/api/v1/kb/sse``）；``create_app()`` 之后
  两条路由已真实挂载，且 Phase 1A 的 proxy 路由（``/healthz`` /
  ``/v1/chat/completions`` / ``/v1/responses``）**未被破坏**。
- **契约 C4 / C5**：``pages`` 端点恒返回三键（总控裁决 J10）；
  ``chunk`` 端点保持表格/标题块整块不切断（C5）。
- **Fail-Closed**：非法入参（非 JSON / 非对象 / 空体 / 规格越界）一律 **400**，
  绝不静默纠正；healthz 只回显非敏感字段。
- **D-3 顶层名污染自检**：用**合成污染样本**反向验证
  ``tests/conftest.py`` 的污染判定**确实可失败**（避免自检退化成
  "永远通过"的空断言），并验证标准库同名模块**不误报**。

导入纪律：
- 被测的 ``main`` 模块一律以 ``importlib.util.spec_from_file_location``
  固定唯一模块名加载（``jty_routers_mount_main``），**绝不**向 pytest 进程
  注入 ``main`` / ``json`` / ``yaml`` / ``time`` 等通用顶层名；
- ``routers.*`` 与 ``kb_sync.*`` 为本仓专有包名（非通用名），按生产路径平铺导入。

红线对应：
- 红线 7：本文件不含任何真实密钥 / 内网地址 / 真实工程数据，
  上游地址一律使用 RFC 2606 保留的 ``.invalid`` 域，密钥为运行时拼接的合成值。
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# 路径常量（与 tests/conftest.py 提供的统一注入点保持一致）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = (REPO_ROOT / "jty-extensions" / "app").resolve()
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

#: ``main`` 模块的唯一私有模块名（绝不占用通用顶层名 ``main``）
_MAIN_MODULE_NAME = "jty_routers_mount_main"

#: 契约 C8 的 prefix 字面量（逐字断言，容不得半分偏差）
PDF_ROUTER_PREFIX = "/api/v1/kb/pdf"
SSE_ROUTER_PREFIX = "/api/v1/kb/sse"

#: 环境变量名常量取自 proxy 模块（避免在本文件内出现"名 = 字面密钥"形态）
from jty_model_proxy import (  # noqa: E402
    ENV_API_KEY,
    ENV_UPSTREAM_BASE_URL,
    ENV_UPSTREAM_PROFILE,
)

# ---------------------------------------------------------------------------
# 合成测试数据（100% Synthetic；上游域名用 RFC 2606 保留域，绝不触网）
# ---------------------------------------------------------------------------
SYNTHETIC_BASE_URL = "https://kb-gateway.synthetic.invalid/v1"


def _synthetic_credential() -> str:
    """构造合成凭据（运行时拼接，不以字面量形态出现在源码中）。"""
    return "sk-synthetic-" + "3f9a2b" * 8


def _synthetic_event_data(asset_id: str) -> dict[str, str]:
    """构造符合契约 C6 的合成事件载荷。"""
    return {
        "asset_id": asset_id,
        "asset_type": "document",
        "title": f"合成标题-{asset_id}",
        "updated_at": "2026-11-29T12:00:00+08:00",
    }


# ---------------------------------------------------------------------------
# 被测模块加载
# ---------------------------------------------------------------------------
def _load_main_module() -> types.ModuleType:
    """以唯一私有模块名加载 ``main``（模块级 ``create_app()`` 需先备好合成 env）。"""
    os.environ[ENV_UPSTREAM_BASE_URL] = SYNTHETIC_BASE_URL
    os.environ[ENV_API_KEY] = _synthetic_credential()
    os.environ[ENV_UPSTREAM_PROFILE] = "responses"
    spec = importlib.util.spec_from_file_location(
        _MAIN_MODULE_NAME, str(APP_DIR / "main.py")
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MAIN_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def main_module() -> types.ModuleType:
    """``main`` 模块（模块级夹具，全组用例共用一次加载）。"""
    return _load_main_module()


@pytest.fixture
def client(main_module: types.ModuleType):
    """挂载了两个 router 的 FastAPI 测试客户端。"""
    app = main_module.create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture(scope="module")
def pdf_router_module() -> types.ModuleType:
    """``routers.pdf_pipeline`` 模块（专有包名，按生产路径平铺导入）。"""
    return importlib.import_module("routers.pdf_pipeline")


@pytest.fixture(scope="module")
def sse_router_module() -> types.ModuleType:
    """``routers.kb_sync`` 模块（专有包名，按生产路径平铺导入）。"""
    return importlib.import_module("routers.kb_sync")


# ---------------------------------------------------------------------------
# D-1：prefix 字面量与挂载
# ---------------------------------------------------------------------------
def test_pdf_router_prefix_is_literal() -> None:
    """契约 C8：PDF router 的 prefix 逐字等于 ``/api/v1/kb/pdf``。"""
    module = importlib.import_module("routers.pdf_pipeline")
    assert module.ROUTER_PREFIX == PDF_ROUTER_PREFIX
    assert module.router.prefix == PDF_ROUTER_PREFIX


def test_sse_router_prefix_is_literal() -> None:
    """契约 C8：SSE router 的 prefix 逐字等于 ``/api/v1/kb/sse``。"""
    module = importlib.import_module("routers.kb_sync")
    assert module.ROUTER_PREFIX == SSE_ROUTER_PREFIX
    assert module.router.prefix == SSE_ROUTER_PREFIX


def test_routers_package_exports_only_expected_names() -> None:
    """``routers`` 包不得有导入副作用，只暴露两个子模块名。"""
    package = importlib.import_module("routers")
    assert package.__all__ == ["kb_sync", "pdf_pipeline"]


def test_create_app_registers_kb_router_paths(client: TestClient) -> None:
    """D-1：``create_app()`` 之后两个 router 的端点已真实挂载。"""
    paths = {route.path for route in client.app.routes}
    expected = {
        f"{PDF_ROUTER_PREFIX}/pages",
        f"{PDF_ROUTER_PREFIX}/healthz",
        f"{PDF_ROUTER_PREFIX}/chunk",
        f"{SSE_ROUTER_PREFIX}/events",
        f"{SSE_ROUTER_PREFIX}/healthz",
    }
    assert expected <= paths, f"缺失挂载路径：{sorted(expected - paths)}"


def test_phase1a_proxy_routes_preserved(client: TestClient) -> None:
    """D-1：Phase 1A 的 proxy 路由与存活探针**未被改动**。"""
    paths = {route.path for route in client.app.routes}
    assert {"/healthz", "/v1/chat/completions", "/v1/responses"} <= paths


# ---------------------------------------------------------------------------
# 契约 C4：按页路由
# ---------------------------------------------------------------------------
def test_pdf_pages_returns_three_kind_keys(client: TestClient) -> None:
    """契约 C4 + 裁决 J10：输出恒含 DIGITAL / LAYOUT / SCANNED 三键。"""
    payload = {
        "pages": [
            {"page_index": 0, "char_count": 1200, "text_layer_ratio": 0.92},
            {"page_index": 1, "char_count": 80, "text_layer_ratio": 0.10},
            {"page_index": 2, "char_count": 0, "text_layer_ratio": 0.0},
        ]
    }
    response = client.request(
        "GET",
        f"{PDF_ROUTER_PREFIX}/pages",
        content=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == {"DIGITAL", "LAYOUT", "SCANNED"}
    assert data["DIGITAL"] == [0]
    assert data["LAYOUT"] == [1]
    assert data["SCANNED"] == [2]


def test_pdf_pages_accepts_specs_alias(client: TestClient) -> None:
    """``specs`` 为兼容别名，行为与 ``pages`` 一致。"""
    payload = {"specs": [{"page_index": 7, "char_count": 0, "text_layer_ratio": 0.0}]}
    response = client.request(
        "GET",
        f"{PDF_ROUTER_PREFIX}/pages",
        content=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["SCANNED"] == [7]


@pytest.mark.parametrize(
    "raw_body",
    [
        pytest.param(b"not-json", id="非 JSON"),
        pytest.param(b"[1, 2, 3]", id="非对象（数组）"),
        pytest.param(b'"just-a-string"', id="非对象（标量）"),
        pytest.param(b"", id="空体"),
    ],
)
def test_pdf_pages_rejects_invalid_body_with_400(client: TestClient, raw_body: bytes) -> None:
    """Fail-Closed：非法请求体一律 400（绝不 422、绝不静默纠正）。"""
    response = client.request(
        "GET",
        f"{PDF_ROUTER_PREFIX}/pages",
        content=raw_body,
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400, response.text


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param({}, id="缺 pages"),
        pytest.param({"pages": "not-a-list"}, id="pages 非数组"),
        pytest.param({"pages": [{"page_index": -1}]}, id="page_index 越界"),
        pytest.param({"pages": [{"page_index": 0, "text_layer_ratio": 1.5}]}, id="比率越界"),
        pytest.param({"pages": [{"page_index": 0, "kind": "NOT_A_KIND"}]}, id="kind 非法"),
        pytest.param({"pages": ["not-an-object"]}, id="页规格非对象"),
    ],
)
def test_pdf_pages_rejects_invalid_specs_with_400(client: TestClient, payload: dict) -> None:
    """Fail-Closed：规格越界 / 缺字段 / 非法枚举一律 400。"""
    response = client.request(
        "GET",
        f"{PDF_ROUTER_PREFIX}/pages",
        content=json.dumps(payload).encode("utf-8"),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400, response.text


# ---------------------------------------------------------------------------
# 契约 C5：结构保护分块
# ---------------------------------------------------------------------------
def test_pdf_chunk_preserves_table_block_whole(client: TestClient) -> None:
    """契约 C5：表格块整块保留，绝不切断。"""
    table_text = "列A|列B\n" + "值1|值2\n" * 3
    payload = {
        "text": "页级全文",
        "blocks": [
            {
                "block_type": "table",
                "text": table_text,
                "bbox": [10, 20, 900, 400],
                "page_index": 0,
            }
        ],
    }
    response = client.post(
        f"{PDF_ROUTER_PREFIX}/chunk", json=payload
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["count"] == 1
    chunk = data["chunks"][0]
    assert chunk["text"] == table_text
    assert chunk["block_type"] == "table"
    assert chunk["bbox"] == [10, 20, 900, 400]
    assert chunk["page_index"] == 0


def test_pdf_chunk_rejects_cross_page_block(client: TestClient) -> None:
    """Fail-Closed：声明跨页的块一律 400（分块绝不跨页）。"""
    payload = {
        "text": "页级全文",
        "blocks": [
            {
                "block_type": "paragraph",
                "text": "跨页内容",
                "page_indices": [0, 1],
            }
        ],
    }
    response = client.post(f"{PDF_ROUTER_PREFIX}/chunk", json=payload)
    assert response.status_code == 400, response.text


def test_pdf_chunk_rejects_invalid_body_with_400(client: TestClient) -> None:
    """Fail-Closed：chunk 请求体非 JSON / 非对象一律 400。"""
    response = client.post(
        f"{PDF_ROUTER_PREFIX}/chunk",
        content=b"not-json",
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 400, response.text


# ---------------------------------------------------------------------------
# healthz：只回显非敏感字段
# ---------------------------------------------------------------------------
def test_pdf_healthz_echoes_only_contract_constants(client: TestClient) -> None:
    """存活探针只回显契约常量与页型枚举，绝不回显密钥 / 上游地址。"""
    response = client.get(f"{PDF_ROUTER_PREFIX}/healthz")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "ok"
    assert data["page_kinds"] == ["DIGITAL", "LAYOUT", "SCANNED"]
    assert data["bbox_coordinate_max"] == 1000
    assert data["max_quote_chars"] == 300
    body = response.text.lower()
    for forbidden in ("api_key", "apikey", "secret", "token", "kb-gateway", ".invalid"):
        assert forbidden not in body


def test_sse_healthz_echoes_only_event_contract(client: TestClient) -> None:
    """SSE 存活探针只回显事件类型与计数，绝不回显敏感信息。"""
    response = client.get(f"{SSE_ROUTER_PREFIX}/healthz")
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["status"] == "ok"
    assert data["event_types"] == [
        "kb.asset.added",
        "kb.asset.updated",
        "kb.asset.removed",
    ]
    assert isinstance(data["subscriber_count"], int)
    assert isinstance(data["snapshot_size"], int)
    body = response.text.lower()
    for forbidden in ("api_key", "apikey", "secret", "token", ".invalid"):
        assert forbidden not in body


# ---------------------------------------------------------------------------
# 契约 C6 / C7：SSE 帧与断线续传
# ---------------------------------------------------------------------------
def test_sse_events_stream_emits_standard_frames(
    client: TestClient, sse_router_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """SSE 端点按契约 C6 吐标准帧（event / data / id 三行 + 空行结尾）。"""
    broker = sse_router_module.KbEventBroker()
    monkeypatch.setattr(sse_router_module, "_BROKER", broker)
    broker.publish(
        sse_router_module.KbEvent(
            event="kb.asset.added", data=_synthetic_event_data("a-1")
        )
    )
    response = client.get(f"{SSE_ROUTER_PREFIX}/events?max_events=1&timeout=5")
    assert response.status_code == 200, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    body = response.text
    assert "event: kb.asset.added" in body
    assert "data: " in body
    assert "id: kb-000001" in body
    assert body.endswith("\n\n")


def test_sse_events_resumes_after_last_event_id(
    client: TestClient, sse_router_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """断线续传：``Last-Event-ID`` 锚点之后的事件才推送，锚点本身不重发。"""
    broker = sse_router_module.KbEventBroker()
    monkeypatch.setattr(sse_router_module, "_BROKER", broker)
    broker.publish(
        sse_router_module.KbEvent(
            event="kb.asset.added", data=_synthetic_event_data("a-1")
        )
    )
    broker.publish(
        sse_router_module.KbEvent(
            event="kb.asset.updated", data=_synthetic_event_data("a-1")
        )
    )
    response = client.get(
        f"{SSE_ROUTER_PREFIX}/events?max_events=1&timeout=5",
        headers={"Last-Event-ID": "kb-000001"},
    )
    assert response.status_code == 200, response.text
    body = response.text
    assert "event: kb.asset.updated" in body
    assert "kb.asset.added" not in body


def test_sse_events_rejects_invalid_query_with_400(client: TestClient) -> None:
    """Fail-Closed：非法查询参数一律 400。"""
    response = client.get(f"{SSE_ROUTER_PREFIX}/events?max_events=abc")
    assert response.status_code == 400, response.text


# ---------------------------------------------------------------------------
# D-3：顶层名污染自检的"可失败"反向验证
# ---------------------------------------------------------------------------
def test_pollution_detector_flags_repo_owned_generic_module(
    generic_pollution_detector,
) -> None:
    """反向验证：合成污染样本**必须**被检出（自检确实可失败，不是空断言）。"""
    fake = types.ModuleType("main")
    fake.__file__ = str(APP_DIR / "main.py")
    hits = generic_pollution_detector(names=("main",), namespace={"main": fake})
    assert len(hits) == 1
    assert hits[0][0] == "main"
    assert hits[0][1].endswith("main.py")


def test_pollution_detector_ignores_stdlib_modules(generic_pollution_detector) -> None:
    """标准库同名模块（``json`` / ``time``）**不得**被误判为污染。"""
    namespace = {
        name: importlib.import_module(name) for name in ("json", "time")
    }
    hits = generic_pollution_detector(names=("json", "time"), namespace=namespace)
    assert hits == []


def test_current_pytest_process_has_no_generic_pollution(generic_pollution_detector) -> None:
    """当前 pytest 进程顶层命名空间不得含本仓来源的通用名（``main`` 已被守卫收敛）。"""
    assert generic_pollution_detector() == []
