#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""rbac_init.py —— RBAC 菜单初始化 SQL 生成器（Phase 1A 分支 C · dept-rbac）。

依据派单 20261128-2322-phase1a 第 5 节契约与 CLAUDE.md 红线 5：
  * BISHENG v3.0.2 起（F005）工作台/管理后台菜单权限统一落库 role_access 表，
    AccessType.WEB_MENU = 99，third_id 对应 WebMenuResource 枚举键
    （字段名对照 v3.0.2 实际模型：role_id / third_id / type / tenant_id）；
  * 普通员工角色仅授 workstation / home / knowledge_space / apps 四个菜单键，
    剔除 channel、subscription、linsight_task_mode、build、create_app、
    create_knowledge、evaluation、dataset、mark_task、mcp、tool（11 键）；
  * 管理员角色保留 admin / knowledge / model / board；
    前台同样关闭 linsight_task_mode（实施方案 3.1 节）；
  * 产出幂等 SQL 到 deploy/sql/02_jty_rbac_init.sql（或经 --emit-sql 指定）：
    逐键"先删后插"，重复执行最终状态一致、不产生重复行；
  * 红线 7：SQL 与本文件均不含真实部门名/真实人员/任何密钥。

幂等实现方式：对每个受控 (role_id, third_id, type=99) 组合先 DELETE 再 INSERT。
选择该方式而非 INSERT ... WHERE NOT EXISTS 的原因：v3.0.2 的 role_access 表
没有 (role_id, type, third_id) 唯一约束，ON DUPLICATE KEY / WHERE NOT EXISTS
都无法真正防重；先删后插仅依赖行级删除语义，重复执行不产生重复行。
代价是重跑会使自增 id 变化（业务等价，无引用依赖 role_access.id）。

用法：
  python scripts/rbac_init.py --emit-sql                      # SQL 打到 stdout
  python scripts/rbac_init.py --emit-sql deploy/sql/02_jty_rbac_init.sql
  python scripts/rbac_init.py --menu-list "workstation,home"  # 校验菜单键合法性
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

# ---------------------------------------------------------------------------
# 菜单键契约（对照 v3.0.2 WebMenuResource 枚举值，2026-11-29 逐字核验）
# ---------------------------------------------------------------------------
WEB_MENU_ACCESS_TYPE = 99  # AccessType.WEB_MENU（前端菜单权限类型）

# 普通员工仅授 4 键（红线 5）
NORMAL_EMPLOYEE_MENUS: tuple[str, ...] = ("workstation", "home", "knowledge_space", "apps")
# 剔除清单 11 键（普通员工）
REMOVAL_MENUS: tuple[str, ...] = (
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
# 管理员保留 4 键（红线 5）
ADMIN_MENUS: tuple[str, ...] = ("admin", "knowledge", "model", "board")
# 管理员前台同样关闭灵思任务模式（实施方案 3.1 节）
ADMIN_REMOVAL_MENUS: tuple[str, ...] = ("linsight_task_mode",)

# v3.0.2 WebMenuResource 全量合法菜单键（--menu-list 校验基准）
KNOWN_MENU_KEYS: frozenset[str] = frozenset(
    {
        "workstation",
        "admin",
        "build",
        "create_app",
        "knowledge",
        "create_knowledge",
        "knowledge_space",
        "model",
        "tool",
        "mcp",
        "channel",
        "evaluation",
        "dataset",
        "mark_task",
        "board",
        "subscription",
        "home",
        "linsight_task_mode",
        "apps",
        "frontend",  # deprecated（v3.0.2 保留兼容）
        "backend",  # deprecated（v3.0.2 保留兼容）
        "create_dashboard",  # deprecated（v3.0.2 保留兼容）
    }
)

# 角色基线（对照 v3.0.2 database/constants.py：AdminRole=1，默认普通用户角色=2）
DEFAULT_ADMIN_ROLE_ID = 1
DEFAULT_NORMAL_ROLE_ID = 2
# 单租户 DEFAULT_TENANT_ID（实施方案 3.1 节：multi_tenant.enabled=false → 146）
DEFAULT_TENANT_ID = 146

SQL_FILE_HEADER = """\
-- =============================================================================
-- 02_jty_rbac_init.sql —— RBAC 菜单初始化（幂等）· Phase 1A 分支 dept-rbac
-- 生成器: python scripts/rbac_init.py --emit-sql deploy/sql/02_jty_rbac_init.sql
-- 勿手改本文件；调整菜单契约后重新生成并提交。
--
-- 表结构对照 BISHENG v3.0.2 role_access 模型（GitHub tag v3.0.2 逐字核验）:
--   id 自增主键 / role_id / third_id(菜单键) / type(=99 即 WEB_MENU) /
--   tenant_id(默认 1) / create_time / update_time(ON UPDATE CURRENT_TIMESTAMP)
--
-- 幂等性: 逐键"先 DELETE 后 INSERT"，重复执行最终状态一致、不产生重复行。
-- 红线 5: 普通员工角色仅授 workstation/home/knowledge_space/apps 四键，
--         剔除 channel/subscription/linsight_task_mode/build/create_app/
--         create_knowledge/evaluation/dataset/mark_task/mcp/tool；
--         管理员角色保留 admin/knowledge/model/board，前台关闭 linsight_task_mode。
-- 红线 7: 本文件不含真实部门名/真实人员/任何密钥。
-- =============================================================================
"""

ROLE_ACCESS_DDL = """\
CREATE TABLE IF NOT EXISTS `role_access` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `role_id` INT NOT NULL,
  `third_id` VARCHAR(255) NOT NULL,
  `type` INT NOT NULL,
  `tenant_id` INT NOT NULL DEFAULT '1' COMMENT 'Tenant ID',
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_role_access_role_id` (`role_id`),
  KEY `ix_role_access_tenant_id` (`tenant_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;
"""


def _delete_menu_stmt(role_id: int, menu_key: str) -> str:
    """删除指定角色的单个 WEB_MENU 菜单键行（tenant_id 不限，确保清干净）。

    nosec 依据：本函数为离线 SQL 生成器，menu_key 只来自脚本内置常量元组
    （REMOVAL_MENUS / NORMAL_EMPLOYEE_MENUS / ADMIN_*），role_id/tenant_id
    经 argparse type=int 强校验为整数，不存在外部输入拼接面。
    """
    return (
        f"DELETE FROM role_access WHERE role_id = {role_id} "  # nosec B608 - 离线生成器: 键为内置常量/ID为强校验整数, 见docstring
        f"AND type = {WEB_MENU_ACCESS_TYPE} AND third_id = '{menu_key}';"
    )


def _insert_menu_stmt(role_id: int, menu_key: str, tenant_id: int) -> str:
    """插入一条 WEB_MENU 授权行（menu_key 为脚本内置常量，非外部输入）。

    nosec 依据同 _delete_menu_stmt：无外部输入拼接面。
    """
    return (
        f"INSERT INTO role_access (role_id, third_id, type, tenant_id) "  # nosec B608 - 离线生成器: 键为内置常量/ID为强校验整数, 见docstring
        f"VALUES ({role_id}, '{menu_key}', {WEB_MENU_ACCESS_TYPE}, {tenant_id});"
    )


def build_rbac_dml(
    normal_role_id: int = DEFAULT_NORMAL_ROLE_ID,
    admin_role_id: int = DEFAULT_ADMIN_ROLE_ID,
    tenant_id: int = DEFAULT_TENANT_ID,
) -> list[str]:
    """生成幂等 DML 语句列表（纯函数，单测逐条断言 + sqlite 双跑幂等验证）。"""
    if min(normal_role_id, admin_role_id, tenant_id) < 1:
        raise ValueError("role_id 与 tenant_id 必须 >= 1")
    statements: list[str] = []

    # 普通员工角色：先剔除 11 键，再逐键先删后授 4 键
    for menu_key in REMOVAL_MENUS:
        statements.append(_delete_menu_stmt(normal_role_id, menu_key))
    for menu_key in NORMAL_EMPLOYEE_MENUS:
        statements.append(_delete_menu_stmt(normal_role_id, menu_key))
        statements.append(_insert_menu_stmt(normal_role_id, menu_key, tenant_id))

    # 管理员角色：保留 admin/knowledge/model/board；前台关闭 linsight_task_mode
    for menu_key in ADMIN_REMOVAL_MENUS:
        statements.append(_delete_menu_stmt(admin_role_id, menu_key))
    for menu_key in ADMIN_MENUS:
        statements.append(_delete_menu_stmt(admin_role_id, menu_key))
        statements.append(_insert_menu_stmt(admin_role_id, menu_key, tenant_id))
    return statements


def build_rbac_sql(
    normal_role_id: int = DEFAULT_NORMAL_ROLE_ID,
    admin_role_id: int = DEFAULT_ADMIN_ROLE_ID,
    tenant_id: int = DEFAULT_TENANT_ID,
) -> str:
    """生成完整幂等 SQL 文件内容（确定性输出，无时间戳，可做漂移比对）。

    语句与 build_rbac_dml 出自同一组 _delete/_insert 构造函数，
    一致性由单测断言（build_rbac_dml 的每条语句都必须出现在本输出中）。
    """
    sections = [
        SQL_FILE_HEADER,
        ROLE_ACCESS_DDL,
        "START TRANSACTION;",
        "",
        "-- 普通员工角色：剔除清单 11 键（幂等 DELETE 覆盖）",
    ]
    normal_removals = len(REMOVAL_MENUS)
    normal_grant_count = len(NORMAL_EMPLOYEE_MENUS)
    for menu_key in REMOVAL_MENUS:
        sections.append(_delete_menu_stmt(normal_role_id, menu_key))
    sections.append("")
    sections.append("-- 普通员工角色：仅授 4 个菜单键（先删后插，防历史残留）")
    for menu_key in NORMAL_EMPLOYEE_MENUS:
        sections.append(_delete_menu_stmt(normal_role_id, menu_key))
        sections.append(_insert_menu_stmt(normal_role_id, menu_key, tenant_id))
    sections.append("")
    sections.append(
        "-- 管理员角色：保留 admin/knowledge/model/board；前台关闭 linsight_task_mode"
    )
    for menu_key in ADMIN_REMOVAL_MENUS:
        sections.append(_delete_menu_stmt(admin_role_id, menu_key))
    for menu_key in ADMIN_MENUS:
        sections.append(_delete_menu_stmt(admin_role_id, menu_key))
        sections.append(_insert_menu_stmt(admin_role_id, menu_key, tenant_id))
    sections.append("")
    sections.append("COMMIT;")
    sections.append("")
    # 尾注：统计便于验收核对
    total_inserts = normal_grant_count + len(ADMIN_MENUS)
    total_deletes = (
        normal_removals + normal_grant_count + len(ADMIN_REMOVAL_MENUS) + len(ADMIN_MENUS)
    )
    sections.append(
        f"-- 统计: DELETE {total_deletes} 条 / INSERT {total_inserts} 条"
        f"（重复执行行数不变，幂等）"
    )
    return "\n".join(sections)


# ---------------------------------------------------------------------------
# --menu-list 校验模式
# ---------------------------------------------------------------------------
def validate_menu_list(raw_input: str) -> tuple[list[str], list[str]]:
    """校验逗号分隔菜单键；返回 (合法键列表, 非法键列表)。"""
    valid: list[str] = []
    invalid: list[str] = []
    for token in raw_input.split(","):
        key = token.strip().lower()
        if not key:
            continue
        if key in KNOWN_MENU_KEYS:
            valid.append(key)
        else:
            invalid.append(key)
    return valid, invalid


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="rbac_init",
        description="RBAC 菜单初始化 SQL 生成器（role_access, AccessType.WEB_MENU=99, 幂等）",
    )
    parser.add_argument(
        "--emit-sql",
        nargs="?",
        const="-",
        default=None,
        metavar="FILE",
        help="生成幂等 SQL：缺参或为 '-' 时输出到 stdout，否则写入指定文件",
    )
    parser.add_argument(
        "--menu-list",
        default=None,
        metavar="KEYS",
        help="校验模式：逗号分隔菜单键逐个比对 v3.0.2 WebMenuResource 合法键集",
    )
    parser.add_argument(
        "--normal-role-id",
        type=int,
        default=DEFAULT_NORMAL_ROLE_ID,
        help=f"普通员工角色 ID（默认 {DEFAULT_NORMAL_ROLE_ID}，v3.0.2 默认普通用户角色）",
    )
    parser.add_argument(
        "--admin-role-id",
        type=int,
        default=DEFAULT_ADMIN_ROLE_ID,
        help=f"管理员角色 ID（默认 {DEFAULT_ADMIN_ROLE_ID}，v3.0.2 AdminRole）",
    )
    parser.add_argument(
        "--tenant-id",
        type=int,
        default=DEFAULT_TENANT_ID,
        help=f"单租户 DEFAULT_TENANT_ID（默认 {DEFAULT_TENANT_ID}）",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI 入口；返回进程退出码（0 成功 / 2 参数或校验错误）。"""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.emit_sql is None and args.menu_list is None:
        parser.error("必须提供 --emit-sql 或 --menu-list 之一")

    if args.menu_list is not None:
        valid_keys, invalid_keys = validate_menu_list(args.menu_list)
        for key in valid_keys:
            print(f"OK: {key}")
        for key in invalid_keys:
            print(f"INVALID: {key}（不在 v3.0.2 WebMenuResource 键集内）", file=sys.stderr)
        if invalid_keys:
            print(f"menu-list 校验失败（{len(invalid_keys)} 个非法键）", file=sys.stderr)
            return 2
        print(f"menu-list 校验通过（{len(valid_keys)} 个合法键）")
        if args.emit_sql is None:
            return 0

    if args.emit_sql is not None:
        sql_text = build_rbac_sql(args.normal_role_id, args.admin_role_id, args.tenant_id)
        if args.emit_sql == "-":
            sys.stdout.write(sql_text)
        else:
            target = Path(args.emit_sql)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(sql_text, encoding="utf-8")
            print(f"已写入幂等 SQL: {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
