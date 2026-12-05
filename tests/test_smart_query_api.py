# -*- coding: utf-8 -*-
"""tests/test_smart_query_api.py —— 问数路由 API 用例（Phase 1C · 分支 A · 契约 K3 ①②）。

验收覆盖（派单 A1 + J6 自测请求时 401 要求）：
- **鉴权矩阵**：无 token → 401；未配置密钥 → 401；密钥长度非法 → 500；
  错误签名 → 401；无授权角色 → 403；合法身份 → 200/501；
- **validate 端点**（契约 K3 ①）：合法 SQL → ``{ok, violations, safe_sql}``
  确定性放行；违规 SQL → 200 + ``ok=false`` + violations 非空（预检器不 500）；
  请求体非法（非 JSON / 非对象 / 缺 sql / 空 sql / sql 非字符串）→ 400；
- **ask 端点**（契约 K3 ②）：模型未接入 → 恒 501 + 固定中文报文（红线 8：
  严禁伪造模型调用）；未鉴权 → 401（鉴权先于 501）。

导入纪律：main 以唯一私有名 ``jty_smart_query_main`` 加载；routers 为本仓专有
包名平铺导入。全部数据 100% 脱敏合成。
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import sys
import types
from pathlib import Path

import jwt
import pytest
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# 路径与模块加载（与 conftest 统一注入点一致）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = (REPO_ROOT / "jty-extensions" / "app").resolve()
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

_MAIN_MODULE_NAME = "jty_smart_query_main"

#: 环境变量名常量取自 proxy 模块（避免在本文件内出现"名 = 字面密钥"形态）
from jty_model_proxy import (  # noqa: E402
    ENV_API_KEY,
    ENV_UPSTREAM_BASE_URL,
    ENV_UPSTREAM_PROFILE,
)

#: 契约 K3 的 prefix 字面量（逐字断言）
SQ_ROUTER_PREFIX = "/v1/smart-query"
AUDIT_ROUTER_PREFIX = "/v1/audit"

SYNTHETIC_BASE_URL = "https://kb-gateway.synthetic.invalid/v1"


def _synthetic_jwt_secret() -> str:
    """64 字符合成验签密钥（运行时拼接）。"""
    return "jty-sq-synthetic-key-" + "0f1e2d3c4b5a6978" * 2 + "a7b8c9d0e1f"
    # 长度 = 21 + 32 + 11 = 64


# 防呆：立即校验长度（若拼接错误立即暴露，而非运行到用例深处）
_SECRET = _synthetic_jwt_secret()
assert len(_SECRET) == 64, f"合成密钥长度必须为 64，实际 {len(_SECRET)}"


def _issue(payload: dict, secret: str) -> str:
    return jwt.encode(payload, secret, algorithm="HS256")


#: 合成身份（leader_academy 在 semantic_catalog authorized_roles 中）
LEADER_PAYLOAD = {
    "user_id": 7,
    "user_name": "合成院领导",
    "tenant_id": 1,
    "roles": ["leader_academy"],
    "dept_ids": [3, 7],
}
#: 合成无授权角色身份（employee 不在 authorized_roles）
EMPLOYEE_PAYLOAD = {
    "user_id": 8,
    "user_name": "合成普通员工",
    "tenant_id": 1,
    "roles": ["employee"],
    "dept_ids": [3],
}


def _load_main_module() -> types.ModuleType:
    """以唯一私有模块名加载 main（模块级 create_app() 需先备好合成 env）。"""
    os.environ[ENV_UPSTREAM_BASE_URL] = SYNTHETIC_BASE_URL
    os.environ[ENV_API_KEY] = "sk-synthetic-" + "3f9a2b" * 8
    os.environ[ENV_UPSTREAM_PROFILE] = "responses"
    spec = importlib.util.spec_from_file_location(_MAIN_MODULE_NAME, str(APP_DIR / "main.py"))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MAIN_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def main_module() -> types.ModuleType:
    """main 模块（模块级夹具，全组用例共用一次加载）。"""
    return _load_main_module()


@pytest.fixture
def client(main_module: types.ModuleType):
    """问数路由测试客户端（create_app 全新实例，密钥环境由用例自行控制）。"""
    app = main_module.create_app()
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def auth_env(monkeypatch: pytest.MonkeyPatch) -> str:
    """注入 64 位合成密钥（monkeypatch 自动还原），返回密钥供签发 token。"""
    monkeypatch.setenv("BISHENG_JWT_SECRET", _SECRET)
    return _SECRET


def _cookie(value: str) -> dict[str, str]:
    return {"cookies": {"access_token_cookie": value}}


# ---------------------------------------------------------------------------
# prefix 字面量（契约 K3）
# ---------------------------------------------------------------------------
def test_smart_query_router_prefix_is_literal() -> None:
    """prefix 逐字等于 /v1/smart-query（Nginx /ext-api/ 剥前缀后即此）。"""
    module = importlib.import_module("routers.smart_query")
    assert module.ROUTER_PREFIX == SQ_ROUTER_PREFIX
    assert module.router.prefix == SQ_ROUTER_PREFIX


def test_new_routers_are_mounted(main_module: types.ModuleType) -> None:
    """create_app 后两条 Phase 1C 路由已真实挂载。"""
    app = main_module.create_app()
    paths = {route.path for route in app.routes}
    assert {"/v1/smart-query/validate", "/v1/smart-query/ask", "/v1/audit/views/{view_name}"} <= paths


# ---------------------------------------------------------------------------
# 鉴权矩阵（J6：请求时 Fail-Closed）
# ---------------------------------------------------------------------------
def test_validate_without_any_token_returns_401(client: TestClient) -> None:
    """无 token → 401（鉴权强制点在先）。"""
    response = client.post(f"{SQ_ROUTER_PREFIX}/validate", json={"sql": "SELECT 1"})
    assert response.status_code == 401, response.text


def test_validate_without_secret_env_returns_401(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """J6 核心用例：不设 BISHENG_JWT_SECRET 时应用可运行，但受保护请求 401。"""
    monkeypatch.delenv("BISHENG_JWT_SECRET", raising=False)
    token = _issue(LEADER_PAYLOAD, _SECRET)  # token 本身合法，但服务端无密钥可验
    response = client.post(
        f"{SQ_ROUTER_PREFIX}/validate", json={"sql": "SELECT 1"}, **_cookie(token)
    )
    assert response.status_code == 401, response.text
    assert response.json()["detail"] == "服务未配置登录态验签密钥，拒绝处理本次请求"


def test_validate_with_bad_length_secret_returns_500(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """密钥长度非法 → 500 配置错误固定报文（红线 7）。"""
    monkeypatch.setenv("BISHENG_JWT_SECRET", "x" * 63)
    token = _issue(LEADER_PAYLOAD, _SECRET)
    response = client.post(
        f"{SQ_ROUTER_PREFIX}/validate", json={"sql": "SELECT 1"}, **_cookie(token)
    )
    assert response.status_code == 500, response.text
    assert "64 位" in response.json()["detail"]


def test_validate_with_forged_token_returns_401(
    client: TestClient, auth_env: str
) -> None:
    """错误密钥签发 → 401 固定报文。"""
    forged = _issue(LEADER_PAYLOAD, "jty-sq-synthetic-key-" + "ffff" * 15)  # 非服务端密钥
    response = client.post(
        f"{SQ_ROUTER_PREFIX}/validate", json={"sql": "SELECT 1"}, **_cookie(forged)
    )
    assert response.status_code == 401, response.text


def test_validate_with_unauthorized_role_returns_403(
    client: TestClient, auth_env: str
) -> None:
    """无授权角色（employee）→ 403 固定报文（契约 K3）。"""
    token = _issue(EMPLOYEE_PAYLOAD, auth_env)
    response = client.post(
        f"{SQ_ROUTER_PREFIX}/validate", json={"sql": "SELECT 1"}, **_cookie(token)
    )
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "无权访问该专属应用"


# ---------------------------------------------------------------------------
# 契约 K3 ①：validate 端点（确定性，经门禁）
# ---------------------------------------------------------------------------
def test_validate_legal_sql_returns_contract_shape(
    client: TestClient, auth_env: str
) -> None:
    """合法 SQL → 200 且响应恰为 {ok, violations, safe_sql} 三键。"""
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.post(
        f"{SQ_ROUTER_PREFIX}/validate",
        json={"sql": "SELECT dept_id, COUNT(*) AS cnt FROM v_jty_contract_summary GROUP BY dept_id"},
        **_cookie(token),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == {"ok", "violations", "safe_sql"}
    assert data["ok"] is True
    assert data["violations"] == []
    assert isinstance(data["safe_sql"], str) and data["safe_sql"]
    assert data["safe_sql"].lower().endswith("limit 500")


def test_validate_violation_sql_returns_200_with_violations(
    client: TestClient, auth_env: str
) -> None:
    """违规 SQL → 200 + ok=false + violations 非空 + safe_sql 为 null（预检器语义）。"""
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.post(
        f"{SQ_ROUTER_PREFIX}/validate",
        json={"sql": "SELECT * FROM mysql.user"},
        **_cookie(token),
    )
    assert response.status_code == 200, response.text
    data = response.json()
    assert data["ok"] is False
    assert data["safe_sql"] is None
    assert data["violations"], "违规样本必须给出违规原因"
    codes = {v.split(":", 1)[0] for v in data["violations"]}
    assert {"E_SELECT_STAR", "E_UNAUTHORIZED_TABLE"} <= codes


def test_validate_dangerous_function_reports_code(
    client: TestClient, auth_env: str
) -> None:
    """危险函数 → violations 含 E_DANGEROUS_FUNC 码。"""
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.post(
        f"{SQ_ROUTER_PREFIX}/validate",
        json={"sql": "SELECT SLEEP(10) FROM v_jty_audit_events"},
        **_cookie(token),
    )
    assert response.status_code == 200, response.text
    codes = {v.split(":", 1)[0] for v in response.json()["violations"]}
    assert "E_DANGEROUS_FUNC" in codes


@pytest.mark.parametrize(
    "raw_body",
    [
        pytest.param(b"not-json", id="非 JSON"),
        pytest.param(b"[1, 2, 3]", id="非对象（数组）"),
        pytest.param(b'"just-a-string"', id="非对象（标量）"),
        pytest.param(b"", id="空体"),
        pytest.param(b"{}", id="缺 sql 字段"),
        pytest.param(b'{"sql": 123}', id="sql 非字符串"),
        pytest.param(b'{"sql": "   "}', id="sql 空白"),
    ],
)
def test_validate_invalid_body_returns_400(
    client: TestClient, auth_env: str, raw_body: bytes
) -> None:
    """请求体非法一律 400 Fail-Closed（绝不静默纠正）。"""
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.post(
        f"{SQ_ROUTER_PREFIX}/validate",
        content=raw_body,
        headers={"content-type": "application/json", "cookie": f"access_token_cookie={token}"},
    )
    assert response.status_code == 400, response.text


# ---------------------------------------------------------------------------
# 契约 K3 ②：ask 端点（预留，恒 501 固定报文）
# ---------------------------------------------------------------------------
def test_ask_returns_501_fixed_payload(client: TestClient, auth_env: str) -> None:
    """模型未接入 → 501 + 固定中文报文（红线 8：绝不伪造模型调用）。"""
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.post(
        f"{SQ_ROUTER_PREFIX}/ask", json={"question": "（合成）本月新签合同额"}, **_cookie(token)
    )
    assert response.status_code == 501, response.text
    data = response.json()
    assert data["status_code"] == 501
    assert "尚未接入" in data["status_message"]


def test_ask_without_token_returns_401(client: TestClient) -> None:
    """ask 未鉴权 → 401（鉴权先于 501，Fail-Closed 次序）。"""
    response = client.post(f"{SQ_ROUTER_PREFIX}/ask", json={"question": "x"})
    assert response.status_code == 401, response.text


def test_validate_does_not_touch_database(client: TestClient, auth_env: str) -> None:
    """validate 为确定性纯计算：无 fetcher/无数据库注入时依然可用（契约 ①）。"""
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.post(
        f"{SQ_ROUTER_PREFIX}/validate",
        json={"sql": "SELECT 1"},
        **_cookie(token),
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True


# ---------------------------------------------------------------------------
# Phase 1D 契约 K4：_build_gate 组装口径（库名白名单 + 院级专属表集合）
# ---------------------------------------------------------------------------
K4_AUDIT_VIEWS = {
    "v_jty_daily_chat_metrics",
    "v_jty_dept_token_usage",
    "v_jty_kb_asset_summary",
    "v_jty_audit_events",
}


def test_build_gate_assembles_allowed_databases_from_catalog() -> None:
    """组装口径 ①：GATE.allowed_databases == {'bisheng'}（catalog 顶层小写归一）。"""
    module = importlib.import_module("routers.smart_query")
    assert module.GATE.allowed_databases == {"bisheng"}


def test_build_gate_assembles_academy_only_tables_from_catalog() -> None:
    """组装口径 ②：GATE.academy_only_tables 恰为四个审计视图（裁决 J2）。"""
    module = importlib.import_module("routers.smart_query")
    assert set(module.GATE.academy_only_tables) == K4_AUDIT_VIEWS


def test_build_gate_rls_column_none_for_academy_views() -> None:
    """组装口径 ③：院级专属视图在 allowed_tables 中 RLS 列为 None（不参与改写）。"""
    module = importlib.import_module("routers.smart_query")
    for view in K4_AUDIT_VIEWS:
        assert module.GATE.allowed_tables[view] is None, view


def test_build_gate_accepts_qualified_table_and_rejects_other_db() -> None:
    """组装口径 ④（行为联动）：bisheng 前缀放行、other_db 前缀拒绝。"""
    module = importlib.import_module("routers.smart_query")
    ok_result = module.GATE.validate_and_rewrite(
        "SELECT dept_id FROM bisheng.v_jty_contract_summary", allowed_dept_ids=None
    )
    assert ok_result.ok is True, ok_result.violations
    bad_result = module.GATE.validate_and_rewrite(
        "SELECT dept_id FROM other_db.v_jty_contract_summary", allowed_dept_ids=None
    )
    assert bad_result.ok is False
    assert bad_result.safe_sql is None
    codes = {v.split(":", 1)[0] for v in bad_result.violations}
    assert "E_UNAUTHORIZED_TABLE" in codes


def test_build_gate_rejects_restricted_scope_on_academy_view() -> None:
    """组装口径 ⑤（行为联动）：受限视野查审计视图 → E_ACADEMY_ONLY_TABLE。"""
    module = importlib.import_module("routers.smart_query")
    result = module.GATE.validate_and_rewrite(
        "SELECT dept_id FROM v_jty_audit_events", allowed_dept_ids=[3]
    )
    assert result.ok is False
    assert result.safe_sql is None
    codes = {v.split(":", 1)[0] for v in result.violations}
    assert "E_ACADEMY_ONLY_TABLE" in codes


def test_build_gate_synthetic_catalog_assembly() -> None:
    """组装口径 ⑥：合成口径 dict 直喂 _build_gate → 三集合逐一正确（纯函数口径）。"""
    module = importlib.import_module("routers.smart_query")
    synthetic_catalog = {
        "dialect": "mysql",
        "allowed_databases": ["synthdb"],
        "allowed_views": {
            "v_synth_biz": {
                "rls_dept_column": "dept_id",
                "pii_denylist_columns": ["synth_pii_a"],
            },
            "v_synth_academy": {
                "rls_dept_column": None,
                "academy_only": True,
                "pii_denylist_columns": ["synth_pii_b"],
            },
        },
    }
    gate = module._build_gate(synthetic_catalog)
    assert gate.allowed_databases == {"synthdb"}
    assert set(gate.academy_only_tables) == {"v_synth_academy"}
    assert gate.allowed_tables == {"v_synth_biz": "dept_id", "v_synth_academy": None}
    assert gate.pii_denylist == {"synth_pii_a", "synth_pii_b"}


def test_build_gate_empty_allowed_databases_fail_closed() -> None:
    """组装口径 ⑦（Fail-Closed）：catalog 无 allowed_databases → 门禁拒绝一切库限定符。"""
    module = importlib.import_module("routers.smart_query")
    synthetic_catalog = {
        "dialect": "mysql",
        "allowed_views": {
            "v_synth_biz": {
                "rls_dept_column": "dept_id",
                "pii_denylist_columns": ["synth_pii_a"],
            },
        },
    }
    gate = module._build_gate(synthetic_catalog)
    result = gate.validate_and_rewrite(
        "SELECT dept_id FROM anydb.v_synth_biz", allowed_dept_ids=None
    )
    assert result.ok is False
    assert result.safe_sql is None
    codes = {v.split(":", 1)[0] for v in result.violations}
    assert "E_UNAUTHORIZED_TABLE" in codes
