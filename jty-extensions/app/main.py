# -*- coding: utf-8 -*-
"""jty-extensions FastAPI 入口（Phase 1A：jty-model-proxy 路由装配）。

Fail-Closed（红线 7）：import 本模块即执行配置校验，缺关键环境变量直接抛
``ProxyConfigError``——应用"启动即失败"，绝无任何"静默降级无密钥运行"形态。

运行方式（在 ``jty-extensions/`` 目录下执行）::

    uvicorn app.main:app --host 127.0.0.1 --port 8000

路由（双 Profile，红线 8；转发前统一剔除 UNSUPPORTED_PARAMS）：
- ``POST /v1/chat/completions``：chat/completions 形态入口；
- ``POST /v1/responses``：responses 形态入口（蜀道云控 DeepSeek Flash 当前形态）；
- ``GET  /healthz``：存活探针（只回显非敏感字段，绝不回显 API Key / 上游地址）。

Phase 1B 追加挂载（分支 D · 契约 C8；**不改动上方 proxy 行为**）：
- ``/api/v1/kb/pdf/*``：知识库 PDF 流水线路由（按页路由决策 / 结构保护分块）；
- ``/api/v1/kb/sse/*``：知识库 SSE 实时同步路由（事件订阅 / 存活探针）。

Phase 1C 追加挂载（分支 A · 契约 K3；同样**不改动既有 proxy/kb 行为**）：
- ``/v1/smart-query/*``：领导安全问数路由（AST 门禁预检 / ask 预留端点）；
- ``/v1/audit/*``：运营审计只读视图路由（白名单 4 视图 + 256KiB 封顶）。

请求形态与上游 Profile 不一致时一律 400 Fail-Closed，杜绝错误形态直达上游；
跨协议形态自动转换留 Phase 1C 按上游实测文档实现。
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager

import httpx
from fastapi import BackgroundTasks, FastAPI, Request
from fastapi.responses import JSONResponse, Response

try:  # 包内运行（uvicorn app.main:app）
    from .jty_model_proxy import (
        JtyModelProxyClient,
        ProxySettings,
        UpstreamProxyError,
        UpstreamTimeoutError,
        extract_usage,
        load_settings,
        strip_unsupported_params,
    )
    from .jty_usage_log import (
        VALID_CLIENT_TYPES,
        AsyncUsageLogger,
        InMemorySink,
        UsageLogSink,
    )
except ImportError:  # 平铺导入（sys.path.insert(0, 'jty-extensions/app') 后 import main）
    from jty_model_proxy import (
        JtyModelProxyClient,
        ProxySettings,
        UpstreamProxyError,
        UpstreamTimeoutError,
        extract_usage,
        load_settings,
        strip_unsupported_params,
    )
    from jty_usage_log import (
        VALID_CLIENT_TYPES,
        AsyncUsageLogger,
        InMemorySink,
        UsageLogSink,
    )

# ---------------------------------------------------------------------------
# 客户端元信息头（由网关/调用方注入；缺省按 web 处理，非法 client_type 直接 400）
# ---------------------------------------------------------------------------
HEADER_CLIENT_TYPE = "X-JTY-Client-Type"
HEADER_USER_ID = "X-JTY-User-Id"
HEADER_DEPT_ID = "X-JTY-Dept-Id"
DEFAULT_CLIENT_TYPE = "web"
DEFAULT_USER_ID = "unknown"
DEFAULT_DEPT_ID = "unknown"
#: 剔除参数回显头（只含参数名、绝不含参数值，便于联调核对"零参数报错"）
HEADER_STRIPPED_PARAMS = "X-JTY-Stripped-Params"


def _json_error(status_code: int, message: str) -> JSONResponse:
    """统一错误响应（中文语义；body 只含状态码与消息，不含任何敏感信息）。"""
    return JSONResponse(
        status_code=status_code,
        content={"status_code": status_code, "status_message": message},
    )


def _record_usage(
    recorder: AsyncUsageLogger,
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
    """统一用量落账入口：全部经 BackgroundTasks 异步执行（响应返回后落账，红线 8）。"""
    recorder.submit_background(
        background_tasks,
        user_id=user_id,
        dept_id=dept_id,
        client_type=client_type,
        model_name=model_name,
        prompt_tokens=prompt_tokens,
        completion_tokens=completion_tokens,
        latency_ms=latency_ms,
        status_code=status_code,
    )


def create_app(
    env: Mapping[str, str] | None = None,
    *,
    sink: UsageLogSink | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> FastAPI:
    """创建 jty-model-proxy FastAPI 应用（依赖全部可注入，供单测与 Phase 1C 联调）。

    :param env: 环境变量来源映射；``None`` 时读 ``os.environ``。缺关键变量即抛
        ``ProxyConfigError``（Fail-Closed，红线 7）。
    :param sink: 用量 Sink（缺省 InMemorySink；Phase 1C 换 MySQL Sink）。
    :param http_client: 注入 httpx.AsyncClient（MockTransport 本地测试用，绝不触网）。
        生命周期约定：create_app 全权负责其使用的客户端，应用 shutdown 时统一 ``aclose``。
    """
    settings = load_settings(env)  # Fail-Closed：配置不合法直接抛错，应用创建失败
    usage_sink = sink if sink is not None else InMemorySink()
    recorder = AsyncUsageLogger(usage_sink)
    proxy = JtyModelProxyClient(settings, http_client)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        # uvicorn/TestClient 生命周期：关闭时释放上游连接池（含注入的测试客户端）
        yield
        await proxy.aclose()

    app = FastAPI(title="jty-model-proxy", version="0.1.0", lifespan=lifespan)

    # -----------------------------------------------------------------------
    # Phase 1B 知识库路由挂载（分支 D · 契约 C8）
    #
    # Fail-Closed（红线 7）：router 导入失败**必须**让 create_app() 失败——
    # 双导入模式（包内 / 平铺）之外的任何异常一律向上抛出，绝不 try/except
    # 后静默跳过挂载（静默跳过会让"路由已挂载"的假象掩盖真实缺陷）。
    # 挂载点固定在 ``app = FastAPI(...)`` 之后，不改动上方 proxy 行为。
    # -----------------------------------------------------------------------
    try:
        from .routers.pdf_pipeline import router as pdf_pipeline_router
        from .routers.kb_sync import router as kb_sync_router
    except ImportError:  # 平铺导入（sys.path.insert(0, 'jty-extensions/app')）
        from routers.pdf_pipeline import router as pdf_pipeline_router
        from routers.kb_sync import router as kb_sync_router

    app.include_router(pdf_pipeline_router)
    app.include_router(kb_sync_router)

    # -----------------------------------------------------------------------
    # Phase 1C 问数与审计路由挂载（分支 A · 契约 K3）
    #
    # 沿用上方 Phase 1B 的 Fail-Closed 挂载模式：router 导入失败**必须**让
    # create_app() 失败；语义口径文件（semantic_catalog.yaml）损坏时，
    # routers.smart_query 的模块级校验会在 import 期抛错 → 启动失败（红线 6）。
    # 鉴权（core.auth）请求时 Fail-Closed（裁决 J6）：import 期不读取
    # BISHENG_JWT_SECRET，不破坏既有 env 夹具用例。
    # -----------------------------------------------------------------------
    try:
        from .routers.smart_query import router as smart_query_router
        from .routers.audit_views import router as audit_views_router
        from .routers.admin_members import router as admin_members_router
    except ImportError:  # 平铺导入（sys.path.insert(0, 'jty-extensions/app')）
        from routers.smart_query import router as smart_query_router
        from routers.audit_views import router as audit_views_router
        from routers.admin_members import router as admin_members_router

    app.include_router(smart_query_router)
    app.include_router(audit_views_router)
    app.include_router(admin_members_router)

    @app.get("/healthz")
    async def healthz() -> dict[str, str]:
        """存活探针：只回显非敏感字段（绝不回显 API Key / 上游地址）。"""
        return {"status": "ok", "profile": settings.profile}

    @app.post("/v1/chat/completions")
    async def chat_completions(request: Request, background_tasks: BackgroundTasks) -> Response:
        """chat/completions 形态入口：转发前统一剔除不支持参数（红线 8）。"""
        return await _proxy_request(request, background_tasks, "chat_completions")

    @app.post("/v1/responses")
    async def responses_endpoint(request: Request, background_tasks: BackgroundTasks) -> Response:
        """responses 形态入口：转发前统一剔除不支持参数（红线 8）。"""
        return await _proxy_request(request, background_tasks, "responses")

    async def _proxy_request(
        request: Request, background_tasks: BackgroundTasks, route_profile: str
    ) -> Response:
        # 1) 端类型校验：审计口径必须干净，非法 client_type 直接 400（不落账、不转发）
        client_type = request.headers.get(HEADER_CLIENT_TYPE, DEFAULT_CLIENT_TYPE)
        if client_type not in VALID_CLIENT_TYPES:
            return _json_error(
                400,
                f"非法 {HEADER_CLIENT_TYPE}：{client_type!r}，允许值：{sorted(VALID_CLIENT_TYPES)}",
            )
        user_id = request.headers.get(HEADER_USER_ID, DEFAULT_USER_ID) or DEFAULT_USER_ID
        dept_id = request.headers.get(HEADER_DEPT_ID, DEFAULT_DEPT_ID) or DEFAULT_DEPT_ID

        # 2) 请求体必须是 JSON 对象（无法归因的畸形请求同样不落账）
        try:
            payload = await request.json()
        except Exception:
            return _json_error(400, "请求体必须是合法 JSON 对象")
        if not isinstance(payload, dict):
            return _json_error(400, "请求体必须是 JSON 对象（dict）")
        raw_model = payload.get("model")
        model_name = raw_model if isinstance(raw_model, str) and raw_model else "unknown"

        # 3) 转发前统一剔除 DeepSeek Flash 不支持参数（红线 8，双 Profile 一体适用）
        cleaned_payload, stripped_paths = strip_unsupported_params(payload)

        # 4) 请求形态与上游 Profile 一致性（Fail-Closed：杜绝错误形态直达上游）
        if route_profile != settings.profile:
            _record_usage(
                recorder,
                background_tasks,
                user_id=user_id,
                dept_id=dept_id,
                client_type=client_type,
                model_name=model_name,
                prompt_tokens=0,
                completion_tokens=0,
                latency_ms=0,
                status_code=400,
            )
            return _json_error(
                400,
                f"请求形态 {route_profile} 与上游 Profile {settings.profile} 不一致，"
                "已拒绝转发（Fail-Closed）；请改用与上游 Profile 一致的端点",
            )

        # 5) 转发上游（payload 已剔除；网络层异常映射 504/502 并落账）
        try:
            result = await proxy.forward(route_profile, cleaned_payload)
        except UpstreamTimeoutError as exc:
            _record_usage(
                recorder,
                background_tasks,
                user_id=user_id,
                dept_id=dept_id,
                client_type=client_type,
                model_name=model_name,
                prompt_tokens=0,
                completion_tokens=0,
                latency_ms=exc.latency_ms,
                status_code=504,
            )
            return _json_error(504, "上游模型服务超时")
        except UpstreamProxyError as exc:
            _record_usage(
                recorder,
                background_tasks,
                user_id=user_id,
                dept_id=dept_id,
                client_type=client_type,
                model_name=model_name,
                prompt_tokens=0,
                completion_tokens=0,
                latency_ms=exc.latency_ms,
                status_code=502,
            )
            return _json_error(502, "上游模型服务连接失败")

        # 6) 用量异步落账（响应返回后执行；计量误差 <1% 属运行时指标，红线 8）
        prompt_tokens, completion_tokens = extract_usage(result.json_payload)
        _record_usage(
            recorder,
            background_tasks,
            user_id=user_id,
            dept_id=dept_id,
            client_type=client_type,
            model_name=model_name,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            latency_ms=result.latency_ms,
            status_code=result.status_code,
        )

        # 7) 透传上游响应；附剔除参数回显头（仅参数名，便于核对零参数报错）
        headers: dict[str, str] = {}
        if stripped_paths:
            headers[HEADER_STRIPPED_PARAMS] = ",".join(stripped_paths)
        return Response(
            content=result.body,
            status_code=result.status_code,
            media_type=result.content_type or "application/json",
            headers=headers,
        )

    return app


# ---------------------------------------------------------------------------
# 部署入口（uvicorn app.main:app）。
# import 即 Fail-Closed 校验：缺关键环境变量时模块加载直接失败（红线 7）。
# ---------------------------------------------------------------------------
app = create_app()
