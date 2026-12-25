#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
assert_ops_dashboard_ui.py —— 审计看板前端（apps/ops-dashboard-ui）静态验收断言脚本

批次沿革：Phase 1C 分支 D（branch-1c-opsui）建立；Phase 1D 分支 A（branch-1d-opsui）增强
（00_plan.md §2 分支 A、§4.1 A1~A7：K1 十二变量、零技术术语词表、字号下限）。

依据：
  - CLAUDE.md 第 2 节红线 4（双前端铁律：apps/* 统一 React+TS+Vite+Tailwind+ECharts，
    严禁引入 Recoil/Zustand/请求封装混用）、红线 6（只读视图）、红线 7（仓库安全）；
  - CLAUDE.md 第 3 节 UI 硬规则（色板锁定 / 严禁渐变花哨卡片与色板外杂色）；
  - docs/ui-spec.md 第 1 节色板（令牌名逐字）、第 4 节 B 布局落地口径、第 6 节硬验收清单
    （第 8 条零技术术语、第 9 条字号下限）；
  - 00_plan.md §3-K3（GET /ext-api/v1/audit/views/{view_name} → {columns, rows, truncated}）
    与 §3-K1（jty-tokens.css 恰 12 个 CSS 变量，名称与色值逐字锁定，旧名 apps/ 下零残留）。

断言分区（指纹前缀）：
  A 结构必须文件          B K1 十二变量恰一次/旧名零残留/TS 对齐副本
  C 两应用 import 共享令牌 D 依赖白名单与脚本  E src 词级禁词
  F K3 路径/视图名/响应字段 G 渐变阴影 fixed 禁词 H 色板白名单
  I vite base             J 禁入文件            K TS 裸 any
  L 中文界面              M 零技术术语（用户可见面禁用词）
  N 字号下限（不小于 13px）
  P 鉴权提示页视觉口径（正文链接可见性 + 页头与登录态顶栏同源）

用法：
  python scripts/assert_ops_dashboard_ui.py            # 正常模式：全部断言通过 → exit 0
  python scripts/assert_ops_dashboard_ui.py --canary   # 金丝雀模式：在临时目录构建违规样本
                                                       # 骨架并断言必须失败（非空转对照）→
                                                       # 检出违规 exit 1；若未检出（断言空转）
                                                       # 则 exit 0 并打印 CANARY-INEFFECTIVE。

退出码语义（与计划书 A1/A2 对齐）：
  A1：正常模式 exit 0 = PASS；exit 1 = 存在断言失败。
  A2：--canary 期望 exit 非 0（= 断言在违规样本上确实失败，非空转）。

M / N 分区口径（Phase 1D 增补）：
  - M「零技术术语」扫描 apps/ops-dashboard-ui/src 下全部 .ts/.tsx，**除**契约模块
    src/lib/api.ts、src/lib/types.ts（视图名、原始列名、契约字段名的唯一出处）、
    词表夹具 src/lib/__tests__/bannedTerms.ts（禁用词表定义本身，显式清单豁免）与测试文件
    （*.test.* / *.spec.* 文件名口径，同 assert_smart_query_ui.py）。先剔注释再匹配，注释里的技术词不计。
    渲染后的实际文本由前端单测（react-dom/server 静态渲染）兜底，词表与本脚本逐项一致。
  - N「字号下限」扫描 apps/ops-dashboard-ui 下全部源码（不含测试文件）：
    text-xs 出现即违规；fontSize / font-size / font 简写 / text-[Npx] / text-[Nrem] 的
    换算像素值小于 13 即违规（rem 按 16px 折算）。

注意：本脚本只读仓库文件；canary 模式仅在系统临时目录写合成样本，绝不改动真实文件。
规则函数（find_banned_terms / find_font_floor_violations 等）均为纯函数，
由 tests/test_ops_dashboard_ui.py 用合成样例逐条证明「能命中、不跨注释、不误报」。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

# ---------------------------------------------------------------------------
# K1 契约：共享令牌十二变量（变量名, 色值）逐字锁定（00_plan.md §3-K1）
# ---------------------------------------------------------------------------
K1_TOKENS: tuple[tuple[str, str], ...] = (
    ("--jty-primary", "#155EEF"),
    ("--jty-primary-hover", "#0E49C6"),
    ("--jty-primary-soft", "#EBF2FF"),
    ("--jty-primary-alt", "#1A73E8"),
    ("--jty-nav-deep", "#0D3B8E"),
    ("--jty-bg-canvas", "#FFFFFF"),
    ("--jty-bg-subtle", "#F4F7FC"),
    ("--jty-border", "#E2E8F0"),
    ("--jty-text-main", "#0F172A"),
    ("--jty-text-muted", "#475569"),
    ("--jty-danger", "#D93025"),
    ("--jty-success", "#1E8E3E"),
)

K1_TOKEN_NAMES = frozenset(name for name, _ in K1_TOKENS)

#: Phase 1D 起退役的 5 个偏离命名：apps/ 下代码与注释均零残留（CMD-A6 同口径）
K1_RETIRED_NAMES: tuple[str, ...] = (
    "--jty-topbar",
    "--jty-canvas",
    "--jty-bg-ice",
    "--jty-text-sub",
    "--jty-sync-green",
)

PALETTE_ALLOWED = {value for _, value in K1_TOKENS}

# 必须存在的文件（相对仓库根）
REQUIRED_FILES: tuple[str, ...] = (
    "apps/jty-tokens.css",
    "apps/ops-dashboard-ui/package.json",
    "apps/ops-dashboard-ui/vite.config.ts",
    "apps/ops-dashboard-ui/tsconfig.json",
    "apps/ops-dashboard-ui/tailwind.config.ts",
    "apps/ops-dashboard-ui/postcss.config.js",
    "apps/ops-dashboard-ui/index.html",
    "apps/ops-dashboard-ui/src/main.tsx",
    "apps/ops-dashboard-ui/src/App.tsx",
    "apps/ops-dashboard-ui/src/index.css",
    "apps/ops-dashboard-ui/src/theme/tokens.ts",
    "apps/ops-dashboard-ui/src/lib/types.ts",
    "apps/ops-dashboard-ui/src/lib/api.ts",
    "apps/ops-dashboard-ui/src/lib/view.ts",
    "apps/ops-dashboard-ui/src/lib/csv.ts",
    "apps/ops-dashboard-ui/src/lib/auditActions.ts",
    "apps/ops-dashboard-ui/src/lib/labels.ts",
    "apps/ops-dashboard-ui/src/lib/useAuditViews.ts",
    "apps/ops-dashboard-ui/src/components/OpsTopBar.tsx",
    "apps/ops-dashboard-ui/src/components/OpsSection.tsx",
    "apps/ops-dashboard-ui/src/components/OpsSelect.tsx",
    "apps/ops-dashboard-ui/src/components/OpsKpiCards.tsx",
    "apps/ops-dashboard-ui/src/components/OpsErrorBanner.tsx",
    "apps/ops-dashboard-ui/src/components/DeptCallChart.tsx",
    "apps/ops-dashboard-ui/src/components/TokenTrendChart.tsx",
    "apps/ops-dashboard-ui/src/components/OpsTabs.tsx",
    "apps/ops-dashboard-ui/src/components/AuditEventsTable.tsx",
    "apps/ops-dashboard-ui/src/components/KbSpaceTable.tsx",
    "apps/ops-dashboard-ui/src/components/OpsAuthNotice.tsx",
    # 共享顶栏外壳（登录态顶栏与鉴权提示页共用，保证两处页头逐像素一致）
    "apps/ops-dashboard-ui/src/components/OpsHeaderShell.tsx",
    # 页头图标（与另两个应用同口径：院徽 favicon）
    "apps/ops-dashboard-ui/public/favicon.svg",
    # 前端单测（A7：导出所见即所得、渲染后文本不含禁用词，由 pnpm test 覆盖）
    "apps/ops-dashboard-ui/src/lib/__tests__/view.test.ts",
    "apps/ops-dashboard-ui/src/lib/__tests__/csv.test.ts",
    "apps/ops-dashboard-ui/src/lib/__tests__/api.test.ts",
    "apps/ops-dashboard-ui/src/lib/__tests__/useAuditViews.test.ts",
    "apps/ops-dashboard-ui/src/components/__tests__/render.test.tsx",
    "apps/ops-dashboard-ui/src/components/__tests__/OpsAuthNotice.test.tsx",
    "apps/jty-kb-drawer/src/index.css",
    "apps/jty-kb-drawer/src/theme/tokens.ts",
)

# 统一栈必需依赖（dependencies ∪ devDependencies）；vitest 为 Phase 1D 引入的单测框架
REQUIRED_DEPS: tuple[str, ...] = (
    "react", "react-dom", "typescript", "vite", "tailwindcss", "echarts", "vitest",
)
# 必须声明的 npm 脚本（test = vitest run，A4 前端四连之一）
REQUIRED_SCRIPTS: tuple[str, ...] = ("dev", "build", "typecheck", "test")
# 违禁依赖（红线 4：apps/* 禁 Recoil/Zustand/请求封装库/@ui 形态）
BANNED_DEP_NAMES = {"recoil", "zustand", "axios"}
BANNED_DEP_PREFIXES = ("@ui/",)

# src 词级禁词（子串级，与 1B kb-drawer 断言同款口径）
SRC_BANNED_WORDS: tuple[str, ...] = ("recoil", "zustand", "axios")

# K3 契约
K3_API_PATH = "/ext-api/v1/audit/views/"
K3_VIEW_NAMES: tuple[str, ...] = (
    "v_jty_daily_chat_metrics",
    "v_jty_dept_token_usage",
    "v_jty_kb_asset_summary",
    "v_jty_audit_events",
)

# 渐变/阴影/固定定位禁词（静态可断言形态：一律禁止，白/冰蓝系渐变亦不使用）
FORBIDDEN_STYLE_WORDS: tuple[str, ...] = (
    "linear-gradient",
    "radial-gradient",
    "conic-gradient",
    "box-shadow",
    "drop-shadow",
    "text-shadow",
    "shadow-",
)
POSITION_FIXED_RE = re.compile(r"position\s*:\s*['\"]?fixed['\"]?")

# TS 裸 any 三形态
ANY_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r":\s*any\b"),
    re.compile(r"\bas\s+any\b"),
    re.compile(r"<any>"),
)

# @import 共享令牌（两应用 src/index.css 相对路径）
IMPORT_SHARED_RE = re.compile(r"@import\s+['\"]\.\./\.\./jty-tokens\.css['\"]")

# 变量「定义行」（行首锚定；先剔注释再匹配）
TOKEN_DEF_RE_TEMPLATE = r"^[ \t]*{name}[ \t]*:[ \t]*{value}[ \t]*;[ \t]*$"

#: 文本中出现的全部令牌变量名（用于「规范外变量名零残留」）
CSS_VAR_USE_RE = re.compile(r"--jty-[a-z0-9-]+")
#: 共享令牌文件内 :root 下定义的变量名（行首锚定）
CSS_VAR_DEF_RE = re.compile(r"^[ \t]*(--jty-[a-z0-9-]+)[ \t]*:", re.M)

# HEX 色值（3/6/8 位）
HEX_RE = re.compile(r"#[0-9A-Fa-f]{8}\b|#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")

# ---------------------------------------------------------------------------
# M 零技术术语：用户可见面禁用词（docs/ui-spec.md 第 6 节第 8 条）
# ---------------------------------------------------------------------------
#: 禁用词表。前 15 项为计划书 §2(9) 点名的最低词表（逐字），其后为同属程序术语的补充项。
USER_FACING_BANNED_TERMS: tuple[str, ...] = (
    # ---- 计划书最低词表 ----
    "v_jty_",          # 只读视图名前缀
    "truncated",       # 契约字段名 / 程序术语
    "结果集",
    "截断",
    "接口",
    "窗口",
    "/ext-api/",       # 接口路径
    "数据源：",        # 脚注形态的数据来源说明
    "metadata",        # 原始列名
    "event_time",      # 原始列名
    "target_id",       # 原始列名
    "stat_date",       # 原始列名
    "dept_id",         # 原始列名
    "space_id",        # 原始列名
    "JSON",            # 程序术语 / 原始结构
    # ---- 补充（同属程序术语 / 原始口径）----
    "数据源:",         # 半角冒号变体
    "HTTP",
    "API",
    "MCP",
    "SQL",
    "视图",
)

#: 不参与零技术术语扫描的文件（相对 apps/ops-dashboard-ui）：契约模块是技术词汇的唯一
#: 出处；词表夹具 bannedTerms.ts 为禁用词表定义本身（P2-1 口径统一后 __tests__/ 目录
#: 不再豁免，该文件改由本清单显式豁免——词汇表唯一出处，与契约模块同类）。
JARGON_EXEMPT_REL: frozenset[str] = frozenset({
    "src/lib/api.ts",
    "src/lib/types.ts",
    "src/lib/__tests__/bannedTerms.ts",
})

# ---------------------------------------------------------------------------
# F3：401（未登录）与 403（无权限）必须区分为两类鉴权错误
# ---------------------------------------------------------------------------
AUTH_401_OK_RE = re.compile(r"status\s*===\s*401\s*\)\s*\{[^}]*'unauthenticated'")
AUTH_403_OK_RE = re.compile(r"status\s*===\s*403\s*\)\s*\{[^}]*'denied'")
AUTH_401_WRONG_RE = re.compile(r"status\s*===\s*401\s*\)\s*\{[^}]*'denied'")
AUTH_403_WRONG_RE = re.compile(r"status\s*===\s*403\s*\)\s*\{[^}]*'unauthenticated'")

#: 测试文件识别：*.test.* / *.spec.* 文件名（同 assert_smart_query_ui.py 口径；
#: __tests__/ 目录不再参与豁免判定）
TEST_FILE_NAME_RE = re.compile(r"\.(test|spec)\.(ts|tsx|js|jsx|mts|cts)$", re.I)

# ---------------------------------------------------------------------------
# P17：鉴权提示页的视觉口径（总控 Chromium 截图复核后新增）
#   ① 正文「返回工作台」链接必须用主色文字链接类（浅色画布上白字白底不可见）；
#   ② 提示页页头必须复用登录态顶栏的共享组件（标准高度 + 返回箭头），不得手写。
# ---------------------------------------------------------------------------
#: 正文主色文字链接类（颜色只经共享令牌变量引用，见 src/index.css 的 .jty-link）
NOTICE_LINK_CLASS = "jty-link"
#: 顶栏链接类（深蓝底白字）：仅限顶栏内使用，提示页正文不得使用
TOPBAR_LINK_CLASS = "jty-topbar-link"
#: 共享顶栏组件的相对路径与导入形态
HEADER_SHELL_REL = "src/components/OpsHeaderShell.tsx"
HEADER_SHELL_IMPORT_RE = re.compile(r"from\s*['\"]\./OpsHeaderShell['\"]")
#: 标准顶栏高度来源（tokens.headerHeight = 56px，ui-spec 顶栏口径）
HEADER_HEIGHT_RE = re.compile(r"tokens\.headerHeight")
#: 返回箭头（与登录态顶栏逐字一致的同一段 path）
HEADER_ARROW_PATH = "M8.5 3 4.5 7l4 4"
#: .jty-link 的样式定义（主色 / 悬停主色 / 下划线）
LINK_CSS_DEF_RE = re.compile(r"\.jty-link\s*\{[^}]*color:\s*var\(--jty-primary\)")
LINK_CSS_HOVER_RE = re.compile(
    r"\.jty-link:hover\s*\{[^}]*color:\s*var\(--jty-primary-hover\)[^}]*text-decoration:\s*underline"
)

# ---------------------------------------------------------------------------
# N 字号下限（docs/ui-spec.md 第 6 节第 9 条：辅助说明不小于 13px）
# ---------------------------------------------------------------------------
FONT_FLOOR_PX = 13.0
#: rem → px 折算基准（浏览器根字号默认 16px；本工程未改写 html 字号）
REM_PX = 16.0

#: Tailwind 超小字号工具类（含响应式/状态前缀，如 sm:text-xs）
TEXT_XS_RE = re.compile(r"(?<![A-Za-z0-9_-])text-xs(?![A-Za-z0-9_-])")
#: fontSize / font-size（键可带引号；数值可为字符串，可带 px / rem，可带 JSX 花括号）
FONT_SIZE_RE = re.compile(
    r"(?<![A-Za-z])font(?:Size|-size)['\"]?\s*[:=]\s*['\"{]?\s*(\d+(?:\.\d+)?)\s*(px|rem)?",
)
#: font 简写（必须带单位，避免与 font-weight 等混淆）
FONT_SHORTHAND_RE = re.compile(r"(?<![A-Za-z-])font\s*:\s*['\"]?(\d+(?:\.\d+)?)(px|rem)\b")
#: Tailwind 任意值字号 text-[Npx] / text-[Nrem]（缺单位按 px）
TEXT_ARBITRARY_FONT_RE = re.compile(r"text-\[(\d+(?:\.\d+)?)\s*(px|rem)?\]")

# 禁入文件（构建产物/lockfile 不入库）
BANNED_TRACKED_SEGMENTS: tuple[str, ...] = (
    "node_modules",
    "pnpm-lock.yaml",
    "package-lock.json",
    "yarn.lock",
)

SCAN_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".css", ".html", ".json", ".yaml", ".yml"}
SKIP_DIR_NAMES = {"node_modules", "dist", ".git", ".vite", "coverage"}


# ---------------------------------------------------------------------------
# 通用工具（与冒烟脚本同款形态）
# ---------------------------------------------------------------------------
def strip_comments(text: str, suffix: str) -> str:
    """粗粒度注释剔除：css/html 剔块注释；ts/tsx/js 另剔行注释（排除 http:// 形态）。"""
    suffix = suffix.lower()
    if suffix in {".json", ".html"}:
        return text
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    if suffix in {".ts", ".tsx", ".js", ".jsx"}:
        text = re.sub(r'(?<![:"\'])//[^\n]*', "", text)
    return text


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def code_of(path: Path) -> str:
    """读取文件并剔除注释（仅代码部分参与禁词/色值扫描）。"""
    return strip_comments(read_text(path), path.suffix)


def line_of(text: str, offset: int) -> int:
    """偏移量 → 行号（从 1 起）。"""
    return text.count("\n", 0, offset) + 1


def iter_source_files(app_dir: Path):
    """遍历应用目录下参与扫描的源码文件（跳过 node_modules/dist 等）。"""
    if not app_dir.is_dir():
        return
    for path in sorted(app_dir.rglob("*")):
        if not path.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in path.parts):
            continue
        if path.suffix.lower() not in SCAN_SUFFIXES:
            continue
        yield path


def is_test_file(path: Path) -> bool:
    """测试文件 / 测试夹具：文件名为 *.test.* 或 *.spec.*（纯文件名口径，
    与 assert_smart_query_ui.py / assert_member_admin_ui.py 一致；
    __tests__/ 目录不再参与豁免判定，其下非测试命名文件属部署面源码）。"""
    return TEST_FILE_NAME_RE.search(path.name) is not None


def token_def_count(text: str, name: str, value: str) -> int:
    pattern = re.compile(
        TOKEN_DEF_RE_TEMPLATE.format(name=re.escape(name), value=re.escape(value)),
        re.M,
    )
    return len(pattern.findall(text))


def off_catalog_var_names(text: str) -> set[str]:
    """文本中出现的、不在 K1 规范 12 名之内的令牌变量名。"""
    return {name for name in CSS_VAR_USE_RE.findall(text) if name not in K1_TOKEN_NAMES}


# ---------------------------------------------------------------------------
# M / N 规则函数（纯函数，便于单测逐条证明）
# ---------------------------------------------------------------------------
def _term_mode(term: str) -> str:
    """由词形推导匹配方式：
    plain = 子串；ci = 不区分大小写子串；word = ASCII 整词（区分大小写）。
      - 纯 ASCII 且以下划线结尾 → 前缀子串（如 v_jty_）；
      - 纯 ASCII 且含下划线 → 整词（原始列名）；
      - 纯 ASCII 全大写 → 整词（英文缩写）；
      - 其余纯 ASCII → 不区分大小写子串；
      - 含中文或标点 → 子串。
    与前端测试夹具 src/lib/__tests__/bannedTerms.ts 的 termModeOf 同规则。
    """
    if re.fullmatch(r"[A-Za-z0-9_]+", term):
        if term.endswith("_"):
            return "plain"
        if "_" in term:
            return "word"
        if term.isupper():
            return "word"
        return "ci"
    return "plain"


def _term_pattern(term: str) -> re.Pattern[str]:
    mode = _term_mode(term)
    if mode == "ci":
        return re.compile(re.escape(term), re.I)
    if mode == "word":
        return re.compile(r"(?<![A-Za-z0-9_]){}(?![A-Za-z0-9_])".format(re.escape(term)))
    return re.compile(re.escape(term))


TERM_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = tuple(
    (term, _term_pattern(term)) for term in USER_FACING_BANNED_TERMS
)


def find_banned_terms(text: str) -> list[tuple[str, int]]:
    """返回文本中出现的禁用词及首个命中行号 [(词, 行号)]（入参应为已剔注释的代码）。"""
    hits: list[tuple[str, int]] = []
    for term, pattern in TERM_PATTERNS:
        matched = pattern.search(text)
        if matched is not None:
            hits.append((term, line_of(text, matched.start())))
    return hits


def user_facing_scan_files(ops_dir: Path) -> list[Path]:
    """零技术术语扫描集合：src 下全部 .ts/.tsx，除契约模块（api.ts / types.ts）与测试文件。"""
    return [
        path
        for path in iter_source_files(ops_dir)
        if path.suffix.lower() in {".ts", ".tsx"}
        and "src" in path.parts
        and path.relative_to(ops_dir).as_posix() not in JARGON_EXEMPT_REL
        and not is_test_file(path)
    ]


def font_floor_scan_files(ops_dir: Path) -> list[Path]:
    """字号下限扫描集合：应用目录下全部源码文件（不含测试文件与构建产物目录）。"""
    return [path for path in iter_source_files(ops_dir) if not is_test_file(path)]


def find_font_floor_violations(text: str) -> list[str]:
    """返回小于字号下限的写法描述（含行号），如「第 12 行 text-xs」「第 30 行 fontSize=12px」。"""
    found: list[tuple[int, str]] = []
    rules: tuple[tuple[re.Pattern[str], str, bool], ...] = (
        # (正则, 写法名, 数值组下标是否存在)
        (TEXT_XS_RE, "text-xs", False),
        (FONT_SIZE_RE, "fontSize", True),
        (FONT_SHORTHAND_RE, "font", True),
        (TEXT_ARBITRARY_FONT_RE, "text-[..]", True),
    )
    for pattern, label, has_value in rules:
        for matched in pattern.finditer(text):
            if not has_value:
                found.append((line_of(text, matched.start()), label))
                continue
            value = float(matched.group(1))
            unit = matched.group(2) if matched.lastindex and matched.lastindex >= 2 else None
            pixels = value * REM_PX if unit == "rem" else value
            if pixels < FONT_FLOOR_PX:
                found.append((line_of(text, matched.start()), f"{label}={matched.group(0).strip()}"))
    found.sort()
    return [f"第 {line} 行 {desc}" for line, desc in found]


class Failures:
    """断言失败收集器（并打印逐项 PASS/FAIL）。"""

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
# 断言主体：对给定仓库根收集失败项
# ---------------------------------------------------------------------------
def collect_failures(root: Path, *, git_checks: bool = True) -> list[str]:
    """对 root 执行全部分区断言，返回失败清单（空 = 全部通过）。

    :param git_checks: True 时执行 git ls-files 层检查（真实仓库模式）；
                       canary 临时目录无 git 仓库，传 False 跳过 git 子分区。
    """
    apps_dir = root / "apps"
    ops_dir = apps_dir / "ops-dashboard-ui"
    kb_dir = apps_dir / "jty-kb-drawer"
    tokens_css = apps_dir / "jty-tokens.css"
    fails = Failures()

    print(f"repo_root = {root}")

    # ------------------------------------------------------------------
    fails.section("A. 目录结构与必须文件")
    for rel in REQUIRED_FILES:
        fails.check((root / rel).is_file(), "OPS-A01-FILE-MISSING", f"必须存在：{rel}")

    # ------------------------------------------------------------------
    fails.section("B. K1 共享令牌：十二变量名与色值逐字、恰定义一次、旧名零残留")
    if tokens_css.is_file():
        tokens_code = strip_comments(read_text(tokens_css), ".css")
        for name, value in K1_TOKENS:
            count = token_def_count(tokens_code, name, value)
            fails.check(
                count == 1,
                "OPS-B02-K1-TOKEN-DEF",
                f"apps/jty-tokens.css 中 {name}:{value} 应恰定义一次，实际 {count} 次",
            )
        defined = set(CSS_VAR_DEF_RE.findall(tokens_code))
        fails.check(
            defined == K1_TOKEN_NAMES,
            "OPS-B02-K1-TOKEN-SET",
            f"apps/jty-tokens.css 应恰定义 K1 规范 12 个变量，"
            f"多出 {sorted(defined - K1_TOKEN_NAMES)}，缺少 {sorted(K1_TOKEN_NAMES - defined)}",
        )
    else:
        fails.check(False, "OPS-B02-K1-FILE-MISSING", "apps/jty-tokens.css 不存在")

    # apps/ 下（代码与注释）不得出现规范 12 名之外的令牌变量名（含 5 个退役旧名）
    for app_dir in (ops_dir, kb_dir):
        for path in iter_source_files(app_dir):
            bad_names = off_catalog_var_names(read_text(path))
            fails.check(
                not bad_names,
                "OPS-B03-K1-RETIRED-NAME-RESIDUE",
                f"{path.relative_to(root)} 出现 K1 规范之外的令牌变量名 {sorted(bad_names)}"
                f"（退役旧名 {list(K1_RETIRED_NAMES)} 须零残留）",
            )
    if tokens_css.is_file():
        bad_names = off_catalog_var_names(read_text(tokens_css))
        fails.check(
            not bad_names,
            "OPS-B03-K1-RETIRED-NAME-RESIDUE",
            f"apps/jty-tokens.css 出现 K1 规范之外的令牌变量名 {sorted(bad_names)}",
        )

    # 看板 TS 对齐副本必须引用全部 12 个规范变量名
    ops_tokens = ops_dir / "src" / "theme" / "tokens.ts"
    if ops_tokens.is_file():
        ops_tokens_code = strip_comments(read_text(ops_tokens), ".ts")
        missing = [name for name in K1_TOKEN_NAMES if f"'{name}'" not in ops_tokens_code]
        fails.check(
            not missing,
            "OPS-B04-K1-TS-VAR-MAP",
            f"apps/ops-dashboard-ui/src/theme/tokens.ts 的变量映射应覆盖 K1 全部 12 个规范名，缺失 {sorted(missing)}",
        )
    else:
        fails.check(False, "OPS-B04-TS-TOKENS-MISSING", "apps/ops-dashboard-ui/src/theme/tokens.ts 不存在")

    # ------------------------------------------------------------------
    fails.section("C. 两应用均 import 共享令牌（相对路径 ../../jty-tokens.css）")
    for label, index_css in (
        ("ops-dashboard-ui", ops_dir / "src" / "index.css"),
        ("jty-kb-drawer", kb_dir / "src" / "index.css"),
    ):
        if index_css.is_file():
            code = strip_comments(read_text(index_css), ".css")
            fails.check(
                IMPORT_SHARED_RE.search(code) is not None,
                "OPS-C03-SHARED-TOKEN-IMPORT",
                f"{label}/src/index.css 必须以 @import \"../../jty-tokens.css\" 引入共享令牌",
            )
        else:
            fails.check(False, "OPS-C03-INDEX-CSS-MISSING", f"{label}/src/index.css 不存在")

    # ------------------------------------------------------------------
    fails.section("D. package.json 依赖白名单与脚本（统一栈必需 + vitest；违禁依赖禁入）")
    pkg_path = ops_dir / "package.json"
    if pkg_path.is_file():
        try:
            pkg = json.loads(read_text(pkg_path))
        except json.JSONDecodeError as exc:
            pkg = None
            fails.check(False, "OPS-D04-PKG-JSON-INVALID", f"package.json 解析失败：{exc}")
        if isinstance(pkg, dict):
            merged: dict[str, str] = {}
            for section_key in ("dependencies", "devDependencies"):
                block = pkg.get(section_key)
                if isinstance(block, dict):
                    for dep_name in block:
                        merged[dep_name] = section_key
            for dep in REQUIRED_DEPS:
                fails.check(
                    dep in merged,
                    "OPS-D04-DEP-MISSING",
                    f"package.json 必须声明依赖 {dep}（dependencies 或 devDependencies）",
                )
            for dep_name in merged:
                lowered = dep_name.lower()
                banned = lowered in BANNED_DEP_NAMES or lowered.startswith(BANNED_DEP_PREFIXES)
                fails.check(
                    not banned,
                    "OPS-D04-DEP-BANNED",
                    f"package.json 不得声明违禁依赖 {dep_name}（红线 4）",
                )
            scripts_block = pkg.get("scripts")
            for script in REQUIRED_SCRIPTS:
                has_script = isinstance(scripts_block, dict) and script in scripts_block
                fails.check(
                    has_script,
                    "OPS-D04-SCRIPT-MISSING",
                    f"package.json 必须声明脚本 {script}",
                )
    else:
        fails.check(False, "OPS-D04-PKG-MISSING", "apps/ops-dashboard-ui/package.json 不存在")

    # ------------------------------------------------------------------
    fails.section("E. src 词级禁词（Recoil/Zustand/请求封装库零出现，红线 4）")
    ops_src_files = [
        p for p in iter_source_files(ops_dir)
        if "src" in p.parts and p.suffix.lower() in {".ts", ".tsx", ".js", ".jsx", ".css"}
    ]
    ops_src_text = "\n".join(read_text(p) for p in ops_src_files)
    for word in SRC_BANNED_WORDS:
        fails.check(
            word not in ops_src_text.lower(),
            "OPS-E05-SRC-BANNED-WORD",
            f"apps/ops-dashboard-ui/src 内不得出现 `{word}`（统一栈原生 fetch，禁状态库与请求封装混用）",
        )

    # ------------------------------------------------------------------
    fails.section("F. K3 契约：API 路径 / 四视图名 / 响应外壳字段")
    fails.check(
        K3_API_PATH in ops_src_text,
        "OPS-F06-K3-PATH",
        f"src 内必须存在 fetch 路径 `{K3_API_PATH}`",
    )
    for view_name in K3_VIEW_NAMES:
        fails.check(
            view_name in ops_src_text,
            "OPS-F06-K3-VIEW-NAME",
            f"src 内必须出现视图名 `{view_name}`",
        )
    types_path = ops_dir / "src" / "lib" / "types.ts"
    if types_path.is_file():
        types_code = strip_comments(read_text(types_path), ".ts")
        for field_pattern, field_label in (
            (r"columns\s*:\s*string\[\]", "columns: string[]"),
            (r"rows\s*:", "rows"),
            (r"truncated\s*:\s*boolean", "truncated: boolean"),
        ):
            fails.check(
                re.search(field_pattern, types_code) is not None,
                "OPS-F06-K3-RESPONSE-FIELD",
                f"src/lib/types.ts 必须声明 K3 响应字段 {field_label}",
            )
    else:
        fails.check(False, "OPS-F06-TYPES-MISSING", "src/lib/types.ts 不存在")

    # ------------------------------------------------------------------
    fails.section("G. 渐变/阴影/固定定位禁词（含共享令牌文件）")
    scan_targets = list(iter_source_files(ops_dir))
    if tokens_css.is_file():
        scan_targets.append(tokens_css)
    for path in scan_targets:
        rel = path.relative_to(root)
        code = code_of(path)
        for word in FORBIDDEN_STYLE_WORDS:
            fails.check(
                word not in code,
                "OPS-G07-FORBIDDEN-STYLE",
                f"{rel} 不得包含禁词 `{word}`（严禁渐变花哨卡片）",
            )
        fails.check(
            POSITION_FIXED_RE.search(code) is None,
            "OPS-G07-POSITION-FIXED",
            f"{rel} 不得使用 position:fixed（看板顶栏为文档流布局）",
        )

    # ------------------------------------------------------------------
    fails.section("H. 色板白名单（全 hex ∈ K1 十二色，且十二色全部被使用）")
    hex_hits: dict[str, list[str]] = {}
    for path in scan_targets:
        rel = str(path.relative_to(root))
        for raw in HEX_RE.findall(code_of(path)):
            hex_hits.setdefault(raw.upper(), []).append(rel)
    out_of_palette = {c: files for c, files in hex_hits.items() if c not in PALETTE_ALLOWED}
    fails.check(
        not out_of_palette,
        "OPS-H08-OFF-PALETTE-COLOR",
        f"色板外杂色 = {sorted(out_of_palette)}（白名单 {sorted(PALETTE_ALLOWED)}）",
    )
    missing_palette = sorted(PALETTE_ALLOWED - set(hex_hits))
    fails.check(
        not missing_palette,
        "OPS-H08-PALETTE-UNUSED",
        f"K1 十二色应全部被使用，缺失：{missing_palette}",
    )

    # ------------------------------------------------------------------
    fails.section("I. vite base = /apps/ops-dashboard/")
    vite_conf = ops_dir / "vite.config.ts"
    if vite_conf.is_file():
        code = strip_comments(read_text(vite_conf), ".ts")
        fails.check(
            re.search(r"base\s*:\s*['\"]/apps/ops-dashboard/['\"]", code) is not None,
            "OPS-I09-VITE-BASE",
            "vite.config.ts 必须 base: '/apps/ops-dashboard/'（K3/Nginx 同域挂载）",
        )
    else:
        fails.check(False, "OPS-I09-VITE-CONF-MISSING", "vite.config.ts 不存在")

    # ------------------------------------------------------------------
    fails.section("J. 禁入文件（node_modules / lockfile / dist 不入库）")
    fs_banned: list[str] = []
    for banned_name in ("node_modules", "dist"):
        if (ops_dir / banned_name).is_dir():
            fs_banned.append(f"apps/ops-dashboard-ui/{banned_name}/（目录）")
    for banned_name in ("pnpm-lock.yaml", "package-lock.json", "yarn.lock"):
        if (ops_dir / banned_name).is_file():
            fs_banned.append(f"apps/ops-dashboard-ui/{banned_name}")
    fails.check(
        not fs_banned,
        "OPS-J10-FS-BANNED-ARTIFACT",
        f"工作区不得存在禁入构建产物/lockfile（若为构建尝试产生，请清理后复跑）：{fs_banned}",
    )
    if git_checks:
        proc = subprocess.run(
            ["git", "ls-files", "apps/"],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            fails.check(False, "OPS-J10-GIT-COMMAND", f"git ls-files 执行失败：{proc.stderr.strip()}")
        else:
            tracked = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            bad_tracked = [
                line for line in tracked
                if any(seg in line for seg in BANNED_TRACKED_SEGMENTS)
                or "/dist/" in f"/{line}"
            ]
            fails.check(
                not bad_tracked,
                "OPS-J10-GIT-TRACKED-ARTIFACT",
                f"git 已跟踪禁入文件（不得入库）：{bad_tracked}",
            )

    # ------------------------------------------------------------------
    fails.section("K. TS 全类型：src 内无裸 any")
    for path in ops_src_files:
        if path.suffix.lower() not in {".ts", ".tsx"}:
            continue
        code = strip_comments(read_text(path), path.suffix)
        for pattern in ANY_RES:
            fails.check(
                pattern.search(code) is None,
                "OPS-K11-NO-RAW-ANY",
                f"{path.relative_to(root)} 不得包含裸 any（形态 {pattern.pattern}）",
            )

    # ------------------------------------------------------------------
    fails.section("L. 中文界面文案")
    app_tsx = ops_dir / "src" / "App.tsx"
    if app_tsx.is_file():
        app_code = read_text(app_tsx)
        for word in ("运营", "审计"):
            fails.check(
                word in app_code,
                "OPS-L12-CHINESE-UI",
                f"src/App.tsx 必须包含中文界面词 `{word}`",
            )
    index_html = ops_dir / "index.html"
    if index_html.is_file():
        html_text = read_text(index_html)
        fails.check(
            'lang="zh-CN"' in html_text,
            "OPS-L12-HTML-LANG",
            'index.html 必须 lang="zh-CN"',
        )
        # P2-5（ui-spec §7）：标题双条件 = 平台全称 AND 页面名，且限定在 <title> 标签内
        # （由全文子串升级为 title 标签限定检查，更严，方向安全侧）
        title_match = re.search(r"<title>([^<]*)</title>", html_text)
        title_text = title_match.group(1) if title_match else ""
        fails.check(
            "四川省交通勘察设计研究院 · 智汇交通 AI 平台" in title_text
            and "运营审计看板" in title_text,
            "OPS-L12-HTML-TITLE",
            "index.html 标题必须为「四川省交通勘察设计研究院 · 智汇交通 AI 平台 · 运营审计看板」格式（含平台全称与页面名）",
        )
        # F5：页头必须引用 favicon.svg（与另两个应用同口径）
        fails.check(
            '<link rel="icon" type="image/svg+xml" href="./favicon.svg" />' in html_text,
            "OPS-L12-HTML-FAVICON",
            "index.html 页头必须引用 ./favicon.svg（院徽图标，另两个应用同口径）",
        )
    # F5：favicon 文件必须存在（与 apps/member-admin-ui/public/favicon.svg 同为院徽）
    favicon = ops_dir / "public" / "favicon.svg"
    fails.check(
        favicon.is_file(),
        "OPS-L12-FAVICON-FILE",
        "apps/ops-dashboard-ui/public/favicon.svg 必须存在",
    )

    # ------------------------------------------------------------------
    fails.section("O. 鉴权失败两类区分与固定中文提示（F3）")
    ops_api = ops_dir / "src" / "lib" / "api.ts"
    if ops_api.is_file():
        ops_api_code = code_of(ops_api)
        fails.check(
            AUTH_401_OK_RE.search(ops_api_code) is not None,
            "OPS-O16-AUTH-401-UNAUTHENTICATED",
            "src/lib/api.ts 必须把 401 归为 'unauthenticated'（登录已失效）",
        )
        fails.check(
            AUTH_403_OK_RE.search(ops_api_code) is not None,
            "OPS-O16-AUTH-403-DENIED",
            "src/lib/api.ts 必须把 403 归为 'denied'（无权访问）",
        )
        fails.check(
            AUTH_401_WRONG_RE.search(ops_api_code) is None,
            "OPS-O16-AUTH-401-NOT-DENIED",
            "src/lib/api.ts 的 401 分支不得归为 'denied'（登录过期不得引导去联系管理员开通）",
        )
        fails.check(
            AUTH_403_WRONG_RE.search(ops_api_code) is None,
            "OPS-O16-AUTH-403-NOT-UNAUTHENTICATED",
            "src/lib/api.ts 的 403 分支不得归为 'unauthenticated'",
        )
    else:
        fails.check(False, "OPS-A01-FILE-MISSING", "src/lib/api.ts 不存在")
    ops_labels = ops_dir / "src" / "lib" / "labels.ts"
    if ops_labels.is_file():
        labels_code = read_text(ops_labels)
        for text in (
            "登录已失效",
            "请返回工作台重新登录后再使用本页面",
            "无权访问",
            "您没有权限查看此页面，请联系管理员开通",
        ):
            fails.check(
                text in labels_code,
                "OPS-O16-AUTH-NOTICE-TEXT",
                f"src/lib/labels.ts 必须含鉴权固定中文文案「{text}」",
            )
    else:
        fails.check(False, "OPS-A01-FILE-MISSING", "src/lib/labels.ts 不存在")

    # ------------------------------------------------------------------
    fails.section("P. 鉴权提示页视觉口径与顶栏一致性（总控截图复核）")
    ops_notice = ops_dir / "src" / "components" / "OpsAuthNotice.tsx"
    if ops_notice.is_file():
        notice_code = code_of(ops_notice)
        # ① 正文链接：主色文字链接类，且不得沿用顶栏白字链接类
        fails.check(
            NOTICE_LINK_CLASS in notice_code,
            "OPS-P17-NOTICE-LINK-CLASS",
            f"src/components/OpsAuthNotice.tsx 正文「返回工作台」链接必须使用 .{NOTICE_LINK_CLASS}（主色文字链接）",
        )
        fails.check(
            TOPBAR_LINK_CLASS not in notice_code,
            "OPS-P17-NOTICE-NOT-TOPBAR-LINK",
            f"src/components/OpsAuthNotice.tsx 不得使用 .{TOPBAR_LINK_CLASS}（深蓝顶栏白字，浅色画布上不可见）",
        )
        # ② 页头：复用共享顶栏组件，不得手写 <header>
        fails.check(
            HEADER_SHELL_IMPORT_RE.search(notice_code) is not None,
            "OPS-P17-NOTICE-SHARED-HEADER",
            "src/components/OpsAuthNotice.tsx 必须复用共享顶栏组件 OpsHeaderShell",
        )
        fails.check(
            "<header" not in notice_code,
            "OPS-P17-NOTICE-NO-MANUAL-HEADER",
            "src/components/OpsAuthNotice.tsx 不得手写 <header>（页头高度与返回箭头由共享组件统一提供）",
        )
    else:
        fails.check(False, "OPS-A01-FILE-MISSING", "src/components/OpsAuthNotice.tsx 不存在")
    ops_shell = ops_dir / HEADER_SHELL_REL
    if ops_shell.is_file():
        shell_code = code_of(ops_shell)
        fails.check(
            HEADER_HEIGHT_RE.search(shell_code) is not None,
            "OPS-P17-HEADER-HEIGHT",
            f"{HEADER_SHELL_REL} 必须使用 tokens.headerHeight（标准顶栏高度 56px）",
        )
        fails.check(
            "<svg" in shell_code and HEADER_ARROW_PATH in shell_code,
            "OPS-P17-HEADER-ARROW",
            f"{HEADER_SHELL_REL} 必须含返回箭头图标（与登录态顶栏同一段 path）",
        )
    else:
        fails.check(False, "OPS-A01-FILE-MISSING", f"{HEADER_SHELL_REL} 不存在")
    ops_topbar = ops_dir / "src" / "components" / "OpsTopBar.tsx"
    if ops_topbar.is_file():
        fails.check(
            HEADER_SHELL_IMPORT_RE.search(code_of(ops_topbar)) is not None,
            "OPS-P17-TOPBAR-SHARED-HEADER",
            "src/components/OpsTopBar.tsx 必须复用共享顶栏组件 OpsHeaderShell（与提示页页头同源）",
        )
    else:
        fails.check(False, "OPS-A01-FILE-MISSING", "src/components/OpsTopBar.tsx 不存在")
    ops_css = ops_dir / "src" / "index.css"
    if ops_css.is_file():
        css_code = code_of(ops_css)
        fails.check(
            LINK_CSS_DEF_RE.search(css_code) is not None,
            "OPS-P17-LINK-CSS-DEF",
            f"src/index.css 必须定义 .{NOTICE_LINK_CLASS}（颜色经 var(--jty-primary) 引用共享令牌）",
        )
        fails.check(
            LINK_CSS_HOVER_RE.search(css_code) is not None,
            "OPS-P17-LINK-CSS-HOVER",
            f"src/index.css 的 .{NOTICE_LINK_CLASS}:hover 必须用 var(--jty-primary-hover) 并加下划线",
        )
    else:
        fails.check(False, "OPS-A01-FILE-MISSING", "src/index.css 不存在")

    # ------------------------------------------------------------------
    fails.section("M. 零技术术语：用户可见面禁用词（ui-spec 第 6 节第 8 条）")
    jargon_files = user_facing_scan_files(ops_dir)
    fails.check(
        bool(jargon_files),
        "OPS-M13-SCAN-SET-EMPTY",
        "零技术术语扫描集合为空（应为 src 下除契约模块与测试文件外的全部 .ts/.tsx）",
    )
    for path in jargon_files:
        hits = find_banned_terms(strip_comments(read_text(path), path.suffix))
        fails.check(
            not hits,
            "OPS-M13-USER-FACING-JARGON",
            f"{path.relative_to(root)} 出现用户可见面禁用词 "
            f"{[f'{term}（第 {line} 行）' for term, line in hits]}",
        )

    # ------------------------------------------------------------------
    fails.section(f"N. 字号下限（ui-spec 第 6 节第 9 条：不小于 {FONT_FLOOR_PX:g}px）")
    font_files = font_floor_scan_files(ops_dir)
    fails.check(
        bool(font_files),
        "OPS-N14-SCAN-SET-EMPTY",
        "字号下限扫描集合为空（应为应用目录下全部源码文件）",
    )
    for path in font_files:
        violations = find_font_floor_violations(strip_comments(read_text(path), path.suffix))
        fails.check(
            not violations,
            "OPS-N14-FONT-FLOOR",
            f"{path.relative_to(root)} 出现小于 {FONT_FLOOR_PX:g}px 的字号写法 {violations}",
        )

    return fails.items


# ---------------------------------------------------------------------------
# 金丝雀（非空转对照）：临时目录违规样本骨架，断言必须失败
# ---------------------------------------------------------------------------
#: 合成违规样本：组件里同时出现最低词表全部禁用词、超小字号与阴影渐变
_CANARY_COMPONENT = (
    "import { x } from '../lib/labels';\n"
    "export function CanaryCard() {\n"
    "  return (\n"
    "    <section>\n"
    "      {/* 数据源：v_jty_audit_events（近 180 天窗口） */}\n"
    "      <p className=\"text-xs\">数据源：v_jty_audit_events（近 180 天窗口）</p>\n"
    "      <p className=\"sm:text-xs\">结果集已被服务端截断（truncated=true）</p>\n"
    "      <p style={{ fontSize: 12 }}>接口共返回 {x} 行</p>\n"
    "      <p style={{ 'font-size': '12px' }}>event_time target_id stat_date</p>\n"
    "      <p className=\"text-[11px]\">dept_id space_id metadata</p>\n"
    "      <p className=\"text-[0.7rem]\">响应不是合法 JSON</p>\n"
    "      <p style={{ font: '0.75rem sans-serif' }}>数据源: x</p>\n"
    "      <a href=\"/ext-api/v1/audit/views/x\">HTTP API MCP SQL 视图</a>\n"
    "      <p className=\"text-sm\" style={{ backgroundImage: 'linear-gradient(#FFFFFF, #F4F7FC)', position: 'fixed' }}>x</p>\n"
    "    </section>\n"
    "  );\n"
    "}\n"
)

#: 合成违规样本：纯函数模块里出现禁用词（证明 lib 下非契约文件同样被扫描）
_CANARY_LIB = (
    "export const one = 1;\n"
    "export const leak = '接口 窗口';\n"
)

#: 合成测试文件：夹具里天然含技术词汇，证明测试文件不在静态扫描集合内
_CANARY_TEST = (
    "import { describe, it, expect } from 'vitest';\n"
    "describe('canary', () => {\n"
    "  it('fixture', () => {\n"
    "    expect('v_jty_audit_events event_time truncated'.length).toBeGreaterThan(0);\n"
    "  });\n"
    "});\n"
)

CANARY_SKELETON: dict[str, str] = {
    # ---- 共享令牌：缺 --jty-success 定义（仅 11 个）+ 注入色板外杂色（B02 / H08）----
    "apps/jty-tokens.css": (
        "/* 合成违规样本：缺 success 定义 + 杂色 */\n"
        ":root {\n"
        "  --jty-primary:#155EEF;\n"
        "  --jty-primary-hover:#0E49C6;\n"
        "  --jty-primary-soft:#EBF2FF;\n"
        "  --jty-primary-alt:#1A73E8;\n"
        "  --jty-nav-deep:#0D3B8E;\n"
        "  --jty-bg-canvas:#FFFFFF;\n"
        "  --jty-bg-subtle:#F4F7FC;\n"
        "  --jty-border:#E2E8F0;\n"
        "  --jty-text-main:#0F172A;\n"
        "  --jty-text-muted:#475569;\n"
        "  --jty-danger:#D93025;\n"
        "  --jty-accent-wrong:#FF6B00;\n"
        "}\n"
    ),
    # ---- 依赖：违禁 axios + 缺 echarts/tailwindcss/vitest + 缺 test 脚本（D04）----
    "apps/ops-dashboard-ui/package.json": json.dumps(
        {
            "name": "ops-dashboard-ui-canary",
            "private": True,
            "scripts": {"dev": "vite", "build": "vite build", "typecheck": "tsc --noEmit"},
            "dependencies": {"react": "^18.3.1", "axios": "^1.7.0"},
            "devDependencies": {"typescript": "^5.6.3", "vite": "^5.4.11"},
        },
        ensure_ascii=False,
        indent=2,
    ),
    # ---- vite base 错误（I09）----
    "apps/ops-dashboard-ui/vite.config.ts": (
        "export default { base: '/wrong-base/', build: { outDir: 'dist' } };\n"
    ),
    "apps/ops-dashboard-ui/tsconfig.json": "{ \"compilerOptions\": { \"strict\": true } }\n",
    "apps/ops-dashboard-ui/tailwind.config.ts": "export default { content: [], theme: {} };\n",
    "apps/ops-dashboard-ui/postcss.config.js": "export default { plugins: {} };\n",
    # ---- 中文界面缺失（L12）----
    "apps/ops-dashboard-ui/index.html": (
        "<!doctype html>\n<html lang=\"en\">\n<head><title>ops dashboard</title></head>\n"
        "<body><div id=\"root\"></div><script type=\"module\" src=\"/src/main.tsx\"></script></body>\n</html>\n"
    ),
    "apps/ops-dashboard-ui/src/main.tsx": "import App from './App';\nexport {};\n",
    # ---- 无共享令牌 import + 渐变/固定定位 + 超小字号（C03 / G07 / N14）----
    "apps/ops-dashboard-ui/src/index.css": (
        "@tailwind base;\n"
        ".x { background: linear-gradient(90deg, #FFFFFF, #F4F7FC); position: fixed; }\n"
        ".y { font-size: 12px; }\n"
    ),
    # ---- 英文界面 + 裸 any（L12 / K11）----
    "apps/ops-dashboard-ui/src/App.tsx": (
        "export default function App() {\n"
        "  const flag: any = 1;\n"
        "  return <div>ops dashboard</div>;\n"
        "}\n"
    ),
    # ---- 违禁 import + 缺 K3 路径与视图名（E05 / F06）；契约模块豁免零技术术语扫描 ----
    "apps/ops-dashboard-ui/src/lib/api.ts": (
        "import axiosClient from 'axios';\n"
        "export const client = axiosClient.create({ baseURL: '/api/' });\n"
    ),
    # ---- types.ts 无 K3 响应字段（F06）----
    "apps/ops-dashboard-ui/src/lib/types.ts": "export interface Wrong { foo: number }\n",
    # ---- 纯函数模块出现禁用词（M13）----
    "apps/ops-dashboard-ui/src/lib/view.ts": _CANARY_LIB,
    "apps/ops-dashboard-ui/src/lib/csv.ts": "export const two = 2;\n",
    "apps/ops-dashboard-ui/src/lib/auditActions.ts": "export const three = 3;\n",
    "apps/ops-dashboard-ui/src/lib/labels.ts": "export const four = 4;\n",
    "apps/ops-dashboard-ui/src/lib/useAuditViews.ts": "export const five = 5;\n",
    # ---- ops tokens.ts：仅 10 个规范名、无 primary-soft / primary-alt（B04）----
    "apps/ops-dashboard-ui/src/theme/tokens.ts": (
        "export const tokens = { colors: {\n"
        "  primary: '#155EEF', primaryHover: '#0E49C6', navDeep: '#0D3B8E',\n"
        "  bgCanvas: '#FFFFFF', bgSubtle: '#F4F7FC', border: '#E2E8F0',\n"
        "  textMain: '#0F172A', textMuted: '#475569', danger: '#D93025', success: '#1E8E3E',\n"
        "} };\n"
        "export const cssVarMap = {\n"
        "  primary: '--jty-primary', primaryHover: '--jty-primary-hover', navDeep: '--jty-nav-deep',\n"
        "  bgCanvas: '--jty-bg-canvas', bgSubtle: '--jty-bg-subtle', border: '--jty-border',\n"
        "  textMain: '--jty-text-main', textMuted: '--jty-text-muted', danger: '--jty-danger',\n"
        "  success: '--jty-success',\n"
        "};\n"
    ),
    # ---- 组件：禁用词 + 超小字号（M13 / N14）----
    "apps/ops-dashboard-ui/src/components/OpsTopBar.tsx": "export const a = 1;\n",
    "apps/ops-dashboard-ui/src/components/OpsSection.tsx": "export const b = 1;\n",
    "apps/ops-dashboard-ui/src/components/OpsSelect.tsx": "export const c = 1;\n",
    "apps/ops-dashboard-ui/src/components/OpsKpiCards.tsx": "export const d = 1;\n",
    "apps/ops-dashboard-ui/src/components/OpsErrorBanner.tsx": "export const e = 1;\n",
    "apps/ops-dashboard-ui/src/components/DeptCallChart.tsx": "export const f = 1;\n",
    "apps/ops-dashboard-ui/src/components/TokenTrendChart.tsx": "export const g = 1;\n",
    "apps/ops-dashboard-ui/src/components/OpsTabs.tsx": "export const h = 1;\n",
    "apps/ops-dashboard-ui/src/components/AuditEventsTable.tsx": _CANARY_COMPONENT,
    "apps/ops-dashboard-ui/src/components/KbSpaceTable.tsx": "export const i = 1;\n",
    "apps/ops-dashboard-ui/src/components/OpsAuthNotice.tsx": "export const j = 1;\n",
    # ---- 共享顶栏外壳：违规样本（无标准高度、无返回箭头、未被提示页复用）（P17）----
    "apps/ops-dashboard-ui/src/components/OpsHeaderShell.tsx": "export const k = 1;\n",
    "apps/ops-dashboard-ui/public/favicon.svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"></svg>\n'
    ),
    "apps/ops-dashboard-ui/src/components/__tests__/render.test.tsx": _CANARY_TEST,
    "apps/ops-dashboard-ui/src/components/__tests__/OpsAuthNotice.test.tsx": _CANARY_TEST,
    "apps/ops-dashboard-ui/src/lib/__tests__/view.test.ts": _CANARY_TEST,
    "apps/ops-dashboard-ui/src/lib/__tests__/csv.test.ts": _CANARY_TEST,
    "apps/ops-dashboard-ui/src/lib/__tests__/api.test.ts": _CANARY_TEST,
    "apps/ops-dashboard-ui/src/lib/__tests__/useAuditViews.test.ts": _CANARY_TEST,
    "apps/ops-dashboard-ui/src/lib/__tests__/bannedTerms.ts": (
        "export const BANNED = ['v_jty_', 'truncated'];\n"
    ),
    # ---- 禁入文件：lockfile 落盘（J10 文件系统层）----
    "apps/ops-dashboard-ui/pnpm-lock.yaml": "lockfileVersion: '9.0'\n",
    # ---- kb-drawer：无共享令牌 import + 残留退役旧名（C03 / B03）----
    "apps/jty-kb-drawer/src/index.css": (
        "@tailwind base;\n"
        "/* 变量名沿用旧写法 */\n"
        ".jty-card { background: var(--jty-canvas); }\n"
    ),
    "apps/jty-kb-drawer/src/theme/tokens.ts": (
        "export const tokens = { colors: {\n"
        "  primary: '#155EEF', primaryHover: '#0E49C6', navDeep: '#0D3B8E',\n"
        "  bgCanvas: '#FFFFFF', bgSubtle: '#F4F7FC', border: '#E2E8F0',\n"
        "  textMain: '#0F172A', textMuted: '#475569', danger: '#D93025', success: '#1E8E3E',\n"
        "} };\n"
    ),
}

#: canary 必须命中的最小分区指纹集合（非空转的覆盖面下限）。
#: OPS-A01（必须文件）不在其中：骨架本身提供了全部必须文件，其非空转由单测
#: test_required_file_missing_is_detected（删除一个必须文件 → A01 必须失败）单独证明。
CANARY_EXPECTED_FINGERPRINTS: tuple[str, ...] = (
    "OPS-B02",  # K1 令牌定义缺失
    "OPS-B03",  # 退役旧名残留
    "OPS-B04",  # TS 对齐副本未覆盖 12 个规范名
    "OPS-C03",  # 两应用缺共享令牌 import
    "OPS-D04",  # 违禁依赖 axios + 缺必需依赖 / test 脚本
    "OPS-E05",  # src 出现 axios import
    "OPS-F06",  # 缺 K3 路径/视图名/响应字段
    "OPS-G07",  # linear-gradient / position:fixed
    "OPS-H08",  # 色板外杂色 #FF6B00
    "OPS-I09",  # vite base 错误
    "OPS-J10",  # lockfile 落盘
    "OPS-K11",  # 裸 any
    "OPS-L12",  # 中文界面缺失
    "OPS-M13",  # 用户可见面禁用词
    "OPS-N14",  # 字号下限
    "OPS-O16",  # 401/403 两类鉴权区分 + 固定中文提示
    "OPS-P17",  # 提示页正文链接可见 + 页头与登录态顶栏同源
)

#: P2-5 标题双条件探针样本（仅写入临时 canary 骨架的 index.html，绝不触碰真实文件）。
#: 既有负向样例（上方骨架 index.html 的 "ops dashboard"）保持不变、必须仍被检出；
#: 下方负向样例覆盖「含页面名但缺平台全称」这一新违规形态（旧全文子串口径会漏报）。
CANARY_TITLE_NEGATIVE_HTML: str = (
    "<!doctype html>\n<html lang=\"zh-CN\">\n<head><title>平台 · 运营审计看板</title></head>\n"
    "<body><div id=\"root\"></div><script type=\"module\" src=\"/src/main.tsx\"></script></body>\n</html>\n"
)
#: 正向对照 = P2-5 新格式全称标题 → OPS-L12-HTML-TITLE 必须放行（不误报）。
CANARY_TITLE_POSITIVE_HTML: str = (
    "<!doctype html>\n<html lang=\"zh-CN\">\n"
    "<head><title>四川省交通勘察设计研究院 · 智汇交通 AI 平台 · 运营审计看板</title></head>\n"
    "<body><div id=\"root\"></div><script type=\"module\" src=\"/src/main.tsx\"></script></body>\n</html>\n"
)


def build_canary_root(base_dir: Path) -> Path:
    """在 base_dir 下构建 canary 违规骨架（合成样本，绝不触碰真实文件）。"""
    canary_root = base_dir / "canary-repo"
    for rel, content in CANARY_SKELETON.items():
        target = canary_root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return canary_root


def run_canary() -> int:
    """金丝雀模式：对违规骨架跑同一套断言，必须失败（检出违规 → exit 1）。

    退出码：1 = 断言有效（在违规样本上失败，A2 期望的非 0）；
           0 = 断言空转（违规未被检出，属断言缺陷，需修复断言脚本）。
    """
    print("=== CANARY 模式：临时目录违规样本，断言必须失败（非空转对照） ===")
    with tempfile.TemporaryDirectory(prefix="opsui-canary-") as tmp:
        canary_root = build_canary_root(Path(tmp))
        failures = collect_failures(canary_root, git_checks=False)
        fingerprints = {item.split("]", 1)[0].lstrip("[") for item in failures}

        # ---- P2-5 标题双条件双向探针：覆写临时骨架 index.html 后复跑同一套断言 ----
        # 负向（含页面名「运营审计看板」缺平台全称）必须检出 OPS-L12-HTML-TITLE（不漏报）；
        # 正向（新格式全称标题）必须放行（不误报）。任一 MISS = 断言空转，按脚本缺陷处理。
        index_probe = canary_root / "apps" / "ops-dashboard-ui" / "index.html"
        title_code = "OPS-L12-HTML-TITLE"
        probe_ok = True
        index_probe.write_text(CANARY_TITLE_NEGATIVE_HTML, encoding="utf-8")
        neg_fps = {
            item.split("]", 1)[0].lstrip("[")
            for item in collect_failures(canary_root, git_checks=False)
        }
        neg_hit = title_code in neg_fps
        print(f"  [{'HIT' if neg_hit else 'MISS'}] {title_code}（P2-5 负向：含页面名缺平台全称 → 必须检出）")
        probe_ok = probe_ok and neg_hit
        index_probe.write_text(CANARY_TITLE_POSITIVE_HTML, encoding="utf-8")
        pos_fps = {
            item.split("]", 1)[0].lstrip("[")
            for item in collect_failures(canary_root, git_checks=False)
        }
        pos_pass = title_code not in pos_fps
        print(f"  [{'HIT' if pos_pass else 'MISS'}] {title_code}（P2-5 正向：新格式全称标题 → 必须放行）")
        probe_ok = probe_ok and pos_pass

        # ---- P2-1 is_test_file 口径双向探针：__tests__/ 下非测试命名文件必须不再豁免 ----
        # 负向：__tests__/notes.ts（非测试命名）含接口路径字面量（/ext-api/ 属禁用词表）
        # → M 分区必须新增检出（不漏报；修复前该形态因目录豁免漏检）。
        # 正向：notes.test.ts（测试命名）同字面量 → 不得产生新增失败项（纯文件名豁免
        # 语义保持，不误伤真测试文件）。骨架本身已含 M13 命中，故以「写入前后失败项
        # 差集」为判据，避免既有命中掩盖探针。
        probe_tests_dir = canary_root / "apps" / "ops-dashboard-ui" / "src" / "components" / "__tests__"
        probe_code = "export const probe = '/ext-api/v1/audit/views/x';\n"
        probe_before = set(collect_failures(canary_root, git_checks=False))
        (probe_tests_dir / "notes.ts").write_text(probe_code, encoding="utf-8")
        probe_after_neg = set(collect_failures(canary_root, git_checks=False))
        neg_new = {item for item in probe_after_neg - probe_before if "notes.ts" in item}
        neg_hit = bool(neg_new)
        print(f"  [{'HIT' if neg_hit else 'MISS'}] OPS-M13-USER-FACING-JARGON（P2-1 负向：__tests__/notes.ts 含接口路径 → 必须检出）")
        probe_ok = probe_ok and neg_hit
        (probe_tests_dir / "notes.test.ts").write_text(probe_code, encoding="utf-8")
        probe_after_pos = set(collect_failures(canary_root, git_checks=False))
        pos_new = probe_after_pos - probe_after_neg
        pos_pass = not pos_new
        print(f"  [{'HIT' if pos_pass else 'MISS'}] OPS-M13-USER-FACING-JARGON（P2-1 正向：notes.test.ts 测试命名 → 必须放行）")
        probe_ok = probe_ok and pos_pass

        covered = [prefix for prefix in CANARY_EXPECTED_FINGERPRINTS
                   if any(fp.startswith(prefix) for fp in fingerprints)]
        print(f"\n--- canary 检出失败 {len(failures)} 项，覆盖分区 {len(covered)}/{len(CANARY_EXPECTED_FINGERPRINTS)} ---")
        for prefix in CANARY_EXPECTED_FINGERPRINTS:
            hit = any(fp.startswith(prefix) for fp in fingerprints)
            print(f"  [{'HIT' if hit else 'MISS'}] {prefix}")
        if failures and probe_ok:
            print("\nRESULT: CANARY DETECTED（违规样本被断言正确检出 → 本模式按 A2 语义退出非 0）")
            return 1
        if not probe_ok:
            print("\nRESULT: CANARY-INEFFECTIVE（探针（P2-5 标题 / P2-1 口径）漏报/误报 = 断言空转，属脚本缺陷）")
            return 0
        print("\nRESULT: CANARY-INEFFECTIVE（违规样本未被检出 = 断言空转，属脚本缺陷）")
        return 0


def main(argv: list[str]) -> int:
    if "--canary" in argv:
        return run_canary()
    root = Path(__file__).resolve().parents[1]
    failures = collect_failures(root, git_checks=True)
    print("\n" + "=" * 62)
    if failures:
        print(f"RESULT: FAIL（{len(failures)} 项断言未通过）")
        for item in failures:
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
    sys.exit(main(sys.argv[1:]))
