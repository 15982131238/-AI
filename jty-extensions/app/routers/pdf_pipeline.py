# -*- coding: utf-8 -*-
"""routers.pdf_pipeline —— 知识库 PDF 流水线路由（Phase 1B · 分支 D · 契约 C8）。

薄挂载层：只把分支 A 已闭环的三级 PDF 流水线（按页路由 / 结构保护分块）
暴露为 HTTP 端点，**不含任何解析实现**。

端点（prefix 恰为 ``/api/v1/kb/pdf``）：

- ``GET  /api/v1/kb/pdf/pages``
  入参为逐页规格（``PageSpec`` 可序列化形态），出参为按页路由决策结果，
  形如 ``{"DIGITAL": [0, 1], "LAYOUT": [2], "SCANNED": [3]}``；
  请求体非法（非 JSON / 非对象 / 规格越界）一律 **400 Fail-Closed**。
- ``GET  /api/v1/kb/pdf/healthz``
  存活探针：只回显非敏感字段（契约常量与页型枚举），**绝不**回显密钥 / 上游地址。
- ``POST /api/v1/kb/pdf/chunk``
  结构保护分块：表格块与标题块整块保留，绝不切断（契约 C5）。

跨分支契约：
- C1/C2：``pdf_pipeline.contracts.PageKind`` / ``PageSpec``；
- C4：``pdf_pipeline.router.route_pages``（输出恒含三个键，见总控裁决 J10）；
- C5：``pdf_pipeline.chunker.chunk_by_structure``。

红线对应：
- 红线 2（PDF 解析许可）：本层**不引入**任何解析器，仅调用分支 A 的决策/分块纯函数；
- 红线 5（红框溯源）：``bbox`` 为 0–1000 归一化整数元组，``quote`` ≤ 300 字符
  （契约常量 ``BBOX_COORDINATE_MAX`` / ``MAX_QUOTE_CHARS`` 由本层回显给前端对齐）；
- 红线 7（仓库安全）：本层不含密钥 / 内网地址 / 真实工程数据；非法入参一律 400。
"""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request

try:  # 包内运行（uvicorn app.main:app）
    from ..pdf_pipeline.chunker import chunk_by_structure
    from ..pdf_pipeline.contracts import (
        BBOX_COORDINATE_MAX,
        MAX_QUOTE_CHARS,
        PAGE_KIND_ORDER,
        PageKind,
        PageSpec,
    )
    from ..pdf_pipeline.router import route_pages
except ImportError:  # 平铺运行（sys.path.insert(0, 'jty-extensions/app')）
    from pdf_pipeline.chunker import chunk_by_structure
    from pdf_pipeline.contracts import (
        BBOX_COORDINATE_MAX,
        MAX_QUOTE_CHARS,
        PAGE_KIND_ORDER,
        PageKind,
        PageSpec,
    )
    from pdf_pipeline.router import route_pages

#: 本路由前缀（契约 C8：必须恰为 /api/v1/kb/pdf）
ROUTER_PREFIX = "/api/v1/kb/pdf"

router = APIRouter(prefix=ROUTER_PREFIX, tags=["kb-pdf"])

#: 请求体中承载逐页规格的键（``pages`` 为主，``specs`` 为兼容别名）
_PAGE_LIST_KEYS: tuple[str, ...] = ("pages", "specs")


# ---------------------------------------------------------------------------
# 入参解析（Fail-Closed：任何非法形态一律 400，绝不静默纠正）
# ---------------------------------------------------------------------------
def _bad_request(message: str) -> HTTPException:
    """统一 400 错误（中文语义；不含任何敏感信息）。"""
    return HTTPException(status_code=400, detail=message)


async def _read_json_object(request: Request) -> dict[str, Any]:
    """读取并校验请求体必须是**合法 JSON 对象**。

    非 JSON / 非对象（数组、标量、空体）一律 400 Fail-Closed。
    """
    raw = await request.body()
    if not raw:
        raise _bad_request("请求体不能为空：必须提供合法的 JSON 对象")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _bad_request(f"请求体必须是合法 JSON 对象：{type(exc).__name__}") from exc
    if not isinstance(payload, dict):
        raise _bad_request("请求体必须是 JSON 对象（dict）")
    return payload


def _extract_page_list(payload: dict[str, Any]) -> list[Any]:
    """取出逐页规格列表（``pages`` / ``specs``），缺失或非列表一律 400。"""
    for key in _PAGE_LIST_KEYS:
        if key in payload:
            value = payload[key]
            if not isinstance(value, list):
                raise _bad_request(f"{key} 必须是数组")
            return value
    raise _bad_request("请求体必须包含 pages 数组（逐页特征规格）")


def _as_int(value: Any, field: str, *, default: int | None = None) -> int:
    """取整数（布尔不视作整数；缺失时用缺省值）。"""
    if value is None:
        if default is None:
            raise _bad_request(f"{field} 不能为空")
        return default
    if isinstance(value, bool) or not isinstance(value, int):
        raise _bad_request(f"{field} 必须是整数")
    return value


def _build_page_spec(raw: Any, index: int) -> PageSpec:
    """把一条 JSON 记录构造成 :class:`PageSpec`（非法取值 → 400）。"""
    if not isinstance(raw, dict):
        raise _bad_request(f"pages[{index}] 必须是对象")
    kind_value = raw.get("kind")
    kind: PageKind | None = None
    if kind_value is not None:
        try:
            kind = PageKind(kind_value)
        except ValueError as exc:
            raise _bad_request(
                f"pages[{index}].kind 非法：允许值 {[item.value for item in PAGE_KIND_ORDER]}"
            ) from exc
    ratio = raw.get("text_layer_ratio", 0.0)
    if isinstance(ratio, bool) or not isinstance(ratio, (int, float)):
        raise _bad_request(f"pages[{index}].text_layer_ratio 必须是数值")
    try:
        return PageSpec(
            page_index=_as_int(raw.get("page_index"), f"pages[{index}].page_index"),
            kind=kind,
            width=_as_int(raw.get("width"), f"pages[{index}].width", default=0),
            height=_as_int(raw.get("height"), f"pages[{index}].height", default=0),
            char_count=_as_int(raw.get("char_count"), f"pages[{index}].char_count", default=0),
            text_layer_ratio=float(ratio),
        )
    except ValueError as exc:
        raise _bad_request(f"pages[{index}] 规格非法：{exc}") from exc


def _build_specs(payload: dict[str, Any]) -> list[PageSpec]:
    """构造逐页规格列表（契约 C2）。"""
    return [
        _build_page_spec(item, index)
        for index, item in enumerate(_extract_page_list(payload))
    ]


# ---------------------------------------------------------------------------
# 端点
# ---------------------------------------------------------------------------
@router.get("/pages")
async def route_pdf_pages(request: Request) -> dict[str, list[int]]:
    """按页路由决策（消费分支 A 的 ``route_pages``）。

    :param request: 请求体为 JSON 对象，内含 ``pages`` 数组（逐页特征规格）；
    :return: ``{"DIGITAL": [...], "LAYOUT": [...], "SCANNED": [...]}``
        —— 三个键恒定存在（总控裁决 J10），页码 0 基升序。
    """
    payload = await _read_json_object(request)
    specs = _build_specs(payload)
    routes = route_pages(specs)
    return {kind.value: list(routes.get(kind, [])) for kind in PAGE_KIND_ORDER}


@router.get("/healthz")
async def pdf_healthz() -> dict[str, Any]:
    """存活探针：只回显非敏感字段（契约常量 / 枚举），绝不回显密钥或上游地址。"""
    return {
        "status": "ok",
        "service": "kb-pdf",
        "page_kinds": [kind.value for kind in PAGE_KIND_ORDER],
        "bbox_coordinate_max": BBOX_COORDINATE_MAX,
        "max_quote_chars": MAX_QUOTE_CHARS,
    }


@router.post("/chunk")
async def chunk_pdf(request: Request) -> dict[str, Any]:
    """结构保护分块（消费分支 A 的 ``chunk_by_structure``）。

    :param request: 请求体为 JSON 对象，``text`` 为页级全文，``blocks`` 为结构块列表；
    :return: ``{"chunks": [...], "count": N}``——表格块与标题块整块保留，绝不切断。
    """
    payload = await _read_json_object(request)
    text = payload.get("text", "")
    if not isinstance(text, str):
        raise _bad_request("text 必须是字符串")
    blocks = payload.get("blocks", [])
    if blocks is None:
        blocks = []
    if not isinstance(blocks, list):
        raise _bad_request("blocks 必须是数组")
    try:
        chunks = chunk_by_structure(text, blocks)
    except ValueError as exc:  # 含 ChunkingError（跨页声明 / 非法 bbox）
        raise _bad_request(f"分块前置条件不满足：{exc}") from exc
    return {"chunks": [chunk.to_dict() for chunk in chunks], "count": len(chunks)}
