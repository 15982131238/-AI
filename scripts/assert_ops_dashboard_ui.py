#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
assert_ops_dashboard_ui.py —— 分支 D（branch-1c-opsui）审计看板前端静态验收断言脚本

依据：
  - CLAUDE.md 第 2 节红线 4（双前端铁律：apps/* 统一 React+TS+Vite+Tailwind+ECharts，
    严禁引入 Recoil/Zustand/请求封装混用）、红线 6（只读视图）、红线 7（仓库安全）；
  - CLAUDE.md 第 3 节 UI 硬规则（色板锁定 / 严禁渐变花哨卡片与色板外杂色）；
  - docs/ui-spec.md 第 1 节色板、第 4 节 B 布局、第 6 节硬验收清单；
  - 00_plan.md §3-K3（GET /ext-api/v1/audit/views/{view_name} → {columns, rows, truncated}）
    与 §3-K7（jty-tokens.css 十个 CSS 变量名与色值逐字锁定）。

断言分区（指纹前缀）：
  A 结构必须文件      B K7 十变量恰一次    C 两应用 import 共享令牌
  D 依赖白名单        E src 词级禁词       F K3 路径/视图名/响应字段
  G 渐变阴影 fixed 禁词 H 色板白名单       I vite base
  J 禁入文件          K TS 裸 any          L 中文界面

用法：
  python scripts/assert_ops_dashboard_ui.py            # 正常模式：全部断言通过 → exit 0
  python scripts/assert_ops_dashboard_ui.py --canary   # 金丝雀模式：在临时目录构建违规样本
                                                       # 骨架并断言必须失败（非空转对照）→
                                                       # 检出违规 exit 1；若未检出（断言空转）
                                                       # 则 exit 0 并打印 CANARY-INEFFECTIVE。

退出码语义（与派单 D1/D2 对齐）：
  D1：正常模式 exit 0 = PASS；exit 1 = 存在断言失败。
  D2：--canary 期望 exit 非 0（= 断言在违规样本上确实失败，非空转）。

注意：本脚本只读仓库文件；canary 模式仅在系统临时目录写合成样本，绝不改动真实文件。
规则正则已先在合成样例冒烟验证（_branch_products/smoke/，不跨注释命中、不误报）。
"""

from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

# ---------------------------------------------------------------------------
# K7 契约：共享令牌十变量（变量名, 色值）逐字锁定
# ---------------------------------------------------------------------------
K7_TOKENS: tuple[tuple[str, str], ...] = (
    ("--jty-primary", "#155EEF"),
    ("--jty-primary-hover", "#0E49C6"),
    ("--jty-topbar", "#0D3B8E"),
    ("--jty-canvas", "#FFFFFF"),
    ("--jty-bg-ice", "#F4F7FC"),
    ("--jty-border", "#E2E8F0"),
    ("--jty-text-main", "#0F172A"),
    ("--jty-text-sub", "#475569"),
    ("--jty-danger", "#D93025"),
    ("--jty-sync-green", "#1E8E3E"),
)

PALETTE_ALLOWED = {value for _, value in K7_TOKENS}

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
    "apps/ops-dashboard-ui/src/components/OpsTopBar.tsx",
    "apps/ops-dashboard-ui/src/components/DailyChatMetricsCards.tsx",
    "apps/ops-dashboard-ui/src/components/DeptTokenChart.tsx",
    "apps/ops-dashboard-ui/src/components/KbAssetSummaryCard.tsx",
    "apps/ops-dashboard-ui/src/components/AuditEventsTable.tsx",
    "apps/jty-kb-drawer/src/index.css",
    "apps/jty-kb-drawer/src/theme/tokens.ts",
)

# 统一栈必需依赖（dependencies ∪ devDependencies）
REQUIRED_DEPS: tuple[str, ...] = ("react", "react-dom", "typescript", "vite", "tailwindcss", "echarts")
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

# K7 变量「定义行」（行首锚定；先剔注释再匹配）
TOKEN_DEF_RE_TEMPLATE = r"^[ \t]*{name}[ \t]*:[ \t]*{value}[ \t]*;[ \t]*$"

# HEX 色值（3/6/8 位）
HEX_RE = re.compile(r"#[0-9A-Fa-f]{8}\b|#[0-9A-Fa-f]{6}\b|#[0-9A-Fa-f]{3}\b")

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


def token_def_count(text: str, name: str, value: str) -> int:
    pattern = re.compile(
        TOKEN_DEF_RE_TEMPLATE.format(name=re.escape(name), value=re.escape(value)),
        re.M,
    )
    return len(pattern.findall(text))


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
    ops_dir = root / "apps" / "ops-dashboard-ui"
    kb_dir = root / "apps" / "jty-kb-drawer"
    tokens_css = root / "apps" / "jty-tokens.css"
    fails = Failures()

    print(f"repo_root = {root}")

    # ------------------------------------------------------------------
    fails.section("A. 目录结构与必须文件")
    for rel in REQUIRED_FILES:
        fails.check((root / rel).is_file(), "OPS-A01-FILE-MISSING", f"必须存在：{rel}")

    # ------------------------------------------------------------------
    fails.section("B. K7 共享令牌：十变量名与色值逐字存在（恰一次定义）")
    if tokens_css.is_file():
        tokens_code = strip_comments(read_text(tokens_css), ".css")
        for name, value in K7_TOKENS:
            count = token_def_count(tokens_code, name, value)
            fails.check(
                count == 1,
                "OPS-B02-K7-TOKEN-DEF",
                f"apps/jty-tokens.css 中 {name}:{value} 应恰定义一次，实际 {count} 次",
            )
    else:
        fails.check(False, "OPS-B02-K7-FILE-MISSING", "apps/jty-tokens.css 不存在")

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
    fails.section("D. package.json 依赖白名单（统一栈必需 + 违禁依赖禁入）")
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
            for script in ("dev", "build", "typecheck"):
                scripts_block = pkg.get("scripts")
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
    fails.section("H. 色板白名单（全 hex ∈ K7 十色，且十色全部被使用）")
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
        f"K7 十色应全部被使用，缺失：{missing_palette}",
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
        f"工作区不得存在禁入构建产物/lockfile（若为 D6 构建尝试产生，请清理后复跑）：{fs_banned}",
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
        fails.check(
            "运营审计看板" in html_text,
            "OPS-L12-HTML-TITLE",
            "index.html 标题必须含「运营审计看板」（中文界面）",
        )

    return fails.items


# ---------------------------------------------------------------------------
# 金丝雀（非空转对照）：临时目录违规样本骨架，断言必须失败
# ---------------------------------------------------------------------------
CANARY_SKELETON: dict[str, str] = {
    # ---- 共享令牌：缺 --jty-sync-green 定义 + 注入色板外杂色（B02 / H08）----
    "apps/jty-tokens.css": (
        "/* 合成违规样本：缺 sync-green 定义 + 杂色 */\n"
        ":root {\n"
        "  --jty-primary:#155EEF;\n"
        "  --jty-primary-hover:#0E49C6;\n"
        "  --jty-topbar:#0D3B8E;\n"
        "  --jty-canvas:#FFFFFF;\n"
        "  --jty-bg-ice:#F4F7FC;\n"
        "  --jty-border:#E2E8F0;\n"
        "  --jty-text-main:#0F172A;\n"
        "  --jty-text-sub:#475569;\n"
        "  --jty-danger:#D93025;\n"
        "  --jty-accent-wrong:#FF6B00;\n"
        "}\n"
    ),
    # ---- 依赖：违禁 axios + 缺 echarts/tailwindcss（D04）----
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
    # ---- 无共享令牌 import + 渐变/固定定位（C03 / G07）----
    "apps/ops-dashboard-ui/src/index.css": (
        "@tailwind base;\n"
        ".x { background: linear-gradient(90deg, #FFFFFF, #F4F7FC); position: fixed; }\n"
    ),
    # ---- 英文界面 + 裸 any（L12 / K11）----
    "apps/ops-dashboard-ui/src/App.tsx": (
        "export default function App() {\n"
        "  const flag: any = 1;\n"
        "  return <div>ops dashboard</div>;\n"
        "}\n"
    ),
    # ---- 违禁 import + 缺 K3 路径与视图名（E05 / F06）----
    "apps/ops-dashboard-ui/src/lib/api.ts": (
        "import axiosClient from 'axios';\n"
        "export const client = axiosClient.create({ baseURL: '/api/' });\n"
    ),
    # ---- types.ts 无 K3 响应字段（F06）----
    "apps/ops-dashboard-ui/src/lib/types.ts": "export interface Wrong { foo: number }\n",
    "apps/ops-dashboard-ui/src/lib/view.ts": "export const one = 1;\n",
    "apps/ops-dashboard-ui/src/lib/csv.ts": "export const two = 2;\n",
    # ---- ops tokens.ts：十色齐全（保证 H08-UNUSED 不因它失败，杂色仅来自共享令牌）----
    "apps/ops-dashboard-ui/src/theme/tokens.ts": (
        "export const tokens = { colors: {\n"
        "  primary: '#155EEF', primaryHover: '#0E49C6', navDeep: '#0D3B8E',\n"
        "  bgCanvas: '#FFFFFF', bgSubtle: '#F4F7FC', border: '#E2E8F0',\n"
        "  textMain: '#0F172A', textMuted: '#475569', danger: '#D93025', success: '#1E8E3E',\n"
        "} };\n"
    ),
    "apps/ops-dashboard-ui/src/components/OpsTopBar.tsx": "export const a = 1;\n",
    "apps/ops-dashboard-ui/src/components/DailyChatMetricsCards.tsx": "export const b = 1;\n",
    "apps/ops-dashboard-ui/src/components/DeptTokenChart.tsx": "export const c = 1;\n",
    "apps/ops-dashboard-ui/src/components/KbAssetSummaryCard.tsx": "export const d = 1;\n",
    "apps/ops-dashboard-ui/src/components/AuditEventsTable.tsx": "export const e = 1;\n",
    # ---- 禁入文件：lockfile 落盘（J10 文件系统层）----
    "apps/ops-dashboard-ui/pnpm-lock.yaml": "lockfileVersion: '9.0'\n",
    # ---- kb-drawer：无共享令牌 import（C03 第二处）----
    "apps/jty-kb-drawer/src/index.css": "@tailwind base;\n.jty-card { background: #FFFFFF; }\n",
    "apps/jty-kb-drawer/src/theme/tokens.ts": (
        "export const tokens = { colors: {\n"
        "  primary: '#155EEF', primaryHover: '#0E49C6', navDeep: '#0D3B8E',\n"
        "  bgCanvas: '#FFFFFF', bgSubtle: '#F4F7FC', border: '#E2E8F0',\n"
        "  textMain: '#0F172A', textMuted: '#475569', danger: '#D93025', success: '#1E8E3E',\n"
        "} };\n"
    ),
}

#: canary 必须命中的最小分区指纹集合（非空转的覆盖面下限）
CANARY_EXPECTED_FINGERPRINTS: tuple[str, ...] = (
    "OPS-B02",  # 缺 K7 令牌定义
    "OPS-C03",  # 两应用缺共享令牌 import
    "OPS-D04",  # 违禁依赖 axios + 缺必需依赖
    "OPS-E05",  # src 出现 axios import
    "OPS-F06",  # 缺 K3 路径/视图名/响应字段
    "OPS-G07",  # linear-gradient / position:fixed
    "OPS-H08",  # 色板外杂色 #FF6B00
    "OPS-I09",  # vite base 错误
    "OPS-J10",  # lockfile 落盘
    "OPS-K11",  # 裸 any
    "OPS-L12",  # 中文界面缺失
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

    退出码：1 = 断言有效（在违规样本上失败，D2 期望的非 0）；
           0 = 断言空转（违规未被检出，属断言缺陷，需修复断言脚本）。
    """
    print("=== CANARY 模式：临时目录违规样本，断言必须失败（非空转对照） ===")
    with tempfile.TemporaryDirectory(prefix="opsui-canary-") as tmp:
        canary_root = build_canary_root(Path(tmp))
        failures = collect_failures(canary_root, git_checks=False)
        fingerprints = {item.split("]", 1)[0].lstrip("[") for item in failures}
        covered = [prefix for prefix in CANARY_EXPECTED_FINGERPRINTS
                   if any(fp.startswith(prefix) for fp in fingerprints)]
        print(f"\n--- canary 检出失败 {len(failures)} 项，覆盖分区 {len(covered)}/{len(CANARY_EXPECTED_FINGERPRINTS)} ---")
        for prefix in CANARY_EXPECTED_FINGERPRINTS:
            hit = any(fp.startswith(prefix) for fp in fingerprints)
            print(f"  [{'HIT' if hit else 'MISS'}] {prefix}")
        if failures:
            print("\nRESULT: CANARY DETECTED（违规样本被断言正确检出 → 本模式按 D2 语义退出非 0）")
            return 1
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
