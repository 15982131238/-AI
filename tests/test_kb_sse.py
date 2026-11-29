# -*- coding: utf-8 -*-
"""test_kb_sse.py —— 知识库 SSE 事件契约与增量 broker 单元测试（Phase 1B · 分支 C）。

覆盖范围（对应批次 20261129-1230-phase1b 的 00_plan.md §3 契约 C6 / C7）：
  * C6 事件契约：事件名白名单、data 必填字段、id 语义；
  * SSE 帧序列化：标准帧格式、``data`` 可被 ``json.loads`` 解析、Unicode 往返；
  * C7 broker：publish / subscribe / snapshot 三方法语义、多订阅者、
    慢消费者不阻塞发布者、丢弃计数可观测、订阅退出即释放资源。

硬约束（派单测试纪律 + 红线 7）：
  * 被测模块以 ``importlib.util.spec_from_file_location`` 加载为**唯一包名**
    （``jty_kb_sse_under_test_pkg``），绝不向 pytest 进程注入 ``main`` / ``json`` /
    ``yaml`` / ``time`` 等通用顶层名，避免全仓收集时跨文件顶层名碰撞；
  * 本文件不含任何密钥 / 内网地址 / 真实业务数据，全部为合成数据。
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import sys
import threading
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# 被测包加载（唯一包名，杜绝通用顶层名注入）
# ---------------------------------------------------------------------------
_PKG_NAME = "jty_kb_sse_under_test_pkg"
_PKG_DIR = (Path(__file__).resolve().parents[1] / "jty-extensions" / "app" / "kb_sync").resolve()


def _load_under_test_package():
    """以唯一包名加载 ``kb_sync`` 包（含 __init__ 的再导出）。"""
    if _PKG_NAME in sys.modules:
        return sys.modules[_PKG_NAME]
    spec = importlib.util.spec_from_file_location(
        _PKG_NAME,
        _PKG_DIR / "__init__.py",
        submodule_search_locations=[str(_PKG_DIR)],
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_PKG_NAME] = module
    spec.loader.exec_module(module)
    return module


_pkg = _load_under_test_package()
_events_mod = importlib.import_module(f"{_PKG_NAME}.events")
_broker_mod = importlib.import_module(f"{_PKG_NAME}.broker")

KbEvent = _pkg.KbEvent
to_sse_frame = _pkg.to_sse_frame
KbEventBroker = _pkg.KbEventBroker
KB_EVENT_TYPES = _events_mod.KB_EVENT_TYPES
REQUIRED_DATA_FIELDS = _events_mod.REQUIRED_DATA_FIELDS
parse_sse_frame = _events_mod.parse_sse_frame

# ---------------------------------------------------------------------------
# 合成数据（全部 Synthetic；无真实业务内容）
# ---------------------------------------------------------------------------
_SYNTHETIC_ASSET_TYPES = ("document", "folder", "note")


def _make_data(index: int) -> dict:
    """构造合成事件载荷（必填四字段齐备）。"""
    return {
        "asset_id": f"asset-synthetic-{index:03d}",
        "asset_type": _SYNTHETIC_ASSET_TYPES[index % len(_SYNTHETIC_ASSET_TYPES)],
        "title": f"合成文档 {index:03d}",
        "updated_at": f"2026-11-29T12:00:{index % 60:02d}+08:00",
    }


def _make_event(index: int, event_name: str = "kb.asset.added", event_id: str = "") -> KbEvent:
    """构造合成事件。"""
    return KbEvent(event=event_name, data=_make_data(index), id=event_id)


# ---------------------------------------------------------------------------
# 一、C6 事件契约
# ---------------------------------------------------------------------------
def test_event_type_constants_match_contract() -> None:
    """契约 C6：事件名白名单逐字一致（前端按此订阅）。"""
    assert set(KB_EVENT_TYPES) == {"kb.asset.added", "kb.asset.updated", "kb.asset.removed"}
    assert len(KB_EVENT_TYPES) == 3


def test_required_data_fields_match_contract() -> None:
    """契约 C6：data 必含 asset_id / asset_type / title / updated_at。"""
    assert REQUIRED_DATA_FIELDS == ("asset_id", "asset_type", "title", "updated_at")


def test_kb_event_accepts_valid_payload() -> None:
    """合法事件可构造，字段原样保留。"""
    event = _make_event(1)
    assert event.event == "kb.asset.added"
    assert event.data["asset_id"] == "asset-synthetic-001"
    assert event.data["asset_type"] == "folder"
    assert event.data["title"] == "合成文档 001"
    assert event.data["updated_at"] == "2026-11-29T12:00:01+08:00"


@pytest.mark.parametrize("event_name", sorted(KB_EVENT_TYPES))
def test_kb_event_accepts_all_three_event_names(event_name: str) -> None:
    """三种事件名均合法。"""
    assert _make_event(2, event_name=event_name).event == event_name


def test_kb_event_rejects_unknown_event_name() -> None:
    """Fail-Closed：白名单外事件名直接拒绝。"""
    with pytest.raises(ValueError, match="非法事件名"):
        KbEvent(event="kb.asset.deleted", data=_make_data(3), id="kb-000001")


@pytest.mark.parametrize("missing_field", REQUIRED_DATA_FIELDS)
def test_kb_event_requires_all_data_fields(missing_field: str) -> None:
    """Fail-Closed：data 缺任一必填字段即拒绝（缺字段名单可见）。"""
    data = _make_data(4)
    data.pop(missing_field)
    with pytest.raises(ValueError, match=missing_field):
        KbEvent(event="kb.asset.updated", data=data, id="kb-000002")


def test_kb_event_rejects_non_dict_data() -> None:
    """data 必须是 dict。"""
    with pytest.raises(ValueError, match="data 必须为 dict"):
        KbEvent(event="kb.asset.added", data=["not-a-dict"], id="kb-000003")


def test_kb_event_default_id_is_empty_string() -> None:
    """id 缺省为空串（由 broker 在 publish 时分配单调递增 id）。"""
    assert KbEvent(event="kb.asset.added", data=_make_data(5)).id == ""


def test_kb_event_is_immutable_and_with_id_derives_new_instance() -> None:
    """frozen dataclass：``with_id`` 返回新实例，原对象不变。"""
    event = _make_event(6)
    derived = event.with_id("kb-000042")
    assert derived.id == "kb-000042"
    assert event.id == ""
    assert derived.data == event.data
    with pytest.raises(Exception):
        event.id = "kb-000099"  # type: ignore[misc]


def test_kb_event_with_id_rejects_empty() -> None:
    """``with_id`` 拒绝空 id。"""
    with pytest.raises(ValueError, match="event_id"):
        _make_event(7).with_id("")


def test_kb_event_to_dict_shape() -> None:
    """``to_dict`` 输出 event / data / id 三键。"""
    payload = _make_event(8, event_id="kb-000008").to_dict()
    assert set(payload) == {"event", "data", "id"}
    assert payload["id"] == "kb-000008"


# ---------------------------------------------------------------------------
# 二、SSE 帧序列化
# ---------------------------------------------------------------------------
def test_to_sse_frame_contains_contract_fields() -> None:
    """标准 SSE 帧：event / data / id 三行 + 空行结束。"""
    frame = to_sse_frame(_make_event(9, event_id="kb-000009"))
    lines = frame.split("\n")
    assert lines[0] == "event: kb.asset.added"
    assert lines[1].startswith("data: ")
    assert lines[2] == "id: kb-000009"
    assert lines[3] == ""
    assert frame.endswith("\n\n")


def test_to_sse_frame_data_is_json_loadable() -> None:
    """data 行内容必须可被 json.loads 解析（前端契约）。"""
    event = _make_event(10)
    frame = to_sse_frame(event)
    data_line = next(line for line in frame.split("\n") if line.startswith("data: "))
    assert json.loads(data_line[len("data: ") :]) == event.data


def test_to_sse_frame_data_is_single_line() -> None:
    """data 单行（不得出现裸换行破坏帧结构）。"""
    frame = to_sse_frame(_make_event(11))
    data_line = next(line for line in frame.split("\n") if line.startswith("data: "))
    assert "\n" not in data_line


def test_to_sse_frame_unicode_roundtrip() -> None:
    """中文标题经 JSON 往返后完全一致（ensure_ascii=False 不转义）。"""
    event = _make_event(12)
    frame = to_sse_frame(event)
    data_line = next(line for line in frame.split("\n") if line.startswith("data: "))
    assert json.loads(data_line[len("data: ") :])["title"] == "合成文档 012"


def test_to_sse_frame_omits_empty_id() -> None:
    """id 为空时省略 id 行（broker 分配后恒非空）。"""
    frame = to_sse_frame(_make_event(13))
    assert "id: " not in frame


def test_to_sse_frame_rejects_non_kb_event() -> None:
    """非 KbEvent 入参直接拒绝。"""
    with pytest.raises(TypeError, match="KbEvent"):
        to_sse_frame({"event": "kb.asset.added"})  # type: ignore[arg-type]


def test_parse_sse_frame_roundtrip() -> None:
    """自检解析器可还原 event / data / id 三字段。"""
    event = _make_event(14, event_id="kb-000014")
    parsed = parse_sse_frame(to_sse_frame(event))
    assert parsed["event"] == event.event
    assert parsed["id"] == event.id
    assert json.loads(parsed["data"]) == event.data


# ---------------------------------------------------------------------------
# 三、C7 broker：发布 / 订阅 / 快照
# ---------------------------------------------------------------------------
def test_publish_assigns_monotonic_ids() -> None:
    """publish 为空 id 事件分配单调递增 id。"""
    broker = KbEventBroker()
    first = broker.publish(_make_event(15))
    second = broker.publish(_make_event(16))
    assert first.id == "kb-000001"
    assert second.id == "kb-000002"
    assert first.id < second.id


def test_publish_preserves_supplied_id() -> None:
    """publish 保留调用方已给的稳定 id。"""
    broker = KbEventBroker()
    stored = broker.publish(_make_event(17, event_id="asset-synthetic-017"))
    assert stored.id == "asset-synthetic-017"


def test_publish_rejects_non_kb_event() -> None:
    """publish 入参类型校验。"""
    broker = KbEventBroker()
    with pytest.raises(TypeError, match="KbEvent"):
        broker.publish({"event": "kb.asset.added"})  # type: ignore[arg-type]


def test_snapshot_returns_published_events_in_order() -> None:
    """快照按发布序返回全部事件。"""
    broker = KbEventBroker()
    broker.publish(_make_event(18))
    broker.publish(_make_event(19))
    broker.publish(_make_event(20))
    snapshot = broker.snapshot()
    assert [event.data["asset_id"] for event in snapshot] == [
        "asset-synthetic-018",
        "asset-synthetic-019",
        "asset-synthetic-020",
    ]
    assert [event.id for event in snapshot] == ["kb-000001", "kb-000002", "kb-000003"]


def test_snapshot_is_a_copy() -> None:
    """快照返回副本：外部改动不影响 broker 内部状态。"""
    broker = KbEventBroker()
    broker.publish(_make_event(21))
    snapshot = broker.snapshot()
    snapshot.clear()
    assert len(broker.snapshot()) == 1


def test_snapshot_is_bounded() -> None:
    """快照有界：超出上限时保留最新事件。"""
    broker = KbEventBroker(snapshot_limit=3)
    for index in range(6):
        broker.publish(_make_event(index))
    snapshot = broker.snapshot()
    assert len(snapshot) == 3
    assert snapshot[-1].data["asset_id"] == "asset-synthetic-005"


def test_subscribe_receives_published_event() -> None:
    """订阅者收到发布事件。"""
    broker = KbEventBroker()
    subscription = broker.subscribe()
    broker.publish(_make_event(22))
    received = next(subscription)
    assert received.data["asset_id"] == "asset-synthetic-022"
    subscription.close()


def test_multiple_subscribers_all_receive() -> None:
    """多订阅者：每个订阅者独立收到同一批事件。"""
    broker = KbEventBroker()
    first = broker.subscribe()
    second = broker.subscribe()
    assert broker.subscriber_count == 2
    broker.publish(_make_event(23))
    assert next(first).data["asset_id"] == "asset-synthetic-023"
    assert next(second).data["asset_id"] == "asset-synthetic-023"
    first.close()
    second.close()


def test_slow_consumer_does_not_block_publisher() -> None:
    """慢消费者不阻塞发布者：队列满时按丢弃最旧策略腾位并计数。"""
    broker = KbEventBroker(max_queue_size=4)
    subscription = broker.subscribe()
    for index in range(50):
        broker.publish(_make_event(index))  # 订阅者不消费 → 队列溢出
    assert broker.dropped_events >= 1
    assert subscription.dropped_events >= 1
    assert broker.subscriber_count == 1
    subscription.close()


def test_slow_consumer_still_receives_latest_events() -> None:
    """丢弃最旧后，订阅者仍能拿到最新事件（增量语义不丢尾）。"""
    broker = KbEventBroker(max_queue_size=4)
    subscription = broker.subscribe()
    for index in range(50):
        broker.publish(_make_event(index))
    received = []
    for _ in range(4):
        received.append(next(subscription))
    assert received[-1].data["asset_id"] == "asset-synthetic-049"
    subscription.close()


def test_publish_thread_does_not_block_on_slow_consumer() -> None:
    """并发发布：慢消费者在场时发布线程仍可及时完成。"""
    broker = KbEventBroker(max_queue_size=2)
    subscription = broker.subscribe()
    errors: list[BaseException] = []

    def _publish_many() -> None:
        try:
            for index in range(200):
                broker.publish(_make_event(index))
        except BaseException as exc:  # pragma: no cover - 仅用于回传异常
            errors.append(exc)

    worker = threading.Thread(target=_publish_many)
    worker.start()
    worker.join(timeout=10)
    assert not worker.is_alive()
    assert not errors
    assert broker.dropped_events > 0
    subscription.close()


def test_subscription_close_releases_resources() -> None:
    """订阅者退出即释放：subscriber_count 归零，close 幂等。"""
    broker = KbEventBroker()
    subscription = broker.subscribe()
    assert broker.subscriber_count == 1
    subscription.close()
    assert broker.subscriber_count == 0
    subscription.close()
    assert broker.subscriber_count == 0
    with pytest.raises(StopIteration):
        next(subscription)


def test_context_manager_releases_resources() -> None:
    """``with`` 退出即注销订阅。"""
    broker = KbEventBroker()
    with broker.subscribe() as subscription:
        assert broker.subscriber_count == 1
        assert subscription.subscription_id >= 1
    assert broker.subscriber_count == 0


def test_subscribe_replay_delivers_backlog_then_live() -> None:
    """replay=True：先补发快照，再接增量事件。"""
    broker = KbEventBroker()
    broker.publish(_make_event(24))
    broker.publish(_make_event(25))
    subscription = broker.subscribe(replay=True)
    backlog = [next(subscription), next(subscription)]
    assert [event.data["asset_id"] for event in backlog] == [
        "asset-synthetic-024",
        "asset-synthetic-025",
    ]
    broker.publish(_make_event(26))
    assert next(subscription).data["asset_id"] == "asset-synthetic-026"
    subscription.close()


def test_publish_after_close_raises() -> None:
    """broker 关闭后拒绝发布与订阅。"""
    broker = KbEventBroker()
    broker.close()
    with pytest.raises(RuntimeError):
        broker.publish(_make_event(27))
    with pytest.raises(RuntimeError):
        broker.subscribe()


def test_close_ends_active_subscriptions() -> None:
    """关闭 broker 后，活跃订阅迭代器终止（不悬挂）。"""
    broker = KbEventBroker()
    subscription = broker.subscribe()
    broker.close()
    with pytest.raises(StopIteration):
        next(subscription)


def test_broker_rejects_invalid_bounds() -> None:
    """队列容量 / 快照上限必须为 >=1 的整数。"""
    with pytest.raises(ValueError, match="max_queue_size"):
        KbEventBroker(max_queue_size=0)
    with pytest.raises(ValueError, match="snapshot_limit"):
        KbEventBroker(snapshot_limit=0)


# ---------------------------------------------------------------------------
# 四、包导出与消费方导入方式
# ---------------------------------------------------------------------------
def test_package_exports_contract_names() -> None:
    """``kb_sync`` 包导出契约要求的三个名字。"""
    assert _pkg.__all__ == ["KbEvent", "to_sse_frame", "KbEventBroker"]
    for name in _pkg.__all__:
        assert hasattr(_pkg, name)


def test_flat_import_works_for_consumer_routers() -> None:
    """分支 D 的消费方式：``sys.path`` 含 app 目录时 ``import kb_sync`` 可用。"""
    app_dir = str(_PKG_DIR.parent)
    if app_dir not in sys.path:
        sys.path.insert(0, app_dir)
    try:
        module = importlib.import_module("kb_sync")
        assert module.KbEvent is not None
        assert module.KbEventBroker is not None
        assert callable(module.to_sse_frame)
        broker = module.KbEventBroker()
        subscription = broker.subscribe()
        broker.publish(
            module.KbEvent(
                event="kb.asset.updated",
                data=_make_data(28),
                id="",
            )
        )
        assert next(subscription).data["asset_id"] == "asset-synthetic-028"
        subscription.close()
    finally:
        if app_dir in sys.path:
            sys.path.remove(app_dir)
