# -*- coding: utf-8 -*-
"""
test_member_admin_ui.py —— 分支 C（branch-1d-members-fe）成员管理前端断言脚本的单测。

与验收命令同口径（派单 §6 C1~C4）：
  * C1：真实仓库 collect_failures 必须为空（守卫 ON 向）；
  * C2：--canary 违规合成样本 failures 必须非空，且 14 个分区指纹逐一被检出
        （守卫 OFF 向，证明断言非恒真、非空转）；
  * 附带：文本断言规则函数的正反例（不误报 / 不漏报），以及 CLI 退出码契约。

测试纪律：
  * 被测模块以 importlib.util.spec_from_file_location 唯一模块名加载，
    不向 pytest 进程注入任何通用顶层名；
  * 本文件不插入任何全局状态（无 sys.path / 环境变量 / cwd 持久改动），
    teardown 无需撤销任何东西；subprocess 与 TemporaryDirectory 天然隔离；
  * 集合内断言原则：canary 检出断言按指纹前缀匹配，不写死失败总数。
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "assert_member_admin_ui.py"


def _load_script():
    """以唯一模块名加载被测断言脚本（模块体只含定义，无副作用）。"""
    spec = importlib.util.spec_from_file_location("assert_member_admin_ui", SCRIPT_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - 加载器异常
        raise RuntimeError(f"无法加载被测脚本：{SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = _load_script()


# ---------------------------------------------------------------------------
# C1 同口径：真实仓库全部分区断言必须通过（守卫 ON 向）
# ---------------------------------------------------------------------------
def test_real_repo_all_partitions_pass() -> None:
    failures = MODULE.collect_failures(REPO_ROOT, git_checks=True)
    assert failures == [], f"真实仓库存在断言失败：{failures}"


# ---------------------------------------------------------------------------
# CLI 退出码契约（C1 / C2 同一进程形态的真实退出码）
# ---------------------------------------------------------------------------
def _run_script(*args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=120,
    )


def test_cli_normal_mode_exit_zero_with_pass_marker() -> None:
    proc = _run_script()
    assert proc.returncode == 0, f"正常模式应退出 0，实际 {proc.returncode}\n{proc.stdout}\n{proc.stderr}"
    assert "RESULT: PASS" in proc.stdout


def test_cli_canary_mode_exit_nonzero_with_detected_marker() -> None:
    proc = _run_script("--canary")
    assert proc.returncode != 0, f"canary 模式应退出非 0，实际 {proc.returncode}\n{proc.stdout}"
    assert "CANARY DETECTED" in proc.stdout


# ---------------------------------------------------------------------------
# C2 同口径：canary 违规样本必须被检出（守卫 OFF 向，非空转证明）
# ---------------------------------------------------------------------------
def _canary_failures() -> tuple[list[str], set[str]]:
    with tempfile.TemporaryDirectory(prefix="memberui-canary-test-") as tmp:
        canary_root = MODULE.build_canary_root(Path(tmp))
        failures = MODULE.collect_failures(canary_root, git_checks=False)
    fingerprints = {item.split("]", 1)[0].lstrip("[") for item in failures}
    return failures, fingerprints


def test_canary_violations_detected_not_noop() -> None:
    failures, _ = _canary_failures()
    assert failures, "canary 违规样本未被检出 = 断言空转（脚本缺陷）"


def test_canary_covers_all_expected_partitions() -> None:
    """违规骨架应覆盖全部 13 个断言分区（覆盖面下限，防止样本退化）。"""
    _, fingerprints = _canary_failures()
    for prefix in MODULE.CANARY_EXPECTED_FINGERPRINTS:
        assert any(fp.startswith(prefix) for fp in fingerprints), f"canary 未覆盖分区 {prefix}"


def test_canary_point_banned_dependency_and_src_word() -> None:
    """点名违规：axios 依赖与源码词级禁词必须被精确检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("MEM-B02") for fp in fingerprints)
    assert any(fp.startswith("MEM-G07") for fp in fingerprints)


def test_canary_point_off_palette_and_old_token_name() -> None:
    """点名违规：色板外杂色与旧令牌名必须被精确检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("MEM-E05") for fp in fingerprints)
    assert any(fp.startswith("MEM-D04") for fp in fingerprints)


def test_canary_point_ui_term_and_fetch_prefix() -> None:
    """点名违规：用户可见面技术术语与请求前缀违规必须被精确检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("MEM-J10") for fp in fingerprints)
    assert any(fp.startswith("MEM-H08") for fp in fingerprints)


def test_canary_point_font_size_and_artifacts() -> None:
    """点名违规：text-xs/小字号与构建产物落盘必须被精确检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("MEM-K11") for fp in fingerprints)
    assert any(fp.startswith("MEM-L12") for fp in fingerprints)


def test_canary_point_role_column_guard() -> None:
    """点名违规：导入预检角色列裸键渲染 + 缺「未知角色」兜底必须被精确检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("MEM-O15") for fp in fingerprints)


def test_canary_never_touches_real_repo() -> None:
    """canary 骨架只写在临时目录（严禁把 canary 逻辑指向真实文件再改回）。"""
    with tempfile.TemporaryDirectory(prefix="memberui-canary-iso-") as tmp:
        base = Path(tmp)
        canary_root = MODULE.build_canary_root(base)
        assert canary_root == base / "canary-repo"
        assert canary_root.is_dir()
        for rel in MODULE.CANARY_SKELETON:
            assert (canary_root / rel).is_file()


# ---------------------------------------------------------------------------
# 分项单测：规则函数的正 / 反例（含注释陷阱），证明断言可失败、非恒真
# ---------------------------------------------------------------------------
def test_k1_tokens_table_locked_to_spec() -> None:
    """K1 契约表恰 12 对，变量名与色值与 docs/ui-spec.md §1 逐字一致。"""
    expected = {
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
    assert MODULE.K1_TOKENS == expected
    assert MODULE.PALETTE_ALLOWED == set(expected.values())


def test_off_palette_hex_positive_and_negative() -> None:
    """色板外杂色可被检出；规范色与注释形态不误报。"""
    assert MODULE.find_off_palette_hex("color: #FF6B00;") == {"#FF6B00"}
    assert MODULE.find_off_palette_hex("fill=\"#155EEF\" stroke=\"#FFFFFF\"") == set()
    assert MODULE.find_off_palette_hex("/* 兜底值 #155EEF，注释不参与 */") == set()


def test_bad_jty_names_positive_and_negative() -> None:
    """旧令牌名 / 自造名可被检出；规范 12 名不误报。"""
    assert MODULE.find_bad_jty_names("color: var(--jty-topbar);") == {"--jty-topbar"}
    assert MODULE.find_bad_jty_names("var(--jty-accent-mine)") == {"--jty-accent-mine"}
    assert (
        MODULE.find_bad_jty_names(
            "var(--jty-primary) var(--jty-primary-hover) var(--jty-primary-soft) "
            "var(--jty-primary-alt) var(--jty-nav-deep) var(--jty-bg-canvas) "
            "var(--jty-bg-subtle) var(--jty-border) var(--jty-text-main) "
            "var(--jty-text-muted) var(--jty-danger) var(--jty-success)"
        )
        == set()
    )


def test_font_violations_boundary_13px() -> None:
    """字号下限：12px / text-xs 检出；13px 与 text-sm 放行。"""
    assert MODULE.find_font_violations("font-size: 12px;") != []
    assert MODULE.find_font_violations("fontSize: '12px'") != []
    assert MODULE.find_font_violations("fontSize: 12") != []
    assert MODULE.find_font_violations("text-[12px]") != []
    assert MODULE.find_font_violations("font-size: 0.75rem") != []  # 12px 等效
    assert MODULE.find_font_violations('className="text-xs"') != []
    assert MODULE.find_font_violations("font-size: 13px;") == []
    assert MODULE.find_font_violations("font-size: 0.8125rem") == []  # 13px 等效
    assert MODULE.find_font_violations('className="text-sm"') == []
    assert MODULE.find_font_violations("text-[13px]") == []


def test_ui_term_hits_positive_and_negative() -> None:
    """用户可见面技术术语：词表 / 蛇形命名 / 直连请求可检出，干净文案放行。"""
    assert MODULE.find_ui_term_hits("<p>调用接口查询结果集</p>") != []
    assert MODULE.find_ui_term_hits("<span>数据已截断</span>") != []
    assert MODULE.find_ui_term_hits("const user_name = 'x';") != []
    assert MODULE.find_ui_term_hits("fetch('/x')") != []
    assert MODULE.find_ui_term_hits("<p>请填写用户名与姓名</p>") == []
    assert MODULE.find_ui_term_hits("const displayName = '张三';") == []
    assert MODULE.find_ui_term_hits("row.deptName") == []


def test_raw_role_render_positive_and_negative() -> None:
    """角色列裸键守卫：{row.role} 及空白变体可检出；映射函数调用与其他字段写法不误报。"""
    assert MODULE.find_raw_role_renders("<td>{row.role}</td>") == ["{row.role}"]
    assert MODULE.find_raw_role_renders("<td>{ row.role }</td>") == ["{ row.role }"]
    assert MODULE.find_raw_role_renders("<td>{  row.role  }</td>") != []
    # 不误报：映射后渲染、其他字段名、其他变量名
    assert MODULE.find_raw_role_renders("<td>{roleLabelOf(row.role)}</td>") == []
    assert MODULE.find_raw_role_renders("<td>{row.roleLabel}</td>") == []
    assert MODULE.find_raw_role_renders("<td>{item.role}</td>") == []
    assert MODULE.find_raw_role_renders("<td>{row.role}</td><td>{row.role}</td>") == [
        "{row.role}",
        "{row.role}",
    ]


def test_role_column_guard_positive_and_negative() -> None:
    """角色列守卫全量：裸键与缺兜底各自可检出；合规代码零问题。"""
    bad = "<td>{row.role}</td>"
    problems = MODULE.check_role_column_guard(bad)
    assert any("row.role" in item for item in problems)
    assert any("未知角色" in item for item in problems)

    partial = "<td>{roleLabelOf(row.role)}</td>"
    assert MODULE.check_role_column_guard(partial) != []  # 无裸键但缺兜底标记

    good = "<td>{roleLabelOf(row.role)}</td>\nconst FALLBACK = '未知角色';"
    assert MODULE.check_role_column_guard(good) == []


def test_ui_term_scan_ignores_comments() -> None:
    """注释里的技术词不参与扫描（先剔注释再判，避免把内部说明误报为界面文案）。"""
    tsx_with_comment = (
        "// 内部实现说明：本组件不直接接触后端报文\n"
        "export default function Ok() {\n"
        "  return <p>加载完成</p>;\n"
        "}\n"
    )
    stripped = MODULE.strip_comments(tsx_with_comment, ".tsx")
    assert MODULE.find_ui_term_hits(stripped) == []


def test_strip_comments_keeps_url_line_intact() -> None:
    """行注释剔除不吞字符串内 http:// 形态（负向断言样例）。"""
    code = 'const home = "http://example.com"; // 说明\n'
    stripped = MODULE.strip_comments(code, ".ts")
    assert '"http://example.com";' in stripped
    assert "说明" not in stripped


def test_fetch_prefix_positive_and_negative() -> None:
    """K2 前缀：正确前缀放行；前缀不符 / 出入口层外出现均可检出。"""
    assert MODULE.check_fetch_prefix('const BASE = "/ext-api/v1/admin/members";', "apps/member-admin-ui/src/lib/api.ts") == []
    assert MODULE.check_fetch_prefix('fetch("/ext-api/v1/admin/members/import")', "apps/member-admin-ui/src/lib/api.ts") == []
    assert MODULE.check_fetch_prefix('fetch("/ext-api/v1/other/list")', "apps/member-admin-ui/src/lib/api.ts") != []
    assert MODULE.check_fetch_prefix("<p>/ext-api/v1/admin/members</p>", "apps/member-admin-ui/index.html") != []


def test_vite_base_positive_and_negative() -> None:
    assert MODULE.VITE_BASE_RE.search("base: '/apps/member-admin/',") is not None
    assert MODULE.VITE_BASE_RE.search('base: "/apps/member-admin/",') is not None
    assert MODULE.VITE_BASE_RE.search("base: '/wrong/',") is None


#: P2-5 标题双条件判定（与 scripts/assert_member_admin_ui.py I 分区同口径）：
#: 取第一个 <title> 标签内文本，须同时含平台全称与页面名「成员管理」。
_PLATFORM_TITLE_FULL_NAME = "四川省交通勘察设计研究院 · 智汇交通 AI 平台"


def _index_title_dual_ok(html: str) -> bool:
    match = MODULE.re.search(r"<title>([^<]*)</title>", html)
    title_text = match.group(1) if match else ""
    return _PLATFORM_TITLE_FULL_NAME in title_text and "成员管理" in title_text


def test_index_html_checks_positive_and_negative(tmp_path: Path) -> None:
    # P2-5 正向：新格式全称标题（平台全称 AND 成员管理）→ 必须 pass
    good = tmp_path / "good.html"
    good.write_text(
        "<!doctype html>\n<html lang=\"zh-CN\">\n<head><title>四川省交通勘察设计研究院 · 智汇交通 AI 平台 · 成员管理</title></head>\n</html>\n",
        encoding="utf-8",
    )
    text = MODULE.read_text(good)
    assert 'lang="zh-CN"' in text
    assert _index_title_dual_ok(text)

    # P2-5 负向：含页面名「成员管理」但缺平台全称 → 双条件下必须 fail（不漏报）
    partial = tmp_path / "partial.html"
    partial.write_text(
        '<!doctype html>\n<html lang="zh-CN">\n<head><title>平台 · 成员管理</title></head>\n</html>\n',
        encoding="utf-8",
    )
    partial_text = MODULE.read_text(partial)
    assert 'lang="zh-CN"' in partial_text
    assert not _index_title_dual_ok(partial_text)

    # 既有负向样例保留：标题无关英文 → 双条件下仍必须 fail
    bad = tmp_path / "bad.html"
    bad.write_text(
        '<!doctype html>\n<html lang="en">\n<head><title>admin</title></head>\n</html>\n',
        encoding="utf-8",
    )
    bad_text = MODULE.read_text(bad)
    assert 'lang="zh-CN"' not in bad_text
    assert not _index_title_dual_ok(bad_text)


def test_banned_artifacts_fs_positive_and_negative(tmp_path: Path) -> None:
    app = tmp_path / "apps" / "member-admin-ui"
    (app / "src").mkdir(parents=True)
    (app / "node_modules").mkdir()
    (app / "dist").mkdir()
    (app / "pnpm-lock.yaml").write_text("lockfileVersion: '9.0'\n", encoding="utf-8")
    found = MODULE.find_banned_artifacts_fs(app)
    assert any("node_modules" in item for item in found)
    assert any("dist" in item for item in found)
    assert any("pnpm-lock.yaml" in item for item in found)

    clean = tmp_path / "clean-app"
    (clean / "src").mkdir(parents=True)
    (clean / "src" / "main.tsx").write_text("export {};\n", encoding="utf-8")
    assert MODULE.find_banned_artifacts_fs(clean) == []


def test_required_files_constant_covers_deliverables() -> None:
    """必须文件清单须覆盖三大交付面（应用 / 断言脚本 / 契约关键文件）。"""
    required = set(MODULE.REQUIRED_FILES)
    assert "apps/member-admin-ui/package.json" in required
    assert "apps/member-admin-ui/index.html" in required
    assert "apps/member-admin-ui/src/lib/api.ts" in required
    assert "apps/member-admin-ui/src/index.css" in required
    assert "scripts/assert_member_admin_ui.py" in required
    assert "apps/jty-tokens.css" in required


@pytest.mark.parametrize("word", MODULE.SRC_BANNED_WORDS)
def test_src_banned_words_constant_covers_red_line4(word: str) -> None:
    """词级禁词表须覆盖红线 4 点名的状态库 / 请求封装库与图表库。"""
    assert word in ("recoil", "zustand", "axios", "echarts")
