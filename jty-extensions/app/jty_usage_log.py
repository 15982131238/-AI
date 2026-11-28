# -*- coding: utf-8 -*-
"""LLM Token 用量落账（Phase 1A · 红线 8）。

职责（对应批次 20261128-2322-phase1a 跨分支接口契约）：
1. ``UsageLogSink`` 协议：统一用量落账接口；MySQL 实装（asyncmy/SQLAlchemy）留 Phase 1C；
2. ``InMemorySink``：内存实现，供单测断言与本地验证；
3. ``AsyncUsageLogger``：异步封装——路由层经 FastAPI BackgroundTasks 落账（响应返回后执行），
   非 FastAPI 场景可用 ``record()`` 协程（asyncio.to_thread），均不阻塞响应主链路。

``client_type`` 取值固定为 ``web | desktop_chat | desktop_work | smart_query``（宪法红线 8 /
实施方案规格，与 ``deploy/sql/01_jty_llm_usage_log.sql`` 的列注释保持一致）。
"""

from __future__ import annotations

import asyncio
import threading
from dataclasses import dataclass
from typing import Protocol

from fastapi import BackgroundTasks

#: 用量来源端类型的合法取值（审计口径必须干净，非法值直接拒绝）
VALID_CLIENT_TYPES: frozenset[str] = frozenset(
    {"web", "desktop_chat", "desktop_work", "smart_query"}
)


def validate_client_type(value: str) -> str:
    """校验 client_type 合法性；非法值抛 ``ValueError``（保证审计口径干净）。"""
    if value not in VALID_CLIENT_TYPES:
        raise ValueError(f"非法 client_type：{value!r}，允许值：{sorted(VALID_CLIENT_TYPES)}")
    return value


@dataclass(frozen=True)
class UsageRecord:
    """一条 Token 用量流水（对应表 ``jty_llm_usage_log``；不含自增 id 与 created_at）。

    ``created_at`` 由数据库落账时生成；Python 侧不携带，避免时钟漂移口径不一致。
    """

    user_id: str
    dept_id: str
    client_type: str
    model_name: str
    prompt_tokens: int
    completion_tokens: int
    latency_ms: int
    status_code: int


class UsageLogSink(Protocol):
    """用量落账协议（结构化子类型；Phase 1C 提供 MySQL Sink 的同签名实现）。"""

    def record(
        self,
        user_id: str,
        dept_id: str,
        client_type: str,
        model_name: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: int,
        status_code: int,
    ) -> None:
        """落一条用量流水；实现方必须自行保证线程/协程安全。"""
        ...


class InMemorySink:
    """内存用量 Sink：单测断言与本地验证用（Phase 1C 由 MySQL Sink 按同一协议替换）。

    - ``record`` 与 ``UsageLogSink`` 协议签名完全一致；
    - 内部带锁，可被 BackgroundTasks 的线程池工作线程并发调用；
    - ``client_type`` 非法直接抛错（防止脏数据污染审计口径）。
    """

    def __init__(self) -> None:
        self._records: list[UsageRecord] = []
        self._lock = threading.Lock()

    def record(
        self,
        user_id: str,
        dept_id: str,
        client_type: str,
        model_name: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: int,
        status_code: int,
    ) -> None:
        """落一条用量流水（完整字段校验后写入内存列表）。"""
        record = UsageRecord(
            user_id=user_id,
            dept_id=dept_id,
            client_type=validate_client_type(client_type),
            model_name=model_name,
            prompt_tokens=int(prompt_tokens),
            completion_tokens=int(completion_tokens),
            latency_ms=int(latency_ms),
            status_code=int(status_code),
        )
        with self._lock:
            self._records.append(record)

    @property
    def records(self) -> tuple[UsageRecord, ...]:
        """已落账记录的只读快照（测试断言用）。"""
        with self._lock:
            return tuple(self._records)


class AsyncUsageLogger:
    """用量记录异步封装：同步 Sink 的调用让出事件循环 / 延后到响应之后执行。

    两种用法（契约允许任一）：
    - FastAPI 路由层：``submit_background(background_tasks, ...)`` —— 响应返回后由
      BackgroundTasks 在线程池执行同步 ``record``，不阻塞响应主链路；
    - 非 FastAPI 协程场景：``await record(...)`` —— ``asyncio.to_thread`` 执行同步 ``record``。
    """

    def __init__(self, sink: UsageLogSink) -> None:
        self._sink = sink

    async def record(
        self,
        *,
        user_id: str,
        dept_id: str,
        client_type: str,
        model_name: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: int,
        status_code: int,
    ) -> None:
        """在线程池中执行同步 record（asyncio.to_thread，不阻塞事件循环）。"""
        await asyncio.to_thread(
            self._sink.record,
            user_id,
            dept_id,
            client_type,
            model_name,
            prompt_tokens,
            completion_tokens,
            latency_ms,
            status_code,
        )

    def submit_background(
        self,
        background_tasks: BackgroundTasks,
        *,
        user_id: str,
        dept_id: str,
        client_type: str,
        model_name: str,
        prompt_tokens: int,
        completion_tokens: int,
        latency_ms: int,
        status_code: int,
    ) -> None:
        """注册 BackgroundTasks 任务：响应返回后再落账（路由层标准用法）。"""
        background_tasks.add_task(
            self._sink.record,
            user_id,
            dept_id,
            client_type,
            model_name,
            prompt_tokens,
            completion_tokens,
            latency_ms,
            status_code,
        )
