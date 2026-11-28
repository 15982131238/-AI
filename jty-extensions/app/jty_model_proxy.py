# -*- coding: utf-8 -*-
"""jty-model-proxy 核心逻辑（Phase 1A · 红线 8）。

职责（对应批次 20261128-2322-phase1a 跨分支接口契约）：
1. ``UNSUPPORTED_PARAMS``：DeepSeek Flash 不支持参数集合，双 Profile 转发前统一剔除，
   实现"上游收到零个不支持参数 → 零参数报错"（红线 8）；
2. 双 Profile：/v1/chat/completions 与 /v1/responses 两种协议形态均先剔除后转发；
3. 上游配置全部来自环境变量，缺关键变量即 Fail-Closed（红线 7），API Key 绝不入库不入日志。

设计约束：
- 本模块不依赖 FastAPI（纯逻辑 + httpx 转发客户端），保证验收 A2 可独立 import：
  ``sys.path.insert(0, 'jty-extensions/app')`` 后 ``import jty_model_proxy``；
- 剔除逻辑 ``strip_unsupported_params`` 为纯函数（不改入参、返回剔除路径），可独立单测，
  覆盖顶层参数 / 嵌套 payload / 多参数同时出现 / 合法参数不受影响；
- 真实上游（蜀道云控）联调属 Phase 1C 部署阶段；本批通过 httpx.MockTransport 本地测试，绝不触网。
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

# ---------------------------------------------------------------------------
# 契约常量（红线 8；验收 A2 依赖 UNSUPPORTED_PARAMS 的精确集合）
# ---------------------------------------------------------------------------

#: DeepSeek Flash 不支持、转发前必须自动剔除的参数（顺序无关，故用 frozenset）
UNSUPPORTED_PARAMS: frozenset[str] = frozenset(
    {"temperature", "top_p", "max_output_tokens", "max_tokens"}
)

#: 上游支持的协议形态（Profile）全集
VALID_PROFILES: frozenset[str] = frozenset({"chat_completions", "responses"})

#: Profile → 上游路径映射（与客户端调用形态一一对应）
_PROFILE_UPSTREAM_PATHS: dict[str, str] = {
    "chat_completions": "/chat/completions",
    "responses": "/responses",
}

# 环境变量名（红线 7：一切配置走环境变量，仓库零密钥）
ENV_UPSTREAM_BASE_URL = "JTY_MODEL_UPSTREAM_BASE_URL"
ENV_API_KEY = "JTY_MODEL_API_KEY"
ENV_UPSTREAM_PROFILE = "JTY_MODEL_UPSTREAM_PROFILE"
ENV_TIMEOUT_SECONDS = "JTY_MODEL_TIMEOUT_SECONDS"

#: 上游超时默认值（秒）；可用 JTY_MODEL_TIMEOUT_SECONDS 覆盖
DEFAULT_TIMEOUT_SECONDS = 60.0


# ---------------------------------------------------------------------------
# 异常类型（Fail-Closed 语义载体）
# ---------------------------------------------------------------------------
class ProxyConfigError(RuntimeError):
    """代理配置缺失/非法——应用创建即失败（Fail-Closed，红线 7）。"""


class UpstreamProxyError(RuntimeError):
    """上游调用失败（网络层），由路由层映射为 502/504 并落账。

    携带 ``latency_ms``：失败时已消耗的耗时也要计入用量流水（status_code=502/504）。
    """

    def __init__(self, message: str, latency_ms: int = 0) -> None:
        super().__init__(message)
        self.latency_ms = latency_ms


class UpstreamTimeoutError(UpstreamProxyError):
    """上游超时（路由层映射为 504）。"""


class UpstreamConnectError(UpstreamProxyError):
    """上游连接失败（路由层映射为 502）。"""


# ---------------------------------------------------------------------------
# 参数剔除纯函数（红线 8 核心；必须可独立单测）
# ---------------------------------------------------------------------------
def strip_unsupported_params(payload: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """递归剔除 payload 中 DeepSeek Flash 不支持的参数（纯函数，不改入参）。

    规则：
    - dict 的 key 命中 ``UNSUPPORTED_PARAMS`` 即整键剔除（顶层、任意嵌套层均生效）；
    - list / dict 递归下钻，覆盖嵌套 payload 与 messages 列表内元素等形态；
    - 其余标量与合法参数原样保留，不受影响；
    - 返回全新对象，绝不修改入参，可安全复用原 payload。

    返回：
        ``(剔除后的 payload, 被剔除参数的路径列表)``；
        路径形如 ``temperature``、``payload.max_tokens``、``messages[0].top_p``。
    """
    stripped_paths: list[str] = []
    cleaned = _strip_node(payload, prefix="", stripped_paths=stripped_paths)
    return cleaned, stripped_paths


def _strip_node(node: Any, prefix: str, stripped_paths: list[str]) -> Any:
    """``strip_unsupported_params`` 的递归实现（仅对 dict/list 下钻）。"""
    if isinstance(node, dict):
        cleaned: dict[Any, Any] = {}
        for key, value in node.items():
            path = f"{prefix}.{key}" if prefix else f"{key}"
            if isinstance(key, str) and key in UNSUPPORTED_PARAMS:
                stripped_paths.append(path)
                continue
            cleaned[key] = _strip_node(value, path, stripped_paths)
        return cleaned
    if isinstance(node, list):
        return [
            _strip_node(item, f"{prefix}[{index}]", stripped_paths)
            for index, item in enumerate(node)
        ]
    return node


# ---------------------------------------------------------------------------
# Token 用量提取（计量误差 <1% 属运行时指标，本批交付提取逻辑与单测）
# ---------------------------------------------------------------------------
def extract_usage(response_payload: Any) -> tuple[int, int]:
    """从上游响应 JSON 中提取 ``(prompt_tokens, completion_tokens)``。

    兼容两种 Profile 的用量字段形态：
    - chat/completions：``usage.prompt_tokens`` / ``usage.completion_tokens``；
    - responses：``usage.input_tokens`` / ``usage.output_tokens``。

    字段缺失、类型非法或非 JSON 响应（如 SSE 流）一律按 ``(0, 0)`` 兜底，
    绝不因计量失败阻断代理主链路；流式分片聚合计量留 Phase 1C。
    """
    if not isinstance(response_payload, dict):
        return (0, 0)
    usage = response_payload.get("usage")
    if not isinstance(usage, dict):
        return (0, 0)
    prompt_tokens = _coerce_token_count(usage.get("prompt_tokens", usage.get("input_tokens", 0)))
    completion_tokens = _coerce_token_count(
        usage.get("completion_tokens", usage.get("output_tokens", 0))
    )
    return (prompt_tokens, completion_tokens)


def _coerce_token_count(value: Any) -> int:
    """Token 数兜底转换：非负 int 合法，其余（含 bool/负数/非数值）按 0 处理。"""
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return value if value > 0 else 0


# ---------------------------------------------------------------------------
# 配置加载（Fail-Closed；全部来自环境变量，红线 7）
# ---------------------------------------------------------------------------
def resolve_upstream_path(profile: str) -> str:
    """按 Profile 返回上游路径（如 ``/responses``）；未知 Profile 抛 ``ProxyConfigError``。"""
    path = _PROFILE_UPSTREAM_PATHS.get(profile)
    if path is None:
        raise ProxyConfigError(
            f"未知上游 Profile：{profile!r}，允许值：{sorted(VALID_PROFILES)}"
        )
    return path


@dataclass(frozen=True)
class ProxySettings:
    """jty-model-proxy 运行配置（全部来自环境变量，红线 7）。

    注意：``__repr__`` 已重写为掩码形态——API Key 绝不入日志（红线 7/8）。
    """

    upstream_base_url: str
    api_key: str
    profile: str
    timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS

    def __repr__(self) -> str:
        # dataclass 对已显式定义的 __repr__ 不覆盖（repr=True 自动忽略）；
        # 此处强制掩码，防止调试打印/日志把 API Key 带出去。
        return (
            "ProxySettings(upstream_base_url={url!r}, api_key='***', "
            "profile={profile!r}, timeout_seconds={timeout!r})"
        ).format(url=self.upstream_base_url, profile=self.profile, timeout=self.timeout_seconds)


def load_settings(env: Mapping[str, str] | None = None) -> ProxySettings:
    """从环境变量加载代理配置；缺任一关键变量即抛 ``ProxyConfigError``（Fail-Closed）。

    关键变量（缺一即失败，红线 7）：
    - ``JTY_MODEL_UPSTREAM_BASE_URL``：上游基址（如 ``https://host/v1``，末尾斜杠自动去除）；
    - ``JTY_MODEL_API_KEY``：上游密钥（仅驻内存，绝不入日志/入库）；
    - ``JTY_MODEL_UPSTREAM_PROFILE``：上游协议形态（``chat_completions`` | ``responses``）。

    可选变量：
    - ``JTY_MODEL_TIMEOUT_SECONDS``：上游超时秒数（默认 60，非法值同样 Fail-Closed）。

    :param env: 环境变量来源映射；``None`` 时读 ``os.environ``（便于测试注入合成值）。
    """
    source = os.environ if env is None else env

    base_url = (source.get(ENV_UPSTREAM_BASE_URL) or "").strip()
    if not base_url:
        raise ProxyConfigError(f"缺少关键环境变量 {ENV_UPSTREAM_BASE_URL}，应用拒绝启动（Fail-Closed，红线 7）")
    if not (base_url.startswith("https://") or base_url.startswith("http://")):
        raise ProxyConfigError(f"{ENV_UPSTREAM_BASE_URL} 必须以 http(s):// 开头（Fail-Closed）")
    base_url = base_url.rstrip("/")

    api_key = (source.get(ENV_API_KEY) or "").strip()
    if not api_key:
        # 注意：错误信息只引用变量名，绝不回显密钥值（红线 7）
        raise ProxyConfigError(f"缺少关键环境变量 {ENV_API_KEY}，应用拒绝启动（Fail-Closed，红线 7）")

    profile = (source.get(ENV_UPSTREAM_PROFILE) or "").strip()
    if not profile:
        raise ProxyConfigError(f"缺少关键环境变量 {ENV_UPSTREAM_PROFILE}，应用拒绝启动（Fail-Closed）")
    if profile not in VALID_PROFILES:
        raise ProxyConfigError(
            f"{ENV_UPSTREAM_PROFILE} 非法：{profile!r}，允许值：{sorted(VALID_PROFILES)}（Fail-Closed）"
        )

    timeout_seconds = DEFAULT_TIMEOUT_SECONDS
    timeout_raw = (source.get(ENV_TIMEOUT_SECONDS) or "").strip()
    if timeout_raw:
        try:
            timeout_seconds = float(timeout_raw)
        except ValueError as exc:
            raise ProxyConfigError(f"{ENV_TIMEOUT_SECONDS} 必须是数字，当前值非法（Fail-Closed）") from exc
        if timeout_seconds <= 0:
            raise ProxyConfigError(f"{ENV_TIMEOUT_SECONDS} 必须大于 0（Fail-Closed）")

    return ProxySettings(
        upstream_base_url=base_url,
        api_key=api_key,
        profile=profile,
        timeout_seconds=timeout_seconds,
    )


# ---------------------------------------------------------------------------
# 上游转发客户端
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class UpstreamResult:
    """上游响应快照：供路由层透传给调用方 + 提取 Token 用量。"""

    status_code: int
    body: bytes
    content_type: str | None
    latency_ms: int
    #: 响应体 JSON（解析失败如 SSE 流时为 None，用量按 (0, 0) 兜底）
    json_payload: Any


class JtyModelProxyClient:
    """上游转发客户端（httpx.AsyncClient 可注入，供 MockTransport 本地测试）。

    - Authorization 头在每次转发时按请求附加（注入的 MockTransport 客户端同样生效），
      只存在于请求内存中，绝不写入任何日志/返回体（红线 7）；
    - 每次请求显式携带超时（bandit B113 防御 + 上游挂死保护）；
    - ``forward`` 只接受"已完成参数剔除"的 payload，剔除动作由调用方在转发前完成。
    """

    def __init__(self, settings: ProxySettings, client: httpx.AsyncClient | None = None) -> None:
        self._settings = settings
        # 未注入时自建客户端；注入（MockTransport 测试）时沿用注入方客户端。
        self._client = client or httpx.AsyncClient(timeout=settings.timeout_seconds)

    async def aclose(self) -> None:
        """关闭底层 httpx 客户端（应用 shutdown 时调用）。"""
        await self._client.aclose()

    async def forward(self, profile: str, payload: dict[str, Any]) -> UpstreamResult:
        """把（已剔除不支持参数的）payload 转发到上游，返回响应快照。

        网络层异常统一转为 ``UpstreamTimeoutError``（504）/ ``UpstreamConnectError``（502），
        并携带失败时已消耗的 latency_ms 供落账；HTTP 层错误码（如 5xx）原样透传不抛错。
        """
        url = self._settings.upstream_base_url + resolve_upstream_path(profile)
        started = time.perf_counter()
        try:
            response = await self._client.post(
                url,
                json=payload,
                headers={"Authorization": f"Bearer {self._settings.api_key}"},
                timeout=self._settings.timeout_seconds,
            )
        except httpx.TimeoutException as exc:
            raise UpstreamTimeoutError(
                f"上游模型服务超时（>{self._settings.timeout_seconds:g}s）", self._elapsed_ms(started)
            ) from exc
        except httpx.RequestError as exc:
            raise UpstreamConnectError(
                f"上游模型服务连接失败：{type(exc).__name__}", self._elapsed_ms(started)
            ) from exc

        return UpstreamResult(
            status_code=response.status_code,
            body=response.content,
            content_type=response.headers.get("content-type"),
            latency_ms=self._elapsed_ms(started),
            json_payload=self._safe_json(response),
        )

    @staticmethod
    def _elapsed_ms(started: float) -> int:
        """perf_counter 计时转毫秒（向下取整，最小 0）。"""
        return max(0, int((time.perf_counter() - started) * 1000))

    @staticmethod
    def _safe_json(response: httpx.Response) -> Any:
        """响应体 JSON 解析；非 JSON（如 SSE 流）返回 None，由调用方按 0 Token 计量。"""
        try:
            return response.json()
        except ValueError:
            return None
