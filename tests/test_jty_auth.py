# -*- coding: utf-8 -*-
"""tests/test_jty_auth.py —— 鉴权域用例（Phase 1C · 分支 A · 裁决 J6 / 契约 K3）。

验收覆盖：
- **请求时 Fail-Closed**（J6）：不设 ``BISHENG_JWT_SECRET`` 时模块可加载、
  ``create_app`` 不受影响；首次受保护请求缺失密钥 → 401 固定中文报文；
  长度非 64 位 → 500 配置错误固定报文；验签失败 → 401；
- **双通道**：cookie ``access_token_cookie`` 优先，``Authorization: Bearer`` 次之
  （实施方案 §6.1 权威形态）；
- **RBAC**（契约 K3）：``require_roles`` 交集校验（403 固定报文）；
- **seam**：``app.state.jty_identity_resolver`` 覆盖 payload 声明（部署期挂点）。

安全纪律：测试签发用 **pyjwt + 测试专用合成密钥**（运行时拼接的 64 字符合成
串，非真实密钥，不以完整字面量出现在源码中）；不连真 Redis / 真库。
导入纪律：auth 模块以唯一私有名 ``jty_core_auth`` 加载。
"""

from __future__ import annotations

import asyncio
import importlib.util
import os
import sys
from pathlib import Path
from typing import Any

import jwt
import pytest
from fastapi import HTTPException
from starlette.requests import Request

# ---------------------------------------------------------------------------
# 路径与被测模块加载（唯一私有模块名）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = (REPO_ROOT / "jty-extensions" / "app").resolve()
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

_MODULE_NAME = "jty_core_auth"
_SPEC = importlib.util.spec_from_file_location(
    _MODULE_NAME, str(APP_DIR / "core" / "auth.py")
)
assert _SPEC is not None and _SPEC.loader is not None
auth = importlib.util.module_from_spec(_SPEC)
sys.modules[_MODULE_NAME] = auth
_SPEC.loader.exec_module(auth)


# ---------------------------------------------------------------------------
# 合成凭据构造（运行时拼接，64 字符；绝不以完整字面量入库）
# ---------------------------------------------------------------------------
def _synthetic_jwt_secret() -> str:
    """构造 64 字符合成验签密钥（运行时拼接）。"""
    return "jty-synthetic-secret-" + "a1b2c3d4e5f60718" * 2 + "9z8y7x6w5v0"
    # 长度 = 21 + 32 + 11 = 64


def _other_synthetic_secret() -> str:
    """另一把 64 字符合成密钥（用于"错误密钥签发"场景，与主密钥不同源）。"""
    return "jty-synthetic-secret-" + "ff0e1d2c3b4a5968" * 2 + "1a2b3c4d5e0"
    # 长度 = 21 + 32 + 11 = 64


def _assert_len64(value: str) -> None:
    assert len(value) == 64, f"合成密钥长度必须为 64，实际 {len(value)}"


#: 合成身份 payload（全部为合成值）
SYNTHETIC_PAYLOAD: dict[str, Any] = {
    "user_id": 42,
    "user_name": "合成用户甲",
    "tenant_id": 1,
    "roles": ["leader_academy"],
    "dept_ids": [3, 7],
}


def _issue(payload: dict[str, Any], secret: str, algorithm: str = "HS256") -> str:
    """用 pyjwt 签发测试 token（测试专用合成密钥）。"""
    return jwt.encode(payload, secret, algorithm=algorithm)


class _FakeState:
    """app.state 替身（seam 注入用）。"""


class _FakeApp:
    """scope['app'] 替身：只提供 state（不建真实 FastAPI 应用）。"""

    def __init__(self) -> None:
        self.state = _FakeState()


def _make_request(
    *,
    cookie_token: str | None = None,
    bearer_token: str | None = None,
    app: Any | None = None,
) -> Request:
    """构造 starlette Request（不发起真实 HTTP）。"""
    headers: list[tuple[bytes, bytes]] = []
    if cookie_token is not None:
        headers.append((b"cookie", f"access_token_cookie={cookie_token}".encode("utf-8")))
    if bearer_token is not None:
        headers.append((b"authorization", f"Bearer {bearer_token}".encode("utf-8")))
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/v1/smart-query/validate",
        "headers": headers,
        "app": app if app is not None else _FakeApp(),
    }
    return Request(scope)


def _call_identity(request: Request) -> auth.BishengIdentity:
    """同步驱动 async 依赖（不依赖 pytest-asyncio 插件）。"""
    return asyncio.run(auth.get_current_identity(request))


@pytest.fixture(autouse=True)
def _clean_secret_env(monkeypatch: pytest.MonkeyPatch):
    """每个用例开始前清空两个密钥环境变量（monkeypatch 自动还原，不污染进程）。"""
    monkeypatch.delenv(auth.ENV_NAME_JWT, raising=False)
    monkeypatch.delenv(auth.ENV_NAME_JWT_ALG, raising=False)


# ---------------------------------------------------------------------------
# J6：请求时 Fail-Closed（import 期零强制）
# ---------------------------------------------------------------------------
def test_module_import_does_not_require_secret_env() -> None:
    """模块加载不依赖 BISHENG_JWT_SECRET（J6：import 期零强制）。

    本测试文件顶层加载 auth 模块时进程未设置过该环境变量（夹具已清空），
    能走到这里即证明 import 期无强制；并断言模块不含模块级密钥常量。
    """
    assert not os.environ.get(auth.ENV_NAME_JWT)
    assert not hasattr(auth, "JWT_SECRET")
    assert not hasattr(auth, "BISHENG_JWT_SECRET")


def test_missing_secret_returns_401_fixed_message() -> None:
    """缺密钥 → 401 固定中文报文（不泄露配置状态）。"""
    request = _make_request(bearer_token=_issue(SYNTHETIC_PAYLOAD, _synthetic_jwt_secret()))
    with pytest.raises(HTTPException) as excinfo:
        _call_identity(request)
    assert excinfo.value.status_code == 401
    assert excinfo.value.detail == "服务未配置登录态验签密钥，拒绝处理本次请求"


@pytest.mark.parametrize("length", [32, 63, 65, 128])
def test_bad_length_secret_is_config_error_500(monkeypatch: pytest.MonkeyPatch, length: int) -> None:
    """长度非 64 位 → 按配置错误处理（500 固定报文，红线 7）。

    注：空串等价"缺失"（走 401 分支），由 test_missing_secret_returns_401 覆盖，
    故不在本参数化内。
    """
    monkeypatch.setenv(auth.ENV_NAME_JWT, "x" * length)
    request = _make_request(bearer_token=_issue(SYNTHETIC_PAYLOAD, _synthetic_jwt_secret()))
    with pytest.raises(HTTPException) as excinfo:
        _call_identity(request)
    assert excinfo.value.status_code == 500
    assert "64 位" in str(excinfo.value.detail)


# ---------------------------------------------------------------------------
# 验签与双通道
# ---------------------------------------------------------------------------
def test_valid_token_bearer_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    """Bearer 通道：合法 token → 身份解析正确。"""
    secret = _synthetic_jwt_secret()
    _assert_len64(secret)
    monkeypatch.setenv(auth.ENV_NAME_JWT, secret)
    request = _make_request(bearer_token=_issue(SYNTHETIC_PAYLOAD, secret))
    identity = _call_identity(request)
    assert identity.user_id == 42
    assert identity.user_name == "合成用户甲"
    assert identity.tenant_id == 1
    assert identity.roles == {"leader_academy"}
    assert identity.dept_ids == [3, 7]


def test_valid_token_cookie_channel(monkeypatch: pytest.MonkeyPatch) -> None:
    """cookie 通道（零二次登录依赖形态）：合法 token → 身份解析正确。"""
    secret = _synthetic_jwt_secret()
    monkeypatch.setenv(auth.ENV_NAME_JWT, secret)
    request = _make_request(cookie_token=_issue(SYNTHETIC_PAYLOAD, secret))
    identity = _call_identity(request)
    assert identity.user_id == 42
    assert identity.roles == {"leader_academy"}


def test_cookie_preferred_over_bearer(monkeypatch: pytest.MonkeyPatch) -> None:
    """双通道并存 → cookie 优先（§6.1 权威形态）。"""
    secret = _synthetic_jwt_secret()
    monkeypatch.setenv(auth.ENV_NAME_JWT, secret)
    cookie_payload = dict(SYNTHETIC_PAYLOAD, user_id=101)
    bearer_payload = dict(SYNTHETIC_PAYLOAD, user_id=202)
    request = _make_request(
        cookie_token=_issue(cookie_payload, secret),
        bearer_token=_issue(bearer_payload, secret),
    )
    identity = _call_identity(request)
    assert identity.user_id == 101


def test_invalid_signature_returns_401(monkeypatch: pytest.MonkeyPatch) -> None:
    """错误密钥签发的 token → 401 固定报文。"""
    monkeypatch.setenv(auth.ENV_NAME_JWT, _synthetic_jwt_secret())
    forged = _issue(SYNTHETIC_PAYLOAD, _other_synthetic_secret())
    request = _make_request(bearer_token=forged)
    with pytest.raises(HTTPException) as excinfo:
        _call_identity(request)
    assert excinfo.value.status_code == 401
    assert excinfo.value.detail == "令牌验签失败，请重新登录"


def test_expired_token_returns_401(monkeypatch: pytest.MonkeyPatch) -> None:
    """过期 token → 401 固定报文。"""
    monkeypatch.setenv(auth.ENV_NAME_JWT, _synthetic_jwt_secret())
    expired_payload = dict(SYNTHETIC_PAYLOAD, exp=1000000000)  # 2001 年（早已过期）
    request = _make_request(bearer_token=_issue(expired_payload, _synthetic_jwt_secret()))
    with pytest.raises(HTTPException) as excinfo:
        _call_identity(request)
    assert excinfo.value.status_code == 401


def test_token_missing_user_id_claim_returns_401(monkeypatch: pytest.MonkeyPatch) -> None:
    """缺 user_id 声明 → 401（Fail-Closed，不默认匿名身份）。"""
    monkeypatch.setenv(auth.ENV_NAME_JWT, _synthetic_jwt_secret())
    payload = {"user_name": "合成用户乙"}
    request = _make_request(bearer_token=_issue(payload, _synthetic_jwt_secret()))
    with pytest.raises(HTTPException) as excinfo:
        _call_identity(request)
    assert excinfo.value.status_code == 401
    assert excinfo.value.detail == "令牌缺少必要的身份声明"


def test_no_token_returns_401() -> None:
    """无任何凭据 → 401 固定报文。"""
    request = _make_request()
    with pytest.raises(HTTPException) as excinfo:
        _call_identity(request)
    assert excinfo.value.status_code == 401
    assert excinfo.value.detail == "未登录或会话已失效"


def test_alg_env_override_is_honored(monkeypatch: pytest.MonkeyPatch) -> None:
    """BISHENG_JWT_ALG 覆盖缺省 HS256（同 alg 签发可验，异 alg 拒绝）。"""
    secret = _synthetic_jwt_secret()
    monkeypatch.setenv(auth.ENV_NAME_JWT, secret)
    monkeypatch.setenv(auth.ENV_NAME_JWT_ALG, "HS512")
    request = _make_request(bearer_token=_issue(SYNTHETIC_PAYLOAD, secret, algorithm="HS512"))
    identity = _call_identity(request)
    assert identity.user_id == 42

    mismatched = _issue(SYNTHETIC_PAYLOAD, secret, algorithm="HS256")
    request2 = _make_request(bearer_token=mismatched)
    with pytest.raises(HTTPException) as excinfo:
        _call_identity(request2)
    assert excinfo.value.status_code == 401


def test_garbage_token_returns_401(monkeypatch: pytest.MonkeyPatch) -> None:
    """非 JWT 文本 → 401（DecodeError 亦属 PyJWTError 家族）。"""
    monkeypatch.setenv(auth.ENV_NAME_JWT, _synthetic_jwt_secret())
    request = _make_request(bearer_token="not-a-jwt-token")
    with pytest.raises(HTTPException) as excinfo:
        _call_identity(request)
    assert excinfo.value.status_code == 401


# ---------------------------------------------------------------------------
# 契约 K3：require_roles 交集校验
# ---------------------------------------------------------------------------
def _run_checker(roles: set[str], allowed: tuple[str, ...]) -> auth.BishengIdentity:
    checker = auth.require_roles(*allowed)
    identity = auth.BishengIdentity(
        user_id=42, user_name="合成用户甲", tenant_id=1, dept_ids=[3, 7], roles=roles
    )
    return asyncio.run(checker(identity))


def test_require_roles_passes_on_intersection() -> None:
    """角色交集非空 → 放行并返回身份。"""
    identity = _run_checker({"leader_branch", "ict_admin"}, ("admin", "leader_branch"))
    assert identity.user_id == 42


def test_require_roles_forbids_without_intersection() -> None:
    """角色无交集 → 403 固定报文。"""
    with pytest.raises(HTTPException) as excinfo:
        _run_checker({"employee"}, ("admin", "leader_academy"))
    assert excinfo.value.status_code == 403
    assert excinfo.value.detail == "无权访问该专属应用"


def test_require_roles_forbids_empty_roles() -> None:
    """无任何角色 → 403（Fail-Closed）。"""
    with pytest.raises(HTTPException) as excinfo:
        _run_checker(set(), ("admin",))
    assert excinfo.value.status_code == 403


# ---------------------------------------------------------------------------
# seam：identity resolver 覆盖 payload 声明（部署期组织库/Redis 复核挂点）
# ---------------------------------------------------------------------------
def test_identity_resolver_overrides_payload_claims(monkeypatch: pytest.MonkeyPatch) -> None:
    """注入 resolver 后 roles/dept_ids 以 resolver 返回为准（覆盖 payload）。"""
    secret = _synthetic_jwt_secret()
    monkeypatch.setenv(auth.ENV_NAME_JWT, secret)
    fake_app = _FakeApp()

    def _resolver(user_id: int) -> dict[str, Any]:
        assert user_id == 42
        return {"roles": ["ict_admin"], "dept_ids": [99]}

    fake_app.state.jty_identity_resolver = _resolver
    request = _make_request(bearer_token=_issue(SYNTHETIC_PAYLOAD, secret), app=fake_app)
    identity = _call_identity(request)
    assert identity.roles == {"ict_admin"}
    assert identity.dept_ids == [99]


def test_identity_resolver_none_means_deny_by_default(monkeypatch: pytest.MonkeyPatch) -> None:
    """resolver 返回 None = 查无身份 → 角色集合为空（deny-by-default，经 RBAC 403）。

    安全语义：resolver（部署期接组织库）返回 None 表示该用户在组织侧不存在或
    已被禁用——**绝不**回退信任 token payload 声明（token 可能属于已吊销用户），
    而是让角色集合为空，由 require_roles 交集校验自然拒绝。
    """
    secret = _synthetic_jwt_secret()
    monkeypatch.setenv(auth.ENV_NAME_JWT, secret)
    fake_app = _FakeApp()
    fake_app.state.jty_identity_resolver = lambda user_id: None
    request = _make_request(bearer_token=_issue(SYNTHETIC_PAYLOAD, secret), app=fake_app)
    identity = _call_identity(request)
    assert identity.roles == set()
    assert identity.dept_ids == []

    # 空 roles 经 require_roles 必然 403（Fail-Closed 闭环）
    checker = auth.require_roles("admin", "leader_academy")
    with pytest.raises(HTTPException) as excinfo:
        asyncio.run(checker(identity))
    assert excinfo.value.status_code == 403
