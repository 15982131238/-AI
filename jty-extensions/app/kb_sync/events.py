# -*- coding: utf-8 -*-
"""知识库 SSE 实时同步 —— 事件契约（Phase 1B · 分支 C · 跨分支契约 C6）。

职责（对应批次 20261129-1230-phase1b 的 00_plan.md §3 契约 C6）：
1. 定义知识库资产变更事件 ``KbEvent``（事件名 / 载荷 / 事件 id 三元组）；
2. 定义标准 SSE 帧序列化 ``to_sse_frame``，供分支 D 的 SSE 路由直接吐帧。

契约要点（逐字对齐，供其它分支与前端依赖）：
- ``event`` ∈ {``kb.asset.added``, ``kb.asset.updated``, ``kb.asset.removed``}；
- ``data`` 为 dict，**必含** ``asset_id`` / ``asset_type`` / ``title`` / ``updated_at``；
- ``updated_at`` 一律经 :func:`normalize_updated_at` 归一化（M-8 时间口径）：
  naive ISO 视为东八区补 ``+08:00``；已带偏移逐字保留；非 ISO 抛 ``ValueError``；
- ``id`` 为 str（单调递增或稳定 id；空串表示由 broker 在 publish 时分配）。

设计取向（与 Phase 1A 同风格）：
- **Fail-Closed**：事件名不在白名单内、载荷缺必填字段，一律在构造期抛 ``ValueError``，
  绝不放行半成品事件污染前端目录视图；
- **纯函数**：``to_sse_frame`` 不修改入参，纯序列化；
- 本模块不含任何密钥 / 内网地址 / 真实业务数据（红线 7）。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta, timezone
from typing import Any

#: 知识库资产新增事件名（契约字面量，前端按此订阅）
KB_EVENT_ADDED = "kb.asset.added"
#: 知识库资产更新事件名（契约字面量）
KB_EVENT_UPDATED = "kb.asset.updated"
#: 知识库资产移除事件名（契约字面量）
KB_EVENT_REMOVED = "kb.asset.removed"

#: 合法事件名全集（顺序即前端展示建议顺序）
KB_EVENT_TYPES: tuple[str, ...] = (
    KB_EVENT_ADDED,
    KB_EVENT_UPDATED,
    KB_EVENT_REMOVED,
)

#: ``data`` 必填字段（契约字面量，缺一即拒绝）
REQUIRED_DATA_FIELDS: tuple[str, ...] = (
    "asset_id",
    "asset_type",
    "title",
    "updated_at",
)

#: SSE 帧字段分隔符
SSE_FIELD_SEPARATOR = "\n"
#: SSE 帧结束分隔符（空行，浏览器 EventSource 依此切帧）
SSE_FRAME_SEPARATOR = "\n\n"

#: M-8 时间口径默认时区：东八区（naive ISO 一律视为东八区本地时间）
DEFAULT_TZ_OFFSET = timezone(timedelta(hours=8))


def normalize_updated_at(value: str) -> str:
    """把 ``updated_at`` 归一化为带时区偏移的 ISO8601 字符串（契约 M-8）。

    规则（Fail-Closed，跨分支契约 K6 / M-8 逐字语义）：

    - naive ISO（无时区）→ 视为东八区，补 ``+08:00`` 偏移；
    - 已带偏移 → **逐字保留原字符串**（原偏移不动，帧内容零漂移，
      既有断言逐字比对不受影响）；
    - 非 ISO 可解析格式 → 抛 ``ValueError``，绝不放行半成品时间污染前端。

    :param value: 事件载荷中的 ``updated_at`` 字符串；
    :return: 归一化后的字符串（恒带时区偏移）；
    :raises TypeError: 入参不是 ``str``（类型契约）；
    :raises ValueError: 入参不是可解析的 ISO8601 格式。
    """
    if not isinstance(value, str):
        raise TypeError(
            f"updated_at 必须为 str，实际类型：{type(value).__name__}"
        )
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError as exc:
        raise ValueError(f"updated_at 非 ISO8601 可解析格式：{value!r}") from exc
    if parsed.tzinfo is None:
        # naive → 视为东八区本地时间，补 +08:00 偏移
        return parsed.replace(tzinfo=DEFAULT_TZ_OFFSET).isoformat()
    # 已带偏移 → 逐字保留原串（不重排格式，保证既有契约断言与 SSE 帧内容零漂移）
    return value


@dataclass(frozen=True)
class KbEvent:
    """一条知识库资产变更事件（契约 C6）。

    :param event: 事件名，取值必须属于 :data:`KB_EVENT_TYPES`；
    :param data: 事件载荷，必须含 :data:`REQUIRED_DATA_FIELDS` 全部字段；
    :param id: 事件 id；空串表示由 ``KbEventBroker.publish`` 分配单调递增 id。
    """

    event: str
    data: dict[str, Any] = field(default_factory=dict)
    id: str = ""

    def __post_init__(self) -> None:
        """构造期校验（Fail-Closed）。"""
        if not isinstance(self.event, str) or self.event not in KB_EVENT_TYPES:
            raise ValueError(
                f"非法事件名：{self.event!r}，允许值：{list(KB_EVENT_TYPES)}"
            )
        if not isinstance(self.data, dict):
            raise ValueError(f"data 必须为 dict，实际类型：{type(self.data).__name__}")
        missing = [name for name in REQUIRED_DATA_FIELDS if name not in self.data]
        if missing:
            raise ValueError(f"data 缺少必填字段：{missing}")
        if not isinstance(self.id, str):
            raise ValueError(f"id 必须为 str，实际类型：{type(self.id).__name__}")
        # M-8 时间口径：``updated_at`` 一律经归一化（naive 补 +08:00 / 带偏移保留 /
        # 非 ISO 抛 ValueError）；归一化结果写回 data，保证 SSE 帧内恒带时区偏移。
        # 缺字段校验在上、归一化在下 → 既有必填字段校验语义完全不变。
        normalized_updated_at = normalize_updated_at(self.data["updated_at"])
        if normalized_updated_at != self.data["updated_at"]:
            # frozen dataclass 标准写法：经 object.__setattr__ 替换整个 data 副本
            object.__setattr__(
                self, "data", {**self.data, "updated_at": normalized_updated_at}
            )

    def with_id(self, event_id: str) -> "KbEvent":
        """返回替换了 ``id`` 的新事件（frozen dataclass 安全派生）。"""
        if not isinstance(event_id, str) or not event_id:
            raise ValueError("event_id 必须为非空 str")
        return replace(self, id=event_id)

    def to_dict(self) -> dict[str, Any]:
        """序列化为可 JSON 化的普通 dict（``event`` / ``data`` / ``id`` 三键）。"""
        return {"event": self.event, "data": dict(self.data), "id": self.id}


def to_sse_frame(event: KbEvent) -> str:
    """把 :class:`KbEvent` 序列化为标准 SSE 帧。

    输出形如::

        event: kb.asset.added
        data: {"asset_id":"a-1","asset_type":"document","title":"t","updated_at":"2026-11-29T12:00:00+08:00"}
        id: kb-000001

    （末尾以空行结束，即 ``\\n\\n``，浏览器 EventSource 依此切帧。）

    约束：
    - ``data`` 行内容可被 ``json.loads`` 直接解析（单行、无裸换行）；
    - 纯函数，不修改入参；
    - ``id`` 为空串时省略 ``id:`` 行（由 broker 分配后即恒非空）。
    """
    if not isinstance(event, KbEvent):
        raise TypeError(f"event 必须为 KbEvent，实际类型：{type(event).__name__}")
    payload = json.dumps(event.data, ensure_ascii=False, separators=(",", ":"))
    lines = [f"event: {event.event}", f"data: {payload}"]
    if event.id:
        lines.append(f"id: {event.id}")
    return SSE_FIELD_SEPARATOR.join(lines) + SSE_FRAME_SEPARATOR


def parse_sse_frame(frame: str) -> dict[str, str]:
    """解析一个 SSE 帧为 ``{"event": ..., "data": ..., "id": ...}``。

    供消费方（分支 D 的路由测试 / 前端联调脚本）自检使用；
    ``data`` 的字符串值原样返回（是否 JSON 由调用方决定）。
    """
    if not isinstance(frame, str):
        raise TypeError(f"frame 必须为 str，实际类型：{type(frame).__name__}")
    parsed: dict[str, str] = {}
    for raw_line in frame.replace("\r\n", "\n").split(SSE_FIELD_SEPARATOR):
        if not raw_line or raw_line.startswith(":"):
            continue
        name, sep, value = raw_line.partition(":")
        if not sep:
            continue
        parsed[name.strip()] = value[1:] if value.startswith(" ") else value
    return parsed
