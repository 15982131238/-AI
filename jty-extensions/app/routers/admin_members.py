# -*- coding: utf-8 -*-
"""routers.admin_members —— 成员管理后端代理路由（Phase 1D · 分支 B · 契约 K2）。

薄代理层：把成员管理的读写请求经可注入的后端 seam 转发到 BISHENG 账号系统，
**不连任何真库、不直写数据库**（红线 6）。数据一律经 ``app.state.member_backend``
注入；写操作另需 ``app.state.member_audit_sink``；任一未注入即 **503** 固定中文
报文（Fail-Closed，严禁静默连库）。

端点（prefix 恰为 ``/v1/admin/members``；Nginx ``/ext-api/`` 剥前缀后即此）：

======================  =========================================================
方法 / 路径             成功响应
======================  =========================================================
GET    /members        ``{total, page, page_size, items:[…]}``（手机号只出脱敏值）
GET    /members/meta   ``{roles, departments, statuses}``
POST   /members        ``{id, username, initial_password}``（初始口令仅此一次）
PATCH  /members/{id}   ``{id, updated:[字段名]}``（角色变更触发吊销会话）
POST   /members/{id}/status          ``{id, status}``
POST   /members/{id}/reset-password  ``{id, initial_password}``
GET    /members/import-template      text/csv（UTF-8 BOM）
POST   /members/import-preview       ``{total, passed, failed, confirm_token, rows}``
POST   /members/import               ``{created, total}``（原子）
======================  =========================================================

鉴权（红线 5）：**全部端点**经 ``Depends(require_roles("admin"))``；``admin`` 是
``config/semantic_catalog.yaml`` ``authorized_roles`` 的成员。401 / 403 报文沿用
``core.auth`` 既定中文。

报文口径：

- **200**：上表形态；
- **409**（业务错误）：``{"detail": {"code": "E_XXX", "message": "通俗中文"}}``；
- **422**（输入校验）：``{"detail": "通俗中文"}``——本路由自行解析请求体与查询参数，
  不回显框架英文报文；
- **503**（seam 未注入 / 账号服务不可用 / 审计落账失败）：``{"detail": "固定中文"}``。

检查次序：鉴权（401 / 403）→ 请求体能否解析（不能则 422）→ seam 是否注入（未注入
503，先于字段校验）→ 字段校验（422）→ 业务与保护规则（409）。

保护规则（契约 K2 ②，在路由层强制，并落 ``denied`` 审计）：

- 系统超级管理员**不可停用、不可降级** → 409 ``E_SYSTEM_ADMIN_PROTECTED``；
- 停用或降级一名「启用的管理员」前校验系统**至少保留一名启用的管理员**，
  不满足 → 409 ``E_LAST_ADMIN``。

口令纪律（契约 K2 ③）：初始口令一律 ``secrets`` 生成（零 ``random`` 依赖），只在
本次响应里返回一次；不进日志、不进审计、不进异常信息。

审计纪律（契约 K2 ④）：sink 收到的每条记录**只含**
``operator_id / action / target_id / result / client_ip / ts`` 六键，不含口令与
请求体。写操作采用**两阶段**：先记 ``attempt``（落账失败即拒绝执行 ⇒ 零未审计
写入），执行后记 ``success`` / ``failure``（落账失败 → 503，提示结果未确认）。

吊销会话（契约 K2 ⑤）：角色变更后调用 ``backend.revoke_sessions``；重置口令后
同样吊销（基座重置口令接口本身不使旧登录态失效，证据
``user/api/user.py:1030-1062``）。停用不额外调用——基座停用时自行递增
``token_version``（``user/api/user.py:717-718``）。

进程口径：预检缓存为进程内存，按计划书 §6 R4「单 worker」口径交付。
"""

from __future__ import annotations

import ipaddress
import json
import re
from dataclasses import dataclass
from typing import Annotated, Any, Callable, Mapping, TypeVar

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from starlette.datastructures import FormData
from starlette.datastructures import UploadFile as StarletteUploadFile

try:  # 包内运行（uvicorn app.main:app）
    from ..core.auth import BishengIdentity, require_roles
    from ..services import member_import
    from ..services.member_backend import (
        ADMIN_ROLE_KEY,
        ROLE_KEYS,
        ROLE_LABELS,
        STATUS_ACTIVE,
        STATUS_DISABLED,
        STATUS_KEYS,
        STATUS_LABELS,
        MemberBackend,
        MemberBackendConflict,
        MemberBackendNotFound,
        MemberBackendNotImplemented,
        MemberBackendRejected,
        MemberFieldError,
        MemberRecord,
        NewMember,
        generate_initial_password,
        mask_phone,
        normalize_display_name,
        normalize_email,
        normalize_phone,
        normalize_role,
        normalize_username,
        utc_now_iso,
    )
except ImportError:  # 平铺运行（sys.path.insert(0, 'jty-extensions/app')）
    from core.auth import BishengIdentity, require_roles
    from services import member_import
    from services.member_backend import (
        ADMIN_ROLE_KEY,
        ROLE_KEYS,
        ROLE_LABELS,
        STATUS_ACTIVE,
        STATUS_DISABLED,
        STATUS_KEYS,
        STATUS_LABELS,
        MemberBackend,
        MemberBackendConflict,
        MemberBackendNotFound,
        MemberBackendNotImplemented,
        MemberBackendRejected,
        MemberFieldError,
        MemberRecord,
        NewMember,
        generate_initial_password,
        mask_phone,
        normalize_display_name,
        normalize_email,
        normalize_phone,
        normalize_role,
        normalize_username,
        utc_now_iso,
    )

__all__ = [
    "AUDIT_FIELDS",
    "ROUTER_PREFIX",
    "router",
]

#: 本路由前缀（契约 K2：必须恰为 /v1/admin/members）
ROUTER_PREFIX = "/v1/admin/members"

router = APIRouter(prefix=ROUTER_PREFIX, tags=["admin-members"])

# ---------------------------------------------------------------------------
# 注入键、业务错误码与固定中文报文
# ---------------------------------------------------------------------------
#: 后端 seam 在 app.state 上的注入键名（部署期由启动接线注入）
BACKEND_ATTR = "member_backend"
#: 审计 sink 在 app.state 上的注入键名（可调用对象：``sink(record) -> None``）
AUDIT_SINK_ATTR = "member_audit_sink"

E_USERNAME_EXISTS = "E_USERNAME_EXISTS"
E_MEMBER_NOT_FOUND = "E_MEMBER_NOT_FOUND"
E_INVALID_DEPARTMENT = "E_INVALID_DEPARTMENT"
E_LAST_ADMIN = "E_LAST_ADMIN"
E_SYSTEM_ADMIN_PROTECTED = "E_SYSTEM_ADMIN_PROTECTED"
E_BACKEND_REJECTED = "E_BACKEND_REJECTED"

_MSG_BACKEND_MISSING = (
    "成员账号服务尚未接入，暂时无法处理本次请求"
    f"（部署期注入 {BACKEND_ATTR}）"
)
_MSG_AUDIT_SINK_MISSING = (
    "成员管理审计通道尚未配置，已拒绝本次写操作"
    f"（部署期注入 {AUDIT_SINK_ATTR}）"
)
_MSG_BACKEND_UNAVAILABLE = "成员账号服务暂时不可用，请稍后重试"
_MSG_BACKEND_NOT_READY = "成员账号服务尚未完成对接，暂时无法处理本次请求"
_MSG_AUDIT_FAILED_BEFORE = "审计记录未能写入，本次操作未执行，请稍后重试"
_MSG_AUDIT_FAILED_AFTER = "审计记录未能写入，本次操作结果未确认，请刷新成员列表核对"
_MSG_REVOKE_FAILED = "操作已提交，但注销该成员登录态失败，请稍后重试或联系系统管理员处理"
_MSG_BAD_PAYLOAD_SHAPE = "请求内容不是合法的表单数据，请刷新页面后重试"
_MSG_BAD_PAYLOAD_EMPTY = "请求内容不能为空，请填写后再提交"
_MSG_UNKNOWN_FIELD = "提交内容包含不支持的项目，请刷新页面后重试"
_MSG_BAD_MEMBER_ID = "成员编号格式不正确，请刷新成员列表后重试"
_MSG_NO_CHANGES = "请至少填写一项要修改的内容"
_MSG_DEPT_REQUIRED = "请选择部门"
_MSG_DEPT_BAD = "部门信息格式不正确，请刷新页面后重新选择"
_MSG_STATUS_REQUIRED = "状态取值不正确"
_MSG_IMPORT_FILE_MISSING = "请选择要上传的导入文件"
_MSG_IMPORT_FILE_BAD_FORM = "上传文件格式无法识别，请重新选择文件后上传"
_MSG_CONFIRM_TOKEN_REQUIRED = "缺少预检凭证，请重新上传文件预检"

_MSG_USERNAME_EXISTS = "用户名已存在，请更换后重试"
_MSG_MEMBER_NOT_FOUND = "该成员不存在或可能已被删除，请刷新成员列表"
_MSG_INVALID_DEPARTMENT = "所选部门不存在，请刷新后重新选择"
_MSG_LAST_ADMIN = "系统至少需要保留一名启用状态的管理员，本次操作未执行"
_MSG_SYSTEM_ADMIN_DISABLE = "系统超级管理员不可停用，本次操作未执行"
_MSG_SYSTEM_ADMIN_DEMOTE = "系统超级管理员不可降级，本次操作未执行"
_MSG_SYSTEM_ADMIN_RESET = "系统超级管理员的密码不能在此重置，本次操作未执行"
_MSG_BACKEND_REJECTED = "成员账号系统未接受本次操作，请核对填写内容后重试"
_MSG_IMPORT_VALIDATION_FAILED = (
    "有成员未能通过校验（例如用户名已被占用），本次未导入任何成员，请重新上传预检"
)
_MSG_CONFIRM_TOKEN_INVALID = "预检结果已失效（超过 10 分钟或已被使用），请重新上传文件预检"
_MSG_IMPORT_HAS_FAILED_ROWS = "存在未通过的行，请修正后重新上传预检"

# ---------------------------------------------------------------------------
# 审计词汇（契约 K2 ④：记录只含六键）
# ---------------------------------------------------------------------------
#: 审计记录的键集合（恰为契约六键，测试逐字断言）
AUDIT_FIELDS: tuple[str, ...] = (
    "operator_id",
    "action",
    "target_id",
    "result",
    "client_ip",
    "ts",
)
ACTION_CREATE = "member.create"
ACTION_UPDATE = "member.update"
ACTION_SET_STATUS = "member.set_status"
ACTION_RESET_PASSWORD = "member.reset_password"
ACTION_IMPORT = "member.import"
RESULT_ATTEMPT = "attempt"
RESULT_SUCCESS = "success"
RESULT_FAILURE = "failure"
RESULT_DENIED = "denied"

# ---------------------------------------------------------------------------
# 经验阈值（调参入口即下列模块级常量，见假设清单）
# ---------------------------------------------------------------------------
#: 列表每页条数上限
MAX_PAGE_SIZE = 100
#: 搜索关键字长度上限
KEYWORD_MAX_LENGTH = 32
#: ``confirm_token`` 入参长度上限
CONFIRM_TOKEN_INPUT_MAX_LENGTH = 128
#: PATCH 可修改的字段（顺序即契约书序，也是响应 ``updated`` 的顺序）
UPDATE_FIELD_ORDER: tuple[str, ...] = ("display_name", "dept_id", "role", "email", "phone")

_DIGITS = re.compile(r"[0-9]{1,9}")

#: 进程内预检缓存（单 worker 口径，计划书 §6 R4）
PREVIEW_STORE = member_import.PreviewTokenStore()


# ---------------------------------------------------------------------------
# 基础报文与 seam 取用
# ---------------------------------------------------------------------------
def _unprocessable(message: str) -> HTTPException:
    """统一 422（中文串 detail；不回显任何入参原文）。"""
    return HTTPException(status_code=422, detail=message)


def _unavailable(message: str) -> HTTPException:
    """统一 503（固定中文 detail）。"""
    return HTTPException(status_code=503, detail=message)


def _conflict(code: str, message: str) -> HTTPException:
    """统一 409 业务错误（契约 K2：``detail = {code, message}``）。"""
    return HTTPException(status_code=409, detail={"code": code, "message": message})


def _get_backend(request: Request) -> MemberBackend:
    """读取后端 seam；未注入（或不可用）→ 503 固定中文报文（Fail-Closed）。"""
    backend = getattr(request.app.state, BACKEND_ATTR, None)
    if backend is None:
        raise _unavailable(_MSG_BACKEND_MISSING)
    return backend


def _get_audit_sink(request: Request) -> Callable[[Mapping[str, Any]], None]:
    """读取审计 sink；未注入或不可调用 → 503 固定中文报文。"""
    sink = getattr(request.app.state, AUDIT_SINK_ATTR, None)
    if sink is None or not callable(sink):
        raise _unavailable(_MSG_AUDIT_SINK_MISSING)
    return sink


async def _json_object_body(request: Request) -> dict[str, Any]:
    """请求体依赖：读取并要求 JSON 对象；否则 422 中文（不回显框架英文报文）。"""
    raw = await request.body()
    if not raw or not raw.strip():
        raise _unprocessable(_MSG_BAD_PAYLOAD_EMPTY)
    try:
        payload = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise _unprocessable(_MSG_BAD_PAYLOAD_SHAPE) from None
    if not isinstance(payload, dict):
        raise _unprocessable(_MSG_BAD_PAYLOAD_SHAPE)
    return payload


#: JSON 对象请求体的统一声明
JSONObjectBody = Annotated[dict[str, Any], Depends(_json_object_body)]


async def _multipart_form(request: Request) -> FormData:
    """请求体依赖：要求 ``multipart/form-data`` 表单；否则 422 中文。"""
    content_type = request.headers.get("content-type", "")
    if content_type.split(";")[0].strip().lower() != "multipart/form-data":
        raise _unprocessable(_MSG_IMPORT_FILE_MISSING)
    try:
        return await request.form()
    except Exception:
        # content-type 正确但报文体不是合法 multipart（解析失败等）：收敛为 422
        # 固定中文，不回显报文原文、不回显框架英文异常（与 _json_object_body 同族）。
        raise _unprocessable(_MSG_IMPORT_FILE_BAD_FORM) from None


#: multipart 表单的统一声明（上传字段在端点内自行取用并校验）
MultipartForm = Annotated[FormData, Depends(_multipart_form)]


# ---------------------------------------------------------------------------
# 后端异常收敛（异常原文一律不进响应）
# ---------------------------------------------------------------------------
_T = TypeVar("_T")


def _map_backend_error(exc: Exception, *, import_context: bool = False) -> HTTPException:
    """把后端抛出的任何异常收敛为固定报文：业务拒绝 → 409，其余 → 503。

    :param import_context: 批量导入场景下把「冲突 / 拒绝」统一报为
        ``E_IMPORT_VALIDATION_FAILED``（提示整批未导入），而不是单个用户名冲突。
    """
    if isinstance(exc, MemberBackendConflict):
        if import_context:
            return _conflict(member_import.E_IMPORT_VALIDATION_FAILED, _MSG_IMPORT_VALIDATION_FAILED)
        return _conflict(E_USERNAME_EXISTS, _MSG_USERNAME_EXISTS)
    if isinstance(exc, MemberBackendNotFound):
        return _conflict(E_MEMBER_NOT_FOUND, _MSG_MEMBER_NOT_FOUND)
    if isinstance(exc, MemberBackendRejected):
        if import_context:
            return _conflict(member_import.E_IMPORT_VALIDATION_FAILED, _MSG_IMPORT_VALIDATION_FAILED)
        return _conflict(E_BACKEND_REJECTED, _MSG_BACKEND_REJECTED)
    if isinstance(exc, MemberBackendNotImplemented):
        return _unavailable(_MSG_BACKEND_NOT_READY)
    # NotConfigured / Unavailable，以及任何未预期异常：一律 503，不带任何细节
    return _unavailable(_MSG_BACKEND_UNAVAILABLE)


def _call(operation: Callable[[], _T]) -> _T:
    """执行一次后端调用；任何异常都收敛为固定报文。"""
    try:
        return operation()
    except Exception as exc:
        raise _map_backend_error(exc) from None


# ---------------------------------------------------------------------------
# 审计（契约 K2 ④：六键；两阶段：先 attempt 后 success / failure）
# ---------------------------------------------------------------------------
def _client_ip(request: Request) -> str:
    """客户端 IP：优先取网关注入的 ``X-Real-IP``（须为合法 IP 字面量）。

    取不到或格式非法时退回直连对端地址；再取不到返回空串。值只用于审计记录。
    """
    candidate = (request.headers.get("X-Real-IP") or "").strip()
    try:
        return str(ipaddress.ip_address(candidate))
    except ValueError:
        client = request.client
        return client.host if client is not None and client.host else ""


@dataclass(frozen=True)
class _WriteContext:
    """一次写请求的依赖集合（后端、审计 sink、请求、操作者身份）。"""

    backend: MemberBackend
    sink: Callable[[Mapping[str, Any]], None]
    request: Request
    identity: BishengIdentity

    def audit(self, action: str, target_id: Any, result: str, *, stage: str) -> None:
        """向 sink 落一条审计记录；sink 抛错 → 503（区分写前 / 写后两种报文）。

        记录由六个固定键构成，**不携带**请求体、口令、手机号等任何其他内容。
        """
        record = {
            "operator_id": int(self.identity.user_id),
            "action": action,
            "target_id": str(target_id),
            "result": result,
            "client_ip": _client_ip(self.request),
            "ts": utc_now_iso(),
        }
        try:
            self.sink(record)
        except Exception:
            message = _MSG_AUDIT_FAILED_BEFORE if stage == "before" else _MSG_AUDIT_FAILED_AFTER
            raise _unavailable(message) from None

    def denied(self, action: str, target_id: Any) -> None:
        """保护规则拦截：落 ``denied`` 审计（由调用方随后抛 409）。"""
        self.audit(action, target_id, RESULT_DENIED, stage="before")


def _write_context(request: Request, identity: BishengIdentity) -> _WriteContext:
    """写操作的依赖：后端 seam 与审计 sink **任一未注入即 503**。"""
    return _WriteContext(
        backend=_get_backend(request),
        sink=_get_audit_sink(request),
        request=request,
        identity=identity,
    )


def _perform(ctx: _WriteContext, action: str, target_id: Any, operation: Callable[[], _T]) -> _T:
    """两阶段执行：先记 ``attempt``（落账失败即拒绝执行），再执行后端写操作。

    写操作抛错 → 记 ``failure`` 后以固定报文抛出（不带异常原文）。
    """
    ctx.audit(action, target_id, RESULT_ATTEMPT, stage="before")
    try:
        return operation()
    except Exception as exc:
        ctx.audit(action, target_id, RESULT_FAILURE, stage="after")
        raise _map_backend_error(exc) from None


def _revoke_sessions(ctx: _WriteContext, action: str, member_id: int) -> None:
    """吊销成员登录态；失败 → 503（写操作已提交，提示联系管理员处理）。"""
    try:
        ctx.backend.revoke_sessions(member_id)
    except Exception:
        ctx.audit(action, member_id, RESULT_FAILURE, stage="after")
        raise _unavailable(_MSG_REVOKE_FAILED) from None


# ---------------------------------------------------------------------------
# 保护规则（契约 K2 ②，路由层强制）
# ---------------------------------------------------------------------------
def _guard_system_admin(ctx: _WriteContext, action: str, member_id: int, message: str) -> None:
    """对系统超级管理员执行受保护操作：落 ``denied`` 审计并 409。"""
    if _call(lambda: ctx.backend.is_system_admin(member_id)):
        ctx.denied(action, member_id)
        raise _conflict(E_SYSTEM_ADMIN_PROTECTED, message)


def _guard_last_admin(ctx: _WriteContext, action: str, member: MemberRecord) -> None:
    """操作将使一名「启用的管理员」离岗（停用 / 降级）时，校验至少保留一名。

    只对「当前启用且角色为管理员」的目标生效；其余目标直接放行。
    """
    if member.role != ADMIN_ROLE_KEY or member.status != STATUS_ACTIVE:
        return
    if _call(ctx.backend.count_active_admins) > 1:
        return
    ctx.denied(action, member.id)
    raise _conflict(E_LAST_ADMIN, _MSG_LAST_ADMIN)


# ---------------------------------------------------------------------------
# 入参解析（422 一律中文串，不回显框架英文报文与入参原文）
# ---------------------------------------------------------------------------
def _forbid_unknown_keys(payload: Mapping[str, Any], allowed: tuple[str, ...]) -> None:
    """Fail-Closed：多出的键一律拒绝（防止夹带 status / is_system_admin / password 等）。"""
    if set(payload) - set(allowed):
        raise _unprocessable(_MSG_UNKNOWN_FIELD)


def _field(normalizer: Callable[[Any], Any], value: Any) -> Any:
    """用共享的字段规则校验并规范化一个字段。"""
    try:
        return normalizer(value)
    except MemberFieldError as exc:
        raise _unprocessable(exc.reason) from None


def _parse_member_id(raw: str) -> int:
    text = (raw or "").strip()
    if not _DIGITS.fullmatch(text) or int(text) < 1:
        raise _unprocessable(_MSG_BAD_MEMBER_ID)
    return int(text)


def _parse_dept_id(payload: Mapping[str, Any]) -> int:
    if payload.get("dept_id") is None:
        raise _unprocessable(_MSG_DEPT_REQUIRED)
    value = payload["dept_id"]
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise _unprocessable(_MSG_DEPT_BAD)
    return int(value)


def _parse_create_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """``{username, display_name, dept_id, role, email?, phone?}``（契约 K2）。"""
    _forbid_unknown_keys(payload, ("username", "display_name", "dept_id", "role", "email", "phone"))
    return {
        "username": _field(normalize_username, payload.get("username")),
        "display_name": _field(normalize_display_name, payload.get("display_name")),
        "dept_id": _parse_dept_id(payload),
        "role": _field(normalize_role, payload.get("role")),
        "email": _field(normalize_email, payload.get("email")),
        "phone": _field(normalize_phone, payload.get("phone")),
    }


def _parse_update_payload(payload: Mapping[str, Any]) -> dict[str, Any]:
    """``{display_name?, dept_id?, role?, email?, phone?}``；``username`` 不可改。"""
    _forbid_unknown_keys(payload, UPDATE_FIELD_ORDER)
    changes: dict[str, Any] = {}
    if "display_name" in payload:
        changes["display_name"] = _field(normalize_display_name, payload["display_name"])
    if "dept_id" in payload:
        changes["dept_id"] = _parse_dept_id(payload)
    if "role" in payload:
        changes["role"] = _field(normalize_role, payload["role"])
    if "email" in payload:
        changes["email"] = _field(normalize_email, payload["email"])
    if "phone" in payload:
        changes["phone"] = _field(normalize_phone, payload["phone"])
    if not changes:
        raise _unprocessable(_MSG_NO_CHANGES)
    return changes


def _parse_status_payload(payload: Mapping[str, Any]) -> str:
    """``{status: "active" | "disabled"}``（契约 K2）。"""
    _forbid_unknown_keys(payload, ("status",))
    value = payload.get("status")
    if not isinstance(value, str) or value.strip() not in STATUS_KEYS:
        raise _unprocessable(_MSG_STATUS_REQUIRED)
    return value.strip()


def _parse_confirm_token(payload: Mapping[str, Any]) -> str:
    """``{confirm_token}``（契约 K2）。"""
    _forbid_unknown_keys(payload, ("confirm_token",))
    value = payload.get("confirm_token")
    if (
        not isinstance(value, str)
        or not value
        or len(value) > CONFIRM_TOKEN_INPUT_MAX_LENGTH
    ):
        raise _unprocessable(_MSG_CONFIRM_TOKEN_REQUIRED)
    return value


def _query_keyword(raw: str) -> str:
    keyword = raw.strip()
    if len(keyword) > KEYWORD_MAX_LENGTH:
        raise _unprocessable(f"搜索关键字不能超过 {KEYWORD_MAX_LENGTH} 个字符")
    return keyword


def _query_choice(raw: str | None, label: str, allowed: tuple[str, ...]) -> str | None:
    if raw is None or raw.strip() == "":
        return None
    value = raw.strip()
    if value not in allowed:
        raise _unprocessable(f"{label}筛选条件不正确，请刷新页面后重试")
    return value


def _query_int(
    raw: str | None, label: str, *, default: int, minimum: int, maximum: int | None = None
) -> int:
    if raw is None or raw.strip() == "":
        return default
    text = raw.strip()
    if not _DIGITS.fullmatch(text):
        raise _unprocessable(f"{label}须为不小于 {minimum} 的整数")
    value = int(text)
    if maximum is None:
        if value < minimum:
            raise _unprocessable(f"{label}须为不小于 {minimum} 的整数")
        return value
    if value < minimum or value > maximum:
        raise _unprocessable(f"{label}须为 {minimum} 到 {maximum} 的整数")
    return value


# ---------------------------------------------------------------------------
# 后端只读查询与出参形态（契约违规 → 500 固定报文，绝不带病放大响应）
# ---------------------------------------------------------------------------
_MSG_BAD_SHAPE = "成员账号服务返回的数据形态不符合约定，请联系系统管理员"


def _internal_bad_shape() -> HTTPException:
    """后端返回形态不符合约定时的统一 500（不带任何原始数据）。"""
    return HTTPException(status_code=500, detail=_MSG_BAD_SHAPE)


def _require_member(backend: MemberBackend, member_id: int) -> MemberRecord:
    """取目标成员；不存在 → 409 ``E_MEMBER_NOT_FOUND``。"""
    member = _call(lambda: backend.get_member(member_id))
    if member is None:
        raise _conflict(E_MEMBER_NOT_FOUND, _MSG_MEMBER_NOT_FOUND)
    return member


def _require_department(backend: MemberBackend, dept_id: int) -> None:
    """部门必须存在于元数据；否则 409 ``E_INVALID_DEPARTMENT``。"""
    meta = _validated_meta(_call(backend.get_meta))
    if all(item["id"] != dept_id for item in meta["departments"]):
        raise _conflict(E_INVALID_DEPARTMENT, _MSG_INVALID_DEPARTMENT)


def _validated_meta(meta: Any) -> dict[str, list[dict[str, Any]]]:
    """校验并规整元数据：``roles / statuses`` 为 ``{key, label}``，
    ``departments`` 为 ``{id, name, parent_id}``；不合约 → 500。"""
    if not isinstance(meta, dict) or not {"roles", "departments", "statuses"} <= set(meta):
        raise _internal_bad_shape()
    for name in ("roles", "statuses"):
        items = meta[name]
        if not isinstance(items, list) or not all(
            isinstance(item, dict)
            and isinstance(item.get("key"), str)
            and isinstance(item.get("label"), str)
            for item in items
        ):
            raise _internal_bad_shape()
    if not isinstance(meta["departments"], list):
        raise _internal_bad_shape()
    departments: list[dict[str, Any]] = []
    for item in meta["departments"]:
        dept_id = item.get("id") if isinstance(item, dict) else None
        if (
            isinstance(dept_id, bool)
            or not isinstance(dept_id, int)
            or not isinstance(item.get("name"), str)
            or "parent_id" not in item
        ):
            raise _internal_bad_shape()
        departments.append({"id": dept_id, "name": item["name"], "parent_id": item["parent_id"]})
    return {
        "roles": [{"key": item["key"], "label": item["label"]} for item in meta["roles"]],
        "departments": departments,
        "statuses": [{"key": item["key"], "label": item["label"]} for item in meta["statuses"]],
    }


def _member_to_json(record: Any) -> dict[str, Any]:
    """成员列表项（契约 K2 十四键；**只出脱敏手机号**，不返回原始号码）。"""
    try:
        return {
            "id": record.id,
            "username": record.username,
            "display_name": record.display_name,
            "dept_id": record.dept_id,
            "dept_name": record.dept_name,
            "role": record.role,
            "role_label": ROLE_LABELS.get(record.role, record.role),
            "email": record.email,
            "phone_masked": mask_phone(record.phone),
            "status": record.status,
            "status_label": STATUS_LABELS.get(record.status, record.status),
            "is_system_admin": bool(record.is_system_admin),
            "last_login_at": record.last_login_at,
            "created_at": record.created_at,
        }
    except AttributeError:
        raise _internal_bad_shape() from None


def _validated_page(page: Any) -> tuple[int, int, int, list[Any]]:
    """校验分页结果形态：``total / page / page_size`` 为非负整数，``items`` 为序列。"""
    try:
        total, number, size, items = page.total, page.page, page.page_size, page.items
    except AttributeError:
        raise _internal_bad_shape() from None
    if (
        any(isinstance(value, bool) or not isinstance(value, int) for value in (total, number, size))
        or total < 0
        or number < 1
        or size < 1
        or not isinstance(items, (list, tuple))
    ):
        raise _internal_bad_shape()
    return total, number, size, list(items)


# ---------------------------------------------------------------------------
# 端点（全部经 require_roles("admin")；同步函数由框架线程池调度，不阻塞事件循环）
# ---------------------------------------------------------------------------
#: 管理员身份依赖（鉴权 + 取操作者；契约 K2 逐字 require_roles("admin")）
AdminIdentity = Annotated[BishengIdentity, Depends(require_roles(ADMIN_ROLE_KEY))]
# 防回归（红线 5 / R-C1）：携带请求体的端点（``JSONObjectBody`` / ``MultipartForm``）
# 必须把 ``identity`` 声明在请求体依赖**之前**——FastAPI 按声明序解析依赖，若请求体
# 依赖在前，坏请求体会先于鉴权抛 422（未登录者可探测解析行为）。次序由
# ``tests/test_member_auth_order.py`` 双向断言守护。


@router.get("/members")
def list_members(*, request: Request, identity: AdminIdentity) -> dict[str, Any]:
    """成员列表（契约 K2）：``keyword / role / status / dept_id / page / page_size``。"""
    backend = _get_backend(request)
    query = request.query_params
    keyword = _query_keyword(query.get("keyword", ""))
    role = _query_choice(query.get("role"), "角色", ROLE_KEYS)
    status = _query_choice(query.get("status"), "状态", STATUS_KEYS)
    dept_raw = query.get("dept_id")
    dept_id = (
        None
        if dept_raw is None or dept_raw.strip() == ""
        else _query_int(dept_raw, "部门编号", default=0, minimum=1)
    )
    page = _query_int(query.get("page"), "页码", default=1, minimum=1)
    page_size = _query_int(
        query.get("page_size"), "每页条数", default=20, minimum=1, maximum=MAX_PAGE_SIZE
    )
    total, number, size, items = _validated_page(
        _call(
            lambda: backend.list_members(
                keyword=keyword,
                role=role,
                status=status,
                dept_id=dept_id,
                page=page,
                page_size=page_size,
            )
        )
    )
    return {
        "total": total,
        "page": number,
        "page_size": size,
        "items": [_member_to_json(record) for record in items],
    }


@router.get("/members/meta")
def get_member_meta(*, request: Request, identity: AdminIdentity) -> dict[str, Any]:
    """元数据（契约 K2）：``roles`` / ``departments`` / ``statuses``。"""
    return _validated_meta(_call(_get_backend(request).get_meta))


@router.post("/members")
def create_member(
    *, request: Request, identity: AdminIdentity, payload: JSONObjectBody
) -> dict[str, Any]:
    """新建成员（契约 K2）：``{id, username, initial_password}``，初始口令仅此一次。"""
    ctx = _write_context(request, identity)
    fields = _parse_create_payload(payload)
    _require_department(ctx.backend, fields["dept_id"])
    if _call(lambda: ctx.backend.username_exists(fields["username"])):
        raise _conflict(E_USERNAME_EXISTS, _MSG_USERNAME_EXISTS)
    password = generate_initial_password()
    member = _perform(
        ctx,
        ACTION_CREATE,
        fields["username"],
        lambda: ctx.backend.create_member(NewMember(**fields), password=password),
    )
    ctx.audit(ACTION_CREATE, member.id, RESULT_SUCCESS, stage="after")
    return {"id": member.id, "username": member.username, "initial_password": password}


@router.patch("/members/{member_id}")
def update_member(
    *, request: Request, member_id: str, identity: AdminIdentity, payload: JSONObjectBody
) -> dict[str, Any]:
    """编辑成员（契约 K2）：``{id, updated:[字段名]}``；``username`` 不可改。

    角色变更受保护规则约束，且变更后吊销该成员登录态。
    """
    ctx = _write_context(request, identity)
    target_id = _parse_member_id(member_id)
    changes = _parse_update_payload(payload)
    if "dept_id" in changes:
        _require_department(ctx.backend, changes["dept_id"])
    member = _require_member(ctx.backend, target_id)
    role_changed = "role" in changes and changes["role"] != member.role
    if role_changed:
        _guard_system_admin(ctx, ACTION_UPDATE, target_id, _MSG_SYSTEM_ADMIN_DEMOTE)
        _guard_last_admin(ctx, ACTION_UPDATE, member)
    _perform(
        ctx,
        ACTION_UPDATE,
        target_id,
        lambda: ctx.backend.update_member(target_id, changes),
    )
    if role_changed:
        _revoke_sessions(ctx, ACTION_UPDATE, target_id)
    ctx.audit(ACTION_UPDATE, target_id, RESULT_SUCCESS, stage="after")
    return {"id": target_id, "updated": [name for name in UPDATE_FIELD_ORDER if name in changes]}


@router.post("/members/{member_id}/status")
def set_member_status(
    *, request: Request, member_id: str, identity: AdminIdentity, payload: JSONObjectBody
) -> dict[str, Any]:
    """启用 / 停用（契约 K2）：``{status: "active" | "disabled"}`` → ``{id, status}``。"""
    ctx = _write_context(request, identity)
    target_id = _parse_member_id(member_id)
    status = _parse_status_payload(payload)
    member = _require_member(ctx.backend, target_id)
    if status == STATUS_DISABLED:
        _guard_system_admin(ctx, ACTION_SET_STATUS, target_id, _MSG_SYSTEM_ADMIN_DISABLE)
        _guard_last_admin(ctx, ACTION_SET_STATUS, member)
    updated = _perform(
        ctx,
        ACTION_SET_STATUS,
        target_id,
        lambda: ctx.backend.set_status(target_id, status),
    )
    if getattr(updated, "status", None) != status:
        raise _internal_bad_shape()
    ctx.audit(ACTION_SET_STATUS, target_id, RESULT_SUCCESS, stage="after")
    return {"id": target_id, "status": status}


@router.post("/members/{member_id}/reset-password")
def reset_member_password(
    *, request: Request, member_id: str, identity: AdminIdentity
) -> dict[str, Any]:
    """重置口令（契约 K2）：``{id, initial_password}``；重置后吊销该成员登录态。"""
    ctx = _write_context(request, identity)
    target_id = _parse_member_id(member_id)
    _require_member(ctx.backend, target_id)
    _guard_system_admin(ctx, ACTION_RESET_PASSWORD, target_id, _MSG_SYSTEM_ADMIN_RESET)
    password = generate_initial_password()
    _perform(
        ctx,
        ACTION_RESET_PASSWORD,
        target_id,
        lambda: ctx.backend.reset_password(target_id, new_password=password),
    )
    _revoke_sessions(ctx, ACTION_RESET_PASSWORD, target_id)
    ctx.audit(ACTION_RESET_PASSWORD, target_id, RESULT_SUCCESS, stage="after")
    return {"id": target_id, "initial_password": password}


@router.get("/members/import-template")
def download_import_template(*, identity: AdminIdentity) -> Response:
    """下载导入模板（契约 K2）：text/csv，UTF-8 BOM，表头逐字如契约。"""
    return Response(
        content=member_import.render_template_csv(),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{member_import.TEMPLATE_FILENAME}"'
        },
    )


@router.post("/members/import-preview")
def preview_member_import(
    *,
    request: Request,
    identity: AdminIdentity,
    form: MultipartForm,
) -> dict[str, Any]:
    """上传预检（契约 K2）：multipart ``file`` 字段；逐行校验与查重，**不写入任何数据**。

    因此不落审计、不需要审计 sink；后端 seam 未注入仍为 503（先于字段校验）。
    """
    backend = _get_backend(request)
    upload = form.get("file")
    if not isinstance(upload, StarletteUploadFile):
        raise _unprocessable(_MSG_IMPORT_FILE_MISSING)
    raw = upload.file.read(member_import.MAX_UPLOAD_BYTES + 1)
    try:
        batch = member_import.build_preview(raw, backend, operator_id=identity.user_id)
    except member_import.ImportFileError as exc:
        raise _unprocessable(str(exc)) from None
    except Exception as exc:
        raise _map_backend_error(exc) from None
    return batch.to_preview_json(PREVIEW_STORE.put(batch))


@router.post("/members/import")
def import_members(
    *, request: Request, identity: AdminIdentity, payload: JSONObjectBody
) -> dict[str, Any]:
    """确认导入（契约 K2）：``{confirm_token}`` → ``{created, total}``；整批原子。"""
    ctx = _write_context(request, identity)
    token = _parse_confirm_token(payload)
    batch = PREVIEW_STORE.pop(token, identity.user_id)
    if batch is None:
        raise _conflict(member_import.E_CONFIRM_TOKEN_INVALID, _MSG_CONFIRM_TOKEN_INVALID)
    if batch.failed:
        raise _conflict(member_import.E_IMPORT_HAS_FAILED_ROWS, _MSG_IMPORT_HAS_FAILED_ROWS)
    batch_target = f"batch:{batch.passed}"
    ctx.audit(ACTION_IMPORT, batch_target, RESULT_ATTEMPT, stage="before")
    try:
        result = member_import.commit_batch(batch, ctx.backend)
    except Exception as exc:
        ctx.audit(ACTION_IMPORT, batch_target, RESULT_FAILURE, stage="after")
        raise _map_backend_error(exc, import_context=True) from None
    for member_id in result.member_ids:
        ctx.audit(ACTION_IMPORT, member_id, RESULT_SUCCESS, stage="after")
    return result.to_json()
