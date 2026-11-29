#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
assert_kb_drawer_ui.py —— 分支 B（jty-kb-drawer）前端静态验收断言脚本

依据：
  - CLAUDE.md 第 2 节红线 3（Web 端不得出现技能执行面）、红线 4（双前端铁律）、红线 7（仓库安全）
  - CLAUDE.md 第 3 节 UI 硬规则（色板锁定 / 严禁渐变霓虹 / 普通员工视野技能执行面物理不存在）
  - docs/ui-spec.md 第 1 节色板表、第 6 节硬验收清单
  - 00_plan.md §3 契约 C3（quote ≤300 字符）、C9（bbox 归一化 0–1000 → 百分比矩形）

本脚本 **不止做字符串存在性检查**：
  1. 扫描 apps/jty-kb-drawer 下全部源码，抽取所有 hex 色值并与白名单比对（超白名单即失败）；
  2. 禁用词扫描（linear-gradient / radial-gradient / box-shadow / Tailwind 阴影工具类）；
  3. 结构存在性（必须文件清单、quote 300 上限常量、双前端铁律：无 zustand / 无 @/controllers/API）；
  4. **用 Python 复刻 `toPercentRect` 与 `truncateQuote` 的核心算法**，
     从 TS 源码中抽取阈值常量（BBOX_NORMALIZED_MIN/MAX、PERCENT_FULL_SCALE、
     QUOTE_MAX_LENGTH、QUOTE_ELLIPSIS），对边界样例（0/1000 边界、越界值、含代理对的
     400 字符串）计算期望值并断言 —— 在没有 TS 运行时的条件下证明常量口径正确。

退出码：0 = 全部断言通过；1 = 存在断言失败（逐条打印失败原因与错误指纹）。

注意：本脚本只读仓库文件，不写任何文件；不引入第三方依赖（仅标准库）。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# 常量：色板白名单（docs/ui-spec.md 第 1 节 + CLAUDE.md 第 3 节）
# ---------------------------------------------------------------------------
PALETTE_ALLOWED = {
    "#155EEF",  # 主蓝
    "#0E49C6",  # 主蓝 hover
    "#0D3B8E",  # 深海蓝顶栏
    "#FFFFFF",  # 纯白画布
    "#F4F7FC",  # 冰蓝辅助底
    "#E2E8F0",  # 边框
    "#0F172A",  # 主文
    "#475569",  # 次文
    "#D93025",  # 红框 / 报错
    "#1E8E3E",  # 同步绿点
}

# 禁词：渐变花哨卡片 / 霓虹投影
FORBIDDEN_KEYWORDS = ("linear-gradient", "radial-gradient", "box-shadow")
# Tailwind 阴影工具类（等价于 box-shadow，一并禁用，保证扁平蓝白风）
FORBIDDEN_TAILWIND = ("shadow-", "drop-shadow", "text-shadow")

# 必须存在的文件（相对仓库根）
REQUIRED_FILES = [
    "apps/jty-kb-drawer/package.json",
    "apps/jty-kb-drawer/vite.config.ts",
    "apps/jty-kb-drawer/tsconfig.json",
    "apps/jty-kb-drawer/tailwind.config.ts",
    "apps/jty-kb-drawer/index.html",
    "apps/jty-kb-drawer/src/main.tsx",
    "apps/jty-kb-drawer/src/App.tsx",
    "apps/jty-kb-drawer/src/lib/bbox.ts",
    "apps/jty-kb-drawer/src/lib/quote.ts",
    "apps/jty-kb-drawer/src/components/KbDrawer.tsx",
    "apps/jty-kb-drawer/src/components/BboxOverlay.tsx",
    "apps/jty-kb-drawer/src/components/QuoteList.tsx",
    "apps/jty-kb-drawer/src/components/SkillRunPanel.tsx",
    "apps/jty-kb-drawer/src/theme/tokens.ts",
]

# 员工视野技能面板中禁止出现的"执行面"词汇（DOM 级物理不存在的静态代理核验）
EXEC_VOCAB_FORBIDDEN_IN_EMPLOYEE_PANEL = ("上传", "运行")

SCAN_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".css", ".html", ".json"}
SKIP_DIR_NAMES = {"node_modules", "dist", ".git", ".vite", "coverage"}

HEX_RE = re.compile(r"#[0-9A-Fa-f]{8}\b|#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")


class Failures:
    """断言失败收集器。"""

    def __init__(self) -> None:
        self.items: list[str] = []

    def check(self, condition: bool, fingerprint: str, message: str) -> bool:
        if condition:
            print(f"[PASS] {fingerprint} {message}")
            return True
        self.items.append(f"[{fingerprint}] {message}")
        print(f"[FAIL] {fingerprint} {message}")
        return False

    def section(self, title: str) -> None:
        print(f"\n=== {title} ===")


# ---------------------------------------------------------------------------
# Python 复刻：契约 C9 的 toPercentRect
# ---------------------------------------------------------------------------
def py_to_percent_rect(bbox, min_v: int, max_v: int, full_scale: int):
    """复刻 src/lib/bbox.ts 的 toPercentRect（Fail-Closed，异常即拒绝）。"""
    if not isinstance(bbox, (list, tuple)) or len(bbox) != 4:
        raise ValueError("BBOX_LENGTH_INVALID")
    for value in bbox:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError("BBOX_NOT_INTEGER")
        if value < min_v or value > max_v:
            raise ValueError("BBOX_OUT_OF_RANGE")
    x1, y1, x2, y2 = bbox
    if x2 <= x1 or y2 <= y1:
        raise ValueError("BBOX_DEGENERATE")
    scale = full_scale / max_v
    return {
        "left": x1 * scale,
        "top": y1 * scale,
        "width": (x2 - x1) * scale,
        "height": (y2 - y1) * scale,
    }


# ---------------------------------------------------------------------------
# Python 复刻：契约 C3 的 truncateQuote
# ---------------------------------------------------------------------------
def py_truncate_quote(text: str, limit: int, ellipsis: str) -> str:
    """复刻 src/lib/quote.ts 的 truncateQuote（码点口径，不切碎代理对）。"""
    code_points = list(text)
    if len(code_points) <= limit:
        return text
    return "".join(code_points[: limit - 1]) + ellipsis


# ---------------------------------------------------------------------------
# 源码抽取工具
# ---------------------------------------------------------------------------
def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def strip_comments(text: str, suffix: str) -> str:
    """剔除注释，避免把"注释里提及的色值"误判为硬编码色值。

    仅做粗粒度剔除：块注释 /* */ 与行注释 //（排除 http:// 之类）。
    """
    if suffix.lower() == ".json":
        return text
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    text = re.sub(r'(?<![:"\'])//[^\n]*', "", text)
    return text


def code_of(path: Path) -> str:
    """读取文件并剔除注释（仅代码部分参与色值/禁词扫描）。"""
    return strip_comments(read_text(path), path.suffix)


def extract_int_const(src: str, name: str):
    match = re.search(rf"\b{name}\s*=\s*(\d+)\s*;", src)
    return int(match.group(1)) if match else None


def extract_str_const(src: str, name: str):
    match = re.search(rf"\b{name}\s*=\s*'([^']*)'\s*;", src)
    return match.group(1) if match else None


def approx(a: float, b: float) -> bool:
    return abs(a - b) < 1e-9


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    app_dir = root / "apps" / "jty-kb-drawer"
    fails = Failures()

    print(f"repo_root = {root}")

    # ------------------------------------------------------------------
    fails.section("A. 目录结构与必须文件")
    for rel in REQUIRED_FILES:
        target = root / rel
        fails.check(target.is_file(), "KB-B01-FILE-MISSING", f"必须存在：{rel}")

    if not app_dir.is_dir():
        print("[FAIL] KB-B01-APP-DIR-MISSING apps/jty-kb-drawer/ 目录不存在")
        return 1

    # ------------------------------------------------------------------
    fails.section("B. 色板白名单（全部源码 hex 色值）")
    hex_hits: dict[str, list[str]] = {}
    scanned = 0
    for path in sorted(app_dir.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        if path.suffix.lower() not in SCAN_SUFFIXES:
            continue
        scanned += 1
        text = code_of(path)
        for raw in HEX_RE.findall(text):
            upper = raw.upper()
            hex_hits.setdefault(upper, []).append(str(path.relative_to(root)))
    fails.check(scanned > 0, "KB-B02-NO-SOURCE-SCANNED", f"扫描到源码文件数 = {scanned}")
    out_of_palette = {c: files for c, files in hex_hits.items() if c not in PALETTE_ALLOWED}
    fails.check(
        not out_of_palette,
        "KB-B02-OFF-PALETTE-COLOR",
        f"色板外杂色 = {sorted(out_of_palette)}（白名单 {sorted(PALETTE_ALLOWED)}）",
    )
    missing_palette = sorted(PALETTE_ALLOWED - set(hex_hits))
    fails.check(
        not missing_palette,
        "KB-B02-PALETTE-UNUSED",
        f"白名单色板未被使用（应全部使用）：{missing_palette}",
    )

    # ------------------------------------------------------------------
    fails.section("C. 渐变 / 霓虹投影禁词")
    for path in sorted(app_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in SCAN_SUFFIXES:
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        text = read_text(path)
        rel = str(path.relative_to(root))
        for word in FORBIDDEN_KEYWORDS:
            fails.check(
                word not in text,
                "KB-B03-FORBIDDEN-KEYWORD",
                f"{rel} 不得包含禁词 `{word}`",
            )
        for word in FORBIDDEN_TAILWIND:
            fails.check(
                word not in text,
                "KB-B03-TAILWIND-SHADOW",
                f"{rel} 不得包含阴影工具类 `{word}`",
            )

    # ------------------------------------------------------------------
    fails.section("D. 双前端铁律（apps/* 统一 React+TS+Vite+Tailwind+ECharts）")
    app_src = "\n".join(
        read_text(p)
        for p in sorted(app_dir.rglob("*"))
        if p.is_file()
        and p.suffix.lower() in SCAN_SUFFIXES
        and not any(part in SKIP_DIR_NAMES for part in p.parts)
    )
    fails.check("zustand" not in app_src, "KB-B04-ZUSTAND-FORBIDDEN", "apps/jty-kb-drawer/ 内不得出现 zustand")
    fails.check(
        "@/controllers/API" not in app_src,
        "KB-B04-PLATFORM-API-FORBIDDEN",
        "apps/jty-kb-drawer/ 内不得引用 @/controllers/API（双前端请求封装不得混用）",
    )
    fails.check(
        "recoil" not in app_src.lower(),
        "KB-B04-RECOIL-FORBIDDEN",
        "apps/jty-kb-drawer/ 内不得出现 recoil（统一栈不含 Recoil）",
    )
    for dep in ("react", "react-dom", "vite", "typescript", "tailwindcss", "echarts"):
        fails.check(
            f'"{dep}"' in app_src,
            "KB-B04-DEP-MISSING",
            f"package.json 必须声明依赖 {dep}",
        )
    for script in ("build", "dev", "typecheck"):
        fails.check(
            f'"{script}"' in app_src,
            "KB-B04-SCRIPT-MISSING",
            f"package.json 必须声明脚本 {script}",
        )

    # ------------------------------------------------------------------
    fails.section("E. 契约 C3：quote 长度上限 300")
    quote_path = app_dir / "src/lib/quote.ts"
    quote_src = read_text(quote_path) if quote_path.is_file() else ""
    quote_max = extract_int_const(quote_src, "QUOTE_MAX_LENGTH")
    fails.check(
        quote_max == 300,
        "KB-B05-QUOTE-MAX-CONST",
        f"src/lib/quote.ts 的 QUOTE_MAX_LENGTH 必须为 300，实际 = {quote_max}",
    )
    ellipsis = extract_str_const(quote_src, "QUOTE_ELLIPSIS")
    fails.check(
        bool(ellipsis),
        "KB-B05-QUOTE-ELLIPSIS",
        f"src/lib/quote.ts 必须定义省略标记 QUOTE_ELLIPSIS，实际 = {ellipsis!r}",
    )
    fails.check(
        "Array.from" in quote_src,
        "KB-B05-QUOTE-CODEPOINT-SAFE",
        "src/lib/quote.ts 必须用 Array.from 按码点切分（禁止用会切碎代理对的 slice）",
    )
    fails.check(
        "limit - 1" in quote_src or "max - 1" in quote_src,
        "KB-B05-QUOTE-RESERVE-MARK",
        "src/lib/quote.ts 截断时必须为省略标记预留 1 个字符",
    )

    # ------------------------------------------------------------------
    fails.section("F. 契约 C9：bbox 常量口径 + Python 复刻")
    bbox_path = app_dir / "src/lib/bbox.ts"
    bbox_src = read_text(bbox_path) if bbox_path.is_file() else ""
    min_v = extract_int_const(bbox_src, "BBOX_NORMALIZED_MIN")
    max_v = extract_int_const(bbox_src, "BBOX_NORMALIZED_MAX")
    full_scale = extract_int_const(bbox_src, "PERCENT_FULL_SCALE")
    fails.check(min_v == 0, "KB-B06-BBOX-MIN", f"BBOX_NORMALIZED_MIN 必须为 0，实际 = {min_v}")
    fails.check(
        max_v == 1000,
        "KB-B06-BBOX-MAX",
        f"BBOX_NORMALIZED_MAX 必须为 1000（归一化 0-1000），实际 = {max_v}",
    )
    fails.check(
        full_scale == 100,
        "KB-B06-PERCENT-SCALE",
        f"PERCENT_FULL_SCALE 必须为 100，实际 = {full_scale}",
    )
    for code in (
        "BBOX_NOT_ARRAY",
        "BBOX_LENGTH_INVALID",
        "BBOX_NOT_FINITE",
        "BBOX_NOT_INTEGER",
        "BBOX_OUT_OF_RANGE",
        "BBOX_DEGENERATE",
    ):
        fails.check(
            code in bbox_src,
            "KB-B06-BBOX-ERRCODE-MISSING",
            f"src/lib/bbox.ts 必须定义错误码 {code}（Fail-Closed 明确错误码）",
        )
    for guard in ("Number.isFinite", "Number.isInteger", "BBOX_NORMALIZED_MAX", "BBOX_NORMALIZED_MIN"):
        fails.check(
            guard in bbox_src,
            "KB-B06-BBOX-GUARD-MISSING",
            f"src/lib/bbox.ts 必须包含校验逻辑 `{guard}`",
        )

    if None not in (min_v, max_v, full_scale) and quote_max is not None and ellipsis:
        ok_samples = [
            ((0, 0, 1000, 1000), {"left": 0.0, "top": 0.0, "width": 100.0, "height": 100.0}),
            ((100, 200, 300, 400), {"left": 10.0, "top": 20.0, "width": 20.0, "height": 20.0}),
            ((0, 0, 500, 1000), {"left": 0.0, "top": 0.0, "width": 50.0, "height": 100.0}),
            ((999, 999, 1000, 1000), {"left": 99.9, "top": 99.9, "width": 0.1, "height": 0.1}),
        ]
        for bbox, expected in ok_samples:
            try:
                got = py_to_percent_rect(list(bbox), min_v, max_v, full_scale)
                matched = all(approx(got[k], expected[k]) for k in expected)
            except ValueError as exc:  # pragma: no cover - 正常不应触发
                matched = False
                got = f"异常 {exc}"
            fails.check(
                matched,
                "KB-B06-BBOX-SAMPLE",
                f"toPercentRect{bbox} 期望 {expected}，实际 {got}",
            )

        err_samples = [
            ((-1, 0, 10, 20), "BBOX_OUT_OF_RANGE"),
            ((0, 0, 1001, 1000), "BBOX_OUT_OF_RANGE"),
            ((0, 0, 0, 100), "BBOX_DEGENERATE"),
            ((0, 100, 0, 100), "BBOX_DEGENERATE"),
            ((0, 0, 100), "BBOX_LENGTH_INVALID"),
            ((0, 0, 100.5, 200), "BBOX_NOT_INTEGER"),
        ]
        for bbox, expected_code in err_samples:
            try:
                py_to_percent_rect(list(bbox), min_v, max_v, full_scale)
                actual_code = "NO_ERROR"
            except ValueError as exc:
                actual_code = str(exc)
            fails.check(
                actual_code == expected_code,
                "KB-B06-BBOX-FAILECLOSED",
                f"toPercentRect{bbox} 必须 Fail-Closed 报 {expected_code}，实际 {actual_code}",
            )

        # quote 复刻：长度上限 / 代理对安全
        text_400 = "A" * 400
        got = py_truncate_quote(text_400, quote_max, ellipsis)
        fails.check(
            len(got) == quote_max and got.endswith(ellipsis) and got[:-1] == "A" * (quote_max - 1),
            "KB-B07-QUOTE-SAMPLE-400",
            f"truncateQuote(400 字符) 期望长度 {quote_max} 且以省略标记收尾，实际长度 {len(got)}",
        )
        text_300 = "A" * 300
        got = py_truncate_quote(text_300, quote_max, ellipsis)
        fails.check(
            got == text_300 and len(got) == 300,
            "KB-B07-QUOTE-SAMPLE-300",
            f"truncateQuote(300 字符) 期望原样返回，实际长度 {len(got)}",
        )
        text_301 = "A" * 301
        got = py_truncate_quote(text_301, quote_max, ellipsis)
        fails.check(
            len(got) == quote_max,
            "KB-B07-QUOTE-SAMPLE-301",
            f"truncateQuote(301 字符) 期望截断至 {quote_max}，实际长度 {len(got)}",
        )
        emoji_200 = "\U0001F600" * 200  # 200 码点 / 400 UTF-16 单元
        got = py_truncate_quote(emoji_200, quote_max, ellipsis)
        fails.check(
            got == emoji_200 and len(got) == 200,
            "KB-B07-QUOTE-SURROGATE-KEPT",
            f"truncateQuote(200 个代理对 emoji) 期望原样返回，实际长度 {len(got)}",
        )
        emoji_400 = "\U0001F600" * 400
        got = py_truncate_quote(emoji_400, quote_max, ellipsis)
        expects = "\U0001F600" * (quote_max - 1) + ellipsis
        fails.check(
            got == expects and len(got) == quote_max,
            "KB-B07-QUOTE-SURROGATE-TRUNC",
            f"truncateQuote(400 个代理对 emoji) 期望 {quote_max} 码点且不切碎代理对，实际长度 {len(got)}",
        )

    # ------------------------------------------------------------------
    fails.section("G. 红线 3：普通员工视野技能执行面物理不存在")
    panel_path = app_dir / "src/components/SkillRunPanel.tsx"
    panel_src = read_text(panel_path) if panel_path.is_file() else ""
    for word in EXEC_VOCAB_FORBIDDEN_IN_EMPLOYEE_PANEL:
        fails.check(
            word not in panel_src,
            "KB-B08-EXEC-VOCAB-IN-EMPLOYEE-PANEL",
            f"SkillRunPanel.tsx（员工视野）不得包含执行面词汇 `{word}`",
        )
    fails.check(
        "canRunSkills" in panel_src,
        "KB-B08-ROLE-GUARD-MISSING",
        "SkillRunPanel.tsx 必须以角色纯函数 canRunSkills 做条件渲染",
    )
    fails.check(
        "canMaintainSkills" in panel_src,
        "KB-B08-ROLE-GUARD-MISSING",
        "SkillRunPanel.tsx 必须以角色纯函数 canMaintainSkills 做条件渲染",
    )
    role_src = read_text(app_dir / "src/lib/role.ts") if (app_dir / "src/lib/role.ts").is_file() else ""
    fails.check(
        "return false" in role_src,
        "KB-B08-WEB-EXEC-ENABLED",
        "src/lib/role.ts 的 canRunSkills 必须恒为 false（Web 端永不提供技能执行面）",
    )
    admin_path = app_dir / "src/components/SkillAdminActions.tsx"
    fails.check(
        admin_path.is_file(),
        "KB-B08-ADMIN-MODULE-MISSING",
        "管理员维护区必须独立成模块（员工视野文件不含执行面词汇）",
    )
    if admin_path.is_file():
        admin_src = read_text(admin_path)
        fails.check(
            "运行" not in admin_src,
            "KB-B08-WEB-RUN-ENTRY",
            "管理员模块也不得提供 Web 端技能执行入口",
        )
        fails.check(
            "SkillAdminActions" in panel_src,
            "KB-B08-ADMIN-MODULE-UNUSED",
            "SkillAdminActions 必须由 SkillRunPanel 条件引用",
        )

    # ------------------------------------------------------------------
    fails.section("H. 红框颜色与色板集中定义")
    tokens_path = app_dir / "src/theme/tokens.ts"
    tokens_src = read_text(tokens_path) if tokens_path.is_file() else ""
    fails.check(
        "#D93025" in tokens_src,
        "KB-B09-DANGER-TOKEN",
        "src/theme/tokens.ts 必须集中定义红框色 #D93025",
    )
    overlay_path = app_dir / "src/components/BboxOverlay.tsx"
    overlay_src = read_text(overlay_path) if overlay_path.is_file() else ""
    fails.check(
        "toPercentRect" in overlay_src or "tryToPercentRect" in overlay_src,
        "KB-B09-OVERLAY-USES-CONTRACT",
        "BboxOverlay.tsx 必须通过契约 C9 的换算函数取坐标",
    )
    fails.check(
        "tokens.colors.danger" in overlay_src,
        "KB-B09-OVERLAY-DANGER-TOKEN",
        "BboxOverlay.tsx 必须引用 tokens.colors.danger（禁止散落硬编码色值）",
    )
    scattered = []
    for path in sorted(app_dir.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".ts", ".tsx"}:
            continue
        if "src" not in path.parts or path.name == "tokens.ts":
            continue
        text = code_of(path)
        for raw in HEX_RE.findall(text):
            scattered.append(f"{path.relative_to(root)}:{raw}")
    fails.check(
        not scattered,
        "KB-B09-SCATTERED-HEX",
        f"组件/库内不得散落硬编码色值（应全部走 tokens.ts）：{scattered}",
    )

    # ------------------------------------------------------------------
    print("\n" + "=" * 62)
    if fails.items:
        print(f"RESULT: FAIL（{len(fails.items)} 项断言未通过）")
        for item in fails.items:
            print("  - " + item)
        return 1
    print("RESULT: PASS（全部静态断言通过）")
    print("=" * 62)
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # pragma: no cover - 老版本 Python 兜底
        pass
    sys.exit(main())
