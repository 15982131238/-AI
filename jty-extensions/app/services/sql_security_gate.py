# -*- coding: utf-8 -*-
"""sql_security_gate —— 确定性 sqlglot AST 安全门禁（Phase 1C · 分支 A · 契约 K1）。

任何模型生成或人写的候选 SQL 一律视作**不可信输入**（红线 6）：解析为抽象语法树后
按 Fail-Closed 策略逐条核验，任何一条规则命中即整体拒绝（``ok=False`` 且
``safe_sql=None``），绝不"只报警告放行"。全部规则逐字对齐
``docs/交通院企业AI平台实施方案.md`` §6.2 的权威参考实现，并在 sqlglot 30.35.0
实测锁定版本下验证（冒烟证据见批次日记）。

核验规则（顺序即执行顺序，全部通过后才进入改写阶段）：
1. 单语句：``sqlglot.parse`` 恰好产出 1 条语句；解析失败即拒（E_PARSE）。
2. 只读根：仅 ``Select`` / ``Union`` / ``Intersect`` / ``Except``（E_NON_SELECT_ROOT）。
3. 全树写节点拦截：Insert/Update/Delete/Drop/Create/Alter/Merge/Command/Into/
   Lock/Commit/Rollback/Transaction/Copy/LoadData/Grant/Revoke（含 CTE 内隐藏写，
   E_WRITE_NODE）。
4. NATURAL JOIN 全树拦截（E_NATURAL_JOIN）。
5. 全作用域禁 ``SELECT *`` / ``t.*``（仅豁免 ``COUNT(*)``，E_SELECT_STAR）。
6. 物理表白名单（校验全部 ``exp.Table``，E_UNAUTHORIZED_TABLE）；表名比对之外
   **补库限定符判定**（Phase 1D 契约 K4）：``tbl.db`` 或 ``tbl.catalog``
   非空时，库名段必须全部落在 ``allowed_databases`` 内；``allowed_databases`` 为
   ``None`` 或空集时任何库限定符即拒（Fail-Closed）——违规码仍为
   E_UNAUTHORIZED_TABLE。
6a. **CTE 作用域可见性判定**（20261210-2100-deploy-smoke 批次破口修复）：基线实现
   把全部 CTE 名收成**扁平集合**，凡表引用名等于任一 CTE 名即整体豁免校验——
   同名 CTE 可把物理表（带库限定符的表、院级专属视图）包起来逃过白名单 / 库名 /
   院级专属 / RLS 改写。修复后判定一个表引用是否为「CTE 引用」必须**同时**满足：
   ① 引用不带库 / catalog 限定符；② 该名字在**引用所处位置可见**——在第 k 个 CTE
   的定义体内只可见第 1~k-1 个（更早定义的）CTE，非递归 WITH 时看不见自己也
   看不见后面定义的；在主查询中可见全部 CTE。其余一切表引用一律按物理表处理
   （Fail-Closed：宁可多校验，不可漏校验），完整走库名判定 / 白名单 / 院级专属 /
   RLS 原位改写，并计入被引用表清单。
6b. 院级专属视图判定（Phase 1D 契约 K4 / 裁决 J2）：**在违规收集阶段**，若调用方
   传入受限视野（``allowed_dept_ids is not None``，空列表仍由改写阶段报
   E_EMPTY_DEPT_SCOPE）而查询命中 ``academy_only_tables`` → 直接拒绝
   （E_ACADEMY_ONLY_TABLE），绝不进入 RLS 改写（四审计视图收归院级专属，
   不做行级收敛的降级放行）。
6c. **递归查询（``WITH RECURSIVE``）一律拒绝**（E_RECURSIVE_CTE）：现有契约与
   夹具均未要求支持递归查询，取最保守口径（Fail-Closed）直接拒，文案为通俗
   中文、不含任何技术细节。
7. PII 列黑名单（全作用域全部 ``exp.Column``，E_PII_COLUMN）。
8. 危险函数拦截（覆盖内置 ``exp.Func`` 与未识别 ``exp.Anonymous``，
   E_DANGEROUS_FUNC）。

通过后的改写（按方言重新编译，仅输出 AST 编译产物）：
9. RLS 部门行级原位改写：对带 ``rls_dept_column`` 的受控表原位替换为派生子查询
   ``(SELECT * FROM view WHERE dept_id IN (...)) AS alias``；``allowed_dept_ids=None``
   为院级视野豁免；空列表 → 拒绝（E_EMPTY_DEPT_SCOPE）。
10. 强制 LIMIT ≤ ``max_limit``：已有更小 LIMIT 保留，缺失或更大则收紧。

violation 消息形态统一为 ``"E_XXX: 中文原因"``，前缀码供测试与前端做集合内断言
（消息正文仅用于人读，不作为断言依据）。

红线对应：
- 红线 6（问数与审计）：本文件是 AST 门禁的唯一定位点；
- 10 秒查询超时与 256KiB 响应封顶属执行通道职责（部署期联调项 R4），不在本层。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

# ---------------------------------------------------------------------------
# 违规码（稳定前缀，供测试/前端做集合内断言；正文中文仅人读）
# ---------------------------------------------------------------------------
CODE_PARSE = "E_PARSE"
CODE_MULTI_STATEMENT = "E_MULTI_STATEMENT"
CODE_NON_SELECT_ROOT = "E_NON_SELECT_ROOT"
CODE_WRITE_NODE = "E_WRITE_NODE"
CODE_NATURAL_JOIN = "E_NATURAL_JOIN"
CODE_SELECT_STAR = "E_SELECT_STAR"
CODE_UNAUTHORIZED_TABLE = "E_UNAUTHORIZED_TABLE"
CODE_ACADEMY_ONLY_TABLE = "E_ACADEMY_ONLY_TABLE"
CODE_PII_COLUMN = "E_PII_COLUMN"
CODE_DANGEROUS_FUNC = "E_DANGEROUS_FUNC"
CODE_EMPTY_DEPT_SCOPE = "E_EMPTY_DEPT_SCOPE"
CODE_RECURSIVE_CTE = "E_RECURSIVE_CTE"

# ---------------------------------------------------------------------------
# 用户可见文案（固定中文，F6）
#
# 问数页是「领导专属」页面，最常见路径是照输入框里的示例输入；
# 基线实现把 sqlglot 的异常原文（含终端转义序列与语句回显）和 AST 类名
# 直接拼进用户可见文案，属内部细节泄漏。此处集中收敛为三条固定中文：
#   * 通俗可行动：说明「怎么改」而不是「解析器报了什么」；
#   * 不含英文异常原文 / 语法树类名 / 终端转义序列；
#   * 不回显用户语句。
# 违规码与判定逻辑不受影响（文案仅在违规码之后附加）。
# ---------------------------------------------------------------------------
MESSAGE_PARSE = (
    "SQL 语句无法识别，请检查语法后重试"
    "（本页面只接受一条查询语句，可参照输入框中的示例，示例前的说明文字不需要输入）"
)
MESSAGE_NON_SELECT_ROOT = "仅允许只读查询语句，不接受其它类型的语句"
MESSAGE_WRITE_NODE = "语句中包含不允许的写入、删除或结构变更操作"
#: 递归查询（``WITH RECURSIVE``）提示：通俗中文，不含英文关键字与语法树类名
MESSAGE_RECURSIVE_CTE = "暂不支持循环引用自身的查询语句，请改写为普通查询后重试"

# ---------------------------------------------------------------------------
# 禁止的写 / DDL / 锁 / 事务节点（派单 K1 逐字清单；属性缺失时自动跳过，
# 保证跨 sqlglot 小版本的前向兼容）
# ---------------------------------------------------------------------------
_FORBIDDEN_NODE_NAMES: tuple[str, ...] = (
    "Insert", "Update", "Delete", "Drop", "Create", "Alter", "Merge",
    "Command", "Into", "Lock", "Commit", "Rollback", "Transaction",
    "Copy", "LoadData", "Grant", "Revoke",
)
FORBIDDEN_NODE_TYPES: tuple[type, ...] = tuple(
    cls for name in _FORBIDDEN_NODE_NAMES if (cls := getattr(exp, name, None)) is not None
)

# ---------------------------------------------------------------------------
# 危险函数黑名单（派单 K1 逐字清单；比对一律 lower + 去引号）
# ---------------------------------------------------------------------------
DANGEROUS_FUNCTIONS: frozenset[str] = frozenset(
    {
        "sleep", "benchmark", "load_file", "utl_file", "pg_read_file",
        "pg_ls_dir", "query_to_xml", "dblink", "xp_cmdshell", "sys_eval",
        "exec", "execute", "extractvalue", "updatexml",
        # Phase 1D 契约 K4 增补：时间盲注（PG）与 MySQL/PG 锁等待类挂死函数
        "pg_sleep", "get_lock", "is_free_lock", "release_lock",
    }
)

#: 只读查询允许的根节点类型（Select / 集合查询；getattr 防旧版本缺属性）
_ALLOWED_ROOT_NAMES: tuple[str, ...] = ("Select", "Union", "Intersect", "Except")
_ALLOWED_ROOT_TYPES: tuple[type, ...] = tuple(
    cls for name in _ALLOWED_ROOT_NAMES if (cls := getattr(exp, name, None)) is not None
)

#: 函数名清洗：sqlglot 对带引号/反引号的函数名可能保留包裹符，比对前剥掉
_FN_NAME_STRIP_CHARS = "`\"'[] "

#: 危险函数调用的词法预扫形态：标识符（含点分链）后紧跟 "("。
#: 背景（sqlglot 30.35.0 实测）：``UTL_FILE.FOO(...)`` 这类包限定调用在 AST 的
#: ``Anonymous.name`` 中只保留末段（"FOO"），包前缀被丢弃，AST 层比对会漏拦
#: 黑名单首段（如 utl_file）。本预扫在**原始文本**上补一层保守词法探测。
_CALL_PATTERN = re.compile(r"([A-Za-z_][A-Za-z0-9_$]*(?:\s*\.\s*[A-Za-z_][A-Za-z0-9_$]*)*)\s*\(")
#: 预扫前剥掉的包裹符（反引号 / 方括号 / 引号；剥除后字符串字面量内容也会
#: 进入扫描——保守方向：宁可误杀注释或字符串中的"函数调用样文本"）
_WRAP_CHARS = "`\"'[]"


def _lexically_flagged_call_segments(raw_sql: str) -> set[str]:
    """词法预扫：返回原始文本中全部"函数调用头"的标识符段（lower、去包裹符）。

    误报面（保守方向，可接受）：字符串字面量 / 注释中出现 ``sleep(...)`` 形态的
    文本也会命中——安全门禁宁可误杀；本仓 golden 样本已核验无此类误伤。
    """
    cleaned = raw_sql
    for ch in _WRAP_CHARS:
        cleaned = cleaned.replace(ch, " ")
    flagged: set[str] = set()
    for match in _CALL_PATTERN.finditer(cleaned):
        for seg in match.group(1).split("."):
            seg_norm = seg.strip().lower()
            if seg_norm:
                flagged.add(seg_norm)
    return flagged


@dataclass
class GateResult:
    """门禁结果（契约 K1）：``ok=False`` 时 ``safe_sql`` 恒为 ``None``。"""

    ok: bool
    safe_sql: str | None
    violations: list[str] = field(default_factory=list)
    referenced_tables: list[str] = field(default_factory=list)


def _normalize_func_name(raw: str) -> str:
    """函数名归一化：去包裹符 + lower（比对黑名单专用）。"""
    return raw.strip(_FN_NAME_STRIP_CHARS).lower()


# ---------------------------------------------------------------------------
# CTE 作用域可见性（20261210-2100-deploy-smoke 批次破口修复）
#
# 判定一个表引用是不是「CTE 引用」，必须**同时**满足两条：
#   ① 引用不带库 / catalog 限定符（带限定符在 MySQL 中一律解析为物理表）；
#   ② 该名字在**引用所处位置可见**：
#      - 在第 k 个 CTE 的定义体内 → 只可见第 1~k-1 个（更早定义的）CTE；
#        非递归 WITH 时看不见自己，也看不见后面定义的 CTE；
#      - 在主查询中 → 可见全部 CTE。
# 其余一切表引用都按物理表处理（Fail-Closed：宁可多校验，不可漏校验）。
# ---------------------------------------------------------------------------

#: sqlglot 把 WITH 子句挂在查询节点的 ``with_`` 参数上（不是 ``with``）
_WITH_ARG_KEY = "with_"


def _iter_value_expressions(value: object):
    """展开参数值中的表达式（列表型参数逐项展开；非表达式值跳过）。"""
    if isinstance(value, list):
        for item in value:
            if isinstance(item, exp.Expression):
                yield item
    elif isinstance(value, exp.Expression):
        yield value


def _with_cte_parts(node: exp.Expression) -> list[exp.CTE]:
    """取出查询节点上的 WITH 子句所定义的 CTE 列表（按定义顺序）。"""
    with_node = node.args.get(_WITH_ARG_KEY)
    if not isinstance(with_node, exp.With):
        return []
    return [cte for cte in with_node.expressions if isinstance(cte, exp.CTE)]


def _iter_table_scopes(root: exp.Expression) -> list[tuple[exp.Table, frozenset[str]]]:
    """遍历 AST，产出 ``(表节点, 该引用位置可见的 CTE 名集合)``。

    可见性规则（MySQL 语义，见本文件模块注释 6a）：
    - 主查询可见本 WITH 全部 CTE；
    - 第 k 个 CTE 的定义体内只可见第 1~k-1 个（更早定义的）CTE；
    - 非递归 WITH 时 CTE 体内看不见自己，也看不见后面定义的 CTE；
    - 嵌套 WITH 的作用域只在其所在查询（含其 CTE 体内）内有效，不外泄。

    拿不准的一律按物理表处理（可见集合中查不到 → 交给调用方按物理表校验）。
    """
    collected: list[tuple[exp.Table, frozenset[str]]] = []

    def visit(node: exp.Expression, visible: frozenset[str]) -> None:
        if isinstance(node, exp.Table):
            collected.append((node, visible))
            return
        if isinstance(node, (exp.Select, exp.SetOperation, exp.Subquery)):
            ctes = _with_cte_parts(node)
            names = [n for n in ((c.alias_or_name or "").lower() for c in ctes) if n]
            # CTE 体内：只可见更早定义的 CTE（非递归时也看不见自己）
            for index, cte in enumerate(ctes):
                visit(cte.this, visible | frozenset(names[:index]))
            inner_visible = visible | frozenset(names)
            if isinstance(node, exp.Subquery):
                visit(node.this, inner_visible)
                return
            for key, value in node.args.items():
                if key == _WITH_ARG_KEY:
                    continue
                for child in _iter_value_expressions(value):
                    visit(child, inner_visible)
            return
        if isinstance(node, exp.With):
            # 兜底：WITH 出现在查询节点之外时的处理（CTE 名不加入外层可见集，
            # 即外层同名引用按物理表校验——Fail-Closed 方向）。
            ctes = [c for c in node.expressions if isinstance(c, exp.CTE)]
            names = [n for n in ((c.alias_or_name or "").lower() for c in ctes) if n]
            for index, cte in enumerate(ctes):
                visit(cte.this, visible | frozenset(names[:index]))
            return
        for value in node.args.values():
            for child in _iter_value_expressions(value):
                visit(child, visible)

    visit(root, frozenset())
    return collected


class SQLSecurityGate:
    """确定性 sqlglot AST 安全门禁（红线 6；契约 K1）。

    :param dialect: sqlglot 方言名（``mysql`` / ``postgres`` / ``oracle`` 等），
        决定解析与编译行为；本项目语义口径文件锁定 ``mysql``。
    :param allowed_tables: 物理视图/表白名单，``{视图名小写: rls 部门列名或 None}``；
        值为 ``None`` 表示该表参与白名单但**不**参与 RLS 行级改写。
    :param pii_denylist: PII 列黑名单（大小写不敏感）。
    :param max_limit: 强制行数上限（红线 6：500）。
    :param allowed_databases: 允许出现的库名集合（小写比对；Phase 1D 契约 K4）。
        ``None`` 或空集 = 不允许任何库限定符（``tbl.db`` 或 ``tbl.catalog`` 非空
        即拒），Fail-Closed；缺省 ``None``。
    :param academy_only_tables: 院级专属表集合（Phase 1D 契约 K4 / 裁决 J2）。
        受限视野（``allowed_dept_ids is not None``）查询命中即拒
        （E_ACADEMY_ONLY_TABLE）；缺省 ``None`` = 无院级专属表。
    """

    def __init__(
        self,
        dialect: str,
        allowed_tables: dict[str, str | None],
        pii_denylist: set[str],
        max_limit: int = 500,
        allowed_databases: set[str] | None = None,
        academy_only_tables: set[str] | None = None,
    ) -> None:
        self.dialect = dialect
        #: 全部键统一小写，比对时也统一小写（大小写不敏感白名单）
        self.allowed_tables: dict[str, str | None] = {
            k.lower(): (v.lower() if isinstance(v, str) else v)
            for k, v in allowed_tables.items()
        }
        self.pii_denylist: set[str] = {c.lower() for c in pii_denylist}
        self.max_limit = int(max_limit)
        #: 库名白名单（小写归一）；None/空集 = 拒绝一切库限定符（Fail-Closed）
        self.allowed_databases: set[str] | None = (
            {str(d).lower() for d in allowed_databases} if allowed_databases else None
        )
        #: 院级专属表集合（小写归一）；None 归一为空集 = 无该约束
        self.academy_only_tables: frozenset[str] = frozenset(
            str(t).lower() for t in (academy_only_tables or ())
        )

    # ------------------------------------------------------------------
    # 主入口
    # ------------------------------------------------------------------
    def validate_and_rewrite(
        self,
        raw_sql: str,
        allowed_dept_ids: list[int] | None,
    ) -> GateResult:
        """校验并改写一条候选 SQL（Fail-Closed，契约 K1）。

        :param raw_sql: 不可信的候选 SQL 文本。
        :param allowed_dept_ids: 允许查看的部门 id 列表；``None`` 为院级视野豁免
            RLS；空列表表示身份无可见部门范围 → 直接拒绝。
        :return: :class:`GateResult`；拒绝时 ``safe_sql`` 恒为 ``None``。
        """
        violations: list[str] = []

        # -- 1) 解析（Fail-Closed：任何解析异常整体拒绝） -------------------
        try:
            statements = [
                s for s in sqlglot.parse(raw_sql, read=self.dialect) if s is not None
            ]
        except (SqlglotError, RecursionError):
            # F6：用户可见文案不得含解析器异常原文、终端转义序列或语句回显；
            # 违规码与 Fail-Closed 行为不变（内部细节仅供服务端排查，不入文案）。
            return GateResult(
                False,
                None,
                [f"{CODE_PARSE}: {MESSAGE_PARSE}"],
                [],
            )

        # -- 2) 单语句 ------------------------------------------------------
        if len(statements) != 1:
            return GateResult(
                False,
                None,
                [f"{CODE_MULTI_STATEMENT}: 仅允许单条查询语句，检测到 {len(statements)} 条"],
                [],
            )

        ast = statements[0]

        # -- 3) 只读根节点 --------------------------------------------------
        if not isinstance(ast, _ALLOWED_ROOT_TYPES):
            # F6：不向用户暴露语法树类名（如 Column）
            return GateResult(
                False,
                None,
                [f"{CODE_NON_SELECT_ROOT}: {MESSAGE_NON_SELECT_ROOT}"],
                [],
            )

        # -- 3b) 递归查询（WITH RECURSIVE）一律拒绝（Fail-Closed）------------
        #    现有契约与夹具均未要求支持递归查询；递归语义下的「自引用即 CTE」
        #    判定会与同名遮蔽破口纠缠，故取最保守口径：整体拒绝。
        #    文案为通俗中文，不含英文关键字与语法树类名。
        for with_node in ast.find_all(exp.With):
            if with_node.args.get("recursive"):
                return GateResult(
                    False,
                    None,
                    [f"{CODE_RECURSIVE_CTE}: {MESSAGE_RECURSIVE_CTE}"],
                    [],
                )

        # -- 4) 全树写节点（含 CTE 隐藏写）与 NATURAL JOIN -------------------
        for node in ast.walk():
            if isinstance(node, FORBIDDEN_NODE_TYPES):
                # F6：不向用户暴露语法树节点类名（如 Delete）
                violations.append(f"{CODE_WRITE_NODE}: {MESSAGE_WRITE_NODE}")
            if isinstance(node, exp.Join):
                method = node.args.get("method")
                if method and "NATURAL" in str(method).upper():
                    violations.append(f"{CODE_NATURAL_JOIN}: 禁止使用 NATURAL JOIN")

        # -- 5) 全作用域禁 SELECT * / t.*（仅豁免 COUNT(*)）------------------
        for star in ast.find_all(exp.Star):
            if not isinstance(star.parent, exp.Count):
                violations.append(
                    f"{CODE_SELECT_STAR}: 禁止使用 SELECT *，请显式指定查询字段"
                )

        # -- 6) 物理表白名单（CTE 作用域可见性 + 库限定符判定）-----------------
        #    CTE 引用判定必须同时满足：① 不带库 / catalog 限定符；
        #    ② 该名字在**引用所处位置可见**（见 _iter_table_scopes 注释）。
        #    其余一律按物理表处理（Fail-Closed），并计入被引用表清单。
        target_table_nodes: list[exp.Table] = []
        physical_tables: set[str] = set()
        for tbl, visible_ctes in _iter_table_scopes(ast):
            tname = (tbl.name or "").lower()
            if not tname:
                continue
            has_qualifier = bool((tbl.db or "").strip() or (tbl.catalog or "").strip())
            if not has_qualifier and tname in visible_ctes:
                # CTE 引用（非物理表）：不计入引用表清单，不做 RLS 改写
                continue
            physical_tables.add(tname)
            # 库限定符判定（Phase 1D 契约 K4）：db/catalog 任一段非空即须逐段
            # 落在 allowed_databases 内（小写比对）；None/空集 = 任何库限定符即拒
            qualified_name = ".".join(
                part for part in ((tbl.catalog or ""), (tbl.db or ""), (tbl.name or "")) if part
            )
            db_ok = True
            if (tbl.db or "").strip() or (tbl.catalog or "").strip():
                if not self.allowed_databases:
                    db_ok = False
                    violations.append(
                        f"{CODE_UNAUTHORIZED_TABLE}: 禁止使用库限定符（未配置允许库名）: "
                        f"{qualified_name}"
                    )
                else:
                    for part in ((tbl.catalog or "").lower(), (tbl.db or "").lower()):
                        if part and part not in self.allowed_databases:
                            db_ok = False
                            violations.append(
                                f"{CODE_UNAUTHORIZED_TABLE}: 库名不在允许清单内: {qualified_name}"
                            )
                            break
            if tname not in self.allowed_tables:
                violations.append(
                    f"{CODE_UNAUTHORIZED_TABLE}: 访问未授权数据表/视图: {tbl.name}"
                )
            elif db_ok:
                target_table_nodes.append(tbl)

        # -- 6b) 院级专属视图判定（违规收集阶段，绝不进入 RLS 改写）----------
        #    受限视野 = allowed_dept_ids is not None（空列表由改写阶段报
        #    E_EMPTY_DEPT_SCOPE，此处不提前拦截空列表自身）；命中即整体拒绝。
        if allowed_dept_ids is not None and self.academy_only_tables:
            for tname in sorted(physical_tables & self.academy_only_tables):
                violations.append(
                    f"{CODE_ACADEMY_ONLY_TABLE}: 院级专属数据视图仅限院级视野访问: {tname}"
                )

        # -- 7) 全作用域 PII 列黑名单 ----------------------------------------
        for col in ast.find_all(exp.Column):
            cname = (col.name or "").lower()
            if cname in self.pii_denylist:
                violations.append(f"{CODE_PII_COLUMN}: 禁止引用敏感列: {col.name}")

        # -- 8) 危险函数（覆盖内置 Func 与未识别 Anonymous）-------------------
        #    加固：包限定调用（如 Oracle 风格 UTL_FILE.FOO(...)）在 sqlglot 的
        #    Anonymous.name 中会丢失包前缀（实测 30.35.0 三方言均只保留末段，
        #    单节点编译文本亦丢前缀），故补充原始文本词法预扫做逐段比对——
        #    AST 层函数名与词法层标识符段并集后对黑名单求交，任一命中即拦截
        #    （偏保守安全方向；逐命中报告，天然去重）。
        ast_func_names: set[str] = set()
        for fn in ast.find_all(exp.Func):
            if isinstance(fn, exp.Anonymous):
                fname = _normalize_func_name(fn.name or "")
            else:
                fname = _normalize_func_name(fn.sql_name())
            if fname:
                ast_func_names.add(fname)
        all_call_names = ast_func_names | _lexically_flagged_call_segments(raw_sql)
        for fname in sorted(all_call_names & DANGEROUS_FUNCTIONS):
            violations.append(f"{CODE_DANGEROUS_FUNC}: 检测到禁止调用的危险函数: {fname}")

        if violations:
            return GateResult(False, None, violations, sorted(physical_tables))

        # ------------------------------------------------------------------
        # 以下为改写阶段（仅在零违规时执行；输出一律为 AST 按方言重新编译）
        # ------------------------------------------------------------------

        # -- 9) RLS 部门行级原位改写 ----------------------------------------
        #    基于预先捕获的节点快照逐一 replace（避免 transform 递归死循环）；
        #    不采用外层 WHERE 拼接（易被 UNION/子查询/CTE 逃逸）。
        if allowed_dept_ids is not None:
            if not allowed_dept_ids:
                return GateResult(
                    False,
                    None,
                    [f"{CODE_EMPTY_DEPT_SCOPE}: 当前用户未分配可见部门范围"],
                    sorted(physical_tables),
                )
            dept_literals = [exp.Literal.number(int(d)) for d in allowed_dept_ids]
            for tbl in target_table_nodes:
                tname = (tbl.name or "").lower()
                rls_col = self.allowed_tables.get(tname)
                if not rls_col:
                    continue  # 白名单值 None：该表不做 RLS（如全局字典类只读视图）
                alias = tbl.alias or tbl.name
                scoped = (
                    exp.select(exp.Star())
                    .from_(exp.table_(tbl.name, db=tbl.db))
                    .where(exp.In(this=exp.column(rls_col), expressions=dept_literals))
                    .subquery(alias=alias)
                )
                tbl.replace(scoped)

        # -- 10) 强制 LIMIT ≤ max_limit（已有更小 LIMIT 保留，方言编译）------
        limit_node = ast.args.get("limit")
        need_override = True
        if isinstance(limit_node, exp.Limit) and isinstance(limit_node.expression, exp.Literal):
            try:
                if int(limit_node.expression.this) <= self.max_limit:
                    need_override = False
            except (TypeError, ValueError):
                pass  # 非数字字面量一律收紧为 max_limit
        if need_override:
            ast.set("limit", exp.Limit(expression=exp.Literal.number(self.max_limit)))

        return GateResult(True, ast.sql(dialect=self.dialect), [], sorted(physical_tables))
