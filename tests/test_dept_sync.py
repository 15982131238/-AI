#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_dept_sync.py —— sync_departments.py 的单测（Phase 1A 分支 C · dept-rbac）。

硬约束（派单契约 + 红线 7 + 角色契约硬边界）：
  * 测试数据 100% 合成：部门树取 tests/fixtures/synthetic_dept_tree.json
    （节点带 Synthetic 标注、假部门名）；HMAC 密钥样例取
    tests/fixtures/synthetic_dept_sync_secret.txt，运行时加载，
    本测试文件严禁内联任何疑似密钥字面量；
  * 不触网：HTTP 全部经 httpx.MockTransport 注入，无真实数据包；
  * 密钥仅来自环境变量（monkeypatch 注入合成样例），验证 Fail-Closed 行为；
  * 断言 X-Signature == HMAC-SHA256(请求体字节, 合成密钥)。
"""

from __future__ import annotations

import hashlib
import hmac
import importlib.util
import json
import sys
from pathlib import Path

import httpx
import pytest

# ---------------------------------------------------------------------------
# 被测脚本与合成 fixture（运行时加载）
# ---------------------------------------------------------------------------
SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "sync_departments.py"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
SYNTHETIC_TREE = FIXTURES_DIR / "synthetic_dept_tree.json"
SYNTHETIC_SECRET_FILE = FIXTURES_DIR / "synthetic_dept_sync_secret.txt"

SECRET_ENV_VAR = "JTY_DEPT_SYNC_SECRET"
SYNC_PATH = "/api/v1/departments/sync"


def load_synthetic_secret() -> str:
    """从 tests/fixtures/synthetic_* 读取合成密钥样例（严禁内联源码）。"""
    return SYNTHETIC_SECRET_FILE.read_text(encoding="utf-8").strip()


def _load_module(path: Path, name: str):
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None  # pytest 内断言可接受
    module = importlib.util.module_from_spec(spec)
    # dataclass 装饰器执行时会查 sys.modules[cls.__module__]，必须先注册（踩坑记录）
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


mod = _load_module(SCRIPT_PATH, "sync_departments_under_test")


@pytest.fixture()
def synthetic_secret(monkeypatch: pytest.MonkeyPatch) -> str:
    """把合成密钥样例注入环境变量（模拟部署态），并返回其值。"""
    secret = load_synthetic_secret()
    monkeypatch.setenv(SECRET_ENV_VAR, secret)
    return secret


# ---------------------------------------------------------------------------
# fixture 数据与解析
# ---------------------------------------------------------------------------
def test_synthetic_tree_declares_synthetic_annotation() -> None:
    """红线 7：树 fixture 必须带 Synthetic 标注与免责说明。"""
    data = json.loads(SYNTHETIC_TREE.read_text(encoding="utf-8"))
    assert data["synthetic"] is True
    assert "Synthetic" in data["notice"]
    for node in data["departments"]:
        assert node["external_id"].startswith("SYN-")
        assert "Synthetic" in node["name"]


def test_load_tree_parses_synthetic_fixture() -> None:
    nodes = mod.load_tree(SYNTHETIC_TREE)
    assert len(nodes) == 8
    roots = [n for n in nodes if n.parent_external_id is None]
    assert len(roots) == 1
    assert roots[0].external_id == "SYN-DEPT-000"


def test_load_tree_rejects_duplicate_external_id(tmp_path: Path) -> None:
    tree = tmp_path / "dup.json"
    tree.write_text(
        json.dumps(
            {
                "departments": [
                    {"external_id": "SYN-A", "name": "合成甲", "parent_external_id": None},
                    {"external_id": "SYN-A", "name": "合成乙", "parent_external_id": None},
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    with pytest.raises(mod.TreeValidationError, match="重复 external_id"):
        mod.load_tree(tree)


# ---------------------------------------------------------------------------
# 拓扑排序：父先于子 / 19312 / 环
# ---------------------------------------------------------------------------
def _ids(ordered) -> list[str]:
    return [node.external_id for node in ordered]


def test_topo_sort_parent_before_child() -> None:
    ordered = mod.topo_sort(mod.load_tree(SYNTHETIC_TREE))
    position = {node.external_id: idx for idx, node in enumerate(ordered)}
    for node in ordered:
        if node.parent_external_id is None:
            continue
        assert position[node.parent_external_id] < position[node.external_id], (
            f"父节点 {node.parent_external_id} 必须先于子节点 {node.external_id}"
        )


def test_topo_sort_stable_within_level() -> None:
    """同层节点保持输入顺序（确定性，便于复核同步计划）。"""
    ordered = mod.topo_sort(mod.load_tree(SYNTHETIC_TREE))
    # fixture 中 SYN-DEPT-010 / 020 / 900 依次排在根之后
    ids = _ids(ordered)
    assert ids[:4] == ["SYN-DEPT-000", "SYN-DEPT-010", "SYN-DEPT-020", "SYN-DEPT-900"]


def test_topo_sort_missing_parent_carries_19312_semantics() -> None:
    nodes = [
        mod.DeptNode("SYN-ROOT", "合成根", None, 0),
        mod.DeptNode("SYN-ORPHAN", "合成孤儿节点", "SYN-GHOST", 1),
    ]
    with pytest.raises(mod.ParentMissingError) as excinfo:
        mod.topo_sort(nodes)
    message = str(excinfo.value)
    assert "19312" in message
    assert "parent_missing" in message
    assert "assert_parent_chain_exists" in message
    assert "SYN-GHOST" in message


def test_topo_sort_rejects_cycle() -> None:
    nodes = [
        mod.DeptNode("SYN-A", "合成甲", "SYN-B", 0),
        mod.DeptNode("SYN-B", "合成乙", "SYN-A", 0),
    ]
    with pytest.raises(mod.TreeValidationError, match="环"):
        mod.topo_sort(nodes)


def test_topo_sort_rejects_self_parent() -> None:
    nodes = [mod.DeptNode("SYN-A", "合成甲", "SYN-A", 0)]
    with pytest.raises(mod.TreeValidationError, match="自身为父节点"):
        mod.topo_sort(nodes)


# ---------------------------------------------------------------------------
# 批次切分与请求体
# ---------------------------------------------------------------------------
def _synthetic_nodes() -> list:
    return mod.load_tree(SYNTHETIC_TREE)


def test_build_batches_splits_in_order() -> None:
    batches = mod.build_batches(_synthetic_nodes(), 3)
    assert [len(batch) for batch in batches] == [3, 3, 2]
    flat = [node.external_id for batch in batches for node in batch]
    assert flat == _ids(mod.topo_sort(_synthetic_nodes()))


def test_build_batches_rejects_non_positive_size() -> None:
    with pytest.raises(ValueError):
        mod.build_batches(_synthetic_nodes(), 0)


def test_build_payload_is_deterministic_bytes() -> None:
    nodes = mod.topo_sort(_synthetic_nodes())
    batch = nodes[:2]
    body_a = mod.build_payload(batch, 1, 3)
    body_b = mod.build_payload(batch, 1, 3)
    assert body_a == body_b
    payload = json.loads(body_a.decode("utf-8"))
    assert payload["schema_version"] == mod.SCHEMA_VERSION
    assert payload["source"] == "jty-dept-sync"
    assert payload["batch_index"] == 1
    assert payload["batch_total"] == 3
    assert payload["departments"][0]["external_id"] == "SYN-DEPT-000"
    assert payload["departments"][0]["parent_external_id"] is None


def test_sign_body_matches_hmac_sha256() -> None:
    """X-Signature 必须等于 HMAC-SHA256(请求体字节, 合成密钥)，密钥来自 fixture。"""
    secret = load_synthetic_secret()
    body = mod.build_payload(mod.topo_sort(_synthetic_nodes())[:3], 1, 3)
    expected = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    assert mod.sign_body(body, secret) == expected
    assert mod.SIGNATURE_HEADER == "X-Signature"


# ---------------------------------------------------------------------------
# 同步执行（MockTransport，不触网）
# ---------------------------------------------------------------------------
class RecordedServer:
    """合成 BISHENG 服务端：记录请求并按脚本回放响应。"""

    def __init__(self, plan) -> None:
        self.plan: list = list(plan)  # 元素: int 状态码 或 Exception 实例
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        outcome = self.plan.pop(0) if self.plan else 200
        if isinstance(outcome, Exception):
            raise outcome
        return httpx.Response(outcome, json={"status_code": outcome})


def test_sync_tree_signs_and_pushes_topo_order(synthetic_secret: str) -> None:
    nodes = mod.topo_sort(_synthetic_nodes())
    server = RecordedServer([200, 200, 200])
    transport = httpx.MockTransport(server.handler)
    summary = mod.sync_tree(
        nodes,
        base_url="http://bisheng-synthetic.test",
        secret=synthetic_secret,
        batch_size=3,
        transport=transport,
        sleep=lambda _seconds: None,
    )
    assert summary["synced_nodes"] == len(nodes)
    assert summary["batches"] == 3
    assert len(server.requests) == 3

    concatenated: list[str] = []
    for request in server.requests:
        assert request.url.path == SYNC_PATH
        assert request.headers["Content-Type"] == "application/json"
        body: bytes = request.content
        expected_sig = hmac.new(
            synthetic_secret.encode("utf-8"), body, hashlib.sha256
        ).hexdigest()
        assert request.headers["X-Signature"] == expected_sig
        payload = json.loads(body.decode("utf-8"))
        concatenated.extend(item["external_id"] for item in payload["departments"])

    # 拼接后的跨批次顺序仍满足父先于子
    position = {external_id: idx for idx, external_id in enumerate(concatenated)}
    ordered = mod.topo_sort(_synthetic_nodes())
    for node in ordered:
        if node.parent_external_id is not None:
            assert position[node.parent_external_id] < position[node.external_id]


def test_sync_tree_retries_on_5xx_then_succeeds(synthetic_secret: str) -> None:
    nodes = mod.topo_sort(_synthetic_nodes())
    server = RecordedServer([500, 502, 200])
    sleeps: list[float] = []
    summary = mod.sync_tree(
        nodes,
        base_url="http://bisheng-synthetic.test",
        secret=synthetic_secret,
        batch_size=50,
        retries=3,
        transport=httpx.MockTransport(server.handler),
        sleep=sleeps.append,
    )
    assert summary["synced_nodes"] == len(nodes)
    assert len(server.requests) == 3
    assert len(sleeps) == 2  # 两次失败各退避一次（0.5s、1s 指数退避）
    assert sleeps[0] < sleeps[1]


def test_sync_tree_retries_on_network_error_then_succeeds(synthetic_secret: str) -> None:
    nodes = mod.topo_sort(_synthetic_nodes())
    server = RecordedServer([httpx.ConnectError("synthetic network fault"), 200])
    summary = mod.sync_tree(
        nodes,
        base_url="http://bisheng-synthetic.test",
        secret=synthetic_secret,
        batch_size=50,
        retries=2,
        transport=httpx.MockTransport(server.handler),
        sleep=lambda _seconds: None,
    )
    assert summary["synced_nodes"] == len(nodes)
    assert len(server.requests) == 2  # 计划: 1 次网络失败 + 1 次成功


def test_sync_tree_gives_up_after_retries_on_5xx(synthetic_secret: str) -> None:
    nodes = mod.topo_sort(_synthetic_nodes())
    server = RecordedServer([500, 500, 500])
    with pytest.raises(mod.SyncHTTPError, match="500"):
        mod.sync_tree(
            nodes,
            base_url="http://bisheng-synthetic.test",
            secret=synthetic_secret,
            batch_size=50,
            retries=2,
            transport=httpx.MockTransport(server.handler),
            sleep=lambda _seconds: None,
        )
    assert len(server.requests) == 3  # 首次 + 2 次重试


def test_sync_tree_fail_closed_on_4xx_without_retry(synthetic_secret: str) -> None:
    """4xx 属签名/请求问题，Fail-Closed 立即中止，绝不重试。"""
    nodes = mod.topo_sort(_synthetic_nodes())
    server = RecordedServer([401, 401])
    with pytest.raises(mod.SyncHTTPError, match="401"):
        mod.sync_tree(
            nodes,
            base_url="http://bisheng-synthetic.test",
            secret=synthetic_secret,
            batch_size=50,
            retries=3,
            transport=httpx.MockTransport(server.handler),
            sleep=lambda _seconds: None,
        )
    assert len(server.requests) == 1  # 未重试


def test_sync_tree_stops_when_batch_rejected(synthetic_secret: str) -> None:
    """中途批次失败即中止：后续批次不再发送（防半棵树乱序）。"""
    nodes = mod.topo_sort(_synthetic_nodes())
    server = RecordedServer([200, 422, 200])
    with pytest.raises(mod.SyncHTTPError, match="422"):
        mod.sync_tree(
            nodes,
            base_url="http://bisheng-synthetic.test",
            secret=synthetic_secret,
            batch_size=3,
            retries=0,
            transport=httpx.MockTransport(server.handler),
            sleep=lambda _seconds: None,
        )
    assert len(server.requests) == 2  # 第 3 批未发送


# ---------------------------------------------------------------------------
# CLI main()：Fail-Closed 与 dry-run
# ---------------------------------------------------------------------------
def test_main_missing_secret_fails_closed(monkeypatch: pytest.MonkeyPatch) -> None:
    """密钥缺失即退出（含 dry-run），绝不发包含默认密钥的数据包。"""
    monkeypatch.delenv(SECRET_ENV_VAR, raising=False)
    exit_code = mod.main(
        ["--tree-file", str(SYNTHETIC_TREE), "--dry-run"],
    )
    assert exit_code == mod.EXIT_CONFIG_ERROR
    assert exit_code == 2


def test_main_live_requires_base_url(synthetic_secret: str, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("JTY_BISHENG_BASE_URL", raising=False)
    exit_code = mod.main(["--tree-file", str(SYNTHETIC_TREE)])
    assert exit_code == mod.EXIT_CONFIG_ERROR


def test_main_dry_run_prints_plan_and_sends_nothing(
    synthetic_secret: str,
    capsys: pytest.CaptureFixture,
) -> None:
    exit_code = mod.main(
        ["--tree-file", str(SYNTHETIC_TREE), "--dry-run", "--batch-size", "3"],
    )
    assert exit_code == mod.EXIT_OK
    captured = capsys.readouterr()
    assert "SYN-DEPT-000" in captured.out
    assert "X-Signature" in captured.out
    assert "未发送任何数据包" in captured.out
    assert "批次 3/3" in captured.out  # 8 节点按 3 一批 → 3 批


def test_main_happy_path_posts_signed_batches(
    synthetic_secret: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    server = RecordedServer([200])
    exit_code = mod.main(
        [
            "--tree-file",
            str(SYNTHETIC_TREE),
            "--base-url",
            "http://bisheng-synthetic.test",
            "--batch-size",
            "50",
        ],
        transport=httpx.MockTransport(server.handler),
    )
    assert exit_code == mod.EXIT_OK
    assert len(server.requests) == 1
    body = server.requests[0].content
    expected_sig = hmac.new(
        synthetic_secret.encode("utf-8"), body, hashlib.sha256
    ).hexdigest()
    assert server.requests[0].headers["X-Signature"] == expected_sig


def test_main_rejects_malformed_tree_file(
    synthetic_secret: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setenv("JTY_BISHENG_BASE_URL", "http://bisheng-synthetic.test")
    bad_file = tmp_path / "not_json.json"
    bad_file.write_text("{ 这不是 JSON", encoding="utf-8")
    exit_code = mod.main(["--tree-file", str(bad_file)])
    assert exit_code == mod.EXIT_CONFIG_ERROR


def test_main_parent_missing_exit_code_3(
    synthetic_secret: str,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture,
) -> None:
    monkeypatch.setenv("JTY_BISHENG_BASE_URL", "http://bisheng-synthetic.test")
    orphan_file = tmp_path / "orphan.json"
    orphan_file.write_text(
        json.dumps(
            {
                "departments": [
                    {"external_id": "SYN-ROOT", "name": "合成根", "parent_external_id": None},
                    {
                        "external_id": "SYN-ORPHAN",
                        "name": "合成孤儿（Synthetic）",
                        "parent_external_id": "SYN-GHOST",
                    },
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    exit_code = mod.main(["--tree-file", str(orphan_file), "--dry-run"])
    assert exit_code == mod.EXIT_PARENT_MISSING
    assert exit_code == 3
    assert "19312" in capsys.readouterr().err


def test_module_constants_follow_contract() -> None:
    """契约常量零偏差自检。"""
    assert mod.SYNC_PATH == "/api/v1/departments/sync"
    assert mod.SIGNATURE_HEADER == "X-Signature"
    assert mod.SECRET_ENV_VAR == SECRET_ENV_VAR
    assert mod.UPSTREAM_PARENT_MISSING_CODE == 19312
    assert mod.DEFAULT_BATCH_SIZE == 50
    assert mod.DEFAULT_RETRIES == 3
