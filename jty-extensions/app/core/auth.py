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

红线对应：
- 红线 7（仓库安全）：本文件零密钥；密钥只存在于运行时环境变量；
- 红线 6（问数与审计）：问数 / 审计路由的全部端点必须经 :func:`require_roles`。
"""

from __future__ import annotations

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


async def get_current_identity(request: Request) -> BishengIdentity:
    """FastAPI 依赖：验签并解析当前身份（§6.1 权威形态 + J6 请求时强制）。"""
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


def require_roles(*allowed_roles: str):
    """角色校验依赖工厂（契约 K3；角色键从 semantic_catalog authorized_roles 读取）。

    用法：``Depends(require_roles(*AUTHORIZED_ROLES))``；身份的 roles 与
    ``allowed_roles`` 无交集 → 403 固定中文报文。
    """

    async def _checker(
        identity: BishengIdentity = Depends(get_current_identity),
    ) -> BishengIdentity:
        if not identity.roles.intersection(allowed_roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=_MSG_FORBIDDEN,
            )
        return identity

    return _checker
