# -*- coding: utf-8 -*-
"""
test_smart_query_ui.py —— 分支 B（branch-ds-frontend）安全问数前端断言脚本的单测。

与验收命令同口径（派单 §4 B9 / B10）：
  * B9：真实仓库 collect_failures 必须为空（守卫 ON 向）；
  * B10：--canary 违规合成样本 failures 必须非空，且 15 个分区指纹逐一被检出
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

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "assert_smart_query_ui.py"


def _load_script():
    """以唯一模块名加载被测断言脚本（模块体只含定义，无副作用）。"""
    spec = importlib.util.spec_from_file_location("assert_smart_query_ui", SCRIPT_PATH)
    if spec is None or spec.loader is None:  # pragma: no cover - 加载器异常
        raise RuntimeError(f"无法加载被测脚本：{SCRIPT_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


MODULE = _load_script()


# ---------------------------------------------------------------------------
# B9 同口径：真实仓库全部分区断言必须通过（守卫 ON 向）
# ---------------------------------------------------------------------------
def test_real_repo_all_partitions_pass() -> None:
    failures = MODULE.collect_failures(REPO_ROOT, git_checks=True)
    assert failures == [], f"真实仓库存在断言失败：{failures}"


# ---------------------------------------------------------------------------
# CLI 退出码契约（B9 / B10 同一进程形态的真实退出码）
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
# B10 同口径：canary 违规样本必须被检出（守卫 OFF 向，非空转证明）
# ---------------------------------------------------------------------------
def _canary_failures() -> tuple[list[str], set[str]]:
    with tempfile.TemporaryDirectory(prefix="smartquery-canary-test-") as tmp:
        canary_root = MODULE.build_canary_root(Path(tmp))
        failures = MODULE.collect_failures(canary_root, git_checks=False)
    fingerprints = {item.split("]", 1)[0].lstrip("[") for item in failures}
    return failures, fingerprints


def test_canary_violations_detected_not_noop() -> None:
    failures, _ = _canary_failures()
    assert failures, "canary 违规样本未被检出 = 断言空转（脚本缺陷）"


def test_canary_covers_all_expected_partitions() -> None:
    """违规骨架应覆盖全部 15 个断言分区（覆盖面下限，防止样本退化）。"""
    _, fingerprints = _canary_failures()
    for prefix in MODULE.CANARY_EXPECTED_FINGERPRINTS:
        assert any(fp.startswith(prefix) for fp in fingerprints), f"canary 未覆盖分区 {prefix}"


def test_canary_point_banned_dependency_and_skill_surface() -> None:
    """点名违规：违禁依赖与技能执行面词汇（红线 3）必须被精确检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("SQM-B02") for fp in fingerprints)
    assert any(fp.startswith("SQM-G07") for fp in fingerprints)


def test_canary_point_ask_entry_and_wire_leak() -> None:
    """点名违规：自然语言提问入口（K3）与线格式字段名泄漏必须被精确检出。"""
    _, fingerprints = _canary_failures()
    assert any(fp.startswith("SQM-H08") for fp in fingerprints)
    assert any(fp.startswith("SQM-P16") for fp in fingerprints)


# ---------------------------------------------------------------------------
# 规则函数正反例（不误报 / 不漏报）
# ---------------------------------------------------------------------------
def test_off_palette_hex_positive_and_negative() -> None:
    assert MODULE.find_off_palette_hex("color: #FF6B00;") == {"#FF6B00"}
    assert MODULE.find_off_palette_hex("color: var(--jty-primary); /* #155EEF */") == set()


def test_bad_jty_names_positive_and_negative() -> None:
    assert MODULE.find_bad_jty_names("var(--jty-topbar)") == {"--jty-topbar"}
    assert MODULE.find_bad_jty_names("var(--jty-primary) var(--jty-nav-deep)") == set()


def test_font_violations_positive_and_negative() -> None:
    assert "text-xs" in MODULE.find_font_violations('p { font-size: 12px } .a { } text-xs')
    assert MODULE.find_font_violations("text-sm text-[13px] font-size: 14px") == []
    assert MODULE.find_font_violations("font-size: 0.8rem") != []


def test_ui_term_hits_positive_and_negative() -> None:
    hits = MODULE.find_ui_term_hits("调用接口 结果集 event_time safe_sql")
    assert any("接口" in hit for hit in hits)
    assert any("safe_sql" in hit for hit in hits)
    # 驼峰连写合法标识符不误报（validateQuery / onValidate）
    assert MODULE.find_ui_term_hits("onValidate={handleValidate} validateQuery(x)") == []
    # 独立技术词 validate 必须命中（不漏报）
    assert any("validate" in hit for hit in MODULE.find_ui_term_hits('label = "validate"'))


def test_ask_entry_hits_positive_and_negative() -> None:
    assert MODULE.find_ask_entry_hits("fetch('/ext-api/v1/smart-query/ask')") != []
    assert MODULE.find_ask_entry_hits("fetch('/ext-api/v1/smart-query/validate')") == []
    assert MODULE.find_ask_entry_hits('const label = "validate"') == []


def test_fetch_prefix_positive_and_negative() -> None:
    rel_layer = "apps/smart-query-ui/src/lib/api.ts"
    rel_other = "apps/smart-query-ui/src/components/QueryPanel.tsx"
    # 出入口层：恰等于前缀的 BASE 常量与 /validate 端点均合法
    assert MODULE.check_fetch_prefix("const BASE = '/ext-api/v1/smart-query';", rel_layer) == []
    assert MODULE.check_fetch_prefix("fetch('/ext-api/v1/smart-query/validate')", rel_layer) == []
    # 出入口层：他域路径违规
    assert MODULE.check_fetch_prefix("fetch('/ext-api/v1/other/list')", rel_layer) != []
    # 组件层：任何技术路径违规
    assert MODULE.check_fetch_prefix("fetch('/ext-api/v1/smart-query/validate')", rel_other) != []


def test_wire_field_leak_positive_and_negative() -> None:
    assert MODULE.check_wire_field_leak("x.violations.map() safe_sql") == ["violations", "safe_sql"]
    assert MODULE.check_wire_field_leak("const reasons: string[] = [];") == []


def test_denied_texts_missing_detection() -> None:
    assert MODULE.check_denied_texts("") != []
    full = "无权访问\n您没有权限使用安全问数，请联系管理员开通"
    assert MODULE.check_denied_texts(full) == []


# ---------------------------------------------------------------------------
# F3：401（未登录）与 403（无权限）分别处理
# ---------------------------------------------------------------------------
def test_unauthenticated_texts_missing_detection() -> None:
    """401 固定中文提示缺失必须被检出，且与 403 文案互不相同。"""
    assert MODULE.check_unauthenticated_texts("") != []
    full = "登录已失效\n请返回工作台重新登录后再使用本页面"
    assert MODULE.check_unauthenticated_texts(full) == []
    assert MODULE.UNAUTHENTICATED_REQUIRED_TEXTS != MODULE.DENIED_REQUIRED_TEXTS


def test_auth_kind_separation_positive_and_negative() -> None:
    """401 必须映射为 unauthenticated、403 必须映射为 denied，且不得交叉。"""
    ok_401 = "if (status === 401) {\n    return new ApiError('unauthenticated', X);\n  }"
    ok_403 = "if (status === 403) {\n    return new ApiError('denied', X);\n  }"
    assert MODULE.AUTH_401_OK_RE.search(ok_401) is not None
    assert MODULE.AUTH_403_OK_RE.search(ok_403) is not None
    # 401 不得映射为 denied
    wrong_401 = "if (status === 401) {\n    return new ApiError('denied', X);\n  }"
    assert MODULE.AUTH_401_OK_RE.search(wrong_401) is None
    assert MODULE.AUTH_401_WRONG_RE.search(wrong_401) is not None
    # 403 不得映射为 unauthenticated
    wrong_403 = "if (status === 403) {\n    return new ApiError('unauthenticated', X);\n  }"
    assert MODULE.AUTH_403_OK_RE.search(wrong_403) is None
    assert MODULE.AUTH_403_WRONG_RE.search(wrong_403) is not None


# ---------------------------------------------------------------------------
# F4：占位示例为被裁决的合法 SQL 示例；技术术语扫描对该示例逐字定点豁免
# ---------------------------------------------------------------------------
def test_sanctioned_placeholder_exempt_but_others_not() -> None:
    """被裁决的占位示例不触发术语扫描；其余视图名 / 蛇形命名仍零容忍。"""
    assert MODULE.find_ui_term_hits(f"const p = '{MODULE.SANCTIONED_PLACEHOLDER_EXAMPLE}';") == []
    # 其他视图名仍被检出
    other = "const p = 'SELECT x FROM v_jty_other_table GROUP BY dept_id';"
    hits = MODULE.find_ui_term_hits(other)
    assert any("v_jty_" in hit for hit in hits)
    assert any("蛇形命名" in hit for hit in hits)
    # 旧自然语言占位示例本身不含技术词，但组件层不得再残留（由 SQM-Q17 断言）
    assert MODULE.OLD_NL_PLACEHOLDER != MODULE.SANCTIONED_PLACEHOLDER_EXAMPLE
