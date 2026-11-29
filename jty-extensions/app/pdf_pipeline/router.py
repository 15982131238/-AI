# -*- coding: utf-8 -*-
"""pdf_pipeline.router —— 三级 PDF 流水线的**按页路由决策层**（C4）。

职责：拿到逐页特征（``PageSpec``），纯函数地判定每页应由哪一级解析器处理，
输出 ``dict[PageKind, list[int]]``（页码列表，0 基，升序）。

判定规则（阈值全部为**模块级常量**，可被测试覆盖/替换；禁止魔法数散落）：

1. ``text_layer_ratio >= DIGITAL_MIN_TEXT_LAYER_RATIO``（默认 0.50）
   → ``DIGITAL``：原生文本层充分，走 pypdfium2 快路径；
2. 文本层不足，但 ``char_count >= LAYOUT_MIN_CHAR_COUNT``（默认 40）
   → ``LAYOUT``：页面仍有可观文本（多为多栏/图表/表格混排），走 Docling 版面解析；
3. 其余（近似纯扫描件）→ ``SCANNED``：走 PaddleOCR（PP-StructureV3 + PP-OCRv6）。

设计要点：
- **纯函数**：`route_pages` 不改入参、不触 I/O、不加载模型，可确定性单测（验收 A1/A3）；
- **证据优先**：`route_pages` 以实测特征权威判定，**不信任** ``PageSpec.kind`` 先验
  （先验可能是上游粗判，会把数字页误送进 OCR 通道）；
- **输出形状稳定**：三个 ``PageKind`` 键恒定存在，无命中时为空列表，
  消费方（分支 D）可直接 ``routes[PageKind.DIGITAL]`` 而无需 ``.get`` 兜底。

红线对应：
- 红线 2：三条路由出口分别对应 pypdfium2 / Docling / PaddleOCR，无第四条通道；
- 红线 7：本模块不含真实工程数据与密钥。
"""

from __future__ import annotations

from .contracts import PAGE_KIND_ORDER, PageKind, PageSpec

# ---------------------------------------------------------------------------
# 路由阈值（模块级常量；测试可用 monkeypatch 覆盖以验证阈值敏感性）
# ---------------------------------------------------------------------------

#: 文本层覆盖率下限：``text_layer_ratio`` 达到该值即判为 DIGITAL（pypdfium2 快路径）
DIGITAL_MIN_TEXT_LAYER_RATIO: float = 0.50

#: 版面复杂页的文本量下限：文本层不足但字符数达到该值即判为 LAYOUT（Docling）
LAYOUT_MIN_CHAR_COUNT: int = 40


def classify_page(spec: PageSpec) -> PageKind:
    """判定单页的解析级别（**纯函数**）。

    规则见模块文档；判定只依赖 ``text_layer_ratio`` / ``char_count`` /
    ``width`` / ``height`` 四个实测特征，**不读** ``spec.kind``。
    """
    if spec.text_layer_ratio >= DIGITAL_MIN_TEXT_LAYER_RATIO:
        return PageKind.DIGITAL

    if spec.char_count >= LAYOUT_MIN_CHAR_COUNT:
        # 文本层不足但仍有可观文本：按版面复杂页处理（Docling）。
        # 说明：C2 的 PageSpec 未携带"多栏/表格"专用特征字段，故以 char_count
        # 作为"版面结构存在"的代理信号；该口径记入假设清单（MED），
        # 真正的多栏/表格检测属 Phase 1C 真实样本联调项。
        return PageKind.LAYOUT

    return PageKind.SCANNED


def route_pages(specs: list[PageSpec]) -> dict[PageKind, list[int]]:
    """按页路由（C4）。

    :param specs: 逐页特征描述（顺序不敏感，内部按页码升序输出）；
    :return: ``{PageKind.DIGITAL: [...], PageKind.LAYOUT: [...], PageKind.SCANNED: [...]}``，
        三个键恒定存在；同一页只出现在一个列表中。

    纯函数：不改入参、不依赖全局可变状态（阈值常量除外，测试可覆盖）。
    """
    routes: dict[PageKind, list[int]] = {kind: [] for kind in PAGE_KIND_ORDER}
    for spec in specs:
        routes[classify_page(spec)].append(spec.page_index)
    for pages in routes.values():
        pages.sort()
    return routes


def assign_kinds(specs: list[PageSpec]) -> list[PageSpec]:
    """返回带权威 ``kind`` 的**新** ``PageSpec`` 列表（不改入参）。

    供消费方（如分支 D 的路由层）在解析前固化判定结果，便于落日志与复盘。
    """
    return [spec.with_kind(classify_page(spec)) for spec in specs]


def kind_for_page(specs: list[PageSpec], page_index: int) -> PageKind:
    """取指定页的权威解析级别；页不存在抛 ``KeyError``（Fail-Closed）。"""
    for spec in specs:
        if spec.page_index == page_index:
            return classify_page(spec)
    raise KeyError(f"specs 中不存在 page_index={page_index}")
