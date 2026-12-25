# -*- coding: utf-8 -*-
"""tests/test_admin_members_api.py —— 成员管理路由 API 用例（Phase 1D · 分支 B · 契约 K2）。

验收覆盖：

- **契约形态**：prefix 恰为 ``/v1/admin/members``；端点表与 K2 逐字一致；各响应形态
  （列表十四键、元数据、新建 / 编辑 / 启停 / 重置口令、导入三步）；
- **鉴权 Fail-Closed**（B2 子集，函数名含 ``fail_closed``）：未登录 401、非管理员 403、
  后端 seam 未注入 503、审计 sink 未注入时写操作 503 且零写入；
- **保护规则**：系统超级管理员不可停用 / 降级；至少保留一名启用的管理员；
- **审计**（B3 子集，函数名含 ``audit_never_contains_password``）：记录只含六键，
  不含初始口令与请求体；
- **吊销会话**：角色变更与重置口令后调用 ``backend.revoke_sessions``；
- **手机号脱敏**：列表只出脱敏值，原始号码不出现在任何响应里；
- **seam 层**：内存 fake 语义、BISHENG 客户端骨架（未配置态 + ``MockTransport``，
  绝不触网）、``deploy/.env.example`` 占位合规。

导入纪律与数据纪律：``main`` 以唯一私有模块名加载（绝不注入通用顶层名 ``main``）；
被测的 ``routers.admin_members`` / ``services.*`` 为本仓专有包名，按生产路径平铺导入；
身份、口令、号码、邮箱全部为运行时拼接的合成值；上游域名一律用 RFC 2606 保留域。
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import os
import re
import sys
import threading
import types
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import jwt
import pytest
import yaml
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient

# ---------------------------------------------------------------------------
# 路径与模块加载（统一注入点由 tests/conftest.py 提供；此处仅做防御性对齐）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = (REPO_ROOT / "jty-extensions" / "app").resolve()
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

_MAIN_MODULE_NAME = "jty_admin_members_main"

from jty_model_proxy import (  # noqa: E402
    ENV_API_KEY,
    ENV_UPSTREAM_BASE_URL,
    ENV_UPSTREAM_PROFILE,
)
from core.auth import require_roles  # noqa: E402

member_backend = importlib.import_module("services.member_backend")
member_import = importlib.import_module("services.member_import")
admin_members = importlib.import_module("routers.admin_members")

PREFIX = "/v1/admin/members"
FIXTURES_DIR = REPO_ROOT / "tests" / "fixtures"
SYNTHETIC_BASE_URL = "https://kb-gateway.synthetic.invalid/v1"  # RFC 2606 保留域，绝不触网
#: 骨架测试用的合成基座地址（RFC 2606 保留域；配合 httpx.MockTransport，绝不触网）
_SYN_BASE_URL = "http://base.synthetic.invalid:7860"


def _synthetic_service_token() -> str:
    """形似基座登录态的合成服务令牌（三段 base64url；运行时拼接）。"""
    return "synthetic." + "qaZwSxEd" * 4 + "." + "RfVgTbYh" * 4

#: 契约 K2 端点表（方法 + 路径，逐字）
K2_ROUTES: set[tuple[str, str]] = {
    ("GET", f"{PREFIX}/members"),
    ("GET", f"{PREFIX}/members/meta"),
    ("POST", f"{PREFIX}/members"),
    ("PATCH", f"{PREFIX}/members/{{member_id}}"),
    ("POST", f"{PREFIX}/members/{{member_id}}/status"),
    ("POST", f"{PREFIX}/members/{{member_id}}/reset-password"),
    ("GET", f"{PREFIX}/members/import-template"),
    ("POST", f"{PREFIX}/members/import-preview"),
    ("POST", f"{PREFIX}/members/import"),
}

#: 契约 K2 列表项的十四键（逐字）
LIST_ITEM_KEYS = {
    "id", "username", "display_name", "dept_id", "dept_name", "role", "role_label",
    "email", "phone_masked", "status", "status_label", "is_system_admin",
    "last_login_at", "created_at",
}
PREVIEW_KEYS = {"total", "passed", "failed", "confirm_token", "rows"}
PREVIEW_ROW_KEYS = {"line", "username", "display_name", "dept_name", "role", "verdict", "reason"}

_MSG_NO_TOKEN = "未登录或会话已失效"
_MSG_FORBIDDEN = "无权访问该专属应用"


def _synthetic_jwt_secret() -> str:
    """64 字符合成验签密钥（运行时拼接后截取，不以字面量形态出现）。"""
    return ("jty-members-synthetic-salt-" + "5d4c3b2a1908f7e6" * 4)[:64]


_SECRET = _synthetic_jwt_secret()
assert len(_SECRET) == 64, f"合成密钥长度必须为 64，实际 {len(_SECRET)}"


def _synthetic_credential() -> str:
    """构造 proxy 用的合成凭据（运行时拼接，不以字面量形态出现在源码中）。"""
    return "sk-synthetic-" + "7c1e4b" * 8


ADMIN_PAYLOAD = {
    "user_id": 9001,
    "user_name": "合成成员管理员",
    "tenant_id": 1,
    "roles": ["admin"],
    "dept_ids": [6],
}
SECOND_ADMIN_PAYLOAD = {
    "user_id": 9002,
    "user_name": "合成成员管理员乙",
    "tenant_id": 1,
    "roles": ["admin"],
    "dept_ids": [6],
}
EMPLOYEE_PAYLOAD = {
    "user_id": 9101,
    "user_name": "合成普通员工",
    "tenant_id": 1,
    "roles": ["employee"],
    "dept_ids": [2],
}
ICT_ADMIN_PAYLOAD = {
    "user_id": 9201,
    "user_name": "合成信息中心管理员",
    "tenant_id": 1,
    "roles": ["ict_admin"],
    "dept_ids": [6],
}


def _load_main_module() -> types.ModuleType:
    """以唯一私有模块名加载 main（模块级 create_app() 需先备好合成 env）。"""
    os.environ[ENV_UPSTREAM_BASE_URL] = SYNTHETIC_BASE_URL
    os.environ[ENV_API_KEY] = _synthetic_credential()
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
def tokens(monkeypatch: pytest.MonkeyPatch) -> dict[str, str]:
    """注入 64 位合成密钥并签发四类合成身份（管理员 ×2、普通员工、信息中心管理员）。"""
    monkeypatch.setenv("BISHENG_JWT_SECRET", _SECRET)
    return {
        "admin": jwt.encode(ADMIN_PAYLOAD, _SECRET, algorithm="HS256"),
        "second_admin": jwt.encode(SECOND_ADMIN_PAYLOAD, _SECRET, algorithm="HS256"),
        "employee": jwt.encode(EMPLOYEE_PAYLOAD, _SECRET, algorithm="HS256"),
        "ict_admin": jwt.encode(ICT_ADMIN_PAYLOAD, _SECRET, algorithm="HS256"),
    }


def _use_identity(client: TestClient, token: str | None) -> None:
    """把身份登录态写入客户端 cookie 罐（``token=None`` 即未登录）。

    直接设置客户端实例的 cookie，而不是按请求传 ``cookies=``（后者已被
    starlette 弃用，会刷大量弃用告警）。
    """
    client.cookies.clear()
    if token is not None:
        client.cookies.set("access_token_cookie", token)


@dataclass
class Harness:
    """一套注入了内存 fake 与审计 sink 的测试装置（请求默认以管理员身份发出）。"""

    client: TestClient
    backend: Any
    audit: list[dict[str, Any]]
    tokens: dict[str, str]

    def as_admin(self) -> None:
        _use_identity(self.client, self.tokens["admin"])

    def get(self, path: str, **kwargs: Any) -> Any:
        self.as_admin()
        return self.client.get(PREFIX + path, **kwargs)

    def post(self, path: str, json_body: Any = None, **kwargs: Any) -> Any:
        self.as_admin()
        return self.client.post(PREFIX + path, json=json_body, **kwargs)

    def patch(self, path: str, json_body: Any = None, **kwargs: Any) -> Any:
        self.as_admin()
        return self.client.patch(PREFIX + path, json=json_body, **kwargs)

    def upload(self, raw: bytes) -> Any:
        self.as_admin()
        return self.client.post(
            PREFIX + "/members/import-preview",
            files={"file": ("synthetic.csv", raw, "text/csv")},
        )


@pytest.fixture
def make_harness(main_module, monkeypatch, tokens):
    """工厂夹具：每个用例独立的应用 / fake / 审计清单 / 预检缓存。

    ``backend=False`` 模拟后端 seam 未注入；``sink=False`` 模拟审计 sink 未注入；
    ``sink`` 可传入任意对象（用于「不可调用」或「抛错」的 sink）。
    """
    created: list[TestClient] = []

    def factory(*, backend: Any = True, sink: Any = True, seed: Any = True) -> Harness:
        app = main_module.create_app()
        fake = member_backend.InMemoryMemberBackend(seed=seed)
        if backend is True:
            app.state.member_backend = fake
        elif backend is not False:
            app.state.member_backend = backend
        audit: list[dict[str, Any]] = []
        if sink is True:
            app.state.member_audit_sink = audit.append
        elif sink is not False:
            app.state.member_audit_sink = sink
        monkeypatch.setattr(admin_members, "PREVIEW_STORE", member_import.PreviewTokenStore())
        client = TestClient(app)
        created.append(client)
        return Harness(client=client, backend=fake, audit=audit, tokens=tokens)

    yield factory
    for client in created:
        client.close()


def load_fixture(name: str) -> bytes:
    return (FIXTURES_DIR / name).read_bytes()


def make_csv(*lines: str, newline: str = "\r\n") -> bytes:
    """按给定行与行尾拼出一份合成 CSV 字节。"""
    return (newline.join(lines) + newline).encode("utf-8")


HEADER = "用户名,姓名,部门,角色,邮箱,手机号"
VALID_CREATE_BODY = {
    "username": "syn_api_new",
    "display_name": "合成接口新建",
    "dept_id": 2,
    "role": "member",
}
CSV_OK = make_csv(HEADER, "syn_api_imp_a,合成导入甲,路线一所,普通成员,,", "syn_api_imp_b,合成导入乙,桥隧所,只读成员,,")


def _send(client: TestClient, method: str, path: str, body: Any, token: str | None) -> Any:
    """按 K2 端点表以指定身份发一个请求（``token=None`` 即未登录）。

    ``body == "upload"`` 表示 multipart 上传合格 CSV。
    """
    _use_identity(client, token)
    if body == "upload":
        return client.post(PREFIX + path, files={"file": ("synthetic.csv", CSV_OK, "text/csv")})
    return client.request(method, PREFIX + path, json=body)


#: K2 九个端点各自一个合法请求（供鉴权矩阵逐端点复用）
K2_REQUESTS: list[tuple[str, str, Any]] = [
    ("GET", "/members", None),
    ("GET", "/members/meta", None),
    ("POST", "/members", VALID_CREATE_BODY),
    ("PATCH", "/members/3", {"display_name": "合成改名"}),
    ("POST", "/members/3/status", {"status": "disabled"}),
    ("POST", "/members/3/reset-password", None),
    ("GET", "/members/import-template", None),
    ("POST", "/members/import-preview", "upload"),
    ("POST", "/members/import", {"confirm_token": "synthetic-unused-token"}),
]
REQUEST_IDS = [f"{method} {path}" for method, path, _ in K2_REQUESTS]
WRITE_ROUTES = K2_REQUESTS[2:6] + [K2_REQUESTS[8]]
READ_ROUTES = K2_REQUESTS[:2] + [K2_REQUESTS[6]]


def _allowed_roles(route: Any) -> tuple[str, ...] | None:
    """遍历路由依赖树，取出 ``require_roles`` 闭包里的 ``allowed_roles``；没有则为 ``None``。"""
    def visit(dependant: Any) -> tuple[str, ...] | None:
        call = getattr(dependant, "call", None)
        code = getattr(call, "__code__", None)
        if code is not None and "allowed_roles" in code.co_freevars:
            for name, cell in zip(code.co_freevars, call.__closure__ or ()):
                if name == "allowed_roles":
                    return tuple(cell.cell_contents)
        for sub_dependant in getattr(dependant, "dependencies", None) or []:
            found = visit(sub_dependant)
            if found is not None:
                return found
        return None

    return visit(route.dependant)


# ---------------------------------------------------------------------------
# 契约表、鉴权依赖声明与挂载
# ---------------------------------------------------------------------------
def test_admin_members_router_prefix_is_literal() -> None:
    """prefix 逐字等于 /v1/admin/members（Nginx /ext-api/ 剥前缀后即此）。"""
    assert admin_members.ROUTER_PREFIX == "/v1/admin/members"
    assert admin_members.router.prefix == "/v1/admin/members"


def test_k2_route_table_is_exactly_nine_endpoints() -> None:
    """端点表与契约 K2 逐字一致：恰 9 个端点，方法与路径一一对应。"""
    actual = {
        (method, route.path)
        for route in admin_members.router.routes
        for method in route.methods
    }
    assert actual == K2_ROUTES


def test_admin_role_key_is_in_semantic_catalog_authorized_roles() -> None:
    """契约 K2：``admin`` 必须是 semantic_catalog.yaml 的 authorized_roles 成员（B 不改该文件）。"""
    catalog_path = REPO_ROOT / "jty-extensions" / "config" / "semantic_catalog.yaml"
    catalog = yaml.safe_load(catalog_path.read_text(encoding="utf-8"))
    assert "admin" in catalog["authorized_roles"]
    assert member_backend.ADMIN_ROLE_KEY == "admin"
    # 路由层鉴权键与字典里的管理员角色键是同一个来源
    assert "admin" in member_backend.ROLE_KEYS


def test_every_endpoint_declares_require_roles_admin() -> None:
    """全部端点经 ``Depends(require_roles("admin"))``（逐路由读取依赖树闭包）。"""
    routes = list(admin_members.router.routes)
    assert len(routes) == 9
    for route in routes:
        assert _allowed_roles(route) == ("admin",), route.path


def test_allowed_roles_probe_is_not_vacuous() -> None:
    """探针的非空转：无鉴权依赖的路由返回 None；带 admin 依赖的路由返回 ("admin",)。"""
    bare = APIRouter()

    @bare.get("/bare")
    def _bare() -> None:
        return None

    guarded = APIRouter()

    @guarded.get("/guarded", dependencies=[Depends(require_roles("admin"))])
    def _guarded() -> None:
        return None

    other = APIRouter()

    @other.get("/other", dependencies=[Depends(require_roles("leader_academy"))])
    def _other() -> None:
        return None

    assert _allowed_roles(bare.routes[0]) is None
    assert _allowed_roles(guarded.routes[0]) == ("admin",)
    assert _allowed_roles(other.routes[0]) == ("leader_academy",)


def test_create_app_registers_admin_members_routes_and_keeps_existing(main_module) -> None:
    """``create_app()`` 之后 K2 九个端点已真实挂载，且既有路由未被破坏。"""
    app = main_module.create_app()
    paths = {route.path for route in app.routes}
    assert {path for _, path in K2_ROUTES} <= paths
    assert {
        "/healthz",
        "/v1/chat/completions",
        "/v1/responses",
        "/v1/smart-query/validate",
        "/v1/audit/views/{view_name}",
    } <= paths


# ---------------------------------------------------------------------------
# 契约 K2：读端点
# ---------------------------------------------------------------------------
def test_list_contract_shape_filters_and_pagination(make_harness) -> None:
    """列表：顶层四键、项十四键；关键字 / 角色 / 状态 / 部门筛选与分页均生效。"""
    h = make_harness()
    response = h.get("/members")
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == {"total", "page", "page_size", "items"}
    assert (data["total"], data["page"], data["page_size"], len(data["items"])) == (7, 1, 20, 7)
    assert set(data["items"][0]) == LIST_ITEM_KEYS

    by_role = h.get("/members", params={"role": "admin"}).json()
    assert [item["id"] for item in by_role["items"]] == [1, 2, 7]
    assert {item["role_label"] for item in by_role["items"]} == {"管理员"}

    by_status = h.get("/members", params={"status": "disabled"}).json()
    assert sorted(item["id"] for item in by_status["items"]) == [4, 7]
    assert {item["status_label"] for item in by_status["items"]} == {"停用"}

    by_dept = h.get("/members", params={"dept_id": 6}).json()
    assert sorted(item["id"] for item in by_dept["items"]) == [1, 2]
    assert {item["dept_name"] for item in by_dept["items"]} == {"信息中心"}

    by_keyword = h.get("/members", params={"keyword": "ZHAO"}).json()  # 忽略大小写，匹配用户名
    assert [item["username"] for item in by_keyword["items"]] == ["synthetic_zhao"]
    assert [item["username"] for item in h.get("/members", params={"keyword": "成员李"}).json()["items"]] == ["synthetic_li"]  # 匹配姓名

    page2 = h.get("/members", params={"page": 2, "page_size": 3}).json()
    assert (page2["total"], page2["page"], page2["page_size"]) == (7, 2, 3)
    assert [item["id"] for item in page2["items"]] == [4, 5, 6]
    beyond = h.get("/members", params={"page": 9, "page_size": 3}).json()
    assert (beyond["total"], beyond["items"]) == (7, [])

    combined = h.get("/members", params={"role": "admin", "status": "active", "dept_id": 6}).json()
    assert sorted(item["id"] for item in combined["items"]) == [1, 2]
    # 契约书里空串表示「不筛选」
    assert h.get("/members", params={"keyword": "", "role": "", "status": "", "dept_id": "", "page": "1", "page_size": "20"}).json()["total"] == 7


def test_meta_contract_shape(make_harness) -> None:
    """元数据：``roles`` / ``departments`` / ``statuses`` 三键及其元素形态逐字如契约。"""
    h = make_harness()
    response = h.get("/members/meta")
    assert response.status_code == 200, response.text
    data = response.json()
    assert list(data) == ["roles", "departments", "statuses"]
    assert data["roles"] == [
        {"key": "member", "label": "普通成员"},
        {"key": "admin", "label": "管理员"},
        {"key": "readonly", "label": "只读成员"},
    ]
    assert data["statuses"] == [{"key": "active", "label": "启用"}, {"key": "disabled", "label": "停用"}]
    assert [item["name"] for item in data["departments"]] == ["院本部", "路线一所", "桥隧所", "造价所", "勘察二所", "信息中心"]
    assert all(set(item) == {"id", "name", "parent_id"} for item in data["departments"])
    assert data["departments"][0] == {"id": 1, "name": "院本部", "parent_id": None}
    assert data["departments"][1] == {"id": 2, "name": "路线一所", "parent_id": 1}


# ---------------------------------------------------------------------------
# 契约 K2：写端点
# ---------------------------------------------------------------------------
def test_create_contract_shape_and_password_delivered_once(make_harness) -> None:
    """新建：``{id, username, initial_password}``；口令满足基座强度规则且仅此一次返回。"""
    h = make_harness()
    body = dict(VALID_CREATE_BODY, phone="13900000101", email="syn_api_new@synthetic.invalid")
    response = h.post("/members", body)
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == {"id", "username", "initial_password"}
    assert data["username"] == "syn_api_new"
    assert isinstance(data["id"], int) and data["id"] not in range(1, 8)
    password = data["initial_password"]

    # 基座设口令口的强度规则（PASSWORD_STRENGTH_PATTERN，services/user.py:65）
    bisheng_policy = re.compile(r"^(?=.*[a-z])(?=.*[A-Z])(?=.*\d)(?=.*[\W_]).{8,128}$")
    assert bisheng_policy.match(password)
    assert len(password) == member_backend.INITIAL_PASSWORD_LENGTH == 16

    # 口令仅此一次：其余任何端点的响应都不再出现它；fake 内也不留明文
    for path in ("/members", "/members/meta"):
        assert password not in h.get(path).text
    assert "initial_password" not in h.get("/members").text
    assert h.backend.plaintext_passwords_in_memory([password]) == []
    # 响应里没有原始手机号键，成员在列表中以脱敏形态出现
    assert "phone" not in data and "13900000101" not in response.text
    listed = h.get("/members", params={"keyword": "syn_api_new"}).json()["items"]
    assert listed[0]["phone_masked"] == "139****0101"
    assert listed[0]["created_at"] is not None and listed[0]["status"] == "active"


def test_create_generates_a_fresh_password_each_time(make_harness) -> None:
    """两次新建得到的初始口令互不相同（secrets 随机源）。"""
    h = make_harness()
    first = h.post("/members", dict(VALID_CREATE_BODY, username="syn_pw_a")).json()["initial_password"]
    second = h.post("/members", dict(VALID_CREATE_BODY, username="syn_pw_b")).json()["initial_password"]
    assert first != second


def test_create_duplicate_username_returns_409(make_harness) -> None:
    """用户名已存在（忽略大小写、含已停用成员）→ 409 E_USERNAME_EXISTS。"""
    h = make_harness()
    response = h.post("/members", dict(VALID_CREATE_BODY, username="SYNTHETIC_ZHANG"))
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {"code": "E_USERNAME_EXISTS", "message": "用户名已存在，请更换后重试"}
    disabled_taken = h.post("/members", dict(VALID_CREATE_BODY, username="synthetic_li"))
    assert disabled_taken.status_code == 409
    assert h.get("/members").json()["total"] == 7  # 未创建任何成员


def test_create_unknown_department_returns_409(make_harness) -> None:
    h = make_harness()
    response = h.post("/members", dict(VALID_CREATE_BODY, dept_id=99))
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "E_INVALID_DEPARTMENT"


def test_update_contract_shape_updated_fields_in_contract_order(make_harness) -> None:
    """编辑：``{id, updated:[字段名]}``，字段名按契约书序；改动即时可见。"""
    h = make_harness()
    response = h.patch(
        "/members/3",
        {"display_name": "合成成员张三", "email": "zhang3@synthetic.invalid", "phone": "13900000033"},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {"id": 3, "updated": ["display_name", "email", "phone"]}
    listed = h.get("/members", params={"keyword": "synthetic_zhang"}).json()["items"][0]
    assert listed["display_name"] == "合成成员张三"
    assert listed["email"] == "zhang3@synthetic.invalid"
    assert listed["phone_masked"] == "139****0033"
    # 契约书序：即使提交顺序不同，updated 也按 display_name → dept_id → role → email → phone
    reordered = h.patch("/members/3", {"phone": None, "role": "readonly", "dept_id": 3})
    assert reordered.json() == {"id": 3, "updated": ["dept_id", "role", "phone"]}


def test_update_can_clear_optional_contact_fields(make_harness) -> None:
    """编辑可把邮箱 / 手机号清空（null 或空串）；``username`` 不在可改字段内。"""
    h = make_harness()
    response = h.patch("/members/3", {"email": None, "phone": ""})
    assert response.status_code == 200, response.text
    assert response.json() == {"id": 3, "updated": ["email", "phone"]}
    listed = h.get("/members", params={"keyword": "synthetic_zhang"}).json()["items"][0]
    assert listed["email"] is None and listed["phone_masked"] is None


def test_update_username_is_immutable(make_harness) -> None:
    """``username`` 不可改：出现在请求体即 422（不静默忽略）。"""
    h = make_harness()
    response = h.patch("/members/3", {"username": "renamed"})
    assert response.status_code == 422, response.text
    assert "不支持" in response.json()["detail"]
    assert h.backend.get_member(3).username == "synthetic_zhang"


def test_update_unknown_member_returns_409(make_harness) -> None:
    h = make_harness()
    response = h.patch("/members/4242", {"display_name": "合成改名"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "E_MEMBER_NOT_FOUND"


def test_set_status_contract_shape_disable_then_enable(make_harness) -> None:
    """启停：``{status}`` → ``{id, status}``；停用后列表状态与中文标签同步。"""
    h = make_harness()
    disabled = h.post("/members/3/status", {"status": "disabled"})
    assert disabled.status_code == 200, disabled.text
    assert disabled.json() == {"id": 3, "status": "disabled"}
    listed = h.get("/members", params={"keyword": "synthetic_zhang"}).json()["items"][0]
    assert (listed["status"], listed["status_label"]) == ("disabled", "停用")
    enabled = h.post("/members/3/status", {"status": "active"})
    assert enabled.json() == {"id": 3, "status": "active"}


def test_reset_password_contract_shape(make_harness) -> None:
    """重置口令：``{id, initial_password}``（仅此一次）；口令不留明文。"""
    h = make_harness()
    response = h.post("/members/3/reset-password")
    assert response.status_code == 200, response.text
    data = response.json()
    assert set(data) == {"id", "initial_password"}
    assert data["id"] == 3
    assert h.backend.plaintext_passwords_in_memory([data["initial_password"]]) == []
    again = h.post("/members/3/reset-password").json()["initial_password"]
    assert again != data["initial_password"]


# ---------------------------------------------------------------------------
# 鉴权与 seam 的 Fail-Closed（B2 子集：函数名含 fail_closed）
# ---------------------------------------------------------------------------
_MSG_BACKEND_UNAVAILABLE = "成员账号服务暂时不可用，请稍后重试"
_MSG_BACKEND_NOT_READY = "成员账号服务尚未完成对接，暂时无法处理本次请求"
_MSG_AUDIT_FAILED_BEFORE = "审计记录未能写入，本次操作未执行，请稍后重试"
_MSG_AUDIT_FAILED_AFTER = "审计记录未能写入，本次操作结果未确认，请刷新成员列表核对"
_MSG_REVOKE_FAILED = "操作已提交，但注销该成员登录态失败，请稍后重试或联系系统管理员处理"

WRITE_IDS = [f"{method} {path}" for method, path, _ in WRITE_ROUTES]


@pytest.mark.parametrize("method, path, body", K2_REQUESTS, ids=REQUEST_IDS)
def test_fail_closed_unauthenticated_request_returns_401(make_harness, method, path, body) -> None:
    """未登录：九个端点一律 401，报文沿用 core/auth 既定中文；零写入。"""
    h = make_harness()
    response = _send(h.client, method, path, body, token=None)
    assert response.status_code == 401, response.text
    assert response.json()["detail"] == _MSG_NO_TOKEN
    assert len(h.backend.snapshot()) == 7


@pytest.mark.parametrize("method, path, body", K2_REQUESTS, ids=REQUEST_IDS)
def test_fail_closed_non_admin_role_returns_403(make_harness, method, path, body) -> None:
    """非管理员一律 403：普通员工，以及目录内的「信息中心管理员」角色（不是 admin）。"""
    h = make_harness()
    for role_token in (h.tokens["employee"], h.tokens["ict_admin"]):
        response = _send(h.client, method, path, body, token=role_token)
        assert response.status_code == 403, response.text
        assert response.json()["detail"] == _MSG_FORBIDDEN
    assert len(h.backend.snapshot()) == 7


def test_fail_closed_backend_not_injected_returns_503(make_harness) -> None:
    """后端 seam 未注入：读写端点一律 503 固定中文（先于字段校验，Fail-Closed）。

    对照：导入模板是静态内容、不依赖后端，未注入时仍可下载（200）。
    """
    h = make_harness(backend=False)
    for method, path, body in K2_REQUESTS:
        response = _send(h.client, method, path, body, token=h.tokens["admin"])
        if path == "/members/import-template":
            assert response.status_code == 200, response.text
            continue
        assert response.status_code == 503, (path, response.text)
        assert "member_backend" in response.json()["detail"]
    assert len(h.backend.snapshot()) == 7  # 该 fake 未挂到应用上，自然也没有任何写入


@pytest.mark.parametrize("method, path, body", WRITE_ROUTES, ids=WRITE_IDS)
def test_fail_closed_audit_sink_not_injected_write_returns_503_and_writes_nothing(make_harness, method, path, body) -> None:
    """审计 sink 未注入：写操作 503 固定中文且零写入；读端点不受影响。"""
    h = make_harness(sink=False)
    response = _send(h.client, method, path, body, token=h.tokens["admin"])
    assert response.status_code == 503, response.text
    assert "member_audit_sink" in response.json()["detail"]
    assert len(h.backend.snapshot()) == 7
    assert h.backend.revoked_session_member_ids == ()
    for read_method, read_path, read_body in READ_ROUTES:
        read_response = _send(h.client, read_method, read_path, read_body, token=h.tokens["admin"])
        assert read_response.status_code == 200, read_response.text
    assert h.upload(CSV_OK).status_code == 200  # 预检不写数据：不需要审计 sink


def test_fail_closed_audit_sink_not_callable_returns_503(make_harness) -> None:
    """审计 sink 存在但不可调用：等同于未注入 → 写操作 503，零写入。"""
    h = make_harness(sink=object())
    response = h.post("/members", VALID_CREATE_BODY)
    assert response.status_code == 503, response.text
    assert "member_audit_sink" in response.json()["detail"]
    assert len(h.backend.snapshot()) == 7
    assert h.get("/members").status_code == 200


class _ExplodingBackend:
    """每个协议方法都抛出指定异常的 seam 替身（验证异常收敛，不带任何原文外泄）。"""

    def __init__(self, exc: BaseException) -> None:
        self._exc = exc
        self.calls = 0

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)

        def boom(*args: Any, **kwargs: Any) -> Any:
            self.calls += 1
            raise self._exc

        return boom


_BACKEND_ERRORS = [  # 三类异常 → 同一固定 503 报文
    pytest.param(member_backend.MemberBackendNotConfigured("cfg detail"), id="未配置"),
    pytest.param(member_backend.MemberBackendUnavailable("upstream detail"), id="不可用"),
    pytest.param(RuntimeError("unexpected detail"), id="未预期异常"),
]


@pytest.mark.parametrize("exc", _BACKEND_ERRORS)
def test_fail_closed_backend_errors_return_503_without_leaking_details(make_harness, exc) -> None:
    """后端未配置 / 不可用 / 未预期异常：读写一律 503 同一固定报文，异常原文零外泄。"""
    backend = _ExplodingBackend(exc)
    h = make_harness(backend=backend)
    admin_token = h.tokens["admin"]
    for method, path, body in K2_REQUESTS:
        response = _send(h.client, method, path, body, token=admin_token)
        if path == "/members/import-template":
            continue  # 静态模板不依赖后端
        if path == "/members/import":
            # 未知令牌在触达后端之前即被拒绝（409），与后端是否可用无关
            assert response.status_code == 409, response.text
            assert response.json()["detail"]["code"] == "E_CONFIRM_TOKEN_INVALID"
            continue
        assert response.status_code == 503, (path, response.text)
        assert response.json()["detail"] == _MSG_BACKEND_UNAVAILABLE
        assert str(exc) not in response.text
    assert backend.calls > 0  # 非空转：确实打到了后端


def test_fail_closed_backend_not_implemented_returns_503_without_network(make_harness) -> None:
    """BISHENG 骨架未对接：503「尚未完成对接」；全程零网络请求。"""
    network_calls: list[Any] = []

    def handler(request: httpx.Request) -> httpx.Response:
        network_calls.append(request)
        return httpx.Response(500)

    skeleton = member_backend.BishengMemberBackend(
        base_url=_SYN_BASE_URL,
        token=_synthetic_service_token(),
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )
    h = make_harness(backend=skeleton)
    read = h.get("/members")
    assert read.status_code == 503, read.text
    assert read.json()["detail"] == _MSG_BACKEND_NOT_READY
    write = h.post("/members", VALID_CREATE_BODY)
    assert write.status_code == 503, write.text
    assert write.json()["detail"] == _MSG_BACKEND_NOT_READY
    assert network_calls == []


def test_fail_closed_backend_business_errors_map_to_409(make_harness) -> None:
    """后端业务拒绝收敛为 409：冲突 → E_USERNAME_EXISTS；不存在 → E_MEMBER_NOT_FOUND；
    其余拒绝 → E_BACKEND_REJECTED（均不带异常原文）。"""
    h = make_harness(backend=_ExplodingBackend(member_backend.MemberBackendConflict("dup")))
    response = h.post("/members", VALID_CREATE_BODY)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "E_USERNAME_EXISTS"
    assert "dup" not in response.text

    h = make_harness(backend=_ExplodingBackend(member_backend.MemberBackendNotFound("gone")))
    response = h.post("/members/3/reset-password")
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "E_MEMBER_NOT_FOUND"

    h = make_harness(backend=_ExplodingBackend(member_backend.MemberBackendRejected("nope")))
    response = h.post("/members/3/status", {"status": "disabled"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "E_BACKEND_REJECTED"
    assert "nope" not in response.text


def test_fail_closed_audit_sink_failure_before_write_blocks_operation(make_harness) -> None:
    """写前 attempt 审计落账失败 → 503 且操作未执行（零未审计写入）。"""
    def broken_sink(record: dict[str, Any]) -> None:
        raise RuntimeError("audit store down")

    h = make_harness(sink=broken_sink)
    response = h.post("/members", VALID_CREATE_BODY)
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == _MSG_AUDIT_FAILED_BEFORE
    assert len(h.backend.snapshot()) == 7
    assert "audit store down" not in response.text


def test_fail_closed_audit_sink_failure_after_write_reports_unconfirmed(make_harness) -> None:
    """写后结果审计落账失败 → 503「结果未确认」；写操作已发生，提示刷新核对。"""
    seen: list[dict[str, Any]] = []

    def flaky_sink(record: dict[str, Any]) -> None:
        seen.append(dict(record))
        if len(seen) == 2:
            raise RuntimeError("audit store flaked")

    h = make_harness(sink=flaky_sink)
    response = h.post("/members", VALID_CREATE_BODY)
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == _MSG_AUDIT_FAILED_AFTER
    assert len(h.backend.snapshot()) == 8  # 成员已创建（如实提示结果未确认）
    assert [record["result"] for record in seen] == ["attempt", "success"]
    assert "flaked" not in response.text


def test_fail_closed_revoke_failure_after_role_change_returns_503(make_harness, monkeypatch) -> None:
    """角色已变更但吊销会话失败 → 503 固定报文；角色保持已变更状态并记 failure 审计。"""
    h = make_harness()

    def boom(member_id: int) -> None:
        raise member_backend.MemberBackendUnavailable("revoke down")

    monkeypatch.setattr(h.backend, "revoke_sessions", boom)
    response = h.patch("/members/3", {"role": "readonly"})
    assert response.status_code == 503, response.text
    assert response.json()["detail"] == _MSG_REVOKE_FAILED
    assert h.backend.get_member(3).role == "readonly"
    assert [record["result"] for record in h.audit] == ["attempt", "failure"]
    assert "revoke down" not in response.text


# ---------------------------------------------------------------------------
# 保护规则（契约 K2 ②，路由层强制）
# ---------------------------------------------------------------------------
_CODE_PROTECTED = "E_SYSTEM_ADMIN_PROTECTED"
_CODE_LAST_ADMIN = "E_LAST_ADMIN"


def test_system_admin_cannot_be_disabled(make_harness) -> None:
    """系统超级管理员不可停用 → 409 E_SYSTEM_ADMIN_PROTECTED；状态不变；落 denied 审计。"""
    h = make_harness()
    response = h.post("/members/1/status", {"status": "disabled"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {
        "code": _CODE_PROTECTED, "message": "系统超级管理员不可停用，本次操作未执行",
    }
    assert h.backend.get_member(1).status == "active"
    assert [(r["action"], r["result"], r["target_id"]) for r in h.audit] == [("member.set_status", "denied", "1")]


def test_system_admin_cannot_be_demoted(make_harness) -> None:
    """系统超级管理员不可降级 → 409；角色不变；未调用吊销会话。"""
    h = make_harness()
    response = h.patch("/members/1", {"role": "member"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == _CODE_PROTECTED
    assert h.backend.get_member(1).role == "admin"
    assert h.backend.revoked_session_member_ids == ()
    assert [(r["action"], r["result"]) for r in h.audit] == [("member.update", "denied")]


def test_system_admin_profile_fields_stay_editable(make_harness) -> None:
    """对照：系统超级管理员只是不可停用 / 降级，资料字段（姓名 / 联系方式）仍可编辑。"""
    h = make_harness()
    response = h.patch("/members/1", {"display_name": "合成系统管理员改", "email": "syn_root@synthetic.invalid"})
    assert response.status_code == 200, response.text
    assert response.json() == {"id": 1, "updated": ["display_name", "email"]}
    assert h.backend.get_member(1).role == "admin"  # 角色未被触碰


def test_system_admin_password_cannot_be_reset_through_proxy(make_harness) -> None:
    """系统超级管理员的口令不能经本代理重置（防越权接管）→ 409 E_SYSTEM_ADMIN_PROTECTED。"""
    h = make_harness()
    response = h.post("/members/1/reset-password")
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == _CODE_PROTECTED
    assert "initial_password" not in response.text
    assert [(r["action"], r["result"]) for r in h.audit] == [("member.reset_password", "denied")]


def test_last_admin_cannot_be_disabled(make_harness) -> None:
    """唯一一名启用的管理员不可停用 → 409 E_LAST_ADMIN；状态不变；落 denied 审计。"""
    h = make_harness(seed=(_solo_admin_record(),))
    response = h.post("/members/50/status", {"status": "disabled"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {
        "code": _CODE_LAST_ADMIN, "message": "系统至少需要保留一名启用状态的管理员，本次操作未执行",
    }
    assert h.backend.get_member(50).status == "active"
    assert [(r["action"], r["result"], r["target_id"]) for r in h.audit] == [("member.set_status", "denied", "50")]


def test_last_admin_cannot_be_demoted(make_harness) -> None:
    h = make_harness(seed=(_solo_admin_record(),))
    response = h.patch("/members/50", {"role": "member"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == _CODE_LAST_ADMIN
    assert h.backend.get_member(50).role == "admin"
    assert h.backend.revoked_session_member_ids == ()


def _solo_admin_record() -> Any:
    """一名启用的（非系统）管理员：构造「最后一名管理员」场景。"""
    return member_backend.MemberRecord(
        id=50, username="synthetic_solo_admin", display_name="合成唯一管理员",
        dept_id=1, dept_name="院本部", role="admin", email=None, phone=None,
        status="active", is_system_admin=False, last_login_at=None, created_at=None,
    )


def _record(member_id: int, username: str, role: str, status: str = "active", *, system: bool = False) -> Any:
    return member_backend.MemberRecord(
        id=member_id, username=username, display_name=f"合成{username}", dept_id=1, dept_name="院本部",
        role=role, email=None, phone=None, status=status, is_system_admin=system,
        last_login_at=None, created_at=None,
    )


def test_second_to_last_admin_can_leave_when_another_active_admin_remains(make_harness) -> None:
    """对照（非空转）：还有另一名启用管理员时，停用与降级都放行——保护规则不是恒拦。"""
    seeds = (_record(61, "synthetic_adm_a", "admin"), _record(62, "synthetic_adm_b", "admin"), _record(63, "synthetic_usr_c", "member"))

    h = make_harness(seed=seeds)
    assert h.post("/members/62/status", {"status": "disabled"}).status_code == 200  # 61 仍在
    assert h.backend.get_member(62).status == "disabled"

    h = make_harness(seed=seeds)
    assert h.patch("/members/62", {"role": "member"}).status_code == 200  # 61 仍在
    assert h.backend.get_member(62).role == "member"
    assert h.backend.count_active_admins() == 1


def test_disabled_admin_does_not_count_toward_last_admin(make_harness) -> None:
    """已停用的管理员不计入：另一名启用管理员成为「最后一名」后不可再停用。"""
    h = make_harness(seed=(_record(71, "synthetic_adm_on", "admin"), _record(72, "synthetic_adm_off", "admin", "disabled")))
    response = h.post("/members/71/status", {"status": "disabled"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == _CODE_LAST_ADMIN
    assert h.backend.get_member(71).status == "active"


def test_admin_guards_do_not_apply_to_non_admins_or_to_enabling(make_harness) -> None:
    """对照：普通成员 / 只读成员的停用与角色调整不触发管理员保护；启用方向永不触发。"""
    h = make_harness(seed=(_record(81, "synthetic_only_member", "member"), _record(82, "synthetic_only_ro", "readonly", "disabled")))
    assert h.post("/members/81/status", {"status": "disabled"}).status_code == 200
    assert h.patch("/members/81", {"role": "readonly"}).status_code == 200
    assert h.post("/members/82/status", {"status": "active"}).status_code == 200


def test_promoting_a_member_to_admin_is_allowed(make_harness) -> None:
    """对照：把普通成员升为管理员不属于降级，放行（且同样吊销会话）。"""
    h = make_harness()
    response = h.patch("/members/3", {"role": "admin"})
    assert response.status_code == 200, response.text
    assert h.backend.get_member(3).role == "admin"
    assert h.backend.revoked_session_member_ids == (3,)
    assert h.backend.count_active_admins() == 3


# ---------------------------------------------------------------------------
# 吊销会话（契约 K2 ⑤）
# ---------------------------------------------------------------------------
def test_role_change_calls_backend_revoke_sessions(make_harness) -> None:
    """角色变更触发 ``backend.revoke_sessions``；仅改资料时不触发。"""
    h = make_harness()
    assert h.patch("/members/3", {"display_name": "只改姓名"}).status_code == 200
    assert h.backend.revoked_session_member_ids == ()
    assert h.patch("/members/3", {"role": "admin"}).status_code == 200  # 实际变更
    assert h.backend.revoked_session_member_ids == (3,)
    same = h.patch("/members/3", {"role": "admin"})  # 提交相同角色：不算变更
    assert same.status_code == 200
    assert h.backend.revoked_session_member_ids == (3,)


def test_reset_password_calls_backend_revoke_sessions(make_harness) -> None:
    """重置口令后同样吊销该成员登录态（基座重置口令接口自身不使旧登录态失效）。"""
    h = make_harness()
    assert h.post("/members/3/reset-password").status_code == 200
    assert h.backend.revoked_session_member_ids == (3,)


def test_disable_does_not_call_revoke_sessions_explicitly(make_harness) -> None:
    """停用不额外调用吊销（基座停用时自行使旧登录态失效，见 user.py:717-718）。"""
    h = make_harness()
    assert h.post("/members/3/status", {"status": "disabled"}).status_code == 200
    assert h.backend.revoked_session_member_ids == ()


# ---------------------------------------------------------------------------
# 手机号脱敏（契约 K2：只出脱敏值）
# ---------------------------------------------------------------------------
_MASKED_PHONE = re.compile(r"^\d{3}\*{4}\d{4}$")


def test_list_only_returns_masked_phone(make_harness) -> None:
    """列表只出 ``138****1234`` 形态的脱敏值；原始号码不出现在响应任何位置。"""
    h = make_harness()
    response = h.get("/members", params={"page_size": 100})
    raw_phones = ["13800000001", "13800000002", "13800000003", "13800000004", "13800000006"]
    for raw in raw_phones:
        assert raw not in response.text
    for item in response.json()["items"]:
        if item["username"] in {"synthetic_wang", "synthetic_off_admin"}:
            assert item["phone_masked"] is None  # 未填手机号
        else:
            assert _MASKED_PHONE.fullmatch(item["phone_masked"]), item
    assert response.json()["items"][0]["phone_masked"] == "138****0001"


@pytest.mark.parametrize("raw, expected", [
    ("13800000001", "138****0001"),
    ("12345678", "123*5678"),  # 恰 8 位：中间 1 颗星
    ("1234567", "*******"),  # 不足 8 位全遮蔽（任何非空输入都不会被原样返回）
    ("12345", "*****"),
    ("", None),
    (None, None),
])
def test_mask_phone_rules(raw: Any, expected: Any) -> None:
    """脱敏函数：长度 ≥ 8 保留前 3 后 4；< 8 全遮蔽；空值返回 None。"""
    masked = member_backend.mask_phone(raw)
    assert masked == expected
    if raw:
        assert masked != raw  # 非空输入必被改写（脱敏函数不存在「原样返回」分支）


def test_raw_phone_never_leaks_in_write_or_import_responses(make_harness) -> None:
    """新建 / 编辑 / 预检响应都不携带原始手机号（预检行也没有手机号键）。"""
    h = make_harness()
    created = h.post("/members", dict(VALID_CREATE_BODY, phone="13900000101"))
    assert "13900000101" not in created.text
    updated = h.patch("/members/3", {"phone": "13900000102"})
    assert "13900000102" not in updated.text
    csv_with_phone = make_csv(HEADER, "syn_api_imp_p,合成导入丙,路线一所,普通成员,,13900000103")
    preview = h.upload(csv_with_phone)
    assert preview.status_code == 200, preview.text
    assert "13900000103" not in preview.text
    assert "phone" not in preview.text


# ---------------------------------------------------------------------------
# 审计（契约 K2 ④；B3 子集：函数名含 audit_never_contains_password）
# ---------------------------------------------------------------------------
_TS_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+00:00$")
WRITE_OPERATIONS = ["create", "reset_password", "update", "set_status", "import"]


def _run_operation(h: Harness, operation: str) -> str | None:
    """执行一个写操作，返回该次响应里出现的初始口令（没有则为 ``None``）。"""
    if operation == "create":
        body = dict(VALID_CREATE_BODY, display_name="合成审计新建", email="audit_new@synthetic.invalid", phone="13900000077")
        return h.post("/members", body).json()["initial_password"]
    if operation == "reset_password":
        return h.post("/members/3/reset-password").json()["initial_password"]
    if operation == "update":
        h.patch("/members/3", {"display_name": "合成审计改名", "email": "audit_edit@synthetic.invalid", "phone": "13900000078"})
        return None
    if operation == "set_status":
        h.post("/members/3/status", {"status": "disabled"})
        return None
    if operation == "import":
        token = h.upload(CSV_OK).json()["confirm_token"]
        h.post("/members/import", {"confirm_token": token})
        return None
    raise AssertionError(f"未知操作 {operation}")


@pytest.mark.parametrize("operation", WRITE_OPERATIONS)
def test_audit_never_contains_password(make_harness, caplog, operation) -> None:
    """审计 sink 收到的全部记录恰为六键；绝不含初始口令，也绝不含请求体内容；日志零口令。"""
    caplog.set_level("DEBUG")
    # 非空转：证明日志捕获在线程池工作线程里同样有效（否则「日志零口令」是空断言）
    probe = threading.Thread(
        target=lambda: logging.getLogger("synthetic.caplog.probe").debug("caplog-thread-probe-alive")
    )
    probe.start()
    probe.join()
    assert "caplog-thread-probe-alive" in caplog.text

    h = make_harness()
    password = _run_operation(h, operation)
    assert h.audit, "写操作必须落审计"
    dumped = json.dumps(h.audit, ensure_ascii=False, default=str)
    for record in h.audit:
        assert tuple(record) == admin_members.AUDIT_FIELDS  # 键集合与键序逐字如契约
        assert record["operator_id"] == ADMIN_PAYLOAD["user_id"]
        assert isinstance(record["target_id"], str)
        assert record["result"] in {"attempt", "success", "failure", "denied"}
        assert _TS_PATTERN.match(record["ts"])
    if password is not None:
        assert password not in dumped
        assert password not in caplog.text
        assert password not in h.get("/members").text
        assert password not in h.get("/members/meta").text
    # 请求体内容（姓名 / 邮箱 / 手机号）不进审计。
    # 用户名是账号标识而非请求体内容：新建在拿到成员编号之前，其 attempt 记录以用户名
    # 作为目标标识（见 test_audit_records_two_phase_attempt_then_result），属设计内行为。
    for fragment in (
        "13900000077", "13900000078", "audit_new@synthetic.invalid", "audit_edit@synthetic.invalid",
        "合成审计新建", "合成审计改名", "合成接口新建",
    ):
        assert fragment not in dumped


def test_audit_records_two_phase_attempt_then_result(make_harness, monkeypatch) -> None:
    """两阶段审计：写前 ``attempt``、写后 ``success`` / ``failure``；保护拦截记 ``denied``。"""
    h = make_harness()
    created = h.post("/members", VALID_CREATE_BODY)
    assert created.status_code == 200, created.text
    new_id = created.json()["id"]
    h.post("/members/1/status", {"status": "disabled"})  # 系统超级管理员 → denied
    h.patch("/members/3", {"role": "readonly"})  # attempt → success

    def reject(*args: Any, **kwargs: Any) -> Any:
        raise member_backend.MemberBackendRejected("nope")

    monkeypatch.setattr(h.backend, "set_status", reject)
    h.post("/members/3/status", {"status": "active"})  # attempt → failure

    assert [(r["action"], r["target_id"], r["result"]) for r in h.audit] == [
        ("member.create", "syn_api_new", "attempt"),
        ("member.create", str(new_id), "success"),
        ("member.set_status", "1", "denied"),
        ("member.update", "3", "attempt"),
        ("member.update", "3", "success"),
        ("member.set_status", "3", "attempt"),
        ("member.set_status", "3", "failure"),
    ]


def test_audit_import_records_batch_attempt_then_each_created_member(make_harness) -> None:
    """导入：预检不落审计；确认导入记一条批次 ``attempt`` 与逐成员 ``success``。"""
    h = make_harness()
    token = h.upload(CSV_OK).json()["confirm_token"]
    assert h.audit == []
    assert h.post("/members/import", {"confirm_token": token}).status_code == 200
    assert [(r["action"], r["target_id"], r["result"]) for r in h.audit] == [
        ("member.import", "batch:2", "attempt"),
        ("member.import", "8", "success"),
        ("member.import", "9", "success"),
    ]


def test_audit_client_ip_prefers_valid_gateway_header(make_harness) -> None:
    """客户端 IP：优先取网关注入的合法 ``X-Real-IP``；非法或缺省退回直连对端地址。"""
    h = make_harness()
    h.post("/members/3/reset-password", headers={"X-Real-IP": "127.0.0.1"})
    assert h.audit[0]["client_ip"] == "127.0.0.1"
    h.post("/members/3/reset-password", headers={"X-Real-IP": "not-an-ip"})
    assert h.audit[2]["client_ip"] == "testclient"
    h.post("/members/3/reset-password")
    assert h.audit[4]["client_ip"] == "testclient"


def test_audit_sink_receives_exactly_six_keys_for_every_write(make_harness) -> None:
    """五个写端点各执行一次：每条记录的键集合与键序逐字等于契约六键。"""
    h = make_harness()
    h.post("/members", VALID_CREATE_BODY)
    h.patch("/members/3", {"display_name": "合成六键"})
    h.post("/members/3/status", {"status": "disabled"})
    h.post("/members/3/reset-password")
    token = h.upload(CSV_OK).json()["confirm_token"]
    h.post("/members/import", {"confirm_token": token})
    assert len(h.audit) == 2 + 2 + 2 + 2 + 3
    assert all(list(record) == list(admin_members.AUDIT_FIELDS) for record in h.audit)
    assert {record["action"] for record in h.audit} == {
        "member.create", "member.update", "member.set_status", "member.reset_password", "member.import",
    }


# ---------------------------------------------------------------------------
# 入参校验：422 一律通俗中文（不回显框架英文报文与入参原文）
# ---------------------------------------------------------------------------
_CJK = re.compile(r"[\u4e00-\u9fff]")
_ASCII_WORD = re.compile(r"[A-Za-z]{3,}")


def _assert_chinese_422(response: Any, phrase: str) -> None:
    """422：``detail`` 为中文字符串（非框架英文数组），含关键短语，不夹带英文术语。"""
    assert response.status_code == 422, response.text
    detail = response.json()["detail"]
    assert isinstance(detail, str), response.text
    assert phrase in detail, detail
    assert _CJK.search(detail)
    assert not _ASCII_WORD.search(detail), detail


_CREATE_422_CASES = [
    pytest.param({"username": "", "display_name": "合成", "dept_id": 2, "role": "member"}, "用户名不能为空", id="用户名为空"),
    pytest.param({"display_name": "合成", "dept_id": 2, "role": "member"}, "用户名须以字母或数字开头", id="缺用户名"),
    pytest.param({"username": "bad name", "display_name": "合成", "dept_id": 2, "role": "member"}, "用户名须以字母或数字开头", id="用户名非法"),
    pytest.param({"username": "syn_ok", "display_name": "", "dept_id": 2, "role": "member"}, "姓名不能为空", id="姓名为空"),
    pytest.param({"username": "syn_ok", "display_name": "合成", "dept_id": 2, "role": "超管"}, "角色「超管」不正确", id="角色非法"),
    pytest.param({"username": "syn_ok", "display_name": "合成", "dept_id": 2, "role": "member", "email": "不是邮箱"}, "邮箱格式不正确", id="邮箱非法"),
    pytest.param({"username": "syn_ok", "display_name": "合成", "dept_id": 2, "role": "member", "phone": "12345"}, "手机号格式不正确", id="手机号非法"),
    pytest.param({"username": "syn_ok", "display_name": "合成", "role": "member"}, "请选择部门", id="缺部门"),
    pytest.param({"username": "syn_ok", "display_name": "合成", "dept_id": None, "role": "member"}, "请选择部门", id="部门为空"),
    pytest.param({"username": "syn_ok", "display_name": "合成", "dept_id": "2", "role": "member"}, "部门信息格式不正确", id="部门类型错"),
    pytest.param({"username": "syn_ok", "display_name": "合成", "dept_id": 0, "role": "member"}, "部门信息格式不正确", id="部门越界"),
    pytest.param({"username": "syn_ok", "display_name": "合成", "dept_id": 2, "role": "member", "is_system_admin": True}, "不支持", id="夹带系统管理员标记"),
    pytest.param({"username": "syn_ok", "display_name": "合成", "dept_id": 2, "role": "member", "password": "x"}, "不支持", id="夹带口令"),
    pytest.param({"username": "syn_ok", "display_name": "合成", "dept_id": 2, "role": "member", "status": "active"}, "不支持", id="夹带状态"),
]


@pytest.mark.parametrize("body, phrase", _CREATE_422_CASES)
def test_create_rejects_invalid_payloads_with_422_chinese(make_harness, body, phrase) -> None:
    """新建的非法请求体：422 通俗中文；零写入、零审计（未通过校验不算一次操作）。"""
    h = make_harness()
    response = h.post("/members", body)
    _assert_chinese_422(response, phrase)
    assert len(h.backend.snapshot()) == 7
    assert h.audit == []


@pytest.mark.parametrize("raw", [b"", b"not-json", b"[1, 2]", b'"text"', b"\xff\xfe\x00\x01"], ids=["空体", "非JSON", "数组", "标量", "非UTF8"])
def test_malformed_json_bodies_return_422_chinese(make_harness, raw) -> None:
    """非 JSON / 非对象 / 空体 / 非 UTF-8：422 通俗中文（不回显框架英文）。"""
    h = make_harness()
    h.as_admin()
    response = h.client.post(
        PREFIX + "/members", content=raw, headers={"content-type": "application/json"},
    )
    _assert_chinese_422(response, "请求内容")
    assert len(h.backend.snapshot()) == 7


def test_update_rejects_empty_or_smuggled_bodies_with_422(make_harness) -> None:
    h = make_harness()
    _assert_chinese_422(h.patch("/members/3", {}), "至少填写一项")
    _assert_chinese_422(h.patch("/members/3", {"status": "disabled"}), "不支持")
    _assert_chinese_422(h.patch("/members/3", {"role": ""}), "角色不能为空")
    _assert_chinese_422(h.patch("/members/3", {"display_name": None}), "姓名格式不正确")
    assert h.backend.get_member(3).display_name == "合成成员张"


@pytest.mark.parametrize("body, phrase", [
    ({"status": "hacked"}, "状态取值不正确"),
    ({"status": ""}, "状态取值不正确"),
    ({}, "状态取值不正确"),
    ({"status": "disabled", "extra": 1}, "不支持"),
], ids=["未知状态", "空状态", "空体", "夹带字段"])
def test_status_rejects_invalid_bodies_with_422(make_harness, body, phrase) -> None:
    h = make_harness()
    _assert_chinese_422(h.post("/members/3/status", body), phrase)
    assert h.backend.get_member(3).status == "active"


@pytest.mark.parametrize("member_id", ["abc", "0", "-1", "1.5", "１２"], ids=["非数字", "零", "负数", "小数", "全角数字"])
def test_member_id_path_must_be_positive_ascii_integer(make_harness, member_id) -> None:
    h = make_harness()
    _assert_chinese_422(h.post(f"/members/{member_id}/status", {"status": "disabled"}), "成员编号")
    _assert_chinese_422(h.patch(f"/members/{member_id}", {"display_name": "合成改名"}), "成员编号")


@pytest.mark.parametrize("params, phrase", [
    ({"page": "abc"}, "页码"), ({"page": "0"}, "页码"),
    ({"page_size": "101"}, "每页条数"), ({"page_size": "0"}, "每页条数"), ({"page_size": "2.5"}, "每页条数"),
    ({"role": "hacker"}, "角色"), ({"status": "archived"}, "状态"), ({"dept_id": "abc"}, "部门编号"),
    ({"keyword": "x" * 33}, "搜索关键字"),
])
def test_list_rejects_invalid_query_params_with_422_chinese(make_harness, params, phrase) -> None:
    h = make_harness()
    _assert_chinese_422(h.get("/members", params=params), phrase)


def test_confirm_token_payload_validation_with_422(make_harness) -> None:
    h = make_harness()
    _assert_chinese_422(h.post("/members/import", {}), "预检凭证")
    _assert_chinese_422(h.post("/members/import", {"confirm_token": ""}), "预检凭证")
    _assert_chinese_422(h.post("/members/import", {"confirm_token": "x" * 129}), "预检凭证")
    _assert_chinese_422(h.post("/members/import", {"confirm_token": "abc", "extra": 1}), "不支持")


# ---------------------------------------------------------------------------
# 导入三步（契约 K2：下载模板 → 上传预检 → 确认导入）
# ---------------------------------------------------------------------------
_E_TOKEN_INVALID = "E_CONFIRM_TOKEN_INVALID"


def test_import_three_step_contract_shapes(make_harness) -> None:
    """模板 → 预检 → 确认导入：三步响应形态逐字如契约；预检不写；确认整批创建。"""
    h = make_harness()

    template = h.get("/members/import-template")
    assert template.status_code == 200, template.text
    assert template.headers["content-type"].startswith("text/csv")
    assert template.content.startswith(b"\xef\xbb\xbf")
    assert template.content[3:].decode("utf-8") == "用户名,姓名,部门,角色,邮箱,手机号\r\n"
    assert template.headers["content-disposition"] == 'attachment; filename="member_import_template.csv"'

    preview = h.upload(CSV_OK)
    assert preview.status_code == 200, preview.text
    data = preview.json()
    assert set(data) == PREVIEW_KEYS
    assert (data["total"], data["passed"], data["failed"]) == (2, 2, 0)
    assert all(set(row) == PREVIEW_ROW_KEYS for row in data["rows"])
    assert [row["line"] for row in data["rows"]] == [2, 3]
    assert data["rows"][0] == {
        "line": 2, "username": "syn_api_imp_a", "display_name": "合成导入甲",
        "dept_name": "路线一所", "role": "member", "verdict": "passed", "reason": None,
    }
    assert isinstance(data["confirm_token"], str) and len(data["confirm_token"]) == 32
    assert len(h.backend.snapshot()) == 7  # 预检不写入任何数据
    assert h.audit == []  # 预检不落审计

    confirm = h.post("/members/import", {"confirm_token": data["confirm_token"]})
    assert confirm.status_code == 200, confirm.text
    assert confirm.json() == {"created": 2, "total": 2}
    assert "initial_password" not in confirm.text  # 导入不返回口令（契约 K2）
    assert h.get("/members").json()["total"] == 9
    assert h.backend.username_exists("syn_api_imp_a") and h.backend.username_exists("syn_api_imp_b")


def test_import_preview_rejects_unusable_files_with_422_chinese(make_harness) -> None:
    """错表头 / 空文件 / 超限：422 通俗中文；不写数据，也不占用预检缓存。"""
    h = make_harness()
    _assert_chinese_422(h.upload(load_fixture("synthetic_member_import_wrong_header.csv")), "表头与模板不一致")
    _assert_chinese_422(h.upload(b""), "空的")
    _assert_chinese_422(h.upload(b"x" * (member_import.MAX_UPLOAD_BYTES + 1)), "导入文件过大")
    assert len(h.backend.snapshot()) == 7
    assert len(admin_members.PREVIEW_STORE) == 0


def test_import_preview_requires_the_file_field(make_harness) -> None:
    """multipart 里没有 ``file`` 字段 → 422 通俗中文。"""
    h = make_harness()
    h.as_admin()
    response = h.client.post(
        PREFIX + "/members/import-preview",
        files={"attachment": ("synthetic.csv", CSV_OK, "text/csv")},
    )
    _assert_chinese_422(response, "请选择要上传的导入文件")


def test_import_preview_rejects_non_multipart_body_with_422_chinese(make_harness) -> None:
    """非 multipart 请求体（JSON / 空体）→ 422 通俗中文，不回显框架英文报文。"""
    h = make_harness()
    h.as_admin()
    json_response = h.client.post(PREFIX + "/members/import-preview", json={"file": "synthetic.csv"})
    _assert_chinese_422(json_response, "请选择要上传的导入文件")
    empty_response = h.client.post(PREFIX + "/members/import-preview")
    _assert_chinese_422(empty_response, "请选择要上传的导入文件")
    assert len(h.backend.snapshot()) == 7


def test_import_preview_rejects_malformed_multipart_body_with_422_chinese(make_harness) -> None:
    """content-type 正确但报文体不是合法 multipart → 422 固定中文（修复前为 500）。

    R-D4：修复前 ``await request.form()`` 对畸形报文抛未处理异常 → 500；
    修复后收敛为固定中文，不回显报文原文、不回显框架英文异常。
    """
    h = make_harness()
    h.as_admin()
    response = h.client.post(
        PREFIX + "/members/import-preview",
        content=b"this-is-not-a-valid-multipart-payload",
        headers={"content-type": "multipart/form-data; boundary=aaaaaaaaaaaaaaaaaaaaaaaa"},
    )
    _assert_chinese_422(response, "上传文件格式无法识别")
    assert len(h.backend.snapshot()) == 7


def test_import_preview_accepts_gb18030_and_bom_files_via_api(make_harness) -> None:
    """GB18030（现场编码的真实非 UTF-8 字节）与带 BOM 的 UTF-8 文件都能预检通过。"""
    h = make_harness()
    gb18030_raw = load_fixture("synthetic_member_import_ok.csv").decode("utf-8").encode("gb18030")
    for raw in (gb18030_raw, load_fixture("synthetic_member_import_utf8_bom.csv")):
        response = h.upload(raw)
        assert response.status_code == 200, response.text
        assert response.json()["passed"] == 3


def test_import_confirm_with_unknown_token_returns_409(make_harness) -> None:
    h = make_harness()
    response = h.post("/members/import", {"confirm_token": "never-issued-token"})
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {
        "code": _E_TOKEN_INVALID,
        "message": "预检结果已失效（超过 10 分钟或已被使用），请重新上传文件预检",
    }
    assert len(h.backend.snapshot()) == 7


def test_import_confirm_token_is_single_use_via_api(make_harness) -> None:
    h = make_harness()
    token = h.upload(CSV_OK).json()["confirm_token"]
    assert h.post("/members/import", {"confirm_token": token}).status_code == 200
    again = h.post("/members/import", {"confirm_token": token})
    assert again.status_code == 409, again.text
    assert again.json()["detail"]["code"] == _E_TOKEN_INVALID
    assert h.get("/members").json()["total"] == 9  # 只导入了一次


def test_import_confirm_token_expires_after_ten_minutes_via_api(make_harness, monkeypatch) -> None:
    """TTL 10 分钟：第 599 秒可确认，第 600 秒整失效（注入可拨动的时钟）。"""
    now = [5000.0]
    h = make_harness()  # 先建装置，再替换其预检缓存（工厂夹具会重置缓存，顺序不可颠倒）
    monkeypatch.setattr(
        admin_members, "PREVIEW_STORE", member_import.PreviewTokenStore(clock=lambda: now[0])
    )
    first = h.upload(make_csv(HEADER, "syn_exp_a,合成过期甲,路线一所,普通成员,,")).json()["confirm_token"]
    now[0] += 599
    assert h.post("/members/import", {"confirm_token": first}).status_code == 200
    second = h.upload(make_csv(HEADER, "syn_exp_b,合成过期乙,路线一所,普通成员,,")).json()["confirm_token"]
    now[0] += 600
    response = h.post("/members/import", {"confirm_token": second})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == _E_TOKEN_INVALID
    assert not h.backend.username_exists("syn_exp_b")


def test_import_confirm_token_is_bound_to_operator_via_api(make_harness) -> None:
    """他人拿到的令牌不可用，且不会烧毁原操作者的令牌；审计操作者是原操作者。"""
    h = make_harness()
    token = h.upload(CSV_OK).json()["confirm_token"]  # 操作者 9001
    _use_identity(h.client, h.tokens["second_admin"])
    other = h.client.post(PREFIX + "/members/import", json={"confirm_token": token})
    assert other.status_code == 409, other.text
    assert other.json()["detail"]["code"] == _E_TOKEN_INVALID
    assert h.post("/members/import", {"confirm_token": token}).status_code == 200
    assert {record["operator_id"] for record in h.audit} == {9001}


def test_import_confirm_rejects_failed_rows_and_writes_nothing(make_harness) -> None:
    h = make_harness()
    mixed = make_csv(HEADER, "syn_mix_ok,合成混合甲,路线一所,普通成员,,", "synthetic_zhang,占用,路线一所,普通成员,,")
    data = h.upload(mixed).json()
    assert (data["passed"], data["failed"]) == (1, 1)
    response = h.post("/members/import", {"confirm_token": data["confirm_token"]})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "E_IMPORT_HAS_FAILED_ROWS"
    assert not h.backend.username_exists("syn_mix_ok")
    assert h.audit == []  # 未执行任何写，不落审计


def test_import_is_atomic_when_a_row_becomes_invalid_after_preview(make_harness) -> None:
    """预检之后某行用户名被占用 → 确认导入整批不写入，409 E_IMPORT_VALIDATION_FAILED。"""
    h = make_harness()
    token = h.upload(CSV_OK).json()["confirm_token"]
    h.backend.create_member(
        member_backend.NewMember("syn_api_imp_a", "被抢先注册", 2, "member"),
        password=member_backend.generate_initial_password(),
    )
    response = h.post("/members/import", {"confirm_token": token})
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "E_IMPORT_VALIDATION_FAILED"
    assert not h.backend.username_exists("syn_api_imp_b")
    assert h.get("/members").json()["total"] == 8
    assert [(r["action"], r["target_id"], r["result"]) for r in h.audit] == [
        ("member.import", "batch:2", "attempt"),
        ("member.import", "batch:2", "failure"),
    ]


def test_import_confirm_requires_audit_sink_but_keeps_token_when_sink_missing(make_harness) -> None:
    """预检不需要审计 sink；确认导入需要。sink 未注入时 503、零写入，令牌不被消耗。"""
    h = make_harness(sink=False)
    token = h.upload(CSV_OK).json()["confirm_token"]
    response = h.post("/members/import", {"confirm_token": token})
    assert response.status_code == 503, response.text
    assert "member_audit_sink" in response.json()["detail"]
    assert len(h.backend.snapshot()) == 7
    assert len(admin_members.PREVIEW_STORE) == 1  # 令牌仍在（注入 sink 后可继续确认）


# ---------------------------------------------------------------------------
# seam 层：内存 fake
# ---------------------------------------------------------------------------
def test_in_memory_backend_username_exists_ignores_case_and_includes_disabled() -> None:
    backend = member_backend.InMemoryMemberBackend()
    assert backend.username_exists("SYNTHETIC_ZHANG") is True
    assert backend.get_member(4).status == "disabled"
    assert backend.username_exists("synthetic_li") is True  # 已停用同样算占用
    assert backend.username_exists("") is False
    assert backend.username_exists("ghost") is False


def test_in_memory_backend_instances_do_not_share_state() -> None:
    first = member_backend.InMemoryMemberBackend()
    second = member_backend.InMemoryMemberBackend()
    first.create_member(
        member_backend.NewMember("syn_iso", "合成隔离", 2, "member"),
        password=member_backend.generate_initial_password(),
    )
    assert len(first.snapshot()) == 8 and len(second.snapshot()) == 7
    assert member_backend.InMemoryMemberBackend(seed=False).snapshot() == ()
    assert len(member_backend.SEED_MEMBERS) == 7  # 种子常量未被污染


def test_in_memory_backend_rejects_bad_writes() -> None:
    backend = member_backend.InMemoryMemberBackend()
    with pytest.raises(member_backend.MemberBackendRejected):
        backend.update_member(3, {"username": "x"})  # 不可改用户名
    with pytest.raises(member_backend.MemberBackendRejected):
        backend.update_member(3, {"dept_id": 99})
    with pytest.raises(member_backend.MemberBackendRejected):
        backend.update_member(3, {"display_name": ""})
    with pytest.raises(member_backend.MemberBackendNotFound):
        backend.update_member(999, {"display_name": "合成"})
    with pytest.raises(member_backend.MemberBackendNotFound):
        backend.is_system_admin(999)
    with pytest.raises(member_backend.MemberBackendRejected):
        backend.set_status(3, "archived")
    with pytest.raises(member_backend.MemberBackendConflict):
        backend.create_member(
            member_backend.NewMember("synthetic_zhang", "重名", 2, "member"),
            password=member_backend.generate_initial_password(),
        )
    assert backend.snapshot() == member_backend.SEED_MEMBERS  # 上述失败写入均未改动状态


def test_in_memory_backend_never_stores_plaintext_password() -> None:
    backend = member_backend.InMemoryMemberBackend()
    first = member_backend.generate_initial_password()
    second = member_backend.generate_initial_password()
    backend.create_member(member_backend.NewMember("syn_pw", "合成口令", 2, "member"), password=first)
    backend.reset_password(3, new_password=second)
    assert backend.plaintext_passwords_in_memory([first, second]) == []


# ---------------------------------------------------------------------------
# seam 层：BISHENG 客户端骨架（httpx.MockTransport，绝不触网）
# ---------------------------------------------------------------------------
_SK_TOKEN = _synthetic_service_token()


def _skeleton(handler: Any, token: str | None = None) -> Any:
    """构造一个绝不出网的骨架实例（注入 MockTransport）。"""
    return member_backend.BishengMemberBackend(
        base_url=_SYN_BASE_URL,
        token=token or _SK_TOKEN,
        http_client=httpx.Client(transport=httpx.MockTransport(handler)),
    )


@pytest.mark.parametrize("environ", [
    pytest.param({}, id="全缺"),
    pytest.param({"JTY_MEMBER_BACKEND_BASE_URL": _SYN_BASE_URL}, id="缺令牌"),
    pytest.param({member_backend.ENV_NAME_MEMBER_BACKEND_TOKEN: _synthetic_service_token()}, id="缺地址"),
    pytest.param({"JTY_MEMBER_BACKEND_BASE_URL": "   ", "JTY_MEMBER_BACKEND_TOKEN": "  "}, id="全空白"),
])
def test_skeleton_from_env_unconfigured_raises_not_configured(environ) -> None:
    """未配置（缺地址 / 缺令牌 / 空白）→ MemberBackendNotConfigured（Fail-Closed）。"""
    with pytest.raises(member_backend.MemberBackendNotConfigured):
        member_backend.BishengMemberBackend.from_env(environ)
    # 两个环境变量名即 .env.example 的占位键
    assert member_backend.ENV_NAME_MEMBER_BACKEND_BASE_URL == "JTY_MEMBER_BACKEND_BASE_URL"


_CREDENTIALED_URL = "http://" + "syn_user" + ":" + "syn_pass" + "@base.synthetic.invalid"
_BAD_CONFIGS = [
    ("base.synthetic.invalid:7860", "缺协议"),
    ("ftp://base.synthetic.invalid", "非http协议"),
    (_CREDENTIALED_URL, "地址内嵌凭据"),
    ("http://base.synthetic.invalid/api", "地址带路径"),
    ("http://base.synthetic.invalid?x=1", "地址带查询串"),
]


@pytest.mark.parametrize("base_url, case_id", _BAD_CONFIGS, ids=[case for _, case in _BAD_CONFIGS])
def test_skeleton_rejects_malformed_base_url(base_url, case_id) -> None:
    """基座地址形态不合规 → MemberBackendNotConfigured。"""
    with pytest.raises(member_backend.MemberBackendNotConfigured):
        member_backend.BishengMemberBackend(base_url=base_url, token=_SK_TOKEN)


@pytest.mark.parametrize("token", [
    pytest.param("", id="空令牌"),
    pytest.param("bad token", id="含空格"),
    pytest.param("abc;def", id="含分号"),
    pytest.param("abc\r\ndef", id="含换行"),
    pytest.param("令牌", id="非ASCII"),
])
def test_skeleton_rejects_malformed_token(token) -> None:
    """服务令牌形态不合规（防 Cookie 头注入）→ MemberBackendNotConfigured。"""
    with pytest.raises(member_backend.MemberBackendNotConfigured):
        member_backend.BishengMemberBackend(base_url=_SYN_BASE_URL, token=token)


def test_skeleton_call_api_sends_login_cookie_under_api_prefix() -> None:
    """调用管线：登录态经 cookie ``access_token_cookie`` 携带，路径落在 ``/api/v1`` 前缀下。"""
    seen: dict[str, Any] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen.update(
            method=request.method,
            url=str(request.url),
            cookie=request.headers.get("cookie"),
            body=json.loads(request.content) if request.content else None,
        )
        return httpx.Response(201, json={"status_code": 200, "status_message": "SUCCESS", "data": {"total": 1}})

    skeleton = _skeleton(handler)
    assert skeleton.call_api("GET", "/user/list", params={"page_num": 1}) == {"total": 1}
    assert seen["method"] == "GET"
    assert seen["url"] == _SYN_BASE_URL + "/api/v1/user/list?page_num=1"
    assert seen["cookie"] == "access_token_cookie=" + _SK_TOKEN
    assert seen["body"] is None

    skeleton.call_api("POST", "/user/update", json_body={"user_id": 3})
    assert seen["method"] == "POST" and seen["body"] == {"user_id": 3}


def test_skeleton_call_api_rejects_path_not_starting_with_slash() -> None:
    skeleton = _skeleton(lambda request: httpx.Response(500))
    with pytest.raises(ValueError):
        skeleton.call_api("GET", "user/list")
    with pytest.raises(ValueError):
        skeleton.call_api("GET", "//evil.synthetic.invalid/x")


_SKELETON_FAILURES = [
    pytest.param(httpx.Response(200, json={"status_code": 500, "status_message": "inner detail"}), member_backend.MemberBackendRejected, id="业务错误"),
    pytest.param(httpx.Response(200, json={"status_code": 400, "status_message": "x"}), member_backend.MemberBackendRejected, id="业务错误400"),
    pytest.param(httpx.Response(401, json={"detail": "x"}), member_backend.MemberBackendUnavailable, id="401"),
    pytest.param(httpx.Response(403, text="forbidden"), member_backend.MemberBackendUnavailable, id="403"),
    pytest.param(httpx.Response(500, text="server error detail"), member_backend.MemberBackendUnavailable, id="500"),
    pytest.param(httpx.Response(502, text="bad gateway"), member_backend.MemberBackendUnavailable, id="502"),
    pytest.param(httpx.Response(200, text="not json"), member_backend.MemberBackendUnavailable, id="非JSON"),
    pytest.param(httpx.Response(200, json={"detail": "no envelope"}), member_backend.MemberBackendUnavailable, id="无信封"),
    pytest.param(httpx.Response(200, json=[1, 2]), member_backend.MemberBackendUnavailable, id="信封非对象"),
]


@pytest.mark.parametrize("response, expected", _SKELETON_FAILURES)
def test_skeleton_call_api_converges_failures_without_upstream_text(response, expected) -> None:
    """基座各类失败收敛为固定异常：2xx 信封业务码非 200 → Rejected；其余 → Unavailable；不带上游原文。"""
    skeleton = _skeleton(lambda request, resp=response: resp)
    with pytest.raises(expected) as excinfo:
        skeleton.call_api("POST", "/user/update", json_body={"user_id": 1})
    message = str(excinfo.value)
    assert "inner detail" not in message
    assert "server error detail" not in message
    assert "bad gateway" not in message
    assert _SK_TOKEN not in message


@pytest.mark.parametrize("error", [
    pytest.param(httpx.ConnectError("connect failed"), id="连接失败"),
    pytest.param(httpx.ReadTimeout("read timed out"), id="读超时"),
    pytest.param(httpx.ConnectTimeout("connect timed out"), id="连接超时"),
])
def test_skeleton_call_api_maps_transport_errors_to_unavailable(error) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise error

    with pytest.raises(member_backend.MemberBackendUnavailable) as excinfo:
        _skeleton(handler).call_api("GET", "/user/list")
    assert type(error).__name__ in str(excinfo.value)
    assert "failed" not in str(excinfo.value) and "timed out" not in str(excinfo.value)


def test_skeleton_protocol_methods_raise_not_implemented_without_network() -> None:
    """骨架协议方法全部抛 MemberBackendNotImplemented，且全程零网络请求（部署期联调项 R1 / R2）。"""
    network: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        network.append(request)
        return httpx.Response(500)

    skeleton = _skeleton(handler)
    generator = member_backend.generate_initial_password
    member = member_backend.NewMember("syn_x", "合成", 2, "member")
    calls = [
        lambda: skeleton.list_members(),
        lambda: skeleton.get_meta(),
        lambda: skeleton.get_member(1),
        lambda: skeleton.username_exists("a"),
        lambda: skeleton.count_active_admins(),
        lambda: skeleton.is_system_admin(1),
        lambda: skeleton.create_member(member, password=generator()),
        lambda: skeleton.create_members([member], passwords=[generator()]),
        lambda: skeleton.update_member(1, {"display_name": "合成"}),
        lambda: skeleton.set_status(1, "disabled"),
        lambda: skeleton.reset_password(1, new_password=generator()),
        lambda: skeleton.revoke_sessions(1),
    ]
    assert len(calls) == 12  # 协议方法数
    for call in calls:
        with pytest.raises(member_backend.MemberBackendNotImplemented) as excinfo:
            call()
        assert isinstance(excinfo.value, NotImplementedError)
        assert "部署期联调项" in str(excinfo.value)
    assert network == []


def test_skeleton_repr_does_not_leak_config() -> None:
    skeleton = _skeleton(lambda request: httpx.Response(500))
    rendered = repr(skeleton)
    assert _SK_TOKEN not in rendered
    assert _SYN_BASE_URL not in rendered


def test_skeleton_close_only_closes_owned_client() -> None:
    injected = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(500)))
    member_backend.BishengMemberBackend(base_url=_SYN_BASE_URL, token=_SK_TOKEN, http_client=injected).close()
    assert not injected.is_closed  # 注入的客户端由注入方负责
    injected.close()
    owned = member_backend.BishengMemberBackend(base_url=_SYN_BASE_URL, token=_SK_TOKEN)
    owned.close()  # 自建客户端由自己释放（不发出任何请求）


# ---------------------------------------------------------------------------
# 部署占位（红线 7：配置走 .env.example 占位）
# ---------------------------------------------------------------------------
def test_env_example_declares_member_backend_placeholders_only() -> None:
    """``deploy/.env.example`` 的成员后端两键均为占位值，且与骨架读取的环境变量名一致。"""
    text = (REPO_ROOT / "deploy" / ".env.example").read_text(encoding="utf-8")
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    base_value = values[member_backend.ENV_NAME_MEMBER_BACKEND_BASE_URL]
    token_value = values[member_backend.ENV_NAME_MEMBER_BACKEND_TOKEN]
    assert base_value.startswith("http://changeme-")  # 占位地址，不是真实内网地址
    assert not re.search(r"\d{1,3}(\.\d{1,3}){3}", base_value)  # 无 IPv4 字面量
    assert token_value.startswith("changeme-")
    # 骨架会对真实部署值做形态校验：占位地址能通过地址形态校验，占位令牌同样合法
    placeholder_client = member_backend.BishengMemberBackend(base_url=base_value, token=token_value)
    placeholder_client.close()
