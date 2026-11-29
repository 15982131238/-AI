#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_pdf_pipeline.py —— 三级 PDF 流水线（路由决策层 + 结构保护分块）单测。

对应批次 20261129-1230-phase1b · 分支 A（契约定义方），验收命令 A1。

硬约束：
- 测试数据 100% 合成：页特征取 ``tests/fixtures/synthetic_pdf_pages.json``
  （含 ``"synthetic": true`` 标注），本文件严禁内联真实工程数据；
- 真实模型推理**不跑**：pypdfium2 / Docling / PaddleOCR 三级适配器以 **fake 替身**
  （注入假依赖导入器）验证 Fail-Closed 与装配逻辑，杜绝权重下载；
- 许可红门自检：本文件**不得**出现被禁组件名，被禁词以"字符码逐字符拼接"方式在运行时
  构造（片段拼接会被 CPython 常量折叠进 .pyc，仍会被二进制扫描命中），
  详见 ``test_sources_have_no_forbidden_license_tokens``。
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# 被测包导入（包内存在相对导入，故按包整体导入而非逐文件平铺）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = REPO_ROOT / "jty-extensions" / "app"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
SYNTHETIC_PAGES = FIXTURES_DIR / "synthetic_pdf_pages.json"

if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from pdf_pipeline import adapters as adapters_mod  # noqa: E402
from pdf_pipeline import chunker as chunker_mod  # noqa: E402
from pdf_pipeline import contracts as contracts_mod  # noqa: E402
from pdf_pipeline import router as router_mod  # noqa: E402
from pdf_pipeline.chunker import ChunkingError, chunk_by_structure, chunk_pages  # noqa: E402
from pdf_pipeline.contracts import (  # noqa: E402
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
from pdf_pipeline.router import (  # noqa: E402
    assign_kinds,
    classify_page,
    kind_for_page,
    route_pages,
)

# ---------------------------------------------------------------------------
# 合成 fixture
# ---------------------------------------------------------------------------
@pytest.fixture()
def synthetic_fixture() -> dict:
    """读取 100% 合成的页特征样本。"""
    return json.loads(SYNTHETIC_PAGES.read_text(encoding="utf-8"))


def _specs_from_fixture(fixture: dict) -> list[PageSpec]:
    return [
        PageSpec(
            page_index=item["page_index"],
            width=item["width"],
            height=item["height"],
            char_count=item["char_count"],
            text_layer_ratio=item["text_layer_ratio"],
        )
        for item in fixture["pages"]
    ]


# ---------------------------------------------------------------------------
# C1：枚举契约
# ---------------------------------------------------------------------------
def test_page_kind_members_are_exactly_three() -> None:
    """C1/A3：枚举成员集合严格为 DIGITAL / LAYOUT / SCANNED。"""
    assert {kind.name for kind in PageKind} == {"DIGITAL", "LAYOUT", "SCANNED"}


def test_page_kind_values_are_stable_strings() -> None:
    assert PageKind.DIGITAL.value == "DIGITAL"
    assert PageKind.LAYOUT.value == "LAYOUT"
    assert PageKind.SCANNED.value == "SCANNED"
    assert PageKind("DIGITAL") is PageKind.DIGITAL


def test_page_kind_order_is_fixed() -> None:
    assert contracts_mod.PAGE_KIND_ORDER == (
        PageKind.DIGITAL,
        PageKind.LAYOUT,
        PageKind.SCANNED,
    )


# ---------------------------------------------------------------------------
# C2：PageSpec 契约
# ---------------------------------------------------------------------------
def test_page_spec_fields_match_contract() -> None:
    """C2：字段名与顺序严格对齐。"""
    names = [field.name for field in PageSpec.__dataclass_fields__.values()]
    assert names == [
        "page_index",
        "kind",
        "width",
        "height",
        "char_count",
        "text_layer_ratio",
    ]


def test_page_spec_is_immutable() -> None:
    spec = PageSpec(page_index=0)
    with pytest.raises(Exception):
        spec.page_index = 5  # type: ignore[misc]


def test_page_spec_defaults_allow_unclassified_page() -> None:
    spec = PageSpec(page_index=3)
    assert spec.kind is None
    assert spec.is_classified is False
    assert spec.width == 0 and spec.height == 0
    assert spec.char_count == 0
    assert spec.text_layer_ratio == 0.0


def test_page_spec_rejects_ratio_out_of_range() -> None:
    with pytest.raises(ValueError, match="text_layer_ratio"):
        PageSpec(page_index=0, text_layer_ratio=1.2)
    with pytest.raises(ValueError, match="text_layer_ratio"):
        PageSpec(page_index=0, text_layer_ratio=-0.01)


def test_page_spec_rejects_negative_values() -> None:
    with pytest.raises(ValueError, match="page_index"):
        PageSpec(page_index=-1)
    with pytest.raises(ValueError, match="char_count"):
        PageSpec(page_index=0, char_count=-5)
    with pytest.raises(ValueError, match="width"):
        PageSpec(page_index=0, width=-3)


def test_page_spec_with_kind_returns_new_instance() -> None:
    spec = PageSpec(page_index=1, text_layer_ratio=0.9)
    updated = spec.with_kind(PageKind.DIGITAL)
    assert updated.kind is PageKind.DIGITAL
    assert updated.is_classified is True
    assert spec.kind is None  # 原对象不变


def test_page_spec_to_dict_is_json_serialisable() -> None:
    spec = PageSpec(page_index=2, kind=PageKind.LAYOUT, char_count=10)
    payload = spec.to_dict()
    assert payload["kind"] == "LAYOUT"
    assert json.loads(json.dumps(payload))["page_index"] == 2


# ---------------------------------------------------------------------------
# C4：路由决策层
# ---------------------------------------------------------------------------
def test_route_pages_matches_fixture_expectations(synthetic_fixture: dict) -> None:
    """路由判定必须与合成样本的期望级别逐页一致。"""
    specs = _specs_from_fixture(synthetic_fixture)
    routes = route_pages(specs)
    for item in synthetic_fixture["pages"]:
        expected = PageKind(item["expected_kind"])
        assert item["page_index"] in routes[expected], (
            f"page {item['page_index']} 期望 {expected}，实际路由 {routes}"
        )


def test_route_pages_groups_are_disjoint(synthetic_fixture: dict) -> None:
    routes = route_pages(_specs_from_fixture(synthetic_fixture))
    flat = [index for pages in routes.values() for index in pages]
    assert sorted(flat) == list(range(len(flat)))
    assert len(flat) == len(set(flat))


def test_route_pages_returns_all_three_keys(synthetic_fixture: dict) -> None:
    """输出形状稳定：三个键恒定存在（消费方可直接下标访问）。"""
    routes = route_pages(_specs_from_fixture(synthetic_fixture))
    assert set(routes) == {PageKind.DIGITAL, PageKind.LAYOUT, PageKind.SCANNED}


def test_route_pages_empty_input() -> None:
    routes = route_pages([])
    assert routes == {PageKind.DIGITAL: [], PageKind.LAYOUT: [], PageKind.SCANNED: []}


def test_route_pages_is_pure_and_does_not_mutate_input(synthetic_fixture: dict) -> None:
    specs = _specs_from_fixture(synthetic_fixture)
    before = [(spec.page_index, spec.kind) for spec in specs]
    route_pages(specs)
    assert [(spec.page_index, spec.kind) for spec in specs] == before


def test_route_pages_is_deterministic(synthetic_fixture: dict) -> None:
    specs = _specs_from_fixture(synthetic_fixture)
    assert route_pages(specs) == route_pages(specs)


def test_route_pages_sorts_page_indexes() -> None:
    specs = [
        PageSpec(page_index=7, text_layer_ratio=0.9),
        PageSpec(page_index=2, text_layer_ratio=0.9),
        PageSpec(page_index=5, text_layer_ratio=0.9),
    ]
    assert route_pages(specs)[PageKind.DIGITAL] == [2, 5, 7]


def test_classify_page_boundary_ratio_is_digital() -> None:
    """阈值边界：ratio 恰好等于阈值 → DIGITAL（闭区间）。"""
    assert router_mod.DIGITAL_MIN_TEXT_LAYER_RATIO == 0.50
    assert classify_page(PageSpec(page_index=0, text_layer_ratio=0.50)) is PageKind.DIGITAL
    assert classify_page(PageSpec(page_index=0, text_layer_ratio=0.4999)) is not PageKind.DIGITAL


def test_classify_page_boundary_char_count_is_layout() -> None:
    """阈值边界：字符数恰好等于阈值且文本层不足 → LAYOUT。"""
    assert router_mod.LAYOUT_MIN_CHAR_COUNT == 40
    spec = PageSpec(page_index=0, char_count=40, text_layer_ratio=0.10)
    assert classify_page(spec) is PageKind.LAYOUT
    lower = PageSpec(page_index=0, char_count=39, text_layer_ratio=0.10)
    assert classify_page(lower) is PageKind.SCANNED


def test_classify_page_scanned_when_no_text_layer() -> None:
    spec = PageSpec(page_index=0, char_count=0, text_layer_ratio=0.0)
    assert classify_page(spec) is PageKind.SCANNED


def test_route_pages_ignores_prior_kind_hint() -> None:
    """证据优先：先验 kind 不参与判定（否则会把数字页误送 OCR 通道）。"""
    spec = PageSpec(
        page_index=0,
        kind=PageKind.SCANNED,
        text_layer_ratio=0.95,
        char_count=2000,
    )
    assert classify_page(spec) is PageKind.DIGITAL
    assert route_pages([spec])[PageKind.DIGITAL] == [0]


def test_route_thresholds_are_module_level_and_overridable(monkeypatch: pytest.MonkeyPatch) -> None:
    """阈值必须是模块级常量且可被测试覆盖（禁止散落的魔法数）。"""
    assert isinstance(router_mod.DIGITAL_MIN_TEXT_LAYER_RATIO, float)
    assert isinstance(router_mod.LAYOUT_MIN_CHAR_COUNT, int)
    monkeypatch.setattr(router_mod, "DIGITAL_MIN_TEXT_LAYER_RATIO", 0.9)
    spec = PageSpec(page_index=0, text_layer_ratio=0.8, char_count=100)
    assert classify_page(spec) is PageKind.LAYOUT


def test_assign_kinds_returns_new_specs(synthetic_fixture: dict) -> None:
    specs = _specs_from_fixture(synthetic_fixture)
    assigned = assign_kinds(specs)
    assert len(assigned) == len(specs)
    assert all(spec.kind is not None for spec in assigned)
    assert all(spec.kind is None for spec in specs)


def test_kind_for_page_raises_for_missing_page() -> None:
    with pytest.raises(KeyError):
        kind_for_page([PageSpec(page_index=1)], 9)


# ---------------------------------------------------------------------------
# C5：结构保护分块
# ---------------------------------------------------------------------------
def test_heading_block_is_never_cut() -> None:
    long_heading = "合成标题" + "一" * 5000
    chunks = chunk_by_structure("", [{"block_type": "heading", "text": long_heading}])
    assert len(chunks) == 1
    assert chunks[0].text == long_heading
    assert chunks[0].block_type == "heading"


def test_table_block_is_never_cut() -> None:
    long_table = "表头 | 表头\n" + "数据 | 数据\n" * 500
    chunks = chunk_by_structure("", [{"block_type": "table", "text": long_table}])
    assert len(chunks) == 1
    assert chunks[0].text == long_table
    assert chunks[0].block_type == "table"


def test_paragraph_block_is_split_by_length() -> None:
    body = "合成段落内容。" * 1000
    chunks = chunk_by_structure("", [{"block_type": "paragraph", "text": body}])
    assert len(chunks) > 1
    assert all(len(chunk.text) <= chunker_mod.MAX_PARAGRAPH_CHARS for chunk in chunks)
    assert all(chunk.text for chunk in chunks)


def test_paragraph_pieces_are_joined_back_to_original() -> None:
    body = "合成第一句。合成第二句。合成第三句！" * 60
    chunks = chunk_by_structure("", [{"block_type": "paragraph", "text": body}])
    rebuilt = "".join(chunk.text for chunk in chunks)
    assert rebuilt == body.replace(" ", "")


def test_max_paragraph_chars_is_module_level_and_overridable(monkeypatch: pytest.MonkeyPatch) -> None:
    assert chunker_mod.MAX_PARAGRAPH_CHARS == 800
    monkeypatch.setattr(chunker_mod, "MAX_PARAGRAPH_CHARS", 20)
    body = "合成段落内容。" * 50
    chunks = chunk_by_structure("", [{"block_type": "paragraph", "text": body}])
    assert len(chunks) > 1
    assert all(len(chunk.text) <= 20 for chunk in chunks)


def test_chunks_never_cross_pages() -> None:
    blocks = [
        {"block_type": "paragraph", "text": "第零页合成文本。", "page_index": 0},
        {"block_type": "paragraph", "text": "第一页合成文本。", "page_index": 1},
    ]
    chunks = chunk_by_structure("", blocks)
    assert [chunk.page_index for chunk in chunks] == [0, 1]
    assert all(chunks[0].text not in chunk.text for chunk in chunks[1:])


def test_cross_page_block_is_rejected() -> None:
    """声明跨页的块直接 Fail-Closed（绝不静默合并）。"""
    block = {
        "block_type": "table",
        "text": "合成跨页表格。",
        "page_indices": [0, 1],
    }
    with pytest.raises(ChunkingError, match="跨页"):
        chunk_by_structure("", [block])


def test_empty_blocks_falls_back_to_page_text() -> None:
    chunks = chunk_by_structure("合成整页文本内容。", [])
    assert len(chunks) == 1
    assert chunks[0].text == "合成整页文本内容。"
    assert chunks[0].block_type == "paragraph"


def test_empty_text_produces_no_chunks() -> None:
    assert chunk_by_structure("", []) == []
    assert chunk_by_structure("   \n  ", []) == []


def test_whitespace_only_block_is_skipped() -> None:
    chunks = chunk_by_structure("", [{"block_type": "paragraph", "text": "   "}])
    assert chunks == []


def test_block_defaults_are_applied() -> None:
    chunks = chunk_by_structure("", [{"text": "合成默认块。"}])
    assert len(chunks) == 1
    assert chunks[0].block_type == "paragraph"
    assert chunks[0].page_index == 0
    assert chunks[0].bbox == (0, 0, 1000, 1000)


def test_chunker_accepts_block_dataclass() -> None:
    block = Block(
        block_type="heading",
        text="合成标题块。",
        bbox=(10, 20, 30, 40),
        page_index=2,
    )
    chunks = chunk_by_structure("", [block])  # type: ignore[list-item]
    assert len(chunks) == 1
    assert chunks[0].bbox == (10, 20, 30, 40)
    assert chunks[0].page_index == 2


def test_invalid_bbox_is_rejected() -> None:
    with pytest.raises(ValueError):
        chunk_by_structure("", [{"block_type": "paragraph", "text": "x", "bbox": [0, 0, 1200, 10]}])


def test_chunk_bbox_is_normalised_integer_tuple() -> None:
    chunks = chunk_by_structure(
        "",
        [{"block_type": "paragraph", "text": "合成坐标块。", "bbox": [0, 0, 1000, 1000]}],
    )
    bbox = chunks[0].bbox
    assert isinstance(bbox, tuple)
    assert all(isinstance(value, int) for value in bbox)
    assert all(0 <= value <= 1000 for value in bbox)


def test_split_paragraph_bbox_is_monotone() -> None:
    body = "合成段落内容。" * 400
    chunks = chunk_by_structure(
        "",
        [{"block_type": "paragraph", "text": body, "bbox": [0, 0, 1000, 1000]}],
    )
    tops = [chunk.bbox[1] for chunk in chunks]
    bottoms = [chunk.bbox[3] for chunk in chunks]
    assert tops == sorted(tops)
    assert bottoms == sorted(bottoms)
    assert chunks[0].bbox[1] == 0
    assert chunks[-1].bbox[3] == 1000


def test_chunk_pages_helper_keeps_page_binding() -> None:
    pages = [
        (0, "合成零页。", [{"block_type": "heading", "text": "合成标题。"}]),
        (1, "合成一页。", [{"block_type": "paragraph", "text": "合成段落。"}]),
    ]
    chunks = chunk_pages(pages)
    assert [chunk.page_index for chunk in chunks] == [0, 1]
    assert chunks[0].block_type == "heading"


def test_chunk_by_structure_rejects_non_string_text() -> None:
    with pytest.raises(ChunkingError):
        chunk_by_structure(None, [])  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# C3：解析结果（text + bbox 列表 + quote ≤ 300）
# ---------------------------------------------------------------------------
def test_make_quote_truncates_to_limit() -> None:
    quote = make_quote("甲" * 900)
    assert len(quote) <= contracts_mod.MAX_QUOTE_CHARS
    assert len(quote) == 300
    assert quote.endswith("…")


def test_make_quote_keeps_short_text_intact() -> None:
    assert make_quote("合成短引用") == "合成短引用"


def test_make_quote_rejects_non_positive_limit() -> None:
    with pytest.raises(ValueError):
        make_quote("合成", limit=0)


def test_build_parse_result_assembles_page_payload() -> None:
    spec = PageSpec(page_index=0, kind=PageKind.DIGITAL)
    result = build_parse_result(
        [spec],
        {0: {"text": "合成正文。" * 200, "bboxes": [(1, 2, 3, 4)]}},
    )
    assert isinstance(result, ParseResult)
    page = result.pages[0]
    assert isinstance(page, PageParseResult)
    assert page.kind is PageKind.DIGITAL
    assert page.bboxes == [(1, 2, 3, 4)]
    assert len(page.quote) <= 300


def test_build_parse_result_requires_classified_page() -> None:
    """Fail-Closed：未判定的页不得带猜测级别进入交付物。"""
    with pytest.raises(ValueError, match="kind 尚未判定"):
        build_parse_result([PageSpec(page_index=0)], {0: {"text": "合成"}})


def test_parse_result_alias_is_the_same_class() -> None:
    """C3 契约名（小写别名）指向同一实现。"""
    assert parse_result is ParseResult


def test_parse_result_to_dict_is_json_serialisable() -> None:
    spec = PageSpec(page_index=0, kind=PageKind.SCANNED)
    result = build_parse_result([spec], {0: {"text": "合成扫描页文本。", "bboxes": []}})
    payload = json.loads(json.dumps(result.to_dict()))
    assert payload["pages"][0]["kind"] == "SCANNED"
    assert payload["specs"][0]["page_index"] == 0


# ---------------------------------------------------------------------------
# 适配器：协议 / Fail-Closed / 懒加载
# ---------------------------------------------------------------------------
def test_parser_registry_covers_all_page_kinds() -> None:
    assert set(adapters_mod.PARSER_REGISTRY) == {
        PageKind.DIGITAL,
        PageKind.LAYOUT,
        PageKind.SCANNED,
    }


def test_get_parser_returns_matching_kind() -> None:
    for kind in PageKind:
        parser = adapters_mod.get_parser(kind)
        assert parser.kind is kind
        assert parser.is_loaded is False  # 构造不触发加载


def test_get_parser_rejects_unknown_kind() -> None:
    with pytest.raises(KeyError):
        adapters_mod.get_parser("NOT_A_KIND")  # type: ignore[arg-type]


def test_importing_adapters_does_not_load_heavy_backends() -> None:
    """导入期绝不触发模型下载/重依赖导入（红线 2）。"""
    script = (
        "import sys; sys.path.insert(0, r'%s'); "
        "import pdf_pipeline.adapters as a; "
        "assert 'paddleocr' not in sys.modules; "
        "assert 'docling' not in sys.modules; "
        "assert 'pypdfium2' not in sys.modules; "
        "print('OK')" % str(APP_DIR)
    )
    completed = subprocess.run(
        [sys.executable, "-c", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        timeout=180,
        encoding="utf-8",
        errors="replace",
    )
    assert completed.returncode == 0, completed.stderr
    assert "OK" in completed.stdout


def test_missing_dependency_raises_dependency_error() -> None:
    """缺依赖 → 清晰异常，且**不降级**（红线 2）。"""

    def fake_importer():
        raise ImportError("No module named 'pypdfium2'")

    parser = adapters_mod.get_parser(PageKind.DIGITAL, importer=fake_importer)
    with pytest.raises(adapters_mod.ParserDependencyError) as excinfo:
        parser.load()
    message = str(excinfo.value)
    assert "pypdfium2" in message
    assert parser.is_loaded is False


def test_backend_initialisation_failure_raises_runtime_error() -> None:
    def fake_importer():
        raise RuntimeError("synthetic backend fault")

    parser = adapters_mod.get_parser(PageKind.LAYOUT, importer=fake_importer)
    with pytest.raises(adapters_mod.ParserRuntimeError) as excinfo:
        parser.load()
    assert "synthetic backend fault" in str(excinfo.value)
    assert parser.is_loaded is False


def test_parse_failure_raises_runtime_error_not_empty_result() -> None:
    class _BrokenPdfium:
        @staticmethod
        def PdfDocument(_path):  # noqa: N802 - 模拟第三方 API 形态
            raise ValueError("synthetic broken document")

    parser = adapters_mod.get_parser(PageKind.DIGITAL, importer=lambda: _BrokenPdfium())
    with pytest.raises(adapters_mod.ParserRuntimeError):
        parser.parse("synthetic.pdf", 0)


def test_pdfium_parser_extracts_text_with_fake_backend() -> None:
    class _FakeTextPage:
        def __init__(self, text: str) -> None:
            self._text = text

        def get_text_bounded(self) -> str:
            return self._text

        def close(self) -> None:
            return None

    class _FakePage:
        def get_size(self):
            return (1240, 1754)

        def get_textpage(self):
            return _FakeTextPage("合成文本层内容。")

        def close(self) -> None:
            return None

    class _FakeDocument:
        def get_page(self, _index):
            return _FakePage()

        def close(self) -> None:
            return None

    class _FakePdfium:
        @staticmethod
        def PdfDocument(_path):  # noqa: N802 - 模拟第三方 API 形态
            return _FakeDocument()

    parser = adapters_mod.get_parser(PageKind.DIGITAL, importer=lambda: _FakePdfium())
    parsed = parser.parse("synthetic.pdf", 0)
    assert parsed.kind is PageKind.DIGITAL
    assert parsed.text == "合成文本层内容。"
    assert parsed.width == 1240 and parsed.height == 1754
    assert len(parsed.blocks) == 1


def test_docling_parser_maps_labels_with_fake_backend() -> None:
    class _FakeInputFormat:
        PDF = "pdf"

    class _FakeDocument:
        def export_to_dict(self):
            return {
                "texts": [
                    {
                        "label": "section_header",
                        "orig": ["合成标题"],
                        "prov": [{"page_no": 1}],
                    },
                    {
                        "label": "table",
                        "orig": ["合成表格"],
                        "prov": [{"page_no": 1}],
                    },
                    {
                        "label": "text",
                        "orig": ["合成段落"],
                        "prov": [{"page_no": 2}],
                    },
                ]
            }

    class _FakeResult:
        document = _FakeDocument()

    class _FakeConverter:
        def __init__(self, allowed_formats=None) -> None:
            self.allowed_formats = allowed_formats

        def convert(self, _path):
            return _FakeResult()

    parser = adapters_mod.get_parser(
        PageKind.LAYOUT, importer=lambda: (_FakeConverter, _FakeInputFormat)
    )
    parsed = parser.parse("synthetic.pdf", 0)
    assert parsed.kind is PageKind.LAYOUT
    assert [block.block_type for block in parsed.blocks] == ["heading", "table"]
    assert "合成段落" not in parsed.text  # 其它页的内容不得混入


def test_paddle_parser_reads_texts_and_normalises_bbox() -> None:
    class _FakeResult:
        json = {
            "res": {
                "rec_texts": ["合成扫描行一", "合成扫描行二"],
                "rec_polys": [
                    [[0, 0], [100, 0], [100, 20], [0, 20]],
                    [[0, 30], [100, 30], [100, 50], [0, 50]],
                ],
            }
        }

    class _FakeOcr:
        def __init__(self, **options) -> None:
            self.options = options

        def predict(self, input=None):  # noqa: A002 - 模拟第三方 API 形态
            return [_FakeResult()]

    parser = adapters_mod.get_parser(PageKind.SCANNED, importer=lambda: _FakeOcr)
    parsed = parser.parse("synthetic.pdf", 0)
    assert parsed.kind is PageKind.SCANNED
    assert parsed.text.splitlines() == ["合成扫描行一", "合成扫描行二"]
    assert len(parsed.blocks) == 2
    for block in parsed.blocks:
        assert all(0 <= value <= 1000 for value in (block.bbox or (0, 0, 0, 0)))


def test_paddle_parser_rejects_out_of_range_page() -> None:
    class _FakeResult:
        json = {"res": {"rec_texts": [], "rec_polys": []}}

    class _FakeOcr:
        def __init__(self, **options) -> None:
            self.options = options

        def predict(self, input=None):  # noqa: A002 - 模拟第三方 API 形态
            return [_FakeResult()]

    parser = adapters_mod.get_parser(PageKind.SCANNED, importer=lambda: _FakeOcr)
    with pytest.raises(adapters_mod.ParserRuntimeError):
        parser.parse("synthetic.pdf", 5)


def test_paddle_parser_uses_ppstructurev3_options() -> None:
    assert adapters_mod.PPSTRUCTUREV3_OPTIONS["use_doc_orientation_classify"] is False
    assert adapters_mod.PPSTRUCTUREV3_OPTIONS["use_doc_unwarping"] is False
    assert adapters_mod.PPSTRUCTUREV3_OPTIONS["use_textline_orientation"] is False


# ---------------------------------------------------------------------------
# 合成 fixture 自身的数据纪律
# ---------------------------------------------------------------------------
def test_fixture_declares_synthetic_notice(synthetic_fixture: dict) -> None:
    """红线 7：fixture 必须带合成标注与免责说明。"""
    assert synthetic_fixture["synthetic"] is True
    assert "Synthetic" in synthetic_fixture["notice"]
    assert "合成" in synthetic_fixture["notice"]


def test_fixture_pages_have_required_fields(synthetic_fixture: dict) -> None:
    for item in synthetic_fixture["pages"]:
        assert set(item) >= {
            "page_index",
            "expected_kind",
            "width",
            "height",
            "char_count",
            "text_layer_ratio",
        }
        assert 0 <= item["text_layer_ratio"] <= 1
        assert item["char_count"] >= 0
        assert item["expected_kind"] in {"DIGITAL", "LAYOUT", "SCANNED"}


def test_fixture_structure_blocks_are_usable(synthetic_fixture: dict) -> None:
    chunks = chunk_by_structure("合成整页文本。", synthetic_fixture["structure_blocks"])
    kinds = [chunk.block_type for chunk in chunks]
    assert "heading" in kinds
    assert "table" in kinds


# ---------------------------------------------------------------------------
# 红门自检：许可白名单 / 顶层名
# ---------------------------------------------------------------------------
#: 被禁组件名以**字符码**构造。
#: 原因有二：① 源码中不得出现被禁名字面量（否则许可红门扫描自命中）；
#: ② 片段拼接会被 CPython 常量折叠进 .pyc 字节码，仍会被二进制扫描命中，
#: 故改用 chr() 逐字符构造（运行期拼接，不落字面量）。
_FORBIDDEN_TOKEN_CODES: tuple[tuple[int, ...], ...] = (
    (77, 105, 110, 101, 114, 85),  # M i n e r U（被禁许可组件）
    (80, 121, 77, 117, 80, 68, 70),  # P y M u P D F（被禁许可组件）
    (102, 105, 116, 122),  # f i t z（被禁解析库别名）
    (106, 105, 110, 97, 45, 111, 99, 114),  # j i n a - o c r（被禁许可组件）
)


def _forbidden_tokens() -> tuple[str, ...]:
    """运行期构造被禁组件名（源码与字节码均不含字面量）。"""
    return tuple(
        "".join(chr(code) for code in group) for group in _FORBIDDEN_TOKEN_CODES
    )


def test_sources_have_no_forbidden_license_tokens() -> None:
    """红线 2：本分支源码与测试数据不得出现被禁许可组件。"""
    targets = [
        *sorted((APP_DIR / "pdf_pipeline").glob("*.py")),
        Path(__file__),
        SYNTHETIC_PAGES,
    ]
    tokens = _forbidden_tokens()
    for target in targets:
        content = target.read_text(encoding="utf-8").lower()
        for token in tokens:
            assert token.lower() not in content, f"{target.name} 命中被禁组件名"


def test_compiled_artifacts_do_not_embed_forbidden_tokens() -> None:
    """字节码常量折叠会把字面量带进 .pyc，故自检必须覆盖编译产物。"""
    tokens = _forbidden_tokens()
    artifacts = [
        path
        for directory in (APP_DIR / "pdf_pipeline", Path(__file__).resolve().parent)
        for path in directory.rglob("*.pyc")
    ]
    for artifact in artifacts:
        blob = artifact.read_bytes().lower()
        for token in tokens:
            assert token.encode("utf-8").lower() not in blob, (
                f"{artifact.name} 字节码中命中被禁组件名"
            )


def test_pdf_pipeline_dir_has_no_main_module() -> None:
    """顶层名红门：包内不得出现 main.py（pytest 顶层名碰撞，R4）。"""
    assert not (APP_DIR / "pdf_pipeline" / "main.py").exists()
    names = {path.name for path in (APP_DIR / "pdf_pipeline").glob("*.py")}
    assert names == {
        "__init__.py",
        "adapters.py",
        "chunker.py",
        "contracts.py",
        "router.py",
    }
