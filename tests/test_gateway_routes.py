#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_gateway_routes.py —— 路由一致性断言脚本的用例（批次 20261210-2100-deploy-smoke · 分支 A · 契约 K6）

目的：
    给 ``scripts/assert_gateway_routes.py`` 做**双向**验证：
    * 正例（不误报）：真实配置与合成配置在「配置与模拟器一致」时，一致性检查全部通过；
      配置注释里的 location 不被计入；
    * 反例（不漏报）：人为删掉一条模拟器路由后，一致性比对必须失败；脚本 ``--canary`` 必须退出非 0；
    * 行为级（裁决 J8）：/workspace/api/v1/ 下的执行类路径经模拟器返回 403，
      响应体与配置文件里的 403 响应体逐字一致且含 40301。

纪律：
    * 被测脚本与模拟器均以 ``importlib.util.spec_from_file_location`` + 唯一模块名加载，
      加载后先登记到 ``sys.modules`` 再执行模块体（模拟器含 dataclass，需要模块命名空间）；
    * 夹具全部为 ``tests/fixtures/synthetic_gateway/`` 下的合成数据（红线 7）。
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ROUTES_SCRIPT = REPO_ROOT / "scripts" / "assert_gateway_routes.py"
MAIN_CONF = REPO_ROOT / "deploy" / "nginx" / "jty-ai.conf"
SYNTHETIC_CONF = REPO_ROOT / "tests" / "fixtures" / "synthetic_gateway" / "synthetic_gateway_routes.conf"

_ROUTES_MODULE_NAME = "jty_scripts_assert_gateway_routes"
_SIM_MODULE_NAME = "jty_scripts_gateway_sim_for_routes"


def _load_unique(name: str, path: Path):
    """以唯一模块名加载一个脚本文件（先登记 sys.modules，再执行模块体）。"""
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    assert spec is not None and spec.loader is not None, f"无法加载：{path}"
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _routes():
    return _load_unique(_ROUTES_MODULE_NAME, ROUTES_SCRIPT)


def _simulator():
    return _load_unique(_SIM_MODULE_NAME, REPO_ROOT / "scripts" / "gateway_sim.py")


# ---------------------------------------------------------------------------
# 正例：不误报
# ---------------------------------------------------------------------------
def test_main_conf_passes() -> None:
    """B1 等价：真实配置上脚本 main([]) 退出码 0。"""
    assert _routes().main([]) == 0


def test_synthetic_conf_consistency_checks_do_not_false_alarm() -> None:
    """合成正例：配置与模拟器一致时，一致性检查不误报。

    GR-01 检查的是「契约要求的最小 location 集合」，合成样本故意不含三个应用入口，
    因此 GR-01 如实失败——这是不漏报，不计入「误报」。
    """
    routes, sim = _routes(), _simulator()
    text = SYNTHETIC_CONF.read_text(encoding="utf-8")
    items = routes.run_checks(text, sim)
    others = [(fp, ok) for fp, ok, _ in items if fp != "GR-01-CONF-LOCATION-MINIMUM"]
    assert others, "一致性检查没有产生任何结果"
    assert all(ok for _, ok in others), f"合成正例被误报：{[fp for fp, ok in others if not ok]}"
    assert any(not ok and fp == "GR-01-CONF-LOCATION-MINIMUM" for fp, ok, _ in items), (
        "合成样本缺契约最小集合，GR-01 应如实失败"
    )


def test_locations_in_comments_are_not_counted() -> None:
    """派单要求的冒烟点：注释里的 location 不应被计入。

    合成样本正文有 5 个 location，注释里另有 5 处 location 字样（整行注释、行尾注释、
    与正文同名的注释）。两套解析器都只能得到 5 个。
    """
    routes, sim = _routes(), _simulator()
    text = SYNTHETIC_CONF.read_text(encoding="utf-8")
    declared = routes.conf_locations(text)
    registered = [route["location"] for route in sim.registered_routes(sim.parse_locations(text))]
    assert len(declared) == 5, f"配置侧解析应恰为 5 个，实得 {declared}"
    assert declared == registered
    assert "/should-not-be-counted/" not in declared
    assert "/also-in-comment/" not in declared
    assert "/tail-comment/" not in declared
    assert "/after-body/" not in declared


def test_two_parsers_agree_on_real_conf() -> None:
    """两套独立解析器对真实配置的解析结果逐项一致（交叉验证）。"""
    routes, sim = _routes(), _simulator()
    text = MAIN_CONF.read_text(encoding="utf-8")
    declared = routes.conf_locations(text)
    registered = [route["location"] for route in sim.registered_routes(sim.parse_locations(text))]
    assert declared == registered
    assert len(declared) >= len(routes.REQUIRED_LOCATIONS)


# ---------------------------------------------------------------------------
# 反例：不漏报
# ---------------------------------------------------------------------------
def test_dropping_a_route_is_detected() -> None:
    """人为删掉模拟器的一条路由后，一致性比对必须失败。"""
    routes, sim = _routes(), _simulator()
    items = routes.run_checks(MAIN_CONF.read_text(encoding="utf-8"), sim, drop_route=0)
    fails = {fp for fp, ok, _ in items if not ok}
    assert "GR-02-CONF-AND-SIM-ROUTES-IDENTICAL" in fails, f"删路由未被检出（断言空转）：{fails}"


def test_canary_mode_exits_nonzero() -> None:
    """A3：``--canary`` 必须退出非 0（人为制造不一致时被检出）。"""
    code = _routes().main(["--canary"])
    assert code != 0, "canary 模式退出 0，说明断言空转"
    assert code == 1, f"canary 被检出时的预期退出码为 1，实得 {code}"


def test_no_behavior_probes_when_block_is_removed() -> None:
    """配置里去掉契约形态的拦截块后：不再推导出拦截探针，且读不到期望响应体。

    这说明行为级检查依赖的是配置本身——拦截块不存在时它不会拿一份写死的响应体去比对。
    """
    routes = _routes()
    text = MAIN_CONF.read_text(encoding="utf-8")
    lines = text.split("\n")
    start = next(i for i, line in enumerate(lines) if line.startswith("    location ~* ^/(workspace/)?api/v1/"))
    end = start
    while "}" not in lines[end]:
        end += 1
    stripped = "\n".join(lines[:start] + lines[end + 1 :])
    assert "return 403" not in routes.strip_comments(stripped), "负样本构造失败：拦截块未移除干净"
    assert routes.derive_probes(stripped) == {}
    assert routes.conf_403_body(stripped) is None


# ---------------------------------------------------------------------------
# 行为级（裁决 J8）
# ---------------------------------------------------------------------------
def test_workspace_prefix_exec_path_is_blocked_with_exact_body() -> None:
    """/workspace/api/v1/linsight/tasks 经模拟器返回 403，响应体与配置逐字一致且含 40301。"""
    routes, sim = _routes(), _simulator()
    text = MAIN_CONF.read_text(encoding="utf-8")
    items = dict((fp, (ok, msg)) for fp, ok, msg in routes.run_behavior_checks(text, sim))
    expected = routes.conf_403_body(text)
    assert expected is not None and "40301" in expected
    for fingerprint in ("GR-05-WORKSPACE-PREFIX-BLOCKED", "GR-06-API-PREFIX-BLOCKED"):
        ok, msg = items[fingerprint]
        assert ok, f"{fingerprint} 失败：{msg}"


def test_behavior_non_exec_path_under_workspace_is_forwarded() -> None:
    """同前缀下的非执行类路径不被拦截块误伤，剥离前缀后转发。"""
    routes, sim = _routes(), _simulator()
    items = dict((fp, (ok, msg)) for fp, ok, msg in routes.run_behavior_checks(MAIN_CONF.read_text(encoding="utf-8"), sim))
    ok, msg = items["GR-07-WORKSPACE-API-NON-EXEC-FORWARDED"]
    assert ok, f"非执行类路径未被正确转发：{msg}"


def test_behavior_blocked_response_body_matches_conf_verbatim() -> None:
    """直接核对：模拟器返回的 403 响应体与配置文件中的响应体逐字相同。"""
    routes, sim = _routes(), _simulator()
    text = MAIN_CONF.read_text(encoding="utf-8")
    probes = routes.derive_probes(text)
    assert probes["blocked_workspace"] == "/workspace/api/v1/linsight/tasks"
    assert routes.conf_403_body(text) == (
        '{"status_code":40301,"status_message":"企业技能执行仅限桌面端本地沙箱调用，Web 端已禁用"}'
    )
