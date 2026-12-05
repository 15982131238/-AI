# -*- coding: utf-8 -*-
"""routers.smart_query —— 领导安全问数路由（Phase 1C · 分支 A · 契约 K3）。

薄挂载层：把确定性 AST 门禁（契约 K1）暴露为 HTTP 端点，**不含任何模型调用**。

端点（prefix 恰为 ``/v1/smart-query``；Nginx ``/ext-api/`` 剥前缀后即此）：

- ``POST /v1/smart-query/validate``
  body ``{"sql": "..."}`` → 经门禁后返回 ``{"ok": bool, "violations": [...],
  "safe_sql": str|null}``。确定性纯计算，不查库、不触模型；请求体非法一律
  **400 Fail-Closed**；行级权限（RLS）以院级视野豁免（``allowed_dept_ids=None``，
  见日记决策 D-1）——本端点是"预检器"，部门行级收敛由执行通道按身份强制。
- ``POST /v1/smart-query/ask``
  **预留端点**：模型（蜀道云控 DeepSeek Flash NL2SQL）未接入前恒返回
  **501 + 固定中文报文**（红线 8：严禁伪造模型调用；登记移交联调项 R6）。

鉴权（契约 K3 + 裁决 J6）：全部端点经 ``core.auth.require_roles``，允许角色键
唯一来源为 ``config/semantic_catalog.yaml`` 的 ``authorized_roles``；验签密钥
``BISHENG_JWT_SECRET`` 请求时 Fail-Closed（缺失 401 / 长度非法 500）。

模块级构建门禁单例（Fail-Closed 最大化）：语义口径文件缺失 / 损坏 / 形态不
满足契约 K2 时，``import`` 本模块即失败 → ``create_app()`` 失败 → 应用启动失败。

红线对应：
- 红线 6（问数与审计）：全部出库 SQL 必经 AST 门禁；
- 红线 7（仓库安全）：本层零密钥、非法入参一律 400；
- 红线 8（模型接入）：``ask`` 端点未接模型，恒 501 固定报文。
"""

from __future__ import annotations

import io
import json
from pathlib import Path
from typing import Any

import yaml
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse

try:  # 包内运行（uvicorn app.main:app）
    from ..core.auth import require_roles
    from ..services.sql_security_gate import GateResult, SQLSecurityGate
except ImportError:  # 平铺运行（sys.path.insert(0, 'jty-extensions/app')）
    from core.auth import require_roles
    from services.sql_security_gate import GateResult, SQLSecurityGate

#: 本路由前缀（契约 K3：必须恰为 /v1/smart-query）
ROUTER_PREFIX = "/v1/smart-query"

router = APIRouter(prefix=ROUTER_PREFIX, tags=["smart-query"])

# ---------------------------------------------------------------------------
# 语义口径文件定位与契约常量（K2）
# ---------------------------------------------------------------------------
#: 语义口径文件相对本文件位置：jty-extensions/config/semantic_catalog.yaml
CATALOG_PATH = Path(__file__).resolve().parents[2] / "config" / "semantic_catalog.yaml"

#: 语义口径契约版本（红线 6 逐字校验项）
CATALOG_VERSION = "2026.11"
#: 门禁方言（红线 6：mysql）
CATALOG_DIALECT = "mysql"
#: 强制行数上限（红线 6：LIMIT ≤ 500）
MAX_LIMIT = 500

#: ask 端点固定报文（红线 8：模型未接入，预留端点，严禁伪造模型调用）
ASK_NOT_READY_MESSAGE = (
    "自然语言问数（NL2SQL）模型尚未接入，本端点为预留端点；"
    "当前返回固定报文，不含任何模型调用结果。联调移交项：R6"
)

# ---------------------------------------------------------------------------
# 语义口径加载与门禁构建（模块级 Fail-Closed：配置损坏 = 启动失败）
# ---------------------------------------------------------------------------
def _validate_catalog(catalog: dict[str, Any]) -> None:
    """契约 K2/K4 形态校验（Fail-Closed：任一不满足即抛异常 = 加载失败）。

    Phase 1D 新增两条：
    - 「academy_only 与非空 rls_dept_column 互斥」——院级专属视图不做 RLS，
      两者并存即口径矛盾，拒绝加载；
    - ``allowed_databases`` 出现时必须是非空字符串列表（缺省/None = 门禁拒绝
      一切库限定符，方向仍为 Fail-Closed）。
    """
    if not isinstance(catalog, dict):
        raise ValueError("语义口径文件顶层必须是映射（dict）")
    if catalog.get("version") != CATALOG_VERSION:
        raise ValueError(
            f"语义口径 version 必须恰为 {CATALOG_VERSION!r}，实际 {catalog.get('version')!r}"
        )
    if catalog.get("dialect") != CATALOG_DIALECT:
        raise ValueError(
            f"语义口径 dialect 必须恰为 {CATALOG_DIALECT!r}，实际 {catalog.get('dialect')!r}"
        )
    if "allowed_databases" in catalog and catalog.get("allowed_databases") is not None:
        dbs = catalog["allowed_databases"]
        if (
            not isinstance(dbs, list)
            or not dbs
            or not all(isinstance(d, str) and d.strip() for d in dbs)
        ):
            raise ValueError(
                "语义口径 allowed_databases 必须是非空字符串列表，"
                f"实际 {dbs!r}"
            )
    allowed_views = catalog.get("allowed_views")
    if not isinstance(allowed_views, dict) or not allowed_views:
        raise ValueError("语义口径 allowed_views 必须是非空映射")
    for view_name, view_spec in allowed_views.items():
        if not isinstance(view_spec, dict):
            raise ValueError(f"视图 {view_name} 的定义必须是映射")
        if "rls_dept_column" not in view_spec:
            raise ValueError(f"视图 {view_name} 缺少 rls_dept_column")
        if not view_spec.get("pii_denylist_columns"):
            raise ValueError(f"视图 {view_name} 缺少 pii_denylist_columns")
        if view_spec.get("academy_only") and view_spec.get("rls_dept_column") is not None:
            raise ValueError(
                f"视图 {view_name} 的 academy_only 与非空 rls_dept_column 互斥"
                "（院级专属视图不做 RLS，契约 K4 Fail-Closed）"
            )


def _load_catalog() -> dict[str, Any]:
    """加载语义口径文件并做契约 K2/K4 形态校验（缺失/损坏即抛异常）。"""
    if not CATALOG_PATH.is_file():
        raise FileNotFoundError(f"语义口径文件缺失: {CATALOG_PATH}")
    with io.open(CATALOG_PATH, encoding="utf-8") as fh:
        catalog = yaml.safe_load(fh)
    _validate_catalog(catalog)
    return catalog


def _build_gate(catalog: dict[str, Any]) -> SQLSecurityGate:
    """从语义口径构建门禁：表白名单 + PII 黑名单并集 + 库名白名单 +
    院级专属表集合（契约 K1/K2/K4）。"""
    allowed_tables: dict[str, str | None] = {}
    pii_union: set[str] = set()
    academy_only_tables: set[str] = set()
    for view_name, view_spec in catalog["allowed_views"].items():
        rls_col = view_spec.get("rls_dept_column")
        allowed_tables[str(view_name)] = None if rls_col is None else str(rls_col)
        if view_spec.get("academy_only"):
            academy_only_tables.add(str(view_name))
        for col in view_spec.get("pii_denylist_columns") or []:
            pii_union.add(str(col))
    allowed_databases_raw = catalog.get("allowed_databases")
    allowed_databases = (
        {str(d) for d in allowed_databases_raw} if allowed_databases_raw else set()
    )
    return SQLSecurityGate(
        dialect=str(catalog["dialect"]),
        allowed_tables=allowed_tables,
        pii_denylist=pii_union,
        max_limit=MAX_LIMIT,
        allowed_databases=allowed_databases,
        academy_only_tables=academy_only_tables,
    )


#: 模块级门禁单例（import 期即完成口径校验，配置损坏 = 路由挂载失败 = 启动失败）
CATALOG: dict[str, Any] = _load_catalog()
#: 应用级 RBAC 角色键（契约 K3：唯一来源即语义口径 authorized_roles）
AUTHORIZED_ROLES: tuple[str, ...] = tuple(
    str(r) for r in (CATALOG.get("authorized_roles") or [])
)
if not AUTHORIZED_ROLES:
    raise ValueError("语义口径 authorized_roles 不能为空（契约 K3）")
GATE: SQLSecurityGate = _build_gate(CATALOG)


# ---------------------------------------------------------------------------
# 入参解析（Fail-Closed：任何非法形态一律 400，绝不静默纠正）
# ---------------------------------------------------------------------------
def _bad_request(message: str) -> HTTPException:
    """统一 400 错误（中文语义；不含任何敏感信息）。"""
    return HTTPException(status_code=400, detail=message)


async def _read_sql_field(request: Request) -> str:
    """读取并校验请求体 ``{"sql": str}``（非 JSON / 非对象 / 缺字段 / 非字符串 → 400）。"""
    raw = await request.body()
    if not raw:
        raise _bad_request("请求体不能为空：必须提供 {\"sql\": ...} 的 JSON 对象")
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise _bad_request(f"请求体必须是合法 JSON 对象：{type(exc).__name__}") from exc
    if not isinstance(payload, dict):
        raise _bad_request("请求体必须是 JSON 对象（dict）")
    sql_value = payload.get("sql")
    if not isinstance(sql_value, str) or not sql_value.strip():
        raise _bad_request("请求体必须包含非空字符串字段 sql")
    return sql_value


def _validate_payload(result: GateResult) -> dict[str, Any]:
    """把 :class:`GateResult` 转为契约 K3 ① 的响应形态（不含任何敏感信息）。"""
    return {
        "ok": result.ok,
        "violations": list(result.violations),
        "safe_sql": result.safe_sql,
    }


# ---------------------------------------------------------------------------
# 端点
# ---------------------------------------------------------------------------
@router.post("/validate")
async def validate_sql(
    request: Request,
    _: Any = Depends(require_roles(*AUTHORIZED_ROLES)),
) -> dict[str, Any]:
    """SQL 确定性预检（契约 K3 ①）：经 AST 门禁，零模型调用、零数据库访问。

    RLS 以院级视野豁免（``allowed_dept_ids=None``，日记决策 D-1）：本端点只
    负责"语法与安全合规"，部门行级收敛由执行通道按身份强制注入。
    """
    raw_sql = await _read_sql_field(request)
    result = GATE.validate_and_rewrite(raw_sql, allowed_dept_ids=None)
    return _validate_payload(result)


@router.post("/ask")
async def ask(
    _: Any = Depends(require_roles(*AUTHORIZED_ROLES)),
) -> JSONResponse:
    """自然语言问数预留端点（契约 K3 ②）：恒 501 + 固定中文报文（红线 8）。

    严禁在本端点伪造任何模型调用；接入 NL2SQL 模型属联调移交项 R6。
    """
    return JSONResponse(
        status_code=501,
        content={"status_code": 501, "status_message": ASK_NOT_READY_MESSAGE},
    )
