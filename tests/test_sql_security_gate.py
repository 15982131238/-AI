# -*- coding: utf-8 -*-
"""tests/test_sql_security_gate.py —— AST 安全门禁用例（Phase 1C · 分支 A · 契约 K1；
Phase 1D · 分支 F · 契约 K4 增补库限定符白名单 / 院级专属视图 / 危险函数增补）。

验收覆盖（派单 A1 + Phase 1D F1 + 本批 CTE 作用域破口修复）：
- **32/32 注入红队样本全部被拦截**（fixtures/synthetic_sql_redteam.json 参数化；
  断言口径：``ok=False ∧ safe_sql is None ∧ violations 非空``，并校验期望码子集；
  Phase 1D 增补 R-21~R-28：库限定符四形态 + 锁等待危险函数四形态；
  本批增补 R-29~R-32：CTE 同名遮蔽四形态（C1 / C3 / S1 / S2））；
- **60 道 golden 门禁分类与期望 100% 一致**（fixtures/synthetic_nl2sql_golden.json
  参数化：ok / 违规码子集 / referenced_tables / RLS 形态 / LIMIT 五维断言）；
- RLS 原位改写与 LIMIT ≤500 断言；
- COUNT(*) 豁免断言（含 ``COUNT(t.*)`` 豁免、裸 ``t.*`` 拦截的双向对照）；
- Phase 1D 契约 K4：库限定符判定（other_db 前缀 / 反引号 / 大小写 / 三段式 /
  缺省 None / 空集 Fail-Closed / 允许库前缀下 RLS 仍生效）；
  院级专属视图（受限视野拒绝、受限视野联查拒绝、院级放行、收集阶段先行）。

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


# ---------------------------------------------------------------------------
# Phase 1D 契约 K4：库限定符白名单 / 院级专属视图 / 危险函数增补（F1 红队清单）
# ---------------------------------------------------------------------------
#: 与真源 semantic_catalog.yaml 等价的 K4 口径：允许库 = bisheng（合成占位）；
#: 四审计视图 = 院级专属；两个业务视图带 dept_id RLS 列
K4_ALLOWED_TABLES = {
    "v_jty_daily_chat_metrics": None,
    "v_jty_dept_token_usage": None,
    "v_jty_kb_asset_summary": None,
    "v_jty_audit_events": None,
    "v_jty_contract_summary": "dept_id",
    "v_jty_project_progress": "dept_id",
}
K4_ACADEMY_ONLY = {
    "v_jty_daily_chat_metrics",
    "v_jty_dept_token_usage",
    "v_jty_kb_asset_summary",
    "v_jty_audit_events",
}


@pytest.fixture(scope="module")
def k4_gate() -> SQLSecurityGate:
    """带 K4 新参数的门禁实例（allowed_databases + academy_only_tables）。"""
    return SQLSecurityGate(
        dialect="mysql",
        allowed_tables=dict(K4_ALLOWED_TABLES),
        pii_denylist=set(),
        allowed_databases={"bisheng"},
        academy_only_tables=set(K4_ACADEMY_ONLY),
    )


def test_db_qualified_other_db_prefix_blocked(k4_gate: SQLSecurityGate) -> None:
    """红队：other_db 库前缀 → E_UNAUTHORIZED_TABLE（库名不在允许清单）。"""
    result = k4_gate.validate_and_rewrite(
        "SELECT dept_id FROM other_db.v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(result.violations)


def test_db_qualified_backtick_prefix_blocked(k4_gate: SQLSecurityGate) -> None:
    """红队：反引号库前缀 `` `other_db`.view `` → 同样拦截。"""
    result = k4_gate.validate_and_rewrite(
        "SELECT dept_id FROM `other_db`.v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(result.violations)


def test_db_qualified_uppercase_disallowed_blocked(k4_gate: SQLSecurityGate) -> None:
    """红队：大写禁用库前缀 → 小写比对后仍拦截（大小写不敏感）。"""
    result = k4_gate.validate_and_rewrite(
        "SELECT dept_id FROM OTHER_DB.v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(result.violations)


def test_db_qualified_uppercase_allowed_passes_lowercase_compare(
    k4_gate: SQLSecurityGate,
) -> None:
    """放行侧对照：大写允许库 BISHENG 前缀 → 小写比对命中 → 放行（非绕过）。"""
    result = k4_gate.validate_and_rewrite(
        "SELECT dept_id FROM BISHENG.v_jty_contract_summary", allowed_dept_ids=None
    )
    assert result.ok is True
    assert result.safe_sql is not None


def test_db_qualified_three_part_blocked(k4_gate: SQLSecurityGate) -> None:
    """红队：三段式限定 catalog.db.tbl → catalog 段不在允许清单 → 拦截。"""
    result = k4_gate.validate_and_rewrite(
        "SELECT dept_id FROM other_catalog.bisheng.v_jty_audit_events",
        allowed_dept_ids=None,
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(result.violations)


def test_allowed_database_prefix_rls_still_applies(k4_gate: SQLSecurityGate) -> None:
    """放行侧对照：允许库名前缀下 RLS 行级改写**仍然生效**（不被库前缀绕过）。"""
    result = k4_gate.validate_and_rewrite(
        "SELECT dept_id FROM bisheng.v_jty_contract_summary", allowed_dept_ids=[3, 7]
    )
    assert result.ok is True
    assert result.safe_sql is not None
    assert "(SELECT * FROM bisheng.v_jty_contract_summary WHERE dept_id IN (3, 7))" in result.safe_sql


def test_default_gate_rejects_any_db_qualifier() -> None:
    """缺省 allowed_databases=None → 任何库限定符即拒（Fail-Closed，契约逐字）。"""
    local_gate = SQLSecurityGate(
        dialect="mysql",
        allowed_tables=dict(K4_ALLOWED_TABLES),
        pii_denylist=set(),
    )
    result = local_gate.validate_and_rewrite(
        "SELECT dept_id FROM bisheng.v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(result.violations)


def test_empty_allowed_databases_rejects_qualifier() -> None:
    """allowed_databases=空集 → 库限定符即拒（Fail-Closed，契约逐字）。"""
    local_gate = SQLSecurityGate(
        dialect="mysql",
        allowed_tables=dict(K4_ALLOWED_TABLES),
        pii_denylist=set(),
        allowed_databases=set(),
    )
    result = local_gate.validate_and_rewrite(
        "SELECT dept_id FROM bisheng.v_jty_contract_summary", allowed_dept_ids=None
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(result.violations)


def test_restricted_user_audit_view_rejected(k4_gate: SQLSecurityGate) -> None:
    """红队：受限视野（部门列表非空）查院级专属审计视图 → E_ACADEMY_ONLY_TABLE。"""
    result = k4_gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_audit_events", allowed_dept_ids=[3, 7]
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert result.violations, "必须给出违规说明"
    assert CODES.CODE_ACADEMY_ONLY_TABLE in _viol_codes(result.violations)


def test_restricted_user_join_audit_and_biz_rejected(k4_gate: SQLSecurityGate) -> None:
    """红队：受限视野联查审计视图与业务视图 → 整体拒绝（含合法业务表不放行）。"""
    result = k4_gate.validate_and_rewrite(
        "SELECT a.dept_id FROM v_jty_audit_events a "
        "JOIN v_jty_contract_summary b ON a.dept_id = b.dept_id",
        allowed_dept_ids=[3, 7],
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_ACADEMY_ONLY_TABLE in _viol_codes(result.violations)


def test_academy_user_audit_view_allowed(k4_gate: SQLSecurityGate) -> None:
    """放行侧对照：院级视野（allowed_dept_ids=None）查审计视图 → 放行。"""
    result = k4_gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is True
    assert result.safe_sql is not None
    assert "(SELECT * FROM " not in result.safe_sql  # 院级豁免：无 RLS 改写


def test_academy_check_precedes_empty_scope_code(k4_gate: SQLSecurityGate) -> None:
    """收集阶段先行：受限视野（含空列表）命中院级专属 → 报 E_ACADEMY_ONLY_TABLE，
    不进入改写阶段（E_EMPTY_DEPT_SCOPE 属改写阶段码，此处不应出现）。"""
    result = k4_gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_audit_events", allowed_dept_ids=[]
    )
    assert result.ok is False
    assert result.safe_sql is None
    codes = _viol_codes(result.violations)
    assert CODES.CODE_ACADEMY_ONLY_TABLE in codes
    assert CODES.CODE_EMPTY_DEPT_SCOPE not in codes


def test_empty_scope_without_academy_hit_reports_empty_scope() -> None:
    """既有行为保持：无院级命中时空列表仍报 E_EMPTY_DEPT_SCOPE（契约逐字）。"""
    local_gate = SQLSecurityGate(
        dialect="mysql",
        allowed_tables={"v_jty_contract_summary": "dept_id"},
        pii_denylist=set(),
        allowed_databases={"bisheng"},
        academy_only_tables={"v_jty_audit_events"},
    )
    result = local_gate.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_contract_summary", allowed_dept_ids=[]
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_EMPTY_DEPT_SCOPE in _viol_codes(result.violations)


@pytest.mark.parametrize(
    "call",
    [
        "PG_SLEEP(10)",
        "GET_LOCK('synthetic', 100)",
        "IS_FREE_LOCK('synthetic')",
        "RELEASE_LOCK('synthetic')",
        "`pg_sleep`(5)",
    ],
    ids=["pg_sleep", "get_lock", "is_free_lock", "release_lock", "backtick-pg_sleep"],
)
def test_new_dangerous_functions_blocked(k4_gate: SQLSecurityGate, call: str) -> None:
    """危险函数增补（契约 K4 逐字）：pg_sleep/get_lock/is_free_lock/release_lock。"""
    result = k4_gate.validate_and_rewrite(
        f"SELECT {call} FROM v_jty_audit_events", allowed_dept_ids=None
    )
    assert result.ok is False, f"危险函数未被拦截: {call}"
    assert result.safe_sql is None
    assert CODES.CODE_DANGEROUS_FUNC in _viol_codes(result.violations)


# ---------------------------------------------------------------------------
# F6：用户可见文案不得泄漏内部细节
#   （解析异常原文 / 语法树类名 / 终端转义序列 / 用户语句回显）
#   背景：问数页是「领导专属」，最常见路径是照输入框示例输入；
#   基线实现把 sqlglot 的异常原文与 AST 类名直接拼进用户可见文案。
# ---------------------------------------------------------------------------
#: 解析类文案中禁止出现的内部细节（英文异常原文 / 异常类名 / 转义序列 / 语句片段）
FORBIDDEN_IN_PARSE_MESSAGE: tuple[str, ...] = (
    "ParseError",
    "TokenError",
    "SqlglotError",
    "Invalid expression",
    "Unexpected token",
    "Line ",
    "\x1b",          # chr(27)：终端转义序列起始符
    "dept_id",       # 用户语句片段回显
    "COUNT",        # 用户语句片段回显
    "例如",          # 用户照抄的占位前缀
)
#: 非查询根文案中禁止出现的语法树类名（按大小写敏感逐项核对）
FORBIDDEN_IN_ROOT_MESSAGE: tuple[str, ...] = (
    "Column",
    "Select",
    "Union",
    "Intersect",
    "Except",
    "Table",
    "Expression",
    "Literal",
    "今天",          # 用户输入片段回显
)
#: 写节点文案中禁止出现的语法树类名
FORBIDDEN_IN_WRITE_MESSAGE: tuple[str, ...] = (
    "Delete",
    "Insert",
    "Update",
    "Drop",
    "Create",
    "Grant",
    "DELETE",        # 用户输入片段回显
)


def _viol_text(violations: list[str], code: str) -> str:
    """取出指定违规码对应的中文文案（去掉 ``CODE: `` 前缀，避免前缀自身干扰断言）。"""
    for item in violations:
        head, _, tail = item.partition(":")
        if head == code:
            return tail.strip()
    raise AssertionError(f"未找到违规码 {code}，实际违规项：{violations}")


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT dept_id COUNT(*) FROM v_jty_contract_summary",
        "例如：SELECT dept_id, COUNT(*) FROM v_jty_contract_summary GROUP BY dept_id",
    ],
    ids=["missing-comma", "placeholder-prefix"],
)
def test_parse_violation_message_hides_internal_details(
    gate: SQLSecurityGate, sql: str
) -> None:
    """语法手误 / 照抄占位前缀：E_PARSE 文案不得含异常原文、转义序列与语句回显。"""
    result = gate.validate_and_rewrite(sql, allowed_dept_ids=None)
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_PARSE in _viol_codes(result.violations)
    text = _viol_text(result.violations, CODES.CODE_PARSE)
    for fragment in FORBIDDEN_IN_PARSE_MESSAGE:
        assert fragment not in text, f"解析提示泄漏内部细节 {fragment!r}：{text!r}"


def test_non_select_root_message_hides_ast_class_name(gate: SQLSecurityGate) -> None:
    """自然语言一句话：E_NON_SELECT_ROOT 文案不得含语法树类名。"""
    result = gate.validate_and_rewrite("今天天气怎么样", allowed_dept_ids=None)
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_NON_SELECT_ROOT in _viol_codes(result.violations)
    text = _viol_text(result.violations, CODES.CODE_NON_SELECT_ROOT)
    for fragment in FORBIDDEN_IN_ROOT_MESSAGE:
        assert fragment not in text, f"根节点提示泄漏内部细节 {fragment!r}：{text!r}"


def test_write_node_message_hides_ast_class_name(gate: SQLSecurityGate) -> None:
    """含写入节点的语句：E_WRITE_NODE 文案不得含节点类名。"""
    result = gate.validate_and_rewrite(
        "WITH x AS (DELETE FROM v_jty_audit_events) SELECT dept_id FROM x",
        allowed_dept_ids=None,
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_WRITE_NODE in _viol_codes(result.violations)
    text = _viol_text(result.violations, CODES.CODE_WRITE_NODE)
    for fragment in FORBIDDEN_IN_WRITE_MESSAGE:
        assert fragment not in text, f"写节点提示泄漏内部细节 {fragment!r}：{text!r}"


# ---------------------------------------------------------------------------
# 本批（分支 branch-ds-gatefix）：CTE 作用域可见性破口修复
#
# 背景：基线实现把「全部 CTE 名」收成一个**扁平集合**，凡表引用名等于任一 CTE 名
# 即整体豁免校验——同名 CTE 可把物理表（含带库限定符的表、院级专属视图）包起来
# 逃过白名单 / 库名 / 院级专属 / RLS 改写。
#
# 修复后的判定口径（两条**同时**满足才算 CTE 引用）：
#   ① 引用不带库 / catalog 限定符；
#   ② 该名字在**引用所处位置可见**：
#      - 在第 k 个 CTE 的定义体内 → 只可见第 1~k-1 个（更早定义的）；
#        非递归 WITH 时看不见自己，也看不见后面定义的；
#      - 在主查询中 → 可见全部 CTE。
# 其余一切表引用一律按物理表处理（Fail-Closed：宁可多校验，不可漏校验）。
# ---------------------------------------------------------------------------

#: R1~R8 使用的部门范围（合成）
CTE_FIX_DEPT_IDS = [3, 7]


def _cte_fix_gate(allowed_databases: set[str] | None) -> SQLSecurityGate:
    """构造带/不带允许库的白名单门禁（口径与 k4_gate 一致）。"""
    return SQLSecurityGate(
        dialect="mysql",
        allowed_tables=dict(K4_ALLOWED_TABLES),
        pii_denylist=set(),
        allowed_databases=allowed_databases,
        academy_only_tables=set(K4_ACADEMY_ONLY),
    )


def test_r1_same_name_cte_with_db_qualifier_is_rewritten_not_exempted() -> None:
    """R1（C1 形态）：同名 CTE + 库名限定符。

    - 配置了允许库：CTE 体内的物理表**必须**被行级改写（不得零处理），
      且该物理表计入引用表清单；
    - 未配置允许库：库限定符即拒（Fail-Closed）。
    """
    sql = (
        "WITH v_jty_contract_summary AS (SELECT dept_id FROM bisheng.v_jty_contract_summary) "
        "SELECT dept_id FROM v_jty_contract_summary"
    )
    with_db = _cte_fix_gate({"bisheng"})
    ok_result = with_db.validate_and_rewrite(sql, allowed_dept_ids=CTE_FIX_DEPT_IDS)
    assert ok_result.ok is True, ok_result.violations
    assert "(SELECT * FROM bisheng.v_jty_contract_summary WHERE dept_id IN (3, 7))" in (
        ok_result.safe_sql
    ), ok_result.safe_sql
    assert "v_jty_contract_summary" in ok_result.referenced_tables

    without_db = _cte_fix_gate(None)
    bad_result = without_db.validate_and_rewrite(sql, allowed_dept_ids=CTE_FIX_DEPT_IDS)
    assert bad_result.ok is False
    assert bad_result.safe_sql is None
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(bad_result.violations)


def test_r2_cte_wrapping_unauthorized_db_table_is_rejected() -> None:
    """R2（C3 形态）：任意名 CTE 包裹未授权库表 → 拒绝，违规含库名与表名两条。"""
    sql = (
        "WITH secret_tbl AS (SELECT a FROM other_db.secret_tbl) SELECT a FROM secret_tbl"
    )
    result = _cte_fix_gate({"bisheng"}).validate_and_rewrite(
        sql, allowed_dept_ids=CTE_FIX_DEPT_IDS
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(result.violations)
    texts = " | ".join(result.violations)
    assert "库名" in texts, f"缺少库名违规说明：{result.violations}"
    assert "未授权数据表" in texts, f"缺少表名违规说明：{result.violations}"


def test_r3_academy_only_table_wrapped_by_same_name_cte_is_rejected() -> None:
    """R3（C5 形态）：院级专属表被同名 CTE 包裹 → 受限视野 E_ACADEMY_ONLY_TABLE。"""
    sql = (
        "WITH v_jty_audit_events AS (SELECT dept_id FROM v_jty_audit_events) "
        "SELECT dept_id FROM v_jty_audit_events"
    )
    result = _cte_fix_gate({"bisheng"}).validate_and_rewrite(
        sql, allowed_dept_ids=CTE_FIX_DEPT_IDS
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_ACADEMY_ONLY_TABLE in _viol_codes(result.violations)


def test_r4_non_recursive_cte_self_reference_is_treated_as_physical_table() -> None:
    """R4（S1 形态）：非递归 CTE 体内同名自引用按物理表处理（不得零处理）。"""
    sql = "WITH v AS (SELECT dept_id FROM v) SELECT dept_id FROM v"
    result = _cte_fix_gate({"bisheng"}).validate_and_rewrite(
        sql, allowed_dept_ids=CTE_FIX_DEPT_IDS
    )
    assert result.ok is False, "同名自引用必须按物理表校验（未授权表即拒）"
    assert result.safe_sql is None
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(result.violations)
    # 物理表判定 → 计入引用表清单（证明不是零处理）
    assert result.referenced_tables == ["v"]

    # 变体：自引用命中受控视图名 → 必须被行级改写（CTE 体内不是零处理）
    variant = (
        "WITH v_jty_contract_summary AS (SELECT dept_id FROM v_jty_contract_summary) "
        "SELECT dept_id FROM v_jty_contract_summary"
    )
    variant_result = _cte_fix_gate({"bisheng"}).validate_and_rewrite(
        variant, allowed_dept_ids=CTE_FIX_DEPT_IDS
    )
    assert variant_result.ok is True, variant_result.violations
    assert "(SELECT * FROM v_jty_contract_summary WHERE dept_id IN (3, 7))" in (
        variant_result.safe_sql
    ), variant_result.safe_sql


def test_r5_forward_reference_to_later_cte_is_treated_as_physical_table() -> None:
    """R5（S2 形态）：对后面才定义的 CTE 的前向引用按物理表处理。"""
    sql = "WITH a AS (SELECT dept_id FROM v), v AS (SELECT dept_id FROM w) SELECT dept_id FROM a"
    result = _cte_fix_gate({"bisheng"}).validate_and_rewrite(
        sql, allowed_dept_ids=CTE_FIX_DEPT_IDS
    )
    assert result.ok is False
    assert result.safe_sql is None
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(result.violations)
    texts = " | ".join(result.violations)
    assert "v" in texts and "w" in texts, f"两个前向引用都应按物理表校验：{result.violations}"
    assert sorted(result.referenced_tables) == ["v", "w"], result.referenced_tables


def test_r6_normal_cte_chain_is_unaffected(gate: SQLSecurityGate) -> None:
    """R6：正常 CTE 链不受影响（a 可见前序 CTE；a / b 不当作物理表）。

    口径：派单示例使用 ``v_jty_audit_events``（默认门禁实例不含院级专属约束，
    故受限视野下可通过并被行级改写）。
    """
    sql = (
        "WITH a AS (SELECT dept_id FROM v_jty_audit_events), "
        "b AS (SELECT dept_id FROM a) SELECT dept_id FROM b"
    )
    result = gate.validate_and_rewrite(sql, allowed_dept_ids=SYNTHETIC_DEPT_IDS)
    assert result.ok is True, result.violations
    assert "a" not in result.referenced_tables
    assert "b" not in result.referenced_tables
    assert result.referenced_tables == ["v_jty_audit_events"]
    assert "(SELECT * FROM v_jty_audit_events WHERE dept_id IN (3, 7))" in result.safe_sql


def test_r7_nested_with_in_subquery_scope_is_correct() -> None:
    """R7：子查询内嵌套 WITH 的作用域正确（内层 CTE 不外泄、内层表被改写）。"""
    inner_sql = (
        "SELECT dept_id FROM (WITH inner_cte AS "
        "(SELECT dept_id FROM v_jty_contract_summary) SELECT dept_id FROM inner_cte) t"
    )
    inner_result = _cte_fix_gate({"bisheng"}).validate_and_rewrite(
        inner_sql, allowed_dept_ids=CTE_FIX_DEPT_IDS
    )
    assert inner_result.ok is True, inner_result.violations
    assert "(SELECT * FROM v_jty_contract_summary WHERE dept_id IN (3, 7))" in (
        inner_result.safe_sql
    ), inner_result.safe_sql
    assert inner_result.referenced_tables == ["v_jty_contract_summary"]

    # 内层 CTE 名不得泄漏到外层作用域：外层同名引用按物理表处理（Fail-Closed）
    leak_sql = (
        "SELECT dept_id FROM (WITH inner_cte AS "
        "(SELECT dept_id FROM v_jty_contract_summary) SELECT dept_id FROM inner_cte) t, inner_cte"
    )
    leak_result = _cte_fix_gate({"bisheng"}).validate_and_rewrite(
        leak_sql, allowed_dept_ids=CTE_FIX_DEPT_IDS
    )
    assert leak_result.ok is False, "内层 CTE 名泄漏到外层，必须按物理表拒绝"
    assert CODES.CODE_UNAUTHORIZED_TABLE in _viol_codes(leak_result.violations)


def test_r8_recursive_cte_is_rejected_with_plain_chinese_message() -> None:
    """R8：``WITH RECURSIVE`` 一律拒绝（Fail-Closed），文案通俗中文、无技术细节。"""
    sql = "WITH RECURSIVE v AS (SELECT dept_id FROM v) SELECT dept_id FROM v"
    result = _cte_fix_gate({"bisheng"}).validate_and_rewrite(
        sql, allowed_dept_ids=CTE_FIX_DEPT_IDS
    )
    assert result.ok is False
    assert result.safe_sql is None
    codes = _viol_codes(result.violations)
    assert CODES.CODE_RECURSIVE_CTE in codes, result.violations
    text = _viol_text(result.violations, CODES.CODE_RECURSIVE_CTE)
    for fragment in ("RECURSIVE", "WITH", "CTE", "sqlglot", "AST", "Select"):
        assert fragment not in text, f"递归查询提示泄漏技术细节 {fragment!r}：{text!r}"
    assert result.violations and all("：" in item or ":" in item for item in result.violations)
