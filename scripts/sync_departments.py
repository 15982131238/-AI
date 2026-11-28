#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""sync_departments.py —— 部门树同步脚本（Phase 1A 分支 C · dept-rbac）。

向 BISHENG v3.0.2 后端的批量部门同步端点推送部门树：
    POST {base_url}/api/v1/departments/sync
    请求头 X-Signature = HMAC-SHA256(请求体字节, JTY_DEPT_SYNC_SECRET)

契约要点（派单 20261128-2322-phase1a 第 5 节）：
  * JTY_DEPT_SYNC_SECRET 仅从环境变量读取，缺失时报错退出（Fail-Closed），
    绝不硬编码、绝不设默认值（红线 7：仓库零密钥）；
  * 部门树先做拓扑排序（Kahn 稳定排序，同层保持输入顺序），
    保证父节点先于子节点提交，满足服务端 assert_parent_chain_exists 校验；
  * 父节点缺失时明确报错，错误信息携带上游异常码 19312 语义；
  * 支持 --dry-run（只打印同步计划，不发包）与 --tree-file <json> 输入；
  * HTTP 客户端统一用 httpx（避免 urllib 触发 bandit B310）；
    单测经 httpx.MockTransport 注入，不触网。

退出码约定：
  0  成功（含 --dry-run 计划打印）
  2  配置/输入错误（密钥缺失、base_url 缺失、树文件非法、重复 external_id、环）
  3  父节点缺失（错误信息含 19312 语义，对应 assert_parent_chain_exists）
  4  HTTP 失败（4xx 立即中止；5xx/网络错误重试耗尽）

树文件格式（见 tests/fixtures/synthetic_dept_tree.json 合成样例）：
    {
      "synthetic": true,
      "notice": "...",
      "departments": [
        {"external_id": "SYN-DEPT-000", "name": "...",
         "parent_external_id": null, "sort": 1},
        ...
      ]
    }
根节点 parent_external_id 为 null；sort 缺省按 0 处理。
"""

from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional, Sequence

import httpx

# ---------------------------------------------------------------------------
# 常量（接口契约）
# ---------------------------------------------------------------------------
SYNC_PATH = "/api/v1/departments/sync"
SIGNATURE_HEADER = "X-Signature"
SECRET_ENV_VAR = "JTY_DEPT_SYNC_SECRET"
BASE_URL_ENV_VAR = "JTY_BISHENG_BASE_URL"

SCHEMA_VERSION = "1.0"
PAYLOAD_SOURCE = "jty-dept-sync"

DEFAULT_BATCH_SIZE = 50
DEFAULT_RETRIES = 3
DEFAULT_TIMEOUT_SECONDS = 10.0
RETRY_BACKOFF_BASE_SECONDS = 0.5  # 指数退避基数：0.5s, 1s, 2s ...

# 退出码
EXIT_OK = 0
EXIT_CONFIG_ERROR = 2
EXIT_PARENT_MISSING = 3
EXIT_HTTP_FAILURE = 4

# 上游 assert_parent_chain_exists 异常码（父节点缺失）
UPSTREAM_PARENT_MISSING_CODE = 19312


# ---------------------------------------------------------------------------
# 数据模型与异常
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class DeptNode:
    """单个部门节点（字段名对照 v3.0.2 department 同步接口语义）。"""

    external_id: str
    name: str
    parent_external_id: Optional[str]
    sort: int


class TreeValidationError(ValueError):
    """树文件校验失败（结构非法 / 重复 external_id / 环）。退出码 2。"""


class ParentMissingError(TreeValidationError):
    """父节点缺失 —— 携带上游 19312 异常码语义。退出码 3。"""

    upstream_code = UPSTREAM_PARENT_MISSING_CODE


class SyncHTTPError(RuntimeError):
    """同步 HTTP 失败（4xx / 重试耗尽 / 网络错误）。退出码 4。"""


# ---------------------------------------------------------------------------
# 树文件解析
# ---------------------------------------------------------------------------
def load_tree(tree_path: Path) -> list[DeptNode]:
    """读取并解析树文件为节点列表（不排序，保持输入顺序）。"""
    try:
        raw_text = tree_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise TreeValidationError(f"树文件不可读: {tree_path} ({exc})") from exc
    try:
        data = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        raise TreeValidationError(f"树文件不是合法 JSON: {tree_path} ({exc})") from exc

    if isinstance(data, dict):
        departments = data.get("departments")
    else:
        departments = None
    if not isinstance(departments, list) or not departments:
        raise TreeValidationError(
            "树文件缺少非空 departments 数组（应为 {\"departments\": [...] } 结构）"
        )

    nodes: list[DeptNode] = []
    seen_ids: set[str] = set()
    for index, item in enumerate(departments):
        if not isinstance(item, dict):
            raise TreeValidationError(f"departments[{index}] 不是对象")
        external_id = item.get("external_id")
        name = item.get("name")
        if not isinstance(external_id, str) or not external_id.strip():
            raise TreeValidationError(f"departments[{index}] 缺少非空 external_id")
        if not isinstance(name, str) or not name.strip():
            raise TreeValidationError(f"departments[{index}] 缺少非空 name")
        if external_id in seen_ids:
            raise TreeValidationError(f"重复 external_id: {external_id}（departments[{index}]）")
        seen_ids.add(external_id)

        parent = item.get("parent_external_id")
        if parent is not None and (not isinstance(parent, str) or not parent.strip()):
            raise TreeValidationError(
                f"departments[{index}] parent_external_id 必须为字符串或 null"
            )
        sort_value = item.get("sort", item.get("sort_order", 0))
        if not isinstance(sort_value, int) or isinstance(sort_value, bool):
            raise TreeValidationError(f"departments[{index}] sort 必须为整数")
        nodes.append(
            DeptNode(
                external_id=external_id,
                name=name,
                parent_external_id=parent,
                sort=sort_value,
            )
        )
    return nodes


# ---------------------------------------------------------------------------
# 拓扑排序（Kahn 稳定排序：同层保持输入顺序，父节点先于子节点）
# ---------------------------------------------------------------------------
def topo_sort(nodes: Sequence[DeptNode]) -> list[DeptNode]:
    """拓扑排序；父节点缺失抛 ParentMissingError（19312 语义），成环抛 TreeValidationError。"""
    by_id = {node.external_id: node for node in nodes}
    # 入度统计 + 邻接表；同层顺序与输入顺序一致（保证确定性）
    indegree: dict[str, int] = {node.external_id: 0 for node in nodes}
    children_map: dict[str, list[str]] = {node.external_id: [] for node in nodes}
    for node in nodes:
        parent = node.parent_external_id
        if parent is None:
            continue
        if parent not in by_id:
            raise ParentMissingError(
                f"[{UPSTREAM_PARENT_MISSING_CODE}] parent_missing: 节点 "
                f"{node.external_id}({node.name}) 的父节点 {parent} 不存在；"
                f"对应上游 assert_parent_chain_exists 异常码 {UPSTREAM_PARENT_MISSING_CODE}"
                f"（服务端将拒绝父节点缺失的提交）"
            )
        if parent == node.external_id:
            raise TreeValidationError(f"节点 {node.external_id} 以自身为父节点（成环）")
        children_map[parent].append(node.external_id)
        indegree[node.external_id] += 1

    # 初始队列：入度 0 的根节点，按输入顺序
    ready = [node.external_id for node in nodes if indegree[node.external_id] == 0]
    ordered: list[DeptNode] = []
    while ready:
        current_id = ready.pop(0)
        ordered.append(by_id[current_id])
        for child_id in children_map[current_id]:
            indegree[child_id] -= 1
            if indegree[child_id] == 0:
                ready.append(child_id)

    if len(ordered) != len(nodes):
        stuck = [node.external_id for node in nodes if indegree[node.external_id] > 0]
        raise TreeValidationError(
            f"部门树存在环，无法拓扑排序，卡在节点: {', '.join(stuck)}"
        )
    return ordered


# ---------------------------------------------------------------------------
# 批次切分与请求体构造
# ---------------------------------------------------------------------------
def build_batches(ordered_nodes: Sequence[DeptNode], batch_size: int) -> list[list[DeptNode]]:
    """把有序节点切成批次；batch_size 必须 >= 1。"""
    if batch_size < 1:
        raise ValueError(f"batch_size 必须 >= 1，收到 {batch_size}")
    return [
        list(ordered_nodes[start : start + batch_size])
        for start in range(0, len(ordered_nodes), batch_size)
    ]


def build_payload(batch: Sequence[DeptNode], batch_index: int, batch_total: int) -> bytes:
    """构造单批次请求体字节流（确定性序列化，保证可复算签名）。"""
    payload = {
        "schema_version": SCHEMA_VERSION,
        "source": PAYLOAD_SOURCE,
        "batch_index": batch_index,
        "batch_total": batch_total,
        "departments": [
            {
                "external_id": node.external_id,
                "name": node.name,
                "parent_external_id": node.parent_external_id,
                "sort": node.sort,
            }
            for node in batch
        ],
    }
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def sign_body(body: bytes, secret: str) -> str:
    """X-Signature = HMAC-SHA256(请求体字节, 密钥) 的十六进制摘要。"""
    return hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()


# ---------------------------------------------------------------------------
# 同步执行（httpx；测试经 transport 注入 MockTransport）
# ---------------------------------------------------------------------------
def sync_tree(
    ordered_nodes: Sequence[DeptNode],
    *,
    base_url: str,
    secret: str,
    batch_size: int = DEFAULT_BATCH_SIZE,
    retries: int = DEFAULT_RETRIES,
    timeout: float = DEFAULT_TIMEOUT_SECONDS,
    transport: Optional[httpx.BaseTransport] = None,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
    """按拓扑序分批推送部门树；任一批次最终失败抛 SyncHTTPError（Fail-Closed 中止）。"""
    batches = build_batches(ordered_nodes, batch_size)
    endpoint = base_url.rstrip("/") + SYNC_PATH
    summary = {
        "endpoint": endpoint,
        "nodes": len(ordered_nodes),
        "batches": len(batches),
        "synced_nodes": 0,
    }
    with httpx.Client(timeout=timeout, transport=transport) as client:
        for batch_index, batch in enumerate(batches, start=1):
            body = build_payload(batch, batch_index, len(batches))
            headers = {
                "Content-Type": "application/json",
                SIGNATURE_HEADER: sign_body(body, secret),
            }
            attempt = 0
            while True:
                attempt += 1
                try:
                    response = client.post(endpoint, content=body, headers=headers)
                except httpx.TransportError as exc:
                    if attempt <= retries:
                        sleep(RETRY_BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)))
                        continue
                    raise SyncHTTPError(
                        f"批次 {batch_index}/{len(batches)} 网络错误，已重试 {retries} 次: {exc}"
                    ) from exc
                if 200 <= response.status_code < 300:
                    summary["synced_nodes"] += len(batch)
                    break
                # 5xx 可重试；4xx 属请求/签名问题，Fail-Closed 立即中止
                if response.status_code >= 500 and attempt <= retries:
                    sleep(RETRY_BACKOFF_BASE_SECONDS * (2 ** (attempt - 1)))
                    continue
                raise SyncHTTPError(
                    f"批次 {batch_index}/{len(batches)} 被服务端拒绝: "
                    f"HTTP {response.status_code}（attempt={attempt}）；"
                    f"响应体前 200 字符: {response.text[:200]!r}"
                )
    return summary


# ---------------------------------------------------------------------------
# dry-run 计划打印
# ---------------------------------------------------------------------------
def print_dry_run_plan(
    ordered_nodes: Sequence[DeptNode],
    *,
    batch_size: int,
    base_url: Optional[str],
) -> None:
    """打印同步计划（不发包、不打印密钥与签名值本身）。"""
    batches = build_batches(ordered_nodes, batch_size)
    endpoint = (base_url or "<未配置 base_url>").rstrip("/") + SYNC_PATH
    print("=" * 62)
    print("sync_departments dry-run —— 同步计划（不发送任何请求）")
    print("=" * 62)
    print(f"端点: POST {endpoint}")
    print(f"鉴权: 请求头 {SIGNATURE_HEADER} = HMAC-SHA256(请求体字节, ${SECRET_ENV_VAR})")
    print(f"节点数: {len(ordered_nodes)}；批次大小: {batch_size}；批次数: {len(batches)}")
    print("-" * 62)
    for batch_index, batch in enumerate(batches, start=1):
        print(f"批次 {batch_index}/{len(batches)}（{len(batch)} 节点，父先于子）:")
        for node in batch:
            parent = node.parent_external_id if node.parent_external_id else "<根>"
            print(f"  - {node.external_id}  {node.name}  (parent={parent}, sort={node.sort})")
    print("-" * 62)
    print("dry-run 完成：以上即实际推送顺序；未发送任何数据包。")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sync_departments",
        description="部门树同步脚本：拓扑排序 + HMAC-SHA256 签名推送至 BISHENG 部门同步端点",
    )
    parser.add_argument(
        "--tree-file",
        required=True,
        type=Path,
        help="部门树 JSON 文件路径（字段: external_id/name/parent_external_id/sort）",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help=f"BISHENG 后端地址（如 http://bisheng:7860）；缺省读环境变量 {BASE_URL_ENV_VAR}",
    )
    parser.add_argument(
        "--batch-size",
        type=int,
        default=DEFAULT_BATCH_SIZE,
        help=f"每批次节点数（默认 {DEFAULT_BATCH_SIZE}）",
    )
    parser.add_argument(
        "--retries",
        type=int,
        default=DEFAULT_RETRIES,
        help=f"5xx/网络错误的额外重试次数（默认 {DEFAULT_RETRIES}；4xx 不重试）",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT_SECONDS,
        help=f"单次请求超时秒数（默认 {DEFAULT_TIMEOUT_SECONDS}）",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="只打印同步计划，不发送任何数据包（仍会 Fail-Closed 校验密钥存在）",
    )
    return parser


def main(argv: Optional[Sequence[str]] = None, transport: Optional[httpx.BaseTransport] = None) -> int:
    """CLI 入口；返回进程退出码。transport 仅测试注入用。"""
    parser = build_parser()
    args = parser.parse_args(argv)

    # Fail-Closed：密钥仅从环境变量读取，缺失即报错退出（红线 7）
    secret = os.environ.get(SECRET_ENV_VAR)
    if not secret:
        print(
            f"FAIL-CLOSED: 环境变量 {SECRET_ENV_VAR} 未设置或为空；"
            f"同步密钥禁止硬编码/默认值，请先 export {SECRET_ENV_VAR}=<部署时注入的高熵随机串>",
            file=sys.stderr,
        )
        return EXIT_CONFIG_ERROR

    # Fail-Closed：非 dry-run 必须有 base_url
    base_url = args.base_url or os.environ.get(BASE_URL_ENV_VAR)
    if not args.dry_run and not base_url:
        print(
            f"FAIL-CLOSED: 未提供 BISHENG 后端地址（--base-url 或环境变量 {BASE_URL_ENV_VAR}）",
            file=sys.stderr,
        )
        return EXIT_CONFIG_ERROR

    try:
        nodes = load_tree(args.tree_file)
    except TreeValidationError as exc:
        print(f"树文件校验失败: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    try:
        ordered = topo_sort(nodes)
    except ParentMissingError as exc:
        print(f"父节点缺失: {exc}", file=sys.stderr)
        return EXIT_PARENT_MISSING
    except TreeValidationError as exc:
        print(f"拓扑排序失败: {exc}", file=sys.stderr)
        return EXIT_CONFIG_ERROR

    if args.dry_run:
        print_dry_run_plan(ordered, batch_size=args.batch_size, base_url=base_url)
        return EXIT_OK

    try:
        summary = sync_tree(
            ordered,
            base_url=base_url,
            secret=secret,
            batch_size=args.batch_size,
            retries=args.retries,
            timeout=args.timeout,
            transport=transport,
        )
    except SyncHTTPError as exc:
        print(f"同步失败: {exc}", file=sys.stderr)
        return EXIT_HTTP_FAILURE

    print(
        f"同步完成: 端点 {summary['endpoint']}；"
        f"{summary['synced_nodes']}/{summary['nodes']} 节点，{summary['batches']} 批次"
    )
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
