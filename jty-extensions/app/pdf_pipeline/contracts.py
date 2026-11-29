# -*- coding: utf-8 -*-
"""pdf_pipeline.contracts —— 三级 PDF 流水线的数据契约（C1 / C2 / C3）。

契约定义方：分支 A（branch-1b-pdfpipe）。消费方：分支 D（主仓路由挂载）、
分支 B（前端红框溯源，只消费 JSON 形态）。

本模块是**纯数据层**：不含任何第三方解析库导入、不含 I/O、不含模型加载，
因此可被独立 import 与确定性单测（验收 A3 即基于本模块）。

红线对应：
- 红线 2（PDF 解析许可）：本层只定义数据结构；具体解析器实现见 ``adapters.py``，
  仅允许 pypdfium2 / Docling / PaddleOCR 三条路径。
- 红线 7（仓库安全）：本模块不含任何真实工程数据、不含密钥。
- 红线 5（红框溯源）：``bbox`` 统一为 0–1000 归一化整数元组，``quote`` ≤ 300 字符。

契约清单：
- C1 ``PageKind`` = {DIGITAL, LAYOUT, SCANNED}（枚举成员集合严格三项，A3 断言）。
- C2 ``PageSpec`` = {page_index, kind, width, height, char_count, text_layer_ratio}。
- C3 ``ParseResult``（别名 ``parse_result``）= 每页 ``text`` + ``bbox`` 列表 + ``quote``。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any

# ---------------------------------------------------------------------------
# 契约常量（阈值统一在此/路由模块定义，禁止魔法数散落）
# ---------------------------------------------------------------------------

#: bbox 归一化上限（红线 5：服务端 bbox 为 0–1000 归一化整数元组）
BBOX_COORDINATE_MAX: int = 1000

#: 引用角标 quote 长度上限（红线 5：quote ≤ 300 字符）
MAX_QUOTE_CHARS: int = 300

# ---------------------------------------------------------------------------
# C1：页面解析级别枚举
# ---------------------------------------------------------------------------
class PageKind(str, Enum):
    """按页路由的三级解析级别（C1）。

    - ``DIGITAL``：原生文本层充分 → pypdfium2 快路径；
    - ``LAYOUT``：文本层不足但版面/表格结构复杂 → Docling；
    - ``SCANNED``：近似纯扫描件 → PaddleOCR（PP-StructureV3 + PP-OCRv6）。
    """

    DIGITAL = "DIGITAL"
    LAYOUT = "LAYOUT"
    SCANNED = "SCANNED"

    def __str__(self) -> str:  # pragma: no cover - 仅为日志可读性
        return self.value


#: 三级解析器的稳定顺序（对外输出与测试断言的统一序）
PAGE_KIND_ORDER: tuple[PageKind, ...] = (
    PageKind.DIGITAL,
    PageKind.LAYOUT,
    PageKind.SCANNED,
)


# ---------------------------------------------------------------------------
# C2：单页描述
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PageSpec:
    """单页特征描述（C2）。

    字段（顺序即契约顺序）：
    - ``page_index``：页码，0 基；
    - ``kind``：解析级别；``None`` 表示**尚未判定**（由 ``router.route_pages``
      依实测特征权威判定；枚举成员集合仍严格为三项，见 C1/A3）；
    - ``width`` / ``height``：页面像素尺寸（探测期记录，仅作上下文）；
    - ``char_count``：该页文本层字符数（0 表示无文本层）；
    - ``text_layer_ratio``：文本层覆盖率，取值区间 ``[0.0, 1.0]``。

    本 dataclass 为 frozen（不可变），非法取值**直接抛错**（Fail-Closed），
    绝不静默纠正——静默纠正会让路由决策建立在失真的特征上。
    """

    page_index: int
    kind: PageKind | None = None
    width: int = 0
    height: int = 0
    char_count: int = 0
    text_layer_ratio: float = 0.0

    def __post_init__(self) -> None:
        if self.page_index < 0:
            raise ValueError(f"page_index 必须 ≥ 0，当前值 {self.page_index}")
        if self.kind is not None and not isinstance(self.kind, PageKind):
            raise ValueError(f"kind 必须是 PageKind 成员，当前值 {self.kind!r}")
        if self.width < 0 or self.height < 0:
            raise ValueError(f"width/height 必须 ≥ 0，当前值 {self.width}x{self.height}")
        if self.char_count < 0:
            raise ValueError(f"char_count 必须 ≥ 0，当前值 {self.char_count}")
        if not (0.0 <= self.text_layer_ratio <= 1.0):
            raise ValueError(
                f"text_layer_ratio 必须落在 [0.0, 1.0]，当前值 {self.text_layer_ratio}"
            )

    # -- 便捷派生 ---------------------------------------------------------
    @property
    def is_classified(self) -> bool:
        """是否已带解析级别（``kind`` 非空）。"""
        return self.kind is not None

    def with_kind(self, kind: PageKind) -> "PageSpec":
        """返回带 ``kind`` 的**新**实例（不改原对象，frozen 语义）。"""
        return PageSpec(
            page_index=self.page_index,
            kind=kind,
            width=self.width,
            height=self.height,
            char_count=self.char_count,
            text_layer_ratio=self.text_layer_ratio,
        )

    def to_dict(self) -> dict[str, Any]:
        """JSON 可序列化形态（前端只消费 dict 形态）。"""
        return {
            "page_index": self.page_index,
            "kind": self.kind.value if self.kind is not None else None,
            "width": self.width,
            "height": self.height,
            "char_count": self.char_count,
            "text_layer_ratio": self.text_layer_ratio,
        }


# ---------------------------------------------------------------------------
# 结构块（解析器输出 → 分块器输入）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Block:
    """版面结构块。

    - ``block_type``：``heading`` / ``table`` / ``paragraph`` / ``caption`` / ``list`` 等；
    - ``text``：块内文本；
    - ``bbox``：归一化 0–1000 整数元组 ``(x0, y0, x1, y1)``；
    - ``page_index``：所属页码（0 基）。
    """

    block_type: str
    text: str
    bbox: tuple[int, int, int, int] | None = None
    page_index: int = 0

    def __post_init__(self) -> None:
        if not self.block_type:
            raise ValueError("block_type 不得为空字符串")
        if self.page_index < 0:
            raise ValueError(f"page_index 必须 ≥ 0，当前值 {self.page_index}")
        if self.bbox is not None:
            validate_bbox(self.bbox)

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_type": self.block_type,
            "text": self.text,
            "bbox": list(self.bbox) if self.bbox is not None else None,
            "page_index": self.page_index,
        }


#: 结构保护块类型（这些块**不得被切断**，见 C5）
PROTECTED_BLOCK_TYPES: frozenset[str] = frozenset({"heading", "table"})


def validate_bbox(bbox: Any) -> tuple[int, int, int, int]:
    """校验并规范化 bbox 元组。

    Fail-Closed：非 4 元组、非整数、越界（不在 0–1000）、左上角不在右下角之上，
    一律抛 ``ValueError``——绝不静默修正坐标（错误 bbox 会画出错位红框）。
    """
    if not isinstance(bbox, (tuple, list)) or len(bbox) != 4:
        raise ValueError(f"bbox 必须是 4 元组，当前值 {bbox!r}")
    coords: list[int] = []
    for item in bbox:
        if isinstance(item, bool) or not isinstance(item, int):
            raise ValueError(f"bbox 分量必须是整数，当前值 {bbox!r}")
        if not (0 <= item <= BBOX_COORDINATE_MAX):
            raise ValueError(
                f"bbox 分量必须落在 [0, {BBOX_COORDINATE_MAX}]，当前值 {bbox!r}"
            )
        coords.append(item)
    x0, y0, x1, y1 = coords
    if x1 < x0 or y1 < y0:
        raise ValueError(f"bbox 左上角不得越过右下角，当前值 {bbox!r}")
    return (x0, y0, x1, y1)


# ---------------------------------------------------------------------------
# 分块输出
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class Chunk:
    """结构保护分块输出（C5）。

    - ``text``：块文本（表格/标题块**整体保留**，绝不切断）；
    - ``page_index``：所属页码（0 基）——分块**绝不跨页**；
    - ``block_type``：来源块类型；
    - ``bbox``：归一化 0–1000 整数元组 ``(x0, y0, x1, y1)``（红线 5）。
    """

    text: str
    page_index: int
    block_type: str
    bbox: tuple[int, int, int, int]

    def __post_init__(self) -> None:
        if self.page_index < 0:
            raise ValueError(f"page_index 必须 ≥ 0，当前值 {self.page_index}")
        if not self.block_type:
            raise ValueError("block_type 不得为空字符串")
        validate_bbox(self.bbox)

    def to_dict(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "page_index": self.page_index,
            "block_type": self.block_type,
            "bbox": list(self.bbox),
        }


# ---------------------------------------------------------------------------
# C3：解析结果（每页 text + bbox 列表 + quote）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class PageParseResult:
    """单页解析结果（C3 的每页部分）。"""

    page_index: int
    kind: PageKind
    text: str
    bboxes: list[tuple[int, int, int, int]] = field(default_factory=list)
    quote: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index": self.page_index,
            "kind": self.kind.value,
            "text": self.text,
            "bboxes": [list(box) for box in self.bboxes],
            "quote": self.quote,
        }


@dataclass(frozen=True)
class ParseResult:
    """整份文档的解析结果（C3）。

    - ``pages``：逐页结果列表；
    - ``specs``：逐页特征描述列表（``PageSpec``）。

    ``quote`` 长度由 ``make_quote`` 保证 ≤ ``MAX_QUOTE_CHARS``（300）。
    """

    pages: list[PageParseResult] = field(default_factory=list)
    specs: list[PageSpec] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "pages": [page.to_dict() for page in self.pages],
            "specs": [spec.to_dict() for spec in self.specs],
        }


#: C3 契约名（小写别名，等价于 :class:`ParseResult`，便于按契约表名直接引用）
parse_result = ParseResult


def make_quote(text: str, limit: int = MAX_QUOTE_CHARS) -> str:
    """生成引用角标文本（红线 5：≤ 300 字符，超长截断）。

    截断在 ``limit`` 处直接切断并追加省略标记 ``…``，保证**返回长度 ≤ limit**。
    """
    if limit <= 0:
        raise ValueError(f"limit 必须 > 0，当前值 {limit}")
    collapsed = " ".join(text.split())
    if len(collapsed) <= limit:
        return collapsed
    if limit == 1:
        return "…"
    return collapsed[: limit - 1] + "…"


def build_parse_result(
    specs: list[PageSpec],
    page_payloads: dict[int, dict[str, Any]],
) -> ParseResult:
    """按 C3 组装解析结果。

    :param specs: 逐页特征描述（``kind`` 建议已由 ``router`` 判定）；
    :param page_payloads: ``{page_index: {"text": str, "bboxes": list[tuple|list]}}``；
    :return: :class:`ParseResult`（每页含 text / bboxes / quote，quote ≤ 300）。
    """
    pages: list[PageParseResult] = []
    for spec in specs:
        payload = page_payloads.get(spec.page_index, {})
        text = str(payload.get("text", "") or "")
        raw_boxes = payload.get("bboxes", []) or []
        boxes: list[tuple[int, int, int, int]] = [
            validate_bbox(box) for box in raw_boxes
        ]
        if spec.kind is None:
            # Fail-Closed：未判定的页不得带猜测级别进入交付物（红线 5 红框溯源）
            raise ValueError(
                f"page_index={spec.page_index} 的 kind 尚未判定，"
                "请先经 router.route_pages 判定后再组装解析结果"
            )
        kind = spec.kind
        pages.append(
            PageParseResult(
                page_index=spec.page_index,
                kind=kind,
                text=text,
                bboxes=boxes,
                quote=make_quote(text),
            )
        )
    return ParseResult(pages=pages, specs=list(specs))
