# -*- coding: utf-8 -*-
"""
test_ops_dashboard_ui.py —— 分支 D（branch-1c-opsui）看板前端静态断言脚本的单测。

与验收命令同口径（派单 §6 D1~D4）：
  * D1：真实仓库 collect_failures 必须为空（守卫 ON 向）；
  * D2：--canary 违规样本骨架 failures 必须非空，且三类点名违规
        （缺 K7 令牌 / axios import / 色板外杂色）逐一被精确检出
        （守卫 OFF 向，证明断言非恒真、非空转）；
  * D3/D4 附带：git 层禁入文件（node_modules/lockfile/dist）零跟踪。

测试纪律：
  * 被测模块以 importlib.util.spec_from_file_location 唯一模块名加载，
    不向 pytest 进程注入任何通用顶层名；
  * 本文件不插入任何全局状态（无 sys.path / 环境变量 / cwd 持久改动），
    teardown 无需撤销任何东西；subprocess 与 TemporaryDirectory 天然隔离；
  * 集合内断言原则：canary 检出断言按指纹前缀匹配，不写死失败总数。
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "assert_ops_dashboard_ui.py"


def _load_script():
    """以唯一模块名加载被测断言脚本（模块体只含定义，无副作用）。"""
    spec = importlib.util.spec_from_file_location("assert_ops_dashboard_ui", SCRIPT_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - 加载器异常
        raise RuntimeError(f"无法加载被测脚本：{SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = _load_script()


# ---------------------------------------------------------------------------
# D1 同口径：真实仓库全部分区断言必须通过（守卫 ON 向）
# ---------------------------------------------------------------------------
def test_real_repo_all_partitions_pass() -> None:
    failures = MODULE.collect_failures(REPO_ROOT, git_checks=True)
    assert failures == [], f"真实仓库存在断言失败：{failures}"


# ---------------------------------------------------------------------------
# D2 同口径：canary 违规样本必须被检出（守卫 OFF 向，非空转证明）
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


def test_canary_missing_k7_token_fingerprint() -> None:
    """派单点名违规一：缺 K7 令牌定义必须被检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("OPS-B02") for fp in fingerprints)


def test_canary_axios_import_fingerprint() -> None:
    """派单点名违规二：axios import（词级禁词 + 违禁依赖）必须被检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("OPS-E05") for fp in fingerprints)
    assert any(fp.startswith("OPS-D04") for fp in fingerprints)


def test_canary_off_palette_color_fingerprint() -> None:
    """派单点名违规三：色板外杂色必须被检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("OPS-H08") for fp in fingerprints)


def test_canary_covers_all_expected_partitions() -> None:
    """违规骨架应覆盖全部 11 个断言分区（覆盖面下限，防止样本退化）。"""
    _, fingerprints = _canary_failures()
    for prefix in MODULE.CANARY_EXPECTED_FINGERPRINTS:
        assert any(fp.startswith(prefix) for fp in fingerprints), f"canary 未覆盖分区 {prefix}"


def test_canary_never_touches_real_repo() -> None:
    """canary 骨架只写在临时目录（派单 D2：严禁把 canary 逻辑指向真实文件再改回）。"""
    with tempfile.TemporaryDirectory(prefix="opsui-canary-iso-") as tmp:
        base = Path(tmp)
        canary_root = MODULE.build_canary_root(base)
        assert canary_root == base / "canary-repo"
        assert canary_root.is_dir()
        # 临时基目录之外不得有任何写入面：脚本常量骨架键全部落在 canary_root 下
        for rel in MODULE.CANARY_SKELETON:
            assert (canary_root / rel).is_file()


# ---------------------------------------------------------------------------
# 分项单测：规则函数的正/反例（含注释陷阱），证明断言可失败、非恒真
# ---------------------------------------------------------------------------
def test_k7_tokens_table_locked() -> None:
    """K7 契约表恰十对、色值集合与白名单一致。"""
    assert len(MODULE.K7_TOKENS) == 10
    names = [name for name, _ in MODULE.K7_TOKENS]
    assert len(set(names)) == 10
    assert {value for _, value in MODULE.K7_TOKENS} == MODULE.PALETTE_ALLOWED


def test_token_def_count_positive_and_negative() -> None:
    text_ok = ":root {\n  --jty-primary:#155EEF;\n}\n"
    assert MODULE.token_def_count(text_ok, "--jty-primary", "#155EEF") == 1
    assert MODULE.token_def_count(text_ok, "--jty-primary", "#155EFF") == 0  # 错值 → 0（可失败）
    assert MODULE.token_def_count(text_ok, "--jty-border", "#E2E8F0") == 0  # 未定义 → 0


def test_token_def_count_ignores_commented_definitions() -> None:
    """注释里的定义行不得计数（不跨注释命中）。"""
    text = ":root {\n  --jty-primary:#155EEF;\n}\n/* --jty-primary:#FF0000; 已废弃 */\n"
    stripped = MODULE.strip_comments(text, ".css")
    assert MODULE.token_def_count(stripped, "--jty-primary", "#FF0000") == 0
    assert MODULE.token_def_count(stripped, "--jty-primary", "#155EEF") == 1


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
    assert tuple(MODULE.K3_VIEW_NAMES) == (
        "v_jty_daily_chat_metrics",
        "v_jty_dept_token_usage",
        "v_jty_kb_asset_summary",
        "v_jty_audit_events",
    )
    assert MODULE.K3_API_PATH == "/ext-api/v1/audit/views/"


# ---------------------------------------------------------------------------
# CLI 退出码（D1/D2 真实子进程口径）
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
    assert proc.returncode != 0, f"canary 模式应退出非 0（D2 语义），实际 {proc.returncode}\nstdout:\n{proc.stdout[-2000:]}"
    assert "RESULT: CANARY DETECTED" in proc.stdout


# ---------------------------------------------------------------------------
# D4 同口径：git 层禁入文件零跟踪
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
