#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
phase0_audit.py —— Phase 0 安全基座审计脚本（纯标准库 / 单文件 / Windows 兼容）

职责（对应 CLAUDE.md 红线 1 / 红线 7 的 Phase 0 三 CVE 核验辅助）：
  1. --source-dir <目录>   源码模式：启发式扫描 BISHENG 源码中"硬编码默认 jwt_secret 赋值"，
                           对应 CVE-2026-130840（硬编码 JWT 密钥）防护状态核验辅助。
                           K9（批次 20261205-1710-phase1d）：测试目录 / 测试夹具文件中的
                           硬编码默认值降为「提示」（reason=test_fixture_default），保留原
                           命中位置（透明不隐藏）；路径特征一律相对 --source-dir 解析。
                           非测试路径的硬编码默认值仍判高危，--strict 仍退出 2。
  2. --openapi <url|文件>  解析 openapi.json，输出"执行类高危路由清单"，识别
                           /api/v2/workflow/invoke、/api/v2/workflow/stop（CVE-2026-135211 核验辅助）、
                           knowledge/file_bbox（CVE-2026-111363 IDOR 核验辅助）以及
                           linsight/skills、linsight/tasks、mcp/stdio、validate/code（红线 3 Web 技能执行面）。
  3. --env-example <文件>  核验 .env.example 占位合规：BISHENG_JWT_SECRET 必须存在且为占位符
                           （占位符识别优先于高熵启发式，attempt-2 修复 F1；
                            真实高熵字面量仍被拦截）；JTY_DISABLE_WEB_BUILTIN_SKILLS=true
                           必须存在（红线 3）。
  4. --json <输出路径>     审计报告 JSON 落盘（UTF-8）。

退出码语义（派单契约）：
  0 = 脚本本身运行成功（安全发现只写入报告，不影响退出码）
  2 = --strict 且存在高危发现
  3 = 参数错误 / IO 错误（如源码目录不存在、env 样例文件不存在、报告不可写等）
      注：--openapi 为 URL 且网络不可达时属于"网络资源不可访问"，记为错误条目（优雅降级），
          不触发退出码 3；--openapi 为本地路径且文件不存在属于 IO 错误，退出 3。

依赖约束：仅 Python 标准库，禁引入 pymysql 等任何第三方依赖（红线 2 / 派单契约）。
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

# ---------------------------------------------------------------------------
# 退出码常量（派单契约固定语义）
# ---------------------------------------------------------------------------
EXIT_OK = 0                 # 脚本运行成功（发现只入报告）
EXIT_STRICT_FINDINGS = 2    # --strict 且存在高危发现
EXIT_USAGE_ERROR = 3        # 参数错误 / IO 错误

REPORT_SCHEMA = "phase0_audit_report/v1"

# ---------------------------------------------------------------------------
# CVE-2026-130840：源码中硬编码默认 jwt_secret 的单行启发式正则
# 覆盖形如：jwt_secret = "..."、jwt_secret: str = "..."、jwt_secret: "..."（yaml）
# 键名取 jwt_secret / jwt_secret_key / jwt_secret_token 三种变体，刻意不扫
# secret_key 等泛化词，避免对 FastAPI/Starlette 常量产生大规模误报。
# ---------------------------------------------------------------------------
JWT_ASSIGN_RE = re.compile(
    r"(?i)\b(jwt_secret|jwt_secret_key|jwt_secret_token)\b\s*[:=]\s*(.*)$"
)

# 环境变量注入形态（视为已防护：密钥由外部注入，非硬编码）
ENV_ACCESS_RE = re.compile(r"\bos\.(getenv|environ(\.get)?)\s*\(|\bos\.environ\s*\[")

# pydantic Field(...) 形态：仅当 default="..." 为字符串字面量时才算硬编码
FIELD_DEFAULT_RE = re.compile(r"""default\s*=\s*(['"])(.*?)\1""")

# f-string 插值形态（f"..."），内容无法静态判定，记 info 不计高危
FSTRING_PREFIX_RE = re.compile(r"""^[fFrRbBuU]{0,2}(['"])""")

# 普通引号字符串字面量提取
STRING_LITERAL_RE = re.compile(r"""(['"])(.*?)\1""")

# 源码扫描的文件后缀与忽略目录（不碰 data/、backups/ 等本地真实资料目录）
SCAN_SUFFIXES = {".py", ".yaml", ".yml"}
SKIP_DIR_NAMES = {
    ".git", "__pycache__", "node_modules", ".venv", "venv",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", "dist", "build",
    "data", "backups", ".workflow", "_branch_products",
}
# 单文件读取上限（避免误扫巨型产物文件拖慢审计）
MAX_SCAN_FILE_BYTES = 1 * 1024 * 1024

# ---------------------------------------------------------------------------
# K9（批次 20261205-1710-phase1d）：测试目录 / 测试夹具文件降级特征集。
# 判据一律使用「相对 --source-dir 的被扫树内部路径」（posix 风格），绝不用
# 绝对路径——否则本仓自己的合成样本树（物理上位于 tests/fixtures/ 之下）里
# 的"非测试路径硬编码默认值"正例会被绝对路径特征连带降级，正向对照失效
# （00_plan.md §3 K9 / J14-②）。特征集（任一命中即视为测试夹具默认值）：
#   ① 相对路径的目录段含 tests 或 test 段（整段精确匹配，非子串）；
#   ② 文件名为 test_*.py / *_test.py / conftest.py；
#   ③ 位于 fixtures/ 目录段下且文件名含 mock 或 fixture。
# 定性依据（1C M-12 / J7）：上游测试工厂函数的参数默认值（如
# test/fixtures/mock_services.py 的 create_mock_settings(jwt_secret="test-secret-key)")
# 仅用于测试期 monkeypatch，不进入生产配置，属扫描误报，降为提示。
# ---------------------------------------------------------------------------
TEST_FIXTURE_DIR_SEGMENTS = frozenset({"tests", "test"})
TEST_FIXTURE_FILENAME_PREFIXES = ("test_",)
TEST_FIXTURE_FILENAME_SUFFIXES = ("_test.py",)
TEST_FIXTURE_EXACT_FILENAMES = frozenset({"conftest.py"})
FIXTURE_DIR_SEGMENT = "fixtures"
FIXTURE_FILENAME_HINTS = ("mock", "fixture")


def is_test_fixture_relpath(rel_path_posix: str) -> bool:
    """判定相对 --source-dir 的 posix 路径是否属于测试目录 / 测试夹具文件。

    :param rel_path_posix: 相对 --source-dir 的路径（正斜杠分隔），如
                           ``src/backend/test/fixtures/mock_services.py``。
    :return: True = 命中 K9 特征集（降级为提示）。
    """
    parts = PurePosixPath(rel_path_posix).parts
    if not parts:
        return False
    dir_parts, file_name = parts[:-1], parts[-1]

    # ① 目录段 tests/ 或 test/（整段精确匹配：latest/、attest/ 等子串不命中）
    if TEST_FIXTURE_DIR_SEGMENTS.intersection(dir_parts):
        return True
    # ② 文件名形态 test_*.py / *_test.py / conftest.py
    if file_name.startswith(TEST_FIXTURE_FILENAME_PREFIXES):
        return True
    if file_name.endswith(TEST_FIXTURE_FILENAME_SUFFIXES):
        return True
    if file_name in TEST_FIXTURE_EXACT_FILENAMES:
        return True
    # ③ fixtures/ 目录段下且文件名含 mock 或 fixture
    if FIXTURE_DIR_SEGMENT in dir_parts and any(h in file_name for h in FIXTURE_FILENAME_HINTS):
        return True
    return False


#: 会被 K9 降级的既有 reason（硬编码默认值 / 空字符串默认值——两者都属"默认值"）
DOWNGRADEABLE_REASONS = frozenset({"hardcoded_default_value", "empty_default_value"})

# ---------------------------------------------------------------------------
# OpenAPI 执行类高危路由模式表（派单契约要求覆盖的模式 + 红线 3 的 Web 技能面）
# ---------------------------------------------------------------------------
DANGEROUS_ROUTE_PATTERNS: list[dict[str, Any]] = [
    {
        "id": "workflow_invoke",
        "regex": re.compile(r"/api/v\d+/workflow/invoke", re.IGNORECASE),
        "cve": "CVE-2026-135211",
        "reason": "workflow invoke 执行类端点（未鉴权 RCE 核验目标）",
    },
    {
        "id": "workflow_stop",
        "regex": re.compile(r"/api/v\d+/workflow/stop", re.IGNORECASE),
        "cve": "CVE-2026-135211",
        "reason": "workflow stop 执行类端点（未鉴权 RCE 核验目标）",
    },
    {
        "id": "file_bbox",
        "regex": re.compile(r"file_bbox", re.IGNORECASE),
        "cve": "CVE-2026-111363",
        "reason": "file_bbox 端点（IDOR 越权读取核验目标）",
    },
    {
        "id": "linsight_skills",
        "regex": re.compile(r"/api/v\d+/linsight/skills", re.IGNORECASE),
        "cve": None,
        "reason": "Web 端技能执行面（红线 3：Nginx 须 403/40301 拦截）",
    },
    {
        "id": "linsight_tasks",
        "regex": re.compile(r"/api/v\d+/linsight/tasks", re.IGNORECASE),
        "cve": None,
        "reason": "Web 端技能任务面（红线 3：Nginx 须 403/40301 拦截）",
    },
    {
        "id": "mcp_stdio",
        "regex": re.compile(r"/api/v\d+/mcp/stdio", re.IGNORECASE),
        "cve": None,
        "reason": "Web 端 MCP stdio 执行面（红线 3：Nginx 须 403/40301 拦截）",
    },
    {
        "id": "validate_code",
        "regex": re.compile(r"/api/v\d+/validate/code", re.IGNORECASE),
        "cve": None,
        "reason": "Web 端代码执行面（红线 3：Nginx 须 403/40301 拦截）",
    },
]

HTTP_METHODS = {"get", "post", "put", "delete", "patch", "head", "options", "trace"}
# openapi 路由清单收录上限（防御异常巨大的 spec 拖垮报告体积）
MAX_ROUTES_IN_REPORT = 5000

# .env.example 中 BISHENG_JWT_SECRET 占位提示词（出现任一即视为占位符而非真实密钥）
PLACEHOLDER_HINTS = (
    "<", ">", "{", "}",
    "change", "replace", "your", "placeholder", "example", "sample",
    "占位", "注入", "填写", "生成", "示例", "样例",
)


def mask_secret(value: str) -> str:
    """脱敏：报告里绝不落完整密钥原文（红线 7），只保留首尾少量特征便于人工比对。"""
    if len(value) <= 8:
        return value[:2] + "***"
    return value[:4] + "***" + value[-2:]


def is_high_entropy_literal(value: str) -> bool:
    """高熵字面量启发式：长度 >= 32 且字符类别 >= 3（大小写/数字/特殊符号）。

    说明：这是粗粒度启发式，用于识别"疑似真实密钥被写死"，
    合成测试样例同样遵守此判定（详见 _branch_products/attempt-1_assumptions.md）。
    """
    if len(value) < 32:
        return False
    classes = 0
    if re.search(r"[a-z]", value):
        classes += 1
    if re.search(r"[A-Z]", value):
        classes += 1
    if re.search(r"[0-9]", value):
        classes += 1
    if re.search(r"""[^a-zA-Z0-9\s]""", value):
        classes += 1
    return classes >= 3


def looks_like_placeholder(value: str) -> bool:
    """判断 .env.example 的值是否为占位符（而非真实注入值）。"""
    lowered = value.lower()
    return any(hint in lowered for hint in PLACEHOLDER_HINTS)


# ---------------------------------------------------------------------------
# 1) CVE-2026-130840：源码扫描
# ---------------------------------------------------------------------------
def classify_secret_literal(value: str) -> tuple[str, str]:
    """对已提取的字符串字面量分级：非空 = 高危硬编码；空串 = 中危空默认。

    空字符串默认（empty_default_value）定级 medium 而非 high 的理由
    （1C M-12 / J7 定性：上游安全设计）：上游 v3.0.2 的
    ``core/config/settings.py`` 为 ``jwt_secret: str = ""`` 显式注释
    "F072: no shipped default"，运行时由
    ``user/domain/services/jwt_secret.py#resolve_jwt_secret()`` 兜底——
    优先取 YAML 显式配置，公开遗留默认值（LEGACY_JWT_SECRETS）被忽略，
    否则首启生成 48 字节随机密钥并持久化到 config 表。空默认不构成
    "公开已知密钥"，故只提示部署方确认注入，不计高危。
    """
    if value == "":
        return "medium", "empty_default_value"
    return "high", "hardcoded_default_value"


def analyze_value_expr(expr: str) -> tuple[str, str, str | None]:
    """分析 jwt_secret 赋值右侧表达式。

    返回 (severity, reason, literal_value)：
      ok_env / ok_no_default / info_unresolved -> 不计高危；
      high_hardcoded / medium_empty -> 计入发现。
    """
    expr = expr.strip().rstrip(",").strip()

    # 1. 环境变量注入形态优先判定（视为已防护，零误报）
    if ENV_ACCESS_RE.search(expr):
        return "ok_env", "env_injected", None

    # 2. f-string 插值：内容无法静态判定，不误报
    if FSTRING_PREFIX_RE.match(expr):
        return "info_unresolved", "fstring_interpolation", None

    # 3. pydantic Field(...)：仅 default="..." 字面量才算硬编码
    if re.search(r"\bField\s*\(", expr):
        dm = FIELD_DEFAULT_RE.search(expr)
        if dm:
            severity, reason = classify_secret_literal(dm.group(2))
            return severity, reason, dm.group(2)
        return "ok_no_default", "field_without_string_default", None

    # 4. 剥离行尾注释（"abc"  # 注释 → "abc"），再剥离 Python 类型注解前缀
    #    （jwt_secret: str = "..." → 右侧为 str = "..."，须剥成 "..." 才能命中字面量）
    stripped = re.sub(r"\s+#.*$", "", expr).strip().rstrip(",").strip()
    if not stripped.startswith(("'", '"')):
        stripped = re.sub(r"^[\w\.\[\],\s]+=\s*", "", stripped, count=1).strip()
    lm = STRING_LITERAL_RE.match(stripped)
    if lm:
        severity, reason = classify_secret_literal(lm.group(2))
        return severity, reason, lm.group(2)

    # 5. 变量引用等无法静态判定的形态：记 info，不误报
    return "info_unresolved", "unresolved_reference", None


def scan_source_dir(source_dir: Path) -> dict[str, Any]:
    """递归扫描源码目录，输出 jwt_secret 硬编码发现清单（单行启发式）。

    K9：测试目录 / 测试夹具文件中的硬编码默认值降为「提示」
    （reason=test_fixture_default），保留原命中位置与原定级（透明不隐藏）；
    判据路径一律相对 --source-dir 解析。
    """
    findings: list[dict[str, Any]] = []
    scanned_files = 0
    skipped_files = 0
    downgraded_count = 0
    source_dir = source_dir.resolve()

    for root, dir_names, file_names in os.walk(source_dir):
        # 原位剪枝：不进入忽略目录（含 data/ backups/ 等真实资料目录）
        dir_names[:] = [d for d in dir_names if d not in SKIP_DIR_NAMES]
        for file_name in file_names:
            suffix = Path(file_name).suffix.lower()
            if suffix not in SCAN_SUFFIXES:
                continue
            file_path = Path(root) / file_name
            # K9：路径特征一律相对 --source-dir 解析（被扫树内部路径）
            rel_path_posix = file_path.relative_to(source_dir).as_posix()
            try:
                if file_path.stat().st_size > MAX_SCAN_FILE_BYTES:
                    skipped_files += 1
                    continue
                text = file_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                # 单个文件不可读不致命：跳过并计数
                skipped_files += 1
                continue
            scanned_files += 1

            for line_no, line in enumerate(text.splitlines(), start=1):
                stripped_line = line.strip()
                if not stripped_line or stripped_line.startswith("#"):
                    continue  # 整行注释不参与匹配，压误报
                m = JWT_ASSIGN_RE.search(line)
                if not m:
                    continue
                key = m.group(1)
                severity, reason, literal = analyze_value_expr(m.group(2))
                if severity in ("ok_env", "ok_no_default", "info_unresolved"):
                    if severity == "info_unresolved":
                        findings.append({
                            "file": str(file_path),
                            "line_no": line_no,
                            "key": key,
                            "severity": "info",
                            "reason": reason,
                            "cve": "CVE-2026-130840",
                            "value_masked": None,
                            "note": "右侧为变量引用/插值，无法静态判定，请人工复核",
                        })
                    # env 注入与无默认值 Field：视为已防护，不产出条目
                    continue
                entry_note = "源码存在硬编码默认 jwt_secret 赋值（单行启发式）"
                entry_severity = severity
                entry_reason = reason
                # --- K9 降级判定：仅对"默认值类"发现、且相对路径命中测试夹具特征 ---
                if reason in DOWNGRADEABLE_REASONS and is_test_fixture_relpath(rel_path_posix):
                    downgraded_count += 1
                    entry_severity = "info"
                    entry_reason = "test_fixture_default"
                    entry_note = (
                        "测试目录/测试夹具文件中的默认值：按 K9（1C M-12 / J7 定性）降为提示，"
                        f"原定级 {severity}（{reason}）已保留，原命中位置未隐藏"
                    )
                findings.append({
                    "file": str(file_path),
                    "file_rel": rel_path_posix,
                    "line_no": line_no,
                    "key": key,
                    "severity": entry_severity,
                    "reason": entry_reason,
                    "original_severity": severity if entry_severity != severity else None,
                    "original_reason": reason if entry_reason != reason else None,
                    "cve": "CVE-2026-130840",
                    "value_masked": mask_secret(literal) if literal is not None else None,
                    "note": entry_note,
                })

    high_count = sum(1 for f in findings if f["severity"] == "high")
    medium_count = sum(1 for f in findings if f["severity"] == "medium")
    return {
        "mode": "source_dir",
        "target": str(source_dir),
        "scanned_files": scanned_files,
        "skipped_files": skipped_files,
        "findings": findings,
        "summary": {
            "total": len(findings),
            "high": high_count,
            "medium": medium_count,
            "info": len(findings) - high_count - medium_count,
            "test_fixture_downgraded": downgraded_count,
        },
    }


# ---------------------------------------------------------------------------
# 2) OpenAPI 执行类高危路由核验（CVE-2026-135211 / CVE-2026-111363 辅助）
# ---------------------------------------------------------------------------
def load_openapi_spec(openapi_arg: str) -> tuple[dict[str, Any] | None, str, str | None]:
    """加载 openapi spec：URL（网络失败优雅降级为错误条目）或本地文件（不存在=IO 错误）。"""
    if re.match(r"^https?://", openapi_arg, re.IGNORECASE):
        try:
            request = urllib.request.Request(
                openapi_arg,
                headers={"User-Agent": "jty-phase0-audit/1.0"},
            )
            with urllib.request.urlopen(request, timeout=15) as resp:  # nosec B310 - https-only scheme 白名单已在调用前校验（L306 ^https?:// 过滤为 Fail-Closed），file:/ftp: 等自定义 scheme 不可达
                raw = resp.read()
            text = raw.decode("utf-8", errors="replace")
        except (urllib.error.URLError, OSError, TimeoutError, ValueError) as exc:
            # 网络资源不可访问：优雅降级，返回错误条目而非崩溃
            return None, "url", f"网络资源不可访问: {exc.__class__.__name__}: {exc}"
        mode = "url"
    else:
        path = Path(openapi_arg)
        if not path.is_file():
            return None, "file", None  # 本地文件不存在由调用方按 IO 错误退出 3
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            return None, "file", f"本地文件读取失败: {exc.__class__.__name__}: {exc}"
        mode = "file"

    try:
        spec = json.loads(text)
    except json.JSONDecodeError as exc:
        return None, mode, f"openapi JSON 解析失败: {exc}"
    if not isinstance(spec, dict):
        return None, mode, "openapi 顶层结构不是 JSON 对象"
    return spec, mode, None


def classify_openapi_routes(spec: dict[str, Any]) -> dict[str, Any]:
    """遍历 paths，对每条路由做危险模式分类，输出执行类高危路由清单。"""
    all_routes: list[dict[str, Any]] = []
    high_risk_routes: list[dict[str, Any]] = []

    paths = spec.get("paths")
    if not isinstance(paths, dict):
        return {
            "mode": "openapi",
            "all_routes": [],
            "high_risk_routes": [],
            "error": "spec 中缺少 paths 对象，无法分类",
        }

    for route_path, method_map in paths.items():
        if not isinstance(method_map, dict):
            continue
        for method, op in method_map.items():
            if method.lower() not in HTTP_METHODS:
                continue  # parameters / servers 等 non-HTTP 键跳过
            matched = None
            for pattern in DANGEROUS_ROUTE_PATTERNS:
                if pattern["regex"].search(str(route_path)):
                    matched = pattern
                    break
            entry = {
                "path": str(route_path),
                "method": method.upper(),
                "operation_id": (
                    op.get("operationId") if isinstance(op, dict) else None
                ),
                "pattern": matched["id"] if matched else None,
                "cve": matched["cve"] if matched else None,
                "severity": "high" if matched else "info",
                "reason": matched["reason"] if matched else None,
            }
            if len(all_routes) < MAX_ROUTES_IN_REPORT:
                all_routes.append(entry)
            if matched:
                high_risk_routes.append(entry)

    return {
        "mode": "openapi",
        "all_routes": all_routes,
        "high_risk_routes": high_risk_routes,
        "error": None,
    }


# ---------------------------------------------------------------------------
# 3) .env.example 占位合规核验（红线 3 + 红线 7）
# ---------------------------------------------------------------------------
def parse_env_file(text: str) -> dict[str, str]:
    """极简 dotenv 解析：忽略注释与空行，后值覆盖前值；仅拆第一个等号。"""
    env: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            continue
        key, _, value = line.partition("=")
        env[key.strip()] = value.strip()
    return env


def check_env_example(env_path: Path) -> dict[str, Any]:
    """核验 .env.example 两项硬指标：
    ① BISHENG_JWT_SECRET 存在且为占位（非空）。判定次序（attempt-2 修复 F1）：
       缺失 → 空 → 占位符识别（命中占位提示词即合规，无论熵值）→
       高熵启发式（仅对非占位值生效）→ 其余非占位值；
       fail-safe 方向不变：真实高熵密钥不含占位提示词，仍被判 suspected_real_secret。
    ② JTY_DISABLE_WEB_BUILTIN_SKILLS=true 存在（红线 3 后端封堵开关）。
    """
    text = env_path.read_text(encoding="utf-8", errors="replace")
    env = parse_env_file(text)
    checks: list[dict[str, Any]] = []
    violations = 0

    # --- 核验 ①：BISHENG_JWT_SECRET ---
    jwt_value = env.get("BISHENG_JWT_SECRET")
    jwt_entry: dict[str, Any] = {
        "key": "BISHENG_JWT_SECRET",
        "severity": "info",
        "status": None,
        "detail": "",
    }
    if jwt_value is None:
        jwt_entry.update(status="missing", severity="high",
                         detail="缺少 BISHENG_JWT_SECRET 定义（红线 7：必须显式占位）")
    elif jwt_value == "":
        jwt_entry.update(status="empty_value", severity="high",
                         detail="值为空，等于无密钥占位")
    elif looks_like_placeholder(jwt_value):
        # 占位符判定优先于高熵启发式（attempt-2 修复 F1）：契约占位符
        # （如 changeme-64-char-high-entropy-secret 形态）长度与字符类数
        # 会命中高熵启发式，必须先按占位提示词判合规，无论熵值。
        jwt_entry.update(status="ok", severity="info",
                         detail="存在且为占位符形态（部署时注入 64 位高熵值）")
    elif is_high_entropy_literal(jwt_value):
        # 高熵启发式仅对"非占位值"生效（attempt-2 修复 F1）：真实高熵密钥
        # 误入 .env.example 时不含任何占位提示词，仍被此处拦截（fail-safe 不变）。
        jwt_entry.update(status="suspected_real_secret", severity="high",
                         detail=f"疑似真实高熵密钥入库（脱敏：{mask_secret(jwt_value)}），"
                                ".env.example 必须用占位符")
    else:
        jwt_entry.update(status="not_placeholder", severity="high",
                         detail="值既非占位符也非空，不符合 .env.example 占位规范")
    if jwt_entry["severity"] == "high":
        violations += 1
    checks.append(jwt_entry)

    # --- 核验 ②：JTY_DISABLE_WEB_BUILTIN_SKILLS ---
    jty_value = env.get("JTY_DISABLE_WEB_BUILTIN_SKILLS")
    jty_entry: dict[str, Any] = {
        "key": "JTY_DISABLE_WEB_BUILTIN_SKILLS",
        "severity": "info",
        "status": None,
        "detail": "",
    }
    if jty_value is None:
        jty_entry.update(status="missing", severity="high",
                         detail="缺少 Web 内置技能禁用开关（红线 3 三层封堵之后端层）")
    elif jty_value.lower() != "true":
        jty_entry.update(status="not_true", severity="high",
                         detail=f"当前值 {jty_value!r}，必须显式为 true")
    else:
        jty_entry.update(status="ok", severity="info",
                         detail="JTY_DISABLE_WEB_BUILTIN_SKILLS=true 已声明")
    if jty_entry["severity"] == "high":
        violations += 1
    checks.append(jty_entry)

    return {
        "mode": "env_example",
        "target": str(env_path),
        "compliant": violations == 0,
        "checks": checks,
        "violation_count": violations,
        "error": None,
    }


# ---------------------------------------------------------------------------
# CLI 与主流程
# ---------------------------------------------------------------------------
class Phase0ArgumentParser(argparse.ArgumentParser):
    """argparse 参数错误统一退出 3（覆盖默认退出码 2，符合派单契约）。"""

    def error(self, message: str):  # noqa: D401 - argparse 约定接口
        self.print_usage(sys.stderr)
        sys.stderr.write(f"参数错误（退出码 3）: {message}\n")
        raise SystemExit(EXIT_USAGE_ERROR)


def build_parser() -> Phase0ArgumentParser:
    parser = Phase0ArgumentParser(
        prog="phase0_audit.py",
        description="Phase 0 安全基座审计脚本：三 CVE（130840/135211/111363）防护状态核验辅助（纯标准库）",
        epilog=(
            "示例：\n"
            "  python scripts/phase0_audit.py --source-dir bisheng --json report.json\n"
            "  python scripts/phase0_audit.py --openapi http://localhost/api/openapi.json --strict\n"
            "  python scripts/phase0_audit.py --env-example deploy/.env.example --json report.json\n"
            "退出码：0=成功（发现只入报告）；2=--strict 且存在高危发现；3=参数/IO 错误"
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "--source-dir", metavar="目录", default=None,
        help="源码模式：扫描 BISHENG 源码中硬编码默认 jwt_secret 赋值（CVE-2026-130840 核验辅助）",
    )
    parser.add_argument(
        "--openapi", metavar="URL或文件", default=None,
        help="解析 openapi.json，输出执行类高危路由清单（CVE-2026-135211 / 111363 核验辅助）",
    )
    parser.add_argument(
        "--env-example", metavar="文件", default=None,
        help="核验 .env.example 占位合规（BISHENG_JWT_SECRET 占位、JTY_DISABLE_WEB_BUILTIN_SKILLS=true）",
    )
    parser.add_argument(
        "--json", metavar="输出路径", default=None,
        help="审计报告 JSON 落盘路径（UTF-8）",
    )
    parser.add_argument(
        "--strict", action="store_true",
        help="存在高危发现时退出码 2（默认退出码 0，发现仅写入报告）",
    )
    return parser


def run_audit(args: argparse.Namespace) -> dict[str, Any]:
    """执行三项审计并组装报告（任一项未指定则该节记 skipped）。"""
    report: dict[str, Any] = {
        "schema": REPORT_SCHEMA,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "strict": bool(args.strict),
        "source_scan": None,
        "openapi_check": None,
        "env_example_check": None,
    }

    # --- 1) 源码扫描（CVE-2026-130840）---
    if args.source_dir:
        source_dir = Path(args.source_dir)
        if not source_dir.is_dir():
            raise NotADirectoryError(f"--source-dir 不是有效目录: {args.source_dir}")
        report["source_scan"] = scan_source_dir(source_dir)

    # --- 2) OpenAPI 路由核验（CVE-2026-135211 / 111363）---
    if args.openapi:
        spec, mode, error = load_openapi_spec(args.openapi)
        if spec is None:
            if error is None:
                # 本地路径不存在：IO 错误，交由 main 统一退出 3
                raise FileNotFoundError(f"--openapi 本地文件不存在: {args.openapi}")
            # 网络不可达 / JSON 解析失败：优雅降级为错误条目
            report["openapi_check"] = {
                "mode": mode,
                "all_routes": [],
                "high_risk_routes": [],
                "error": error,
            }
        else:
            report["openapi_check"] = classify_openapi_routes(spec)

    # --- 3) .env.example 占位合规 ---
    if args.env_example:
        env_path = Path(args.env_example)
        if not env_path.is_file():
            raise FileNotFoundError(f"--env-example 文件不存在: {args.env_example}")
        report["env_example_check"] = check_env_example(env_path)

    # --- 高危发现合计（决定 --strict 退出码）---
    high_risk_count = 0
    if report["source_scan"]:
        high_risk_count += report["source_scan"]["summary"]["high"]
    if report["openapi_check"]:
        high_risk_count += len(report["openapi_check"]["high_risk_routes"])
    if report["env_example_check"]:
        high_risk_count += report["env_example_check"]["violation_count"]
    report["high_risk_count"] = high_risk_count
    return report


def print_summary(report: dict[str, Any], report_path: str | None) -> None:
    """控制台中文摘要（发现详情一律看 --json 报告）。"""
    print("[Phase 0 安全基座审计]")
    source_scan = report.get("source_scan")
    if source_scan:
        summary = source_scan["summary"]
        print(
            f"  源码扫描: 文件 {source_scan['scanned_files']} 个, "
            f"jwt_secret 发现 {summary['total']} 条 "
            f"(高危 {summary['high']} / 中危 {summary['medium']} / 提示 {summary['info']}；"
            f"其中测试夹具降级 {summary.get('test_fixture_downgraded', 0)} 条)"
        )
    openapi_check = report.get("openapi_check")
    if openapi_check:
        if openapi_check.get("error"):
            print(f"  OpenAPI: {openapi_check['error']}（已记为错误条目）")
        else:
            print(
                f"  OpenAPI: 路由 {len(openapi_check['all_routes'])} 条, "
                f"执行类高危 {len(openapi_check['high_risk_routes'])} 条"
            )
    env_check = report.get("env_example_check")
    if env_check:
        state = "合规" if env_check["compliant"] else "违规"
        print(f"  env 样例: {state}（违规 {env_check['violation_count']} 处）")
    print(f"  高危发现合计: {report['high_risk_count']}")
    if report_path:
        print(f"  报告已落盘: {report_path}")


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

    # 至少需要一个审计目标，否则视为参数错误（退出 3）
    if not (args.source_dir or args.openapi or args.env_example):
        parser.error("至少需要指定 --source-dir / --openapi / --env-example 之一")

    report_path: str | None = None
    try:
        report = run_audit(args)
    except (NotADirectoryError, FileNotFoundError, IsADirectoryError, PermissionError) as exc:
        sys.stderr.write(f"IO 错误（退出码 3）: {exc}\n")
        return EXIT_USAGE_ERROR

    # --- 报告落盘（写入失败 = IO 错误，退出 3）---
    if args.json:
        try:
            out_path = Path(args.json)
            if out_path.parent and not out_path.parent.exists():
                out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            report_path = str(out_path)
        except OSError as exc:
            sys.stderr.write(f"IO 错误（退出码 3）: 报告写入失败: {exc}\n")
            return EXIT_USAGE_ERROR

    print_summary(report, report_path)

    # --- 退出码：--strict 且存在高危发现 → 2；否则 0 ---
    if args.strict and report.get("high_risk_count", 0) > 0:
        print(f"--strict 模式：存在 {report['high_risk_count']} 处高危发现，退出码 2")
        return EXIT_STRICT_FINDINGS
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
