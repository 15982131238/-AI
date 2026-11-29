# -*- coding: utf-8 -*-
"""pdf_pipeline.chunker —— 结构保护分块（C5）。

职责：把一页（或一页内的若干结构块）切成**检索用 chunk**，并保证：

1. **表格块与标题块不得被切断**（``block_type`` ∈ {``table``, ``heading``}）：
   即使超长也整块保留，宁可产出超长 chunk，也不破坏表头/标题语义；
2. **普通段落按长度切分**：单块长度超过 ``MAX_PARAGRAPH_CHARS`` 时按
   句子/行/空格边界切，优先在自然边界断开；
3. **绝不跨页**：chunk 的 ``page_index`` 恒等于其来源块所属页；不同页的块
   绝不合并；声明跨页的块直接抛错（Fail-Closed），绝不静默合并。

阈值常量：``MAX_PARAGRAPH_CHARS``（模块级，可被测试覆盖/替换）。

红线对应：
- 红线 5：chunk 自带 0–1000 归一化 bbox，供前端绘红框；
- 红线 7：本模块不含真实工程数据（测试数据 100% 合成）。
"""

from __future__ import annotations

from typing import Any, Iterable

from .contracts import PROTECTED_BLOCK_TYPES, Block, Chunk, validate_bbox

# ---------------------------------------------------------------------------
# 分块阈值与边界（模块级常量；禁止魔法数散落）
# ---------------------------------------------------------------------------

#: 普通段落块的单个 chunk 最大字符数（标题/表格块不受此限制）
MAX_PARAGRAPH_CHARS: int = 800

#: 切分时优先寻找的自然断点（按优先级排列；``\n\n`` 段 > 换行 > 中文句读 > 英文句点 > 空格）
SPLIT_SEPARATORS: tuple[str, ...] = ("\n\n", "\n", "。", "！", "？", "；", ". ", " ")

#: 缺省块类型（blocks 中未声明 ``block_type`` 时）
DEFAULT_BLOCK_TYPE: str = "paragraph"

#: 缺省 bbox（块未声明坐标时退化为整页，0–1000 归一化）
DEFAULT_BBOX: tuple[int, int, int, int] = (0, 0, 1000, 1000)


class ChunkingError(ValueError):
    """分块前置条件不满足（Fail-Closed）：如块声明跨页、坐标非法。"""


# ---------------------------------------------------------------------------
# 内部工具
# ---------------------------------------------------------------------------
def _block_field(block: Any, name: str, default: Any = None) -> Any:
    """从 dict / Block 对象上取字段（兼容两种入参形态）。"""
    if isinstance(block, dict):
        return block.get(name, default)
    return getattr(block, name, default)


def _find_cut_point(window: str) -> int:
    """在 ``window`` 内找最后一个自然断点，返回切分长度（字符数）。

    找不到自然断点时返回 ``len(window)``（硬切）。
    """
    best = 0
    for separator in SPLIT_SEPARATORS:
        index = window.rfind(separator)
        if index >= 0:
            candidate = index + len(separator)
            if candidate > best:
                best = candidate
    return best if best > 0 else len(window)


def _split_paragraph(text: str, max_chars: int) -> list[tuple[str, int, int]]:
    """把长段落切成若干片，返回 ``[(片段文本, 起始偏移, 结束偏移)]``。

    偏移相对**原文**，用于按比例还原子块 bbox。
    """
    if max_chars <= 0:
        raise ValueError(f"max_chars 必须 > 0，当前值 {max_chars}")

    stripped = text.strip()
    if not stripped:
        return []

    # 记录 strip 掉的左侧空白长度，保证偏移仍相对原文
    leading = len(text) - len(text.lstrip())
    pieces: list[tuple[str, int, int]] = []
    cursor = 0
    length = len(stripped)
    while cursor < length:
        remaining = length - cursor
        if remaining <= max_chars:
            piece = stripped[cursor:]
            pieces.append((piece, leading + cursor, leading + length))
            break
        window = stripped[cursor : cursor + max_chars]
        cut = _find_cut_point(window)
        segment = window[:cut]
        piece = segment.strip()
        if piece:
            # 片段在原文中的起始位置：窗口内首个非空白字符处（精确偏移）
            offset = len(segment) - len(segment.lstrip())
            start = leading + cursor + offset
            pieces.append((piece, start, start + len(piece)))
        cursor += cut
        while cursor < length and stripped[cursor].isspace():
            cursor += 1
    return pieces


def _slice_bbox(
    bbox: tuple[int, int, int, int], start: int, end: int, total: int
) -> tuple[int, int, int, int]:
    """按字符偏移比例把块 bbox 纵向切成分片 bbox（保持 0–1000 归一化整数）。"""
    if total <= 0:
        return bbox
    x0, y0, x1, y1 = bbox
    span = y1 - y0
    top = y0 + round(span * (start / total))
    bottom = y0 + round(span * (end / total))
    if bottom < top:
        bottom = top
    return (x0, top, x1, bottom)


# ---------------------------------------------------------------------------
# 公开 API
# ---------------------------------------------------------------------------
def chunk_by_structure(text: str, blocks: list[dict]) -> list[Chunk]:
    """结构保护分块（C5）。

    :param text: 页级全文（当 ``blocks`` 为空时，作为唯一普通段落块的来源）；
    :param blocks: 结构块列表，元素可为 ``dict`` 或 :class:`Block`，
        字段：``block_type`` / ``text`` / ``bbox`` / ``page_index``；
    :return: :class:`Chunk` 列表；表格块与标题块整块保留，普通段落按长度切分，
        绝不跨页。

    Fail-Closed：块声明 ``page_indices`` 且跨页、bbox 非法 → 抛 ``ChunkingError``。
    """
    if not isinstance(text, str):
        raise ChunkingError(f"text 必须是字符串，当前类型 {type(text).__name__}")
    if blocks is None:
        blocks = []
    if not isinstance(blocks, (list, tuple)):
        raise ChunkingError(f"blocks 必须是列表，当前类型 {type(blocks).__name__}")

    if not blocks:
        # 无结构信息：整页文本按普通段落处理（长度超限则切分）
        return _chunk_single_paragraph(text, page_index=0)

    chunks: list[Chunk] = []
    for order, block in enumerate(blocks):
        chunks.extend(_chunk_one_block(block, order=order))
    return chunks


def _chunk_single_paragraph(text: str, page_index: int) -> list[Chunk]:
    """把整页文本当唯一普通段落块处理。"""
    body = text.strip()
    if not body:
        return []
    pieces = _split_paragraph(body, MAX_PARAGRAPH_CHARS)
    total = len(body)
    chunks: list[Chunk] = []
    for piece, start, end in pieces:
        chunks.append(
            Chunk(
                text=piece,
                page_index=page_index,
                block_type=DEFAULT_BLOCK_TYPE,
                bbox=_slice_bbox(DEFAULT_BBOX, start, end, total),
            )
        )
    return chunks


def _chunk_one_block(block: Any, order: int) -> list[Chunk]:
    """把单个结构块转成 chunk 列表（保护块整块保留，普通段落按长度切）。"""
    raw_pages = _block_field(block, "page_indices")
    if raw_pages:
        unique_pages = sorted({int(index) for index in raw_pages})
        if len(unique_pages) > 1:
            raise ChunkingError(
                f"第 {order} 块声明跨页 {unique_pages}，结构保护分块禁止跨页（Fail-Closed）"
            )

    block_type = str(_block_field(block, "block_type", DEFAULT_BLOCK_TYPE) or DEFAULT_BLOCK_TYPE)
    body = str(_block_field(block, "text", "") or "")
    page_index = int(_block_field(block, "page_index", 0) or 0)
    raw_bbox = _block_field(block, "bbox", None)
    bbox = DEFAULT_BBOX if raw_bbox is None else validate_bbox(raw_bbox)

    stripped = body.strip()
    if not stripped:
        # 空块不产出 chunk（避免把空串喂给向量库）
        return []

    if block_type in PROTECTED_BLOCK_TYPES:
        # 结构保护：表格/标题整块保留，绝不切断（含首尾空白，文本逐字保真）
        return [
            Chunk(
                text=body,
                page_index=page_index,
                block_type=block_type,
                bbox=bbox,
            )
        ]

    pieces = _split_paragraph(stripped, MAX_PARAGRAPH_CHARS)
    total = len(stripped)
    chunks: list[Chunk] = []
    for piece, start, end in pieces:
        chunks.append(
            Chunk(
                text=piece,
                page_index=page_index,
                block_type=block_type,
                bbox=_slice_bbox(bbox, start, end, total),
            )
        )
    return chunks


def chunk_pages(pages: Iterable[tuple[int, str, list[dict]]]) -> list[Chunk]:
    """按页批量分块（便捷封装；跨页合并由调用方负责，页内不跨页）。

    :param pages: ``(page_index, text, blocks)`` 三元组序列；
    :return: 全部页的 chunk 列表（按页序、块序排列）。
    """
    result: list[Chunk] = []
    for page_index, text, blocks in pages:
        for block in blocks or []:
            if _block_field(block, "page_index", None) is None:
                if isinstance(block, dict):
                    block = {**block, "page_index": page_index}
                else:
                    block = Block(
                        block_type=block.block_type,
                        text=block.text,
                        bbox=block.bbox,
                        page_index=page_index,
                    )
            result.extend(_chunk_one_block(block, order=page_index))
    return result
