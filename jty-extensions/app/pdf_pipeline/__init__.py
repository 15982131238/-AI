# -*- coding: utf-8 -*-
"""pdf_pipeline —— 三级 PDF 流水线（按页路由 + 结构保护分块）。

对应批次 20261129-1230-phase1b · 分支 A（契约定义方）。
对外稳定 API（消费方：分支 D 路由层、分支 B 前端）：

- C1 ``contracts.PageKind`` = {DIGITAL, LAYOUT, SCANNED}；
- C2 ``contracts.PageSpec`` = {page_index, kind, width, height, char_count, text_layer_ratio}；
- C3 ``contracts.ParseResult``（别名 ``contracts.parse_result``）：
  每页 ``text`` + ``bboxes``（0–1000 归一化整数元组）+ ``quote``（≤ 300 字符）；
- C4 ``router.route_pages(specs) -> dict[PageKind, list[int]]``；
- C5 ``chunker.chunk_by_structure(text, blocks) -> list[Chunk]``
  （表格块与标题块不得被切断；绝不跨页）。

三级解析器（红线 2 许可白名单内，仅此三条通道）：
- ``DIGITAL`` → ``adapters.PdfiumTextParser``（pypdfium2 快路径）；
- ``LAYOUT``  → ``adapters.DoclingLayoutParser``（Docling 版面/表格还原）；
- ``SCANNED`` → ``adapters.PaddleOcrStructureParser``（PP-StructureV3 + PP-OCRv6）。

本包**导入期不加载任何模型、不下载任何权重**（适配器为懒加载入口）。
"""

from __future__ import annotations

from .adapters import (
    DoclingLayoutParser,
    PaddleOcrStructureParser,
    ParsedPage,
    PageParser,
    ParserDependencyError,
    ParserError,
    ParserRuntimeError,
    PdfiumTextParser,
    get_parser,
)
from .chunker import (
    MAX_PARAGRAPH_CHARS,
    PROTECTED_BLOCK_TYPES,
    ChunkingError,
    chunk_by_structure,
    chunk_pages,
)
from .contracts import (
    BBOX_COORDINATE_MAX,
    MAX_QUOTE_CHARS,
    PAGE_KIND_ORDER,
    Block,
    Chunk,
    PageKind,
    PageParseResult,
    PageSpec,
    ParseResult,
    build_parse_result,
    make_quote,
    parse_result,
)
from .router import (
    DIGITAL_MIN_TEXT_LAYER_RATIO,
    LAYOUT_MIN_CHAR_COUNT,
    assign_kinds,
    classify_page,
    kind_for_page,
    route_pages,
)

__all__ = [
    # C1 / C2 / C3
    "PageKind",
    "PAGE_KIND_ORDER",
    "PageSpec",
    "Block",
    "Chunk",
    "PageParseResult",
    "ParseResult",
    "parse_result",
    "build_parse_result",
    "make_quote",
    "BBOX_COORDINATE_MAX",
    "MAX_QUOTE_CHARS",
    # C4
    "route_pages",
    "classify_page",
    "assign_kinds",
    "kind_for_page",
    "DIGITAL_MIN_TEXT_LAYER_RATIO",
    "LAYOUT_MIN_CHAR_COUNT",
    # C5
    "chunk_by_structure",
    "chunk_pages",
    "ChunkingError",
    "MAX_PARAGRAPH_CHARS",
    "PROTECTED_BLOCK_TYPES",
    # 适配器
    "PageParser",
    "ParsedPage",
    "PdfiumTextParser",
    "DoclingLayoutParser",
    "PaddleOcrStructureParser",
    "get_parser",
    "ParserError",
    "ParserDependencyError",
    "ParserRuntimeError",
]
