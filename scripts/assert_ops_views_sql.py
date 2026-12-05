#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
assert_ops_views_sql.py —— B3 门禁断言：只读视图 / 只读账号 / 问数业务视图 SQL 静态验收
（Phase 1C 分支 deploy；Phase 1D 分支 F · 契约 K4 增补 catalog↔DDL 对齐断言）

依据：
  - CLAUDE.md 第 2 节红线 6（看板只读视图 ×4 + 只读账号 jty_audit_ro）
  - CLAUDE.md 第 2 节红线 7（仓库零密钥 / 零真实业务数据）
  - 00_plan.md §3-K2（视图真值：六视图口径，与分支 A semantic_catalog.yaml 对齐）
  - docs/交通院企业AI平台实施方案.md §6.3 关键代码示例 5（只读运营审计视图 DDL）
  - 00_plan.md §3-K4（Phase 1D：catalog rls_dept_column 非空的列必须出现在对应
    DDL 视图的 SELECT 列清单中；academy_only 视图的 rls_dept_column 必须为 null）

断言设计（sqlglot 结构断言 + 文本层双口径）：
  1. 三个 SQL 文件逐一用 sqlglot（mysql 方言）解析：解析异常 / None 语句 = 失败；
  2. 03 号：视图集恰为 4 个审计视图；文本层（剔除注释后）每条视图语句均为
     CREATE OR REPLACE VIEW 形态（sqlglot 30.35.0 mysql 方言不保留 or_replace
     属性，故 OR REPLACE 由文本层断言 —— 双口径，冒烟证据见 attempt-1 日记）；
  3. 04 号：语句形态白名单 ⊆ {CREATE USER, GRANT SELECT, REVOKE, DROP USER}；
     GRANT 恰 6 条且逐条权限词恰为 SELECT、目标恰为 v_jty_* 六视图各一次；
     口令值恰为占位符 CHANGE_ME_HIGH_ENTROPY；注释含环境变量注入说明；
     DROP 语境仅允许 DROP USER（匿名账号加固）；
  4. 05 号：视图集恰为 2 个问数业务视图；两张合成基表存在且含派单指定列名；
     严禁任何 INSERT（sqlglot 层 + 文本层双检）；两视图输出含 dept_id（RLS 键）；
  5. 跨文件：6 视图并集恰为 K2 全集；
  6. 跨文件（Phase 1D 契约 K4）：语义口径文件（semantic_catalog.yaml）与 DDL 的
     RLS 列对齐 —— rls_dept_column 非空的列必须出现在对应 DDL 视图 SELECT 输出
     列清单中；academy_only: true 的视图 rls_dept_column 必须为 null；
     catalog 中每个视图必须能在 DDL 中找到（防断言空转）。

用法（退出码一律重定向落盘后直测，严禁管道取码）：
  python scripts/assert_ops_views_sql.py    # B3：全部通过 → exit 0；任一失败 → exit 1

本脚本只读仓库文件，不写任何文件；第三方依赖仅 sqlglot（30.35.0）与 PyYAML
（均由总控环境供给）。
"""

from __future__ import annotations

import logging
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

import sqlglot
import sqlglot.expressions as exp

try:  # PyYAML 为 jty-extensions 既有依赖（routers/smart_query.py 同款）
    import yaml
except ImportError:  # pragma: no cover - 环境缺依赖时显式失败（Fail-Closed）
    yaml = None  # type: ignore[assignment]

# sqlglot 对 GRANT / CREATE USER / REVOKE / DROP USER 会以 Command 兜底并打
# warning 日志（解析本身成功）；验收只认退出码，抑制 warning 保持输出可读。
logging.getLogger("sqlglot").setLevel(logging.ERROR)

#: 受检 SQL 文件（相对仓库根）
SQL_03 = "deploy/sql/03_jty_ops_audit_views.sql"
SQL_04 = "deploy/sql/04_jty_audit_ro.sql"
SQL_05 = "deploy/sql/05_jty_smartquery_business_views.sql"

#: K2 视图真值（00_plan.md §3-K2：与分支 A semantic_catalog.yaml 对齐，恰 6 个）
AUDIT_VIEWS = {
    "v_jty_daily_chat_metrics",
    "v_jty_dept_token_usage",
    "v_jty_kb_asset_summary",
    "v_jty_audit_events",
}
BIZ_VIEWS = {"v_jty_contract_summary", "v_jty_project_progress"}
K2_SIX_VIEWS = AUDIT_VIEWS | BIZ_VIEWS

#: 04 号只读账号与密码占位符（红线 7：严禁真实口令）
AUDIT_RO_ACCOUNT = "jty_audit_ro"
PASSWORD_PLACEHOLDER = "CHANGE_ME_HIGH_ENTROPY"

#: 04 号 GRANT 允许的权限词（恰为 SELECT）
GRANT_ALLOWED_PRIVILEGES = {"SELECT"}
#: 04 号 GRANT 禁止出现的权限词（写类 / 扩权类，命中即失败）
GRANT_FORBIDDEN_PRIVILEGES = {
    "INSERT", "UPDATE", "DELETE", "DROP", "ALTER", "CREATE", "INDEX",
    "REFERENCES", "ALL", "ALL PRIVILEGES", "TRIGGER", "EVENT", "EXECUTE",
    "FILE", "SUPER", "GRANT OPTION",
}

#: 05 号合成基表与派单指定列名
BIZ_TABLE_COLUMNS = {
    "jty_contract": {
        "contract_amount_wan", "collected_amount_wan", "sign_date", "dept_id",
    },
    "jty_project": {
        "plan_output_wan", "actual_output_wan", "dept_id",
    },
}

#: 语义口径文件（相对仓库根；Phase 1D 契约 K4 对齐断言的数据源）
CATALOG_YAML = "jty-extensions/config/semantic_catalog.yaml"


# ---------------------------------------------------------------------------
# 文本预处理：剔除 SQL 注释（单引号字符串字面量内的 -- / /* */ 不算注释）
# ---------------------------------------------------------------------------
def strip_sql_comments(text: str) -> str:
    """剔除 -- 行注释与块注释；单引号字符串内的注释记号原样保留。

    保留换行结构，便于文本层逐语句正则定位。
    """
    out: list[str] = []
    i = 0
    n = len(text)
    in_string = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "'" and i + 1 < n and text[i + 1] == "'":
                out.append("'")  # SQL 转义 '' 
                i += 2
                continue
            if ch == "'":
                in_string = False
            i += 1
            continue
        if ch == "'":
            in_string = True
            out.append(ch)
            i += 1
            continue
        if ch == "-" and text.startswith("--", i):
            j = text.find("\n", i)
            if j == -1:
                break
            i = j  # 换行符本身留给下一轮
            continue
        if ch == "/" and text.startswith("/*", i):
            j = text.find("*/", i + 2)
            i = n if j == -1 else j + 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def parse_statements(text: str) -> tuple[list[exp.Expression] | None, str]:
    """sqlglot(mysql) 解析全部语句。异常 / None 语句时返回 (None, 原因)。"""
    try:
        stmts = sqlglot.parse(text, dialect="mysql")
    except Exception as exc:  # ParseError 及其余解析期异常一律算失败
        return None, f"{type(exc).__name__}: {exc}"
    if any(s is None for s in stmts):
        return None, "存在解析为 None 的语句（sqlglot 无法识别）"
    return stmts, ""


def view_name_of_create(stmt: exp.Expression) -> str | None:
    """从 CREATE VIEW 语句提取视图名（this 为 Table）。"""
    if isinstance(stmt, exp.Create) and getattr(stmt, "kind", None) == "VIEW":
        tbl = stmt.this
        if isinstance(tbl, exp.Table):
            return tbl.name
    return None


def table_columns_of_create(stmt: exp.Expression) -> dict[str, list[str]]:
    """从 CREATE TABLE 语句提取 {表名: [列名]}。"""
    if not (isinstance(stmt, exp.Create) and getattr(stmt, "kind", None) == "TABLE"):
        return {}
    tbl = stmt.find(exp.Table)
    if tbl is None:
        return {}
    cols = [c.name for c in stmt.find_all(exp.ColumnDef)]
    return {tbl.name: cols}


def select_output_columns(view_stmt: exp.Expression) -> list[str]:
    """提取视图 SELECT 的输出列名（alias 优先）。"""
    select = view_stmt.expression
    if not isinstance(select, exp.Select):
        return []
    return [e.alias_or_name for e in select.expressions]


# ---------------------------------------------------------------------------
# 03 号：4 个运营审计只读视图
# ---------------------------------------------------------------------------
def check_file_03(text: str) -> list[tuple[str, bool, str]]:
    items: list[tuple[str, bool, str]] = []

    stmts, err = parse_statements(text)
    items.append((
        "OV-P03-PARSE",
        stmts is not None,
        "sqlglot(mysql) 解析通过" if stmts is not None else f"解析失败：{err}",
    ))
    if stmts is None:
        return items

    # 视图集恰为 4 个审计视图（sqlglot 层）
    views: list[str] = []
    for stmt in stmts:
        name = view_name_of_create(stmt)
        if name:
            views.append(name)
    ok = set(views) == AUDIT_VIEWS and len(views) == len(AUDIT_VIEWS)
    items.append((
        "OV-P03-VIEWSET",
        ok,
        f"视图集恰为 4 个审计视图：{sorted(views)}"
        if ok else f"视图集必须恰为 {sorted(AUDIT_VIEWS)}，实际 {sorted(views)}（含重复={len(views) != len(set(views))}）",
    ))

    # CREATE OR REPLACE 形态（文本层：sqlglot 30.35.0 不保留 or_replace 属性）
    code = strip_sql_comments(text)
    or_replace_views = re.findall(
        r"CREATE\s+OR\s+REPLACE\s+VIEW\s+`?(\w+)`?", code, flags=re.IGNORECASE
    )
    plain_create_views = re.findall(
        r"CREATE\s+VIEW\s+`?(\w+)`?", code, flags=re.IGNORECASE
    )
    ok = (
        set(or_replace_views) == AUDIT_VIEWS
        and len(or_replace_views) == len(AUDIT_VIEWS)
        and not plain_create_views
    )
    items.append((
        "OV-P03-OR-REPLACE",
        ok,
        f"4 条视图语句均为 CREATE OR REPLACE VIEW 形态（无裸 CREATE VIEW）"
        if ok else
        f"必须恰为 4 条 CREATE OR REPLACE VIEW（实际 OR REPLACE={or_replace_views}，"
        f"裸 CREATE VIEW={plain_create_views}）",
    ))

    # 无任何 DML/写节点；Create 仅 kind=VIEW（03 号不建表）
    dml_types = []
    bad_create_kind = []
    for stmt in stmts:
        if isinstance(stmt, (exp.Insert, exp.Update, exp.Delete, exp.Merge)):
            dml_types.append(type(stmt).__name__)
        elif isinstance(stmt, exp.Drop):
            dml_types.append(f"Drop({getattr(stmt, 'kind', '?')})")
        elif isinstance(stmt, exp.Create) and getattr(stmt, "kind", None) != "VIEW":
            bad_create_kind.append(getattr(stmt, "kind", "?"))
        elif isinstance(stmt, exp.Command):
            verb = str(getattr(stmt, "this", "")).upper()
            dml_types.append(f"Command({verb})")
    ok = not dml_types and not bad_create_kind
    items.append((
        "OV-P03-NO-DML",
        ok,
        "03 号文件无任何 DML/写节点，且仅含 CREATE VIEW（不重复建表）"
        if ok else
        f"03 号文件必须无 DML 且仅含 CREATE VIEW，实际写节点={dml_types}，非 VIEW 建表={bad_create_kind}",
    ))

    return items


# ---------------------------------------------------------------------------
# 04 号：只读账号 jty_audit_ro（仅 SELECT 授权）
# ---------------------------------------------------------------------------
def check_file_04(text: str) -> list[tuple[str, bool, str]]:
    items: list[tuple[str, bool, str]] = []

    stmts, err = parse_statements(text)
    items.append((
        "OV-P04-PARSE",
        stmts is not None,
        "sqlglot(mysql) 解析通过" if stmts is not None else f"解析失败：{err}",
    ))
    if stmts is None:
        return items

    # 逐语句分类（形态白名单：CREATE-USER / GRANT / REVOKE / DROP-USER）
    create_users: list[str] = []
    grants: list[dict] = []
    revokes = 0
    drop_users = 0
    unexpected: list[str] = []
    account_mentions: set[str] = set()

    for idx, stmt in enumerate(stmts, 1):
        raw = stmt.sql(dialect="mysql")
        if isinstance(stmt, exp.Command):
            verb = str(getattr(stmt, "this", "")).upper()
            if verb == "CREATE" and re.search(r"\bCREATE\s+USER\b", raw, re.IGNORECASE):
                m = re.search(
                    r"CREATE\s+USER\s+(?:IF\s+NOT\s+EXISTS\s+)?'([^']*)'@'([^']*)'",
                    raw, re.IGNORECASE,
                )
                if m:
                    create_users.append(f"{m.group(1)}@{m.group(2)}")
                    account_mentions.add(f"{m.group(1)}@{m.group(2)}")
                else:
                    unexpected.append(f"语句{idx}: CREATE USER 无法提取账号")
            elif verb == "GRANT":
                m = re.search(
                    r"\bGRANT\s+(?P<privs>[A-Z\s,]+?)\s+ON\s+(?P<target>`?[\w]+`?(?:\.\s*`?[\w]+`?)?)\s+TO\s+'(?P<user>[^']*)'@'(?P<host>[^']*)'",
                    raw, re.IGNORECASE,
                )
                if m:
                    privs = [p.strip().upper() for p in m.group("privs").split(",")]
                    grants.append({
                        "privs": privs,
                        "target": re.sub(r"`", "", m.group("target")),
                        "user": f"{m.group('user')}@{m.group('host')}",
                    })
                    account_mentions.add(grants[-1]["user"])
                else:
                    unexpected.append(f"语句{idx}: GRANT 形态无法解析：{raw!r}")
            elif verb == "REVOKE":
                revokes += 1
                for acct in re.findall(r"FROM\s+'([^']*)'@'([^']*)'", raw, re.IGNORECASE):
                    account_mentions.add(f"{acct[0]}@{acct[1]}")
            elif verb == "DROP" and re.search(r"\bDROP\s+USER\b", raw, re.IGNORECASE):
                drop_users += 1
                for acct in re.findall(r"'([^']*)'@'([^']*)'", raw):
                    account_mentions.add(f"{acct[0]}@{acct[1]}")
            else:
                unexpected.append(f"语句{idx}: 白名单外管理语句 Command({verb})：{raw!r}")
        elif isinstance(stmt, exp.Create):
            unexpected.append(
                f"语句{idx}: 白名单外 CREATE（kind={getattr(stmt, 'kind', '?')}）"
            )
        elif isinstance(stmt, (exp.Insert, exp.Update, exp.Delete, exp.Merge)):
            unexpected.append(f"语句{idx}: 禁止的 DML 语句 {type(stmt).__name__}")
        elif isinstance(stmt, exp.Drop):
            unexpected.append(
                f"语句{idx}: 禁止的 DROP（kind={getattr(stmt, 'kind', '?')}，仅允许 DROP USER 加固）"
            )
        else:
            unexpected.append(f"语句{idx}: 白名单外语句形态 {type(stmt).__name__}：{raw!r}")

    # OV-P04-STATEMENTS：语句形态白名单
    items.append((
        "OV-P04-STATEMENTS",
        not unexpected,
        f"全部 {len(stmts)} 条语句均为白名单形态（CREATE USER / GRANT / REVOKE / DROP USER）"
        if not unexpected else f"存在白名单外语句：{unexpected}",
    ))

    # OV-P04-CREATE-USER：恰一个 CREATE USER 且账号为 jty_audit_ro
    ok = create_users == [f"{AUDIT_RO_ACCOUNT}@localhost"]
    items.append((
        "OV-P04-CREATE-USER",
        ok,
        f"恰创建账号 {create_users}"
        if ok else
        f"必须恰创建 {AUDIT_RO_ACCOUNT}@localhost 一个账号，实际 {create_users}",
    ))

    # OV-P04-GRANT-SELECT-ONLY：GRANT 恰 6 条，权限词全部恰为 SELECT
    bad_priv: list[str] = []
    for g in grants:
        if set(g["privs"]) != GRANT_ALLOWED_PRIVILEGES:
            bad_priv.append(f"{g['target']}:{g['privs']}")
        for p in g["privs"]:
            if p in GRANT_FORBIDDEN_PRIVILEGES or p not in GRANT_ALLOWED_PRIVILEGES:
                bad_priv.append(f"{g['target']} 含禁止权限 {p}")
    ok = len(grants) == len(K2_SIX_VIEWS) and not bad_priv
    items.append((
        "OV-P04-GRANT-SELECT-ONLY",
        ok,
        f"{len(grants)} 条 GRANT 全部仅 SELECT（无 INSERT/UPDATE/DELETE/DROP 等写类授权）"
        if ok else
        f"GRANT 必须恰 {len(K2_SIX_VIEWS)} 条且仅 SELECT，实际 {len(grants)} 条，违规={sorted(set(bad_priv))}",
    ))

    # OV-P04-GRANT-SCOPE：目标恰为 v_jty_* 六视图各一次，账号均为 jty_audit_ro
    granted_views = [g["target"].split(".")[-1] for g in grants]
    ok = (
        sorted(granted_views) == sorted(K2_SIX_VIEWS)
        and all(g["user"] == f"{AUDIT_RO_ACCOUNT}@localhost" for g in grants)
    )
    items.append((
        "OV-P04-GRANT-SCOPE",
        ok,
        "GRANT 目标恰为 v_jty_* 六视图各一次且均授 jty_audit_ro"
        if ok else
        f"GRANT 目标必须恰为 {sorted(K2_SIX_VIEWS)}（各一次）且账号均 {AUDIT_RO_ACCOUNT}，"
        f"实际 {sorted(granted_views)}，账号集={sorted({g['user'] for g in grants})}",
    ))

    # OV-P04-ACCOUNTS：涉及账号仅 jty_audit_ro 与匿名账号（加固对象）
    allowed_accounts = {f"{AUDIT_RO_ACCOUNT}@localhost", "@localhost"}
    ok = account_mentions <= allowed_accounts
    items.append((
        "OV-P04-ACCOUNTS",
        ok,
        "涉及账号仅 jty_audit_ro@localhost 与匿名账号 ''@'localhost'（加固对象）"
        if ok else
        f"文件涉及账号必须 ⊆ {sorted(allowed_accounts)}，实际出现 {sorted(account_mentions)}",
    ))

    # OV-P04-DROP-SCOPE：DROP 仅出现在 DROP USER 语境（匿名账号加固），
    # 且存在 REVOKE / DROP USER 加固语句（派单允许且要求加固面）
    ok = drop_users >= 1 and revokes >= 1
    items.append((
        "OV-P04-HARDENING",
        ok,
        f"含匿名账号加固：REVOKE×{revokes} + DROP USER×{drop_users}"
        if ok else
        f"必须含匿名账号加固（REVOKE + DROP USER），实际 REVOKE={revokes}，DROP USER={drop_users}",
    ))

    # OV-P04-PASSWORD-PLACEHOLDER：口令值恰为占位符
    code = strip_sql_comments(text)
    pwd_values = re.findall(r"IDENTIFIED\s+BY\s+'([^']*)'", code, re.IGNORECASE)
    ok = bool(pwd_values) and all(v == PASSWORD_PLACEHOLDER for v in pwd_values)
    items.append((
        "OV-P04-PASSWORD-PLACEHOLDER",
        ok,
        f"口令为纯占位符 {PASSWORD_PLACEHOLDER}（生产走环境变量注入）"
        if ok else
        f"口令必须恰为占位符 {PASSWORD_PLACEHOLDER}，实际 {pwd_values}",
    ))

    # OV-P04-ENV-DOC：注释含环境变量注入说明（红线 7：生产由环境变量替换）
    has_env_doc = (
        ("环境变量" in text)
        and ("${JTY_AUDIT_RO_PASSWORD}" in text)
        and ("!env" in text)
    )
    items.append((
        "OV-P04-ENV-DOC",
        has_env_doc,
        "头注释含 !env / ${JTY_AUDIT_RO_PASSWORD} / 环境变量注入说明"
        if has_env_doc else
        "头注释必须含 !env、${JTY_AUDIT_RO_PASSWORD} 与「环境变量」注入说明",
    ))

    # OV-P04-NO-DML-TEXT：文本层（剔除注释）无 INSERT/UPDATE/DELETE 语句头
    dml_text = re.findall(
        r"\b(INSERT|UPDATE|DELETE)\b", code, re.IGNORECASE
    )
    items.append((
        "OV-P04-NO-DML-TEXT",
        not dml_text,
        "剔除注释后的文本层无任何 INSERT/UPDATE/DELETE 字样"
        if not dml_text else
        f"文本层命中禁用 DML 词：{sorted(set(dml_text))}",
    ))

    return items


# ---------------------------------------------------------------------------
# 05 号：问数业务视图（合成结构样例）
# ---------------------------------------------------------------------------
def check_file_05(text: str) -> list[tuple[str, bool, str]]:
    items: list[tuple[str, bool, str]] = []

    stmts, err = parse_statements(text)
    items.append((
        "OV-P05-PARSE",
        stmts is not None,
        "sqlglot(mysql) 解析通过" if stmts is not None else f"解析失败：{err}",
    ))
    if stmts is None:
        return items

    # 视图集恰为 2 个问数业务视图
    views: dict[str, exp.Expression] = {}
    for stmt in stmts:
        name = view_name_of_create(stmt)
        if name:
            views[name] = stmt
    ok = set(views) == BIZ_VIEWS
    items.append((
        "OV-P05-VIEWSET",
        ok,
        f"视图集恰为 2 个问数业务视图：{sorted(views)}"
        if ok else
        f"视图集必须恰为 {sorted(BIZ_VIEWS)}，实际 {sorted(views)}",
    ))

    # 合成基表 + 派单指定列名
    tables: dict[str, list[str]] = {}
    for stmt in stmts:
        tables.update(table_columns_of_create(stmt))
    missing: list[str] = []
    for tbl, required in BIZ_TABLE_COLUMNS.items():
        cols = set(tables.get(tbl, []))
        miss = required - cols
        if miss:
            missing.append(f"{tbl} 缺列 {sorted(miss)}")
    ok = (
        set(tables) == set(BIZ_TABLE_COLUMNS)
        and not missing
    )
    items.append((
        "OV-P05-BIZ-TABLES",
        ok,
        f"合成基表 {sorted(tables)} 建表齐备且含派单指定列名"
        if ok else
        f"必须建表 {sorted(BIZ_TABLE_COLUMNS)} 且含指定列名，实际表={sorted(tables)}，问题={missing}",
    ))

    # 两视图输出含 dept_id（RLS 键，K2 rls_dept_column）
    missing_rls: list[str] = []
    for name in sorted(BIZ_VIEWS):
        stmt = views.get(name)
        if stmt is None:
            missing_rls.append(f"{name}（视图缺失）")
            continue
        outs = select_output_columns(stmt)
        if "dept_id" not in outs:
            missing_rls.append(f"{name} 输出列={outs}")
    items.append((
        "OV-P05-RLS-DEPT-COLUMN",
        not missing_rls,
        "两个视图输出均含 dept_id（语义口径 rls_dept_column）"
        if not missing_rls else
        f"视图输出必须含 dept_id（RLS 键），问题：{missing_rls}",
    ))

    # 无任何 INSERT（sqlglot 层）
    dml_stmts = [
        type(s).__name__
        for s in stmts
        if isinstance(s, (exp.Insert, exp.Update, exp.Delete, exp.Merge, exp.Drop))
    ]
    # 文本层双检（剔除注释）：INSERT INTO / 任何 DML 语句头
    code = strip_sql_comments(text)
    dml_text = re.findall(r"\b(INSERT|UPDATE|DELETE)\b", code, re.IGNORECASE)
    ok = not dml_stmts and not dml_text
    items.append((
        "OV-P05-NO-INSERT",
        ok,
        "无任何 INSERT/UPDATE/DELETE/DROP（sqlglot 层 + 文本层双检；禁入真实业务数据）"
        if ok else
        f"05 号文件严禁任何 DML：sqlglot 层={dml_stmts}，文本层={sorted(set(dml_text))}",
    ))

    # 头注释：合成结构样例 + 禁入真实业务数据
    has_doc = ("合成结构样例" in text) and ("禁入真实业务数据" in text)
    items.append((
        "OV-P05-SYNTHETIC-DOC",
        has_doc,
        "文件头注释含「合成结构样例，禁入真实业务数据」"
        if has_doc else
        "文件头注释必须含「合成结构样例」与「禁入真实业务数据」",
    ))

    return items


# ---------------------------------------------------------------------------
# 跨文件：语义口径（catalog）↔ DDL 视图列对齐（Phase 1D 契约 K4）
# ---------------------------------------------------------------------------
def load_catalog(catalog_text: str) -> tuple[dict | None, str]:
    """解析语义口径 YAML。依赖缺失 / 解析失败 / 非映射 → (None, 原因)。"""
    if yaml is None:
        return None, "PyYAML 不可用（环境缺依赖，Fail-Closed 拒绝断言）"
    try:
        catalog = yaml.safe_load(catalog_text)
    except Exception as exc:  # yaml.YAMLError 及其余解析期异常一律算失败
        return None, f"{type(exc).__name__}: {exc}"
    if not isinstance(catalog, dict):
        return None, "语义口径顶层必须是映射（dict）"
    if not isinstance(catalog.get("allowed_views"), dict) or not catalog["allowed_views"]:
        return None, "语义口径缺少非空 allowed_views 映射"
    return catalog, ""


def check_catalog_rls_alignment(
    catalog: dict,
    view_columns: dict[str, list[str]],
) -> list[tuple[str, bool, str]]:
    """契约 K4 对齐断言（纯函数，便于正反对照测试）：

    1. catalog 中每个视图必须能在 DDL 视图集合中找到（防断言空转）；
    2. ``rls_dept_column`` 非空的列必须出现在对应 DDL 视图的 SELECT 输出列清单中
       （RLS 改写依赖该列真实存在于视图输出）；
    3. ``academy_only: true`` 的视图 ``rls_dept_column`` 必须为 null
       （裁决 J2：院级专属视图不做 RLS，二者互斥）。

    :param catalog: 语义口径 dict（须含 allowed_views 映射）。
    :param view_columns: {DDL 视图名: SELECT 输出列名清单}（03+05 合并）。
    :return: [(指纹, 是否通过, 说明), ...]
    """
    items: list[tuple[str, bool, str]] = []
    allowed_views = catalog["allowed_views"]

    # OV-CAT-ACADEMY-RLS-NULL：academy_only 与非空 rls_dept_column 互斥
    conflicts: list[str] = []
    for name, spec in allowed_views.items():
        if not isinstance(spec, dict):
            conflicts.append(f"{name}（定义非映射）")
            continue
        if spec.get("academy_only") and spec.get("rls_dept_column") is not None:
            conflicts.append(
                f"{name}（academy_only=true 但 rls_dept_column={spec.get('rls_dept_column')!r}）"
            )
    items.append((
        "OV-CAT-ACADEMY-RLS-NULL",
        not conflicts,
        "academy_only 视图的 rls_dept_column 全部为 null（裁决 J2 互斥口径）"
        if not conflicts else
        f"academy_only 视图的 rls_dept_column 必须为 null，违例：{conflicts}",
    ))

    # OV-CAT-VIEW-IN-DDL：catalog 视图必须能在 DDL 中找到（防断言空转）
    missing_in_ddl: list[str] = [
        name for name in allowed_views if name not in view_columns
    ]
    items.append((
        "OV-CAT-VIEW-IN-DDL",
        not missing_in_ddl,
        f"catalog 的 {len(allowed_views)} 个视图全部能在 deploy/sql DDL 中找到"
        if not missing_in_ddl else
        f"catalog 视图在 DDL 中缺失（无法对齐列清单）：{sorted(missing_in_ddl)}",
    ))

    # OV-CAT-RLS-COLUMN-IN-DDL：rls_dept_column 非空的列必须在 DDL SELECT 列清单中
    missing_columns: list[str] = []
    for name, spec in allowed_views.items():
        if not isinstance(spec, dict):
            continue
        rls_col = spec.get("rls_dept_column")
        if rls_col is None:
            continue
        outs = view_columns.get(name)
        if outs is None:
            continue  # 已由 OV-CAT-VIEW-IN-DDL 记失败
        if str(rls_col) not in outs:
            missing_columns.append(f"{name} 缺 RLS 列 {rls_col}（DDL 输出列={outs}）")
    items.append((
        "OV-CAT-RLS-COLUMN-IN-DDL",
        not missing_columns,
        "rls_dept_column 非空的列全部出现在对应 DDL 视图 SELECT 列清单中"
        if not missing_columns else
        f"RLS 列必须出现在对应 DDL 视图 SELECT 列清单中，问题：{missing_columns}",
    ))

    return items


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    files = {
        SQL_03: check_file_03,
        SQL_04: check_file_04,
        SQL_05: check_file_05,
    }
    total_items = 0
    all_fails: list[tuple[str, str, str]] = []

    # OV-00：文件存在性
    for rel in files:
        target = REPO_ROOT / rel
        exists = target.is_file()
        total_items += 1
        mark = "[OK]  " if exists else "[FAIL]"
        print(f"{mark} OV-00-FILE-EXISTS {rel}" + ("" if exists else "（文件缺失）"))
        if not exists:
            all_fails.append((rel, "OV-00-FILE-EXISTS", f"文件不存在：{target}"))

    # 逐文件断言
    texts: dict[str, str] = {}
    for rel, checker in files.items():
        target = REPO_ROOT / rel
        if not target.is_file():
            continue
        text = target.read_text(encoding="utf-8")
        texts[rel] = text
        print(f"\n=== {rel} ===")
        items = checker(text)
        total_items += len(items)
        for fp, ok, msg in items:
            mark = "[OK]  " if ok else "[FAIL]"
            print(f"{mark} {fp} {msg}")
            if not ok:
                all_fails.append((rel, fp, msg))

    # 跨文件：K2 六视图并集
    union_views: set[str] = set()
    for rel in (SQL_03, SQL_05):
        stmts, _ = parse_statements(texts.get(rel, ""))
        if stmts:
            for stmt in stmts:
                name = view_name_of_create(stmt)
                if name:
                    union_views.add(name)
    ok = union_views == K2_SIX_VIEWS
    total_items += 1
    mark = "[OK]  " if ok else "[FAIL]"
    print(f"\n{mark} OV-K2-SIX-VIEWS 六视图并集恰为 K2 全集：{sorted(union_views)}")
    if not ok:
        all_fails.append((
            "跨文件", "OV-K2-SIX-VIEWS",
            f"六视图并集必须恰为 {sorted(K2_SIX_VIEWS)}，实际 {sorted(union_views)}",
        ))

    # 跨文件：语义口径 ↔ DDL 视图列对齐（Phase 1D 契约 K4）
    catalog_path = REPO_ROOT / CATALOG_YAML
    catalog_exists = catalog_path.is_file()
    total_items += 1
    mark = "[OK]  " if catalog_exists else "[FAIL]"
    print(f"{mark} OV-CAT-FILE-EXISTS {CATALOG_YAML}" + ("" if catalog_exists else "（文件缺失）"))
    if not catalog_exists:
        all_fails.append((CATALOG_YAML, "OV-CAT-FILE-EXISTS", f"文件不存在：{catalog_path}"))
    else:
        catalog, err = load_catalog(catalog_path.read_text(encoding="utf-8"))
        total_items += 1
        ok = catalog is not None
        mark = "[OK]  " if ok else "[FAIL]"
        print(f"{mark} OV-CAT-LOAD 语义口径 YAML 解析" + ("" if ok else f"（{err}）"))
        if not ok:
            all_fails.append((CATALOG_YAML, "OV-CAT-LOAD", err))
        else:
            # 从 03+05 提取 {DDL 视图名: SELECT 输出列清单}
            ddl_view_columns: dict[str, list[str]] = {}
            for rel in (SQL_03, SQL_05):
                stmts, _ = parse_statements(texts.get(rel, ""))
                if not stmts:
                    continue
                for stmt in stmts:
                    name = view_name_of_create(stmt)
                    if name:
                        ddl_view_columns[name] = select_output_columns(stmt)
            print("\n=== catalog ↔ DDL 对齐（契约 K4）===")
            for fp, item_ok, msg in check_catalog_rls_alignment(catalog, ddl_view_columns):
                total_items += 1
                mark = "[OK]  " if item_ok else "[FAIL]"
                print(f"{mark} {fp} {msg}")
                if not item_ok:
                    all_fails.append((CATALOG_YAML, fp, msg))

    print()
    if all_fails:
        print(f"RESULT: FAIL（{len(all_fails)} 项断言未通过，共 {total_items} 项）")
        for rel, fp, msg in all_fails:
            print(f"  - [{rel}] {fp} {msg}")
        return 1
    print(f"RESULT: PASS（3 个 SQL 文件全部 {total_items} 项静态断言通过）")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # pragma: no cover - 老版本 Python 兜底
        pass
    sys.exit(main())
