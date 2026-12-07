#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_dependency_declaration_guard.py —— jty-extensions 依赖声明防复发守卫
（批次 20261205-1710-phase1d 分支B attempt-2 · 评审 P1-1 / 裁决 J22）。

背景：
    jty-extensions/app/services/member_backend.py:56 顶层 ``import httpx``
    已进入运行时 import 链（member_backend → admin_members → main.py），但
    jty-extensions/requirements.txt 未声明、CI ci-security.yml 安装清单同样
    缺失 —— 按清单安装的部署容器里整个 jty-extensions 启动即
    ModuleNotFoundError。

守卫口径（派单明示）：
    ``jty-extensions/app/**/*.py`` 的**无缩进顶层**第三方 import
    （非标准库 / 非相对导入 / 非 app 内部模块）⊆ requirements.txt 声明集
    （声明集从 requirements.txt 全文解析 name==version 记号、含注释行；
    import 名经 MODULE_DIST_ALIASES 别名表映射为 pip 发行名后比对）。

口径边界（有意为之，登记于 attempt-2_assumptions.md）：
    * 只检查无缩进顶层 import：函数内延迟导入（pdf_pipeline/adapters.py 对
      pypdfium2 / docling / paddleocr 的延迟加载，源码注释明示"模块导入期
      绝不触发"，红线 2 设计决策）不在模块 import 期运行时链上，其镜像依赖
      声明属部署批次（jty-extensions/Dockerfile 尚未创建）；
    * BASELINE_EXEMPT 豁免 1C 基线既有框架模块（fastapi / starlette /
      uvicorn / yaml），版本钉版属部署批次决策。

非空转自证（防"恒真断言"）：
    * 合成违例样本（import synthetic_undeclared_mod / from ... import）必须
      被检测函数报为违例（守卫真的会失败，OFF 侧）；
    * 已声明依赖的合成 import（含别名映射路径）必须零违例（不误报）；
    * 真实依赖树必须零违例（ON 侧）；
    * 真实扫描必须覆盖非空文件集与已知第三方顶层 import 集（防路径错配
      导致"空集恒过"的假通过）。
"""

from __future__ import annotations

import re
import sys
from collections.abc import Set as AbstractSet
from pathlib import Path
from typing import Mapping

import pytest

# ---------------------------------------------------------------------------
# 路径常量（不依赖 conftest 注入：本测试纯文本扫描，不 import 任何 app 模块）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_ROOT = REPO_ROOT / "jty-extensions" / "app"
REQUIREMENTS_FILE = REPO_ROOT / "jty-extensions" / "requirements.txt"
CI_WORKFLOW_FILE = REPO_ROOT / ".github" / "workflows" / "ci-security.yml"

#: 真实 app 树 .py 文件数下界（防空转：路径错配导致空集时守卫必须失败）。
#: 调参入口=本模块常量；当前实测 24 个（attempt-2 F1 实跑批）；回退路径=若
#: 目录结构调整导致下界失真，按新实测数修订并在日记登记；首个验证批次=本批 F1/F3。
MIN_APP_PY_FILES = 20

# ---------------------------------------------------------------------------
# 模块名 → pip 发行名别名（import 名与发行名不一致时的映射，比对前经
# _normalize_dist_name 做 PEP 503 归一化。缺失别名不会漏报——对应模块要么
# 已按 import 名声明，要么必须显式进豁免表并写明理由）
# ---------------------------------------------------------------------------
MODULE_DIST_ALIASES: dict[str, str] = {
    "jwt": "PyJWT",    # core/auth.py JWT 验签：import jwt，发行名 PyJWT
    "yaml": "PyYAML",  # config/semantic_catalog.yaml 加载：import yaml，发行名 PyYAML
}

# ---------------------------------------------------------------------------
# 1C 基线既有框架模块豁免（每项必须带中文理由注释；严禁把 httpx 加入本表
# ——它已随本批次钉入 requirements.txt，见 test_httpx_is_not_exempt）
# ---------------------------------------------------------------------------
BASELINE_EXEMPT: frozenset[str] = frozenset(
    {
        # FastAPI Web 框架：1C 基线既有（main.py / routers/* 顶层依赖），
        # 版本钉版与部署镜像属部署批次决策（jty-extensions/Dockerfile 未创建）
        "fastapi",
        # FastAPI 底层 ASGI 框架（routers/* 显式顶层引用 starlette.datastructures），
        # 随 fastapi 传递安装，钉版属部署批次
        "starlette",
        # ASGI 运行入口：由 compose 命令行 `uvicorn main:app` 启动，app 源码
        # 不顶层 import；钉版属部署批次
        "uvicorn",
        # PyYAML（semantic_catalog.yaml / 技能清单加载）：1C 基线既有，钉版属部署批次
        "yaml",
    }
)

# requirements.txt 全文（含注释行）中的 name==version 记号（大小写不敏感）
_REQ_TOKEN_RE = re.compile(
    r"(?i)([A-Za-z0-9][A-Za-z0-9._-]*)==([A-Za-z0-9][A-Za-z0-9._-]*)"
)

# 无缩进顶层 import 行：`import a.b [as c][, d ...]` 与 `from a.b import ...`
# （相对导入 `from .x import y` 因模块名以点开头、不匹配 [A-Za-z_] 而天然排除）
_IMPORT_LINE_RE = re.compile(r"^import\s+(.+)$")
_FROM_LINE_RE = re.compile(r"^from\s+([A-Za-z_][\w.]*)\s+import\b")


# ---------------------------------------------------------------------------
# 纯函数检测核心（不触文件系统，便于合成样本自证）
# ---------------------------------------------------------------------------
def _normalize_dist_name(name: str) -> str:
    """PEP 503 发行名归一化（大小写不敏感，``-``/``_``/``.`` 视为等价）。"""
    return re.sub(r"[-_.]+", "-", name).lower()


def parse_declared_dist_names(requirements_text: str) -> set[str]:
    """从 requirements.txt 全文（含注释行）解析 name==version 记号的发行名集合。"""
    declared: set[str] = set()
    for dist_name, _version in _REQ_TOKEN_RE.findall(requirements_text):
        declared.add(_normalize_dist_name(dist_name))
    return declared


def app_internal_top_level_names(app_root: Path = APP_ROOT) -> set[str]:
    """app 根目录下的本仓模块名集合（``*.py`` 文件名与非 ``__pycache__`` 包目录名）。"""
    names: set[str] = set()
    for child in app_root.iterdir():
        if child.name == "__pycache__":
            continue
        if child.is_file() and child.suffix == ".py":
            names.add(child.stem)
        elif child.is_dir():
            names.add(child.name)
    return names


def _is_third_party_top_level(top: str, app_internal: AbstractSet) -> bool:
    """顶层模块名是否第三方（非标准库、非相对、非 app 内部）。"""
    if top in sys.stdlib_module_names:  # 含 __future__ 等标准库顶层名
        return False
    if top in app_internal:
        return False
    return True


def collect_top_level_third_party_imports(
    source_text: str, *, app_internal: AbstractSet
) -> set[str]:
    """提取一段源码中无缩进顶层 import 的第三方顶层模块名集合。

    只匹配无缩进行：缩进行（函数内延迟导入）与相对导入不属本守卫口径。
    """
    third_party: set[str] = set()
    for raw_line in source_text.splitlines():
        if not raw_line or raw_line[0] in (" ", "\t"):
            continue  # 空行 / 缩进行不属顶层口径
        m = _IMPORT_LINE_RE.match(raw_line)
        if m:
            for part in m.group(1).split(","):
                module = part.strip().split(" as ", 1)[0].strip()
                if not module:
                    continue
                top = module.split(".", 1)[0]
                if _is_third_party_top_level(top, app_internal):
                    third_party.add(top)
            continue
        m = _FROM_LINE_RE.match(raw_line)
        if m:
            top = m.group(1).split(".", 1)[0]
            if _is_third_party_top_level(top, app_internal):
                third_party.add(top)
    return third_party


def find_undeclared_imports(
    sources: Mapping[str, str],
    *,
    declared: set[str] | None = None,
    app_internal: AbstractSet | None = None,
) -> list[str]:
    """对 {文件相对路径: 源码文本} 汇总未声明的第三方顶层 import 违例清单。

    :param declared: 归一化后的发行名声明集；缺省时从真实 requirements.txt 解析。
    :param app_internal: app 内部模块名集合；缺省时从真实 app 根目录计算。
    :return: 人类可读违例描述列表（路径 + 模块名），空列表表示无违例。
    """
    if declared is None:
        declared = parse_declared_dist_names(_load_requirements_text())
    if app_internal is None:
        app_internal = app_internal_top_level_names()
    violations: list[str] = []
    for path in sorted(sources):
        for top in sorted(
            collect_top_level_third_party_imports(
                sources[path], app_internal=app_internal
            )
        ):
            if top in BASELINE_EXEMPT:
                continue
            dist = _normalize_dist_name(MODULE_DIST_ALIASES.get(top, top))
            if dist in declared:
                continue
            violations.append(
                f"{path}: 顶层 import {top}（发行名 {dist} 未声明且未豁免）"
            )
    return violations


# ---------------------------------------------------------------------------
# 真实文件装载（唯一触盘入口，集中在此便于用例复用）
# ---------------------------------------------------------------------------
def _load_requirements_text() -> str:
    return REQUIREMENTS_FILE.read_text(encoding="utf-8")


def _load_ci_workflow_text() -> str:
    return CI_WORKFLOW_FILE.read_text(encoding="utf-8")


def _load_app_sources() -> dict[str, str]:
    """装载 jty-extensions/app/**/*.py 为 {仓库根相对路径: 源码文本}。"""
    sources: dict[str, str] = {}
    for py_file in sorted(APP_ROOT.rglob("*.py")):
        rel_path = py_file.relative_to(REPO_ROOT).as_posix()
        sources[rel_path] = py_file.read_text(encoding="utf-8")
    return sources


# ---------------------------------------------------------------------------
# 用例：声明文件与 CI 清单防弱化
# ---------------------------------------------------------------------------
class TestPinnedDeclarations:
    """requirements.txt 与 CI 安装清单必须钉版声明运行时依赖，严禁弱化。"""

    def test_requirements_declares_pinned_runtime_dependencies(self) -> None:
        """四个运行时依赖必须以精确钉版行存在（值级断言，防止版本被顺手改动）。"""
        text = _load_requirements_text()
        for pinned in (
            "sqlglot==30.35.0",
            "PyJWT==2.13.0",
            "redis==5.0.0",
            "httpx==0.28.1",
        ):
            assert pinned in text, f"requirements.txt 缺少钉版声明: {pinned}"
        declared = parse_declared_dist_names(text)
        for dist in ("sqlglot", "pyjwt", "redis", "httpx"):
            assert dist in declared, f"声明集（归一化）缺少发行名: {dist}"

    def test_ci_install_command_includes_httpx_pinned(self) -> None:
        """CI 安装行必须含 httpx==0.28.1（P1-1：缺失则推送后 CI pytest 收集即红）。"""
        text = _load_ci_workflow_text()
        install_lines = [
            line.strip()
            for line in text.splitlines()
            if line.strip().startswith("pip install bandit")
        ]
        assert install_lines, "ci-security.yml 中找不到 pip install bandit 安装行"
        install_line = install_lines[0]
        assert "httpx==0.28.1" in install_line, "CI 安装行缺少 httpx==0.28.1"
        # 防弱化：既有钉版值不得被顺手改动
        for pinned in (
            "bandit==1.7.4",
            "pbr",
            "pytest",
            "sqlglot==30.35.0",
            "PyJWT==2.13.0",
            "redis==5.0.0",
        ):
            assert pinned in install_line, f"CI 安装行缺少既有钉版值: {pinned}"


# ---------------------------------------------------------------------------
# 用例：非空转自证（合成样本，不触真实依赖树）
# ---------------------------------------------------------------------------
class TestDetectionLogicSelfProof:
    """守卫检测逻辑必须真实有效：合成违例必被抓、合法形态必放过。"""

    def test_synthetic_undeclared_import_is_flagged(self) -> None:
        """OFF 侧：合成未声明顶层 import 必须被报为违例（守卫真的会失败）。"""
        synthetic_sources = {
            "synthetic/sample_a.py": "import synthetic_undeclared_mod\n",
            "synthetic/sample_b.py": "from synthetic_undeclared_pkg.sub import thing\n",
        }
        violations = find_undeclared_imports(synthetic_sources)
        assert len(violations) == 2, f"合成违例样本应各报 1 条，实得: {violations}"
        joined = "\n".join(violations)
        assert "synthetic_undeclared_mod" in joined
        assert "synthetic_undeclared_pkg" in joined

    def test_synthetic_declared_and_exempt_shapes_pass(self) -> None:
        """合法形态零误报：已声明（含别名映射）、标准库、相对导入、延迟导入、豁免表。"""
        synthetic_sources = {
            "synthetic/sample_c.py": (
                "import httpx\n"                       # 已钉版声明
                "from jwt import encode\n"             # 别名映射 jwt→PyJWT
                "import sqlglot\n"                     # 已钉版声明
                "import fastapi\n"                     # BASELINE_EXEMPT 豁免
                "from collections.abc import Mapping\n"  # 标准库
                "from urllib.parse import urlsplit\n"    # 标准库包路径
                "from __future__ import annotations\n"   # 标准库（__future__）
                "from .relative_module import thing\n"   # 相对导入（口径排除）
                "    import deferred_third_party_lib\n"  # 缩进=延迟导入（口径排除）
            ),
        }
        assert find_undeclared_imports(synthetic_sources) == []

    def test_exempt_set_is_not_a_loophole_for_httpx(self) -> None:
        """防弱化：httpx 严禁移入豁免表；豁免集与声明集不得重叠（出现重叠即失守）。"""
        assert "httpx" not in BASELINE_EXEMPT, "httpx 已钉入 requirements.txt，严禁移入豁免表"
        declared = parse_declared_dist_names(_load_requirements_text())
        exempt_normalized = {
            _normalize_dist_name(MODULE_DIST_ALIASES.get(name, name))
            for name in BASELINE_EXEMPT
        }
        overlap = exempt_normalized & declared
        assert not overlap, f"豁免集与声明集重叠（豁免失去意义）: {sorted(overlap)}"


# ---------------------------------------------------------------------------
# 用例：真实依赖树（ON 侧主断言 + 防空转前置）
# ---------------------------------------------------------------------------
class TestRealDependencyTree:
    """真实 jty-extensions/app 树的第三方顶层 import 必须全部已声明或已豁免。"""

    def test_real_dependency_tree_has_zero_violations(self) -> None:
        """主断言：真实树零违例（新增第三方顶层依赖必须先声明再引入）。"""
        sources = _load_app_sources()
        violations = find_undeclared_imports(sources)
        assert not violations, (
            "发现未声明的第三方顶层 import（P1-1 防复发守卫）：\n"
            + "\n".join(violations)
            + "\n处理方式：钉入 jty-extensions/requirements.txt 与 CI 安装清单，"
            "或（仅限部署批次框架模块）进 BASELINE_EXEMPT 并附中文理由"
        )

    def test_real_scan_covers_nonempty_tree_and_known_imports(self) -> None:
        """防空转前置：扫描文件数达下界，且已知第三方顶层 import 集 ⊆ 实测集。"""
        sources = _load_app_sources()
        assert len(sources) >= MIN_APP_PY_FILES, (
            f"app 树 .py 文件数 {len(sources)} 低于下界 {MIN_APP_PY_FILES}，"
            "扫描可能因路径错配而空转（空集恒过假通过）"
        )
        app_internal = app_internal_top_level_names()
        seen: set[str] = set()
        for text in sources.values():
            seen |= collect_top_level_third_party_imports(
                text, app_internal=app_internal
            )
        known = {"fastapi", "httpx", "jwt", "sqlglot", "starlette", "yaml"}
        missing = known - seen
        assert not missing, (
            f"实测第三方顶层 import 集缺少已知成员 {sorted(missing)}——"
            "P1-1 事实（member_backend.py:56 顶层 import httpx）必须始终可观测"
        )
