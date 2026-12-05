# -*- coding: utf-8 -*-
"""tests/test_ops_views_sql.py —— B3 只读视图 / 只读账号 / 问数业务视图 SQL 断言的
pytest 用例（Phase 1C 分支 deploy）。

与 scripts/assert_ops_views_sql.py 口径一致（验收 B4），并内置 ON/OFF 双向
负样本（证明断言真的在起作用）：

- ON（正例）：deploy/sql/03/04/05 号文件全部通过（B3）；
- OFF（反例，全部合成文本直接喂给检查函数，不落盘）：
  * 05 号注入合成 INSERT → 必须失败；
  * 04 号 GRANT 掺入 INSERT 权限 → 必须失败；
  * 04 号口令换成疑似真实口令 → 必须失败；
  * 04 号 DROP TABLE（白名单外）→ 必须失败；
  * 03 号视图少一个 → 视图集断言必须失败。

导入纪律：断言脚本以 importlib 唯一模块名加载；sqlglot 由环境供给（30.35.0）。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "assert_ops_views_sql.py"
SQL_03 = REPO_ROOT / "deploy" / "sql" / "03_jty_ops_audit_views.sql"
SQL_04 = REPO_ROOT / "deploy" / "sql" / "04_jty_audit_ro.sql"
SQL_05 = REPO_ROOT / "deploy" / "sql" / "05_jty_smartquery_business_views.sql"


def _load_script():
    """以唯一模块名加载断言脚本（避免顶层名冲突；conftest 守卫兼容）。"""
    spec = importlib.util.spec_from_file_location("jty_assert_ops_views_sql", str(SCRIPT))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _fingerprints_of(module, checker, text: str) -> set[str]:
    """跑一个文件检查函数，返回失败指纹集合。"""
    return {fp for fp, ok, _ in checker(text) if not ok}


# ---------------------------------------------------------------------------
# B3 主口径（正例）
# ---------------------------------------------------------------------------
def test_b3_all_sql_files_pass():
    """B3：03/04/05 三个文件全部断言通过，main() 退出码 0。"""
    module = _load_script()
    assert module.main([]) == 0
    for path, checker in (
        (SQL_03, module.check_file_03),
        (SQL_04, module.check_file_04),
        (SQL_05, module.check_file_05),
    ):
        fails = _fingerprints_of(module, checker, path.read_text(encoding="utf-8"))
        assert fails == set(), f"{path.name} 不得有失败项：{fails}"


def test_03_viewset_matches_contract_k2():
    """03 号视图集恰为 4 个审计视图（与 K2 契约一致，sqlglot 层独立核验）。"""
    module = _load_script()
    stmts, err = module.parse_statements(SQL_03.read_text(encoding="utf-8"))
    assert stmts is not None, f"03 号解析失败：{err}"
    views = {module.view_name_of_create(s) for s in stmts}
    views.discard(None)
    assert views == module.AUDIT_VIEWS


def test_04_grant_select_only_matches_contract():
    """04 号 GRANT 恰 6 条仅 SELECT 且目标为 K2 六视图（正例独立核验）。"""
    module = _load_script()
    fails = _fingerprints_of(module, module.check_file_04, SQL_04.read_text(encoding="utf-8"))
    assert "OV-P04-GRANT-SELECT-ONLY" not in fails
    assert "OV-P04-GRANT-SCOPE" not in fails


def test_05_no_insert_and_k2_union():
    """05 号无 INSERT 且 03+05 六视图并集恰为 K2 全集。"""
    module = _load_script()
    fails05 = _fingerprints_of(module, module.check_file_05, SQL_05.read_text(encoding="utf-8"))
    assert "OV-P05-NO-INSERT" not in fails05

    union: set[str] = set()
    for path in (SQL_03, SQL_05):
        stmts, err = module.parse_statements(path.read_text(encoding="utf-8"))
        assert stmts is not None, f"{path.name} 解析失败：{err}"
        for stmt in stmts:
            name = module.view_name_of_create(stmt)
            if name:
                union.add(name)
    assert union == module.K2_SIX_VIEWS


# ---------------------------------------------------------------------------
# OFF 反向沙箱：合成反例文本直接喂给检查函数（证明各断言可失败）
# ---------------------------------------------------------------------------
def test_insert_into_05_is_detected():
    """向 05 号文本注入合成 INSERT 语句必须被抓住（sqlglot 层 + 文本层双检）。"""
    module = _load_script()
    good = SQL_05.read_text(encoding="utf-8")
    bad = good + (
        "\n-- 合成反例：插入一行假数据（仅测试断言可失败性，不落盘不执行）\n"
        "INSERT INTO jty_contract (contract_no, contract_name, dept_id, contract_amount_wan)\n"
        "VALUES ('SYN-0001', '合成测试合同', 'D999', 1.00);\n"
    )
    fails = _fingerprints_of(module, module.check_file_05, bad)
    assert "OV-P05-NO-INSERT" in fails, "05 号 INSERT 检测必须可失败"


def test_grant_with_insert_in_04_is_detected():
    """04 号 GRANT 掺入 INSERT 权限的合成变体必须被抓住（写类授权禁止）。"""
    module = _load_script()
    good = SQL_04.read_text(encoding="utf-8")
    bad = good.replace(
        "GRANT SELECT ON `bisheng`.`v_jty_daily_chat_metrics`   TO 'jty_audit_ro'@'localhost';",
        "GRANT SELECT, INSERT ON `bisheng`.`v_jty_daily_chat_metrics`   TO 'jty_audit_ro'@'localhost';",
    )
    assert bad != good, "负样本构造失败"
    fails = _fingerprints_of(module, module.check_file_04, bad)
    assert "OV-P04-GRANT-SELECT-ONLY" in fails, "GRANT 写类权限检测必须可失败"


def test_real_password_in_04_is_detected():
    """04 号口令换成疑似真实口令的合成变体必须被抓住（只允许占位符）。"""
    module = _load_script()
    good = SQL_04.read_text(encoding="utf-8")
    bad = good.replace(
        "IDENTIFIED BY 'CHANGE_ME_HIGH_ENTROPY'",
        "IDENTIFIED BY 'SyntheticTestPwd_2026!'",
    )
    assert bad != good, "负样本构造失败"
    fails = _fingerprints_of(module, module.check_file_04, bad)
    assert "OV-P04-PASSWORD-PLACEHOLDER" in fails, "口令占位符检查必须可失败"


def test_drop_table_in_04_is_detected():
    """04 号追加 DROP TABLE 的合成变体必须被抓住（白名单外语句形态）。"""
    module = _load_script()
    good = SQL_04.read_text(encoding="utf-8")
    bad = good + "\n-- 合成反例：白名单外 DROP TABLE（仅测试断言可失败性）\nDROP TABLE IF EXISTS jty_contract;\n"
    fails = _fingerprints_of(module, module.check_file_04, bad)
    assert "OV-P04-STATEMENTS" in fails, "语句形态白名单检查必须可失败"


def test_missing_view_in_03_is_detected():
    """03 号删掉一个视图的合成变体必须被抓住（视图集恰为 4 个）。"""
    module = _load_script()
    good = SQL_03.read_text(encoding="utf-8")
    marker = "CREATE OR REPLACE VIEW v_jty_audit_events AS"
    idx = good.index(marker)
    bad = good[:idx] + "-- 合成反例：视图被移除（仅测试断言可失败性）\n"
    fails = _fingerprints_of(module, module.check_file_03, bad)
    assert "OV-P03-VIEWSET" in fails, "03 号视图集断言必须可失败"
    assert "OV-P03-OR-REPLACE" in fails, "03 号 OR REPLACE 形态断言必须可失败"


# ---------------------------------------------------------------------------
# Phase 1D 契约 K4：catalog ↔ DDL 对齐断言（正反对照，合成数据直接喂函数不落盘）
# ---------------------------------------------------------------------------
def _real_catalog_and_ddl_columns():
    """真实 catalog + 真实 DDL 视图列清单（ON 正例数据源）。"""
    import io

    import yaml

    module = _load_script()
    catalog_path = (
        REPO_ROOT / "jty-extensions" / "config" / "semantic_catalog.yaml"
    )
    with io.open(catalog_path, encoding="utf-8") as fh:
        catalog = yaml.safe_load(fh)
    view_columns: dict = {}
    for path in (SQL_03, SQL_05):
        stmts, err = module.parse_statements(path.read_text(encoding="utf-8"))
        assert stmts is not None, f"{path.name} 解析失败：{err}"
        for stmt in stmts:
            name = module.view_name_of_create(stmt)
            if name:
                view_columns[name] = module.select_output_columns(stmt)
    return module, catalog, view_columns


def test_catalog_rls_alignment_passes_on_real_sources():
    """ON：真实 catalog × 真实 DDL → K4 对齐断言全部通过。"""
    module, catalog, view_columns = _real_catalog_and_ddl_columns()
    fails = _fingerprints_of(
        module, lambda _t: module.check_catalog_rls_alignment(catalog, view_columns), ""
    )
    assert fails == set(), f"真实数据不得有 K4 对齐失败项：{fails}"


def test_catalog_rls_column_missing_in_ddl_is_detected():
    """OFF（视图缺列→失败）：rls_dept_column 指向 DDL 输出列清单外的列必须被抓住。"""
    module, catalog, view_columns = _real_catalog_and_ddl_columns()
    # 合成变体：把业务视图的 DDL 输出列砍掉 dept_id（模拟"视图缺列"真实缺陷形态）
    broken_columns = dict(view_columns)
    broken_columns["v_jty_contract_summary"] = [
        c for c in broken_columns["v_jty_contract_summary"] if c != "dept_id"
    ]
    fails = _fingerprints_of(
        module, lambda _t: module.check_catalog_rls_alignment(catalog, broken_columns), ""
    )
    assert "OV-CAT-RLS-COLUMN-IN-DDL" in fails, "RLS 列缺失检测必须可失败"
    assert "OV-CAT-ACADEMY-RLS-NULL" not in fails  # 该反例不波及互斥断言


def test_catalog_academy_view_with_rls_column_is_detected():
    """OFF（academy 视图带 rls_dept_column→失败）：互斥违例必须被抓住。

    注：变体落在业务视图 v_jty_contract_summary 上（其 DDL 输出含 dept_id），
    使互斥违例**独立**触发——若落在审计视图上，会连锁触发列存在性断言
    （审计视图 DDL 输出本就没有 dept_id，这正是裁决 J2 的物理原因）。
    """
    module, catalog, view_columns = _real_catalog_and_ddl_columns()
    broken = dict(catalog)
    broken_views = dict(broken["allowed_views"])
    broken_views["v_jty_contract_summary"] = dict(broken_views["v_jty_contract_summary"])
    broken_views["v_jty_contract_summary"]["academy_only"] = True  # 与非空 rls 列互斥
    broken["allowed_views"] = broken_views
    fails = _fingerprints_of(
        module, lambda _t: module.check_catalog_rls_alignment(broken, view_columns), ""
    )
    assert "OV-CAT-ACADEMY-RLS-NULL" in fails, "academy_only 互斥检测必须可失败"
    assert "OV-CAT-RLS-COLUMN-IN-DDL" not in fails  # 该反例不波及列存在性断言


def test_catalog_view_absent_from_ddl_is_detected():
    """OFF（防断言空转）：catalog 视图在 DDL 中找不到 → 必须失败而非静默跳过。

    实现口径：视图缺失由 OV-CAT-VIEW-IN-DDL **专责记账**，列存在性断言对该
    视图跳过（避免同一缺陷双份记账）；两者合流都使整体退出码非 0。
    """
    module, catalog, view_columns = _real_catalog_and_ddl_columns()
    broken_columns = {k: v for k, v in view_columns.items() if k != "v_jty_project_progress"}
    fails = _fingerprints_of(
        module, lambda _t: module.check_catalog_rls_alignment(catalog, broken_columns), ""
    )
    assert "OV-CAT-VIEW-IN-DDL" in fails, "视图缺失于 DDL 必须被抓住（防空转）"
    assert "OV-CAT-RLS-COLUMN-IN-DDL" not in fails  # 缺失视图由 VIEW-IN-DDL 专责记账


def test_load_catalog_rejects_malformed_yaml():
    """OFF：坏 YAML / 非映射 / 缺 allowed_views → load_catalog 返回 (None, 原因)。"""
    module = _load_script()
    for bad_text in ("::: not-yaml [[", "- just\n- a\n- list\n", "foo: bar\n"):
        catalog, err = module.load_catalog(bad_text)
        assert catalog is None, f"坏口径必须被拒绝：{bad_text!r}"
        assert err, "必须给出可定位原因"
