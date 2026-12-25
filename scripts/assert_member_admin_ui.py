#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
assert_member_admin_ui.py —— 分支 C（branch-1d-members-fe）成员管理独立前端静态验收断言脚本

依据：
  - CLAUDE.md 第 2 节红线 4（apps/* 统一 React+TS+Vite+Tailwind，严禁
    Recoil/Zustand/请求封装库混用；无图表则不得引入图表库）、红线 7（仓库安全）；
  - docs/ui-spec.md 第 1 节色板（12 令牌）、第 4 节 C 成员管理页、
    第 6 节硬验收清单第 8 条（用户可见面零技术术语）/ 第 9 条（字号下限）/ 第 10 条；
  - 00_plan.md §3-K1（共享令牌 12 名 ⊆ 校验口径）、§3-K2（请求前缀
    /ext-api/v1/admin/members）、§3-K3（页面形态）、§3-K7（本脚本断言清单）。

断言分区（指纹前缀）：
  A 结构必须文件      B 统一栈依赖与脚本   C 共享令牌 import
  D --jty-* 名 ⊆ 12  E 色板白名单         F 渐变阴影禁词
  G 词级禁词          H 请求路径前缀       I index.html 语言与标题
  J 用户可见面零术语  K 字号下限           L 构建产物禁入
  M vite base         N 中文界面           O 导入预检角色列零裸键（J17①）

用法：
  python scripts/assert_member_admin_ui.py            # 正常模式：全部断言通过 → exit 0
  python scripts/assert_member_admin_ui.py --canary   # 金丝雀模式：在临时目录构建违规合成
                                                      # 样本并断言必须失败（非空转对照）→
                                                      # 检出违规 exit 1 + CANARY DETECTED；
                                                      # 未检出（断言空转）exit 0 + CANARY-INEFFECTIVE。

注意：本脚本只读仓库文件；canary 模式仅在系统临时目录写合成样本，绝不改动真实文件。
文本断言类规则已在合成样例上完成「不误报 / 不漏报」双向冒烟（见 tests/test_member_admin_ui.py）。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

APP_REL = "apps/member-admin-ui"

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
    "apps/member-admin-ui/package.json",
    "apps/member-admin-ui/vite.config.ts",
    "apps/member-admin-ui/vitest.config.ts",
    "apps/member-admin-ui/tsconfig.json",
    "apps/member-admin-ui/tailwind.config.ts",
    "apps/member-admin-ui/postcss.config.js",
    "apps/member-admin-ui/index.html",
    "apps/member-admin-ui/public/favicon.svg",
    "apps/member-admin-ui/src/main.tsx",
    "apps/member-admin-ui/src/App.tsx",
    "apps/member-admin-ui/src/index.css",
    "apps/member-admin-ui/src/vite-env.d.ts",
    "apps/member-admin-ui/src/lib/api.ts",
    "apps/member-admin-ui/src/lib/format.ts",
    "apps/member-admin-ui/src/lib/deptTree.ts",
    "apps/member-admin-ui/src/lib/api.test.ts",
    "apps/member-admin-ui/src/lib/format.test.ts",
    "apps/member-admin-ui/src/lib/deptTree.test.ts",
    "apps/member-admin-ui/src/components/TopBar.tsx",
    "apps/member-admin-ui/src/components/DeptTree.tsx",
    "apps/member-admin-ui/src/components/MemberToolbar.tsx",
    "apps/member-admin-ui/src/components/MemberTable.tsx",
    "apps/member-admin-ui/src/components/PaginationBar.tsx",
    "apps/member-admin-ui/src/components/BaseModal.tsx",
    "apps/member-admin-ui/src/components/NoticeBanner.tsx",
    "apps/member-admin-ui/src/components/MemberFormModal.tsx",
    "apps/member-admin-ui/src/components/PasswordModal.tsx",
    "apps/member-admin-ui/src/components/ConfirmDialog.tsx",
    "apps/member-admin-ui/src/components/ImportWizardModal.tsx",
    "apps/member-admin-ui/src/components/ImportWizardModal.test.tsx",
    "apps/member-admin-ui/src/components/AuthNotice.tsx",
    "apps/member-admin-ui/src/components/__tests__/AuthNotice.test.tsx",
    "apps/member-admin-ui/src/components/__tests__/MemberTable.test.tsx",
    "scripts/assert_member_admin_ui.py",
)

# 统一栈必需依赖（dependencies ∪ devDependencies；无图表 → 图表库禁入）
REQUIRED_DEPS: tuple[str, ...] = ("react", "react-dom", "typescript", "vite", "tailwindcss", "vitest")
BANNED_DEP_NAMES = {"recoil", "zustand", "axios", "echarts"}
REQUIRED_SCRIPTS: tuple[str, ...] = ("dev", "build", "test", "typecheck")

# src 词级禁词（子串级；红线 4 + 无图表口径）
SRC_BANNED_WORDS: tuple[str, ...] = ("recoil", "zustand", "axios", "echarts")

# 渐变 / 阴影 / 霓虹禁词（与 1C 看板断言同词表 + neon）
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

# K2 契约：请求前缀；该技术路径只允许出现在请求出入口层
API_PREFIX = "/ext-api/v1/admin/members"
API_LAYER_RELS = {"apps/member-admin-ui/src/lib/api.ts"}
EXT_API_LITERAL_RE = re.compile(r"/ext-api/[^'\"`\s]*")

# 用户可见面零技术术语（ui-spec §6-8）：高信号词表 + 蛇形命名（原始字段名形态）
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
)
UI_SNAKE_RE = re.compile(r"\b[a-z][a-z0-9]*_[a-z][a-z0-9]*\b")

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

# vite base（K3：Nginx 同域挂载路径）
VITE_BASE_RE = re.compile(r"base\s*:\s*['\"]/apps/member-admin/['\"]")

# 导入预检角色列守卫（ui-spec §6-8 / §6-10 / 评审 P1-3 = J17①）：
# 「{row.role}」裸键直接渲染形态（允许花括号内侧空白变体）；映射函数调用等
# 其他写法（如 {roleLabelOf(row.role)}）不命中；映射缺失必须兜底「未知角色」。
RAW_ROLE_RENDER_RE = re.compile(r"\{\s*row\s*\.\s*role\s*\}")
ROLE_FALLBACK_MARK = "未知角色"
ROLE_GUARD_TARGET_REL = "apps/member-admin-ui/src/components/ImportWizardModal.tsx"

# ---------------------------------------------------------------------------
# F3：401（未登录）与 403（无权限）必须区分为两类鉴权错误
# （登录过期不得被引导去「联系管理员开通」；契约 K3 + 冒烟清单 S2-6/S2-7）
# ---------------------------------------------------------------------------
#: 401 分支必须映射为 unauthenticated（分支体内不得出现 denied）
AUTH_401_OK_RE = re.compile(r"status\s*===\s*401\s*\)\s*\{[^}]*'unauthenticated'")
AUTH_401_WRONG_RE = re.compile(r"status\s*===\s*401\s*\)\s*\{[^}]*'denied'")
#: 403 分支必须映射为 denied（分支体内不得出现 unauthenticated）
AUTH_403_OK_RE = re.compile(r"status\s*===\s*403\s*\)\s*\{[^}]*'denied'")
AUTH_403_WRONG_RE = re.compile(r"status\s*===\s*403\s*\)\s*\{[^}]*'unauthenticated'")

#: 两类鉴权错误的固定中文文案（401 / 403 各一套，不得混用）
AUTH_401_TITLE = "登录已失效"
AUTH_401_DESCRIPTION = "请返回工作台重新登录后再使用本页面"
AUTH_403_TITLE = "无权访问"
AUTH_403_DESCRIPTION = "您没有权限查看此页面，请联系管理员开通"

#: 鉴权提示页组件（两套文案的唯一出处）
AUTH_NOTICE_REL = "apps/member-admin-ui/src/components/AuthNotice.tsx"

# ---------------------------------------------------------------------------
# F1：后端成员记录邮箱可为空（MemberRecord.email: str | None），
# 映射边界必须把 null 归一为空串（组件层类型保持非空字符串）
# ---------------------------------------------------------------------------
#: 线格式 email 字段必须声明为可空
NULLABLE_EMAIL_RE = re.compile(r"email\s*:\s*string\s*\|\s*null")
#: 映射边界必须做空值归一（null → 空串）
EMAIL_NORMALIZE_RE = re.compile(r"email\s*:\s*wire\.email\s*\?\?")

# ---------------------------------------------------------------------------
# F2：下载导入模板的请求 URL 必须逐字等于后端真实路由
# （后端 admin_members.py: ROUTER_PREFIX='/v1/admin/members' + @router.get("/members/import-template")）
# ---------------------------------------------------------------------------
#: 正确的端点路径（网关前缀 /ext-api 之外的部分）
IMPORT_TEMPLATE_PATH = "/members/import-template"
#: 错误形态（漏一段 /members）：出现即判失败（注意它不是正确形态的子串，
#: 正确形态为 "/members/import-template"，此处匹配的是 "/import-template" 紧跟 BASE 的形态）
IMPORT_TEMPLATE_PATH_WRONG_RE = re.compile(r"\$\{BASE\}/import-template")

SCAN_SUFFIXES = {".ts", ".tsx", ".js", ".jsx", ".css", ".html", ".json", ".svg"}
SKIP_DIR_NAMES = {"node_modules", "dist", ".git", ".vite", "coverage"}
#: 测试文件识别：*.test.* / *.spec.*（同 assert_smart_query_ui.py 口径）
TEST_FILE_NAME_RE = re.compile(r"\.(test|spec)\.(ts|tsx|js|jsx|mts|cts)$", re.I)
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
    """测试文件 / 测试夹具：文件名为 *.test.* 或 *.spec.*（纯文件名口径，
    与 assert_smart_query_ui.py / assert_ops_dashboard_ui.py 一致；
    __tests__/ 目录不再参与豁免判定，其下非测试命名文件属部署面源码）。"""
    return TEST_FILE_NAME_RE.search(path.name) is not None


def iter_deploy_source_files(app_dir: Path):
    """部署面源码文件（排除测试文件：请求路径前缀等断言只针对部署面）。

    与 assert_smart_query_ui.py / assert_ops_dashboard_ui.py 同口径：测试文件中的
    接口路径字面量属「契约断言的期望值」，不是部署面代码，不受技术路径禁令约束。
    """
    for path in iter_source_files(app_dir):
        if is_test_file(path):
            continue
        yield path


def ui_layer_files(app_dir: Path) -> list[Path]:
    """用户可见层文件：页面 + 入口 + 组件层 + index.html（K7 术语扫描范围）。"""
    files = [app_dir / "src" / "App.tsx", app_dir / "src" / "main.tsx", app_dir / "index.html"]
    components = app_dir / "src" / "components"
    if components.is_dir():
        files.extend(sorted(components.glob("*.tsx")))
    return [path for path in files if path.is_file()]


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
    """用户可见面技术术语命中清单（高信号词表 + 蛇形命名 + 直连请求形态）。"""
    found: list[str] = []
    for token in UI_BANNED_TOKENS:
        if token in code:
            found.append(f"词「{token}」")
    for match in UI_SNAKE_RE.finditer(code):
        found.append(f"蛇形命名「{match.group(0)}」")
    if "fetch(" in code:
        found.append("组件层直连请求 fetch(")
    return found


def check_fetch_prefix(code: str, rel: str) -> list[str]:
    """校验 /ext-api/ 字面量：只允许出现在请求出入口层，且路径必须以 K2 前缀起始。"""
    problems: list[str] = []
    for hit in EXT_API_LITERAL_RE.findall(code):
        if rel not in API_LAYER_RELS:
            problems.append(f"{rel} 出现技术路径「{hit}」（只允许在请求出入口层）")
        elif hit != API_PREFIX and not hit.startswith(API_PREFIX + "/"):
            problems.append(f"请求路径「{hit}」必须以 {API_PREFIX} 为前缀（K2 契约）")
    return problems


def find_raw_role_renders(code: str) -> list[str]:
    """「{row.role}」裸键直接渲染命中清单（花括号内空白变体同判；
    {roleLabelOf(row.role)} 等映射函数调用形态不误报，{row.roleLabel} 等其他
    字段名不误报）。"""
    return [match.group(0) for match in RAW_ROLE_RENDER_RE.finditer(code)]


def check_role_column_guard(code: str) -> list[str]:
    """导入预检角色列守卫全量问题清单：裸键渲染 + 缺「未知角色」兜底标记。"""
    problems = find_raw_role_renders(code)
    if ROLE_FALLBACK_MARK not in code:
        problems.append("缺少「未知角色」兜底标记（映射缺失不得降级为裸键渲染）")
    return problems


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
        fails.check((root / rel).is_file(), "MEM-A01-FILE-MISSING", f"必须存在：{rel}")

    # ------------------------------------------------------------------
    fails.section("B. 统一栈依赖与脚本（react/vite/tailwind/typescript + 测试运行器）")
    pkg_path = app_dir / "package.json"
    if pkg_path.is_file():
        try:
            pkg = json.loads(read_text(pkg_path))
        except json.JSONDecodeError as exc:
            pkg = None
            fails.check(False, "MEM-B02-PKG-JSON-INVALID", f"package.json 解析失败：{exc}")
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
                    "MEM-B02-DEP-MISSING",
                    f"package.json 必须声明依赖 {dep}",
                )
            for dep_name in merged:
                lowered = dep_name.lower()
                if lowered in BANNED_DEP_NAMES:
                    fails.check(False, "MEM-B02-DEP-BANNED", f"package.json 不得声明违禁依赖 {dep_name}")
            scripts_block = pkg.get("scripts")
            for script in REQUIRED_SCRIPTS:
                fails.check(
                    isinstance(scripts_block, dict) and script in scripts_block,
                    "MEM-B02-SCRIPT-MISSING",
                    f"package.json 必须声明脚本 {script}",
                )
    else:
        fails.check(False, "MEM-B02-PKG-MISSING", f"{APP_REL}/package.json 不存在")

    # ------------------------------------------------------------------
    fails.section("C. 共享令牌 import（相对路径 ../../jty-tokens.css）")
    index_css = app_dir / "src" / "index.css"
    if index_css.is_file():
        code = strip_comments(read_text(index_css), ".css")
        fails.check(
            IMPORT_SHARED_RE.search(code) is not None,
            "MEM-C03-SHARED-TOKEN-IMPORT",
            "src/index.css 必须以 @import \"../../jty-tokens.css\" 引入共享令牌（K1）",
        )
    else:
        fails.check(False, "MEM-C03-INDEX-CSS-MISSING", "src/index.css 不存在")

    # ------------------------------------------------------------------
    fails.section("D. --jty-* 名 ⊆ K1 规范 12 名（本应用源码内出现的全部变量名）")
    if tokens_css.is_file():
        fails.check(True, "MEM-D04-TARGET-FILE", "apps/jty-tokens.css 存在（import 目标）")
    else:
        fails.check(False, "MEM-A01-FILE-MISSING", "apps/jty-tokens.css 不存在（import 目标缺失）")
    bad_names: set[str] = set()
    for path in iter_source_files(app_dir):
        bad_names |= find_bad_jty_names(code_of(path))
    fails.check(
        not bad_names,
        "MEM-D04-JTY-NAME",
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
        "MEM-E05-OFF-PALETTE-COLOR",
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
        "MEM-F06-FORBIDDEN-STYLE",
        f"严禁渐变花哨卡片与霓虹风，命中：{style_hits}",
    )

    # ------------------------------------------------------------------
    fails.section("G. src 词级禁词（Recoil/Zustand/请求封装库/图表库零出现）")
    src_text = "\n".join(read_text(p) for p in iter_source_files(app_dir))
    for word in SRC_BANNED_WORDS:
        fails.check(
            word not in src_text.lower(),
            "MEM-G07-SRC-BANNED-WORD",
            f"应用源码内不得出现 `{word}`（红线 4：原生请求 + 统一栈；无图表不引图表库）",
        )

    # ------------------------------------------------------------------
    fails.section("H. 请求路径前缀（K2：/ext-api/v1/admin/members，且只允许在出入口层）")
    api_hits = 0
    fetch_problems: list[str] = []
    for path in iter_deploy_source_files(app_dir):
        rel = path.relative_to(root).as_posix()
        hits = check_fetch_prefix(code_of(path), rel)
        if rel in API_LAYER_RELS:
            api_hits += len(EXT_API_LITERAL_RE.findall(code_of(path)))
        fetch_problems.extend(hits)
    fails.check(
        api_hits > 0,
        "MEM-H08-FETCH-BASE-MISSING",
        f"请求出入口层必须包含前缀 {API_PREFIX}",
    )
    fails.check(
        not fetch_problems,
        "MEM-H08-FETCH-PREFIX",
        f"请求路径违规：{fetch_problems}",
    )

    # ------------------------------------------------------------------
    fails.section("I. index.html 语言与标题")
    index_html = app_dir / "index.html"
    if index_html.is_file():
        html_text = read_text(index_html)
        fails.check(
            'lang="zh-CN"' in html_text,
            "MEM-I09-HTML-LANG",
            'index.html 必须 lang="zh-CN"',
        )
        # P2-5（ui-spec §7）：标题双条件 = 平台全称 AND 页面名，且限定在 <title> 标签内
        title_match = re.search(r"<title>([^<]*)</title>", html_text)
        title_text = title_match.group(1) if title_match else ""
        fails.check(
            "四川省交通勘察设计研究院 · 智汇交通 AI 平台" in title_text
            and "成员管理" in title_text,
            "MEM-I09-HTML-TITLE",
            "index.html 标题必须为「四川省交通勘察设计研究院 · 智汇交通 AI 平台 · 成员管理」格式（含平台全称与页面名）",
        )
    else:
        fails.check(False, "MEM-A01-FILE-MISSING", "index.html 不存在")

    # ------------------------------------------------------------------
    fails.section("J. 用户可见面零技术术语（ui-spec §6-8）")
    term_hits: list[str] = []
    for path in ui_layer_files(app_dir):
        rel = path.relative_to(root).as_posix()
        for hit in find_ui_term_hits(code_of(path)):
            term_hits.append(f"{rel} {hit}")
    fails.check(
        not term_hits,
        "MEM-J10-UI-TERM",
        f"用户可见面不得出现技术术语/原始字段名/技术路径：{term_hits}",
    )

    # ------------------------------------------------------------------
    fails.section("K. 字号下限（ui-spec §6-9：≥13px，禁 12px 档 text-xs）")
    font_hits: list[str] = []
    for path in iter_source_files(app_dir):
        for hit in find_font_violations(code_of(path)):
            font_hits.append(f"{path.relative_to(root).as_posix()} 含「{hit}」")
    fails.check(
        not font_hits,
        "MEM-K11-FONT-SIZE",
        f"字号低于 13px 或使用 text-xs：{font_hits}",
    )

    # ------------------------------------------------------------------
    fails.section("L. 构建产物零入库（node_modules / dist / lockfile）")
    fs_banned = find_banned_artifacts_fs(app_dir)
    fails.check(
        not fs_banned,
        "MEM-L12-FS-BANNED-ARTIFACT",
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
            fails.check(False, "MEM-L12-GIT-COMMAND", f"git ls-files 执行失败：{proc.stderr.strip()}")
        else:
            tracked = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
            bad_tracked = [
                line
                for line in tracked
                if any(seg in line for seg in BANNED_TRACKED_SEGMENTS) or "/dist/" in f"/{line}"
            ]
            fails.check(
                not bad_tracked,
                "MEM-L12-GIT-TRACKED-ARTIFACT",
                f"git 已跟踪禁入文件（不得入库）：{bad_tracked}",
            )

    # ------------------------------------------------------------------
    fails.section("M. vite base = /apps/member-admin/（K3）")
    vite_conf = app_dir / "vite.config.ts"
    if vite_conf.is_file():
        code = strip_comments(read_text(vite_conf), ".ts")
        fails.check(
            VITE_BASE_RE.search(code) is not None,
            "MEM-M13-VITE-BASE",
            "vite.config.ts 必须 base: '/apps/member-admin/'（K3/Nginx 同域挂载）",
        )
    else:
        fails.check(False, "MEM-A01-FILE-MISSING", "vite.config.ts 不存在")

    # ------------------------------------------------------------------
    fails.section("N. 中文界面（页面主体为成员管理中文文案）")
    app_tsx = app_dir / "src" / "App.tsx"
    if app_tsx.is_file():
        app_code = read_text(app_tsx)
        fails.check(
            "成员" in app_code,
            "MEM-N14-CHINESE-UI",
            "src/App.tsx 必须包含中文界面词「成员」",
        )
    else:
        fails.check(False, "MEM-A01-FILE-MISSING", "src/App.tsx 不存在")

    # ------------------------------------------------------------------
    fails.section("O. 导入预检角色列零裸键（ui-spec §6-8/§6-10，评审 P1-3 = J17①）")
    wizard_tsx = app_dir / "src" / "components" / "ImportWizardModal.tsx"
    if wizard_tsx.is_file():
        wizard_code = code_of(wizard_tsx)
        problems = check_role_column_guard(wizard_code)
        fails.check(
            not problems,
            "MEM-O15-ROLE-COLUMN-GUARD",
            f"ImportWizardModal.tsx 角色列必须以中文 label 渲染且含「未知角色」兜底：{problems}",
        )
    else:
        fails.check(False, "MEM-A01-FILE-MISSING", "ImportWizardModal.tsx 不存在（角色列守卫无目标）")

    # ------------------------------------------------------------------
    fails.section("P. 鉴权两类区分、邮箱可空归一、下载模板端点（F1/F2/F3）")
    api_ts = app_dir / "src" / "lib" / "api.ts"
    if api_ts.is_file():
        api_code = code_of(api_ts)
        # F3：401（未登录）与 403（无权限）必须区分为两类鉴权错误
        fails.check(
            AUTH_401_OK_RE.search(api_code) is not None,
            "MEM-P16-AUTH-401-UNAUTHENTICATED",
            "api.ts 必须把 401 映射为 'unauthenticated'（登录已失效）",
        )
        fails.check(
            AUTH_403_OK_RE.search(api_code) is not None,
            "MEM-P16-AUTH-403-DENIED",
            "api.ts 必须把 403 映射为 'denied'（无权访问）",
        )
        fails.check(
            AUTH_401_WRONG_RE.search(api_code) is None,
            "MEM-P16-AUTH-401-NOT-DENIED",
            "api.ts 的 401 分支不得映射为 'denied'（登录过期不得被引导去联系管理员开通）",
        )
        fails.check(
            AUTH_403_WRONG_RE.search(api_code) is None,
            "MEM-P16-AUTH-403-NOT-UNAUTHENTICATED",
            "api.ts 的 403 分支不得映射为 'unauthenticated'",
        )
        # F1：后端成员记录邮箱可为空，映射边界必须归一为空串
        fails.check(
            NULLABLE_EMAIL_RE.search(api_code) is not None,
            "MEM-P17-EMAIL-NULLABLE-WIRE",
            "api.ts 的线格式 email 字段必须声明为可空（string | null）",
        )
        fails.check(
            EMAIL_NORMALIZE_RE.search(api_code) is not None,
            "MEM-P17-EMAIL-NULL-NORMALIZE",
            "api.ts 的 mapMemberItem 必须把 null 邮箱归一为空串（组件层类型保持非空）",
        )
        # F2：下载导入模板的端点必须逐字等于后端真实路由
        fails.check(
            IMPORT_TEMPLATE_PATH in api_code,
            "MEM-P18-IMPORT-TEMPLATE-PATH",
            f"api.ts 下载模板端点必须含 {IMPORT_TEMPLATE_PATH}（后端 @router.get(\"/members/import-template\")）",
        )
        fails.check(
            IMPORT_TEMPLATE_PATH_WRONG_RE.search(api_code) is None,
            "MEM-P18-IMPORT-TEMPLATE-PATH-WRONG",
            "api.ts 不得使用 ${BASE}/import-template（漏一段 /members，必然 404）",
        )
    else:
        fails.check(False, "MEM-A01-FILE-MISSING", "src/lib/api.ts 不存在")

    # F3：鉴权提示页两套固定中文文案（401 / 403 互不相同）
    auth_notice = root / AUTH_NOTICE_REL
    if auth_notice.is_file():
        notice_code = read_text(auth_notice)
        for text in (AUTH_401_TITLE, AUTH_401_DESCRIPTION, AUTH_403_TITLE, AUTH_403_DESCRIPTION):
            fails.check(
                text in notice_code,
                "MEM-P19-AUTH-NOTICE-TEXT",
                f"{AUTH_NOTICE_REL} 必须含鉴权固定中文文案「{text}」",
            )
        fails.check(
            AUTH_401_DESCRIPTION != AUTH_403_DESCRIPTION,
            "MEM-P19-AUTH-NOTICE-DISTINCT",
            "401 与 403 的提示文案必须不同",
        )
    else:
        fails.check(False, "MEM-A01-FILE-MISSING", f"{AUTH_NOTICE_REL} 不存在")

    return fails.items


# ---------------------------------------------------------------------------
# 金丝雀（非空转对照）：临时目录违规合成样本，断言必须失败
# ---------------------------------------------------------------------------
CANARY_SKELETON: dict[str, str] = {
    # ---- 共享令牌目标文件（存在性即可；C 分区看应用侧 import 行）----
    "apps/jty-tokens.css": ":root {\n  --jty-primary:#155EEF;\n}\n",
    # ---- 统一栈：违禁依赖 + 缺必需依赖与脚本（B02）----
    "apps/member-admin-ui/package.json": json.dumps(
        {
            "name": "member-admin-ui-canary",
            "private": True,
            "scripts": {"dev": "vite", "build": "vite build", "typecheck": "tsc --noEmit"},
            "dependencies": {"react": "^18.3.1", "axios": "^1.7.0"},
            "devDependencies": {"typescript": "^5.6.3", "vite": "^5.4.11"},
        },
        ensure_ascii=False,
        indent=2,
    ),
    # ---- vite base 错误（M13）----
    "apps/member-admin-ui/vite.config.ts": "export default { base: '/wrong-base/' };\n",
    "apps/member-admin-ui/vitest.config.ts": (
        "import { defineConfig } from 'vitest/config';\n"
        "export default defineConfig({ test: {} });\n"
    ),
    "apps/member-admin-ui/tsconfig.json": '{ "compilerOptions": { "strict": true } }\n',
    "apps/member-admin-ui/tailwind.config.ts": "export default { content: [], theme: {} };\n",
    "apps/member-admin-ui/postcss.config.js": "export default { plugins: {} };\n",
    # ---- 英文语言 + 标题缺中文 + 可见文本技术术语与路径（I09 / J10 / H08）----
    "apps/member-admin-ui/index.html": (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head><title>member admin console</title></head>\n"
        '<body><div id="root"></div>\n'
        "<p>调用接口查询结果集 /ext-api/v1/admin/members</p>\n"
        '<script type="module" src="/src/main.tsx"></script>\n'
        "</body>\n</html>\n"
    ),
    "apps/member-admin-ui/src/main.tsx": "import App from './App';\n",
    # ---- 页面：蛇形命名 + 截断 + text-xs + shadow（J10 / K11 / F06 / N14）----
    "apps/member-admin-ui/src/App.tsx": (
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
    "apps/member-admin-ui/src/index.css": (
        "@tailwind base;\n"
        ".panel {\n"
        "  background: linear-gradient(90deg, #FF6B00, #FFFFFF);\n"
        "  color: var(--jty-topbar);\n"
        "  font-size: 12px;\n"
        "}\n"
    ),
    # ---- 请求出入口：前缀不符（H08）----
    "apps/member-admin-ui/src/lib/api.ts": (
        "const client = { get: (path: string) => fetch(`/ext-api/v1/other/list${path}`) };\n"
        "export default client;\n"
    ),
    "apps/member-admin-ui/src/lib/format.ts": "export const one = 1;\n",
    "apps/member-admin-ui/src/lib/deptTree.ts": "export const two = 2;\n",
    "apps/member-admin-ui/src/lib/api.test.ts": "export {};\n",
    "apps/member-admin-ui/src/lib/format.test.ts": "export {};\n",
    "apps/member-admin-ui/src/lib/deptTree.test.ts": "export {};\n",
    # ---- 组件：图表库词 + 蛇形命名 + 直连请求 + 技术词 + 小字号（G07/J10/K11）----
    "apps/member-admin-ui/src/components/Row.tsx": (
        "import axiosClient from 'axios';\n"
        "\n"
        "export default function Row() {\n"
        "  const row_id: number = 1;\n"
        "  fetch('/api/v2/list');\n"
        "  return <div fontSize=\"12px\">调用接口失败</div>;\n"
        "}\n"
    ),
    "apps/member-admin-ui/src/components/TopBar.tsx": "export const bar = 1;\n",
    "apps/member-admin-ui/src/components/DeptTree.tsx": "export const tree = 1;\n",
    "apps/member-admin-ui/src/components/MemberToolbar.tsx": "export const toolbar = 1;\n",
    "apps/member-admin-ui/src/components/MemberTable.tsx": "export const table = 1;\n",
    "apps/member-admin-ui/src/components/PaginationBar.tsx": "export const pager = 1;\n",
    "apps/member-admin-ui/src/components/BaseModal.tsx": "export const modal = 1;\n",
    "apps/member-admin-ui/src/components/NoticeBanner.tsx": "export const notice = 1;\n",
    "apps/member-admin-ui/src/components/MemberFormModal.tsx": "export const form = 1;\n",
    "apps/member-admin-ui/src/components/PasswordModal.tsx": "export const password = 1;\n",
    "apps/member-admin-ui/src/components/ConfirmDialog.tsx": "export const confirm = 1;\n",
    # ---- 导入预检角色列裸键渲染 + 缺「未知角色」兜底（O15）----
    "apps/member-admin-ui/src/components/ImportWizardModal.tsx": (
        "export const wizard = 1;\n"
        "export const BadCell = () => <td>{ row.role }</td>;\n"
    ),
    "apps/member-admin-ui/src/components/ImportWizardModal.test.tsx": "export {};\n",
    # ---- 鉴权提示页与新增单测（无 401/403 两类文案 → 触发 MEM-P19）----
    "apps/member-admin-ui/src/components/AuthNotice.tsx": "export const notice = 1;\n",
    "apps/member-admin-ui/src/components/__tests__/AuthNotice.test.tsx": "export {};\n",
    "apps/member-admin-ui/src/components/__tests__/MemberTable.test.tsx": "export {};\n",
    "apps/member-admin-ui/src/vite-env.d.ts": '/// <reference types="vite/client" />\n',
    "apps/member-admin-ui/public/favicon.svg": (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 8 8"></svg>\n'
    ),
    # ---- 构建产物（L12 文件系统层）----
    "apps/member-admin-ui/pnpm-lock.yaml": "lockfileVersion: '9.0'\n",
    "apps/member-admin-ui/node_modules/.placeholder": "synthetic\n",
    "apps/member-admin-ui/dist/.placeholder": "synthetic\n",
    "scripts/assert_member_admin_ui.py": "# synthetic stub\n",
}

#: canary 必须命中的分区指纹前缀（非空转的覆盖面下限）
CANARY_EXPECTED_FINGERPRINTS: tuple[str, ...] = (
    "MEM-B02",  # 违禁依赖 axios + 缺必需依赖/脚本
    "MEM-C03",  # 缺共享令牌 import
    "MEM-D04",  # 旧令牌名 --jty-topbar 越界
    "MEM-E05",  # 色板外杂色 #FF6B00
    "MEM-F06",  # linear-gradient / shadow-
    "MEM-G07",  # 源码出现 axios 与图表库词
    "MEM-H08",  # 请求前缀不符 + 出入口层外出现技术路径
    "MEM-I09",  # lang=en + 标题缺「成员管理」
    "MEM-J10",  # 用户可见面技术术语 / 蛇形命名 / 直连请求
    "MEM-K11",  # text-xs / 12px 字号
    "MEM-L12",  # node_modules / dist / lockfile 落盘
    "MEM-M13",  # vite base 错误
    "MEM-N14",  # 页面缺中文界面词
    "MEM-O15",  # 导入预检角色列裸键渲染 + 缺「未知角色」兜底
    "MEM-P16",  # 401/403 两类鉴权区分
    "MEM-P17",  # 邮箱可空归一
    "MEM-P18",  # 下载模板端点路径
    "MEM-P19",  # 鉴权固定中文提示两套文案
)

#: P2-5 标题双条件探针样本（仅写入临时 canary 骨架的 index.html，绝不触碰真实文件）。
#: 既有负向样例（上方骨架 index.html 的 "member admin console"）保持不变、必须仍被检出；
#: 下方负向样例覆盖「含页面名但缺平台全称」这一新违规形态（单条件时代会漏报）。
CANARY_TITLE_NEGATIVE_HTML: str = (
    "<!doctype html>\n"
    '<html lang="zh-CN">\n'
    "<head><title>平台 · 成员管理</title></head>\n"
    '<body><div id="root"></div>\n'
    "<p>调用接口查询结果集 /ext-api/v1/admin/members</p>\n"
    '<script type="module" src="/src/main.tsx"></script>\n'
    "</body>\n</html>\n"
)
#: 正向对照 = P2-5 新格式全称标题 → MEM-I09-HTML-TITLE 必须放行（不误报）。
CANARY_TITLE_POSITIVE_HTML: str = (
    "<!doctype html>\n"
    '<html lang="zh-CN">\n'
    "<head><title>四川省交通勘察设计研究院 · 智汇交通 AI 平台 · 成员管理</title></head>\n"
    '<body><div id="root"></div>\n'
    "<p>调用接口查询结果集 /ext-api/v1/admin/members</p>\n"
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

    退出码：1 = 断言有效（违规样本被检出，C2 期望的非 0）；
           0 = 断言空转（违规未被检出，属脚本缺陷，验收按失败处理）。
    """
    print("=== CANARY 模式：临时目录违规合成样本，断言必须失败（非空转对照） ===")
    with tempfile.TemporaryDirectory(prefix="memberui-canary-") as tmp:
        canary_root = build_canary_root(Path(tmp))
        failures = collect_failures(canary_root, git_checks=False)
        fingerprints = {item.split("]", 1)[0].lstrip("[") for item in failures}

        # ---- P2-5 标题双条件双向探针：覆写临时骨架 index.html 后复跑同一套断言 ----
        # 负向（含页面名「成员管理」缺平台全称）必须检出 MEM-I09-HTML-TITLE（不漏报）；
        # 正向（新格式全称标题）必须放行（不误报）。任一 MISS = 断言空转，按脚本缺陷处理。
        index_probe = canary_root / "apps" / "member-admin-ui" / "index.html"
        title_code = "MEM-I09-HTML-TITLE"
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
        # 负向：__tests__/notes.ts（非测试命名）含接口路径字面量 → H 分区必须新增检出
        # （不漏报；修复前该形态因目录豁免漏检）。正向：notes.test.ts（测试命名）同字面量
        # → 不得产生新增失败项（纯文件名豁免语义保持，不误伤真测试文件）。
        # 骨架本身已含 H08 命中，故以「写入前后失败项差集」为判据，避免既有命中掩盖探针。
        probe_tests_dir = canary_root / "apps" / "member-admin-ui" / "src" / "components" / "__tests__"
        probe_code = "const probe = '/ext-api/v1/admin/members/import-template';\n"
        probe_before = set(collect_failures(canary_root, git_checks=False))
        (probe_tests_dir / "notes.ts").write_text(probe_code, encoding="utf-8")
        probe_after_neg = set(collect_failures(canary_root, git_checks=False))
        neg_new = {item for item in probe_after_neg - probe_before if "notes.ts" in item}
        neg_hit = bool(neg_new)
        print(f"  [{'HIT' if neg_hit else 'MISS'}] MEM-H08-FETCH-PREFIX（P2-1 负向：__tests__/notes.ts 含接口路径 → 必须检出）")
        probe_ok = probe_ok and neg_hit
        (probe_tests_dir / "notes.test.ts").write_text(probe_code, encoding="utf-8")
        probe_after_pos = set(collect_failures(canary_root, git_checks=False))
        pos_new = probe_after_pos - probe_after_neg
        pos_pass = not pos_new
        print(f"  [{'HIT' if pos_pass else 'MISS'}] MEM-H08-FETCH-PREFIX（P2-1 正向：notes.test.ts 测试命名 → 必须放行）")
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
            print("\nRESULT: CANARY DETECTED（违规样本被断言正确检出 → 本模式按 C2 语义退出非 0）")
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
