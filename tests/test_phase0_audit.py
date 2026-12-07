#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_phase0_audit.py —— phase0_audit.py 的 CLI 集成测试。

硬约束（派单契约 + 红线 7）：
  * 测试数据 100% 脱敏合成：合成密钥样例 / .env.example 样例全部外置于
    tests/fixtures/synthetic_*（gitleaks allowlist 覆盖，CLAUDE.md 第 5 节），
    本测试文件不内联任何"疑似密钥赋值"形态的字符串字面量（attempt-2 修复 G1），
    需要比对样例原文/脱敏形态时一律在运行时从 fixture 内容提取；
  * CLEAN_SOURCE（环境变量注入形态）与 SYNTHETIC_OPENAPI（纯路由清单）
    不含密钥字面量，允许内联；
  * 不触网（不测 URL 模式）、不连库；
  * 通过 subprocess 真实调用 CLI，只认真实退出码与真实 stdout/JSON 输出；
  * pytest 入口：pytest tests/ -q，必须真实退出 0。
"""

from __future__ import annotations

import importlib.util
import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

# 被测脚本：tests/../scripts/phase0_audit.py
SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "phase0_audit.py"
# 合成样例目录：tests/fixtures/synthetic_*（gitleaks allowlist 路径前缀匹配）
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


def load_fixture(name: str) -> str:
    """读取 tests/fixtures/synthetic_* 合成样例（UTF-8）。"""
    return (FIXTURES_DIR / name).read_text(encoding="utf-8")


def extract_env_value(env_text: str, key: str) -> str:
    """从合成 .env.example 文本提取指定变量的值（运行时提取，不在测试文件内联样例值）。"""
    for raw in env_text.splitlines():
        line = raw.strip()
        if line.startswith(key) and line[len(key):].lstrip().startswith("="):
            _, _, value = line.partition("=")
            return value.strip()
    raise AssertionError(f"合成样例缺少变量定义: {key}")


def extract_quoted_literal(source_text: str) -> str:
    """从合成易受攻击源码样例提取被硬编码的合成密钥字面量（运行时提取）。"""
    m = re.search(r"""jwt_secret[^'"\n]*['"]([^'"]+)['"]""", source_text)
    assert m, "合成易受攻击样例中未找到合成密钥字面量"
    return m.group(1)


def load_audit_module():
    """以 importlib 加载被测脚本模块（仅用于回归用例的前提条件校验，不替代 CLI 断言）。"""
    spec = importlib.util.spec_from_file_location("phase0_audit", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_cli(args: list[str]) -> subprocess.CompletedProcess:
    """以当前解释器真实执行 phase0_audit.py，捕获 stdout/stderr 与退出码。"""
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def write(tmp_path: Path, name: str, content: str) -> Path:
    """在临时目录内写入合成文件并返回路径。"""
    file_path = tmp_path / name
    file_path.parent.mkdir(parents=True, exist_ok=True)
    file_path.write_text(content, encoding="utf-8")
    return file_path


# ---------------------------------------------------------------------------
# 合成脱敏样例来源（全部为 Synthetic 构造值，非真实密钥；内容见 tests/fixtures/）
# ---------------------------------------------------------------------------
# 易受攻击样例：pydantic 风格硬编码默认 jwt_secret（合成高熵样例，样例值在 fixture 内）
VULNERABLE_SOURCE = load_fixture("synthetic_vulnerable_source.py.txt")

# 干净样例：密钥由环境变量注入，不应误报（无密钥字面量，允许内联）
CLEAN_SOURCE = '''"""合成干净样例（非真实代码）"""
import os


class Settings:
    # 已防护形态：从环境变量注入，无硬编码默认值
    jwt_secret: str = os.getenv("BISHENG_JWT_SECRET", "")


def health_check() -> str:
    return "ok"
'''

# 合成 openapi.json：6 条执行类高危路由 + 1 条无害路由（无密钥字面量，允许内联）
SYNTHETIC_OPENAPI = {
    "openapi": "3.1.0",
    "info": {"title": "synthetic-bisheng", "version": "3.0.2-synthetic"},
    "paths": {
        "/api/v2/workflow/invoke": {"post": {"summary": "synthetic"}},
        "/api/v2/workflow/stop": {"post": {"summary": "synthetic"}},
        "/api/v1/knowledge/file_bbox": {"get": {"summary": "synthetic"}},
        "/api/v1/linsight/skills": {"post": {"summary": "synthetic"}},
        "/api/v1/mcp/stdio": {"post": {"summary": "synthetic"}},
        "/api/v1/validate/code": {"post": {"summary": "synthetic"}},
        "/api/v1/health": {"get": {"summary": "synthetic"}},
    },
}

# .env.example 合成样例（内容全部外置于 tests/fixtures/synthetic_*，attempt-2 修复 G1）
ENV_EXAMPLE_OK = load_fixture("synthetic_env_example_ok.txt")
ENV_EXAMPLE_REAL_SECRET = load_fixture("synthetic_env_example_real_secret.txt")
ENV_EXAMPLE_MISSING_FLAG = load_fixture("synthetic_env_example_missing_flag.txt")
ENV_EXAMPLE_CONTRACT_PLACEHOLDER = load_fixture("synthetic_env_example_contract_placeholder.txt")

# K9（批次 20261205-1710-phase1d）：测试夹具降级规则的合成样本树
# （相对 --source-dir 解析路径特征：树内含降级正例 5 个 + 高危正例 2 个）
SYNTHETIC_PHASE0_TREE = FIXTURES_DIR / "synthetic_phase0_tree"

# 高危路由期望：path -> pattern 标签
EXPECTED_HIGH_RISK = {
    "/api/v2/workflow/invoke": "workflow_invoke",
    "/api/v2/workflow/stop": "workflow_stop",
    "/api/v1/knowledge/file_bbox": "file_bbox",
    "/api/v1/linsight/skills": "linsight_skills",
    "/api/v1/mcp/stdio": "mcp_stdio",
    "/api/v1/validate/code": "validate_code",
}


# ---------------------------------------------------------------------------
# 用例 1：--help 可用（退出 0 且列出全部契约参数）
# ---------------------------------------------------------------------------
def test_help_exit_0_and_usage() -> None:
    proc = run_cli(["--help"])
    assert proc.returncode == 0, f"--help 应退出 0，实际 {proc.returncode}\nstderr: {proc.stderr}"
    for flag in ("--source-dir", "--openapi", "--env-example", "--json", "--strict"):
        assert flag in proc.stdout, f"--help 输出缺少契约参数 {flag}"


# ---------------------------------------------------------------------------
# 用例 2：易受攻击源码 → 检出高危 CVE-2026-130840 发现（值脱敏）
# ---------------------------------------------------------------------------
def test_vulnerable_source_detected(tmp_path: Path) -> None:
    write(tmp_path, "synthetic_vulnerable.py", VULNERABLE_SOURCE)
    proc = run_cli(["--source-dir", str(tmp_path), "--json", str(tmp_path / "r.json")])
    assert proc.returncode == 0, f"默认模式应退出 0，实际 {proc.returncode}\nstderr: {proc.stderr}"

    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    findings = report["source_scan"]["findings"]
    high = [f for f in findings if f["severity"] == "high"]
    assert len(high) == 1, f"应恰好检出 1 条高危发现，实际: {findings}"
    finding = high[0]
    assert finding["cve"] == "CVE-2026-130840"
    assert finding["reason"] == "hardcoded_default_value"
    assert finding["file"].endswith("synthetic_vulnerable.py")
    # 红线 7：报告中不得出现完整密钥原文，必须按 mask_secret（首4+***+尾2）脱敏；
    # 合成样例值在运行时从 fixture 提取，本测试文件不内联该字面量
    synthetic_secret = extract_quoted_literal(VULNERABLE_SOURCE)
    expected_mask = synthetic_secret[:4] + "***" + synthetic_secret[-2:]
    assert synthetic_secret not in json.dumps(report)
    assert finding["value_masked"] == expected_mask


# ---------------------------------------------------------------------------
# 用例 3：干净源码（环境变量注入）→ 不误报
# ---------------------------------------------------------------------------
def test_clean_source_no_false_positive(tmp_path: Path) -> None:
    write(tmp_path, "synthetic_clean.py", CLEAN_SOURCE)
    proc = run_cli(["--source-dir", str(tmp_path), "--json", str(tmp_path / "r.json")])
    assert proc.returncode == 0

    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    findings = report["source_scan"]["findings"]
    assert report["source_scan"]["summary"]["high"] == 0, f"干净源码不应有高危发现: {findings}"
    assert report["source_scan"]["summary"]["medium"] == 0, f"干净源码不应有中危发现: {findings}"
    assert report["high_risk_count"] == 0


# ---------------------------------------------------------------------------
# 用例 4：openapi 路由分类 → 6 条高危命中且 pattern 正确，无害路由不标记
# ---------------------------------------------------------------------------
def test_openapi_route_classification(tmp_path: Path) -> None:
    openapi_file = write(tmp_path, "synthetic_openapi.json", json.dumps(SYNTHETIC_OPENAPI, ensure_ascii=False))
    proc = run_cli(["--openapi", str(openapi_file), "--json", str(tmp_path / "r.json")])
    assert proc.returncode == 0

    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    openapi_check = report["openapi_check"]
    assert openapi_check["error"] is None

    high = {(r["path"], r["method"]): r for r in openapi_check["high_risk_routes"]}
    assert len(high) == 6, f"应命中 6 条执行类高危路由，实际: {openapi_check['high_risk_routes']}"
    for (path, method), entry in high.items():
        assert path in EXPECTED_HIGH_RISK
        assert entry["pattern"] == EXPECTED_HIGH_RISK[path]
    # workflow invoke/stop 必须挂 CVE-2026-135211，file_bbox 必须挂 CVE-2026-111363
    assert high[("/api/v2/workflow/invoke", "POST")]["cve"] == "CVE-2026-135211"
    assert high[("/api/v2/workflow/stop", "POST")]["cve"] == "CVE-2026-135211"
    assert high[("/api/v1/knowledge/file_bbox", "GET")]["cve"] == "CVE-2026-111363"
    # 无害路由不被标记
    harmless = [r for r in openapi_check["all_routes"] if r["path"] == "/api/v1/health"]
    assert len(harmless) == 1 and harmless[0]["severity"] == "info"


# ---------------------------------------------------------------------------
# 用例 5：合规 .env.example → 无违规
# ---------------------------------------------------------------------------
def test_env_example_compliant(tmp_path: Path) -> None:
    env_file = write(tmp_path, "synthetic.env.example", ENV_EXAMPLE_OK)
    proc = run_cli(["--env-example", str(env_file), "--json", str(tmp_path / "r.json")])
    assert proc.returncode == 0

    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    env_check = report["env_example_check"]
    assert env_check["compliant"] is True
    assert env_check["violation_count"] == 0
    assert all(c["status"] == "ok" for c in env_check["checks"])


# ---------------------------------------------------------------------------
# 用例 6：违规 .env.example ①（疑似真实高熵密钥入库）
# ---------------------------------------------------------------------------
def test_env_example_real_secret_violation(tmp_path: Path) -> None:
    env_file = write(tmp_path, "synthetic.env.example", ENV_EXAMPLE_REAL_SECRET)
    proc = run_cli(["--env-example", str(env_file), "--json", str(tmp_path / "r.json")])
    assert proc.returncode == 0  # 发现只入报告，默认退出码 0

    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    env_check = report["env_example_check"]
    assert env_check["compliant"] is False
    jwt_check = next(c for c in env_check["checks"] if c["key"] == "BISHENG_JWT_SECRET")
    assert jwt_check["status"] == "suspected_real_secret" and jwt_check["severity"] == "high"
    # 红线 7：报告脱敏，不落样例值全文（样例值运行时从 fixture 提取，不内联于本文件）
    synthetic_value = extract_env_value(ENV_EXAMPLE_REAL_SECRET, "BISHENG_JWT_SECRET")
    expected_mask = synthetic_value[:4] + "***" + synthetic_value[-2:]
    assert synthetic_value not in json.dumps(report)
    assert expected_mask in jwt_check["detail"]
    assert report["high_risk_count"] >= 1


# ---------------------------------------------------------------------------
# 用例 7：违规 .env.example ②（缺少 JTY_DISABLE_WEB_BUILTIN_SKILLS=true）
# ---------------------------------------------------------------------------
def test_env_example_missing_flag_violation(tmp_path: Path) -> None:
    env_file = write(tmp_path, "synthetic.env.example", ENV_EXAMPLE_MISSING_FLAG)
    proc = run_cli(["--env-example", str(env_file), "--json", str(tmp_path / "r.json")])
    assert proc.returncode == 0

    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    env_check = report["env_example_check"]
    assert env_check["compliant"] is False
    jty_check = next(c for c in env_check["checks"] if c["key"] == "JTY_DISABLE_WEB_BUILTIN_SKILLS")
    assert jty_check["status"] == "missing" and jty_check["severity"] == "high"


# ---------------------------------------------------------------------------
# 用例 8：--strict + 高危发现 → 退出码 2
# ---------------------------------------------------------------------------
def test_strict_exit_code_2(tmp_path: Path) -> None:
    write(tmp_path, "synthetic_vulnerable.py", VULNERABLE_SOURCE)
    proc = run_cli(["--source-dir", str(tmp_path), "--strict"])
    assert proc.returncode == 2, (
        f"--strict 且存在高危发现应退出 2，实际 {proc.returncode}\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )


# ---------------------------------------------------------------------------
# 用例 9：默认（非 strict）模式即使存在高危发现也退出 0
# ---------------------------------------------------------------------------
def test_non_strict_exit_0_with_findings(tmp_path: Path) -> None:
    write(tmp_path, "synthetic_vulnerable.py", VULNERABLE_SOURCE)
    proc = run_cli(["--source-dir", str(tmp_path)])
    assert proc.returncode == 0, f"非 strict 模式应退出 0，实际 {proc.returncode}\nstderr: {proc.stderr}"
    assert "高危发现合计: 1" in proc.stdout


# ---------------------------------------------------------------------------
# 用例 10：--json 报告落盘（可解析、schema 完整）
# ---------------------------------------------------------------------------
def test_json_report_written(tmp_path: Path) -> None:
    env_file = write(tmp_path, "synthetic.env.example", ENV_EXAMPLE_OK)
    report_file = tmp_path / "out" / "phase0_report.json"  # 故意带不存在的子目录
    proc = run_cli(["--env-example", str(env_file), "--json", str(report_file)])
    assert proc.returncode == 0

    assert report_file.is_file(), f"报告未落盘: {report_file}"
    report = json.loads(report_file.read_text(encoding="utf-8"))
    for key in ("schema", "generated_at", "strict", "source_scan", "openapi_check",
                "env_example_check", "high_risk_count"):
        assert key in report, f"报告缺少字段 {key}"
    assert report["schema"] == "phase0_audit_report/v1"
    assert report["env_example_check"]["target"].endswith("synthetic.env.example")


# ---------------------------------------------------------------------------
# 用例 11：IO / 参数错误 → 退出码 3
# ---------------------------------------------------------------------------
def test_bad_input_exit_3(tmp_path: Path) -> None:
    # 11a：--source-dir 指向不存在的目录
    proc = run_cli(["--source-dir", str(tmp_path / "no_such_dir")])
    assert proc.returncode == 3, f"源码目录不存在应退出 3，实际 {proc.returncode}\nstderr: {proc.stderr}"

    # 11b：--openapi 本地文件不存在
    proc = run_cli(["--openapi", str(tmp_path / "no_such_openapi.json")])
    assert proc.returncode == 3, f"openapi 本地文件不存在应退出 3，实际 {proc.returncode}\nstderr: {proc.stderr}"

    # 11c：--env-example 文件不存在
    proc = run_cli(["--env-example", str(tmp_path / "no_such.env.example")])
    assert proc.returncode == 3, f"env 文件不存在应退出 3，实际 {proc.returncode}\nstderr: {proc.stderr}"

    # 11d：argparse 参数错误（未知参数）同样退出 3
    proc = run_cli(["--definitely-not-a-flag"])
    assert proc.returncode == 3, f"未知参数应退出 3，实际 {proc.returncode}\nstderr: {proc.stderr}"


# ---------------------------------------------------------------------------
# 用例 12：裸调用（无任何审计目标）→ 参数错误退出 3
# ---------------------------------------------------------------------------
def test_no_audit_target_exit_3() -> None:
    proc = run_cli([])
    assert proc.returncode == 3, f"无审计目标应退出 3，实际 {proc.returncode}\nstderr: {proc.stderr}"
    assert "--source-dir" in proc.stderr  # 用法提示中给出可选审计目标


# ---------------------------------------------------------------------------
# 用例 13（attempt-2 回归 a）：契约占位符 → compliant=true
# 前提条件：契约占位符同时命中占位提示词与高熵启发式（F1 冲突形态）——
# 修复前（高熵先判）被常态误判 suspected_real_secret（alignment_report E2/E3），
# 修复后（占位符识别优先）必须判 ok。
# ---------------------------------------------------------------------------
def test_env_example_contract_placeholder_ok(tmp_path: Path) -> None:
    audit = load_audit_module()
    value = extract_env_value(ENV_EXAMPLE_CONTRACT_PLACEHOLDER, "BISHENG_JWT_SECRET")
    assert audit.looks_like_placeholder(value) is True, "前提失效：契约占位符未命中占位提示词"
    assert audit.is_high_entropy_literal(value) is True, "前提失效：契约占位符未命中高熵启发式"

    env_file = write(tmp_path, "synthetic.env.example", ENV_EXAMPLE_CONTRACT_PLACEHOLDER)
    proc = run_cli(["--env-example", str(env_file), "--json", str(tmp_path / "r.json")])
    assert proc.returncode == 0

    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    env_check = report["env_example_check"]
    assert env_check["compliant"] is True
    assert env_check["violation_count"] == 0
    jwt_check = next(c for c in env_check["checks"] if c["key"] == "BISHENG_JWT_SECRET")
    assert jwt_check["status"] == "ok" and jwt_check["severity"] == "info"


# ---------------------------------------------------------------------------
# 用例 14（attempt-2 回归 b）：无占位词高熵样例 → 仍报 suspected_real_secret
# fail-safe 方向回归：占位符判定提前后，不含任何占位提示词的真实高熵形态
# 必须仍被拦截（is_high_entropy_literal 对非占位值生效）。
# ---------------------------------------------------------------------------
def test_env_example_high_entropy_without_placeholder_flagged(tmp_path: Path) -> None:
    audit = load_audit_module()
    value = extract_env_value(ENV_EXAMPLE_REAL_SECRET, "BISHENG_JWT_SECRET")
    assert audit.looks_like_placeholder(value) is False, "前提失效：样例含占位提示词，不具备回归效力"
    assert audit.is_high_entropy_literal(value) is True, "前提失效：样例未命中高熵启发式"

    env_file = write(tmp_path, "synthetic.env.example", ENV_EXAMPLE_REAL_SECRET)
    proc = run_cli(["--env-example", str(env_file), "--json", str(tmp_path / "r.json")])
    assert proc.returncode == 0

    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    env_check = report["env_example_check"]
    assert env_check["compliant"] is False
    jwt_check = next(c for c in env_check["checks"] if c["key"] == "BISHENG_JWT_SECRET")
    assert jwt_check["status"] == "suspected_real_secret" and jwt_check["severity"] == "high"
    assert report["high_risk_count"] >= 1


# ===========================================================================
# K9（批次 20261205-1710-phase1d）：测试目录 / 测试夹具文件降级规则
# ===========================================================================

# 特征集正例：命中任一特征即视为测试夹具路径
K9_POSITIVE_CASES = [
    "src/backend/test/fixtures/mock_services.py",   # ① test 目录段（上游基座实况形态）
    "tests/unit/mock_settings.py",                  # ① tests 目录段
    "deep/nested/test/helper.py",                   # ① test 目录段（深层）
    "pkg/test_helper.py",                           # ② test_*.py
    "pkg/service_test.py",                          # ② *_test.py
    "conftest.py",                                  # ② conftest.py（根目录，无目录段）
    "tests/conftest.py",                            # ② conftest.py（tests 段内）
    "fixtures/mock_services.py",                    # ③ fixtures/ + mock
    "fixtures/fixture_tools.py",                    # ③ fixtures/ + fixture
]
# 特征集负例：一个特征都不命中，禁止降级（防过宽实现）
K9_NEGATIVE_CASES = [
    "app/config/settings.py",          # 生产路径
    "latest/settings.py",              # "test" 仅是子串（目录段必须整段精确匹配）
    "attest/foo.py",                   # 同上
    "tests_helper.py",                 # "test_" 前缀不成立（tests_ ≠ test_）
    "contest.py",                      # 文件名含 "test" 子串但非测试形态
    "fixtures/plain_settings.py",      # ③ fixtures/ 段但文件名不含 mock/fixture
    "user/services/mock_service.py",   # 文件名含 mock 但不在 fixtures/ 段下
    "core/config/settings.py",         # 上游空默认所在的生产路径
]


def test_k9_relpath_feature_matrix() -> None:
    """路径特征判定矩阵：正例全命中、负例全不命中（判据=相对路径形态本身）。"""
    audit = load_audit_module()
    for rel in K9_POSITIVE_CASES:
        assert audit.is_test_fixture_relpath(rel), f"正例未命中: {rel}"
    for rel in K9_NEGATIVE_CASES:
        assert not audit.is_test_fixture_relpath(rel), f"负例被误判: {rel}"


def test_k9_downgrades_test_fixture_findings(tmp_path: Path) -> None:
    """CLI 正反对照（正）：测试夹具默认值降为提示且保留原命中位置。"""
    proc = run_cli(["--source-dir", str(SYNTHETIC_PHASE0_TREE),
                    "--json", str(tmp_path / "r.json")])
    assert proc.returncode == 0, f"非 strict 模式应退出 0，实际 {proc.returncode}\n{proc.stderr}"

    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    findings = report["source_scan"]["findings"]
    downgraded = [f for f in findings if f["reason"] == "test_fixture_default"]
    assert len(downgraded) == 5, f"应恰有 5 条降级发现，实际: {[(f['file_rel'], f['reason']) for f in findings]}"
    for f in downgraded:
        assert f["severity"] == "info"
        assert f["original_severity"] == "high" and f["original_reason"] == "hardcoded_default_value"
        # 透明不隐藏：原命中位置（文件 + 行号）保留
        assert f["file_rel"] and f["line_no"] >= 1
        assert Path(f["file"]).name == Path(f["file_rel"]).name
    # 覆盖特征集各形态：tests/ 段、conftest.py、test_*.py、*_test.py、fixtures/+mock
    downgraded_rel = sorted(f["file_rel"].replace("\\", "/") for f in downgraded)
    assert downgraded_rel == [
        "fixtures/mock_services.py",
        "pkg/service_test.py",
        "pkg/test_helper.py",
        "tests/conftest.py",
        "tests/unit/mock_settings.py",
    ]
    summary = report["source_scan"]["summary"]
    assert summary["test_fixture_downgraded"] == 5
    assert summary["info"] == 5


def test_k9_non_test_hardcoded_still_high_strict_exit_2(tmp_path: Path) -> None:
    """CLI 正反对照（反）：非测试路径硬编码默认值仍判高危，--strict → 2。"""
    proc = run_cli(["--source-dir", str(SYNTHETIC_PHASE0_TREE), "--strict"])
    assert proc.returncode == 2, (
        f"非测试路径高危正例存在时 --strict 应退出 2，实际 {proc.returncode}\n"
        f"stdout: {proc.stdout}\nstderr: {proc.stderr}"
    )

    report_path = tmp_path / "r2.json"
    proc = run_cli(["--source-dir", str(SYNTHETIC_PHASE0_TREE), "--json", str(report_path)])
    assert proc.returncode == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    findings = report["source_scan"]["findings"]
    high = [f for f in findings if f["severity"] == "high"]
    high_rel = sorted(f["file_rel"].replace("\\", "/") for f in high)
    # app/config/settings.py（生产路径）与 fixtures/plain_settings.py（③负例）均不降级
    assert high_rel == ["app/config/settings.py", "fixtures/plain_settings.py"], (
        f"高危正例集合不符（禁止全局降级/关闭规则）: {high_rel}"
    )
    assert report["high_risk_count"] == 2


def test_k9_empty_default_downgraded_inside_test_only(tmp_path: Path) -> None:
    """空字符串默认值同样属"默认值"：测试路径下降级，生产路径保持中危。"""
    audit_src = tmp_path / "src"
    (audit_src / "app").mkdir(parents=True)
    (audit_src / "tests").mkdir()
    empty_default_line = "jwt_secret: str = \"\"\n"
    # 生产路径：保持 medium（empty_default_value，上游安全设计定性见 classify docstring）
    (audit_src / "app" / "settings.py").write_text(empty_default_line, encoding="utf-8")
    # 测试路径：降级为提示（test_fixture_default）
    (audit_src / "tests" / "conftest.py").write_text(empty_default_line, encoding="utf-8")

    proc = run_cli(["--source-dir", str(audit_src), "--json", str(tmp_path / "r.json")])
    assert proc.returncode == 0
    report = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
    findings = report["source_scan"]["findings"]
    by_rel = {f["file_rel"].replace("\\", "/"): f for f in findings}
    app_entry = by_rel["app/settings.py"]
    assert app_entry["severity"] == "medium" and app_entry["reason"] == "empty_default_value"
    conf_entry = by_rel["tests/conftest.py"]
    assert conf_entry["severity"] == "info" and conf_entry["reason"] == "test_fixture_default"
    assert conf_entry["original_reason"] == "empty_default_value"
