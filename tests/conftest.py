# -*- coding: utf-8 -*-
"""tests/conftest.py —— 全仓 pytest 运行时治理（Phase 1B · 分支 D · 任务 D-3）。

本文件承担三件事（全仓 pytest 收集期的**统一治理点**）：

1. **统一 sys.path 注入点**
   ``jty-extensions/app`` 只在本文件注入一次（此前各测试文件各自
   ``sys.path.insert``，彼此顺序依赖、且注入点分散）。本仓测试此后一律
   依赖本文件提供的 ``APP_DIR`` / ``REPO_ROOT`` 常量。

2. **平铺导入的顶层名污染收敛**
   分支 A（Phase 1A）遗留：``tests/test_jty_model_proxy.py`` 顶层平铺
   ``import main``，把 ``jty-extensions/app/main.py`` 以通用名 ``main``
   注入 pytest 进程顶层命名空间。通用顶层名一旦被本仓文件占用，后续任何
   同名模块（哪怕来自别的目录/第三方库）都会被静默劫持，且标准库同名模块
   （``json`` / ``yaml`` / ``time``）会被误伤。

   本文件安装一个 ``sys.meta_path`` 守卫（:class:`_FlatImportGuard`）：
   仅当**通用名**恰好解析到本仓 ``jty-extensions/app`` 下的同名文件时，
   才把该模块改以**唯一私有名**（``jty_app_<name>``）加载，从而
   ``sys.modules`` 中**不再出现**本仓来源的 ``main`` / ``json`` / ``yaml`` /
   ``time``。非通用名（如 ``jty_model_proxy``、``pdf_pipeline``）不受影响，
   标准库同名模块更不受影响（守卫只在"解析到本仓文件"时才介入）。

   **守卫不改变被导入模块的行为**：模块体原样执行，``__name__`` 变为唯一
   私有名（避免跨仓库同名碰撞），但 ``create_app()`` / 契约函数等对外 API
   完全一致；模块级 Fail-Closed 语义（缺关键环境变量即抛错）保持不变。

3. **可失败的顶层名污染自检**
   :func:`detect_generic_pollution` 精确判定"本仓路径注入的通用顶层名"：
   只看 ``sys.modules`` 中名字属于通用名集合、且模块文件落在**本仓目录**
   下的条目——标准库自带的同名模块（``json`` / ``yaml`` / ``time``）文件在
   Python 安装目录内，**不会**被误报。判定结果由会话级夹具在收尾时强制
   断言（发现污染即 pytest 失败），并由
   ``tests/test_routers_mount.py`` 用合成污染样本反向验证该判定**确实可失败**
   （避免自检退化成"永远通过"的空断言）。

4. **统一注入点的存活守卫（收集顺序无关性）**
   本文件是 ``jty-extensions/app`` 的**唯一**注入点，因此它必须**自己守护**
   自己注入的那条路径：任何用例（无论来自哪个分支的文件）在其收尾阶段把
   该路径从 ``sys.path`` 移除后，后续用例的 ``import routers`` / ``import main``
   就会以 ``ModuleNotFoundError`` 失败——这会让测试结果**依赖收集顺序**。

   为此本文件安装一个 ``autouse`` 的**函数级**守卫
   （:func:`_guard_app_dir_sys_path`），在每个用例的**建立前**与**拆除后**
   各检查一次：若统一注入点已不在 ``sys.path`` 中，就**按原位置（索引 0）
   原样恢复**。

   该守卫的确定性边界（刻意为之）：
   - 它**只**恢复自己注入的那**一条**绝对路径，**不**新增任何其他路径；
   - 它**不**吞掉任何异常，**不**改动断言，**不**跳过用例；
   - 依赖确实缺失时，``ModuleNotFoundError`` 仍会照常抛出（守卫只补回
     ``sys.path`` 条目，不提供任何模块、不做 import 兜底）；
   - 它与用例执行顺序、用例名无关：判定条件只有"该绝对路径是否仍在
     ``sys.path`` 中"这一条。

红线对应：
- 红线 7（仓库安全）：本文件不含任何密钥 / 内网地址 / 真实工程数据；
- 测试纪律：被测模块一律以唯一模块名加载，绝不向 pytest 进程注入
  ``main`` / ``json`` / ``yaml`` / ``time`` 等通用顶层名。
"""

from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
import types
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# 仓库路径常量（统一 sys.path 注入点）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = (REPO_ROOT / "jty-extensions" / "app").resolve()

#: 统一注入：``jty-extensions/app`` 平铺可导入（与各测试文件原有约定一致）
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))


def ensure_app_dir_on_sys_path() -> bool:
    """确保统一注入点仍在 ``sys.path`` 中；**确曾**被移除并恢复时返回 ``True``。

    只做一件事：检查 :data:`APP_DIR` 的绝对路径字符串是否仍在 ``sys.path`` 中，
    若不在则**按索引 0 原样恢复**（与本文件最初的注入方式完全一致）。

    - 不新增除 :data:`APP_DIR` 之外的任何路径；
    - 不吞异常、不做 import 兜底——依赖真的缺失时依旧抛
      ``ModuleNotFoundError``；
    - 判定条件与用例顺序、用例名无关（纯路径存在性检查），
      因此结果是**确定性**的。
    """
    entry = str(APP_DIR)
    if entry in sys.path:
        return False
    sys.path.insert(0, entry)
    return True

#: 需要重点盯防的**通用**顶层名（标准库同名模块本身合法，见判定逻辑）
GENERIC_TOP_LEVEL_NAMES: tuple[str, ...] = ("main", "json", "yaml", "time")

#: 改以唯一私有名加载时使用的前缀
UNIQUE_MODULE_PREFIX = "jty_app_"


# ---------------------------------------------------------------------------
# 2. 平铺导入的顶层名污染收敛（sys.meta_path 守卫）
# ---------------------------------------------------------------------------
class _FlatImportLoader:
    """按唯一私有名加载本仓模块的加载器（带一次性执行语义）。

    - 首次加载：编译并执行模块源码（与普通导入完全一致）；
    - 再次导入：直接复用 ``sys.modules`` 中的同一个模块对象
      （等价于标准库的模块缓存语义，**不会**重复执行模块体）；
    - 模块体抛错时向上抛出（Fail-Closed 语义不被吞掉）。
    """

    def __init__(self, unique_name: str, path: str) -> None:
        self._unique_name = unique_name
        self._path = path

    def create_module(self, spec: importlib.machinery.ModuleSpec) -> types.ModuleType:
        """返回模块对象（已缓存则复用，保证同一模块只被执行一次）。"""
        cached = sys.modules.get(self._unique_name)
        if cached is not None:
            return cached
        module = types.ModuleType(self._unique_name)
        module.__file__ = self._path
        module.__loader__ = self  # type: ignore[attr-defined]
        module.__package__ = ""
        module.__spec__ = spec
        return module

    def exec_module(self, module: types.ModuleType) -> None:
        """执行模块体（已执行过则跳过；异常原样抛出）。"""
        if module.__dict__.get("_jty_flat_module_loaded"):
            return
        source = Path(self._path).read_bytes()
        code = compile(source, self._path, "exec")
        exec(code, module.__dict__)  # noqa: S102 - 等价于标准库导入执行语义
        module.__dict__["_jty_flat_module_loaded"] = True

    def get_filename(self, fullname: str | None = None) -> str:
        """返回源码路径（保持 ``importlib`` 加载器契约）。"""
        return self._path

    def get_source(self, fullname: str | None = None) -> str:
        """返回源码文本（保持 ``importlib`` 加载器契约）。"""
        return Path(self._path).read_text(encoding="utf-8")

    def is_package(self, fullname: str | None = None) -> bool:
        """本仓平铺模块一律不是包。"""
        return False


class _FlatImportGuard:
    """``sys.meta_path`` 守卫：把本仓通用顶层名改以唯一私有名加载。

    只在同时满足下列条件时介入：

    1. 导入的是**顶层**通用名（``main`` / ``json`` / ``yaml`` / ``time``）；
    2. 该名字恰好解析到本仓 ``jty-extensions/app`` 下的同名 ``.py`` 文件。

    其余情形一律返回 ``None``，交回标准导入机制处理——因此标准库自带的
    ``json`` / ``yaml`` / ``time`` 与任何第三方同名模块**完全不受影响**。
    """

    def find_spec(
        self,
        fullname: str,
        path: list[str] | None = None,
        target: types.ModuleType | None = None,
    ) -> importlib.machinery.ModuleSpec | None:
        """返回改名的模块规格；不属于本仓通用名则返回 ``None``。"""
        if "." in fullname or fullname not in GENERIC_TOP_LEVEL_NAMES:
            return None
        if str(APP_DIR) not in sys.path:
            return None
        candidate = APP_DIR / f"{fullname}.py"
        if not candidate.is_file():
            return None
        unique_name = f"{UNIQUE_MODULE_PREFIX}{fullname}"
        spec = importlib.util.spec_from_file_location(unique_name, str(candidate))
        if spec is None:  # pragma: no cover - 理论上不会发生
            return None
        spec.loader = _FlatImportLoader(unique_name, str(candidate))
        return spec


def _install_flat_import_guard() -> None:
    """安装守卫（幂等：重复安装只保留一个）。"""
    for finder in sys.meta_path:
        if isinstance(finder, _FlatImportGuard):
            return
    sys.meta_path.insert(0, _FlatImportGuard())


_install_flat_import_guard()


# ---------------------------------------------------------------------------
# 3. 可失败的顶层名污染自检
# ---------------------------------------------------------------------------
def detect_generic_pollution(
    names: tuple[str, ...] = GENERIC_TOP_LEVEL_NAMES,
    namespace: dict[str, types.ModuleType] | None = None,
) -> list[tuple[str, str]]:
    """返回"由本仓路径注入的通用顶层名"清单（精确判定，不误报标准库）。

    :param names: 待检查的通用名集合（默认 ``main`` / ``json`` / ``yaml`` / ``time``）；
    :param namespace: 待检查的模块命名空间（默认 ``sys.modules``）；
    :return: ``[(顶层名, 模块文件路径), ...]``；为空表示无污染。

    判定口径：**只看模块文件是否落在本仓目录内**。标准库自带的同名模块
    （``json`` / ``yaml`` / ``time``）文件位于 Python 安装目录，
    因此**不会**被误判为污染。
    """
    modules = sys.modules if namespace is None else namespace
    hits: list[tuple[str, str]] = []
    for name in names:
        module = modules.get(name)
        if module is None:
            continue
        origin = getattr(module, "__file__", None)
        if not origin:
            continue
        try:
            resolved = Path(origin).resolve()
        except (OSError, ValueError):  # pragma: no cover - 极端路径
            continue
        if resolved == REPO_ROOT or REPO_ROOT in resolved.parents:
            hits.append((name, origin))
    return hits


@pytest.fixture(scope="session", autouse=True)
def _enforce_no_generic_toplevel_pollution() -> None:
    """会话收尾强制断言：pytest 进程顶层命名空间不得含本仓来源的通用名。"""
    yield
    hits = detect_generic_pollution()
    if hits:
        detail = "；".join(f"{name} -> {origin}" for name, origin in hits)
        pytest.fail(
            "检测到本仓路径注入的通用顶层名污染（pytest 进程顶层命名空间被劫持）："
            f"{detail}。请改用 importlib.util.spec_from_file_location 以唯一模块名导入。",
            pytrace=False,
        )


@pytest.fixture(scope="session")
def generic_pollution_detector():
    """暴露 :func:`detect_generic_pollution`，供用例反向验证"自检确实可失败"。"""
    return detect_generic_pollution


# ---------------------------------------------------------------------------
# 4. 统一注入点的存活守卫（收集顺序无关性）
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def _guard_app_dir_sys_path():
    """守卫：本文件注入的 app 目录在任何用例收尾之后**仍然留在** ``sys.path``。

    - **建立前**检查一次：即使某处（模块级代码 / 其它夹具 / 其它测试文件）
      把该路径删掉了，本用例开始前也一定拿得到它；
    - **拆除后**检查一次：本用例收尾（用例体 ``finally``、本用例用到的夹具
      拆除）若把该路径删掉了，本守卫会在**最后**把它按原位恢复。

    pytest 的夹具拆除顺序为"建立顺序的逆序"，且 ``conftest.py`` 级
    ``autouse`` 夹具比模块级 ``autouse`` 夹具更早建立、更晚拆除，因此本守卫
    的拆除动作发生在被测用例**所有**其它拆除动作之后——这正是"任何用例
    teardown 之后该路径仍然存在"的语义。

    守卫**不**改变任何断言语义，也**不**吞掉真实的导入错误。
    """
    ensure_app_dir_on_sys_path()
    yield
    ensure_app_dir_on_sys_path()
