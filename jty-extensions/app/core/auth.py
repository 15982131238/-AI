# -*- coding: utf-8 -*-
"""auth —— BISHENG 同源 JWT 验签与应用级 RBAC（Phase 1C · 分支 A · 裁决 J6）。

对齐 ``docs/交通院企业AI平台实施方案.md`` §6.1 权威鉴权形态：优先读取同域
HttpOnly cookie ``access_token_cookie``（Nginx 零二次登录依赖项），次选
``Authorization: Bearer``；使用与 BISHENG 同源的 ``BISHENG_JWT_SECRET`` 验签。

**强制点裁决（J6，总控）**：``BISHENG_JWT_SECRET`` 采用**请求时 Fail-Closed**
——本模块**绝不**在 import 期 / ``create_app()`` 期读取或校验该环境变量
（import 期强制会破坏 Phase 1B 既有 env 夹具用例）；首次受保护请求到来时才
惰性读取，缺失 → 401 固定中文报文，长度非 64 位 → 500 固定中文报文（配置
错误），验签失败 → 401。部署层强制（64 位高熵注入、缺失即启动失败）由
``deploy/.env.example`` 占位 + compose 注入 + ``phase0_audit`` 断言承担。

角色键唯一来源为 ``config/semantic_catalog.yaml`` 的 ``authorized_roles``
（契约 K3）；路由侧经 :func:`require_roles` 工厂声明允许角色交集。

可注入 seam（供单测，不连真库 / 真 Redis）：
- ``app.state.jty_identity_resolver``：可选 ``callable(user_id) -> dict``，
  返回 ``{"roles": [...], "dept_ids": [...]}``，存在时**覆盖** JWT payload 中的
  ``roles`` / ``dept_ids`` 声明（部署期接组织库 / Redis 复核的唯一挂点）；
  未注入时直接信任 payload 声明（本批静态可测边界，部署期接管登记为移交项）。

早拒绝排空（批次 20261210-2100-deploy-smoke · J38）：
**服务端在读完请求体之前应答并关闭连接**时，操作系统按 TCP 行为对「仍有未读数据
残留」的套接字发 RST（复位）而不是 FIN（正常关闭），发送缓冲里已经写好的 401 / 403
响应随连接一起丢弃——客户端收到的是连接复位错误而不是状态码。实测（Windows 回环，
未修复状态，各 200 次）：带请求体的未登录请求约 14~17% 概率连接复位，不带请求体
则 0%。这是基线既有缺陷：问数路由自 Phase 1C 起即「鉴权先于读体」，成员路由在
R-C1 次序修复后同样落到这一列。

因此本模块在**早拒绝**（401 / 403 / 密钥配置错误的 500）抛出之前，先**尽力排空**
尚未读取的原始请求体：只逐块丢弃原始字节，**不解析、不回显、不缓存**（不触发
multipart 解析，不扩大未鉴权请求的攻击面）。排空只是尽力而为——断连、超时、超限
或任何其它异常一律吞掉，**照常抛原异常**（Fail-Closed：鉴权判定、状态码与中文
报文不因排空而改变）。排空有两个上限（见 :data:`DRAIN_MAX_BYTES` 与
:data:`DRAIN_TIMEOUT_SECONDS`）：字节上限防大包占用内存，超时上限防「客户端一直
不发完」把工作线程挂住。代价：早拒绝的响应会等排空结束才发出（未登录客户端可用
慢速上传占用连接至多一个超时窗口）。

红线对应：
- 红线 7（仓库安全）：本文件零密钥；密钥只存在于运行时环境变量；
- 红线 6（问数与审计）：问数 / 审计路由的全部端点必须经 :func:`require_roles`。
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass, field
from typing import Any, Callable

import jwt
from fastapi import Depends, HTTPException, Request, status

# ---------------------------------------------------------------------------
# 环境变量名与常量（值均为"名字字符串"，非任何密钥本体）
# ---------------------------------------------------------------------------
#: 与 BISHENG 同源的 JWT 验签密钥环境变量名（deploy/.env.example 已有占位）
ENV_NAME_JWT = "BISHENG_JWT_SECRET"
#: JWT 算法环境变量名（缺省 HS256，与 BISHENG v3.0.2 一致）
ENV_NAME_JWT_ALG = "BISHENG_JWT_ALG"
#: 默认验签算法（红线 7：HS256 + 64 位高熵密钥）
DEFAULT_JWT_ALG = "HS256"
#: 密钥长度红线（红线 7 逐字：64 位高熵注入；不满足按配置错误处理）
REQUIRED_SECRET_LENGTH = 64
#: BISHENG 同域登录态 cookie 名（§6.1 权威形态）
ACCESS_TOKEN_COOKIE = "access_token_cookie"
#: Bearer 前缀
_BEARER_PREFIX = "Bearer "

# ---------------------------------------------------------------------------
# 早拒绝排空的两个上限（经验阈值；调参入口即本两个常量，回退路径为改回 4 MiB / 5 秒）
# ---------------------------------------------------------------------------
#: 早拒绝前排空未读请求体的**字节上限**：超过即停止排空（其余字节留在套接字里，
#: 此时连接仍可能以 RST 结束——登记为部署机复验项）。取 4 MiB 的理由：成员管理
#: 的导入文件上限是 1 MiB（``services.member_import.MAX_UPLOAD_BYTES``），4 MiB
#: 留出三倍余量即可覆盖正常业务体量，同时把「未登录慢速上传」占用的内存钉在
#: 有限范围内（排空是逐块丢弃，不整包缓存）。
DRAIN_MAX_BYTES = 4 * 1024 * 1024
#: 早拒绝前排空未读请求体的**超时上限**（秒）：客户端一直不发完请求体时，
#: 排空到点即放弃并照常拒绝。取 5 秒的理由：与部署侧 nginx 的
#: ``client_body_timeout``（默认 60 秒）相比足够短，保证「拒绝」这一结论不会被
#: 无限拖后；与同机其它门禁的优雅关闭上限（5 秒）取同一量级，便于统一运维预期。
DRAIN_TIMEOUT_SECONDS = 5.0

# 固定中文报文（Fail-Closed，绝不回显密钥内容/长度/堆栈等敏感信息）
_MSG_SECRET_MISSING = "服务未配置登录态验签密钥，拒绝处理本次请求"
_MSG_SECRET_BAD_LENGTH = "登录态验签密钥配置不合法（须为 64 位高熵字符串），已拒绝处理"
_MSG_NO_TOKEN = "未登录或会话已失效"
_MSG_BAD_TOKEN = "令牌验签失败，请重新登录"
_MSG_PAYLOAD_INCOMPLETE = "令牌缺少必要的身份声明"
_MSG_FORBIDDEN = "无权访问该专属应用"


class AuthConfigError(RuntimeError):
    """验签密钥配置错误（长度/形态不满足红线 7；请求期映射为 500 固定报文）。"""


@dataclass
class BishengIdentity:
    """经验签的用户身份（§6.1 权威形态；roles/dept_ids 供 RBAC 与 RLS 使用）。"""

    user_id: int
    user_name: str
    tenant_id: int
    dept_ids: list[int] = field(default_factory=list)
    roles: set[str] = field(default_factory=set)


def _load_jwt_secret() -> str:
    """请求时惰性读取并校验验签密钥（J6 Fail-Closed 唯一定位点）。

    - 环境变量缺失/为空 → ``HTTPException(401)`` 固定中文报文（对未认证调用方
      不泄露服务器配置状态）；
    - 长度 != 64 → ``AuthConfigError``（由本模块异常处理器映射为 500 固定报文）。
    """
    secret = os.environ.get(ENV_NAME_JWT)
    if not secret:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_MSG_SECRET_MISSING,
        )
    if len(secret) != REQUIRED_SECRET_LENGTH:
        # 配置错误（红线 7：64 位高熵注入）；以领域异常承载，映射职责在下方装饰器
        raise AuthConfigError(_MSG_SECRET_BAD_LENGTH)
    return secret


def _resolve_identity_claims(
    request: Request, user_id: int, payload: dict[str, Any]
) -> tuple[set[str], list[int]]:
    """解析角色与部门范围：app.state resolver seam 优先，否则信任 JWT 声明。"""
    resolver: Callable[[int], dict[str, Any]] | None = getattr(
        request.app.state, "jty_identity_resolver", None
    )
    if resolver is not None:
        claims = resolver(user_id) or {}
        raw_roles = claims.get("roles") or []
        raw_depts = claims.get("dept_ids") or []
    else:
        raw_roles = payload.get("roles") or []
        raw_depts = payload.get("dept_ids") or []
    roles = {str(r) for r in raw_roles}
    dept_ids = [int(d) for d in raw_depts]
    return roles, dept_ids


def _auth_config_error_handler(exc: AuthConfigError) -> HTTPException:
    """把密钥配置错误映射为 500 固定中文报文（不回显任何密钥相关信息）。"""
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=str(exc),
    )


async def _drain_request_body(request: Request | None) -> None:
    """尽力排空尚未读取的原始请求体（早拒绝路径专用；见模块 docstring）。

    规则：

    - **只丢弃原始字节**：逐块读取后立即丢弃，**不解析、不回显、不整包缓存**
      （因此不会对未鉴权请求做 multipart 解析，不扩大攻击面）；
    - **字节上限** :data:`DRAIN_MAX_BYTES`：累计读到的字节数到上限即停止；
    - **超时上限** :data:`DRAIN_TIMEOUT_SECONDS`：用剩余时间做每次读取的超时，
      到点即停止；
    - **任何普通异常都吞掉**：断连（``ClientDisconnect`` / ``http.disconnect``）、
      超时、超限、以及其它 ``Exception`` 族异常，一律不影响调用方——排空只是
      尽力而为，调用方照常抛原异常（Fail-Closed）；
    - **BaseException 族不吞**：``asyncio.CancelledError``（Python 3.8+ 起归入
      ``BaseException``）由读取路径上的显式 ``raise`` 守卫原样传播——任务被取消
      （例如服务关闭或上层取消请求任务）时排空立即停止，调用方看到的是取消，
      而不是被替换掉的拒绝结论（吞掉取消会让「任务已取消」这一事实丢失）；
      ``GeneratorExit`` / ``SystemExit`` / ``KeyboardInterrupt`` 等
      ``BaseException`` 族同样**原样向外传播**，不再被吞（只吞普通异常族，
      与「排空只是尽力而为」语义兼容）；
    - **不遗留挂起的 receive**：无论何种退出路径都关闭异步生成器。

    :param request: 当前请求；``None``（无请求上下文，例如被直接当普通函数调用）
        时直接返回。
    """
    if request is None:
        return
    try:
        stream = request.stream()
    except Exception:
        # 连生成器都拿不到（例如请求体已被消费）——放弃排空，不影响拒绝结论
        return
    loop = asyncio.get_running_loop()
    deadline = loop.time() + DRAIN_TIMEOUT_SECONDS
    total = 0
    try:
        while True:
            remaining = deadline - loop.time()
            if remaining <= 0:
                break
            try:
                chunk = await asyncio.wait_for(stream.__anext__(), timeout=remaining)
            except StopAsyncIteration:
                break
            except asyncio.CancelledError:
                # 取消必须原样传播（既不吞掉，也不转成拒绝结论）
                raise
            except Exception:
                # 断连 / 超时 / 其它普通异常：一律吞掉（排空只是尽力而为）。
                # BaseException 族（GeneratorExit / SystemExit / KeyboardInterrupt）
                # 不再被吞，原样向外传播；CancelledError 虽在 3.8+ 属 BaseException，
                # 但已由上方显式 raise 守卫先行原样传播，不会落到这里。
                break
            total += len(chunk)
            if total >= DRAIN_MAX_BYTES:
                break
    finally:
        try:
            await stream.aclose()
        except asyncio.CancelledError:
            # 关闭生成器时再次收到取消：同样原样传播
            raise
        except Exception:
            # 关闭生成器的普通失败吞掉（排空只是尽力而为）；BaseException 族
            # （含 GeneratorExit / SystemExit / KeyboardInterrupt）不再被吞，
            # 原样向外传播。
            pass


async def _resolve_current_identity(request: Request) -> BishengIdentity:
    """验签并解析当前身份（:func:`get_current_identity` 的实现体，逻辑一字未改）。

    单独拆出是为了让对外的依赖函数在**早拒绝**前有机会排空未读请求体
    （见 :func:`_drain_request_body`），而本函数的鉴权判定与固定中文报文
    保持与拆分前逐字一致。
    """
    # -- 1) 取 token：cookie 优先，次选 Bearer（零二次登录依赖形态）---------
    token = request.cookies.get(ACCESS_TOKEN_COOKIE)
    if not token:
        auth_header = request.headers.get("Authorization", "")
        if auth_header.startswith(_BEARER_PREFIX):
            token = auth_header[len(_BEARER_PREFIX):].strip()
    if not token:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=_MSG_NO_TOKEN)

    # -- 2) 请求时惰性读密钥（J6：缺失 401 / 长度非法按配置错误 500）---------
    try:
        secret = _load_jwt_secret()
    except AuthConfigError as exc:
        raise _auth_config_error_handler(exc) from exc

    alg = os.environ.get(ENV_NAME_JWT_ALG) or DEFAULT_JWT_ALG

    # -- 3) 验签（任何 PyJWT 异常一律 401 固定报文，不回显内部细节）----------
    try:
        payload = jwt.decode(token, secret, algorithms=[alg])
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_MSG_BAD_TOKEN,
        ) from exc

    # -- 4) 身份声明完整性（Fail-Closed：缺 user_id 直接 401）----------------
    raw_user_id = payload.get("user_id")
    if raw_user_id is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=_MSG_PAYLOAD_INCOMPLETE,
        )

    user_id = int(raw_user_id)
    roles, dept_ids = _resolve_identity_claims(request, user_id, payload)

    return BishengIdentity(
        user_id=user_id,
        user_name=str(payload.get("user_name", "")),
        tenant_id=int(payload.get("tenant_id", 1)),
        dept_ids=dept_ids,
        roles=roles,
    )


async def get_current_identity(request: Request) -> BishengIdentity:
    """FastAPI 依赖：验签并解析当前身份（§6.1 权威形态 + J6 请求时强制）。

    早拒绝（401 / 密钥配置错误的 500）时**先尽力排空未读的原始请求体**再抛原
    异常（见 :func:`_drain_request_body` 与模块 docstring 的「早拒绝排空」一节）：
    服务端带未读体关闭连接时，操作系统按 TCP 行为发 RST，客户端会收到连接复位
    而不是状态码——排空正是为了消除这一层传输层故障。
    """
    try:
        return await _resolve_current_identity(request)
    except HTTPException:
        await _drain_request_body(request)
        raise


def require_roles(*allowed_roles: str):
    """角色校验依赖工厂（契约 K3；角色键从 semantic_catalog authorized_roles 读取）。

    用法：``Depends(require_roles(*AUTHORIZED_ROLES))``；身份的 roles 与
    ``allowed_roles`` 无交集 → 403 固定中文报文。

    403 早拒绝同样先排空未读请求体（理由同 :func:`get_current_identity`）。
    ``request`` 形参带默认值 ``None``，是为了兼容「把 ``_checker`` 当普通协程
    直接调用」的既有用法（此时没有请求上下文，排空直接跳过）；FastAPI 侧按
    ``Request`` 类型注入真实请求对象。
    """

    async def _checker(
        identity: BishengIdentity = Depends(get_current_identity),
        request: Request = None,  # type: ignore[assignment] - FastAPI 按 Request 类型注入
    ) -> BishengIdentity:
        if not identity.roles.intersection(allowed_roles):
            await _drain_request_body(request)
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=_MSG_FORBIDDEN,
            )
        return identity

    return _checker
