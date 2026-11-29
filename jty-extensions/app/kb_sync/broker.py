# -*- coding: utf-8 -*-
"""知识库 SSE 实时同步 —— 进程内增量事件 broker（Phase 1B · 分支 C · 跨分支契约 C7）。

职责（对应 00_plan.md §3 契约 C7）：
1. ``KbEventBroker.publish(event)``：把资产变更事件广播给全部订阅者；
2. ``KbEventBroker.subscribe()``：返回订阅迭代器，支持多订阅者；
3. ``KbEventBroker.snapshot()``：返回当前事件快照（按发布序），供新订阅者补齐。

关键语义（与派单硬要求逐条对应）：
- **慢消费者不阻塞发布者**：投递使用 ``put_nowait``，发布路径永不等待订阅者；
- **丢弃不静默**：队列满时按「丢弃最旧」策略腾位，并累计丢弃计数
  （``dropped_events`` 全局计数 + 每个订阅者独立计数），绝不无声吞事件；
- **订阅者退出即释放**：``close()`` / 上下文管理器 / GC 均可注销订阅，不泄漏队列；
- **事件 id 单调递增**：``publish`` 时为空 id 的事件分配 ``kb-<6 位序号>``。

线程安全：全部状态变更均在 ``threading.RLock`` 保护下进行；发布者与订阅者可在
不同线程并发使用（FastAPI 同步路由线程池场景）。

本模块不含任何密钥 / 内网地址 / 真实业务数据（红线 7）。
"""

from __future__ import annotations

import queue
import threading
from collections import deque
from collections.abc import Iterator

try:  # 包内相对导入（正常路径：``kb_sync.broker``）
    from .events import KbEvent
except ImportError:  # pragma: no cover - 仅支持平铺加载时的兜底
    from events import KbEvent  # type: ignore[no-redef]

#: 订阅者队列默认容量（有界，慢消费者由此触发丢弃策略）
DEFAULT_MAX_QUEUE_SIZE = 256
#: 事件快照默认保留条数（有界，补齐窗口有限）
DEFAULT_SNAPSHOT_LIMIT = 1000
#: 订阅者轮询间隔（秒）—— 仅用于感知 broker 关闭，不影响事件时延语义
_POLL_INTERVAL_SECONDS = 0.2


class _Sentinel:
    """订阅者队列的结束哨兵（类型化，避免与业务事件混淆）。"""

    __slots__ = ()


_SENTINEL = _Sentinel()


class KbSubscription(Iterator[KbEvent]):
    """单个订阅者的迭代器（由 :meth:`KbEventBroker.subscribe` 返回）。

    - 迭代语义：按发布顺序产出 :class:`KbEvent`；
    - 退出语义：``close()``（或 ``with`` 块结束 / 对象被回收）即注销订阅，
      broker 侧队列与计数一并释放，不留悬挂引用；
    - 丢弃可观测：本订阅者被丢弃的事件数见 :attr:`dropped_events`。
    """

    def __init__(self, broker: "KbEventBroker", sub_id: int, events: "queue.Queue[KbEvent]") -> None:
        self._broker = broker
        self._id = sub_id
        self._queue = events
        self._closed = False

    def __iter__(self) -> "KbSubscription":
        return self

    def __next__(self) -> KbEvent:
        if self._closed:
            raise StopIteration
        while True:
            try:
                item = self._queue.get(timeout=_POLL_INTERVAL_SECONDS)
            except queue.Empty:
                if self._broker.is_closed():
                    raise StopIteration
                continue
            if item is _SENTINEL:
                raise StopIteration
            return item

    @property
    def subscription_id(self) -> int:
        """订阅者序号（调试 / 计数用）。"""
        return self._id

    @property
    def dropped_events(self) -> int:
        """本订阅者被丢弃的事件数（队列满时按丢弃最旧策略腾位）。"""
        return self._broker.subscriber_drop_count(self._id)

    @property
    def closed(self) -> bool:
        """订阅是否已注销。"""
        return self._closed

    def close(self) -> None:
        """注销订阅并释放队列（幂等）。"""
        if self._closed:
            return
        self._closed = True
        self._broker._unsubscribe(self._id)

    def __enter__(self) -> "KbSubscription":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    def __del__(self) -> None:  # pragma: no cover - 解释器退出时的兜底
        try:
            self.close()
        except Exception:  # noqa: BLE001 - 析构期绝不抛出
            pass


class KbEventBroker:
    """进程内知识库事件 broker（契约 C7）。

    :param max_queue_size: 单订阅者队列容量（有界，默认 256）；
    :param snapshot_limit: 快照保留条数（有界，默认 1000）。
    """

    def __init__(
        self,
        max_queue_size: int = DEFAULT_MAX_QUEUE_SIZE,
        snapshot_limit: int = DEFAULT_SNAPSHOT_LIMIT,
    ) -> None:
        if not isinstance(max_queue_size, int) or max_queue_size < 1:
            raise ValueError(f"max_queue_size 必须为 >=1 的整数，实际：{max_queue_size!r}")
        if not isinstance(snapshot_limit, int) or snapshot_limit < 1:
            raise ValueError(f"snapshot_limit 必须为 >=1 的整数，实际：{snapshot_limit!r}")
        self._max_queue_size = max_queue_size
        self._snapshot_limit = snapshot_limit
        self._lock = threading.RLock()
        self._subscribers: dict[int, "queue.Queue[KbEvent]"] = {}
        self._drop_counts: dict[int, int] = {}
        self._snapshot: deque[KbEvent] = deque(maxlen=snapshot_limit)
        self._sequence = 0
        self._total_dropped = 0
        self._next_sub_id = 0
        self._closed = False

    # ------------------------------------------------------------------
    # 发布
    # ------------------------------------------------------------------
    def publish(self, event: KbEvent) -> KbEvent:
        """发布一条事件并广播给全部订阅者。

        :param event: 待发布事件（``event.id`` 为空时由本方法分配单调递增 id）；
        :return: 实际入库（已带 id）的事件对象。

        语义：
        - 投递使用 ``put_nowait``，**永不阻塞发布者**（慢消费者不影响主链路）；
        - 订阅者队列已满时，丢弃其**最旧**一条后重投，并累计丢弃计数
          （可观测，绝不静默丢事件）；
        - 事件同时进入有界快照，供新订阅者补齐。
        """
        if not isinstance(event, KbEvent):
            raise TypeError(f"event 必须为 KbEvent，实际类型：{type(event).__name__}")
        with self._lock:
            if self._closed:
                raise RuntimeError("broker 已关闭，拒绝发布事件")
            self._sequence += 1
            stored = event if event.id else event.with_id(self._format_id(self._sequence))
            self._snapshot.append(stored)
            for sub_id, events in list(self._subscribers.items()):
                try:
                    events.put_nowait(stored)
                except queue.Full:
                    self._drop_oldest(events)
                    try:
                        events.put_nowait(stored)
                    except queue.Full:  # pragma: no cover - 理论上不可能（腾位后必有空位）
                        self._count_drop(sub_id)
                        continue
                    self._count_drop(sub_id)
        return stored

    # ------------------------------------------------------------------
    # 订阅
    # ------------------------------------------------------------------
    def subscribe(self, replay: bool = False) -> KbSubscription:
        """订阅事件流，返回订阅迭代器。

        :param replay: 为 ``True`` 时先补发当前快照（按发布序），再接增量事件；
            为 ``False``（默认）时只接收订阅之后发布的新事件。

        说明：
        - 支持多订阅者，各订阅者队列互相独立；
        - 慢消费者不会阻塞发布者（队列有界 + 丢弃最旧策略 + 丢弃计数）。
        """
        with self._lock:
            if self._closed:
                raise RuntimeError("broker 已关闭，拒绝订阅")
            self._next_sub_id += 1
            sub_id = self._next_sub_id
            events: "queue.Queue[KbEvent]" = queue.Queue(maxsize=self._max_queue_size)
            self._subscribers[sub_id] = events
            self._drop_counts.setdefault(sub_id, 0)
        subscription = KbSubscription(self, sub_id, events)
        if replay:
            for backlog_event in self.snapshot():
                try:
                    events.put_nowait(backlog_event)
                except queue.Full:
                    self._drop_oldest(events)
                    try:
                        events.put_nowait(backlog_event)
                    except queue.Full:  # pragma: no cover
                        self._count_drop(sub_id)
                    self._count_drop(sub_id)
        return subscription

    # ------------------------------------------------------------------
    # 快照
    # ------------------------------------------------------------------
    def snapshot(self) -> list[KbEvent]:
        """返回当前事件快照（按发布序，即 id 单调序）。"""
        with self._lock:
            return list(self._snapshot)

    # ------------------------------------------------------------------
    # 观测
    # ------------------------------------------------------------------
    @property
    def subscriber_count(self) -> int:
        """当前活跃订阅者数量。"""
        with self._lock:
            return len(self._subscribers)

    @property
    def dropped_events(self) -> int:
        """全局累计丢弃事件数（队列满时按丢弃最旧策略丢弃，计数可观测）。"""
        with self._lock:
            return self._total_dropped

    @property
    def max_queue_size(self) -> int:
        """单订阅者队列容量。"""
        return self._max_queue_size

    @property
    def snapshot_limit(self) -> int:
        """快照保留条数上限。"""
        return self._snapshot_limit

    def subscriber_drop_count(self, sub_id: int) -> int:
        """指定订阅者的累计丢弃数。"""
        with self._lock:
            return self._drop_counts.get(sub_id, 0)

    def is_closed(self) -> bool:
        """broker 是否已关闭。"""
        with self._lock:
            return self._closed

    # ------------------------------------------------------------------
    # 关闭与内部工具
    # ------------------------------------------------------------------
    def close(self) -> None:
        """关闭 broker：唤醒全部订阅者并释放资源（幂等）。"""
        with self._lock:
            if self._closed:
                return
            self._closed = True
            subscribers = list(self._subscribers.values())
            self._subscribers.clear()
            self._drop_counts.clear()
        for events in subscribers:
            try:
                events.put_nowait(_SENTINEL)
            except queue.Full:  # pragma: no cover - 队列已满时放弃投递，订阅者靠轮询感知
                pass

    def _unsubscribe(self, sub_id: int) -> None:
        """注销订阅者并清空其队列（供 :class:`KbSubscription` 调用）。"""
        with self._lock:
            events = self._subscribers.pop(sub_id, None)
            self._drop_counts.pop(sub_id, None)
        if events is None:
            return
        while True:
            try:
                events.get_nowait()
            except queue.Empty:
                break

    def _drop_oldest(self, events: "queue.Queue[KbEvent]") -> None:
        """队列满时丢弃最旧一条（腾位策略）。"""
        try:
            events.get_nowait()
        except queue.Empty:  # pragma: no cover - 竞态下的兜底
            pass

    def _count_drop(self, sub_id: int) -> None:
        """累计丢弃计数（全局 + 按订阅者）。"""
        with self._lock:
            self._total_dropped += 1
            self._drop_counts[sub_id] = self._drop_counts.get(sub_id, 0) + 1

    @staticmethod
    def _format_id(sequence: int) -> str:
        """把序号格式化为单调递增的事件 id（``kb-000001``）。"""
        return f"kb-{sequence:06d}"

    # ------------------------------------------------------------------
    # 上下文管理器
    # ------------------------------------------------------------------
    def __enter__(self) -> "KbEventBroker":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()
