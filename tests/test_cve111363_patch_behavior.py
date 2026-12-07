#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_cve111363_patch_behavior.py —— CVE-2026-111363 补丁行为级测试（K5）。

派单契约要点：
  * 原版 clone 定位顺序：环境变量 ``JTY_BISHENG_CLONE`` → ``<仓库根>/bisheng`` →
    经 ``git rev-parse --git-common-dir`` 求主仓根下的 ``bisheng``（worktree 内运行
    走这条）→ 都没有则 pytest.skip（模块级）。
  * 用 K4（scripts/bisheng_patches.py）内部函数产出补丁态临时副本；
  * AST 抽取补丁态 ``get_file_bbox`` 与 ``get_file_bbox_unchecked``（含装饰器）
    源码段，在桩命名空间中 exec；
  * 桩：``KnowledgeFileDao.query_by_id_sync``（及取数体所需的 ``select_list``）、
    ``run_async_safe``、``require_business_action``、``NotFoundError``、
    ``UnAuthorizedError``、记录调用次数的 ``get_minio_storage_sync``、``json``、
    ``classmethod``、``Any``、``Request``、``UserPayload``。
  * T1 授权用户返回 bbox；T2 被拒 → UnAuthorizedError 且 bbox 零读取；
    T3 login_user=None → UnAuthorizedError（桩对 None 静默放行）；
    T4 文件不存在 → NotFoundError 而非 IndexError；
    T5 get_file_bbox_unchecked 无用户可用；
    T6 补丁态 citation 服务调用 get_file_bbox_unchecked、全树无
    ``get_file_bbox, None, None`` 残留；
    T7 AST 行号序：鉴权先于取数；
    T8 负向对照——原版 get_file_bbox 对被拒用户仍返回数据。

纪律：被测脚本以 importlib.util.spec_from_file_location 唯一名加载；不向 pytest
进程注入通用顶层名；全部数据为脱敏合成（红线 7）；基座 clone 只读。
"""

from __future__ import annotations

import ast
import importlib.util
import json
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable

import pytest

SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "bisheng_patches.py"
SERVICE_REL = Path("knowledge/domain/services/knowledge_service.py")
CITATION_REL = Path("citation/domain/services/citation_resolve_service.py")

# ---------------------------------------------------------------------------
# 原版 clone 定位（契约顺序）
# ---------------------------------------------------------------------------
def _repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _valid_clone(candidate: Path) -> Path | None:
    if (candidate / "src" / "backend" / "bisheng").is_dir():
        return candidate
    return None


def _find_bisheng_clone() -> Path | None:
    # ① 环境变量
    import os

    env_raw = os.environ.get("JTY_BISHENG_CLONE")
    if env_raw:
        found = _valid_clone(Path(env_raw))
        if found is not None:
            return found
    # ② <仓库根>/bisheng
    found = _valid_clone(_repo_root() / "bisheng")
    if found is not None:
        return found
    # ③ 主仓根（--git-common-dir）下的 bisheng（worktree 内运行走这条）
    proc = subprocess.run(
        ["git", "-C", str(_repo_root()), "rev-parse", "--git-common-dir"],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
    )
    if proc.returncode == 0:
        common = Path(proc.stdout.strip())
        if not common.is_absolute():
            common = (_repo_root() / common).resolve()
        found = _valid_clone(common.parent / "bisheng")
        if found is not None:
            return found
    return None


CLONE = _find_bisheng_clone()

if CLONE is None:  # pragma: no cover - CI/本地均应有 clone；无 clone 才走此分支
    pytest.skip(
        "未找到 BISHENG 原版 clone（依次尝试 JTY_BISHENG_CLONE / <仓库根>/bisheng / "
        "git-common-dir 主仓根下的 bisheng），行为级测试跳过",
        allow_module_level=True,
    )

# ---------------------------------------------------------------------------
# 合成数据（红线 7：全部脱敏合成，非真实业务数据）
# ---------------------------------------------------------------------------
SYNTH_BBOX = {"page_no": 1, "bboxes": [[0, 0, 120, 40]], "synthetic": True}
SYNTH_OBJECT_NAME = "synthetic/knowledge/bbox-object.json"

USER_ALLOWED = SimpleNamespace(user_id=1001, user_name="synthetic-allowed")
USER_DENIED = SimpleNamespace(user_id=2002, user_name="synthetic-denied")
SYNTH_FILE = SimpleNamespace(id=321, knowledge_id=42, name="synthetic.pdf")
SYNTH_FILE_INFO = SimpleNamespace(id=321, bbox_object_name=SYNTH_OBJECT_NAME)


class StubNotFoundError(Exception):
    """桩异常：模拟 bisheng.common.errcode.http_error.NotFoundError（补丁以 msg= 关键字抛出）。"""

    def __init__(self, msg: str = "synthetic not found") -> None:
        super().__init__(msg)
        self.msg = msg


class StubUnAuthorizedError(Exception):
    """桩异常：模拟 bisheng.common.errcode.http_error.UnAuthorizedError（同上）。"""

    def __init__(self, msg: str = "synthetic unauthorized") -> None:
        super().__init__(msg)
        self.msg = msg


# ---------------------------------------------------------------------------
# AST 抽取（含装饰器）
# ---------------------------------------------------------------------------
def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def extract_class_member_sources(
    service_py: Path, class_name: str, wanted: set[str]
) -> dict[str, str]:
    """AST 抽取类成员函数源码段（含装饰器行，def 行上溯到首个装饰器）。"""
    source = _read_text(service_py)
    tree = ast.parse(source)
    lines = source.splitlines()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == class_name:
            segments: dict[str, str] = {}
            for member in node.body:
                if isinstance(member, ast.FunctionDef) and member.name in wanted:
                    start = min(
                        [member.lineno] + [d.lineno for d in member.decorator_list]
                    )
                    segments[member.name] = "\n".join(
                        lines[start - 1: member.end_lineno]
                    )
            missing = wanted - set(segments)
            if missing:
                raise AssertionError(f"补丁态类 {class_name} 缺少成员: {sorted(missing)}")
            return segments
    raise AssertionError(f"未找到类 {class_name}: {service_py}")


def build_service_class(segments: dict[str, str], namespace: dict[str, Any]) -> type:
    """把抽取的成员源码段组装进合成类并在桩命名空间中 exec。"""
    body = "\n\n".join(segments[name] for name in segments)
    indented = "\n".join(
        ("    " + line) if line.strip() else line for line in body.splitlines()
    )
    class_src = "class KnowledgeService:\n" + indented
    exec(compile(class_src, "<patched-extract>", "exec"), namespace)  # noqa: S102
    return namespace["KnowledgeService"]


# ---------------------------------------------------------------------------
# 桩命名空间（记录调用次数；被拒用户集合可配）
# ---------------------------------------------------------------------------
class ServiceHarness:
    """被抽取函数的桩环境：计数 + 可配置拒绝集合 + 可配置查询结果。"""

    def __init__(
        self,
        *,
        query_result: Any = SYNTH_FILE,
        select_result: list[Any] | None = None,
        denied_users: tuple[Any, ...] = (),
    ) -> None:
        self.query_calls = 0
        self.select_calls = 0
        self.require_calls = 0
        self.minio_calls = 0
        self.minio_get_calls = 0
        self.query_result = query_result
        self.select_result = [SYNTH_FILE_INFO] if select_result is None else select_result
        # SimpleNamespace 不可哈希，用按身份（is）判定的元组而非集合
        self.denied_users = tuple(denied_users)
        self.namespace = self._build_namespace()

    # --- 桩实现 -----------------------------------------------------------
    def _query_by_id_sync(self, file_id: int) -> Any:
        self.query_calls += 1
        return self.query_result

    def _select_list(self, file_ids: list[int]) -> list[Any]:
        self.select_calls += 1
        return self.select_result

    def _require_business_action(
        self, login_user: Any, *, resource_type: str, resource_id: Any, action: str
    ) -> None:
        self.require_calls += 1
        if any(login_user is u for u in self.denied_users):
            raise StubUnAuthorizedError("stub: business action denied")
        # 桩对 None 及其余用户静默放行（契约：T3 须证明补丁自身拒绝 None）

    def _get_minio_storage_sync(self) -> Any:
        self.minio_calls += 1
        harness = self

        class _MinioStub:
            bucket = "synthetic-bucket"

            def get_object_sync(self, bucket_name: str = "", object_name: str = "") -> bytes:
                harness.minio_get_calls += 1
                assert object_name == SYNTH_OBJECT_NAME, f"非合成对象名: {object_name}"
                return json.dumps(SYNTH_BBOX, ensure_ascii=False).encode("utf-8")

        return _MinioStub()

    def _build_namespace(self) -> dict[str, Any]:
        harness = self

        class KnowledgeFileDao:
            @classmethod
            def query_by_id_sync(cls, file_id: int) -> Any:
                return harness._query_by_id_sync(file_id)

            @classmethod
            def select_list(cls, file_ids: list[int]) -> list[Any]:
                return harness._select_list(file_ids)

        return {
            "KnowledgeFileDao": KnowledgeFileDao,
            "run_async_safe": lambda value, timeout=None: value,
            "require_business_action": harness._require_business_action,
            "NotFoundError": StubNotFoundError,
            "UnAuthorizedError": StubUnAuthorizedError,
            "get_minio_storage_sync": harness._get_minio_storage_sync,
            "json": SimpleNamespace(loads=json.loads),
            "classmethod": classmethod,
            "Any": Any,
            "Request": object,
            "UserPayload": object,
        }

    @property
    def service(self) -> type:
        return self.namespace["KnowledgeService"]


def make_harness(segments: dict[str, str], **kwargs: Any) -> ServiceHarness:
    harness = ServiceHarness(**kwargs)
    build_service_class(segments, harness.namespace)
    return harness


# ---------------------------------------------------------------------------
# 会话级共享产物：K4 内部函数产出补丁态临时副本（只读使用）
# ---------------------------------------------------------------------------
@pytest.fixture(scope="session")
def patch_tool() -> Any:
    """以唯一模块名加载 K4 工具（conftest 纪律：不向 pytest 进程留通用顶层名）。"""
    name = "jty_bisheng_patches_k5"
    spec = importlib.util.spec_from_file_location(name, SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        registered = sys.modules.get(name)
        if registered is not None and getattr(registered, "__file__", None) == str(SCRIPT_PATH):
            del sys.modules[name]
    return module


@pytest.fixture(scope="session")
def patched_tree(tmp_path_factory: Any, patch_tool: Any) -> Path:
    """补丁态临时副本（会话级一次构建，只读共享；tmp 由 pytest 收尾清理）。"""
    workdir = tmp_path_factory.mktemp("patched_copy")
    return patch_tool.build_patched_copy(CLONE, workdir)


@pytest.fixture(scope="session")
def patched_sources(patched_tree: Path) -> dict[str, str]:
    service_py = patched_tree / "src" / "backend" / "bisheng" / SERVICE_REL
    return extract_class_member_sources(
        service_py, "KnowledgeService", {"get_file_bbox", "get_file_bbox_unchecked"}
    )


# ---------------------------------------------------------------------------
# T1 授权用户返回 bbox
# ---------------------------------------------------------------------------
def test_t1_authorized_user_gets_bbox(patched_sources: dict[str, str]) -> None:
    harness = make_harness(patched_sources)
    result = harness.service.get_file_bbox(None, USER_ALLOWED, SYNTH_FILE.id)
    assert result == SYNTH_BBOX, f"授权用户应取回 bbox，实际: {result}"
    assert harness.require_calls == 1, "应恰好做一次业务动作鉴权"
    assert harness.minio_calls == 1, "应恰好取一次 bbox 对象"
    assert harness.query_calls == 1, "应恰好查一次文件存在性"


# ---------------------------------------------------------------------------
# T2 被拒 → UnAuthorizedError 且 bbox 零读取
# ---------------------------------------------------------------------------
def test_t2_denied_user_rejected_without_bbox_read(patched_sources: dict[str, str]) -> None:
    harness = make_harness(patched_sources, denied_users=(USER_DENIED,))
    with pytest.raises(StubUnAuthorizedError):
        harness.service.get_file_bbox(None, USER_DENIED, SYNTH_FILE.id)
    assert harness.minio_calls == 0, "被拒用户不得触发任何 bbox 读取（MinIO 桩调用须为 0）"
    assert harness.require_calls == 1, "鉴权应恰好执行一次（并抛拒绝）"
    assert harness.query_calls == 1, "存在性检查应已执行（先存在后鉴权惯例）"


# ---------------------------------------------------------------------------
# T3 login_user=None → 补丁自身拒绝（桩对 None 静默放行）
# ---------------------------------------------------------------------------
def test_t3_none_login_user_rejected_by_patch(patched_sources: dict[str, str]) -> None:
    harness = make_harness(patched_sources)  # 桩不拒绝 None：UnAuthorizedError 只能来自补丁
    with pytest.raises(StubUnAuthorizedError):
        harness.service.get_file_bbox(None, None, SYNTH_FILE.id)
    assert harness.require_calls == 0, "None 拒绝必须发生在鉴权之前（不得透传给鉴权桩）"
    assert harness.minio_calls == 0, "None 用户不得触发任何 bbox 读取"
    assert harness.query_calls == 0, "None 拒绝必须发生在存在性检查之前"


# ---------------------------------------------------------------------------
# T4 文件不存在 → NotFoundError 而非 IndexError
# ---------------------------------------------------------------------------
def test_t4_missing_file_raises_not_found(patched_sources: dict[str, str]) -> None:
    harness = make_harness(patched_sources, query_result=None, select_result=[])
    with pytest.raises(StubNotFoundError) as excinfo:
        harness.service.get_file_bbox(None, USER_ALLOWED, 999999)
    assert not isinstance(excinfo.value, IndexError), "缺文件应得 NotFoundError 而非 IndexError"
    assert harness.minio_calls == 0, "缺文件不得触发 bbox 读取"
    assert harness.select_calls == 0, "缺文件不得进入取数段（select_list 桩不应被调）"


# ---------------------------------------------------------------------------
# T5 get_file_bbox_unchecked 无用户可用（内部方法契约）
# ---------------------------------------------------------------------------
def test_t5_unchecked_internal_call(patched_sources: dict[str, str]) -> None:
    harness = make_harness(patched_sources)
    result = harness.service.get_file_bbox_unchecked(SYNTH_FILE.id)
    assert result == SYNTH_BBOX, f"内部取数应返回 bbox，实际: {result}"
    assert harness.require_calls == 0, "unchecked 方法不得触发鉴权"
    assert harness.query_calls == 0, "unchecked 方法不得做存在性检查"
    assert harness.minio_calls == 1


# ---------------------------------------------------------------------------
# T6 补丁态 citation 调用 unchecked；全树无 get_file_bbox, None, None 残留
# ---------------------------------------------------------------------------
def test_t6_citation_uses_unchecked_and_no_idor_call_left(patched_tree: Path) -> None:
    pkg_root = patched_tree / "src" / "backend" / "bisheng"
    citation_py = pkg_root / CITATION_REL
    citation_text = _read_text(citation_py)
    assert "KnowledgeService.get_file_bbox_unchecked" in citation_text, (
        "补丁态 citation 服务应改调 get_file_bbox_unchecked:\n"
        + "\n".join(
            f"{i}: {line}" for i, line in enumerate(citation_text.splitlines(), 1)
            if "file_bbox" in line
        )
    )
    forbidden = "get_file_bbox, None, None"
    hits: list[str] = []
    for py in pkg_root.rglob("*.py"):
        text = _read_text(py)
        if forbidden in text:
            hits.append(f"{py.relative_to(pkg_root)}: "
                        + next(l for l in text.splitlines() if forbidden in l))
    assert not hits, f"补丁后全树仍残留越权调用形态 {forbidden!r}: {hits}"


# ---------------------------------------------------------------------------
# T7 AST 行号序：鉴权先于取数
# ---------------------------------------------------------------------------
def test_t7_auth_precedes_data_fetch_in_ast(patched_sources: dict[str, str]) -> None:
    segment = textwrap.dedent(patched_sources["get_file_bbox"])
    tree = ast.parse(segment)
    auth_lines: list[int] = []
    fetch_lines: list[int] = []

    class _Visitor(ast.NodeVisitor):
        def visit_Call(self, node: ast.Call) -> None:
            name = ""
            func = node.func
            if isinstance(func, ast.Name):
                name = func.id
            elif isinstance(func, ast.Attribute):
                name = func.attr
            if name == "require_business_action":
                auth_lines.append(node.lineno)
            if name == "get_file_bbox_unchecked":
                fetch_lines.append(node.lineno)
            self.generic_visit(node)

        def visit_Raise(self, node: ast.Raise) -> None:
            exc = node.exc
            name = ""
            if isinstance(exc, ast.Call) and isinstance(exc.func, ast.Name):
                name = exc.func.id
            elif isinstance(exc, ast.Name):
                name = exc.id
            if name == "UnAuthorizedError":
                auth_lines.append(node.lineno)
            self.generic_visit(node)

    _Visitor().visit(tree)
    assert auth_lines and fetch_lines, (
        f"补丁态 get_file_bbox 应同时含鉴权与取数调用: auth={auth_lines}, fetch={fetch_lines}"
    )
    assert max(auth_lines) < min(fetch_lines), (
        f"鉴权（行 {auth_lines}）必须全部先于取数（行 {fetch_lines}）"
    )


# ---------------------------------------------------------------------------
# T8 负向对照：原版 get_file_bbox 对被拒用户仍返回数据（漏洞形态自证）
# ---------------------------------------------------------------------------
def test_t8_original_function_leaks_bbox_to_denied_user() -> None:
    original_service_py = CLONE / "src" / "backend" / "bisheng" / SERVICE_REL
    segments = extract_class_member_sources(
        original_service_py, "KnowledgeService", {"get_file_bbox"}
    )
    harness = make_harness(segments, denied_users=(USER_DENIED,))
    result = harness.service.get_file_bbox(None, USER_DENIED, SYNTH_FILE.id)
    assert result == SYNTH_BBOX, (
        f"负向对照失效：原版函数未把 bbox 返回给被拒用户（实际: {result!r}）——"
        "桩或 AST 抽取出错，须修测试而非迁就"
    )
    assert harness.minio_calls == 1, "原版函数应触发了 bbox 读取（漏洞证据）"
    assert harness.require_calls == 0, "原版函数未做任何鉴权（漏洞证据）"
