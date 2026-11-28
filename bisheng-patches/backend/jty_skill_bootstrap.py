# -*- coding: utf-8 -*-
"""jty_skill_bootstrap —— JTY 熔断式内置技能播种守卫（Phase 1A / 红线 3）。

角色：BISHENG v3.0.2 后端技能播种/回填挂载点的可导入守卫模块。

行为契约（与派单 §5 / CLAUDE.md §2.3 签名一致）：
    jty_conditional_skill_bootstrap(backfill_fn, seed_builtin_fn)

1. 熔断开关 ``JTY_DISABLE_WEB_BUILTIN_SKILLS`` 默认 ``"true"``：
   记录 ``[JTY-Security]`` 日志并直接 return，backfill_fn / seed_builtin_fn
   一律不调用（Web 端禁内置技能播种，三层封堵之第③层）。
2. 显式设为 ``"false"``（大小写不敏感）时按签名顺序执行
   ``backfill_fn()`` → ``seed_builtin_fn()``。
3. 播种链路中任一回调抛异常：捕获、记录 ``[JTY-Security]`` 告警、
   不向上传播（后续回调仍执行）——播种失败不得阻断应用启动。
4. 本模块自身永不抛出业务异常。

依赖约束：纯标准库；loguru 存在则用之，缺失降级标准库 logging
（不引入任何第三方依赖，便于补丁目标环境与单测双端导入）。
"""

from __future__ import annotations

import logging
import os

__all__ = [
    "DISABLE_FLAG",
    "FLAG_DEFAULT",
    "is_web_builtin_skills_disabled",
    "jty_conditional_skill_bootstrap",
]

# 熔断开关变量名（与 deploy/docker-compose.jty.yml / deploy/.env.example 零偏差）
DISABLE_FLAG = "JTY_DISABLE_WEB_BUILTIN_SKILLS"
# 默认值：未注入时一律熔断（Fail-Closed）
FLAG_DEFAULT = "true"

try:  # pragma: no cover - 视目标环境而定
    from loguru import logger as _loguru_logger  # type: ignore

    _LOGGER = _loguru_logger
    _USING_LOGURU = True
except ImportError:  # loguru 缺失：降级标准库 logging
    _USING_LOGURU = False
    _LOGGER = logging.getLogger("jty_skill_bootstrap")

if not _USING_LOGURU and not logging.getLogger("jty_skill_bootstrap").handlers:
    # 兜底 handler：保证降级路径下日志可见（不阻断，重复导入幂等）
    _handler = logging.StreamHandler()
    _handler.setFormatter(logging.Formatter("[%(name)s] %(levelname)s %(message)s"))
    logging.getLogger("jty_skill_bootstrap").addHandler(_handler)
    logging.getLogger("jty_skill_bootstrap").setLevel(logging.INFO)


def _info(message: str) -> None:
    """loguru/logging 双通道 info 输出（降级安全）。"""
    if _USING_LOGURU:
        _LOGGER.info(message)
    else:
        _LOGGER.info(message)


def _warning(message: str) -> None:
    """loguru/logging 双通道 warning 输出（降级安全）。"""
    if _USING_LOGURU:
        _LOGGER.warning(message)
    else:
        _LOGGER.warning(message)


def is_web_builtin_skills_disabled(env: dict | None = None) -> bool:
    """判定内置技能播种是否被熔断（Fail-Closed：缺省即禁用）。

    :param env: 可选环境快照（仅测试注入用）；None 时读真实 ``os.environ``。
    :returns: True 表示熔断生效（跳过播种）；False 表示允许播种。
    """
    raw = (env if env is not None else os.environ).get(DISABLE_FLAG, FLAG_DEFAULT)
    return str(raw).strip().lower() != "false"


def jty_conditional_skill_bootstrap(backfill_fn=None, seed_builtin_fn=None) -> bool:
    """技能播种/回填挂载点守卫（BISHENG main.py 补丁的同款逻辑源）。

    :param backfill_fn: 历史技能回填函数（无参调用）；可为 None。
    :param seed_builtin_fn: 内置技能播种函数（无参调用）；可为 None。
    :returns: True = 播种链路被允许（开关显式 false，回调已尽力执行）；
              False = 熔断跳过（含默认态）。返回值反映开关决策而非执行细节。

    用法（挂载点插入形态，disable_web_skills.patch 与此一致）::

        from bisheng.jty_skill_bootstrap import jty_conditional_skill_bootstrap
        jty_conditional_skill_bootstrap(
            backfill_fn=_backfill, seed_builtin_fn=_seed_builtin_skills,
        )
    """
    if is_web_builtin_skills_disabled():
        # 红线 3：Web 端禁内置技能播种（默认熔断，Fail-Closed）
        _info(
            "[JTY-Security] JTY_DISABLE_WEB_BUILTIN_SKILLS 生效："
            "跳过内置技能回填与播种（Web 端三层封堵之第③层）。"
        )
        return False

    _info("[JTY-Security] JTY_DISABLE_WEB_BUILTIN_SKILLS=false：执行技能回填与播种链路。")
    # 顺序执行 backfill → seed；每个回调独立吞异常，单点失败不阻断后续与启动
    for name, fn in (("backfill_fn", backfill_fn), ("seed_builtin_fn", seed_builtin_fn)):
        if fn is None:
            continue
        try:
            fn()
        except Exception as exc:  # noqa: BLE001 - 明确吞掉：播种失败不阻断启动
            _warning(
                f"[JTY-Security] 技能链路 {name} 执行失败（已吞掉，不阻断启动）: {exc!r}"
            )
    return True
