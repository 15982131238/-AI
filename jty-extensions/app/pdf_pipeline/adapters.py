# -*- coding: utf-8 -*-
"""pdf_pipeline.adapters —— 三级解析器适配器（协议定义 + Fail-Closed 懒加载）。

本模块只做两件事：
1. **协议/接口定义**：``PageParser`` 协议 + ``ParsedPage`` 数据结构，
   使三级解析器可被**注入替换**（测试用 fake 替身，不跑真实权重）；
2. **Fail-Closed 懒加载入口**：``pypdfium2`` / ``docling`` / ``paddleocr``
   三个依赖**只在真正调用时**导入。

硬约束（红线 2 / 红线 7）：
- **导入本模块绝不触发模型下载**（三个第三方库均只在方法体内 import）；
- 依赖缺失 → 抛 :class:`ParserDependencyError`（消息含安装指引），
  **绝不静默降级**到其它通道（静默降级会让"扫描页"悄悄退回文本抽取，产出错值）；
- 后端初始化/推理失败 → 抛 :class:`ParserRuntimeError`，绝不返回空结果假装成功；
- 仓库零密钥：模型路径、镜像等一切外部配置走环境变量/部署编排，不写死。

上游 API 形态（2026-11-29 本机实测，见日记假设清单）：
- ``pypdfium2.PdfDocument(path).get_page(i)`` → ``PdfPage.get_textpage()``
  → ``PdfTextPage.get_text_bounded()``；
- ``docling.document_converter.DocumentConverter(allowed_formats=[InputFormat.PDF])``
  → ``.convert(path).document.export_to_dict()``；
- ``paddleocr.PaddleOCR(...)``（3.x 默认 PP-StructureV3 流水线）→
  ``.predict(input=path)`` 返回逐页结果。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Protocol, runtime_checkable

from .contracts import Block, PageKind

# ---------------------------------------------------------------------------
# 异常（Fail-Closed 语义载体）
# ---------------------------------------------------------------------------
class ParserError(RuntimeError):
    """解析器通用异常基类。"""


class ParserDependencyError(ParserError):
    """依赖缺失/不可用——**不降级**，直接失败并给出安装指引。"""


class ParserRuntimeError(ParserError):
    """后端初始化或推理失败——**不返回空结果**，直接失败。"""


# ---------------------------------------------------------------------------
# 解析产物
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ParsedPage:
    """单页解析产物（适配器 → 分块器 的交接数据结构）。"""

    page_index: int
    kind: PageKind
    text: str
    blocks: list[Block] = field(default_factory=list)
    width: int = 0
    height: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "page_index": self.page_index,
            "kind": self.kind.value,
            "text": self.text,
            "blocks": [block.to_dict() for block in self.blocks],
            "width": self.width,
            "height": self.height,
        }


# ---------------------------------------------------------------------------
# 协议
# ---------------------------------------------------------------------------
@runtime_checkable
class PageParser(Protocol):
    """三级解析器统一协议。

    实现方约定：
    - ``kind``：该解析器负责的页面级别；
    - ``load()``：**懒加载**后端（导入依赖 + 初始化模型），返回后端对象；
      失败抛 :class:`ParserDependencyError` / :class:`ParserRuntimeError`；
    - ``parse(pdf_path, page_index)``：解析单页，返回 :class:`ParsedPage`。
    """

    kind: PageKind

    def load(self) -> Any:  # pragma: no cover - 协议声明
        ...

    def parse(self, pdf_path: str, page_index: int) -> ParsedPage:  # pragma: no cover
        ...


#: 依赖导入器类型（测试可注入 fake 导入器，验证 Fail-Closed 行为而不装真依赖）
Importer = Callable[[], Any]


class _LazyParser:
    """懒加载基类：把"导入依赖"与"使用后端"彻底分离。"""

    kind: PageKind = PageKind.DIGITAL
    #: 依赖缺失时抛错信息中给出的安装/部署指引（红线 2 许可白名单内）
    dependency_hint: str = ""

    def __init__(self, importer: Importer | None = None) -> None:
        self._importer: Importer = importer or self._import_backend
        self._backend: Any = None

    # -- 子类实现 ---------------------------------------------------------
    def _import_backend(self) -> Any:  # pragma: no cover - 子类覆写
        raise NotImplementedError

    # -- 公开 API ---------------------------------------------------------
    @property
    def is_loaded(self) -> bool:
        """后端是否已加载（未加载说明**没有**触发过模型下载）。"""
        return self._backend is not None

    def load(self) -> Any:
        """懒加载后端（幂等）。

        依赖缺失 → :class:`ParserDependencyError`；
        初始化失败 → :class:`ParserRuntimeError`。
        两者都**不降级**。
        """
        if self._backend is not None:
            return self._backend
        try:
            backend = self._importer()
        except ParserError:
            raise
        except ImportError as exc:
            raise ParserDependencyError(
                f"{type(self).__name__} 缺少必需依赖：{exc}。{self.dependency_hint}"
            ) from exc
        except Exception as exc:  # 初始化期异常同样不得降级
            raise ParserRuntimeError(
                f"{type(self).__name__} 后端初始化失败：{type(exc).__name__}: {exc}"
            ) from exc
        self._backend = backend
        return backend

    def parse(self, pdf_path: str, page_index: int) -> ParsedPage:  # pragma: no cover
        raise NotImplementedError


# ---------------------------------------------------------------------------
# 一级：pypdfium2 快路径（DIGITAL）
# ---------------------------------------------------------------------------
class PdfiumTextParser(_LazyParser):
    """一级解析器：pypdfium2 直接抽取原生文本层。

    只处理**文本层充分**的数字页；不做版面还原（版面还原属二级 Docling）。
    """

    kind = PageKind.DIGITAL
    dependency_hint = (
        "请在容器/环境中安装 pypdfium2（Apache-2.0/BSD-3 许可，允许）；"
        "严禁改用非商用许可组件。"
    )

    def _import_backend(self) -> Any:
        import pypdfium2  # 延迟导入：模块导入期绝不触发（红线 2 / 红线 7）

        return pypdfium2

    def parse(self, pdf_path: str, page_index: int) -> ParsedPage:
        backend = self.load()
        try:
            document = backend.PdfDocument(pdf_path)
            page = document.get_page(page_index)
            width, height = page.get_size()
            text_page = page.get_textpage()
            text = text_page.get_text_bounded() or ""
            text_page.close()
            page.close()
            document.close()
        except Exception as exc:
            raise ParserRuntimeError(
                f"pypdfium2 解析第 {page_index} 页失败：{type(exc).__name__}: {exc}"
            ) from exc

        blocks: list[Block] = []
        if text.strip():
            blocks.append(
                Block(
                    block_type="paragraph",
                    text=text,
                    bbox=(0, 0, 1000, 1000),
                    page_index=page_index,
                )
            )
        return ParsedPage(
            page_index=page_index,
            kind=self.kind,
            text=text,
            blocks=blocks,
            width=int(width),
            height=int(height),
        )


# ---------------------------------------------------------------------------
# 二级：Docling 版面解析（LAYOUT）
# ---------------------------------------------------------------------------
#: Docling 块标签 → 本项目的 block_type 映射
DOCLING_LABEL_MAP: dict[str, str] = {
    "title": "heading",
    "section_header": "heading",
    "page_header": "heading",
    "table": "table",
    "caption": "caption",
    "list_item": "paragraph",
    "text": "paragraph",
    "formula": "paragraph",
    "code": "paragraph",
}


class DoclingLayoutParser(_LazyParser):
    """二级解析器：Docling 版面/表格结构还原。

    说明：Docling 以**整份文档**为处理单位，本适配器按页码从
    ``export_to_dict()`` 的 ``prov.page_no``（1 基）中筛出目标页，
    属于**近似按页**映射；真实逐页精度属 Phase 1C 联调项。
    """

    kind = PageKind.LAYOUT
    dependency_hint = (
        "请在容器/环境中安装 docling（MIT 许可，允许）；"
        "严禁改用非商用许可组件。"
    )

    def _import_backend(self) -> Any:
        from docling.datamodel.base_models import InputFormat  # 延迟导入
        from docling.document_converter import DocumentConverter  # 延迟导入

        return DocumentConverter, InputFormat

    def parse(self, pdf_path: str, page_index: int) -> ParsedPage:
        backend = self.load()
        converter_cls, input_format = backend
        try:
            converter = converter_cls(allowed_formats=[input_format.PDF])
            result = converter.convert(pdf_path)
            document = result.document
            data = document.export_to_dict()
        except Exception as exc:
            raise ParserRuntimeError(
                f"Docling 解析第 {page_index} 页失败：{type(exc).__name__}: {exc}"
            ) from exc

        blocks: list[Block] = []
        texts: list[str] = []
        for item in data.get("texts", []) or []:
            prov = (item.get("prov") or [{}])[0]
            page_no = int(prov.get("page_no", 0) or 0)
            if page_no and page_no != page_index + 1:
                continue
            body = item.get("orig") or item.get("text") or ""
            if isinstance(body, list):
                body = "".join(str(part) for part in body)
            body = str(body)
            if not body.strip():
                continue
            label = str(item.get("label", "") or "")
            block_type = DOCLING_LABEL_MAP.get(label, "paragraph")
            blocks.append(
                Block(
                    block_type=block_type,
                    text=body,
                    bbox=(0, 0, 1000, 1000),
                    page_index=page_index,
                )
            )
            texts.append(body)

        return ParsedPage(
            page_index=page_index,
            kind=self.kind,
            text="\n".join(texts),
            blocks=blocks,
        )


# ---------------------------------------------------------------------------
# 三级：PaddleOCR PP-StructureV3 + PP-OCRv6（SCANNED）
# ---------------------------------------------------------------------------
#: PP-StructureV3 流水线参数（模块级常量；不做版面旋转/摆正，保留原始版面）
PPSTRUCTUREV3_OPTIONS: dict[str, Any] = {
    "use_doc_orientation_classify": False,
    "use_doc_unwarping": False,
    "use_textline_orientation": False,
    "lang": "ch",
}


class PaddleOcrStructureParser(_LazyParser):
    """三级解析器：PaddleOCR（PP-StructureV3 + PP-OCRv6）。

    用于近似纯扫描页；表格结构由 PP-StructureV3 还原，
    文本行由 PP-OCRv6 识别。
    """

    kind = PageKind.SCANNED
    dependency_hint = (
        "请在容器/环境中安装 paddleocr + paddlepaddle（Apache-2.0，允许），"
        "并注意 PaddleOCR 容器强制 numpy<2.0；严禁改用非商用许可组件。"
    )

    def _import_backend(self) -> Any:
        from paddleocr import PaddleOCR  # 延迟导入

        return PaddleOCR

    def load(self) -> Any:
        """懒加载并构造 OCR 实例（模型权重在此刻才可能被下载/加载）。"""
        if self._backend is not None:
            return self._backend
        backend_cls = super().load()
        try:
            self._backend = backend_cls(**PPSTRUCTUREV3_OPTIONS)
        except Exception as exc:
            # 初始化失败必须保持"未加载"状态，否则下次 load() 会把类对象误当实例返回
            self._backend = None
            raise ParserRuntimeError(
                f"PaddleOCR 初始化失败：{type(exc).__name__}: {exc}"
            ) from exc
        return self._backend

    def parse(self, pdf_path: str, page_index: int) -> ParsedPage:
        ocr = self.load()
        try:
            results = list(ocr.predict(input=str(pdf_path)))
        except Exception as exc:
            raise ParserRuntimeError(
                f"PaddleOCR 解析第 {page_index} 页失败：{type(exc).__name__}: {exc}"
            ) from exc

        if page_index >= len(results):
            raise ParserRuntimeError(
                f"PaddleOCR 返回 {len(results)} 页结果，访问第 {page_index} 页越界"
            )

        payload = self._as_payload(results[page_index])
        texts = [str(item) for item in (payload.get("rec_texts") or [])]
        polys = payload.get("rec_polys") or []
        blocks: list[Block] = []
        for position, body in enumerate(texts):
            bbox = self._normalize_bbox(polys, position)
            blocks.append(
                Block(
                    block_type="paragraph",
                    text=body,
                    bbox=bbox,
                    page_index=page_index,
                )
            )
        return ParsedPage(
            page_index=page_index,
            kind=self.kind,
            text="\n".join(texts),
            blocks=blocks,
        )

    # -- 内部工具 ---------------------------------------------------------
    @staticmethod
    def _as_payload(result: Any) -> dict[str, Any]:
        """把 PaddleOCR 的预测结果统一成 dict 形态（不同版本形态差异在此收敛）。"""
        for attribute in ("json", "res"):
            payload = getattr(result, attribute, None)
            if payload is None:
                continue
            if callable(payload):
                payload = payload()
            if isinstance(payload, dict):
                inner = payload.get("res")
                if isinstance(inner, dict):
                    return inner
                return payload
            if isinstance(payload, list) and payload and isinstance(payload[0], dict):
                return payload[0]
        if isinstance(result, dict):
            return result
        return {}

    @staticmethod
    def _normalize_bbox(polys: Any, position: int) -> tuple[int, int, int, int]:
        """把 OCR 文本框像素坐标归一化到 0–1000（按同页所有框的外接范围换算）。"""
        points: list[list[float]] = []
        if isinstance(polys, (list, tuple)):
            for poly in polys:
                if isinstance(poly, (list, tuple)) and len(poly) >= 2:
                    points.append([float(poly[0][0]), float(poly[0][1])])
        if not points or position >= len(polys):
            return (0, 0, 1000, 1000)
        xs = [point[0] for point in points]
        ys = [point[1] for point in points]
        min_x, max_x = min(xs), max(xs)
        min_y, max_y = min(ys), max(ys)
        span_x = max_x - min_x or 1.0
        span_y = max_y - min_y or 1.0
        target = polys[position]
        x0 = float(target[0][0])
        y0 = float(target[0][1])
        x1 = max(float(vertex[0]) for vertex in target)
        y1 = max(float(vertex[1]) for vertex in target)
        left = int(round(((x0 - min_x) / span_x) * 1000))
        right = int(round(((x1 - min_x) / span_x) * 1000))
        top = int(round(((y0 - min_y) / span_y) * 1000))
        bottom = int(round(((y1 - min_y) / span_y) * 1000))
        left = max(0, min(1000, left))
        right = max(left, min(1000, right))
        top = max(0, min(1000, top))
        bottom = max(top, min(1000, bottom))
        return (left, top, right, bottom)


# ---------------------------------------------------------------------------
# 工厂 / 注册表
# ---------------------------------------------------------------------------
#: 解析级别 → 适配器类（注册表：新增解析器必须在此登记，便于红门核查）
PARSER_REGISTRY: dict[PageKind, type[_LazyParser]] = {
    PageKind.DIGITAL: PdfiumTextParser,
    PageKind.LAYOUT: DoclingLayoutParser,
    PageKind.SCANNED: PaddleOcrStructureParser,
}


def get_parser(kind: PageKind, importer: Importer | None = None) -> PageParser:
    """按解析级别取适配器实例（**不加载后端**，调用方随后自行 ``load()``）。

    :param kind: 解析级别（不在注册表内 → ``KeyError``，Fail-Closed）。
    :param importer: 可选依赖导入器（测试注入 fake 替身用）。
    """
    parser_cls = PARSER_REGISTRY[kind]
    return parser_cls(importer=importer)  # type: ignore[call-arg]
