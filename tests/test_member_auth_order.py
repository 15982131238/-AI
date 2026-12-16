# -*- coding: utf-8 -*-
"""tests/test_member_auth_order.py —— R-C1 双向证明：鉴权先于请求体解析（红线 5）。

背景（上一批 J18⑤ / J19 登记，批次 20261210-2100-deploy-smoke 分支 D 修复）：
成员管理写接口曾把请求体依赖（``JSONObjectBody`` / ``MultipartForm``）声明在
``AdminIdentity``（鉴权依赖）之前——FastAPI 按声明序解析依赖，导致「未登录且请求体
格式错误」时返回 422（解析层先抛）而非 401（鉴权层先抛）。修复 = 仅重排依赖声明次序。

双向口径（J19 逐字）：
- **未登录且请求体格式错误 → 401**（证明鉴权先于解析执行）；
- **已登录（管理员）且请求体格式错误 → 仍为 422**（证明解析层未被破坏）。

覆盖五个携带请求体的端点：POST /members、PATCH /members/{id}、
POST /members/{id}/status、POST /members/import-preview（multipart）、
POST /members/import。另附正常路径对照（管理员 + 合法请求体 → 200），证明重排
未改变任何业务行为。

导入纪律与数据纪律：``main`` 以唯一私有模块名加载（绝不注入通用顶层名）；
身份、令牌、密钥全部为运行时拼接的合成值，不以字面量形态出现在源码中。
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import sys
import types
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# 路径与模块加载（对齐 tests/test_admin_members_api.py 的既有形态）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = (REPO_ROOT / "jty-extensions" / "app").resolve()
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from jty_model_proxy import (  # noqa: E402
    ENV_API_KEY,
    ENV_UPSTREAM_BASE_URL,
    ENV_UPSTREAM_PROFILE,
)

member_backend = importlib.import_module("services.member_backend")
member_import = importlib.import_module("services.member_import")

#: 唯一私有模块名（绝不与其它测试文件的顶层名碰撞）
_MAIN_MODULE_NAME = "jty_member_auth_order_main"
PREFIX = "/v1/admin/members"

#: RFC 2606 保留域（绝不触网）
_SYN_BASE_URL = "https://auth-order.synthetic.invalid/v1"


def _synthetic_jwt_secret() -> str:
    """64 字符合成验签密钥（运行时拼接后截取，不以字面量形态出现）。"""
    return ("jty-auth-order-synthetic-salt-" + "0f1e2d3c4b5a6978" * 4)[:64]


_SECRET = _synthetic_jwt_secret()
assert len(_SECRET) == 64, f"合成密钥长度必须为 64，实际 {len(_SECRET)}"

ADMIN_PAYLOAD = {
    "user_id": 9301,
    "user_name": "合成次序管理员",
    "tenant_id": 1,
    "roles": ["admin"],
    "dept_ids": [6],
}

#: 坏请求体（非法 JSON 字节；解析层必然抛 422「不是合法的表单数据」）
BAD_BODY = b"not-json{{{"

#: 各端点合法请求体（正常路径对照用）
VALID_CREATE_BODY = {
    "username": "syn_order_new",
    "display_name": "合成次序新建",
    "dept_id": 2,
    "role": "member",
}

_MSG_NO_TOKEN = "未登录或会话已失效"
_MSG_BAD_PAYLOAD_SHAPE = "请求内容不是合法的表单数据，请刷新页面后重试"
_MSG_IMPORT_FILE_MISSING = "请选择要上传的导入文件"

#: 五个携带请求体的端点（方法, 路径, 请求形态标记）
BODY_ENDPOINTS: list[tuple[str, str, str]] = [
    ("POST", f"{PREFIX}/members", "json"),
    ("PATCH", f"{PREFIX}/members/1", "json"),
    ("POST", f"{PREFIX}/members/1/status", "json"),
    ("POST", f"{PREFIX}/members/import-preview", "multipart"),
    ("POST", f"{PREFIX}/members/import", "json"),
]
ENDPOINT_IDS = [f"{method} {path.rsplit('/', 1)[-1] or path}" for method, path, _ in BODY_ENDPOINTS]


def _load_main_module() -> types.ModuleType:
    """以唯一私有模块名加载 main（模块级 create_app() 需先备好合成 env）。"""
    os.environ[ENV_UPSTREAM_BASE_URL] = _SYN_BASE_URL
    os.environ[ENV_API_KEY] = "sk-synthetic-" + "3a9c7f" * 8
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
def admin_token(monkeypatch: pytest.MonkeyPatch) -> str:
    """注入 64 位合成密钥并签发管理员合成身份。"""
    monkeypatch.setenv("BISHENG_JWT_SECRET", _SECRET)
    return jwt.encode(ADMIN_PAYLOAD, _SECRET, algorithm="HS256")


@pytest.fixture
def make_client(main_module, monkeypatch):
    """工厂夹具：独立应用实例 + 内存 fake 后端 + 审计 sink + 预检缓存隔离。"""
    created: list[TestClient] = []

    def factory() -> TestClient:
        app = main_module.create_app()
        app.state.member_backend = member_backend.InMemoryMemberBackend(seed=True)
        app.state.member_audit_sink = lambda record: None
        monkeypatch.setattr(
            importlib.import_module("routers.admin_members"),
            "PREVIEW_STORE",
            member_import.PreviewTokenStore(),
        )
        client = TestClient(app)
        created.append(client)
        return client

    yield factory
    for client in created:
        client.close()


def _send_bad_body(client: TestClient, method: str, path: str, shape: str) -> httpx.Response:
    """向端点发送一个格式错误的请求体（未携带任何身份）。"""
    if shape == "multipart":
        # 坏表单：content-type 非 multipart/form-data（_multipart_form 必抛 422）
        return client.request(
            method, path, content=b"{}", headers={"content-type": "application/json"}
        )
    # 坏 JSON：内容不是合法 JSON（_json_object_body 必抛 422）
    return client.request(method, path, content=BAD_BODY, headers={"content-type": "application/json"})


# ---------------------------------------------------------------------------
# 双向证明 ①：未登录 + 坏请求体 → 401（鉴权先于请求体解析）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("method", "path", "shape"), BODY_ENDPOINTS, ids=ENDPOINT_IDS)
def test_unauthenticated_with_bad_body_returns_401(
    make_client, method: str, path: str, shape: str
) -> None:
    """未登录且请求体格式错误 → 401 + 固定中文报文（绝不能是 422）。"""
    client = make_client()
    response = _send_bad_body(client, method, path, shape)
    assert response.status_code == 401, (
        f"{method} {path}：未登录且坏请求体应先命中鉴权 401，实际 "
        f"{response.status_code}（detail={response.text[:120]}）——"
        "依赖声明次序回退为请求体在前（红线 5 / R-C1）"
    )
    assert _MSG_NO_TOKEN in response.text


# ---------------------------------------------------------------------------
# 双向证明 ②：已登录管理员 + 坏请求体 → 仍为 422（解析层未被破坏）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(("method", "path", "shape"), BODY_ENDPOINTS, ids=ENDPOINT_IDS)
def test_admin_with_bad_body_still_returns_422(
    make_client, admin_token: str, method: str, path: str, shape: str
) -> None:
    """已登录（管理员）且请求体格式错误 → 422 + 固定中文报文（鉴权放行后解析拦截）。"""
    client = make_client()
    client.cookies.set("access_token_cookie", admin_token)
    response = _send_bad_body(client, method, path, shape)
    assert response.status_code == 422, (
        f"{method} {path}：管理员坏请求体应 422，实际 {response.status_code}"
        f"（detail={response.text[:120]}）"
    )
    # 报文按端点形态取契约中文（K2：422 一律中文串，不回显框架英文）
    expected_message = (
        _MSG_IMPORT_FILE_MISSING if shape == "multipart" else _MSG_BAD_PAYLOAD_SHAPE
    )
    assert expected_message in response.text


# ---------------------------------------------------------------------------
# 正常路径对照：管理员 + 合法请求体 → 200（重排未改变任何业务行为）
# ---------------------------------------------------------------------------
def test_admin_valid_create_still_succeeds(make_client, admin_token: str) -> None:
    """POST /members 合法请求体 + 管理员 → 200，响应含 id / username / initial_password。"""
    client = make_client()
    client.cookies.set("access_token_cookie", admin_token)
    response = client.post(f"{PREFIX}/members", json=VALID_CREATE_BODY)
    assert response.status_code == 200, response.text
    payload = response.json()
    assert set(payload) == {"id", "username", "initial_password"}
    assert payload["username"] == VALID_CREATE_BODY["username"]
    assert payload["initial_password"]


def test_admin_valid_status_change_still_succeeds(make_client, admin_token: str) -> None:
    """POST /members/{id}/status 合法请求体 + 管理员 → 200，{id, status}（K2 契约形态）。

    目标成员由本用例自行新建（对种子数据零假设：种子中的固定 id 可能是受保护
    的系统超级管理员，对其停用返回 409 属保护规则的正确行为，与本测试无关）。
    """
    client = make_client()
    client.cookies.set("access_token_cookie", admin_token)
    created = client.post(f"{PREFIX}/members", json=VALID_CREATE_BODY)
    assert created.status_code == 200, created.text
    member_id = created.json()["id"]
    response = client.post(f"{PREFIX}/members/{member_id}/status", json={"status": "disabled"})
    assert response.status_code == 200, response.text
    assert response.json() == {"id": member_id, "status": "disabled"}
