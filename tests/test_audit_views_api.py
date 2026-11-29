# -*- coding: utf-8 -*-
"""tests/test_audit_views_api.py —— 审计视图路由 API 用例（Phase 1C · 分支 A · 契约 K3 ③）。

验收覆盖：
- **白名单枚举**（宪法红线 6）：``view_name`` 仅允许 4 个审计视图，非法 → 404；
- **数据 seam**：数据一律经 ``app.state.audit_view_fetcher`` 注入（测试用 stub，
  严禁连真库）；seam 未注入 → 503 固定报文；返回形态违规 → 500 固定报文；
- **256KiB 响应封顶**（红线 6）：超限逐行截断并置 ``truncated=true``，
  截断后响应体 ≤ 256KiB；
- **鉴权矩阵**：无 token → 401；无授权角色 → 403（契约 K3）。

导入纪律与数据纪律同本批其余测试：唯一私有模块名、100% 脱敏合成数据。
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import os
import sys
import types
from pathlib import Path
from typing import Any

import jwt
import pytest
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# 路径与模块加载
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = (REPO_ROOT / "jty-extensions" / "app").resolve()
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

_MAIN_MODULE_NAME = "jty_audit_views_main"

from jty_model_proxy import (  # noqa: E402
    ENV_API_KEY,
    ENV_UPSTREAM_BASE_URL,
    ENV_UPSTREAM_PROFILE,
)

AUDIT_ROUTER_PREFIX = "/v1/audit"
AUDIT_VIEWS_URL = f"{AUDIT_ROUTER_PREFIX}/views"

#: 契约 K3 ③：4 个审计视图白名单（宪法红线 6 逐字）
AUDIT_VIEW_NAMES = [
    "v_jty_daily_chat_metrics",
    "v_jty_dept_token_usage",
    "v_jty_kb_asset_summary",
    "v_jty_audit_events",
]

SYNTHETIC_BASE_URL = "https://kb-gateway.synthetic.invalid/v1"


def _synthetic_jwt_secret() -> str:
    """64 字符合成验签密钥（运行时拼接）。"""
    return "jty-audit-synthetic-key-" + "8899aabbccddeeff" * 2 + "00112233"
    # 长度 = 24 + 32 + 8 = 64


_SECRET = _synthetic_jwt_secret()
assert len(_SECRET) == 64, f"合成密钥长度必须为 64，实际 {len(_SECRET)}"


def _issue(payload: dict, secret: str) -> str:
    return jwt.encode(payload, secret, algorithm="HS256")


LEADER_PAYLOAD = {
    "user_id": 9,
    "user_name": "合成审计领导",
    "tenant_id": 1,
    "roles": ["ict_admin"],
    "dept_ids": [3, 7],
}
EMPLOYEE_PAYLOAD = {
    "user_id": 10,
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


def _stub_fetcher(view_name: str) -> dict[str, Any]:
    """合成取数 seam：列定义 + 两行合成数据（零真实数据）。"""
    assert view_name in AUDIT_VIEW_NAMES
    return {
        "columns": ["stat_date", "dept_name", "metric_value"],
        "rows": [
            {"stat_date": "2026-11-28", "dept_name": "合成一分院", "metric_value": 101},
            {"stat_date": "2026-11-29", "dept_name": "合成二分院", "metric_value": 202},
        ],
        "truncated": False,
    }


@pytest.fixture(scope="module")
def main_module() -> types.ModuleType:
    """main 模块（模块级夹具，全组用例共用一次加载）。"""
    return _load_main_module()


def _build_client(
    main_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    *,
    fetcher: Any = _stub_fetcher,
) -> TestClient:
    """构造注入了 fetcher seam 的测试客户端（密钥 env 由调用方先设置）。"""
    app = main_module.create_app()
    if fetcher is not None:
        app.state.audit_view_fetcher = fetcher
    return TestClient(app)


@pytest.fixture
def auth_env(monkeypatch: pytest.MonkeyPatch) -> str:
    """注入 64 位合成密钥（monkeypatch 自动还原）。"""
    monkeypatch.setenv("BISHENG_JWT_SECRET", _SECRET)
    return _SECRET


def _cookie(value: str) -> dict[str, str]:
    return {"cookies": {"access_token_cookie": value}}


# ---------------------------------------------------------------------------
# prefix 与白名单常量
# ---------------------------------------------------------------------------
def test_audit_router_prefix_is_literal() -> None:
    """prefix 逐字等于 /v1/audit（Nginx /ext-api/ 剥前缀后即此）。"""
    module = importlib.import_module("routers.audit_views")
    assert module.ROUTER_PREFIX == AUDIT_ROUTER_PREFIX
    assert module.router.prefix == AUDIT_ROUTER_PREFIX


def test_audit_view_whitelist_is_exactly_four() -> None:
    """白名单恰为宪法红线 6 的 4 个审计视图。"""
    module = importlib.import_module("routers.audit_views")
    assert sorted(module.AUDIT_VIEW_NAMES) == sorted(AUDIT_VIEW_NAMES)
    assert len(module.AUDIT_VIEW_NAMES) == 4


# ---------------------------------------------------------------------------
# 契约 K3 ③：正常形态
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("view_name", AUDIT_VIEW_NAMES)
def test_audit_view_contract_shape_with_stub(
    main_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    auth_env: str,
    view_name: str,
) -> None:
    """4 个合法视图逐一 → 200 三键形态 + 列/行来自 stub（零真实数据）。"""
    client = _build_client(main_module, monkeypatch, fetcher=_stub_fetcher)
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.get(f"{AUDIT_VIEWS_URL}/{view_name}", **_cookie(token))
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == {"columns", "rows", "truncated"}
    assert data["columns"] == ["stat_date", "dept_name", "metric_value"]
    assert len(data["rows"]) == 2
    assert data["truncated"] is False
    # 合成数据不回显真实信息
    assert "合成一分院" in json.dumps(data, ensure_ascii=False)


@pytest.mark.parametrize(
    "bad_name",
    [
        "v_jty_contract_summary",  # 在语义口径内但不是审计视图（业务视图）
        "v_jty_project_progress",
        "mysql_user",
        "v_jty_audit_events; DROP TABLE x",  # 注入形态
        "V_JTY_AUDIT_EVENTS",  # 大小写不匹配（白名单精确枚举）
    ],
)
def test_audit_view_invalid_name_returns_404(
    main_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    auth_env: str,
    bad_name: str,
) -> None:
    """白名单外视图名一律 404（含大小写变体与注入形态，绝不回显清单）。"""
    client = _build_client(main_module, monkeypatch, fetcher=_stub_fetcher)
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.get(f"{AUDIT_VIEWS_URL}/{bad_name}", **_cookie(token))
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "请求的审计视图不存在"


def test_audit_view_empty_name_returns_404(
    main_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    auth_env: str,
) -> None:
    """空视图名 → URL 退化为列表路径，由路由表直接 404（报文形态不同但同样拒绝）。"""
    client = _build_client(main_module, monkeypatch, fetcher=_stub_fetcher)
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.get(f"{AUDIT_VIEWS_URL}/", **_cookie(token))
    assert response.status_code == 404, response.text


# ---------------------------------------------------------------------------
# 鉴权矩阵
# ---------------------------------------------------------------------------
def test_audit_view_without_token_returns_401(
    main_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch, auth_env: str
) -> None:
    """无 token → 401。"""
    client = _build_client(main_module, monkeypatch)
    response = client.get(f"{AUDIT_VIEWS_URL}/v_jty_audit_events")
    assert response.status_code == 401, response.text


def test_audit_view_without_secret_env_returns_401(
    main_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """J6：不设密钥 env 时应用可运行，受保护请求 → 401 固定报文。"""
    monkeypatch.delenv("BISHENG_JWT_SECRET", raising=False)
    client = _build_client(main_module, monkeypatch)
    token = _issue(LEADER_PAYLOAD, _SECRET)
    response = client.get(
        f"{AUDIT_VIEWS_URL}/v_jty_audit_events", **_cookie(token)
    )
    assert response.status_code == 401, response.text
    assert response.json()["detail"] == "服务未配置登录态验签密钥，拒绝处理本次请求"


def test_audit_view_unauthorized_role_returns_403(
    main_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch, auth_env: str
) -> None:
    """无授权角色 → 403（角色键来自 semantic_catalog authorized_roles）。"""
    client = _build_client(main_module, monkeypatch)
    token = _issue(EMPLOYEE_PAYLOAD, auth_env)
    response = client.get(f"{AUDIT_VIEWS_URL}/v_jty_audit_events", **_cookie(token))
    assert response.status_code == 403, response.text
    assert response.json()["detail"] == "无权访问该专属应用"


# ---------------------------------------------------------------------------
# fetcher seam 的 Fail-Closed 形态
# ---------------------------------------------------------------------------
def test_audit_view_without_fetcher_returns_503(
    main_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch, auth_env: str
) -> None:
    """seam 未注入 → 503 固定中文报文（严禁静默连库）。"""
    client = _build_client(main_module, monkeypatch, fetcher=None)
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.get(f"{AUDIT_VIEWS_URL}/v_jty_audit_events", **_cookie(token))
    assert response.status_code == 503, response.text
    assert "audit_view_fetcher" in response.json()["detail"]


@pytest.mark.parametrize(
    "payload",
    [
        pytest.param("not-a-dict", id="非映射"),
        pytest.param({"columns": "not-list", "rows": [], "truncated": False}, id="columns 非数组"),
        pytest.param({"columns": [], "rows": "not-list", "truncated": False}, id="rows 非数组"),
        pytest.param({"columns": [], "rows": [1, 2, 3], "truncated": False}, id="rows 元素非对象"),
        pytest.param({"columns": [], "rows": [], "truncated": "no"}, id="truncated 非布尔"),
        pytest.param({"columns": [], "rows": []}, id="缺 truncated 键"),
    ],
)
def test_audit_view_bad_fetcher_shape_returns_500(
    main_module: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    auth_env: str,
    payload: Any,
) -> None:
    """seam 返回形态违规 → 500 固定报文（绝不带病放大响应）。"""
    client = _build_client(main_module, monkeypatch, fetcher=lambda view: payload)
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.get(f"{AUDIT_VIEWS_URL}/v_jty_audit_events", **_cookie(token))
    assert response.status_code == 500, response.text
    assert response.json()["detail"] == "审计数据源返回形态不符合契约（columns/rows/truncated）"


# ---------------------------------------------------------------------------
# 红线 6：256KiB 响应封顶
# ---------------------------------------------------------------------------
def _fat_fetcher(view_name: str) -> dict[str, Any]:
    """构造超 256KiB 的合成数据源（约 400 行 × 每行约 1KiB）。"""
    filler = "数" * 300  # utf-8 下每个汉字 3 字节，行 JSON 约 1KiB
    rows = [
        {"stat_date": "2026-11-28", "dept_name": f"合成部门-{i}-{filler}", "metric_value": i}
        for i in range(400)
    ]
    return {"columns": ["stat_date", "dept_name", "metric_value"], "rows": rows, "truncated": False}


def test_audit_view_response_capped_at_256kib(
    main_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch, auth_env: str
) -> None:
    """超限响应逐行截断：truncated=true 且最终响应体 ≤ 256KiB。"""
    client = _build_client(main_module, monkeypatch, fetcher=_fat_fetcher)
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.get(f"{AUDIT_VIEWS_URL}/v_jty_daily_chat_metrics", **_cookie(token))
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == {"columns", "rows", "truncated"}
    assert data["truncated"] is True, "超限响应必须标记截断"
    assert len(data["rows"]) < 400, "超限响应必须发生行截断"
    assert len(response.content) <= 256 * 1024, (
        f"响应体超封顶：{len(response.content)} 字节"
    )
    assert data["columns"] == ["stat_date", "dept_name", "metric_value"]


def test_audit_view_small_response_not_truncated(
    main_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch, auth_env: str
) -> None:
    """小响应不截断：truncated 保持 fetcher 原值。"""
    client = _build_client(main_module, monkeypatch, fetcher=_stub_fetcher)
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.get(f"{AUDIT_VIEWS_URL}/v_jty_kb_asset_summary", **_cookie(token))
    assert response.status_code == 200, response.text
    assert response.json()["truncated"] is False


def test_audit_view_fetcher_side_truncated_is_preserved(
    main_module: types.ModuleType, monkeypatch: pytest.MonkeyPatch, auth_env: str
) -> None:
    """数据源侧已截断（truncated=true）时路由层透传该标记。"""
    def _side_truncated(view_name: str) -> dict[str, Any]:
        payload = _stub_fetcher(view_name)
        return dict(payload, truncated=True)

    client = _build_client(main_module, monkeypatch, fetcher=_side_truncated)
    token = _issue(LEADER_PAYLOAD, auth_env)
    response = client.get(f"{AUDIT_VIEWS_URL}/v_jty_audit_events", **_cookie(token))
    assert response.status_code == 200, response.text
    assert response.json()["truncated"] is True
