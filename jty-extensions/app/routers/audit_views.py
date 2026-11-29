# -*- coding: utf-8 -*-
"""routers.audit_views —— 运营审计只读视图路由（Phase 1C · 分支 A · 契约 K3 ③）。

薄挂载层：把只读审计视图数据暴露给蓝白运营看板（apps/ops-dashboard-ui），
**不连任何真库**——数据一律经 ``app.state.audit_view_fetcher`` 注入的取数
seam 供给（部署期接只读账号 ``jty_audit_ro``；单测用 stub）。

端点（prefix 恰为 ``/v1/audit``；Nginx ``/ext-api/`` 剥前缀后即此）：

- ``GET /v1/audit/views/{view_name}``
  ``view_name`` 仅允许 4 个审计只读视图（宪法红线 6 白名单枚举），非法值
  **404**；响应形态 ``{"columns": [...], "rows": [...], "truncated": bool}``。
  响应体封顶 **256KiB**（红线 6）：超限时逐行截断并置 ``truncated=true``，
  绝不放大响应体。数据源 seam 未注入 → **503** 固定中文报文（Fail-Closed，
  严禁静默连库）。

鉴权（契约 K3 + 裁决 J6）：经 ``core.auth.require_roles``，允许角色键唯一
来源为 ``config/semantic_catalog.yaml`` 的 ``authorized_roles``。

红线对应：
- 红线 6（问数与审计）：只读视图 + 256KiB 响应封顶；10 秒查询超时由取数
  seam 实现方承担（部署期联调项 R4，本层在 fetcher 契约注释中固化）；
- 红线 7（仓库安全）：本层零密钥、零内网地址、不连真库。
"""

from __future__ import annotations

import json
from typing import Any, Callable

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response

try:  # 包内运行（uvicorn app.main:app）
    from ..core.auth import require_roles
    from .smart_query import AUTHORIZED_ROLES
except ImportError:  # 平铺运行（sys.path.insert(0, 'jty-extensions/app')）
    from core.auth import require_roles
    from routers.smart_query import AUTHORIZED_ROLES

#: 本路由前缀（契约 K3：必须恰为 /v1/audit）
ROUTER_PREFIX = "/v1/audit"

router = APIRouter(prefix=ROUTER_PREFIX, tags=["audit-views"])

# ---------------------------------------------------------------------------
# 审计视图白名单（宪法红线 6 逐字 4 个；与 deploy/sql 03 号文件一一对应）
# ---------------------------------------------------------------------------
AUDIT_VIEW_NAMES: tuple[str, ...] = (
    "v_jty_daily_chat_metrics",
    "v_jty_dept_token_usage",
    "v_jty_kb_asset_summary",
    "v_jty_audit_events",
)
#: 非法视图名的统一 404 报文（不回显任何内部信息）
_MSG_VIEW_NOT_FOUND = "请求的审计视图不存在"

#: 取数 seam 在 app.state 上的注入键名（部署期由 compose/启动脚本注入）
FETCHER_ATTR = "audit_view_fetcher"

#: 响应体封顶（红线 6 逐字：256KiB）
MAX_RESPONSE_BYTES = 256 * 1024

#: 取数 seam 未注入时的固定报文（Fail-Closed：严禁静默连库）
_MSG_FETCHER_MISSING = "审计数据源尚未配置，拒绝处理本次请求（部署期注入 audit_view_fetcher）"

#: 取数 seam 返回形态违规时的固定报文
_MSG_FETCHER_BAD_SHAPE = "审计数据源返回形态不符合契约（columns/rows/truncated）"

#: fetcher 契约（部署期实现方必须遵守，10 秒查询超时属实现方职责 / 联调项 R4）：
#   fetcher(view_name: str) -> {"columns": list[str], "rows": list[dict],
#                               "truncated": bool}
#   实现方须使用只读账号 jty_audit_ro 且单查询超时 ≤ 10 秒。


def _get_fetcher(request: Request) -> Callable[[str], dict[str, Any]]:
    """读取 app.state 注入的取数 seam；未注入 → 503 固定中文报文（Fail-Closed）。"""
    fetcher = getattr(request.app.state, FETCHER_ATTR, None)
    if fetcher is None or not callable(fetcher):
        raise HTTPException(status_code=503, detail=_MSG_FETCHER_MISSING)
    return fetcher


def _validate_fetcher_payload(payload: Any) -> tuple[list[str], list[dict[str, Any]], bool]:
    """校验 seam 返回形态（契约违规 → 500 固定报文，绝不带病放大响应）。"""
    if not isinstance(payload, dict):
        raise HTTPException(status_code=500, detail=_MSG_FETCHER_BAD_SHAPE)
    columns = payload.get("columns")
    rows = payload.get("rows")
    truncated = payload.get("truncated")
    if not isinstance(columns, list) or not all(isinstance(c, str) for c in columns):
        raise HTTPException(status_code=500, detail=_MSG_FETCHER_BAD_SHAPE)
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise HTTPException(status_code=500, detail=_MSG_FETCHER_BAD_SHAPE)
    if not isinstance(truncated, bool):
        raise HTTPException(status_code=500, detail=_MSG_FETCHER_BAD_SHAPE)
    return columns, rows, truncated


def _render_capped(columns: list[str], rows: list[dict[str, Any]], truncated: bool) -> bytes:
    """按 256KiB 封顶渲染响应体：超限逐行弹出末行直至合规（红线 6）。

    极端情形：行清空后仍超限（columns 本身超限，数据源契约违规）→ 500
    Fail-Closed，绝不输出超封顶响应体。
    """
    while True:
        body = json.dumps(
            {"columns": columns, "rows": rows, "truncated": truncated},
            ensure_ascii=False,
        ).encode("utf-8")
        if len(body) <= MAX_RESPONSE_BYTES:
            return body
        if not rows:
            raise HTTPException(
                status_code=500,
                detail="审计数据源返回的列定义超出响应封顶，已拒绝输出",
            )
        rows = rows[:-1]
        truncated = True


@router.get("/views/{view_name}")
async def get_audit_view(
    view_name: str,
    request: Request,
    _: Any = Depends(require_roles(*AUTHORIZED_ROLES)),
) -> Response:
    """读取一个审计只读视图的快照（契约 K3 ③；白名单外 404）。

    角色键自 ``semantic_catalog.yaml`` 的 ``authorized_roles`` 统一读取
    （经 ``routers.smart_query`` 的模块级加载，唯一来源，契约 K3）。
    """
    # 白名单枚举（Fail-Closed：非法值 404，绝不回显内部视图清单）
    if view_name not in AUDIT_VIEW_NAMES:
        raise HTTPException(status_code=404, detail=_MSG_VIEW_NOT_FOUND)

    fetcher = _get_fetcher(request)
    payload = fetcher(view_name)
    columns, rows, truncated = _validate_fetcher_payload(payload)
    body = _render_capped(columns, rows, truncated)
    return Response(content=body, media_type="application/json")
