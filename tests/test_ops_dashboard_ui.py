# -*- coding: utf-8 -*-
"""
test_ops_dashboard_ui.py —— 运营审计看板前端（apps/ops-dashboard-ui）静态断言脚本的单测。

批次沿革：Phase 1C 分支 D 建立；Phase 1D 分支 A 增补（K1 十二变量、零技术术语、字号下限）。
与验收命令同口径（00_plan.md §4.1 A1 / A2）：
  * A1：真实仓库 collect_failures 必须为空（守卫 ON 向；要求工作区无构建产物与 lockfile）；
  * A2：--canary 违规样本骨架 failures 必须非空，且每个断言分区逐一被检出
        （守卫 OFF 向，证明断言非恒真、非空转）；
  * 规则函数级正反例：每个禁用词、每种超小字号写法都能命中；注释里的技术词不命中
        （不跨注释）；合规写法不误报；
  * 前后端词表一致性：前端测试夹具 bannedTerms.ts 的禁用词与本脚本逐项一致，
        同一组匹配样本（bannedTermSamples.json）在两侧得到相同结果。

测试纪律：
  * 被测模块以 importlib.util.spec_from_file_location 唯一模块名加载，
    不向 pytest 进程注入任何通用顶层名；
  * 本文件不插入任何全局状态（无 sys.path / 环境变量 / cwd 持久改动），
    teardown 无需撤销任何东西；subprocess 与 TemporaryDirectory 天然隔离；
  * 集合内断言原则：canary 检出断言按指纹前缀匹配，不写死失败总数；
    K1 令牌表为契约约束（00_plan.md §3-K1 逐字），按契约写死期望。
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "assert_ops_dashboard_ui.py"
OPS_DIR = REPO_ROOT / "apps" / "ops-dashboard-ui"
TS_TERMS_FIXTURE = OPS_DIR / "src" / "lib" / "__tests__" / "bannedTerms.ts"
TS_TERMS_SAMPLES = OPS_DIR / "src" / "lib" / "__tests__" / "bannedTermSamples.json"

#: 计划书 §2(9) 点名的最低禁用词表（逐字），脚本词表必须全部包含
DISPATCH_MINIMUM_TERMS: tuple[str, ...] = (
    "v_jty_", "truncated", "结果集", "截断", "接口", "窗口", "/ext-api/", "数据源：",
    "metadata", "event_time", "target_id", "stat_date", "dept_id", "space_id", "JSON",
)

#: K1 契约逐字（00_plan.md §3-K1）
K1_EXPECTED: tuple[tuple[str, str], ...] = (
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


def _load_script():
    """以唯一模块名加载被测断言脚本（模块体只含定义，无副作用）。"""
    spec = importlib.util.spec_from_file_location("assert_ops_dashboard_ui", SCRIPT_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - 加载器异常
        raise RuntimeError(f"无法加载被测脚本：{SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = _load_script()


def _term_set(text: str) -> set[str]:
    return {term for term, _ in MODULE.find_banned_terms(text)}


# ---------------------------------------------------------------------------
# A1 同口径：真实仓库全部分区断言必须通过（守卫 ON 向）
# ---------------------------------------------------------------------------
def test_real_repo_all_partitions_pass() -> None:
    failures = MODULE.collect_failures(REPO_ROOT, git_checks=True)
    assert failures == [], f"真实仓库存在断言失败：{failures}"


# ---------------------------------------------------------------------------
# A2 同口径：canary 违规样本必须被检出（守卫 OFF 向，非空转证明）
# ---------------------------------------------------------------------------
def _canary_failures() -> tuple[list[str], set[str]]:
    with tempfile.TemporaryDirectory(prefix="opsui-canary-test-") as tmp:
        canary_root = MODULE.build_canary_root(Path(tmp))
        failures = MODULE.collect_failures(canary_root, git_checks=False)
    fingerprints = {item.split("]", 1)[0].lstrip("[") for item in failures}
    return failures, fingerprints


def test_canary_violations_detected_not_noop() -> None:
    failures, _ = _canary_failures()
    assert failures, "canary 违规样本未被检出 = 断言空转（脚本缺陷）"


def test_canary_missing_k1_token_fingerprint() -> None:
    """派单点名违规一：缺 K1 令牌定义必须被检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("OPS-B02") for fp in fingerprints)


def test_canary_retired_name_fingerprint() -> None:
    """退役旧令牌名残留（代码与注释均算）必须被检出。"""
    failures, fingerprints = _canary_failures()
    assert any(fp.startswith("OPS-B03") for fp in fingerprints)
    assert any("--jty-canvas" in item and "OPS-B03" in item for item in failures)


def test_canary_ts_var_map_fingerprint() -> None:
    """TS 对齐副本未覆盖 12 个规范变量名必须被检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("OPS-B04") for fp in fingerprints)


def test_canary_axios_import_fingerprint() -> None:
    """派单点名违规二：axios import（词级禁词 + 违禁依赖）必须被检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("OPS-E05") for fp in fingerprints)
    assert any(fp.startswith("OPS-D04") for fp in fingerprints)


def test_canary_vitest_declaration_fingerprint() -> None:
    """缺 vitest 依赖与 test 脚本必须被检出（A4 / A7 的入口保障）。"""
    failures, _ = _canary_failures()
    messages = " ".join(item for item in failures if "OPS-D04" in item)
    assert "vitest" in messages
    assert "test" in messages


def test_canary_off_palette_color_fingerprint() -> None:
    """派单点名违规三：色板外杂色必须被检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("OPS-H08") for fp in fingerprints)


def test_canary_jargon_fingerprint() -> None:
    """零技术术语：组件与 lib 文件里的禁用词必须被检出。"""
    failures, fingerprints = _canary_failures()
    assert any(fp.startswith("OPS-M13") for fp in fingerprints)
    component = next(item for item in failures if "OPS-M13" in item and "AuditEventsTable.tsx" in item)
    # 最低词表 15 项在同一个组件样本里逐个被点名
    for term in DISPATCH_MINIMUM_TERMS:
        assert f"{term}（第" in component, f"最低词表 `{term}` 未被检出"


def test_canary_font_floor_fingerprint() -> None:
    """字号下限：text-xs、数值 fontSize、font-size、font 简写、任意值写法必须被检出。"""
    failures, fingerprints = _canary_failures()
    assert any(fp.startswith("OPS-N14") for fp in fingerprints)
    component = next(item for item in failures if "OPS-N14" in item and "AuditEventsTable.tsx" in item)
    for fragment in ("text-xs", "fontSize: 12", "font-size", "text-[11px]", "text-[0.7rem]", "font: '0.75rem"):
        assert fragment in component, f"字号违规写法 {fragment} 未被检出"


def test_canary_covers_all_expected_partitions() -> None:
    """违规骨架应覆盖全部断言分区（覆盖面下限，防止样本退化）。"""
    _, fingerprints = _canary_failures()
    for prefix in MODULE.CANARY_EXPECTED_FINGERPRINTS:
        assert any(fp.startswith(prefix) for fp in fingerprints), f"canary 未覆盖分区 {prefix}"


def test_required_file_missing_is_detected() -> None:
    """OPS-A01 非空转：删去一个必须文件后，A01 必须点名该文件。"""
    with tempfile.TemporaryDirectory(prefix="opsui-a01-test-") as tmp:
        canary_root = MODULE.build_canary_root(Path(tmp))
        target = canary_root / "apps" / "ops-dashboard-ui" / "src" / "components" / "OpsTabs.tsx"
        assert target.is_file()
        target.unlink()
        failures = MODULE.collect_failures(canary_root, git_checks=False)
    hits = [item for item in failures if item.startswith("[OPS-A01")]
    assert any("OpsTabs.tsx" in item for item in hits), hits


def test_canary_never_touches_real_repo() -> None:
    """canary 骨架只写在临时目录（严禁把 canary 逻辑指向真实文件再改回）。"""
    with tempfile.TemporaryDirectory(prefix="opsui-canary-iso-") as tmp:
        base = Path(tmp)
        canary_root = MODULE.build_canary_root(base)
        assert canary_root == base / "canary-repo"
        assert canary_root.is_dir()
        # 临时基目录之外不得有任何写入面：脚本常量骨架键全部落在 canary_root 下
        for rel in MODULE.CANARY_SKELETON:
            assert (canary_root / rel).is_file()
        # 骨架覆盖全部必须文件（A01 在 canary 中不失败属预期，其非空转由上一用例证明）
        for rel in MODULE.REQUIRED_FILES:
            assert rel in MODULE.CANARY_SKELETON, f"canary 骨架缺少必须文件样本 {rel}"


# ---------------------------------------------------------------------------
# K1 令牌契约（契约约束 → 按契约写死期望）
# ---------------------------------------------------------------------------
def test_k1_tokens_table_locked() -> None:
    """K1 契约表恰 12 对，名称与色值逐字一致；色值集合与白名单一致。"""
    assert MODULE.K1_TOKENS == K1_EXPECTED
    names = [name for name, _ in MODULE.K1_TOKENS]
    assert len(names) == 12
    assert len(set(names)) == 12
    assert MODULE.K1_TOKEN_NAMES == frozenset(names)
    assert {value for _, value in MODULE.K1_TOKENS} == MODULE.PALETTE_ALLOWED
    assert len(MODULE.PALETTE_ALLOWED) == 12


def test_k1_retired_names_disjoint_from_catalog() -> None:
    assert MODULE.K1_RETIRED_NAMES == (
        "--jty-topbar", "--jty-canvas", "--jty-bg-ice", "--jty-text-sub", "--jty-sync-green",
    )
    assert not (set(MODULE.K1_RETIRED_NAMES) & MODULE.K1_TOKEN_NAMES)


def test_token_def_count_positive_and_negative() -> None:
    text_ok = ":root {\n  --jty-primary: #155EEF;   /* 主色 */\n}\n"
    stripped = MODULE.strip_comments(text_ok, ".css")
    assert MODULE.token_def_count(stripped, "--jty-primary", "#155EEF") == 1
    assert MODULE.token_def_count(stripped, "--jty-primary", "#155EFF") == 0  # 错值 → 0（可失败）
    assert MODULE.token_def_count(stripped, "--jty-border", "#E2E8F0") == 0  # 未定义 → 0


def test_token_def_count_ignores_commented_definitions() -> None:
    """注释里的定义行不得计数（不跨注释命中）。"""
    text = ":root {\n  --jty-primary:#155EEF;\n}\n/* --jty-primary:#FF0000; 已废弃 */\n"
    stripped = MODULE.strip_comments(text, ".css")
    assert MODULE.token_def_count(stripped, "--jty-primary", "#FF0000") == 0
    assert MODULE.token_def_count(stripped, "--jty-primary", "#155EEF") == 1


def test_token_def_count_rejects_wrong_forms_and_counts_duplicates() -> None:
    # 变量名后允许空格（与基座主题补丁的书写习惯一致）
    assert MODULE.token_def_count("  --jty-border : #E2E8F0;", "--jty-border", "#E2E8F0") == 1
    # 带尾缀 / 色值大小写不符 / 行内缩进前有其他内容 → 不算逐字定义
    assert MODULE.token_def_count("--jty-border:#E2E8F0 !important;", "--jty-border", "#E2E8F0") == 0
    assert MODULE.token_def_count("--jty-border:#e2e8f0;", "--jty-border", "#E2E8F0") == 0
    assert MODULE.token_def_count("x --jty-border:#E2E8F0;", "--jty-border", "#E2E8F0") == 0
    # 重复定义 → 计数为 2（断言要求恰 1，可失败）
    twice = "--jty-border:#E2E8F0;\n--jty-border:#E2E8F0;\n"
    assert MODULE.token_def_count(twice, "--jty-border", "#E2E8F0") == 2


def test_css_var_def_and_off_catalog_detection() -> None:
    css = ":root {\n  --jty-primary: #155EEF;\n  --jty-accent-wrong: #FF6B00;\n  --jty-child: var(--jty-primary);\n}\n"
    stripped = MODULE.strip_comments(css, ".css")
    assert set(MODULE.CSS_VAR_DEF_RE.findall(stripped)) == {"--jty-primary", "--jty-accent-wrong", "--jty-child"}
    assert MODULE.off_catalog_var_names(css) == {"--jty-accent-wrong", "--jty-child"}
    assert MODULE.off_catalog_var_names(".x { color: var(--jty-nav-deep); }") == set()
    # 注释里的旧名同样算残留（本函数不剔注释，由调用方保证口径）
    assert MODULE.off_catalog_var_names("/* 旧写法 --jty-canvas */") == {"--jty-canvas"}


# ---------------------------------------------------------------------------
# M 零技术术语：规则函数正反例
# ---------------------------------------------------------------------------
def test_strip_comments_keeps_http_url() -> None:
    """行注释剔除不得误删 http:// 形态（冒烟同款陷阱）。"""
    text = "const u = 'http://example.com'; // 说明\n"
    stripped = MODULE.strip_comments(text, ".ts")
    assert "http://example.com" in stripped
    assert "说明" not in stripped


def test_import_shared_regex_requires_uncommented_line() -> None:
    good = '@import "../../jty-tokens.css";\n@tailwind base;\n'
    commented = '/* @import "../../jty-tokens.css"; */\n@tailwind base;\n'
    assert MODULE.IMPORT_SHARED_RE.search(MODULE.strip_comments(good, ".css")) is not None
    assert MODULE.IMPORT_SHARED_RE.search(MODULE.strip_comments(commented, ".css")) is None


def test_banned_terms_cover_dispatch_minimum() -> None:
    for term in DISPATCH_MINIMUM_TERMS:
        assert term in MODULE.USER_FACING_BANNED_TERMS, f"脚本词表缺少计划书最低词 `{term}`"
    assert len(set(MODULE.USER_FACING_BANNED_TERMS)) == len(MODULE.USER_FACING_BANNED_TERMS)


def test_term_mode_rules() -> None:
    """匹配方式由词形推导，三类方式逐一核对。"""
    assert MODULE._term_mode("v_jty_") == "plain"      # 下划线结尾 → 前缀子串
    assert MODULE._term_mode("event_time") == "word"   # 含下划线 → 整词
    assert MODULE._term_mode("JSON") == "word"         # 全大写 → 整词
    assert MODULE._term_mode("truncated") == "ci"      # 其余 ASCII → 不区分大小写子串
    assert MODULE._term_mode("metadata") == "ci"
    assert MODULE._term_mode("接口") == "plain"        # 中文 → 子串
    assert MODULE._term_mode("/ext-api/") == "plain"   # 含标点 → 子串
    for term in MODULE.USER_FACING_BANNED_TERMS:
        assert MODULE._term_mode(term) in {"plain", "ci", "word"}


def test_find_banned_terms_each_term_detected() -> None:
    """词表里每个词都能被检出（逐词，非只看分区指纹）。"""
    for term in MODULE.USER_FACING_BANNED_TERMS:
        mode = MODULE._term_mode(term)
        if mode == "ci":
            sample = f"左 {term.upper()} 右"
        elif mode == "word":
            sample = f"左{term}右"
        else:
            sample = f"【{term}】"
        assert term in _term_set(sample), f"禁用词 `{term}`（{mode}）未被检出"


def test_find_banned_terms_word_boundaries_do_not_overmatch() -> None:
    """整词匹配不误报：相近但不同的标识符、小写英文单词不计。"""
    clean = (
        "const event_timestamp = 1; const target_ids = []; const stat_datefmt = 2;\n"
        "const rapid = 'capital graph'; const dept_idx = 3; const space_ids = 4;\n"
        "const jsonl = 'mcp_server'; const httpx = 'apis'; const sqlx = 1;\n"
    )
    assert _term_set(clean) == set()


def test_find_banned_terms_ignores_comments() -> None:
    """注释里的技术词不计（不跨注释）；未剔注释时确有命中，证明剔注释在起作用。"""
    text = (
        "// 数据源：v_jty_x truncated 结果集\n"
        "/* 接口 窗口 截断 metadata event_time */\n"
        "const clean = '仅显示最近 50 条';\n"
    )
    assert MODULE.find_banned_terms(MODULE.strip_comments(text, ".ts")) == []
    assert _term_set(text) != set()


def test_find_banned_terms_reports_first_hit_line() -> None:
    """每个禁用词报告其首个命中行号；返回顺序不受契约约束，故按集合内断言。"""
    text = "const a = 1;\nconst b = '接口';\nconst c = `${a} 接口 截断`;\n"
    hits = MODULE.find_banned_terms(text)
    assert dict(hits) == {"接口": 2, "截断": 3}
    assert len(hits) == 2


def test_find_banned_terms_matches_shared_samples() -> None:
    """与前端测试夹具共用同一组样本：两侧匹配结果一致（ON/OFF 双向样本都在内）。"""
    samples = json.loads(TS_TERMS_SAMPLES.read_text(encoding="utf-8"))
    assert any(case["hits"] for case in samples), "样本全为不命中 → 空转"
    assert any(not case["hits"] for case in samples), "样本全为命中 → 缺不误报对照"
    for case in samples:
        assert _term_set(case["text"]) == set(case["hits"]), case


def test_ts_banned_terms_fixture_matches_python() -> None:
    """前端夹具 bannedTerms.ts 的禁用词表与本脚本逐项一致（防止两侧词表漂移）。"""
    fixture = TS_TERMS_FIXTURE.read_text(encoding="utf-8")
    matched = re.search(r"BANNED_USER_FACING_TERMS: readonly string\[\] = \[(.*?)\];", fixture, re.S)
    assert matched is not None, "bannedTerms.ts 中未找到 BANNED_USER_FACING_TERMS 定义"
    ts_terms = re.findall(r"'([^']+)'", matched.group(1))
    assert len(ts_terms) == len(set(ts_terms)), "前端夹具词表有重复项"
    assert set(ts_terms) == set(MODULE.USER_FACING_BANNED_TERMS)


def _make_ops_tree(base: Path) -> Path:
    ops = base / "apps" / "ops-dashboard-ui"
    for rel in (
        "src/lib/api.ts", "src/lib/types.ts", "src/lib/view.ts", "src/components/A.tsx",
        "src/theme/tokens.ts", "src/index.css", "vite.config.ts", "package.json",
        "src/lib/__tests__/view.test.ts", "src/lib/__tests__/bannedTerms.ts",
        "src/lib/foo.spec.ts", "src/components/Bar.test.tsx",
        "dist/x.ts", "node_modules/pkg/index.ts",
    ):
        target = ops / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text("export const x = 1;\n", encoding="utf-8")
    return ops


def test_user_facing_scan_files_exemptions() -> None:
    """零技术术语扫描集合：src 下 .ts/.tsx 全覆盖，除契约模块、测试文件与构建产物目录。"""
    with tempfile.TemporaryDirectory(prefix="opsui-scan-test-") as tmp:
        ops = _make_ops_tree(Path(tmp))
        scanned = {p.relative_to(ops).as_posix() for p in MODULE.user_facing_scan_files(ops)}
    assert scanned == {"src/lib/view.ts", "src/components/A.tsx", "src/theme/tokens.ts"}


def test_font_floor_scan_files_excludes_tests() -> None:
    """字号下限扫描集合：全部源码文件，但不含测试文件与构建产物目录。

    P2-1 口径统一后 is_test_file 为纯文件名判定：__tests__/ 下非测试命名的
    bannedTerms.ts 不再豁免，进入扫描集合（其内容无字号写法，不产生违规）。
    """
    with tempfile.TemporaryDirectory(prefix="opsui-scan-test-") as tmp:
        ops = _make_ops_tree(Path(tmp))
        scanned = {p.relative_to(ops).as_posix() for p in MODULE.font_floor_scan_files(ops)}
    assert scanned == {
        "src/lib/api.ts", "src/lib/types.ts", "src/lib/view.ts", "src/components/A.tsx",
        "src/theme/tokens.ts", "src/index.css", "vite.config.ts", "package.json",
        "src/lib/__tests__/bannedTerms.ts",
    }


def test_is_test_file_shapes() -> None:
    assert not MODULE.is_test_file(Path("a/__tests__/bannedTerms.ts"))
    assert MODULE.is_test_file(Path("a/view.test.ts"))
    assert MODULE.is_test_file(Path("a/render.test.tsx"))
    assert MODULE.is_test_file(Path("a/foo.spec.ts"))
    assert not MODULE.is_test_file(Path("a/view.ts"))
    assert not MODULE.is_test_file(Path("a/components/A.tsx"))


# ---------------------------------------------------------------------------
# N 字号下限：规则函数正反例
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "snippet,fragment",
    [
        ('<p className="text-xs">x</p>', "text-xs"),
        ('<p className="sm:text-xs">x</p>', "text-xs"),
        ('<p className="hover:text-xs md:text-sm">x</p>', "text-xs"),
        ("style={{ fontSize: 12 }}", "fontSize: 12"),
        ("textStyle: { fontSize: 12.5 }", "fontSize: 12.5"),
        ('style={{ fontSize: "11px" }}', "fontSize"),
        (".a { font-size: 12px; }", "font-size: 12px"),
        (".a { font-size: 0.75rem; }", "font-size: 0.75rem"),
        ("style={{ 'font-size': '12px' }}", "font-size"),
        (".a { font: 12px sans-serif; }", "font: 12px"),
        ('className="text-[11px]"', "text-[11px]"),
        ('className="text-[0.7rem]"', "text-[0.7rem]"),
        ('className="text-[12]"', "text-[12]"),
    ],
)
def test_find_font_floor_violations_detects_small_fonts(snippet: str, fragment: str) -> None:
    violations = MODULE.find_font_floor_violations(snippet)
    assert len(violations) == 1, (snippet, violations)
    assert violations[0].startswith("第 1 行 ")
    assert fragment in violations[0]


@pytest.mark.parametrize(
    "snippet",
    [
        'className="text-sm"',
        'className="text-base"',
        'className="text-lg text-muted"',
        'className="sm:text-sm md:text-base"',
        "style={{ fontSize: 13 }}",
        "style={{ fontSize: CHART_FONT_SIZE }}",
        "fontSize: 14,",
        "textStyle: { fontSize: 13.5 }",
        ".a { font-size: 14px; }",
        ".a { font-size: 13px; }",
        ".a { font-size: 0.8125rem; }",
        ".a { font-size: inherit; }",
        ".a { font-weight: 600; font-family: 'x'; }",
        ".a { font: 14px sans-serif; }",
        'className="text-[13px]"',
        'className="text-[1rem]"',
        'className="max-w-[240px] min-w-[160px]"',
        'const size = "text-xl";',
        "const label = 'texts-xscale text-xs2 text_xs';",
        "minFontSize: 12",
        "xFontSize: 12",
        "fontSizeScale: 12",
        "fontSizes: { sm: '12px' }",
    ],
)
def test_find_font_floor_violations_no_false_positives(snippet: str) -> None:
    assert MODULE.find_font_floor_violations(snippet) == [], snippet


def test_find_font_floor_violations_reports_line_numbers() -> None:
    text = ".a { font-size: 14px; }\n.b { font-size: 12px; }\n.c { color: red; }\n.d { font-size: 11px; }\n"
    assert MODULE.find_font_floor_violations(text) == ["第 2 行 fontSize=font-size: 12px", "第 4 行 fontSize=font-size: 11px"]


def test_find_font_floor_violations_ignores_comments() -> None:
    text = "/* 曾经的写法：text-xs 与 font-size: 12px */\nconst keep = 1; // fontSize: 11\nexport const size = 14;\n"
    assert MODULE.find_font_floor_violations(MODULE.strip_comments(text, ".ts")) == []
    assert MODULE.find_font_floor_violations(text) != []


# ---------------------------------------------------------------------------
# 分项单测：其余规则函数的正/反例（含注释陷阱）
# ---------------------------------------------------------------------------
def test_position_fixed_regex_shapes() -> None:
    assert MODULE.POSITION_FIXED_RE.search("position: fixed;") is not None
    assert MODULE.POSITION_FIXED_RE.search("position: 'fixed'") is not None
    assert MODULE.POSITION_FIXED_RE.search("position: 'absolute'") is None
    assert MODULE.POSITION_FIXED_RE.search("单个 fixed 单词") is None


def test_raw_any_regex_shapes() -> None:
    assert MODULE.ANY_RES[0].search("const x: any = 1;") is not None
    assert MODULE.ANY_RES[1].search("return v as any;") is not None
    assert MODULE.ANY_RES[2].search("Array<any>") is not None
    assert all(r.search("const x: unknown = 1;") is None for r in MODULE.ANY_RES)
    assert MODULE.ANY_RES[1].search("cast as anything") is None


def test_required_files_and_k3_views_consistency() -> None:
    """必须文件清单与 K3 视图枚举与契约文档一致（同口径护栏）。"""
    assert "apps/jty-tokens.css" in MODULE.REQUIRED_FILES
    # Phase 1D 新增的关键文件进入必须清单
    for rel in (
        "apps/ops-dashboard-ui/src/lib/labels.ts",
        "apps/ops-dashboard-ui/src/lib/auditActions.ts",
        "apps/ops-dashboard-ui/src/components/__tests__/render.test.tsx",
    ):
        assert rel in MODULE.REQUIRED_FILES
    # 被替代的旧组件不再是必须文件
    for rel in (
        "apps/ops-dashboard-ui/src/components/DailyChatMetricsCards.tsx",
        "apps/ops-dashboard-ui/src/components/DeptTokenChart.tsx",
        "apps/ops-dashboard-ui/src/components/KbAssetSummaryCard.tsx",
    ):
        assert rel not in MODULE.REQUIRED_FILES
    assert tuple(MODULE.K3_VIEW_NAMES) == (
        "v_jty_daily_chat_metrics",
        "v_jty_dept_token_usage",
        "v_jty_kb_asset_summary",
        "v_jty_audit_events",
    )
    assert MODULE.K3_API_PATH == "/ext-api/v1/audit/views/"


def test_vitest_is_required_dependency_and_script() -> None:
    """A4 / A7 的入口保障：vitest 为必需开发依赖，test 为必需脚本。"""
    assert "vitest" in MODULE.REQUIRED_DEPS
    assert "test" in MODULE.REQUIRED_SCRIPTS


# ---------------------------------------------------------------------------
# CLI 退出码（A1/A2 真实子进程口径）
# ---------------------------------------------------------------------------
def _run_script(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=None,
    )


def test_cli_normal_mode_exit_zero() -> None:
    proc = _run_script([])
    assert proc.returncode == 0, f"正常模式应 exit 0，实际 {proc.returncode}\nstdout:\n{proc.stdout[-2000:]}"
    assert "RESULT: PASS" in proc.stdout


def test_cli_canary_mode_exit_nonzero() -> None:
    proc = _run_script(["--canary"])
    assert proc.returncode != 0, f"canary 模式应退出非 0（A2 语义），实际 {proc.returncode}\nstdout:\n{proc.stdout[-2000:]}"
    assert "RESULT: CANARY DETECTED" in proc.stdout


# ---------------------------------------------------------------------------
# 禁入文件：git 层零跟踪
# ---------------------------------------------------------------------------
def test_git_tracks_no_banned_artifacts() -> None:
    proc = subprocess.run(
        ["git", "ls-files", "apps/ops-dashboard-ui"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    assert proc.returncode == 0, f"git ls-files 失败：{proc.stderr}"
    tracked = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    banned_hits = [
        line for line in tracked
        if any(seg in line for seg in MODULE.BANNED_TRACKED_SEGMENTS) or "/dist/" in f"/{line}"
    ]
    assert banned_hits == [], f"git 已跟踪禁入产物：{banned_hits}"


if __name__ == "__main__":  # pragma: no cover - 直接运行调试用
    sys.exit(pytest.main([__file__, "-q"]))
