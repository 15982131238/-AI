# -*- coding: utf-8 -*-
"""Phase 1A / B 分支单测：jty_skill_bootstrap 熔断守卫契约。

覆盖派单 §5 四类行为：
1. 开关 true  → 跳过、回调不调用；
2. 开关 false → 按 backfill_fn → seed_builtin_fn 顺序调用；
3. 默认值（未注入环境变量）→ Fail-Closed 熔断；
4. 回调异常 → 吞掉不阻断（后续回调仍执行、函数不抛）。

说明：本模块测试不内联任何真实/样例密钥，仅操作环境变量开关，
无需 tests/fixtures/synthetic_* 载体。
"""

from __future__ import annotations

import importlib.util
import logging
import os
from pathlib import Path

import pytest

# bisheng-patches/backend 非包目录：按文件路径加载被测模块
_MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "bisheng-patches"
    / "backend"
    / "jty_skill_bootstrap.py"
)
_spec = importlib.util.spec_from_file_location("jty_skill_bootstrap", _MODULE_PATH)
assert _spec is not None and _spec.loader is not None
jty_skill_bootstrap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(jty_skill_bootstrap)

FLAG = "JTY_DISABLE_WEB_BUILTIN_SKILLS"
bootstrap = jty_skill_bootstrap.jty_conditional_skill_bootstrap


class Recorder:
    """记录调用顺序的最小回调载体。"""

    def __init__(self) -> None:
        self.calls: list[str] = []

    def backfill(self) -> None:
        self.calls.append("backfill")

    def seed(self) -> None:
        self.calls.append("seed")


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """每条用例默认清掉开关变量，互不串扰。"""
    monkeypatch.delenv(FLAG, raising=False)


def test_default_flag_skips_both_callbacks():
    """默认值行为：未注入开关 → Fail-Closed 熔断，两个回调都不调用。"""
    rec = Recorder()
    assert FLAG not in os.environ
    assert bootstrap(rec.backfill, rec.seed) is False
    assert rec.calls == []


def test_true_skips_both_callbacks():
    """开关 true → 跳过不调用（大小写/空白变体同样熔断）。"""
    rec = Recorder()
    try:
        for variant in ("true", "TRUE", "True"):
            os.environ[FLAG] = variant
            assert bootstrap(rec.backfill, rec.seed) is False
    finally:
        os.environ.pop(FLAG, None)
    assert rec.calls == []


def test_false_runs_backfill_then_seed_in_order():
    """开关 false → 顺序调用 backfill_fn → seed_builtin_fn。"""
    rec = Recorder()
    os.environ[FLAG] = "false"
    assert bootstrap(rec.backfill, rec.seed) is True
    assert rec.calls == ["backfill", "seed"]


def test_false_case_insensitive_variants():
    """'False'/'FALSE'/' false ' 等变体均视为允许播种。"""
    rec = Recorder()
    try:
        for variant in ("False", "FALSE", " false "):
            os.environ[FLAG] = variant
            assert bootstrap(rec.backfill, rec.seed) is True
            rec.calls.clear()
    finally:
        os.environ.pop(FLAG, None)


def test_none_callbacks_with_false_flag():
    """开关 false 但回调为 None：不报错、返回 True（链路语义成立）。"""
    os.environ[FLAG] = "false"
    assert bootstrap(None, None) is True


def test_backfill_exception_swallowed_seed_still_runs():
    """异常吞掉不阻断：backfill 抛异常 → 函数不抛、seed 仍被调用。"""

    def boom() -> None:
        raise RuntimeError("synthetic backfill failure")

    rec = Recorder()
    os.environ[FLAG] = "false"
    assert bootstrap(boom, rec.seed) is True
    assert rec.calls == ["seed"]


def test_seed_exception_swallowed_no_propagation():
    """异常吞掉不阻断：seed 抛异常 → 函数不抛、返回 True。"""

    def boom() -> None:
        raise ValueError("synthetic seed failure")

    rec = Recorder()
    os.environ[FLAG] = "false"
    assert bootstrap(rec.backfill, boom) is True
    assert rec.calls == ["backfill"]


def test_all_exceptions_swallowed_returns_true():
    """异常吞掉不阻断：两个回调都抛 → 函数整体仍不抛。"""

    def boom_a() -> None:
        raise RuntimeError("synthetic A")

    def boom_b() -> None:
        raise RuntimeError("synthetic B")

    os.environ[FLAG] = "false"
    assert bootstrap(boom_a, boom_b) is True


def test_disabled_flag_constant_matches_compose_contract():
    """接口契约：变量名零偏差（与 deploy/docker-compose.jty.yml 一致）。"""
    assert jty_skill_bootstrap.DISABLE_FLAG == "JTY_DISABLE_WEB_BUILTIN_SKILLS"
    assert jty_skill_bootstrap.FLAG_DEFAULT == "true"


def test_is_web_builtin_skills_disabled_env_snapshot():
    """判定函数支持环境快照注入，真实 os.environ 不被依赖污染。"""
    assert jty_skill_bootstrap.is_web_builtin_skills_disabled({"x": "1"}) is True
    assert jty_skill_bootstrap.is_web_builtin_skills_disabled({FLAG: "false"}) is False


def test_fallback_logging_without_loguru(caplog):
    """loguru 缺失降级路径：logger 置空场景下熔断日志仍可记录、不崩。"""
    module = jty_skill_bootstrap
    original = (module._LOGGER, module._USING_LOGURU)
    try:
        module._USING_LOGURU = False
        module._LOGGER = logging.getLogger("jty_skill_bootstrap.fallback-test")
        with caplog.at_level(logging.INFO, logger="jty_skill_bootstrap.fallback-test"):
            rec = Recorder()
            assert bootstrap(rec.backfill, rec.seed) is False
            assert rec.calls == []
        assert any("[JTY-Security]" in r.message for r in caplog.records)
    finally:
        module._LOGGER, module._USING_LOGURU = original
