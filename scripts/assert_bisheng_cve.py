#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
assert_bisheng_cve.py —— BISHENG v3.0.2 基座三 CVE 源码级防护核验（K8，只读）。

批次：20261205-1710-phase1d（分支 E）。派单契约见 .workflow/runs/.../00_plan.md §3 K8。

对三 CVE 逐项输出「结论 + 证据（文件:行号 + 关键代码行）」；判定基于
「端点/符号 → 应具备的保护形态」**显式清单**（见下方 *_REQUIRED_PATTERNS 常量），
不依赖单一字面量计数（例如不能只数 ``get_login_user`` 出现次数——
``get_login_user_from_ws``、``@open_api_scope(...) + get_open_api_operator() +
require_business_action(action="use")``、``/report/callback`` 的
``aget_edit_session(key) + can_edit`` 编辑会话归属保护均属等价有效形态）。

核验对象（--source-dir 指向基座 backend 包目录，例如
``<主仓根>/bisheng/src/backend/bisheng``）；**基座目录只读**，本脚本只读取文件，
不写入任何内容（执行前后由验收流程以 ``git -C <基座> status --porcelain`` 为空把关）。

退出码语义（派单契约固定）：
  0 = 三项 CVE 全部有防护证据（逐项 文件:行号 输出）；
  1 = 存在未通过或**无法静态证明**的检查项（如实输出"无法静态证明"及已检索
      位置，绝不放宽判定凑 0——诚实纪律优先于退出码）；
  3 = 参数错误（--source-dir 缺失 / 不是目录 / 未知参数）。

依赖约束：仅 Python 标准库（红线 2 / 派单契约）；单文件；Windows 控制台兼容。
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

# ---------------------------------------------------------------------------
# 退出码常量（派单契约固定语义）
# ---------------------------------------------------------------------------
EXIT_OK = 0                  # 三项全部有防护证据
EXIT_EVIDENCE_MISSING = 1    # 有项未通过 / 无法静态证明
EXIT_USAGE_ERROR = 3         # 参数错误（缺失 / 非目录 / 未知参数）

REPORT_SCHEMA = "bisheng_cve_assert_report/v1"

#: 读取文件时的单文件大小上限（基座均为普通源码文件，防御异常大文件）
MAX_FILE_BYTES = 2 * 1024 * 1024

# ---------------------------------------------------------------------------
# 端点窗口提取：@router.<method>("path" 装饰器 → 窗口 = 装饰器行到下一个
# 顶级语句（无缩进非空行）之前。窗口覆盖装饰器链 + 函数签名 + 函数体。
# ---------------------------------------------------------------------------
ROUTE_DECORATOR_RE = re.compile(
    r"""^@router\.(?P<method>get|post|put|delete|patch|websocket)\(\s*['"](?P<path>[^'"]+)['"]"""
)

# ---------------------------------------------------------------------------
# 保护形态清单（显式、可静态断言；派单 K8 认可形态）
# ---------------------------------------------------------------------------
# 登录身份形态：HTTP 端点依赖注入 / WebSocket 握手身份 / OpenAPI 主体
LOGIN_USER_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"Depends\s*\(\s*UserPayload\.get_login_user"),
    re.compile(r"\bget_login_user_from_ws\b"),
    re.compile(r"\bget_open_api_operator\b"),
)
# OpenAPI 作用域装饰器
OPEN_API_SCOPE_RE = re.compile(r"@open_api_scope\s*\(")
# 业务动作鉴权（use = 执行类权限）
REQUIRE_BUSINESS_ACTION_RE = re.compile(r"require_business_action\s*\(")
# 编辑会话归属保护（/report/callback 无用户身份端点的等价保护）
EDIT_SESSION_RE = re.compile(r"aget_edit_session\s*\(")
CAN_EDIT_RE = re.compile(r"can_edit\b")

# CVE-2026-130840：动态密钥解析形态
RESOLVE_JWT_SECRET_DEF_RE = re.compile(r"^def\s+resolve_jwt_secret\s*\(", re.MULTILINE)
SECRETS_TOKEN_URLSAFE_RE = re.compile(r"secrets\.token_urlsafe\s*\(")
LEGACY_SECRETS_RE = re.compile(r"LEGACY_JWT_SECRETS\s*[:=]")
RESOLVE_CALL_RE = re.compile(r"resolve_jwt_secret\s*\(\s*\)")
# jwt_secret 赋值行的安全右侧形态（空默认 / 环境变量注入 / Field 无字符串 default）
JWT_ASSIGN_LINE_RE = re.compile(
    r"^\s*(?P<key>jwt_secret|jwt_secret_key|jwt_secret_token)\b\s*[:=]\s*(?P<rhs>.+?)\s*$"
)
SAFE_DEFAULT_RES: tuple[re.Pattern[str], ...] = (
    re.compile(r"""^\s*(?:str\s*)?=\s*(""|''|f["']["'])\s*(?:#.*)?$"""),  # jwt_secret: str = ""
    re.compile(r"\bos\.(getenv|environ)"),
)
UNSAFE_STRING_DEFAULT_RE = re.compile(r"""['"][^'"]+['"]""")

# CVE-2026-111363：服务层归属 / 授权校验形态（显式认可清单，**AST 语法树级**）。
# 入口仅"认证"（登录）不等于"授权"（归属）；IDOR 防护必须落在对
# file_id/knowledge 归属或权限的**真实调用 / 真实比较节点**上。
# （批次 20261225-1841-regtail：C2 由文本级正则升级为 ast 模块语法树级判定 ——
# 旧文本级窗口匹配会把注释 / docstring 里的形态字样误当证据（launch-blockers
# 变异 V3-2 实证「仅删鉴权语句、留注释仍 PASS」），AST 化后注释与 docstring
# 在 ast.parse 阶段即被丢弃，不再产生证据。）
#: 被调名的**精确名**认可形态（Call.func 为 Name / Attribute.attr 时逐字比对）
OWNERSHIP_CALLEE_EXACT_NAMES: frozenset[str] = frozenset(
    {"require_business_action", "can_edit", "check_user_is_admin", "check_user_is_group_admin"}
)
#: 被调名的**精确名**认可形态（permission_service 前缀：属性链上任一级标识符）
OWNERSHIP_CHAIN_PREFIX = "permission_service"


def ownership_callee_matched(name: str) -> bool:
    """被调名是否命中 AST 认可形态集（原文本级 OWNERSHIP_PATTERN_RES 的等价符号化）。

    认可形态（与派单契约逐字对应）：
      require_business_action / can_edit / check_user_is_admin|group_admin（精确名）、
      *_with_auth（后缀）、ensure_*（前缀）、check_*auth*（check 开头且含 auth）、
      _load_*permission*（_load_ 开头且含 permission）。
    """
    if name in OWNERSHIP_CALLEE_EXACT_NAMES:
        return True
    return (
        name.endswith("_with_auth")
        or name.startswith("ensure_")
        or (name.startswith("check_") and "auth" in name)
        or (name.startswith("_load_") and "permission" in name)
    )

# 源码扫描忽略目录（只读检索 file_bbox 引用时使用）
SKIP_DIR_NAMES = {
    ".git", "__pycache__", "node_modules", ".venv", "venv",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build",
}


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def read_lines(path: Path) -> list[str]:
    """读文件为行列表（1-based 行号由调用方按下标+1 计算）。"""
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"文件超过读取上限 {MAX_FILE_BYTES} 字节: {path}")
    return path.read_text(encoding="utf-8", errors="replace").splitlines()


@dataclass
class Evidence:
    """单条防护证据：相对路径 + 1-based 行号 + 关键代码行原文。"""
    file_rel: str
    line_no: int
    code: str

    def as_dict(self) -> dict[str, Any]:
        return {"file": self.file_rel, "line": self.line_no, "code": self.code.strip()}


@dataclass
class CheckResult:
    """单项检查结果。"""
    cve: str
    check_id: str
    description: str
    passed: bool
    evidence: list[Evidence] = field(default_factory=list)
    missing_patterns: list[str] = field(default_factory=list)
    searched_locations: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "check_id": self.check_id,
            "description": self.description,
            "status": "pass" if self.passed else "fail",
            "evidence": [e.as_dict() for e in self.evidence],
            "missing_patterns": self.missing_patterns,
            "searched_locations": self.searched_locations,
        }


@dataclass
class EndpointWindow:
    """一个路由端点的窗口：method / path / 行区间（1-based 闭区间）。"""
    method: str
    path: str
    start: int
    end: int

    def text(self, lines: list[str]) -> str:
        return "\n".join(lines[self.start - 1:self.end])


def extract_endpoint_windows(lines: list[str]) -> list[EndpointWindow]:
    """提取全部 @router.<method>("path") 端点窗口。

    窗口构成：首个 @router 装饰器行 → 装饰器链（可叠加多层，如
    ``@open_api_scope``）→ 无缩进的 ``def``/``async def`` 行 → 函数体，
    到下一个顶级语句（无缩进非空非装饰器行）之前结束。
    注意 ``def`` 行本身是无缩进顶级语句，须在跳过装饰器链后把 def 行
    计入窗口，再从函数体继续扩展（否则窗口会在 def 行处截断）。
    """
    windows: list[EndpointWindow] = []
    i = 0
    n = len(lines)
    while i < n:
        m = ROUTE_DECORATOR_RE.match(lines[i])
        if not m:
            i += 1
            continue
        start = i + 1  # 1-based，含首个装饰器行
        # 阶段 1：跳过装饰器链与装饰器间空行，定位 def 行
        j = i
        while j < n and (lines[j].lstrip().startswith("@") or not lines[j].strip()):
            j += 1
        # def 行计入窗口（若存在），从其下一行开始扩展函数体窗口
        if j < n:
            j += 1
        # 阶段 2：窗口扩展到下一个顶级语句（无缩进非空行）之前
        while j < n:
            line = lines[j]
            if line.strip() and not line[0].isspace():
                break
            j += 1
        windows.append(EndpointWindow(m.group("method"), m.group("path"), start, j))
        i = j
    return windows


def find_endpoint(
    windows: list[EndpointWindow],
    method: str,
    path: str,
) -> EndpointWindow | None:
    """按 method + 精确路径定位端点窗口。"""
    for w in windows:
        if w.method == method and w.path == path:
            return w
    return None


def find_pattern_lines(
    lines: list[str],
    pattern: re.Pattern[str],
    start: int,
    end: int,
) -> list[int]:
    """在 [start, end]（1-based 闭区间）行范围内检索形态命中行号。"""
    hits: list[int] = []
    for idx in range(start - 1, min(end, len(lines))):
        if pattern.search(lines[idx]):
            hits.append(idx + 1)
    return hits


def extract_function_window(
    lines: list[str],
    def_re: re.Pattern[str],
) -> tuple[int, int] | None:
    """定位函数定义窗口（1-based 闭区间），找不到返回 None。

    窗口从 def 行起，到下一个缩进 <= def 行缩进的非空行之前（涵盖函数体）。
    """
    for idx, line in enumerate(lines):
        if not def_re.search(line):
            continue
        indent = len(line) - len(line.lstrip())
        j = idx + 1
        while j < len(lines):
            cur = lines[j]
            if cur.strip():
                cur_indent = len(cur) - len(cur.lstrip())
                if cur_indent <= indent:
                    break
            j += 1
        return idx + 1, j
    return None


def window_evidence(
    label: str,
    lines: list[str],
    window: tuple[int, int],
    any_of: list[tuple[str, re.Pattern[str]]],
    all_of: list[tuple[str, re.Pattern[str]]],
    file_rel: str,
) -> tuple[list[Evidence], list[str]]:
    """对窗口内两组形态取证。

    - ``any_of``（或组）：组内**至少一个**命中即视为满足（等价保护形态互斥
      使用时采用此语义，如 HTTP/WS/OpenAPI 各自的登录身份形态）；
    - ``all_of``（与组）：组内**全部**命中才视为满足（多重防护叠加时采用
      此语义，如 open 端点的 scope + 主体 + 业务动作鉴权）。

    :return: (证据列表, 缺失形态描述列表)。证据取每组全部命中形态的首行。
    """
    evidence: list[Evidence] = []
    missing: list[str] = []
    # 或组：任一命中即满足；证据取全部命中形态首行
    any_hit = False
    for name, pattern in any_of:
        hits = find_pattern_lines(lines, pattern, window[0], window[1])
        if hits:
            any_hit = True
            line_no = hits[0]
            evidence.append(Evidence(file_rel, line_no, lines[line_no - 1]))
    if any_of and not any_hit:
        names = " / ".join(name for name, _ in any_of)
        missing.append(f"{label} 任一形态均未命中（应具备其一）: {names}")
    # 与组：全部命中才满足
    for name, pattern in all_of:
        hits = find_pattern_lines(lines, pattern, window[0], window[1])
        if hits:
            line_no = hits[0]
            evidence.append(Evidence(file_rel, line_no, lines[line_no - 1]))
        else:
            missing.append(f"{label} 未命中必需形态: {name}")
    # 证据去重（同一行可能同时命中或组多个等价形态，如
    # Depends(UserPayload.get_login_user_from_ws) 前缀与全名各命中一次）
    deduped: dict[tuple[str, int], Evidence] = {}
    for ev in evidence:
        deduped.setdefault((ev.file_rel, ev.line_no), ev)
    return list(deduped.values()), missing


# ---------------------------------------------------------------------------
# 单项检查定义与执行
# ---------------------------------------------------------------------------
def check_settings_empty_default(source_dir: Path) -> CheckResult:
    """130840-A1：settings 中 jwt_secret 无非空字面量出厂默认。"""
    rel = "core/config/settings.py"
    result = CheckResult(
        cve="CVE-2026-130840",
        check_id="130840-A1",
        description="core/config/settings.py 的 jwt_secret 默认值非硬编码字面量（空默认/环境注入/无默认）",
        passed=False,
    )
    path = source_dir / rel
    result.searched_locations.append(str(path))
    if not path.is_file():
        result.missing_patterns.append(f"目标文件不存在: {rel}")
        return result
    lines = read_lines(path)
    assigns = [(i + 1, JWT_ASSIGN_LINE_RE.match(line)) for i, line in enumerate(lines)]
    assigns = [(no, m) for no, m in assigns if m]
    if not assigns:
        result.searched_locations.append(f"{rel} 全文（未发现 jwt_secret 赋值行）")
        result.missing_patterns.append("未发现 jwt_secret 赋值行（无法静态证明无出厂默认）")
        return result
    unsafe = []
    for no, m in assigns:
        rhs = m.group("rhs")
        if any(p.search(rhs) for p in SAFE_DEFAULT_RES):
            result.evidence.append(Evidence(rel, no, lines[no - 1]))
        elif UNSAFE_STRING_DEFAULT_RE.search(rhs):
            unsafe.append(no)
    if unsafe:
        result.missing_patterns.append(
            f"发现疑似硬编码字面量默认（行: {unsafe}）"
        )
        result.searched_locations.extend(f"{rel}:{no}" for no in unsafe)
        return result
    if result.evidence:
        result.passed = True
    else:
        result.missing_patterns.append("jwt_secret 赋值右侧既非安全形态也非字面量，无法静态判定")
    return result


def check_resolve_jwt_secret(source_dir: Path) -> CheckResult:
    """130840-A2：存在 resolve_jwt_secret 动态解析（生成 + 遗留默认值黑名单）。"""
    rel = "user/domain/services/jwt_secret.py"
    result = CheckResult(
        cve="CVE-2026-130840",
        check_id="130840-A2",
        description="user/domain/services/jwt_secret.py 存在 resolve_jwt_secret 动态解析（首启生成 + 遗留公开默认值黑名单）",
        passed=False,
    )
    path = source_dir / rel
    result.searched_locations.append(str(path))
    if not path.is_file():
        result.missing_patterns.append(f"目标文件不存在: {rel}")
        return result
    lines = read_lines(path)
    all_of = [
        ("def resolve_jwt_secret（动态解析入口）", RESOLVE_JWT_SECRET_DEF_RE),
        ("secrets.token_urlsafe（首启随机生成）", SECRETS_TOKEN_URLSAFE_RE),
        ("LEGACY_JWT_SECRETS（公开遗留默认值黑名单）", LEGACY_SECRETS_RE),
    ]
    evidence, missing = window_evidence(rel, lines, (1, len(lines)), [], all_of, rel)
    result.evidence = evidence
    result.missing_patterns = missing
    result.passed = not missing
    return result


def check_auth_uses_resolve(source_dir: Path) -> CheckResult:
    """130840-A3：认证服务装配点调用 resolve_jwt_secret()。"""
    rel = "user/domain/services/auth.py"
    result = CheckResult(
        cve="CVE-2026-130840",
        check_id="130840-A3",
        description="user/domain/services/auth.py 以 resolve_jwt_secret() 取签名密钥（不再读出厂字面量）",
        passed=False,
    )
    path = source_dir / rel
    result.searched_locations.append(str(path))
    if not path.is_file():
        result.missing_patterns.append(f"目标文件不存在: {rel}")
        return result
    lines = read_lines(path)
    hits = find_pattern_lines(lines, RESOLVE_CALL_RE, 1, len(lines))
    if hits:
        no = hits[0]
        result.evidence.append(Evidence(rel, no, lines[no - 1]))
        result.passed = True
    else:
        result.searched_locations.append(f"{rel} 全文")
        result.missing_patterns.append("未命中形态: resolve_jwt_secret() 调用")
    return result


def make_endpoint_check(
    cve: str,
    check_id: str,
    description: str,
    file_rel: str,
    method: str,
    path: str,
    any_of: list[tuple[str, re.Pattern[str]]] | None = None,
    all_of: list[tuple[str, re.Pattern[str]]] | None = None,
) -> Callable[[Path], CheckResult]:
    """构造"指定端点窗口命中保护形态"的检查函数。

    ``any_of``（或组：等价保护形态互斥使用，应具备其一）与
    ``all_of``（与组：多重防护叠加，应全部具备）语义见 window_evidence。
    """

    def _check(source_dir: Path) -> CheckResult:
        result = CheckResult(cve=cve, check_id=check_id, description=description, passed=False)
        target = source_dir / file_rel
        result.searched_locations.append(str(target))
        if not target.is_file():
            result.missing_patterns.append(f"目标文件不存在: {file_rel}")
            return result
        lines = read_lines(target)
        windows = extract_endpoint_windows(lines)
        window = find_endpoint(windows, method, path)
        if window is None:
            result.searched_locations.extend(
                f"{file_rel}:{w.method} {w.path} (L{w.start}-{w.end})" for w in windows
            )
            result.missing_patterns.append(
                f"未找到端点 {method.upper()} {path}（已检索上列全部端点窗口）"
            )
            return result
        result.searched_locations.append(f"{file_rel}:{method} {path} (L{window.start}-{window.end})")
        evidence, missing = window_evidence(
            f"{method.upper()} {path}", lines, (window.start, window.end),
            any_of or [], all_of or [], file_rel,
        )
        result.evidence = evidence
        result.missing_patterns = missing
        result.passed = not missing
        return result

    return _check


def _dotted_chain(node: ast.expr) -> list[str]:
    """收集 ``Call.func`` 上的标识符链（Attribute.attr 与 Name.id，自叶向根）。

    例：``cls.permission_service.ensure_x(...)`` → ``["ensure_x", "permission_service", "cls"]``；
    ``require_business_action(...)`` → ``["require_business_action"]``。
    """
    parts: list[str] = []
    cur: ast.expr = node
    while isinstance(cur, ast.Attribute):
        parts.append(cur.attr)
        cur = cur.value
    if isinstance(cur, ast.Name):
        parts.append(cur.id)
    return parts


def _call_matches_ownership(call: ast.Call) -> bool:
    """判定一个 ast.Call 是否命中归属/授权认可形态。

    被调名取 ``func`` 为 ``ast.Name`` 时的 ``id``、或 ``ast.Attribute`` 时的属性名；
    另认 ``permission_service`` 前缀：属性链上任一级标识符为 ``permission_service``。
    """
    chain = _dotted_chain(call.func)
    if not chain:
        return False
    if ownership_callee_matched(chain[0]):
        return True
    return OWNERSHIP_CHAIN_PREFIX in chain


def _is_login_user_userid(node: ast.expr) -> bool:
    """是否 ``login_user.user_id`` 属性形态（== 比较任一侧均认可）。"""
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "user_id"
        and isinstance(node.value, ast.Name)
        and node.value.id == "login_user"
    )


def _iter_function_body_nodes(func_node: ast.AST) -> Iterator[ast.AST]:
    """遍历函数「体」内的全部 AST 节点（含签名默认值/注解；**排除装饰器链**）。

    与原文本级窗口语义对齐（旧窗口从 ``def`` 行起，不含装饰器行）；函数体内的
    嵌套定义（内部 def / lambda）一并覆盖（服务内助手调用形态）。
    """
    for stmt in getattr(func_node, "body", []):
        yield from ast.walk(stmt)
    args_node = getattr(func_node, "args", None)
    if args_node is not None:
        yield from ast.walk(args_node)


def find_function_defs(tree: ast.AST, name: str) -> list[ast.AST]:
    """定位模块树中全部同名 ``def``/``async def`` 函数节点（含类方法）。"""
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == name
    ]


def collect_ownership_evidence(
    func_node: ast.AST, lines: list[str], rel: str
) -> list[Evidence]:
    """在单个函数定义体内收集归属/授权形态证据（AST 节点级，注释不再产生证据）。

    命中两类节点：①``ast.Call``（被调名/属性链命中认可形态集）；
    ②``ast.Compare``（任一比较侧为 ``login_user.user_id`` 形态）。
    证据行号取节点起始行，同一行去重。
    """
    evidence: list[Evidence] = []
    seen_lines: set[int] = set()
    for node in _iter_function_body_nodes(func_node):
        hit = False
        if isinstance(node, ast.Call):
            hit = _call_matches_ownership(node)
        elif isinstance(node, ast.Compare):
            operands = [node.left, *node.comparators]
            hit = any(_is_login_user_userid(op) for op in operands)
        if hit and node.lineno not in seen_lines:
            seen_lines.add(node.lineno)
            evidence.append(Evidence(rel, node.lineno, lines[node.lineno - 1]))
    return evidence


def check_service_ownership(source_dir: Path) -> CheckResult:
    """111363-C2：服务层 get_file_bbox 具备归属 / 授权校验（**AST 语法树级判定**）。

    ``ast.parse`` 目标文件后定位 ``def get_file_bbox``（FunctionDef /
    AsyncFunctionDef）节点，在函数体内检索 ``ast.Call``（被调名命中认可形态集）与
    ``login_user.user_id ==`` 比较节点；注释与 docstring 在解析阶段即被丢弃，
    **不再产生证据**（launch-blockers 变异 V3-2 防回归）。

    诚实纪律：若函数体内检索不到任何认可形态的真实节点，如实输出"无法静态证明"
    并给出已检索位置与认可形态清单，绝不放宽。边界口径：同名定义出现多个时
    **全部逐一判定**，任一定义体无命中即判 FAIL（Fail-Closed，较旧文本级
    "只看第一处"加严）。
    """
    rel = "knowledge/domain/services/knowledge_service.py"
    result = CheckResult(
        cve="CVE-2026-111363",
        check_id="111363-C2",
        description="服务层 get_file_bbox 函数体具备归属/授权校验（AST 级：真实调用节点命中 permission_service / ensure_* / can_edit / *_with_auth 等认可形态之一，或存在 login_user.user_id == 比较；注释/docstring 不作证据）",
        passed=False,
    )
    path = source_dir / rel
    result.searched_locations.append(str(path))
    if not path.is_file():
        result.missing_patterns.append(f"目标文件不存在: {rel}")
        return result
    lines = read_lines(path)
    try:
        tree = ast.parse("\n".join(lines) + "\n", filename=str(path))
    except SyntaxError as exc:
        result.searched_locations.append(f"{rel} 全文（ast.parse 失败）")
        result.missing_patterns.append(f"目标文件无法按 Python 语法解析，无法静态证明: {exc}")
        return result
    func_nodes = find_function_defs(tree, "get_file_bbox")
    if not func_nodes:
        result.searched_locations.append(f"{rel} 全文（未找到 def get_file_bbox）")
        result.missing_patterns.append("未找到 def get_file_bbox 定义")
        return result
    evidence: list[Evidence] = []
    seen_keys: set[tuple[str, int]] = set()
    per_def_evidence: list[list[Evidence]] = []
    for func_node in func_nodes:
        result.searched_locations.append(
            f"{rel}:def get_file_bbox (L{func_node.lineno}-{func_node.end_lineno})"
        )
        def_ev = collect_ownership_evidence(func_node, lines, rel)
        per_def_evidence.append(def_ev)
        for ev in def_ev:
            key = (ev.file_rel, ev.line_no)
            if key not in seen_keys:
                seen_keys.add(key)
                evidence.append(ev)
    # 认可形态为"或"关系：任一命中即通过；但多个同名定义时任一裸定义即 FAIL
    # （全部定义都有证据才通过 —— Fail-Closed）
    all_defs_covered = all(per_def_evidence)
    result.evidence = evidence
    result.missing_patterns = [] if (evidence and all_defs_covered) else [
        "无法静态证明：函数体内未命中任何归属/授权校验认可形态的真实调用/比较节点 "
        "(permission_service.* / ensure_* / check_user_is_admin|group_admin / can_edit / "
        "require_business_action / *_with_auth / _load_*permission* / check_*auth* / "
        "login_user.user_id ==)"
    ]
    # 补充检索：全树 file_bbox 引用点（证明检索完备性，只读）
    result.searched_locations.extend(scan_file_bbox_references(source_dir))
    result.passed = bool(evidence) and all_defs_covered
    return result


def scan_file_bbox_references(source_dir: Path) -> list[str]:
    """只读检索基座内全部 file_bbox 代码引用点（供"已检索位置"输出）。"""
    locations: list[str] = []
    import os

    for root, dir_names, file_names in os.walk(source_dir):
        dir_names[:] = [d for d in dir_names if d not in SKIP_DIR_NAMES]
        for name in file_names:
            if not name.endswith(".py"):
                continue
            file_path = Path(root) / name
            try:
                lines = read_lines(file_path)
            except (OSError, ValueError):
                continue
            rel = file_path.relative_to(source_dir).as_posix()
            for no, line in enumerate(lines, start=1):
                if "file_bbox" in line:
                    locations.append(f"{rel}:{no}: {line.strip()}")
    return locations


def check_entry_login_user(source_dir: Path) -> CheckResult:
    """111363-C1：/file_bbox 入口带登录身份依赖（get_login_user* 等价形态任一）。"""
    check = make_endpoint_check(
        cve="CVE-2026-111363",
        check_id="111363-C1",
        description="knowledge GET /file_bbox 入口带登录身份依赖（Depends(UserPayload.get_login_user) 等形态）",
        file_rel="knowledge/api/endpoints/knowledge.py",
        method="get",
        path="/file_bbox",
        any_of=[(p.pattern, p) for p in LOGIN_USER_RES],
    )
    result = check(source_dir)
    # 入口认证仅为必要非充分条件：C1 通过不代表 CVE 通过（归属校验见 C2）。
    if result.passed:
        result.description += "（注意：入口认证为必要条件，归属校验另见 111363-C2）"
    return result


# ---------------------------------------------------------------------------
# 三 CVE 检查项装配（显式清单：端点/符号 → 应具备的保护形态）
# ---------------------------------------------------------------------------
def build_checks() -> list[list[Callable[[Path], CheckResult]]]:
    """按 CVE 分组的检查项清单。

    CVE-2026-135211 的判定覆盖：内部端点 run_once（HTTP 登录依赖）、
    workflow_ws（WebSocket 握手身份 + 业务动作鉴权）、open 端点
    /invoke 与 /stop（open_api_scope + openapi 主体 + 业务动作鉴权）、
    /report/callback（无用户身份，但具备编辑会话归属保护，且不触发
    工作流执行）——全部执行面端点逐一取证，不以字面量计数替代。
    """
    return [
        # CVE-2026-130840 硬编码 JWT 密钥
        [
            check_settings_empty_default,
            check_resolve_jwt_secret,
            check_auth_uses_resolve,
        ],
        # CVE-2026-135211 workflow 未鉴权 RCE
        [
            make_endpoint_check(
                cve="CVE-2026-135211",
                check_id="135211-B1",
                description="api/v1 POST /run_once 端点带登录依赖（Depends(UserPayload.get_login_user) 等形态）",
                file_rel="api/v1/workflow.py",
                method="post",
                path="/run_once",
                any_of=[(p.pattern, p) for p in LOGIN_USER_RES],
            ),
            make_endpoint_check(
                cve="CVE-2026-135211",
                check_id="135211-B2",
                description="api/v1 WS /chat/{workflow_id} 端点带 WebSocket 登录身份（get_login_user_from_ws）",
                file_rel="api/v1/workflow.py",
                method="websocket",
                path="/chat/{workflow_id}",
                any_of=[(p.pattern, p) for p in LOGIN_USER_RES],
            ),
            make_endpoint_check(
                cve="CVE-2026-135211",
                check_id="135211-B3",
                description="open POST /invoke 端点带 open_api_scope + OpenAPI 主体 + require_business_action(use)",
                file_rel="open_endpoints/api/endpoints/workflow.py",
                method="post",
                path="/invoke",
                all_of=[
                    ("@open_api_scope( 作用域装饰器", OPEN_API_SCOPE_RE),
                    ("get_open_api_operator / get_open_api_operator_async", re.compile(r"\bget_open_api_operator(?:_async)?\b")),
                    ("require_business_action( 业务动作鉴权", REQUIRE_BUSINESS_ACTION_RE),
                ],
            ),
            make_endpoint_check(
                cve="CVE-2026-135211",
                check_id="135211-B4",
                description="open POST /stop 端点带 open_api_scope + OpenAPI 主体",
                file_rel="open_endpoints/api/endpoints/workflow.py",
                method="post",
                path="/stop",
                all_of=[
                    ("@open_api_scope( 作用域装饰器", OPEN_API_SCOPE_RE),
                    ("get_open_api_operator / get_open_api_operator_async", re.compile(r"\bget_open_api_operator(?:_async)?\b")),
                ],
            ),
            make_endpoint_check(
                cve="CVE-2026-135211",
                check_id="135211-B5",
                description="api/v1 POST /report/callback（无用户身份端点）具备编辑会话归属保护（aget_edit_session + can_edit）",
                file_rel="api/v1/workflow.py",
                method="post",
                path="/report/callback",
                all_of=[
                    ("aget_edit_session( 编辑会话取回", EDIT_SESSION_RE),
                    ("can_edit 归属判定", CAN_EDIT_RE),
                ],
            ),
        ],
        # CVE-2026-111363 file_bbox IDOR
        [
            check_entry_login_user,
            check_service_ownership,
        ],
    ]


CVE_TITLES = {
    "CVE-2026-130840": "硬编码 JWT 密钥",
    "CVE-2026-135211": "workflow 未鉴权 RCE",
    "CVE-2026-111363": "file_bbox IDOR（越权读取）",
}


def run_checks(source_dir: Path) -> list[dict[str, Any]]:
    """执行全部检查并按 CVE 汇总。"""
    results: list[dict[str, Any]] = []
    for check_fns in build_checks():
        check_results = [fn(source_dir) for fn in check_fns]
        cve = check_results[0].cve
        passed = all(cr.passed for cr in check_results)
        results.append({
            "cve": cve,
            "title": CVE_TITLES.get(cve, ""),
            "status": "pass" if passed else "fail",
            "checks": [cr.as_dict() for cr in check_results],
        })
    return results


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
class CveArgumentParser(argparse.ArgumentParser):
    """argparse 参数错误统一退出 3（覆盖默认退出码 2，符合派单契约）。"""

    def error(self, message: str):  # noqa: D401 - argparse 约定接口
        self.print_usage(sys.stderr)
        sys.stderr.write(f"参数错误（退出码 3）: {message}\n")
        raise SystemExit(EXIT_USAGE_ERROR)


def build_parser() -> CveArgumentParser:
    parser = CveArgumentParser(
        prog="assert_bisheng_cve.py",
        description=(
            "BISHENG v3.0.2 基座三 CVE 源码级防护核验（只读）。"
            "退出码：0=三项全部有证据；1=有项未通过或无法静态证明；3=参数错误"
        ),
    )
    parser.add_argument(
        "--source-dir", metavar="目录", required=True,
        help="基座 backend 包目录（只读），如 <主仓根>/bisheng/src/backend/bisheng",
    )
    parser.add_argument(
        "--json", metavar="输出路径", default=None,
        help="核验报告 JSON 落盘路径（UTF-8，含三项结论）",
    )
    return parser


def print_report(results: list[dict[str, Any]], source_dir: Path) -> None:
    """控制台中文报告：逐项结论 + 文件:行号 证据 + fail 的已检索位置。"""
    print("[BISHENG 基座三 CVE 源码级核验]")
    print(f"  基座目录（只读）: {source_dir}")
    for cve_result in results:
        status_text = "PASS（防护证据齐备）" if cve_result["status"] == "pass" else "FAIL（无法静态证明/未通过）"
        print(f"  [{cve_result['cve']}] {cve_result['title']} ... {status_text}")
        for check in cve_result["checks"]:
            mark = "PASS" if check["status"] == "pass" else "FAIL"
            print(f"    - {check['check_id']} {mark}: {check['description']}")
            for ev in check["evidence"]:
                print(f"        证据 {ev['file']}:{ev['line']}: {ev['code'].strip()}")
            for missing in check["missing_patterns"]:
                print(f"        缺失 {missing}")
            if check["status"] == "fail":
                for loc in check["searched_locations"]:
                    print(f"        已检索 {loc}")
    passed_n = sum(1 for r in results if r["status"] == "pass")
    print(f"  结论: {passed_n}/{len(results)} 项有防护证据", end="")
    if passed_n == len(results):
        print(" → 退出码 0")
    else:
        print(" → 退出码 1（存在无法静态证明项，严禁据此放宽部署判定）")


def main(argv: list[str] | None = None) -> int:
    # Windows 控制台中文输出：显式重配为 UTF-8，避免 GBK 编码报错
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.encoding and stream.encoding.lower() not in ("utf-8", "utf8"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass

    parser = build_parser()
    args = parser.parse_args(argv)

    source_dir = Path(args.source_dir)
    if not source_dir.is_dir():
        sys.stderr.write(f"参数错误（退出码 3）: --source-dir 不是有效目录: {args.source_dir}\n")
        return EXIT_USAGE_ERROR
    source_dir = source_dir.resolve()

    results = run_checks(source_dir)
    passed_n = sum(1 for r in results if r["status"] == "pass")

    if args.json:
        report = {
            "schema": REPORT_SCHEMA,
            "generated_at": datetime.now(timezone.utc).isoformat(),
            "source_dir": str(source_dir),
            "summary": {
                "total_cves": len(results),
                "passed": passed_n,
                "failed": len(results) - passed_n,
            },
            "results": results,
        }
        try:
            out_path = Path(args.json)
            if out_path.parent and not out_path.parent.exists():
                out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError as exc:
            sys.stderr.write(f"IO 错误（退出码 3）: 报告写入失败: {exc}\n")
            return EXIT_USAGE_ERROR

    print_report(results, source_dir)
    return EXIT_OK if passed_n == len(results) else EXIT_EVIDENCE_MISSING


if __name__ == "__main__":
    sys.exit(main())
