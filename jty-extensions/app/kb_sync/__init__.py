# -*- coding: utf-8 -*-
"""知识库 SSE 实时同步 —— 事件契约与进程内增量 broker（Phase 1B · 分支 C）。

对外导出（跨分支契约 C6 / C7 的唯一入口）：

- ``KbEvent``：事件数据结构（``event`` / ``data`` / ``id``）；
- ``to_sse_frame``：标准 SSE 帧序列化；
- ``KbEventBroker``：进程内发布 / 订阅 / 快照 broker。

用法（分支 D 挂载 SSE 路由时按此消费）::

    from kb_sync import KbEvent, KbEventBroker, to_sse_frame

    broker = KbEventBroker()
    subscription = broker.subscribe()
    broker.publish(KbEvent(event="kb.asset.added", data={...}, id=""))
    frame = to_sse_frame(next(subscription))

本包不含任何密钥 / 内网地址 / 真实业务数据（红线 7）。
"""

from .broker import KbEventBroker
from .events import KbEvent, to_sse_frame

__all__ = ["KbEvent", "to_sse_frame", "KbEventBroker"]
