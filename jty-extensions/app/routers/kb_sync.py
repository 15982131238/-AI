# -*- coding: utf-8 -*-
"""routers.kb_sync —— 知识库 SSE 实时同步路由（Phase 1B · 分支 D · 契约 C8）。

薄挂载层：只把分支 C 已闭环的**事件契约**（``KbEvent`` / ``to_sse_frame``）
与**进程内 broker**（``KbEventBroker``）暴露为 HTTP 端点，本层不含任何业务逻辑。

端点（prefix 恰为 ``/api/v1/kb/sse``）：

- ``GET /api/v1/kb/sse/events``
  SSE 订阅端点：按 SSE 帧规范推送 ``kb.asset.added`` / ``kb.asset.updated`` /
  ``kb.asset.removed`` 三类事件；支持 ``Last-Event-ID`` 断线续传（按事件 id 幂等去重）。
- ``GET /api/v1/kb/sse/healthz``
  存活探针：只回显非敏感字段（事件类型 / 订阅者数 / 快照条数），**绝不**回显密钥或上游地址。

跨分支契约：
- C6：``kb_sync.events.KbEvent`` / ``to_sse_frame``（事件名、必填字段、帧格式）；
- C7：``kb_sync.broker.KbEventBroker``（``publish`` / ``subscribe`` / ``snapshot``）。

**关于增量读取口径（重要，登记为对齐项）**：
分支 C 的 ``KbSubscription.__next__`` 是**不可中断的阻塞读**（队列空时以 0.2s
轮询直到 broker 关闭），没有"带超时的取事件"接口。若直接用它做 SSE 长连接，
客户端断开后读取线程无法被回收（订阅者 ``close()`` 不会唤醒已阻塞的 ``__next__``），
属线程泄漏形态。因此本层的增量读取走 ``KbEventBroker.snapshot()``（公开、线程安全、
有界快照）做**按事件 id 的增量差分**；``to_sse_frame`` 负责帧序列化。
``subscribe()`` 仍由分支 C 提供并在单测中直接验证，本层不依赖其阻塞语义
（总控裁决 J3：不依赖 ``throw`` / ``send``）。

红线对应：
- 红线 5（知识库 SSE 实时同步 + 红框溯源）：事件契约与帧格式由分支 C 保证，本层只转发；
- 红线 7（仓库安全）：本层不含密钥 / 内网地址 / 真实业务数据。
"""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse

try:  # 包内运行（uvicorn app.main:app）
    from ..kb_sync.broker import KbEventBroker
    from ..kb_sync.events import KB_EVENT_TYPES, KbEvent, to_sse_frame
except ImportError:  # 平铺运行（sys.path.insert(0, 'jty-extensions/app')）
    from kb_sync.broker import KbEventBroker
    from kb_sync.events import KB_EVENT_TYPES, KbEvent, to_sse_frame

#: 本路由前缀（契约 C8：必须恰为 /api/v1/kb/sse）
ROUTER_PREFIX = "/api/v1/kb/sse"

router = APIRouter(prefix=ROUTER_PREFIX, tags=["kb-sse"])

#: SSE 媒体类型
SSE_MEDIA_TYPE = "text/event-stream"

#: 增量轮询间隔（秒）——与分支 C 的订阅者轮询节奏对齐
DEFAULT_POLL_INTERVAL_SECONDS = 0.2

#: 单条连接默认存活时长（秒）与上限（秒）
DEFAULT_STREAM_TIMEOUT_SECONDS = 30.0
MAX_STREAM_TIMEOUT_SECONDS = 300.0

#: 已见事件 id 的记忆上限（防止长连接内存无限增长）
MAX_SEEN_IDS = 4096

#: 进程内 broker 单例（跨分支契约 C7 的 ``KbEventBroker``）
_BROKER = KbEventBroker()


def get_broker() -> KbEventBroker:
    """返回进程内事件 broker 单例。

    暴露为函数而非裸常量，便于单测替换替身、并让应用侧统一从这里取 broker。
    """
    return _BROKER


def _seen_bounded(seen: list[str], event_id: str) -> None:
    """记录事件 id 并按上限裁剪（长连接内存有界）。"""
    seen.append(event_id)
    if len(seen) > MAX_SEEN_IDS:
        del seen[: len(seen) - MAX_SEEN_IDS]


def iter_sse_frames(
    broker: KbEventBroker,
    *,
    last_event_id: str | None = None,
    max_events: int = 0,
    timeout_seconds: float = DEFAULT_STREAM_TIMEOUT_SECONDS,
    poll_interval: float = DEFAULT_POLL_INTERVAL_SECONDS,
) -> Iterator[str]:
    """产出 SSE 帧字符串（纯生成器，便于单测直接驱动）。

    :param broker: 事件 broker（分支 C 的 ``KbEventBroker``）；
    :param last_event_id: 断线续传锚点（``Last-Event-ID`` 头）；该 id 本身不再重发；
    :param max_events: 最多推送多少条事件（``0`` 表示不限）；
    :param timeout_seconds: 连接最长存活时长；
    :param poll_interval: 增量轮询间隔（秒）。
    """
    timeout = min(max(float(timeout_seconds), 0.0), MAX_STREAM_TIMEOUT_SECONDS)
    deadline = time.monotonic() + timeout
    seen: list[str] = []
    if last_event_id:
        _seen_bounded(seen, last_event_id)
    emitted = 0
    while True:
        for event in broker.snapshot():
            if event.id in seen:
                continue
            _seen_bounded(seen, event.id)
            yield to_sse_frame(event)
            emitted += 1
            if max_events and emitted >= max_events:
                return
        if time.monotonic() >= deadline:
            return
        time.sleep(poll_interval)


def _parse_query_int(request: Request, name: str, default: int) -> int:
    """解析整型查询参数（非法值一律 400 Fail-Closed）。"""
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return default
    try:
        return int(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"查询参数 {name} 必须是整数") from exc


def _parse_query_float(request: Request, name: str, default: float) -> float:
    """解析浮点型查询参数（非法值一律 400 Fail-Closed）。"""
    raw = request.query_params.get(name)
    if raw is None or raw == "":
        return default
    try:
        return float(raw)
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=400, detail=f"查询参数 {name} 必须是数值") from exc


@router.get("/events")
async def stream_kb_events(request: Request) -> StreamingResponse:
    """SSE 订阅端点（消费分支 C 的 ``KbEventBroker`` 与 ``to_sse_frame``）。

    :param request: 入参 ``Last-Event-ID`` 头（可选，断线续传锚点）；
    :return: ``text/event-stream`` 流式响应。
    """
    last_event_id = request.headers.get("last-event-id")
    max_events = _parse_query_int(request, "max_events", 0)
    timeout_seconds = _parse_query_float(
        request, "timeout", DEFAULT_STREAM_TIMEOUT_SECONDS
    )
    poll_interval = _parse_query_float(
        request, "poll_interval", DEFAULT_POLL_INTERVAL_SECONDS
    )
    broker = get_broker()
    return StreamingResponse(
        iter_sse_frames(
            broker,
            last_event_id=last_event_id,
            max_events=max_events,
            timeout_seconds=timeout_seconds,
            poll_interval=poll_interval,
        ),
        media_type=SSE_MEDIA_TYPE,
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.get("/healthz")
async def kb_sse_healthz() -> dict[str, Any]:
    """存活探针：只回显非敏感字段，绝不回显密钥 / 上游地址。"""
    broker = get_broker()
    return {
        "status": "ok",
        "service": "kb-sse",
        "event_types": list(KB_EVENT_TYPES),
        "subscriber_count": broker.subscriber_count,
        "snapshot_size": len(broker.snapshot()),
    }
