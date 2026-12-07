# -*- coding: utf-8 -*-
"""services.member_backend —— 成员管理后端 seam（Phase 1D · 分支 B · 契约 K2）。

本模块承载三样东西（全部**不连真库、不连真实基座**）：

1. :class:`MemberBackend` 协议（``Protocol``）——路由层
   ``routers.admin_members`` 访问账号系统的唯一通道。路由层经
   ``app.state.member_backend`` 注入实现方；**未注入即 503**（Fail-Closed，
   严禁静默连库，红线 6）。
2. :class:`InMemoryMemberBackend` —— 内存 fake（100% 合成数据），供单测与
   本地预览；写操作全部原子、口令只存加盐摘要。
3. :class:`BishengMemberBackend` —— BISHENG 基座 API 客户端**骨架**：配置
   读取与通用调用管线已实现并可离线验证（httpx ``MockTransport``）；各协议
   方法保持抛出 ``MemberBackendNotImplemented``，登记为部署期联调项
   （计划书 §6 R1 / R2），**不得臆造未在基座源码中确认的接口形态**。

角色键与部门（合成占位，契约 K2 ⑥）集中在本模块的 :data:`MEMBER_DICTIONARY`
**唯一常量字典**，部署期与 BISHENG 角色表 / 部门树对齐时只改这一处：

- ``member`` = 普通成员；``admin`` = 管理员；``readonly`` = 只读成员；
- 部门：院本部 / 路线一所 / 桥隧所 / 造价所 / 勘察二所 / 信息中心；
- ``admin`` 同时是 ``config/semantic_catalog.yaml`` ``authorized_roles`` 的成员
  （路由层鉴权键；由测试断言，本模块不读该文件）。

数据边界（宪法红线 5 / 7、ui-spec §4-C）：成员记录只含账号与联系方式，
**不含任何人事档案性质字段**（薪资、考勤、身份证等）。

初始口令策略（契约 K2 ③）：一律用 ``secrets`` 生成（**禁用 ``random`` 模块**），
并保证满足基座设口令口的强度规则——小写、大写、数字、符号四类齐全且
长度 8~128（证据：基座 ``user/domain/services/user.py:65``
``PASSWORD_STRENGTH_PATTERN``；设口令路径 ``user.py:273-282``
``decrypt_md5_password_strict``）。口令只以关键字参数传递，不进入任何
数据类的 ``repr``。

红线对应：
- 红线 5（单租户与 RBAC）：成员账号读写只经本 seam；
- 红线 6（问数与审计）：写操作经代理转发至基座账号接口，**不直写数据库**；
- 红线 7（仓库安全）：本文件零密钥、零真实内网地址；基座地址与令牌只从
  环境变量读取（占位见 ``deploy/.env.example``）。
"""

from __future__ import annotations

import copy
import dataclasses
import hashlib
import os
import re
import secrets
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Protocol, Sequence
from urllib.parse import urlsplit

import httpx

__all__ = [
    "ADMIN_ROLE_KEY",
    "BishengMemberBackend",
    "ENV_NAME_MEMBER_BACKEND_BASE_URL",
    "ENV_NAME_MEMBER_BACKEND_TOKEN",
    "InMemoryMemberBackend",
    "MemberBackend",
    "MemberBackendConflict",
    "MemberBackendError",
    "MemberBackendNotConfigured",
    "MemberBackendNotFound",
    "MemberBackendNotImplemented",
    "MemberBackendRejected",
    "MemberBackendUnavailable",
    "MemberFieldError",
    "MemberPage",
    "MemberRecord",
    "MEMBER_DICTIONARY",
    "NewMember",
    "ROLE_CHOICES_TEXT",
    "ROLE_KEYS",
    "ROLE_LABELS",
    "SEED_MEMBERS",
    "STATUS_DISABLED",
    "STATUS_KEYS",
    "STATUS_LABELS",
    "STATUS_ACTIVE",
    "dictionary_snapshot",
    "generate_initial_password",
    "mask_phone",
    "normalize_display_name",
    "normalize_email",
    "normalize_phone",
    "normalize_role",
    "normalize_username",
    "utc_now_iso",
]


# ---------------------------------------------------------------------------
# 合成占位字典（契约 K2 ⑥：唯一常量字典，部署期与 BISHENG 对齐只改这一处）
# ---------------------------------------------------------------------------
#: 角色键 / 状态键 / 部门树的唯一来源（全部为合成占位数据）
MEMBER_DICTIONARY: dict[str, tuple[dict[str, Any], ...]] = {
    "roles": (
        {"key": "member", "label": "普通成员"},
        {"key": "admin", "label": "管理员"},
        {"key": "readonly", "label": "只读成员"},
    ),
    "statuses": (
        {"key": "active", "label": "启用"},
        {"key": "disabled", "label": "停用"},
    ),
    "departments": (
        {"id": 1, "name": "院本部", "parent_id": None},
        {"id": 2, "name": "路线一所", "parent_id": 1},
        {"id": 3, "name": "桥隧所", "parent_id": 1},
        {"id": 4, "name": "造价所", "parent_id": 1},
        {"id": 5, "name": "勘察二所", "parent_id": 1},
        {"id": 6, "name": "信息中心", "parent_id": 1},
    ),
}

#: 管理员角色键（路由层鉴权与「至少保留一名启用的管理员」规则共用）
ADMIN_ROLE_KEY = "admin"
#: 停用状态键
STATUS_DISABLED = "disabled"
#: 启用状态键
STATUS_ACTIVE = "active"

#: 全部角色键（顺序即字典顺序）
ROLE_KEYS: tuple[str, ...] = tuple(str(item["key"]) for item in MEMBER_DICTIONARY["roles"])
#: 角色键 → 通俗中文名称
ROLE_LABELS: dict[str, str] = {
    str(item["key"]): str(item["label"]) for item in MEMBER_DICTIONARY["roles"]
}
#: 全部状态键
STATUS_KEYS: tuple[str, ...] = tuple(str(item["key"]) for item in MEMBER_DICTIONARY["statuses"])
#: 状态键 → 通俗中文名称
STATUS_LABELS: dict[str, str] = {
    str(item["key"]): str(item["label"]) for item in MEMBER_DICTIONARY["statuses"]
}
#: 角色可选值提示文案（由字典派生，不另写第二份）
ROLE_CHOICES_TEXT: str = "、".join(ROLE_LABELS[key] for key in ROLE_KEYS)


def dictionary_snapshot() -> dict[str, list[dict[str, Any]]]:
    """返回字典的 JSON 就绪深拷贝（``roles`` / ``statuses`` / ``departments``）。

    每次调用返回新对象：调用方改动不会污染常量字典。
    """
    return {name: copy.deepcopy(list(items)) for name, items in MEMBER_DICTIONARY.items()}


def utc_now_iso() -> str:
    """当前 UTC 时间的 ISO 8601 字符串（秒级，带时区偏移）。"""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# 字段规范化与校验（路由层与导入服务共用同一套规则，避免两处口径漂移）
# ---------------------------------------------------------------------------
#: 用户名长度上限。依据：基座新建用户请求体 ``CreateUserReq.user_name`` 上限 30
#: （``api/v1/schemas.py:361``）；字符集规则为本批经验口径（见假设清单）
USERNAME_MAX_LENGTH = 30
_USERNAME_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.@-]{0,29}")
#: 姓名长度上限（经验口径；基座用户表无姓名列，见 :class:`BishengMemberBackend`）
DISPLAY_NAME_MAX_LENGTH = 50
#: 邮箱长度上限（基座 ``UserBase.email`` 上限 255，``user.py:36``）
EMAIL_MAX_LENGTH = 254
_EMAIL_PATTERN = re.compile(r"[^@\s]+@[^@\s]+\.[^@\s]+")
#: 手机号形态：大陆 11 位手机号（经验口径，见假设清单）
_PHONE_PATTERN = re.compile(r"1\d{10}")

_MSG_USERNAME_BAD = (
    "用户名须以字母或数字开头，只能包含字母、数字和 _ . @ -，长度不超过 30 个字符"
)
_MSG_PHONE_BAD = "手机号格式不正确（应为 11 位数字）"
_MSG_ROLE_EMPTY = f"角色不能为空，可填：{ROLE_CHOICES_TEXT}"


class MemberFieldError(ValueError):
    """成员字段校验失败：:attr:`reason` 为**不含行号**的通俗中文原因。"""

    def __init__(self, field: str, reason: str) -> None:
        super().__init__(reason)
        self.field = field
        self.reason = reason


def normalize_username(value: Any) -> str:
    """规范化并校验用户名；非法即抛 :class:`MemberFieldError`。"""
    if not isinstance(value, str):
        raise MemberFieldError("username", _MSG_USERNAME_BAD)
    username = value.strip()
    if not username:
        raise MemberFieldError("username", "用户名不能为空")
    if not _USERNAME_PATTERN.fullmatch(username):
        raise MemberFieldError("username", _MSG_USERNAME_BAD)
    return username


def normalize_display_name(value: Any) -> str:
    """规范化并校验姓名；非法即抛 :class:`MemberFieldError`。"""
    if not isinstance(value, str):
        raise MemberFieldError("display_name", "姓名格式不正确")
    display_name = value.strip()
    if not display_name:
        raise MemberFieldError("display_name", "姓名不能为空")
    if len(display_name) > DISPLAY_NAME_MAX_LENGTH:
        raise MemberFieldError(
            "display_name", f"姓名不能超过 {DISPLAY_NAME_MAX_LENGTH} 个字符"
        )
    return display_name


def normalize_email(value: Any) -> str | None:
    """规范化并校验邮箱；``None`` / 空串表示未填（返回 ``None``）。"""
    if value is None:
        return None
    if not isinstance(value, str):
        raise MemberFieldError("email", "邮箱格式不正确")
    email = value.strip()
    if not email:
        return None
    if len(email) > EMAIL_MAX_LENGTH or not _EMAIL_PATTERN.fullmatch(email):
        raise MemberFieldError("email", "邮箱格式不正确")
    return email


def normalize_phone(value: Any) -> str | None:
    """规范化并校验手机号；``None`` / 空串表示未填（返回 ``None``）。

    容忍录入时夹带的空格与连字符（如 ``138 0000 0000``），其余一律按
    11 位数字严格校验；**原因文案不回显原始号码**。
    """
    if value is None:
        return None
    if not isinstance(value, str):
        raise MemberFieldError("phone", _MSG_PHONE_BAD)
    phone = value.strip().replace(" ", "").replace("-", "")
    if not phone:
        return None
    if not _PHONE_PATTERN.fullmatch(phone):
        raise MemberFieldError("phone", _MSG_PHONE_BAD)
    return phone


def normalize_role(value: Any) -> str:
    """把角色的中文名称或角色键规范化为角色键；无法识别即抛异常。

    接受两种写法：字典内的角色键（不区分大小写，如 ``admin``）或其中文名称
    （如 ``管理员``）。
    """
    if not isinstance(value, str):
        raise MemberFieldError("role", _MSG_ROLE_EMPTY)
    text = value.strip()
    if not text:
        raise MemberFieldError("role", _MSG_ROLE_EMPTY)
    for key in ROLE_KEYS:
        if text == ROLE_LABELS[key] or text.lower() == key:
            return key
    raise MemberFieldError("role", f"角色「{text[:20]}」不正确，可填：{ROLE_CHOICES_TEXT}")


def mask_phone(phone: str | None) -> str | None:
    """手机号脱敏（契约 K2：列表只出脱敏值，如 ``138****1234``）。

    规则：长度 ≥ 8 时保留前 3 位与后 4 位，中间按原长度以 ``*`` 填充；
    长度 < 8 时全部以 ``*`` 遮蔽（保证任何非空输入都不会被原样返回）；
    未填返回 ``None``。
    """
    if not phone:
        return None
    if len(phone) < 8:
        return "*" * len(phone)
    return phone[:3] + "*" * (len(phone) - 7) + phone[-4:]


# ---------------------------------------------------------------------------
# 初始口令策略（契约 K2 ③：secrets 生成，禁用 random 模块）
# ---------------------------------------------------------------------------
#: 初始口令长度（经验口径，见假设清单；须落在基座强度规则 8~128 之内）
INITIAL_PASSWORD_LENGTH = 16
#: 四类字符集。刻意剔除易混淆字符（0 O 1 l I）与 ``_``（``_`` 属正则 \w，
#: 不构成基座强度规则中的「符号」类）
_PW_LOWER = "abcdefghjkmnpqrstuvwxyz"
_PW_UPPER = "ABCDEFGHJKMNPQRSTUVWXYZ"
_PW_DIGITS = "23456789"
_PW_SYMBOLS = "!@#%*+-=?"
_PW_CLASSES: tuple[str, ...] = (_PW_LOWER, _PW_UPPER, _PW_DIGITS, _PW_SYMBOLS)
_PW_ALPHABET = "".join(_PW_CLASSES)


def generate_initial_password() -> str:
    """用 ``secrets`` 生成一枚初始口令：四类字符各至少一位，长度固定 16。

    生成结果只在调用方本次响应里出现一次；本函数不记录、不缓存、不抛出
    含口令的异常。密码学随机源全部来自 ``secrets`` 模块。
    """
    picked = [secrets.choice(charset) for charset in _PW_CLASSES]
    picked.extend(
        secrets.choice(_PW_ALPHABET) for _ in range(INITIAL_PASSWORD_LENGTH - len(picked))
    )
    secrets.SystemRandom().shuffle(picked)
    return "".join(picked)


# ---------------------------------------------------------------------------
# 异常体系（消息一律不含口令、手机号、令牌与上游响应原文）
# ---------------------------------------------------------------------------
class MemberBackendError(RuntimeError):
    """成员后端错误基类。"""


class MemberBackendNotConfigured(MemberBackendError):
    """基座地址 / 服务令牌未配置（路由层映射 503）。"""


class MemberBackendNotImplemented(MemberBackendError, NotImplementedError):
    """骨架方法尚未对接基座（部署期联调项；路由层映射 503）。"""


class MemberBackendUnavailable(MemberBackendError):
    """基座不可达、超时、响应不合约，或拒绝了服务令牌（路由层映射 503）。"""


class MemberBackendRejected(MemberBackendError):
    """基座以业务理由拒绝本次操作（路由层映射 409 ``E_BACKEND_REJECTED``）。"""


class MemberBackendNotFound(MemberBackendRejected):
    """目标成员不存在（路由层映射 409 ``E_MEMBER_NOT_FOUND``）。"""


class MemberBackendConflict(MemberBackendRejected):
    """用户名已被占用等冲突（路由层映射 409 ``E_USERNAME_EXISTS``）。"""


# ---------------------------------------------------------------------------
# 数据形态
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class MemberRecord:
    """一个成员的只读快照（**不含口令**；``phone`` 为原始号码，仅在服务端流转）。"""

    id: int
    username: str
    display_name: str
    dept_id: int | None
    dept_name: str
    role: str
    email: str | None
    phone: str | None
    status: str
    is_system_admin: bool
    last_login_at: str | None
    created_at: str | None


@dataclass(frozen=True)
class NewMember:
    """待创建成员的资料（已通过字段校验；**不含口令**——口令只经关键字参数传递）。"""

    username: str
    display_name: str
    dept_id: int
    role: str
    email: str | None = None
    phone: str | None = None


@dataclass(frozen=True)
class MemberPage:
    """成员列表分页结果（契约 K2：``total`` / ``page`` / ``page_size`` / ``items``）。"""

    total: int
    page: int
    page_size: int
    items: tuple[MemberRecord, ...]


def _seed(
    member_id: int,
    username: str,
    display_name: str,
    dept_id: int,
    role: str,
    *,
    email: str | None,
    phone: str | None,
    status: str,
    is_system_admin: bool = False,
    last_login_at: str | None,
    created_at: str,
) -> MemberRecord:
    """按字典部门名补全部门名称，构造一枚合成种子成员（仅供 :data:`SEED_MEMBERS`）。"""
    dept_name = next(
        str(item["name"]) for item in MEMBER_DICTIONARY["departments"] if item["id"] == dept_id
    )
    return MemberRecord(
        id=member_id,
        username=username,
        display_name=display_name,
        dept_id=dept_id,
        dept_name=dept_name,
        role=role,
        email=email,
        phone=phone,
        status=status,
        is_system_admin=is_system_admin,
        last_login_at=last_login_at,
        created_at=created_at,
    )


#: 内存 fake 的合成种子成员（可辨识的合成形态；``@synthetic.invalid`` 为
#: RFC 2606 保留域，号码为 ``138 0000 00xx`` 合成号段）
SEED_MEMBERS: tuple[MemberRecord, ...] = (
    _seed(
        1, "synthetic_admin", "合成系统管理员", 6, ADMIN_ROLE_KEY,
        email="synthetic_admin@synthetic.invalid", phone="13800000001",
        status=STATUS_ACTIVE, is_system_admin=True,
        last_login_at="2026-12-01T08:30:00+08:00",
        created_at="2026-01-05T09:00:00+08:00",
    ),
    _seed(
        2, "synthetic_admin2", "合成管理员乙", 6, ADMIN_ROLE_KEY,
        email="synthetic_admin2@synthetic.invalid", phone="13800000002",
        status=STATUS_ACTIVE,
        last_login_at="2026-11-28T16:05:00+08:00",
        created_at="2026-01-05T09:10:00+08:00",
    ),
    _seed(
        3, "synthetic_zhang", "合成成员张", 2, "member",
        email="synthetic_zhang@synthetic.invalid", phone="13800000003",
        status=STATUS_ACTIVE,
        last_login_at="2026-12-02T10:12:00+08:00",
        created_at="2026-02-11T14:00:00+08:00",
    ),
    _seed(
        4, "synthetic_li", "合成成员李", 3, "readonly",
        email=None, phone="13800000004",
        status=STATUS_DISABLED,
        last_login_at=None,
        created_at="2026-02-20T09:30:00+08:00",
    ),
    _seed(
        5, "synthetic_wang", "合成成员王", 4, "member",
        email="synthetic_wang@synthetic.invalid", phone=None,
        status=STATUS_ACTIVE,
        last_login_at="2026-11-30T19:45:00+08:00",
        created_at="2026-03-02T11:20:00+08:00",
    ),
    _seed(
        6, "synthetic_zhao", "合成成员赵", 5, "member",
        email=None, phone="13800000006",
        status=STATUS_ACTIVE,
        last_login_at="2026-12-03T09:00:00+08:00",
        created_at="2026-03-15T15:40:00+08:00",
    ),
    _seed(
        7, "synthetic_off_admin", "合成停用管理员", 1, ADMIN_ROLE_KEY,
        email=None, phone=None,
        status=STATUS_DISABLED,
        last_login_at=None,
        created_at="2026-04-01T10:00:00+08:00",
    ),
)

# ---------------------------------------------------------------------------
# 协议（路由层访问账号系统的唯一通道）
# ---------------------------------------------------------------------------
class MemberBackend(Protocol):
    """成员后端协议（**同步**接口：路由层为同步端点，由框架线程池调度）。

    实现方契约（部署期对接真实基座时必须逐条满足）：

    - **不得直写数据库**：只经基座提供的账号接口（红线 6）。
    - :meth:`create_members` **必须原子**：任一行失败时不得留下任何成员
      （契约 K2：「确认导入时任一行失败则整批不写入」）。
    - :meth:`create_member` / :meth:`create_members` / :meth:`reset_password`
      只允许保存口令的不可逆摘要；**不得**把口令写入日志、审计或异常信息。
    - 任何失败一律以 :class:`MemberBackendError` 子类抛出，异常消息**不得**包含
      口令、手机号、令牌与上游响应原文（路由层不会把异常消息回显给调用方）。
    - 实现须可被多线程并发调用。
    - :meth:`username_exists` 须**忽略大小写**且把**已停用**成员计入（占用即存在）。
    """

    def list_members(
        self,
        *,
        keyword: str = "",
        role: str | None = None,
        status: str | None = None,
        dept_id: int | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> MemberPage:
        """按条件分页列出成员（``keyword`` 匹配用户名或姓名）。"""
        ...

    def get_meta(self) -> dict[str, list[dict[str, Any]]]:
        """返回 ``{"roles": [...], "statuses": [...], "departments": [...]}``。

        ``roles`` / ``statuses`` 元素形如 ``{"key", "label"}``；``departments``
        元素形如 ``{"id", "name", "parent_id"}``。
        """
        ...

    def get_member(self, member_id: int) -> MemberRecord | None:
        """取单个成员；不存在返回 ``None``。"""
        ...

    def username_exists(self, username: str) -> bool:
        """判断用户名是否已被占用（忽略大小写；已停用成员同样算占用）。"""
        ...

    def count_active_admins(self) -> int:
        """统计角色为管理员且状态为启用的成员数（含系统超级管理员）。"""
        ...

    def is_system_admin(self, member_id: int) -> bool:
        """判断成员是否为系统超级管理员（保护规则的权威判据）。"""
        ...

    def create_member(self, member: NewMember, *, password: str) -> MemberRecord:
        """创建成员并设置初始口令；用户名已占用抛 :class:`MemberBackendConflict`。"""
        ...

    def create_members(
        self, members: Sequence[NewMember], *, passwords: Sequence[str]
    ) -> list[MemberRecord]:
        """批量创建成员（**原子**：任一行失败则整批不写）。"""
        ...

    def update_member(self, member_id: int, changes: Mapping[str, Any]) -> MemberRecord:
        """更新成员资料；``changes`` 的键 ⊆ {display_name, dept_id, role, email, phone}。"""
        ...

    def set_status(self, member_id: int, status: str) -> MemberRecord:
        """设置启用 / 停用状态。"""
        ...

    def reset_password(self, member_id: int, *, new_password: str) -> None:
        """把成员口令重置为新口令（实现方只保存不可逆摘要）。"""
        ...

    def revoke_sessions(self, member_id: int) -> None:
        """吊销该成员的全部登录态（角色变更与重置口令后由路由层调用）。"""
        ...


# ---------------------------------------------------------------------------
# 内存 fake（合成数据；供单测与本地预览）
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class _StoredMember:
    """fake 内部存储：成员快照 + 口令加盐摘要 + 会话版本号。"""

    record: MemberRecord
    password_salt: str
    password_digest: str
    session_version: int


def _digest_password(salt: str, password: str) -> str:
    """fake 专用口令摘要（加盐 SHA-256；**非生产口令存储方案**，仅证明不存明文）。"""
    return hashlib.sha256(f"{salt}:{password}".encode("utf-8")).hexdigest()


def _is_int(value: Any) -> bool:
    """是否为真正的整数（``bool`` 是 ``int`` 子类，此处显式排除）。"""
    return isinstance(value, int) and not isinstance(value, bool)


def _is_optional_str(value: Any) -> bool:
    """是否为 ``None`` 或字符串。"""
    return value is None or isinstance(value, str)


class InMemoryMemberBackend:
    """内存 fake：实现 :class:`MemberBackend` 协议，数据全部为合成占位。

    - 写操作全部原子且线程安全（内部可重入锁）；
    - 口令只保存加盐 SHA-256 摘要，任何对外方法都不返回口令；
    - :attr:`revoked_session_member_ids` 记录被吊销会话的成员 id 流水，
      供测试断言「角色变更 / 重置口令后确实调用了吊销」。

    :param seed: ``True`` 载入 :data:`SEED_MEMBERS`；``False`` 得到空库；
        也可传入自定义的 :class:`MemberRecord` 序列（会被拷贝保存，互不共享）。
    """

    #: :meth:`update_member` 允许修改的字段
    _UPDATE_FIELDS: tuple[str, ...] = ("display_name", "dept_id", "role", "email", "phone")

    def __init__(self, *, seed: bool | Sequence[MemberRecord] = True) -> None:
        self._lock = threading.RLock()
        self._departments: dict[int, str] = {
            int(item["id"]): str(item["name"]) for item in MEMBER_DICTIONARY["departments"]
        }
        self._members: dict[int, _StoredMember] = {}
        self._next_id = 1
        self._revoked: list[int] = []
        if seed is True:
            initial: Sequence[MemberRecord] = SEED_MEMBERS
        elif not seed:
            initial = ()
        else:
            initial = tuple(seed)
        for record in initial:
            self._insert(record)

    # -- 内部工具（调用方须已持锁）----------------------------------------
    def _insert(self, record: MemberRecord) -> None:
        self._members[record.id] = _StoredMember(
            record=record, password_salt="", password_digest="", session_version=0
        )
        self._next_id = max(self._next_id, record.id + 1)

    def _stored(self, member_id: int) -> _StoredMember:
        if not _is_int(member_id):
            raise MemberBackendNotFound("成员编号不合法")
        stored = self._members.get(member_id)
        if stored is None:
            raise MemberBackendNotFound("成员不存在")
        return stored

    def _require_department(self, dept_id: Any) -> int:
        if not _is_int(dept_id) or dept_id not in self._departments:
            raise MemberBackendRejected("部门不存在")
        return int(dept_id)

    def _taken(self, username: str) -> bool:
        folded = username.casefold()
        return any(
            item.record.username.casefold() == folded for item in self._members.values()
        )

    def _validate_new(self, member: NewMember, *, taken_in_batch: set[str]) -> None:
        """校验一枚待建成员（不落库）。"""
        if not isinstance(member, NewMember):
            raise MemberBackendRejected("成员资料形态不合约")
        self._require_department(member.dept_id)
        if member.role not in ROLE_KEYS:
            raise MemberBackendRejected("角色不存在")
        if not isinstance(member.username, str) or not member.username:
            raise MemberBackendRejected("用户名不合法")
        if self._taken(member.username) or member.username.casefold() in taken_in_batch:
            raise MemberBackendConflict("用户名已存在")

    def _stamp(self, member: NewMember, member_id: int) -> MemberRecord:
        """为待建成员生成带指定 id 的快照（不落库）。"""
        return MemberRecord(
            id=member_id,
            username=member.username,
            display_name=member.display_name,
            dept_id=member.dept_id,
            dept_name=self._departments[member.dept_id],
            role=member.role,
            email=member.email,
            phone=member.phone,
            status=STATUS_ACTIVE,
            is_system_admin=False,
            last_login_at=None,
            created_at=utc_now_iso(),
        )

    # -- 供测试 / 预览观测的状态 ------------------------------------------
    @property
    def revoked_session_member_ids(self) -> tuple[int, ...]:
        """被调用过 :meth:`revoke_sessions` 的成员 id 流水（只读快照）。"""
        with self._lock:
            return tuple(self._revoked)

    def snapshot(self) -> tuple[MemberRecord, ...]:
        """当前全部成员快照（按 id 升序；用于断言「预检不写任何数据」）。"""
        with self._lock:
            return tuple(self._members[mid].record for mid in sorted(self._members))

    def plaintext_passwords_in_memory(self, candidates: Sequence[str]) -> list[str]:
        """返回 ``candidates`` 中出现在 fake 任何内部状态里的明文（应为空列表）。"""
        with self._lock:
            blob = repr({"members": self._members, "revoked": self._revoked})
        return [candidate for candidate in candidates if candidate and candidate in blob]

    def drop_department(self, dept_id: int) -> None:
        """（测试辅助）模拟部门被撤销，用于构造「预检之后部门失效」的场景。"""
        with self._lock:
            self._departments.pop(int(dept_id), None)

    # -- 协议实现 ----------------------------------------------------------
    def list_members(
        self,
        *,
        keyword: str = "",
        role: str | None = None,
        status: str | None = None,
        dept_id: int | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> MemberPage:
        with self._lock:
            needle = keyword.strip().casefold()
            matched = [
                item.record
                for item in self._members.values()
                if (not needle
                    or needle in item.record.username.casefold()
                    or needle in item.record.display_name.casefold())
                and (role is None or item.record.role == role)
                and (status is None or item.record.status == status)
                and (dept_id is None or item.record.dept_id == dept_id)
            ]
            matched.sort(key=lambda record: record.id)
            start = (page - 1) * page_size
            return MemberPage(
                total=len(matched),
                page=page,
                page_size=page_size,
                items=tuple(matched[start:start + page_size]),
            )

    def get_meta(self) -> dict[str, list[dict[str, Any]]]:
        with self._lock:
            return dictionary_snapshot()

    def get_member(self, member_id: int) -> MemberRecord | None:
        with self._lock:
            if not _is_int(member_id):
                return None
            stored = self._members.get(member_id)
            return None if stored is None else stored.record

    def username_exists(self, username: str) -> bool:
        if not isinstance(username, str) or not username:
            return False
        with self._lock:
            return self._taken(username)

    def count_active_admins(self) -> int:
        with self._lock:
            return sum(
                1
                for item in self._members.values()
                if item.record.role == ADMIN_ROLE_KEY and item.record.status == STATUS_ACTIVE
            )

    def is_system_admin(self, member_id: int) -> bool:
        with self._lock:
            return self._stored(member_id).record.is_system_admin

    def create_member(self, member: NewMember, *, password: str) -> MemberRecord:
        return self.create_members([member], passwords=[password])[0]

    def create_members(
        self, members: Sequence[NewMember], *, passwords: Sequence[str]
    ) -> list[MemberRecord]:
        """原子批量创建：全部行校验并铸成快照后，才一次性落库。"""
        with self._lock:
            member_list = list(members)
            password_list = list(passwords)
            if len(member_list) != len(password_list):
                raise MemberBackendRejected("成员与口令数量不一致")
            staged: list[_StoredMember] = []
            taken_in_batch: set[str] = set()
            next_id = self._next_id
            for member, password in zip(member_list, password_list):
                self._validate_new(member, taken_in_batch=taken_in_batch)
                if not isinstance(password, str) or not password:
                    raise MemberBackendRejected("口令不能为空")
                taken_in_batch.add(member.username.casefold())
                salt = secrets.token_hex(16)
                staged.append(
                    _StoredMember(
                        record=self._stamp(member, next_id),
                        password_salt=salt,
                        password_digest=_digest_password(salt, password),
                        session_version=0,
                    )
                )
                next_id += 1
            for item in staged:
                self._members[item.record.id] = item
            self._next_id = next_id
            return [item.record for item in staged]

    def update_member(self, member_id: int, changes: Mapping[str, Any]) -> MemberRecord:
        with self._lock:
            stored = self._stored(member_id)
            if not isinstance(changes, Mapping):
                raise MemberBackendRejected("更新内容形态不合约")
            if set(changes) - set(self._UPDATE_FIELDS):
                raise MemberBackendRejected("更新内容含不支持的字段")
            fields: dict[str, Any] = {}
            if "display_name" in changes:
                try:
                    fields["display_name"] = normalize_display_name(changes["display_name"])
                except MemberFieldError:
                    raise MemberBackendRejected("姓名不合法") from None
            if "dept_id" in changes:
                fields["dept_id"] = self._require_department(changes["dept_id"])
                fields["dept_name"] = self._departments[fields["dept_id"]]
            if "role" in changes:
                if changes["role"] not in ROLE_KEYS:
                    raise MemberBackendRejected("角色不存在")
                fields["role"] = changes["role"]
            for optional in ("email", "phone"):
                if optional in changes:
                    if not _is_optional_str(changes[optional]):
                        raise MemberBackendRejected("联系方式不合法")
                    fields[optional] = changes[optional]
            updated = dataclasses.replace(stored.record, **fields)
            self._members[member_id] = dataclasses.replace(stored, record=updated)
            return updated

    def set_status(self, member_id: int, status: str) -> MemberRecord:
        with self._lock:
            stored = self._stored(member_id)
            if status not in STATUS_KEYS:
                raise MemberBackendRejected("状态不存在")
            updated = dataclasses.replace(stored.record, status=status)
            self._members[member_id] = dataclasses.replace(stored, record=updated)
            return updated

    def reset_password(self, member_id: int, *, new_password: str) -> None:
        with self._lock:
            stored = self._stored(member_id)
            if not isinstance(new_password, str) or not new_password:
                raise MemberBackendRejected("口令不能为空")
            salt = secrets.token_hex(16)
            self._members[member_id] = dataclasses.replace(
                stored,
                password_salt=salt,
                password_digest=_digest_password(salt, new_password),
            )

    def revoke_sessions(self, member_id: int) -> None:
        with self._lock:
            stored = self._stored(member_id)
            self._members[member_id] = dataclasses.replace(
                stored, session_version=stored.session_version + 1
            )
            self._revoked.append(member_id)


# ---------------------------------------------------------------------------
# BISHENG 基座 API 客户端骨架（部署期联调项 R1 / R2）
# ---------------------------------------------------------------------------
#: 基座地址环境变量名（占位见 deploy/.env.example）
ENV_NAME_MEMBER_BACKEND_BASE_URL = "JTY_MEMBER_BACKEND_BASE_URL"
#: 服务令牌环境变量名（占位见 deploy/.env.example）
ENV_NAME_MEMBER_BACKEND_TOKEN = "JTY_MEMBER_BACKEND_TOKEN"

#: 基座 v1 接口公共前缀（证据：基座 ``api/router.py:79-81``）
BISHENG_API_PREFIX = "/api/v1"
#: 基座登录态 cookie 名（证据：基座 ``user/domain/services/auth.py:139``）
BISHENG_ACCESS_TOKEN_COOKIE = "access_token_cookie"
#: 单次基座调用超时秒数（经验口径，调参入口即本常量；见假设清单）
DEFAULT_REQUEST_TIMEOUT_SECONDS = 10.0
#: 服务令牌允许的字符集（基座登录态为三段 base64url 以 ``.`` 相连；收窄字符集
#: 同时杜绝把空白、分号等注入 Cookie 头的可能）
_TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_.=-]+")


def _is_valid_base_url(url: str) -> bool:
    """基座地址是否为纯 ``scheme://host[:port]`` 形态（不含路径、查询串与内嵌凭据）。"""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        return False
    if not parts.netloc or parts.hostname is None:
        return False
    if parts.username or parts.password or parts.query or parts.fragment:
        return False
    return parts.path in ("", "/")


def _validate_config(base_url: str, token: str) -> tuple[str, str]:
    """校验并规范化基座地址与服务令牌；不合规一律 :class:`MemberBackendNotConfigured`。"""
    normalized = base_url.strip().rstrip("/")
    if any(ch.isspace() for ch in normalized) or not _is_valid_base_url(normalized):
        raise MemberBackendNotConfigured(
            "成员账号服务配置不合法：基座地址须为 http/https 绝对地址（不含路径）"
        )
    if not token or not _TOKEN_PATTERN.fullmatch(token):
        raise MemberBackendNotConfigured("成员账号服务配置不合法：服务令牌形态不合规")
    return normalized, token


def _not_ready(capability: str) -> MemberBackendNotImplemented:
    """骨架方法未对接基座时抛出的固定异常（不含任何入参内容）。"""
    return MemberBackendNotImplemented(
        f"部署期联调项 R1：{capability}尚未对接 BISHENG 基座"
    )


class BishengMemberBackend:
    """BISHENG v3.0.2 API 客户端**骨架**。

    已实现并可离线验证（httpx ``MockTransport``）：

    - :meth:`from_env`：从环境变量读取基座地址与服务令牌；缺失或形态不合规一律
      :class:`MemberBackendNotConfigured`（Fail-Closed，红线 7：本类零硬编码地址
      与凭据）。
    - :meth:`call_api`：通用调用管线——携带登录态 cookie、超时控制、统一信封
      解析，并把各类失败收敛为 :class:`MemberBackendError` 子类（异常消息只含
      异常类名 / HTTP 状态码 / 业务码，**绝不含**上游响应原文与令牌）。

    未实现（全部抛 :class:`MemberBackendNotImplemented`）：:class:`MemberBackend`
    协议的全部方法。基座接口形态经**只读勘察**确认如下（基座 commit
    ``81071da7ec5a30c1528a111db12bcf175af84471``，tag v3.0.2；路径均在
    ``bisheng/src/backend/bisheng/`` 下；勘察日期 2026-12-05）：

    - 挂载前缀 ``/api/v1``：``api/router.py:79-81``；用户路由挂载 ``:91``、
      部门 ``:116``、角色 ``:120``。
    - 鉴权载体：**仅 cookie** ``access_token_cookie``
      （``user/domain/services/auth.py:177-179``、``:599-601``），即一次登录态
      （会过期）；服务账号的选取与续期属部署期决策。
    - 响应信封 ``{"status_code", "status_message", "data"}``：
      ``api/v1/schemas.py:79-89``、``common/schemas/api.py:9-19``。
    - 成员列表：``GET /api/v1/user/list``（``user/api/user.py:418``，成功时
      HTTP 201）。
    - 新建：``POST /api/v1/user/create``（``user/api/user.py:1130``；请求体
      ``CreateUserReq`` 见 ``api/v1/schemas.py:360-366``，**不含姓名 / 部门 /
      邮箱 / 手机号**）；或部门本地成员 ``POST /api/v1/departments/{dept_id}/
      local-members``（``department/api/endpoints/department_member.py:96``；请求体
      见 ``department/domain/schemas/department_schema.py:67-78``）。
    - 更新：``POST /api/v1/user/update``（``user/api/user.py:664``；请求体
      ``UserUpdate`` 仅 ``user_id / avatar / delete``，见
      ``user/domain/models/user.py:183-186``）；或
      ``POST /api/v1/departments/{dept_id}/members/{user_id}/apply-edit``
      （``department_member.py:38``；请求体见 ``department_schema.py:18-31``）。
    - 角色：``POST /api/v1/user/role_add``（``user/api/user.py:872``）；角色清单
      ``GET /api/v1/roles``（``role/api/endpoints/role.py:45``）、
      ``GET /api/v1/role/list``（``user/api/user.py:813``）。
    - 重置口令：``POST /api/v1/user/reset_password``（``user/api/user.py:1030``；
      口令先经 RSA 解密再校验强度，``user/domain/services/user.py:248-282``；
      公钥 ``GET /api/v1/user/public_key``，``user/api/user.py:1014``）。
    - 部门树：``GET /api/v1/departments/children``
      （``department/api/endpoints/department.py:79``，逐层懒加载）。
    - 系统超级管理员判据：持有 ``AdminRole``（= 1，``database/constants.py:6``）。

    部署期必须先行裁决的阻塞点（详见 ``attempt-1_assumptions.md``）：

    1. **姓名**：基座用户表无对应列（``user/domain/models/user.py:34-58``）。
    2. **邮箱 / 手机号**：管理端接口无更新入口，仅 SSO 内部同步会写入
       （``sso_sync/domain/services/login_sync_service.py:393,397``）。
    3. **角色键 ↔ 基座 role_id 映射**、**部门 id ↔ department.id**：部署数据。
    4. **口令 RSA 加密**：需新增依赖（``requirements.txt`` 本批不可改）。
    5. **会话吊销**：基座无对外接口（``token_version`` 仅在停用、口令锁定等
       内部路径递增：``user/api/user.py:717-718``、``services/user.py:347``）。
    6. **批量原子创建**：基座逐个建号，无事务性批量接口。
    7. **服务令牌**：为会过期的登录态 cookie，且基座自身审计会把操作者记为
       该服务账号。

    部署期接线（本批 ``main.py`` 仅挂载路由，接线另行落地）::

        app.state.member_backend = BishengMemberBackend.from_env()
        # 未配置 → MemberBackendNotConfigured；未注入 → 路由层 503
    """

    def __init__(
        self,
        *,
        base_url: str,
        token: str,
        http_client: httpx.Client | None = None,
        timeout: float = DEFAULT_REQUEST_TIMEOUT_SECONDS,
    ) -> None:
        self._base_url, self._token = _validate_config(base_url, token)
        self._owns_client = http_client is None
        self._timeout = timeout
        self._client = http_client if http_client is not None else httpx.Client()

    def __repr__(self) -> str:
        """固定脱敏形态：绝不回显基座地址与服务令牌。"""
        return "BishengMemberBackend(<基座地址与服务令牌已脱敏>)"

    @classmethod
    def from_env(
        cls,
        environ: Mapping[str, str] | None = None,
        *,
        http_client: httpx.Client | None = None,
    ) -> "BishengMemberBackend":
        """从环境变量构造；缺地址 / 缺令牌 → :class:`MemberBackendNotConfigured`。"""
        source = os.environ if environ is None else environ
        base_url = (source.get(ENV_NAME_MEMBER_BACKEND_BASE_URL) or "").strip()
        token = (source.get(ENV_NAME_MEMBER_BACKEND_TOKEN) or "").strip()
        if not base_url or not token:
            raise MemberBackendNotConfigured("成员账号服务尚未配置（缺少基座地址或服务令牌）")
        return cls(base_url=base_url, token=token, http_client=http_client)

    def close(self) -> None:
        """释放自建的 HTTP 客户端（注入的客户端由注入方负责）。"""
        if self._owns_client:
            self._client.close()

    def call_api(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
    ) -> Any:
        """基座统一调用管线：返回信封中的 ``data``。

        :param method: HTTP 方法（GET / POST / PUT / PATCH / DELETE）。
        :param path: 以 ``/`` 开头的基座 v1 接口相对路径（不含 ``/api/v1`` 前缀）。
        :param params: 查询参数。
        :param json_body: JSON 请求体（``None`` 表示不带请求体）。

        失败收敛：网络异常 / 超时 / 非 2xx / 信封不合约 / 登录态被拒 →
        :class:`MemberBackendUnavailable`；HTTP 2xx 但信封业务码非 200 →
        :class:`MemberBackendRejected`。
        """
        if not path.startswith("/") or path.startswith("//"):
            raise ValueError("path 须为以单个 / 开头的相对路径")
        url = f"{self._base_url}{BISHENG_API_PREFIX}{path}"
        headers = {
            "Accept": "application/json",
            "Cookie": f"{BISHENG_ACCESS_TOKEN_COOKIE}={self._token}",
        }
        try:
            response = self._client.request(
                method.upper(),
                url,
                params=params,
                json=json_body,
                headers=headers,
                timeout=self._timeout,
            )
        except httpx.HTTPError as exc:
            raise MemberBackendUnavailable(
                f"基座不可达或响应超时（{type(exc).__name__}）"
            ) from None
        return self._unwrap(response)

    @staticmethod
    def _unwrap(response: httpx.Response) -> Any:
        """解析统一信封；任何不合约形态都收敛为固定异常（不带上游响应原文）。"""
        status = response.status_code
        if status in (401, 403):
            raise MemberBackendUnavailable("基座拒绝了服务令牌（登录态缺失、过期或权限不足）")
        try:
            payload = response.json()
        except ValueError:
            raise MemberBackendUnavailable(f"基座响应不是合法 JSON（HTTP {status}）") from None
        if not 200 <= status < 300:
            raise MemberBackendUnavailable(f"基座响应异常（HTTP {status}）")
        if not isinstance(payload, dict) or not _is_int(payload.get("status_code")):
            raise MemberBackendUnavailable("基座响应缺少统一信封（status_code/status_message/data）")
        if payload["status_code"] != 200:
            raise MemberBackendRejected(
                f"基座返回业务错误（HTTP {status}，业务码 {payload['status_code']}）"
            )
        return payload.get("data")

    # -- 协议方法：骨架（全部未对接，见类文档的阻塞点清单）-------------------
    def list_members(
        self,
        *,
        keyword: str = "",
        role: str | None = None,
        status: str | None = None,
        dept_id: int | None = None,
        page: int = 1,
        page_size: int = 20,
    ) -> MemberPage:
        """成员列表（候选 ``GET /user/list``；阻塞点：姓名、最近登录时间无来源，
        角色键 ↔ role_id 映射未定）。"""
        raise _not_ready("成员列表")

    def get_meta(self) -> dict[str, list[dict[str, Any]]]:
        """元数据（候选 ``GET /roles`` 与 ``GET /departments/children`` 逐层拉取）。

        阻塞点：角色键 ↔ role_id 映射未定。
        """
        raise _not_ready("角色与部门元数据")

    def get_member(self, member_id: int) -> MemberRecord | None:
        """单个成员（基座无按 id 取单个用户的接口，需由列表结果换算）。"""
        raise _not_ready("单个成员查询")

    def username_exists(self, username: str) -> bool:
        """用户名占用判断（候选 ``GET /user/list?name=`` 后精确比对）。

        阻塞点：基座用户名不唯一且大小写比较规则取决于库排序规则。
        """
        raise _not_ready("用户名占用判断")

    def count_active_admins(self) -> int:
        """启用中的管理员计数（候选 ``GET /user/admin`` 与用户列表换算）。"""
        raise _not_ready("启用管理员计数")

    def is_system_admin(self, member_id: int) -> bool:
        """系统超级管理员判据（候选：用户角色含 ``AdminRole`` = 1）。"""
        raise _not_ready("系统超级管理员判定")

    def create_member(self, member: NewMember, *, password: str) -> MemberRecord:
        """新建成员（候选 ``POST /user/create`` 或部门本地成员接口）。

        阻塞点：姓名 / 部门 / 邮箱 / 手机号无承载列，口令需 RSA 加密。
        """
        raise _not_ready("新建成员")

    def create_members(
        self, members: Sequence[NewMember], *, passwords: Sequence[str]
    ) -> list[MemberRecord]:
        """批量原子创建（基座无事务性批量接口，需预检 + 补偿或补丁）。"""
        raise _not_ready("批量创建成员")

    def update_member(self, member_id: int, changes: Mapping[str, Any]) -> MemberRecord:
        """更新资料（阻塞点：邮箱 / 手机号在管理端接口无更新入口）。"""
        raise _not_ready("更新成员资料")

    def set_status(self, member_id: int, status: str) -> MemberRecord:
        """启用 / 停用（候选 ``POST /user/update``，``delete`` = 0 / 1）。"""
        raise _not_ready("启用与停用")

    def reset_password(self, member_id: int, *, new_password: str) -> None:
        """重置口令（候选 ``POST /user/reset_password``；阻塞点：RSA 加密）。"""
        raise _not_ready("重置口令")

    def revoke_sessions(self, member_id: int) -> None:
        """吊销会话（部署期联调项 R2：基座无对外接口）。"""
        raise MemberBackendNotImplemented("部署期联调项 R2：会话吊销在基座上的等价能力尚未确定")
