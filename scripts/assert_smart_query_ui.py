#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
assert_smart_query_ui.py —— 分支 B（branch-ds-frontend）安全问数前端静态验收断言脚本

依据：
  - CLAUDE.md 第 2 节红线 3（Web 端不得出现技能执行面）、红线 4（apps/* 统一
    React+TS+Vite+Tailwind，严禁 Recoil/Zustand/请求封装库；无图表不引图表库）、
    红线 5（未登录/无权限显示固定中文提示）、红线 7（仓库安全）；
  - docs/ui-spec.md 第 1 节色板（12 令牌）、第 4 节 A 领导安全问数页、
    第 6 节硬验收清单第 8 条（用户可见面零技术术语）/ 第 9 条（字号下限）；
  - 派单契约 K3：单页安全校验页；SQL 输入框 +「安全校验」按钮 + 结果区
    （通过/拦截 + 原因列表 + 改写后的安全语句）+「清空」按钮；只调用
    POST /ext-api/v1/smart-query/validate（请求体 {"sql": string}）；
    不提供自然语言提问入口；未登录/无权限显示固定中文提示；
  - 既有两应用断言脚本（assert_member_admin_ui.py / assert_ops_dashboard_ui.py）
    同款口径，UI 硬验收口径固化为可跑断言。

断言分区（指纹前缀）：
  A 结构必须文件      B 统一栈依赖与脚本   C 共享令牌 import
  D --jty-* 名 ⊆ 12  E 色板白名单         F 渐变阴影禁词
  G 词级禁词（含红线 3 技能执行面）        H 请求契约（唯一端点，/ask 零出现）
  I index.html 语言与标题                  J 用户可见面零术语（含禁自然语言提问入口）
  K 字号下限          L 构建产物禁入       M vite base
  N 中文界面          O 按钮契约清单       P 结果区契约

用法：
  python scripts/assert_smart_query_ui.py            # 正常模式：全部断言通过 → exit 0
  python scripts/assert_smart_query_ui.py --canary   # 金丝雀模式：在临时目录构建违规合成
                                                     # 样本并断言必须失败（非空转对照）→
                                                     # 检出违规 exit 1 + CANARY DETECTED；
                                                     # 未检出（断言空转）exit 0 + CANARY-INEFFECTIVE。

注意：本脚本只读仓库文件；canary 模式仅在系统临时目录写合成样本，绝不改动真实文件。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

APP_REL = "apps/smart-query-ui"

# ---------------------------------------------------------------------------
# K1 契约：共享令牌 12 变量名与色值（docs/ui-spec.md §1 逐字锁定）
# ---------------------------------------------------------------------------
K1_TOKENS: dict[str, str] = {
    "--jty-primary": "#155EEF",
    "--jty-primary-hover": "#0E49C6",
    "--jty-primary-soft": "#EBF2FF",
    "--jty-primary-alt": "#1A73E8",
    "--jty-nav-deep": "#0D3B8E",
    "--jty-bg-canvas": "#FFFFFF",
    "--jty-bg-subtle": "#F4F7FC",
    "--jty-border": "#E2E8F0",
    "--jty-text-main": "#0F172A",
    "--jty-text-muted": "#475569",
    "--jty-danger": "#D93025",
    "--jty-success": "#1E8E3E",
}
PALETTE_ALLOWED = frozenset(K1_TOKENS.values())

# 必须存在的文件（相对仓库根；含断言脚本自身，作为交付清单自检）
REQUIRED_FILES: tuple[str, ...] = (
    "apps/jty-tokens.css",
    "apps/smart-query-ui/package.json",
    "apps/smart-query-ui/vite.config.ts",
    "apps/smart-query-ui/vitest.config.ts",
    "apps/smart-query-ui/tsconfig.json",
    "apps/smart-query-ui/tailwind.config.ts",
    "apps/smart-query-ui/postcss.config.js",
    "apps/smart-query-ui/index.html",
    "apps/smart-query-ui/public/favicon.svg",
    "apps/smart-query-ui/src/main.tsx",
    "apps/smart-query-ui/src/App.tsx",
    "apps/smart-query-ui/src/index.css",
    "apps/smart-query-ui/src/vite-env.d.ts",
    "apps/smart-query-ui/src/lib/api.ts",
    "apps/smart-query-ui/src/lib/appState.ts",
    "apps/smart-query-ui/src/lib/api.test.ts",
    "apps/smart-query-ui/src/lib/appState.test.ts",
    "apps/smart-query-ui/src/App.test.tsx",
    "apps/smart-query-ui/src/components/TopBar.tsx",
    "apps/smart-query-ui/src/components/QueryPanel.tsx",
    "apps/smart-query-ui/src/components/ResultPanel.tsx",
    "apps/smart-query-ui/src/components/NoticeBanner.tsx",
    "apps/smart-query-ui/src/components/AuthNotice.tsx",
    "apps/smart-query-ui/src/components/AuthNotice.test.tsx",
    "apps/smart-query-ui/src/components/TopBar.test.tsx",
    "apps/smart-query-ui/src/components/QueryPanel.test.tsx",
    "apps/smart-query-ui/src/components/ResultPanel.test.tsx",
    "scripts/assert_smart_query_ui.py",
)

# 统一栈必需依赖（dependencies ∪ devDependencies；无图表 → 图表库禁入）
REQUIRED_DEPS: tuple[str, ...] = ("react", "react-dom", "typescript", "vite", "tailwindcss", "vitest")
BANNED_DEP_NAMES = {"recoil", "zustand", "axios", "echarts"}
REQUIRED_SCRIPTS: tuple[str, ...] = ("dev", "build", "test", "typecheck")

# src 词级禁词（子串级；红线 4 + 无图表口径 + 红线 3 技能执行面零出现）
SRC_BANNED_WORDS: tuple[str, ...] = (
    "recoil",
    "zustand",
    "axios",
    "echarts",
    # 红线 3：Web 端不得出现技能执行面（页面源码零出现，DOM 不存在成为可断言命题）
    "linsight",
    "mcp",
    "validate/code",
    "skill",
    "运行技能",
    "上传技能",
    "技能执行",
)

# 渐变 / 阴影 / 霓虹禁词（与既有两应用断言同词表）
FORBIDDEN_STYLE_WORDS: tuple[str, ...] = (
    "linear-gradient",
    "radial-gradient",
    "conic-gradient",
    "box-shadow",
    "drop-shadow",
    "text-shadow",
    "shadow-",
    "neon",
)

# K2/K3 契约：唯一请求端点前缀；技术路径只允许出现在请求出入口层
API_PREFIX = "/ext-api/v1/smart-query"
API_LAYER_RELS = {"apps/smart-query-ui/src/lib/api.ts"}
EXT_API_LITERAL_RE = re.compile(r"/ext-api/[^'\"`\s]*")
# 自然语言提问入口物理禁入：ask 端点字面量（任何形态）在应用源码零出现
ASK_ENTRY_RE = re.compile(r"/v1/smart-query/ask|['\"`]ask['\"`]|smart-query/ask")

# 用户可见面零技术术语（ui-spec §6-8）：高信号词表 + 蛇形命名（原始字段名形态）
# 契约 K3：不提供自然语言提问入口 → 「自然语言」「提问」在用户可见面零出现
UI_BANNED_TOKENS: tuple[str, ...] = (
    "v_jty_",
    "truncated",
    "结果集",
    "截断",
    "窗口",
    "接口",
    "/ext-api/",
    "/api/",
    "event_time",
    "target_id",
    "JSON",
    "自然语言",
    "提问",
    "violations",
    "safe_sql",
)
UI_SNAKE_RE = re.compile(r"\b[a-z][a-z0-9]*_[a-z][a-z0-9]*\b")
#: 「validate」独立词（含大小写变体）才属技术术语；驼峰连写（validateQuery /
#: onValidate 等）是合法标识符不命中（取 ops 断言词形推导口径，整词边界）
VALIDATE_WORD_RE = re.compile(r"(?<![A-Za-z0-9_])validate(?![A-Za-z0-9_])", re.I)

HEX_RE = re.compile(r"#[0-9A-Fa-f]{8}\b|#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")
JTY_NAME_RE = re.compile(r"--jty-[a-z0-9-]+")

# 字号下限（ui-spec §6-9：辅助说明 ≥13px；显式禁 12px 档 text-xs）
FONT_CSS_RE = re.compile(r"font-size\s*:\s*([0-9]+(?:\.[0-9]+)?)(px|rem)")
FONT_JS_RE = re.compile(r"fontSize\s*[:=]\s*['\"]?([0-9]+(?:\.[0-9]+)?)(px|rem)?['\"]?")
FONT_TW_RE = re.compile(r"text-\[([0-9]+(?:\.[0-9]+)?)(px|rem)\]")
FONT_MIN_PX = 13.0
REM_PX = 16.0

# @import 共享令牌（相对路径）
IMPORT_SHARED_RE = re.compile(r"@import\s+['\"]\.\./\.\./jty-tokens\.css['\"]")

# vite base（K2：Nginx 同域挂载路径）
VITE_BASE_RE = re.compile(r"base\s*:\s*['\"]/apps/smart-query/['\"]")

# 按钮契约清单（K3）：按钮文案与所在组件文件逐一对齐
BUTTON_CONTRACT: tuple[tuple[str, str], ...] = (
    ("apps/smart-query-ui/src/components/QueryPanel.tsx", "安全校验"),
    ("apps/smart-query-ui/src/components/QueryPanel.tsx", "清空"),
    ("apps/smart-query-ui/src/components/TopBar.tsx", "返回工作台"),
    ("apps/smart-query-ui/src/components/NoticeBanner.tsx", "关闭"),
)

# 结果区契约（K3）：结论徽章两态 + 原因列表 + 改写后的安全语句
RESULT_PANEL_REL = "apps/smart-query-ui/src/components/ResultPanel.tsx"
RESULT_PANEL_REQUIRED_TEXTS: tuple[str, ...] = ("校验结论", "已拦截", "拦截原因", "改写后的安全语句")

# 无权访问固定中文提示（红线 5：未登录/无权限不显示英文报错/堆栈）
DENIED_REQUIRED_TEXTS: tuple[str, ...] = ("无权访问", "您没有权限使用安全问数，请联系管理员开通")

# 登录失效固定中文提示（F3：401 与 403 必须分别处理，登录过期不得引导去「联系管理员开通」）
UNAUTHENTICATED_REQUIRED_TEXTS: tuple[str, ...] = ("登录已失效", "请返回工作台重新登录后再使用本页面")

# 鉴权提示页组件（两套文案的唯一出处；页面层只引用它）
AUTH_NOTICE_REL = "apps/smart-query-ui/src/components/AuthNotice.tsx"

# F4：语句输入框的占位示例必须是**能通过门禁的 SQL 语句**（原为自然语言句子，
# 用户照抄必被拦截）。该示例按后端口径必然含视图名与列名（技术内容），且该页
# 按契约 K3 本就展示规范化 SQL；故对「文案零技术术语」扫描做**逐字定点豁免**：
# 仅豁免下方这一条被裁决的示例语句，其余任何视图名 / 蛇形命名仍零容忍。
# 豁免以逐字常量实现（非通配、非正则放宽），并在 Q 分区做正向断言：
# 占位示例必须逐字等于该常量，且旧的自然语言示例必须零残留。
SANCTIONED_PLACEHOLDER_EXAMPLE = (
    "例如：SELECT dept_id, COUNT(*) AS cnt FROM v_jty_contract_summary GROUP BY dept_id"
)
#: 旧的自然语言占位示例（F4 修复后必须零残留）
OLD_NL_PLACEHOLDER = "例如：统计今年各专业所新签合同额"
#: 401（未登录）固定中文提示
UNAUTHENTICATED_TITLE = "登录已失效"
UNAUTHENTICATED_DESCRIPTION = "请返回工作台重新登录后再使用本页面"
#: 403（无权限）固定中文提示（沿用本应用既有文案）
DENIED_TITLE = "无权访问"
DENIED_DESCRIPTION = "您没有权限使用安全问数，请联系管理员开通"

#: 语句输入区组件（占位示例载体）
QUERY_PANEL_REL = "apps/smart-query-ui/src/components/QueryPanel.tsx"

#: 401 / 403 必须映射为两类不同的鉴权错误（不得合并为 denied）
AUTH_401_OK_RE = re.compile(r"status\s*===\s*401\s*\)\s*\{[^}]*'unauthenticated'")
AUTH_403_OK_RE = re.compile(r"status\s*===\s*403\s*\)\s*\{[^}]*'denied'")
AUTH_401_WRONG_RE = re.compile(r"status\s*===\s*401\s*\)\s*\{[^}]*'denied'")
AUTH_403_WRONG_RE = re.compile(r"status\s*===\s*403\s*\)\s*\{[^}]*'unauthenticated'")

# 后端线格式字段名只允许出现在请求出入口层（组件层一律消费领域模型）
WIRE_FIELD_TOKENS: tuple[str, ...] = ("violations", "safe_sql")

SCAN_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".css", ".html", ".json", ".svg"}
SKIP_DIR_NAMES = {"node_modules", "dist", ".git", ".vite", "coverage"}
BANNED_ARTIFACT_DIRS = ("node_modules", "dist")
BANNED_ARTIFACT_FILES = ("pnpm-lock.yaml", "package-lock.json", "yarn.lock")
BANNED_TRACKED_SEGMENTS = BANNED_ARTIFACT_DIRS + BANNED_ARTIFACT_FILES


# ---------------------------------------------------------------------------
# 通用工具
# ---------------------------------------------------------------------------
def strip_comments(text: str, suffix: str) -> str:
    """粗粒度注释剔除：css/svg/html 剔块注释（html 原样返回）；ts/tsx/js 另剔行注释
    （负向断言排除字符串内 http:// 形态，避免把网址当注释吞掉后半行）。"""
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
    """读取文件并剔除注释（仅代码部分参与禁词 / 色值 / 术语扫描）。"""
    return strip_comments(read_text(path), path.suffix)


def iter_source_files(app_dir: Path):
    """遍历应用目录下参与扫描的源码文件（跳过 node_modules/dist 等）。"""
    if not app_dir.is_dir():
        return
    for current, dirs, files in os.walk(app_dir):
        dirs[:] = [d for d in dirs if d not in SKIP_DIR_NAMES]
        for name in sorted(files):
            path = Path(current) / name
            if path.suffix.lower() in SCAN_SUFFIXES:
                yield path


def is_test_file(path: Path) -> bool:
    """测试文件 / 测试夹具：文件名为 *.test.* 或 *.spec.*（不属于部署面源码）。"""
    return ".test." in path.name or ".spec." in path.name


def iter_deploy_source_files(app_dir: Path):
    """遍历部署面源码文件（排除测试文件：请求契约与提问入口断言只针对部署面）。"""
    for path in iter_source_files(app_dir):
        if is_test_file(path):
            continue
        yield path


def ui_layer_files(app_dir: Path) -> list[Path]:
    """用户可见层文件：页面 + 入口 + 组件层 + index.html（J 分区术语扫描范围；
    测试文件 *.test.* 不属于用户可见面，不参与本分区扫描）。"""
    files = [app_dir / "src" / "App.tsx", app_dir / "src" / "main.tsx", app_dir / "index.html"]
    components = app_dir / "src" / "components"
    if components.is_dir():
        files.extend(sorted(components.glob("*.tsx")))
    return [
        path
        for path in files
        if path.is_file() and not path.name.endswith((".test.tsx", ".test.ts", ".spec.tsx", ".spec.ts"))
    ]


def ui_layer_rel_list(app_dir: Path) -> list[str]:
    """用户可见层文件的仓库相对路径清单（相对仓库根；用于定点豁免的唯一载体校验）。"""
    repo_root = app_dir.parent.parent
    return [
        path.resolve().relative_to(repo_root.resolve()).as_posix()
        for path in ui_layer_files(app_dir)
    ]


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
# 分项纯函数（供 pytest 正反对照复用）
# ---------------------------------------------------------------------------
def find_off_palette_hex(text: str) -> set[str]:
    """返回文本中色板外的 hex 色值集合（大写比较）。"""
    hits = {raw.upper() for raw in HEX_RE.findall(text)}
    return hits - PALETTE_ALLOWED


def find_bad_jty_names(text: str) -> set[str]:
    """返回文本中不在 K1 规范 12 名之列的 --jty-* 名。"""
    return set(JTY_NAME_RE.findall(text)) - set(K1_TOKENS)


def find_font_violations(code: str) -> list[str]:
    """字号下限违规清单：显式 text-xs + 一切小于 13px 的字号形态。"""
    found: list[str] = []
    if "text-xs" in code:
        found.append("text-xs")
    for regex, unit_optional in ((FONT_CSS_RE, False), (FONT_JS_RE, True), (FONT_TW_RE, False)):
        for match in regex.finditer(code):
            unit = match.group(2) if unit_optional else (match.group(2) or "px")
            value = float(match.group(1))
            px = value * REM_PX if unit == "rem" else value
            if px < FONT_MIN_PX:
                found.append(match.group(0))
    return found


def find_ui_term_hits(code: str) -> list[str]:
    """用户可见面技术术语命中清单（高信号词表 + 蛇形命名 + 直连请求形态）。

    F4 定点豁免：被裁决的占位示例语句（SANCTIONED_PLACEHOLDER_EXAMPLE）逐字替换为
    占位记号后再扫描——该语句是唯一允许出现的视图名/原始列名载体，其余仍零容忍。
    """
    scan_text = code.replace(SANCTIONED_PLACEHOLDER_EXAMPLE, "<SANCTIONED_PLACEHOLDER_EXAMPLE>")
    found: list[str] = []
    for token in UI_BANNED_TOKENS:
        if token in scan_text:
            found.append(f"词「{token}」")
    for match in UI_SNAKE_RE.finditer(scan_text):
        found.append(f"蛇形命名「{match.group(0)}」")
    if VALIDATE_WORD_RE.search(scan_text):
        found.append("独立技术词「validate」（驼峰连写标识符不算）")
    if "fetch(" in scan_text:
        found.append("组件层直连请求 fetch(")
    return found


def find_ask_entry_hits(code: str) -> list[str]:
    """自然语言提问入口命中清单（ask 端点字面量任何形态零容忍，契约 K3）。"""
    return [match.group(0) for match in ASK_ENTRY_RE.finditer(code)]


def find_src_banned_words(code: str) -> list[str]:
    """src 词级禁词命中清单（词表子串级，含红线 3 技能执行面词汇）。"""
    lowered = code.lower()
    return [word for word in SRC_BANNED_WORDS if word in lowered]


def check_fetch_prefix(code: str, rel: str) -> list[str]:
    """校验 /ext-api/ 字面量：只允许出现在请求出入口层，且路径必须以 K3 前缀起始
    （恰等于前缀的 BASE 常量形态合法）。"""
    problems: list[str] = []
    for hit in EXT_API_LITERAL_RE.findall(code):
        if rel not in API_LAYER_RELS:
            problems.append(f"{rel} 出现技术路径「{hit}」（只允许在请求出入口层）")
        elif hit != API_PREFIX and not hit.startswith(API_PREFIX + "/"):
            problems.append(f"请求路径「{hit}」必须以 {API_PREFIX} 为前缀（K3 契约）")
    return problems


def check_wire_field_leak(code: str) -> list[str]:
    """后端线格式字段名（violations / safe_sql）泄漏清单（只允许在 api.ts 契约层）。"""
    return [token for token in WIRE_FIELD_TOKENS if token in code]


def check_denied_texts(app_tsx_code: str) -> list[str]:
    """无权访问（403）固定中文提示缺失清单（红线 5）。"""
    return [text for text in DENIED_REQUIRED_TEXTS if text not in app_tsx_code]


def check_unauthenticated_texts(notice_code: str) -> list[str]:
    """登录失效（401）固定中文提示缺失清单（F3：401 与 403 必须分别处理）。"""
    return [text for text in UNAUTHENTICATED_REQUIRED_TEXTS if text not in notice_code]


def find_banned_artifacts_fs(app_dir: Path) -> list[str]:
    """文件系统层构建产物 / lockfile 清单。"""
    found: list[str] = []
    if not app_dir.is_dir():
        return found
    for current, dirs, files in os.walk(app_dir):
        for name in dirs:
            if name in BANNED_ARTIFACT_DIRS:
                found.append(str(Path(current).relative_to(app_dir) / name) + "/")
        # 记录后再剪枝：避免进入 node_modules 深层遍历
        dirs[:] = [d for d in dirs if d not in SKIP_DIR_NAMES]
        for name in files:
            if name in BANNED_ARTIFACT_FILES:
                found.append(str(Path(current).relative_to(app_dir) / name))
    return found


# ---------------------------------------------------------------------------
# 断言主体：对给定仓库根收集失败项
# ---------------------------------------------------------------------------
def collect_failures(root: Path, *, git_checks: bool = True) -> list[str]:
    """对 root 执行全部分区断言，返回失败清单（空 = 全部通过）。"""
    app_dir = root / APP_REL
    tokens_css = root / "apps" / "jty-tokens.css"
    fails = Failures()

    print(f"repo_root = {root}")

    # ------------------------------------------------------------------
    fails.section("A. 目录结构与必须文件")
    for rel in REQUIRED_FILES:
        fails.check((root / rel).is_file(), "SQM-A01-FILE-MISSING", f"必须存在：{rel}")

    # ------------------------------------------------------------------
    fails.section("B. 统一栈依赖与脚本（react/vite/tailwind/typescript + 测试运行器）")
    pkg_path = app_dir / "package.json"
    if pkg_path.is_file():
        try:
            pkg = json.loads(read_text(pkg_path))
        except json.JSONDecodeError as exc:
            pkg = None
            fails.check(False, "SQM-B02-PKG-JSON-INVALID", f"package.json 解析失败：{exc}")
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
                    "SQM-B02-DEP-MISSING",
                    f"package.json 必须声明依赖 {dep}",
                )
            for dep_name in merged:
                lowered = dep_name.lower()
                if lowered in BANNED_DEP_NAMES:
                    fails.check(False, "SQM-B02-DEP-BANNED", f"package.json 不得声明违禁依赖 {dep_name}")
            scripts_block = pkg.get("scripts")
            for script in REQUIRED_SCRIPTS:
                fails.check(
                    isinstance(scripts_block, dict) and script in scripts_block,
                    "SQM-B02-SCRIPT-MISSING",
                    f"package.json 必须声明脚本 {script}",
                )
    else:
        fails.check(False, "SQM-B02-PKG-MISSING", f"{APP_REL}/package.json 不存在")

    # ------------------------------------------------------------------
    fails.section("C. 共享令牌 import（相对路径 ../../jty-tokens.css）")
    index_css = app_dir / "src" / "index.css"
    if index_css.is_file():
        code = strip_comments(read_text(index_css), ".css")
        fails.check(
            IMPORT_SHARED_RE.search(code) is not None,
            "SQM-C03-SHARED-TOKEN-IMPORT",
            "src/index.css 必须以 @import \"../../jty-tokens.css\" 引入共享令牌（K1）",
        )
    else:
        fails.check(False, "SQM-C03-INDEX-CSS-MISSING", "src/index.css 不存在")

    # ------------------------------------------------------------------
    fails.section("D. --jty-* 名 ⊆ K1 规范 12 名（本应用源码内出现的全部变量名）")
    if tokens_css.is_file():
        fails.check(True, "SQM-D04-TARGET-FILE", "apps/jty-tokens.css 存在（import 目标）")
    else:
        fails.check(False, "SQM-A01-FILE-MISSING", "apps/jty-tokens.css 不存在（import 目标缺失）")
    bad_names: set[str] = set()
    for path in iter_source_files(app_dir):
        bad_names |= find_bad_jty_names(code_of(path))
    fails.check(
        not bad_names,
        "SQM-D04-JTY-NAME",
        f"源码出现的 --jty-* 名必须 ⊆ K1 规范 12 名，越界：{sorted(bad_names)}",
    )

    # ------------------------------------------------------------------
    fails.section("E. 色板白名单（全 hex ∈ K1 十二色）")
    off_palette: dict[str, list[str]] = {}
    for path in iter_source_files(app_dir):
        rel = path.relative_to(root).as_posix()
        for color in sorted(find_off_palette_hex(code_of(path))):
            off_palette.setdefault(color, []).append(rel)
    fails.check(
        not off_palette,
        "SQM-E05-OFF-PALETTE-COLOR",
        f"色板外杂色 = {off_palette}（白名单 {sorted(PALETTE_ALLOWED)}）",
    )

    # ------------------------------------------------------------------
    fails.section("F. 渐变 / 阴影 / 霓虹禁词")
    style_hits: list[str] = []
    for path in iter_source_files(app_dir):
        code = code_of(path)
        rel = path.relative_to(root).as_posix()
        for word in FORBIDDEN_STYLE_WORDS:
            if word in code:
                style_hits.append(f"{rel} 含禁词「{word}」")
    fails.check(
        not style_hits,
        "SQM-F06-FORBIDDEN-STYLE",
        f"严禁渐变花哨卡片与霓虹风，命中：{style_hits}",
    )

    # ------------------------------------------------------------------
    fails.section("G. src 词级禁词（红线 4 状态库/请求封装/图表库 + 红线 3 技能执行面）")
    src_text = "\n".join(code_of(p) for p in iter_source_files(app_dir))
    for word in SRC_BANNED_WORDS:
        fails.check(
            word not in src_text.lower(),
            "SQM-G07-SRC-BANNED-WORD",
            f"应用源码内不得出现 `{word}`（红线 3/4：无技能执行面 + 原生请求 + 统一栈 + 无图表不引图表库）",
        )

    # ------------------------------------------------------------------
    fails.section("H. 请求契约（K3：唯一端点前缀 + ask 入口物理禁入）")
    api_hits = 0
    fetch_problems: list[str] = []
    ask_problems: list[str] = []
    for path in iter_deploy_source_files(app_dir):
        rel = path.relative_to(root).as_posix()
        code = code_of(path)
        fetch_problems.extend(check_fetch_prefix(code, rel))
        ask_problems.extend(f"{rel} 出现提问入口字面量「{hit}」" for hit in find_ask_entry_hits(code))
        if rel in API_LAYER_RELS:
            api_hits += len(EXT_API_LITERAL_RE.findall(code))
    fails.check(
        api_hits > 0,
        "SQM-H08-FETCH-BASE-MISSING",
        f"请求出入口层必须包含前缀 {API_PREFIX}",
    )
    fails.check(
        not fetch_problems,
        "SQM-H08-FETCH-PREFIX",
        f"请求路径违规：{fetch_problems}",
    )
    api_ts = app_dir / "src" / "lib" / "api.ts"
    if api_ts.is_file():
        api_code = code_of(api_ts)
        fails.check(
            "/validate" in api_code,
            "SQM-H08-VALIDATE-ENDPOINT",
            "src/lib/api.ts 必须调用 /validate 校验端点（K3）",
        )
        fails.check(
            re.search(r'JSON\.stringify\(\{\s*sql\s*:', api_code) is not None or '"sql"' in api_code,
            "SQM-H08-REQUEST-BODY",
            'src/lib/api.ts 请求体必须恰为 {"sql": string}（K3，对象字面量或字符串键形态其一）',
        )
    else:
        fails.check(False, "SQM-A01-FILE-MISSING", "src/lib/api.ts 不存在")
    fails.check(
        not ask_problems,
        "SQM-H08-ASK-ENTRY",
        f"不得提供自然语言提问入口（K3），命中：{ask_problems}",
    )

    # ------------------------------------------------------------------
    fails.section("I. index.html 语言与标题")
    index_html = app_dir / "index.html"
    if index_html.is_file():
        html_text = read_text(index_html)
        fails.check(
            'lang="zh-CN"' in html_text,
            "SQM-I09-HTML-LANG",
            'index.html 必须 lang="zh-CN"',
        )
        # P2-5（ui-spec §6-7/§4，R-MT-1 裁决收紧）：标题双条件 = 平台全称 AND 逐字页面名「领导专属安全问数」，
        # 限定在 <title> 标签内；不再用「安全问数」子串口径
        title_match = re.search(r"<title>([^<]*)</title>", html_text)
        title_text = title_match.group(1) if title_match else ""
        fails.check(
            "四川省交通勘察设计研究院 · 智汇交通 AI 平台" in title_text
            and "领导专属安全问数" in title_text,
            "SQM-I09-HTML-TITLE",
            "index.html 标题必须为「四川省交通勘察设计研究院 · 智汇交通 AI 平台 · 领导专属安全问数」格式（含平台全称与页面名）",
        )
    else:
        fails.check(False, "SQM-A01-FILE-MISSING", "index.html 不存在")

    # ------------------------------------------------------------------
    fails.section("J. 用户可见面零技术术语（ui-spec §6-8，含禁自然语言提问入口）")
    term_hits: list[str] = []
    for path in ui_layer_files(app_dir):
        rel = path.relative_to(root).as_posix()
        for hit in find_ui_term_hits(code_of(path)):
            term_hits.append(f"{rel} {hit}")
    fails.check(
        not term_hits,
        "SQM-J10-UI-TERM",
        f"用户可见面不得出现技术术语/原始字段名/技术路径/提问入口：{term_hits}",
    )

    # ------------------------------------------------------------------
    fails.section("K. 字号下限（ui-spec §6-9：≥13px，禁 12px 档 text-xs）")
    font_hits: list[str] = []
    for path in iter_source_files(app_dir):
        for hit in find_font_violations(code_of(path)):
            font_hits.append(f"{path.relative_to(root).as_posix()} 含「{hit}」")
    fails.check(
        not font_hits,
        "SQM-K11-FONT-SIZE",
        f"字号低于 13px 或使用 text-xs：{font_hits}",
    )

    # ------------------------------------------------------------------
    fails.section("L. 构建产物零入库（node_modules / dist / lockfile）")
    fs_banned = find_banned_artifacts_fs(app_dir)
    fails.check(
        not fs_banned,
        "SQM-L12-FS-BANNED-ARTIFACT",
        f"工作区不得存在禁入构建产物/lockfile（请清理后复跑）：{fs_banned}",
    )
    if git_checks:
        proc = subprocess.run(
            ["git", "ls-files", APP_REL],
            cwd=str(root),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        if proc.returncode != 0:
            fails.check(False, "SQM-L12-GIT-COMMAND", f"git ls-files 执行失败：{proc.stderr.strip()}")
        else:
            tracked = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            bad_tracked = [
                line
                for line in tracked
                if any(seg in line for seg in BANNED_TRACKED_SEGMENTS) or "/dist/" in f"/{line}"
            ]
            fails.check(
                not bad_tracked,
                "SQM-L12-GIT-TRACKED-ARTIFACT",
                f"git 已跟踪禁入文件（不得入库）：{bad_tracked}",
            )

    # ------------------------------------------------------------------
    fails.section("M. vite base = /apps/smart-query/（K2）")
    vite_conf = app_dir / "vite.config.ts"
    if vite_conf.is_file():
        code = strip_comments(read_text(vite_conf), ".ts")
        fails.check(
            VITE_BASE_RE.search(code) is not None,
            "SQM-M13-VITE-BASE",
            "vite.config.ts 必须 base: '/apps/smart-query/'（K2/Nginx 同域挂载）",
        )
    else:
        fails.check(False, "SQM-A01-FILE-MISSING", "vite.config.ts 不存在")

    # ------------------------------------------------------------------
    fails.section("N. 中文界面（页面主体为安全问数中文文案）")
    app_tsx = app_dir / "src" / "App.tsx"
    notice_tsx = root / AUTH_NOTICE_REL
    notice_code = read_text(notice_tsx) if notice_tsx.is_file() else ""
    if app_tsx.is_file():
        app_code = read_text(app_tsx)
        for word in ("安全校验", "安全问数"):
            fails.check(
                word in app_code,
                "SQM-N14-CHINESE-UI",
                f"src/App.tsx 必须包含中文界面词「{word}」",
            )
        for missing in check_denied_texts(app_code + notice_code):
            fails.check(
                False,
                "SQM-N14-DENIED-TEXT",
                f"未登录/无权限固定中文提示缺失（红线 5）：「{missing}」",
            )
        for missing in check_unauthenticated_texts(app_code + notice_code):
            fails.check(
                False,
                "SQM-N14-UNAUTHENTICATED-TEXT",
                f"登录失效固定中文提示缺失（F3）：「{missing}」",
            )
    else:
        fails.check(False, "SQM-A01-FILE-MISSING", "src/App.tsx 不存在")

    # ------------------------------------------------------------------
    fails.section("O. 按钮契约清单（K3：每个按钮文案落在指定组件）")
    for rel, label in BUTTON_CONTRACT:
        path = root / rel
        if path.is_file():
            fails.check(
                label in code_of(path),
                "SQM-O15-BUTTON-CONTRACT",
                f"{rel} 必须包含按钮文案「{label}」",
            )
        else:
            fails.check(False, "SQM-A01-FILE-MISSING", f"{rel} 不存在（按钮契约无目标）")

    # ------------------------------------------------------------------
    fails.section("P. 结果区契约（K3：通过/拦截 + 原因列表 + 改写后的安全语句）")
    result_panel = root / RESULT_PANEL_REL
    if result_panel.is_file():
        panel_code = code_of(result_panel)
        for text in RESULT_PANEL_REQUIRED_TEXTS:
            fails.check(
                text in panel_code,
                "SQM-P16-RESULT-CONTRACT",
                f"{RESULT_PANEL_REL} 必须包含结果区文案「{text}」",
            )
        leaks = check_wire_field_leak(panel_code)
        fails.check(
            not leaks,
            "SQM-P16-WIRE-FIELD-LEAK",
            f"组件层不得出现后端线格式字段名（只允许在请求出入口层）：{leaks}",
        )
    else:
        fails.check(False, "SQM-A01-FILE-MISSING", f"{RESULT_PANEL_REL} 不存在")
    if app_tsx.is_file():
        app_leaks = check_wire_field_leak(code_of(app_tsx))
        fails.check(
            not app_leaks,
            "SQM-P16-WIRE-FIELD-LEAK",
            f"页面层不得出现后端线格式字段名（只允许在请求出入口层）：{app_leaks}",
        )

    # ------------------------------------------------------------------
    fails.section("Q. 401/403 分别处理与占位示例契约（F3 / F4）")
    sq_api = app_dir / "src" / "lib" / "api.ts"
    if sq_api.is_file():
        sq_api_code = code_of(sq_api)
        fails.check(
            AUTH_401_OK_RE.search(sq_api_code) is not None,
            "SQM-Q17-AUTH-401-UNAUTHENTICATED",
            "src/lib/api.ts 必须把 401 映射为 'unauthenticated'（登录已失效）",
        )
        fails.check(
            AUTH_403_OK_RE.search(sq_api_code) is not None,
            "SQM-Q17-AUTH-403-DENIED",
            "src/lib/api.ts 必须把 403 映射为 'denied'（无权访问）",
        )
        fails.check(
            AUTH_401_WRONG_RE.search(sq_api_code) is None,
            "SQM-Q17-AUTH-401-NOT-DENIED",
            "src/lib/api.ts 的 401 分支不得映射为 'denied'（登录过期不得引导去联系管理员开通）",
        )
        fails.check(
            AUTH_403_WRONG_RE.search(sq_api_code) is None,
            "SQM-Q17-AUTH-403-NOT-UNAUTHENTICATED",
            "src/lib/api.ts 的 403 分支不得映射为 'unauthenticated'",
        )
    else:
        fails.check(False, "SQM-A01-FILE-MISSING", "src/lib/api.ts 不存在")
    # F3：鉴权提示页两套固定中文文案（401 / 403 互不相同）
    sq_notice = root / AUTH_NOTICE_REL
    if sq_notice.is_file():
        notice_code = read_text(sq_notice)
        for text in (UNAUTHENTICATED_TITLE, UNAUTHENTICATED_DESCRIPTION, DENIED_TITLE, DENIED_DESCRIPTION):
            fails.check(
                text in notice_code,
                "SQM-Q17-AUTH-NOTICE-TEXT",
                f"{AUTH_NOTICE_REL} 必须含鉴权固定中文文案「{text}」",
            )
        fails.check(
            UNAUTHENTICATED_DESCRIPTION != DENIED_DESCRIPTION,
            "SQM-Q17-AUTH-NOTICE-DISTINCT",
            "401 与 403 的提示文案必须不同",
        )
    else:
        fails.check(False, "SQM-A01-FILE-MISSING", f"{AUTH_NOTICE_REL} 不存在")
    # F4：占位示例必须是被裁决的合法 SQL 示例；旧的自然语言示例零残留
    query_panel = root / QUERY_PANEL_REL
    if query_panel.is_file():
        panel_text = read_text(query_panel)
        fails.check(
            SANCTIONED_PLACEHOLDER_EXAMPLE in panel_text,
            "SQM-Q17-PLACEHOLDER-SQL-EXAMPLE",
            f"{QUERY_PANEL_REL} 的占位示例必须逐字等于被裁决的合法查询语句",
        )
        fails.check(
            OLD_NL_PLACEHOLDER not in panel_text,
            "SQM-Q17-PLACEHOLDER-NL-GONE",
            f"{QUERY_PANEL_REL} 不得残留旧的自然语言占位示例",
        )
        # 定点豁免只允许这一处载体：视图名不得扩散到其他可见面文件
        other_hits = [
            rel
            for rel, path in (
                (rel, root / rel)
                for rel in ui_layer_rel_list(app_dir)
            )
            if path.is_file() and rel != QUERY_PANEL_REL
            and SANCTIONED_PLACEHOLDER_EXAMPLE in read_text(path)
        ]
        fails.check(
            not other_hits,
            "SQM-Q17-PLACEHOLDER-ONLY-ONE-PLACE",
            f"被豁免的示例语句只允许出现在 {QUERY_PANEL_REL}，其他可见面文件出现即违规：{other_hits}",
        )
    else:
        fails.check(False, "SQM-A01-FILE-MISSING", f"{QUERY_PANEL_REL} 不存在")

    return fails.items


# ---------------------------------------------------------------------------
# 金丝雀（非空转对照）：临时目录违规合成样本，断言必须失败
# ---------------------------------------------------------------------------
CANARY_SKELETON: dict[str, str] = {
    # ---- 共享令牌目标文件（存在性即可；C 分区看应用侧 import 行）----
    "apps/jty-tokens.css": ":root {\n  --jty-primary:#155EEF;\n}\n",
    # ---- 统一栈：违禁依赖 axios/echarts + 缺必需依赖与脚本（B02）----
    "apps/smart-query-ui/package.json": json.dumps(
        {
            "name": "smart-query-ui-canary",
            "private": True,
            "scripts": {"dev": "vite", "build": "vite build", "typecheck": "tsc --noEmit"},
            "dependencies": {"react": "^18.3.1", "axios": "^1.7.0"},
            "devDependencies": {"typescript": "^5.6.3", "vite": "^5.4.11"},
        },
        ensure_ascii=False,
        indent=2,
    ),
    # ---- vite base 错误（M13）----
    "apps/smart-query-ui/vite.config.ts": "export default { base: '/wrong-base/' };\n",
    "apps/smart-query-ui/vitest.config.ts": (
        "import { defineConfig } from 'vitest/config';\n"
        "export default defineConfig({ test: {} });\n"
    ),
    "apps/smart-query-ui/tsconfig.json": '{ "compilerOptions": { "strict": true } }\n',
    "apps/smart-query-ui/tailwind.config.ts": "export default { content: [], theme: {} };\n",
    "apps/smart-query-ui/postcss.config.js": "export default { plugins: {} };\n",
    # ---- 英文语言 + 标题缺中文 + 可见文本技术术语与提问入口（I09 / J10）----
    "apps/smart-query-ui/index.html": (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head><title>smart query console</title></head>\n"
        '<body><div id="root"></div>\n'
        "<p>调用接口查询结果集 /ext-api/v1/smart-query/validate</p>\n"
        '<script type="module" src="/src/main.tsx"></script>\n'
        "</body>\n</html>\n"
    ),
    "apps/smart-query-ui/src/main.tsx": "import App from './App';\n",
    # ---- 页面：蛇形命名 + 截断 + text-xs + shadow + 缺中文词 + 缺无权提示（J10/K11/F06/N14）----
    "apps/smart-query-ui/src/App.tsx": (
        "export default function App() {\n"
        "  const user_name = 'demo';\n"
        "  return (\n"
        "    <div>\n"
        "      <span className=\"text-xs shadow-md\">数据已截断</span>\n"
        "    </div>\n"
        "  );\n"
        "}\n"
    ),
    # ---- 样式：无共享令牌 import + 渐变 + 杂色 + 旧令牌名 + 小字号（C03/F06/E05/D04/K11）----
    "apps/smart-query-ui/src/index.css": (
        "@tailwind base;\n"
        ".panel {\n"
        "  background: linear-gradient(90deg, #FF6B00, #FFFFFF);\n"
        "  color: var(--jty-topbar);\n"
        "  font-size: 12px;\n"
        "}\n"
    ),
    # ---- 请求出入口：前缀不符 + ask 提问入口（H08）----
    "apps/smart-query-ui/src/lib/api.ts": (
        "const client = {\n"
        "  check: (path: string) => fetch(`/ext-api/v1/other/list${path}`),\n"
        "  ask: (question: string) => fetch('/ext-api/v1/smart-query/ask'),\n"
        "};\n"
        "export default client;\n"
    ),
    # ---- 状态文件（必须文件之一；违规由其他分区承担）----
    "apps/smart-query-ui/src/lib/appState.ts": "export const state = 1;\n",
    "apps/smart-query-ui/src/lib/api.test.ts": "export {};\n",
    "apps/smart-query-ui/src/lib/appState.test.ts": "export {};\n",
    "apps/smart-query-ui/src/App.test.tsx": "export {};\n",
    # ---- 顶栏：缺「返回工作台」按钮契约（O15）----
    "apps/smart-query-ui/src/components/TopBar.tsx": "export const bar = 1;\n",
    # ---- 鉴权提示页：缺两套固定中文文案（Q17）----
    "apps/smart-query-ui/src/components/AuthNotice.tsx": "export const notice = 1;\n",
    "apps/smart-query-ui/src/components/AuthNotice.test.tsx": "export {};\n",
    # ---- 输入区：缺「安全校验」「清空」按钮契约 + 技能执行面词 + 旧自然语言占位示例（O15/G07/Q17）----
    "apps/smart-query-ui/src/components/QueryPanel.tsx": (
        "export const panel = '运行技能面板';\n"
        "export const old = '例如：统计今年各专业所新签合同额';\n"
    ),
    # ---- 结果区：缺结果区契约文案 + 线格式字段名泄漏（P16）----
    "apps/smart-query-ui/src/components/ResultPanel.tsx": (
        "export const BadPanel = (props: { wire: { violations: string[] } }) => (\n"
        "  <ul>{props.wire.violations.map((item) => <li>{item}</li>)}</ul>\n"
        ");\n"
    ),
    "apps/smart-query-ui/src/components/NoticeBanner.tsx": "export const notice = 1;\n",
    "apps/smart-query-ui/src/components/TopBar.test.tsx": "export {};\n",
    "apps/smart-query-ui/src/components/QueryPanel.test.tsx": "export {};\n",
    "apps/smart-query-ui/src/components/ResultPanel.test.tsx": "export {};\n",
    "apps/smart-query-ui/src/vite-env.d.ts": '/// <reference types="vite/client" />\n',
    "apps/smart-query-ui/public/favicon.svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"></svg>\n'
    ),
    # ---- 构建产物（L12 文件系统层）----
    "apps/smart-query-ui/pnpm-lock.yaml": "lockfileVersion: '9.0'\n",
    "apps/smart-query-ui/node_modules/.placeholder": "synthetic\n",
    "apps/smart-query-ui/dist/.placeholder": "synthetic\n",
    "scripts/assert_smart_query_ui.py": "# synthetic stub\n",
}

#: canary 必须命中的分区指纹前缀（非空转的覆盖面下限）
CANARY_EXPECTED_FINGERPRINTS: tuple[str, ...] = (
    "SQM-B02",  # 违禁依赖 axios + 缺必需依赖/脚本
    "SQM-C03",  # 缺共享令牌 import
    "SQM-D04",  # 旧令牌名 --jty-topbar 越界
    "SQM-E05",  # 色板外杂色 #FF6B00
    "SQM-F06",  # linear-gradient / shadow-
    "SQM-G07",  # 源码出现 axios + 技能执行面词「运行技能」
    "SQM-H08",  # 请求前缀不符 + ask 提问入口 + 缺请求体契约
    "SQM-I09",  # lang=en + 标题缺平台全称（含页面名缺「四川省交通勘察设计研究院 · 智汇交通 AI 平台」形态）
    "SQM-J10",  # 用户可见面技术术语 / 蛇形命名 / 直连请求
    "SQM-K11",  # text-xs / 12px 字号
    "SQM-L12",  # node_modules / dist / lockfile 落盘
    "SQM-M13",  # vite base 错误
    "SQM-N14",  # 页面缺中文界面词 + 缺无权固定中文提示
    "SQM-O15",  # 按钮契约缺失（安全校验/清空/返回工作台/关闭）
    "SQM-P16",  # 结果区契约缺失 + 线格式字段名泄漏
    "SQM-Q17",  # 401/403 两类鉴权区分 + 占位示例为合法 SQL
)

#: P2-5 标题双条件探针样本（仅写入临时 canary 骨架的 index.html，绝不触碰真实文件）。
#: 既有负向样例（上方骨架 index.html 的 "smart query console"）保持不变、必须仍被检出；
#: 下方负向样例覆盖「含页面名但缺平台全称」这一新违规形态（单条件时代会漏报）。
CANARY_TITLE_NEGATIVE_HTML: str = (
    "<!doctype html>\n"
    '<html lang="zh-CN">\n'
    "<head><title>平台 · 领导专属安全问数</title></head>\n"
    '<body><div id="root"></div>\n'
    "<p>调用接口查询结果集 /ext-api/v1/smart-query/validate</p>\n"
    '<script type="module" src="/src/main.tsx"></script>\n'
    "</body>\n</html>\n"
)
#: 正向对照 = P2-5 新格式全称标题 → SQM-I09-HTML-TITLE 必须放行（不误报）。
CANARY_TITLE_POSITIVE_HTML: str = (
    "<!doctype html>\n"
    '<html lang="zh-CN">\n'
    "<head><title>四川省交通勘察设计研究院 · 智汇交通 AI 平台 · 领导专属安全问数</title></head>\n"
    '<body><div id="root"></div>\n'
    "<p>调用接口查询结果集 /ext-api/v1/smart-query/validate</p>\n"
    '<script type="module" src="/src/main.tsx"></script>\n'
    "</body>\n</html>\n"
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

    退出码：1 = 断言有效（违规样本被检出，B10 期望的非 0）；
           0 = 断言空转（违规未被检出，属脚本缺陷，验收按失败处理）。
    """
    print("=== CANARY 模式：临时目录违规合成样本，断言必须失败（非空转对照） ===")
    with tempfile.TemporaryDirectory(prefix="smartquery-canary-") as tmp:
        canary_root = build_canary_root(Path(tmp))
        failures = collect_failures(canary_root, git_checks=False)
        fingerprints = {item.split("]", 1)[0].lstrip("[") for item in failures}

        # ---- P2-5 标题双条件双向探针：覆写临时骨架 index.html 后复跑同一套断言 ----
        # 负向（含逐字页面名「领导专属安全问数」缺平台全称）必须检出 SQM-I09-HTML-TITLE（不漏报）；
        # 正向（新格式全称标题）必须放行（不误报）。任一 MISS = 断言空转，按脚本缺陷处理。
        index_probe = canary_root / "apps" / "smart-query-ui" / "index.html"
        title_code = "SQM-I09-HTML-TITLE"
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

        covered = [
            prefix
            for prefix in CANARY_EXPECTED_FINGERPRINTS
            if any(fp.startswith(prefix) for fp in fingerprints)
        ]
        print(
            f"\n--- canary 检出失败 {len(failures)} 项，覆盖分区 {len(covered)}/"
            f"{len(CANARY_EXPECTED_FINGERPRINTS)} ---"
        )
        for prefix in CANARY_EXPECTED_FINGERPRINTS:
            hit = any(fp.startswith(prefix) for fp in fingerprints)
            print(f"  [{'HIT' if hit else 'MISS'}] {prefix}")
        if failures and probe_ok:
            print("\nRESULT: CANARY DETECTED（违规样本被断言正确检出 → 本模式按 B10 语义退出非 0）")
            return 1
        if not probe_ok:
            print("\nRESULT: CANARY-INEFFECTIVE（P2-5 标题双向探针漏报/误报 = 断言空转，属脚本缺陷）")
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
