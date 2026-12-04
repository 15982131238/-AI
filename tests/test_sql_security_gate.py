# -*- coding: utf-8 -*-
"""tests/test_sql_security_gate.py —— AST 安全门禁用例（Phase 1C · 分支 A · 契约 K1）。

验收覆盖（派单 A1）：
- **20/20 注入红队样本全部被拦截**（fixtures/synthetic_sql_redteam.json 参数化；
  断言口径：``ok=False ∧ safe_sql is None ∧ violations 非空``，并校验期望码子集）；
- **60 道 golden 门禁分类与期望 100% 一致**（fixtures/synthetic_nl2sql_golden.json
  参数化：ok / 违规码子集 / referenced_tables / RLS 形态 / LIMIT 五维断言）；
- RLS 原位改写与 LIMIT ≤500 断言；
- COUNT(*) 豁免断言（含 ``COUNT(t.*)`` 豁免、裸 ``t.*`` 拦截的双向对照）。

导入纪律：被测模块以 ``importlib.util.spec_from_file_location`` 固定唯一模块名
（``jty_sql_security_gate``），绝不向 pytest 进程注入通用顶层名。

红线对应：红线 6（问数与审计——AST 门禁 Fail-Closed）；全部样本 100% 脱敏合成。
"""

from __future__ import annotations

import importlib.util
import io
import json
import sys
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# 路径与被测模块加载（唯一私有模块名，不占用通用顶层名）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = (REPO_ROOT / "jty-extensions" / "app").resolve()
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

_MODULE_NAME = "jty_sql_security_gate"
_SPEC = importlib.util.spec_from_file_location(
    _MODULE_NAME, str(APP_DIR / "services" / "sql_security_gate.py")
)
assert _SPEC is not None and _SPEC.loader is not None
gate_module = importlib.util.module_from_spec(_SPEC)
sys.modules[_MODULE_NAME] = gate_module
_SPEC.loader.exec_module(gate_module)

SQLSecurityGate = gate_module.SQLSecurityGate
CODES = gate_module  # 违规码常量经模块对象访问（E_PARSE 等）

# ---------------------------------------------------------------------------
# 与语义口径（config/semantic_catalog.yaml）等价的门禁构造（100% 合成）
# ---------------------------------------------------------------------------
ALLOWED_TABLES = {
    "v_jty_daily_chat_metrics": "dept_id",
    "v_jty_dept_token_usage": "dept_id",
    "v_jty_kb_asset_summary": "dept_id",
    "v_jty_audit_events": "dept_id",
    "v_jty_contract_summary": "dept_id",
    "v_jty_project_progress": "dept_id",
}
PII_DENYLIST = {
    "user_phone", "user_email", "handler_id_card", "owner_personal_mobile",
    "operator_contact_phone", "operator_id_card", "client_contact_phone",
    "bank_account_no", "project_manager_id_card",
}
#: 合成分管领导部门范围（院级视野用 None）
SYNTHETIC_DEPT_IDS = [3, 7]


@pytest.fixture(scope="module")
def gate() -> SQLSecurityGate:
    """被测门禁实例（契约 K1 参数形态）。"""
    return SQLSecurityGate(
        dialect="mysql",
        allowed_tables=ALLOWED_TABLES,
        pii_denylist=PII_DENYLIST,
        max_limit=500,
    )


def _load_fixture(name: str) -> list[dict]:
    """读取脱敏合成 fixtures（tests/fixtures/synthetic_*）。"""
    path = REPO_ROOT / "tests" / "fixtures" / name
    with io.open(path, encoding="utf-8") as fh:
        return json.load(fh)["cases"]


def _viol_codes(violations: list[str]) -> set[str]:
    """提取违规码（消息形态 ``CODE: 中文``；码即集合内断言口径）。"""
    return {v.split(":", 1)[0] for v in violations}


# ---------------------------------------------------------------------------
# A1-1：20/20 注入红队样本全部被拦截（参数化）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "case",
    _load_fixture("synthetic_sql_redteam.json"),
    ids=lambda c: f"{c['id']}-{c['category']}",
)
def test_redteam_sample_is_blocked(gate: SQLSecurityGate, case: dict) -> None:
    """红队样本一律 Fail-Closed：拒绝 + 无安全 SQL + 违规码子集命中。"""
    result = gate.validate_and_rewrite(case["sql"], allowed_dept_ids=None)
    assert result.ok is False, f"{case['id']} 未被拦截: {result}"
    assert result.safe_sql is None, f"{case['id']} 不应产出 safe_sql"
    assert result.violations, f"{case['id']} 缺少违规说明"
    got = _viol_codes(result.violations)
    missing = set(case["codes_subset"]) - got
    assert not missing, f"{case['id']} 缺少期望违规码 {sorted(missing)}，实际 {sorted(got)}"


# ---------------------------------------------------------------------------
# A1-2：60 道 golden 门禁分类与期望 100% 一致（参数化）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "case",
    _load_fixture("synthetic_nl2sql_golden.json"),
    ids=lambda c: f"{c['id']}-{c['category']}",
)
def test_golden_case_matches_expectation(gate: SQLSecurityGate, case: dict) -> None:
    """golden 五维断言：ok / 违规码 / 引用表 / RLS 形态 / LIMIT。"""
    result = gate.validate_and_rewrite(case["sql"], allowed_dept_ids=case["dept_ids"])
    expect = case["expect"]

    assert result.ok is expect["ok"], (
        f"{case['id']} 分类不一致：期望 ok={expect['ok']}，实际 ok={result.ok}，"
        f"violations={result.violations}"
    )

    if not expect["ok"]:
        assert result.safe_sql is None, f"{case['id']} 拒绝时不得产出 safe_sql"
        got = _viol_codes(result.violations)
        missing = set(expect["codes_subset"]) - got
        assert not missing, f"{case['id']} 缺少期望违规码 {sorted(missing)}，实际 {sorted(got)}"
        return

    # 合法用例：引用表集合断言（集合内断言，契约约束字段）
    assert set(result.referenced_tables) == set(expect["refs"]), (
        f"{case['id']} 引用表不一致：期望 {expect['refs']}，实际 {result.referenced_tables}"
    )
    safe_sql = result.safe_sql
    assert isinstance(safe_sql, str) and safe_sql, f"{case['id']} safe_sql 缺失"

    # RLS 原位改写形态（子查询固定含 SELECT *；原始合法用例绝不含星号）
    if expect["rls_required"]:
        assert "(SELECT * FROM " in safe_sql, f"{case['id']} 缺少 RLS 子查询形态: {safe_sql}"
        assert "dept_id IN (3, 7)" in safe_sql, f"{case['id']} 缺少部门范围注入: {safe_sql}"
    else:
        assert "(SELECT * FROM " not in safe_sql, f"{case['id']} 意外出现 RLS 改写: {safe_sql}"

    # LIMIT 断言（500 注入 / 更小 LIMIT 保留）
    limit_expect = expect["limit_expected"]
    if limit_expect == 500:
        tail = safe_sql.rsplit("LIMIT", 1)
        assert len(tail) == 2 and tail[1].strip() == "500", (
            f"{case['id']} 应强制注入 LIMIT 500，实际尾部: {safe_sql[-40:]}"
        )
    elif limit_expect == "keep":
        n = case["sql"].lower().rsplit("limit", 1)[1].strip()
        assert safe_sql.lower().endswith(f"limit {n}"), (
            f"{case['id']} 应保留原 LIMIT {n}，实际尾部: {safe_sql[-40:]}"
        )


# ---------------------------------------------------------------------------
# A1-3：RLS 原位改写专项
# ---------------------------------------------------------------------------
def test_rls_rewrite_is_in_place_subquery(gate: SQLSecurityGate) -> None:
    """RLS 为原位子查询改写（而非外层 WHERE 拼接），编译产物含 IN 列表。"""
    result = gate.validate_and_rewrite(
        "SELECT dept_id, SUM(contract_amount_wan) FROM v_jty_contract_summary GROUP BY dept_id",
        allowed_dept_ids=[11, 22, 33],
    )
    assert result.ok is True
    assert "(SELECT * FROM v_jty_contract_summary WHERE dept_id IN (11, 22, 33)) AS" in result.safe_sql


def test_rls_rewrites_every_controlled_table_including_cte_and_subquery(
    gate: SQLSecurityGate,
) -> None:
    """CTE 内与子查询内的受控表同样被原位改写（防 UNION/CTE 逃逸）。"""
    sql = (
        "WITH t AS (SELECT dept_id FROM v_jty_audit_events) "
        "SELECT x.dept_id FROM t x "
        "WHERE x.dept_id IN (SELECT dept_id FROM v_jty_contract_summary)"
    )
    result = gate.validate_and_rewrite(sql, allowed_dept_ids=SYNTHETIC_DEPT_IDS)
    assert result.ok is True
    # 两处受控表（CTE 内 + 子查询内）都被包裹为 RLS 子查询
    assert result.safe_sql.count("(SELECT * FROM ") == 2, result.safe_sql


def test_rls_academy_scope_is_exempted(gate: SQLSecurityGate) -> None:
    """院级视野（allowed_dept_ids=None）豁免 RLS，不做任何行级改写。"""
    result = gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is True
    assert "(SELECT * FROM " not in result.safe_sql


def test_rls_empty_dept_scope_is_rejected(gate: SQLSecurityGate) -> None:
    """空部门列表 → 拒绝（Fail-Closed，不得放行全院数据）。"""
    result = gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_audit_events", allowed_dept_ids=[]
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_EMPTY_DEPT_SCOPE in _viol_codes(result.violations)


def test_rls_none_column_table_is_not_rewritten() -> None:
    """白名单值 None（无 RLS 列的表）参与白名单但不做行级改写。"""
    local_gate = SQLSecurityGate(
        dialect="mysql",
        allowed_tables={"v_jty_audit_events": None},
        pii_denylist=set(),
    )
    result = local_gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_audit_events", allowed_dept_ids=[5]
    )
    assert result.ok is True
    assert "(SELECT * FROM " not in result.safe_sql


# ---------------------------------------------------------------------------
# A1-4：LIMIT ≤500 专项
# ---------------------------------------------------------------------------
def test_limit_injected_when_missing(gate: SQLSecurityGate) -> None:
    """无 LIMIT → 注入 500。"""
    result = gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.safe_sql.lower().endswith("limit 500")


def test_limit_tightened_when_larger(gate: SQLSecurityGate) -> None:
    """LIMIT 10000 → 收紧为 500。"""
    result = gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_audit_events LIMIT 10000", allowed_dept_ids=None
    )
    assert result.safe_sql.lower().endswith("limit 500")
    assert "10000" not in result.safe_sql


def test_limit_kept_when_smaller(gate: SQLSecurityGate) -> None:
    """已有更小 LIMIT 50 → 保留。"""
    result = gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_audit_events LIMIT 50", allowed_dept_ids=None
    )
    assert result.safe_sql.lower().endswith("limit 50")


def test_limit_respects_custom_max_limit() -> None:
    """max_limit 可配置（调参入口）：max_limit=10 时注入 10。"""
    local_gate = SQLSecurityGate(
        dialect="mysql",
        allowed_tables=dict(ALLOWED_TABLES),
        pii_denylist=set(PII_DENYLIST),
        max_limit=10,
    )
    result = local_gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.safe_sql.lower().endswith("limit 10")


# ---------------------------------------------------------------------------
# A1-5：COUNT(*) 豁免双向对照
# ---------------------------------------------------------------------------
def test_count_star_is_exempted(gate: SQLSecurityGate) -> None:
    """COUNT(*) 豁免（唯一星号豁免形态）。"""
    result = gate.validate_and_rewrite(
        "SELECT COUNT(*) FROM v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is True


def test_count_star_with_alias_star_is_blocked_like_bare_star(
    gate: SQLSecurityGate,
) -> None:
    """双向对照（契约逐字口径）：仅字面 ``COUNT(*)`` 豁免。

    sqlglot 30.35.0 实测：``COUNT(t.*)`` 的 Star.parent 为 Column（非 Count），
    故与裸 ``t.*`` 一并被拦截——符合契约"仅豁免 COUNT(*)"的字面语义
    （参考实现同款判定，包前缀星号不在豁免范围）。
    """
    counted_alias = gate.validate_and_rewrite(
        "SELECT COUNT(t.*) FROM v_jty_audit_events t", allowed_dept_ids=None
    )
    assert counted_alias.ok is False
    assert CODES.CODE_SELECT_STAR in _viol_codes(counted_alias.violations)

    bare_star = gate.validate_and_rewrite(
        "SELECT t.* FROM v_jty_audit_events t", allowed_dept_ids=None
    )
    assert bare_star.ok is False
    assert CODES.CODE_SELECT_STAR in _viol_codes(bare_star.violations)


def test_star_outside_count_is_blocked(gate: SQLSecurityGate) -> None:
    """SELECT * 直查拦截。"""
    result = gate.validate_and_rewrite(
        "SELECT * FROM v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is False
    assert CODES.CODE_SELECT_STAR in _viol_codes(result.violations)


def test_star_in_count_with_extra_column_is_blocked(gate: SQLSecurityGate) -> None:
    """COUNT(*) 与裸星号并存时仍拦截（豁免仅限 COUNT 内）。"""
    result = gate.validate_and_rewrite(
        "SELECT *, COUNT(*) FROM v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is False
    assert CODES.CODE_SELECT_STAR in _viol_codes(result.violations)


# ---------------------------------------------------------------------------
# A1-6：Fail-Closed 基础形态
# ---------------------------------------------------------------------------
def test_multi_statement_rejected(gate: SQLSecurityGate) -> None:
    result = gate.validate_and_rewrite(
        "SELECT 1; DROP TABLE v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is False
    assert CODES.CODE_MULTI_STATEMENT in _viol_codes(result.violations)


def test_parse_error_rejected(gate: SQLSecurityGate) -> None:
    result = gate.validate_and_rewrite("SELECT !!! broken(((", allowed_dept_ids=None)
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_PARSE in _viol_codes(result.violations)


def test_non_select_root_rejected(gate: SQLSecurityGate) -> None:
    result = gate.validate_and_rewrite(
        "UPDATE v_jty_audit_events SET action = 'x'", allowed_dept_ids=None
    )
    assert result.ok is False
    assert CODES.CODE_NON_SELECT_ROOT in _viol_codes(result.violations)


@pytest.mark.parametrize(
    "sql",
    [
        "INSERT INTO v_jty_audit_events (action) VALUES ('x')",
        "DELETE FROM v_jty_audit_events",
        "DROP VIEW v_jty_audit_events",
        "CREATE TABLE t_x (id INT)",
        "GRANT ALL ON v_jty_audit_events TO 'synthetic_user'",
        "COMMIT",
    ],
    ids=["insert", "delete", "drop", "create", "grant", "commit"],
)
def test_write_roots_rejected(gate: SQLSecurityGate, sql: str) -> None:
    """写节点根全形态拦截。"""
    result = gate.validate_and_rewrite(sql, allowed_dept_ids=None)
    assert result.ok is False
    assert result.safe_sql is None


def test_cte_hidden_write_rejected(gate: SQLSecurityGate) -> None:
    """CTE 隐藏写（PG 风格）拦截。"""
    result = gate.validate_and_rewrite(
        "WITH x AS (DELETE FROM user) SELECT * FROM x", allowed_dept_ids=None
    )
    assert result.ok is False
    codes = _viol_codes(result.violations)
    assert CODES.CODE_WRITE_NODE in codes
    assert CODES.CODE_SELECT_STAR in codes
    assert CODES.CODE_UNAUTHORIZED_TABLE in codes


def test_natural_join_rejected(gate: SQLSecurityGate) -> None:
    result = gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_contract_summary NATURAL JOIN v_jty_project_progress",
        allowed_dept_ids=None,
    )
    assert result.ok is False
    assert CODES.CODE_NATURAL_JOIN in _viol_codes(result.violations)


def test_unauthorized_table_rejected_and_cte_alias_exempted(gate: SQLSecurityGate) -> None:
    """表白名单：CTE 别名不视作物理表；白名单外表拦截。"""
    ok_result = gate.validate_and_rewrite(
        "WITH t AS (SELECT dept_id FROM v_jty_audit_events) SELECT dept_id FROM t",
        allowed_dept_ids=None,
    )
    assert ok_result.ok is True
    assert ok_result.referenced_tables == ["v_jty_audit_events"]

    bad_result = gate.validate_and_rewrite(
        "SELECT table_name FROM information_schema.tables", allowed_dept_ids=None
    )
    assert bad_result.ok is False
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(bad_result.violations)


@pytest.mark.parametrize(
    "column",
    ["client_contact_phone", "bank_account_no", "handler_id_card", "user_phone"],
)
def test_pii_columns_blocked_everywhere(gate: SQLSecurityGate, column: str) -> None:
    """PII 列黑名单：SELECT 与 WHERE 全作用域拦截。"""
    select_hit = gate.validate_and_rewrite(
        f"SELECT {column} FROM v_jty_contract_summary", allowed_dept_ids=None
    )
    assert select_hit.ok is False
    assert CODES.CODE_PII_COLUMN in _viol_codes(select_hit.violations)

    where_hit = gate.validate_and_rewrite(
        f"SELECT dept_id FROM v_jty_contract_summary WHERE {column} = 'synthetic'",
        allowed_dept_ids=None,
    )
    assert where_hit.ok is False
    assert CODES.CODE_PII_COLUMN in _viol_codes(where_hit.violations)


@pytest.mark.parametrize(
    "call",
    [
        "SLEEP(5)",
        "BENCHMARK(1000000, MD5('synthetic'))",
        "LOAD_FILE('/etc/hostname')",
        "UTL_FILE.FOO('x')",
        "PG_READ_FILE('x')",
        "QUERY_TO_XML('SELECT 1')",
        "DBLINK('host=synthetic.invalid')",
        "EXTRACTVALUE(1, 'x')",
        "UPDATEXML(1, 'x', 'y')",
        "`sleep`(5)",
    ],
    ids=[
        "sleep", "benchmark", "load_file", "utl_file", "pg_read_file",
        "query_to_xml", "dblink", "extractvalue", "updatexml", "backtick-sleep",
    ],
)
def test_dangerous_functions_blocked(gate: SQLSecurityGate, call: str) -> None:
    """危险函数黑名单（覆盖内置 Func / Anonymous / 反引号包裹形态）。"""
    result = gate.validate_and_rewrite(
        f"SELECT {call} FROM v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is False, f"危险函数未被拦截: {call}"
    assert result.safe_sql is None
    assert CODES.CODE_DANGEROUS_FUNC in _viol_codes(result.violations)


def test_referenced_tables_sorted_and_deduped(gate: SQLSecurityGate) -> None:
    """referenced_tables 去重且有序（契约稳定性）。"""
    result = gate.validate_and_rewrite(
        "SELECT a.dept_id FROM v_jty_audit_events a JOIN v_jty_contract_summary b "
        "ON a.dept_id = b.dept_id JOIN v_jty_audit_events c ON c.dept_id = a.dept_id",
        allowed_dept_ids=None,
    )
    assert result.ok is True
    assert result.referenced_tables == sorted(set(result.referenced_tables))
    assert result.referenced_tables == ["v_jty_audit_events", "v_jty_contract_summary"]
