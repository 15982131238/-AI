#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_rbac_init.py —— rbac_init.py 与 02_jty_rbac_init.sql 的单测（Phase 1A 分支 C）。

硬约束（派单契约 + 红线 5/7）：
  * 普通员工角色仅授 workstation/home/knowledge_space/apps 四键；
    剔除清单 11 键以幂等 DELETE 覆盖；
  * 管理员角色保留 admin/knowledge/model/board；前台关闭 linsight_task_mode；
  * AccessType.WEB_MENU = 99（v3.0.2 实际枚举，2026-11-29 逐字核验）；
  * 幂等：生成的 SQL 在 sqlite 内存库中连跑两遍，行数与键集不变化、无重复行；
  * 不触网、不连真实数据库（sqlite 内存库仅承载生成语句的语义验证）；
  * 本文件不含任何密钥字面量（本模块无密钥需求）。
"""

from __future__ import annotations

import importlib.util
import sqlite3
import sys
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# 被测脚本与产物文件
# ---------------------------------------------------------------------------
SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "rbac_init.py"
SQL_FILE_PATH = (
    Path(__file__).resolve().parents[1] / "deploy" / "sql" / "02_jty_rbac_init.sql"
)

WEB_MENU = 99  # AccessType.WEB_MENU（v3.0.2 实际值）
NORMAL_ROLE_ID = 2  # v3.0.2 默认普通用户角色
ADMIN_ROLE_ID = 1  # v3.0.2 AdminRole
TENANT_ID = 146  # 单租户 DEFAULT_TENANT_ID（实施方案 3.1）

NORMAL_MENUS = ("workstation", "home", "knowledge_space", "apps")
REMOVAL_MENUS = (
    "channel",
    "subscription",
    "linsight_task_mode",
    "build",
    "create_app",
    "create_knowledge",
    "evaluation",
    "dataset",
    "mark_task",
    "mcp",
    "tool",
)
ADMIN_MENUS = ("admin", "knowledge", "model", "board")


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None  # pytest 内断言可接受
    module = importlib.util.module_from_spec(spec)
    # dataclass 装饰器执行时会查 sys.modules[cls.__module__]，必须先注册（踩坑记录）
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


mod = _load_module(SCRIPT_PATH, "rbac_init_under_test")


# ---------------------------------------------------------------------------
# sqlite 内存库：真实执行生成语句验证幂等（不连任何真实数据库）
# ---------------------------------------------------------------------------
def _make_role_access_table(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE role_access (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            role_id INTEGER NOT NULL,
            third_id TEXT NOT NULL,
            type INTEGER NOT NULL,
            tenant_id INTEGER NOT NULL DEFAULT 1
        )
        """
    )


def _run_dml(conn: sqlite3.Connection, statements: list[str]) -> None:
    for statement in statements:
        conn.execute(statement)
    conn.commit()


def _menu_rows(conn: sqlite3.Connection) -> set[tuple[int, str, int, int]]:
    rows = conn.execute(
        "SELECT role_id, third_id, type, tenant_id FROM role_access"
    ).fetchall()
    return {(row[0], row[1], row[2], row[3]) for row in rows}


def _seed_dirty_state(conn: sqlite3.Connection) -> None:
    """预置脏数据：普通员工角色残留剔除键 + 租户号错误的既有授权行。"""
    conn.executemany(
        "INSERT INTO role_access (role_id, third_id, type, tenant_id) VALUES (?, ?, ?, ?)",
        [
            (NORMAL_ROLE_ID, "channel", WEB_MENU, 1),  # 应被剔除清单 DELETE 清除
            (NORMAL_ROLE_ID, "workstation", WEB_MENU, 1),  # 应被先删后插纠正为 146
            (ADMIN_ROLE_ID, "linsight_task_mode", WEB_MENU, 1),  # 管理员应关闭
        ],
    )
    conn.commit()


# ---------------------------------------------------------------------------
# 契约常量与 DML 生成
# ---------------------------------------------------------------------------
def test_web_menu_access_type_is_99() -> None:
    assert mod.WEB_MENU_ACCESS_TYPE == 99


def test_menu_contract_constants() -> None:
    assert mod.NORMAL_EMPLOYEE_MENUS == NORMAL_MENUS
    assert mod.REMOVAL_MENUS == REMOVAL_MENUS
    assert len(mod.REMOVAL_MENUS) == 11
    assert mod.ADMIN_MENUS == ADMIN_MENUS
    assert mod.DEFAULT_NORMAL_ROLE_ID == NORMAL_ROLE_ID
    assert mod.DEFAULT_ADMIN_ROLE_ID == ADMIN_ROLE_ID
    assert mod.DEFAULT_TENANT_ID == TENANT_ID


def test_build_rbac_dml_statement_counts() -> None:
    statements = mod.build_rbac_dml()
    deletes = [s for s in statements if s.startswith("DELETE")]
    inserts = [s for s in statements if s.startswith("INSERT")]
    # 普通 11 剔除 + 4 先删；管理员 1 关闭 + 4 先删
    assert len(deletes) == 11 + 4 + 1 + 4
    assert len(inserts) == 8  # 普通 4 键 + 管理员 4 键


def test_build_rbac_dml_grants_only_four_menus_for_normal_role() -> None:
    statements = mod.build_rbac_dml()
    insert_pattern = "INSERT INTO role_access (role_id, third_id, type, tenant_id)"
    normal_inserts = [
        s for s in statements if s.startswith(insert_pattern) and f"VALUES ({NORMAL_ROLE_ID}," in s
    ]
    granted = {s.split("'")[1] for s in normal_inserts}
    assert granted == set(NORMAL_MENUS)


def test_build_rbac_dml_removal_deletes_cover_full_list() -> None:
    statements = mod.build_rbac_dml()
    for menu_key in REMOVAL_MENUS:
        expected = (
            f"DELETE FROM role_access WHERE role_id = {NORMAL_ROLE_ID} "
            f"AND type = {WEB_MENU} AND third_id = '{menu_key}';"
        )
        assert expected in statements, f"缺少剔除语句: {menu_key}"


def test_build_rbac_dml_admin_keeps_and_closes() -> None:
    statements = mod.build_rbac_dml()
    insert_pattern = "INSERT INTO role_access (role_id, third_id, type, tenant_id)"
    admin_inserts = [
        s for s in statements if s.startswith(insert_pattern) and f"VALUES ({ADMIN_ROLE_ID}," in s
    ]
    assert {s.split("'")[1] for s in admin_inserts} == set(ADMIN_MENUS)
    admin_closes = (
        f"DELETE FROM role_access WHERE role_id = {ADMIN_ROLE_ID} "
        f"AND type = {WEB_MENU} AND third_id = 'linsight_task_mode';"
    )
    assert admin_closes in statements
    # 管理员不得误删后台管理菜单
    for menu_key in ADMIN_MENUS:
        forbidden = (
            f"DELETE FROM role_access WHERE role_id = {ADMIN_ROLE_ID} "
            f"AND type = {WEB_MENU} AND third_id = '{menu_key}'"
        )
        assert forbidden not in statements


def test_build_rbac_dml_inserts_carry_type99_and_tenant() -> None:
    statements = mod.build_rbac_dml()
    for statement in statements:
        if statement.startswith("INSERT"):
            assert f"VALUES ({NORMAL_ROLE_ID}," in statement or f"VALUES ({ADMIN_ROLE_ID}," in statement
            assert f", {WEB_MENU}, {TENANT_ID});" in statement


def test_build_rbac_dml_rejects_invalid_ids() -> None:
    with pytest.raises(ValueError):
        mod.build_rbac_dml(normal_role_id=0)
    with pytest.raises(ValueError):
        mod.build_rbac_dml(tenant_id=-1)


# ---------------------------------------------------------------------------
# 幂等性：sqlite 内存库连跑两遍（含脏数据清理）
# ---------------------------------------------------------------------------
def _row_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM role_access").fetchone()[0]


def test_dml_idempotent_and_cleans_dirty_state() -> None:
    conn = sqlite3.connect(":memory:")
    _make_role_access_table(conn)
    _seed_dirty_state(conn)
    statements = mod.build_rbac_dml()

    _run_dml(conn, statements)
    after_first = _menu_rows(conn)
    count_first = _row_count(conn)
    _run_dml(conn, statements)  # 重复执行
    after_second = _menu_rows(conn)
    count_second = _row_count(conn)

    assert after_first == after_second  # 重复执行最终状态一致
    assert count_first == count_second == 8  # 普通 4 键 + 管理员 4 键
    assert len(after_first) == 8  # 集合基数等于总行数 → 无重复行
    normal_rows = {row for row in after_first if row[0] == NORMAL_ROLE_ID}
    admin_rows = {row for row in after_first if row[0] == ADMIN_ROLE_ID}
    assert {row[1] for row in normal_rows} == set(NORMAL_MENUS)
    assert {row[1] for row in admin_rows} == set(ADMIN_MENUS)
    assert all(row[2] == WEB_MENU for row in after_first)
    assert all(row[3] == TENANT_ID for row in after_first)  # 脏租户号被纠正


def test_dml_idempotent_from_clean_state() -> None:
    conn = sqlite3.connect(":memory:")
    _make_role_access_table(conn)
    statements = mod.build_rbac_dml()
    _run_dml(conn, statements)
    assert _row_count(conn) == 8
    assert len(_menu_rows(conn)) == 8
    _run_dml(conn, statements)
    assert _row_count(conn) == 8  # 重复执行不产生重复行
    assert len(_menu_rows(conn)) == 8


# ---------------------------------------------------------------------------
# 完整 SQL 文本与产物漂移防护
# ---------------------------------------------------------------------------
def test_build_sql_contains_dml_and_transaction() -> None:
    sql_text = mod.build_rbac_sql()
    statements = mod.build_rbac_dml()
    for statement in statements:
        assert statement in sql_text
    assert "START TRANSACTION;" in sql_text
    assert "COMMIT;" in sql_text
    assert "CREATE TABLE IF NOT EXISTS `role_access`" in sql_text
    assert "ON UPDATE CURRENT_TIMESTAMP" in sql_text  # v3.0.2 update_time 服务端默认


def test_build_sql_is_deterministic() -> None:
    assert mod.build_rbac_sql() == mod.build_rbac_sql()


def test_emitted_sql_file_matches_generator() -> None:
    """入库的 deploy/sql/02_jty_rbac_init.sql 必须与生成器输出零漂移。"""
    assert SQL_FILE_PATH.exists(), "deploy/sql/02_jty_rbac_init.sql 未生成"
    assert SQL_FILE_PATH.read_text(encoding="utf-8") == mod.build_rbac_sql()


def test_sql_file_has_no_real_names_or_secrets() -> None:
    """红线 7：SQL 文件不含真实部门名/真实人员/任何密钥形态。"""
    sql_text = SQL_FILE_PATH.read_text(encoding="utf-8")
    assert "交通勘察设计研究院" not in sql_text
    assert "四川省" not in sql_text
    forbidden_markers = ("api_key", "apikey", "jwt_secret", "hmac_secret", "password")
    for marker in forbidden_markers:
        assert marker not in sql_text.lower()


# ---------------------------------------------------------------------------
# --menu-list 校验模式
# ---------------------------------------------------------------------------
def test_validate_menu_list_accepts_known_keys() -> None:
    valid, invalid = mod.validate_menu_list("workstation, home, knowledge_space, apps")
    assert valid == ["workstation", "home", "knowledge_space", "apps"]
    assert invalid == []


def test_validate_menu_list_is_case_insensitive() -> None:
    valid, invalid = mod.validate_menu_list("WORKSTATION,Apps")
    assert valid == ["workstation", "apps"]
    assert invalid == []


def test_validate_menu_list_flags_unknown_keys() -> None:
    valid, invalid = mod.validate_menu_list("workstation, bogus_menu, ")
    assert valid == ["workstation"]
    assert invalid == ["bogus_menu"]


def test_validate_menu_list_covers_deprecated_keys() -> None:
    """v3.0.2 保留的 deprecated 键也应识别为合法键集成员。"""
    valid, invalid = mod.validate_menu_list("frontend,backend,create_dashboard")
    assert valid == ["frontend", "backend", "create_dashboard"]
    assert invalid == []


# ---------------------------------------------------------------------------
# CLI main()
# ---------------------------------------------------------------------------
def test_cli_menu_list_valid_exit_zero(capsys: pytest.CaptureFixture) -> None:
    exit_code = mod.main(["--menu-list", "workstation,home,knowledge_space,apps"])
    assert exit_code == 0
    assert "menu-list 校验通过（4 个合法键）" in capsys.readouterr().out


def test_cli_menu_list_invalid_exit_two(capsys: pytest.CaptureFixture) -> None:
    exit_code = mod.main(["--menu-list", "workstation,no_such_menu"])
    assert exit_code == 2
    assert "no_such_menu" in capsys.readouterr().err


def test_cli_emit_sql_to_stdout(capsys: pytest.CaptureFixture) -> None:
    exit_code = mod.main(["--emit-sql"])
    assert exit_code == 0
    captured = capsys.readouterr()
    assert "INSERT INTO role_access" in captured.out
    assert captured.out == mod.build_rbac_sql()


def test_cli_emit_sql_to_file(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "out.sql"
    exit_code = mod.main(["--emit-sql", str(target)])
    assert exit_code == 0
    assert target.read_text(encoding="utf-8") == mod.build_rbac_sql()


def test_cli_requires_mode_flag() -> None:
    """未提供 --emit-sql / --menu-list 时 argparse 报错退出 2。"""
    with pytest.raises(SystemExit) as excinfo:
        mod.main([])
    assert excinfo.value.code == 2


def test_cli_emit_sql_with_custom_role_ids(tmp_path: Path) -> None:
    target = tmp_path / "custom.sql"
    exit_code = mod.main(
        ["--emit-sql", str(target), "--normal-role-id", "7", "--admin-role-id", "3", "--tenant-id", "1"]
    )
    assert exit_code == 0
    sql_text = target.read_text(encoding="utf-8")
    assert "role_id = 7" in sql_text
    assert "VALUES (7, 'workstation', 99, 1);" in sql_text
    assert "VALUES (3, 'admin', 99, 1);" in sql_text
