# -*- coding: utf-8 -*-
"""local_sim —— 扩展服务的「本机模拟启动」入口（批次 20261210-2100-deploy-smoke · 分支 C · 契约 K9）。

本模块是 ``jty-extensions/app/`` 下的**新增**模块，用于让扩展服务在本机用合成数据
真实启动并被访问；**不改动** ``main.py`` / ``core/auth.py`` / ``routers/**`` 等既有文件。

**加载本模块没有任何副作用**：不读环境变量、不导入应用入口 ``main``、不构造应用、
不启动任何东西。所以无论怎样加载它（``import app.local_sim``，或按文件路径单独加载），
都不需要预先设置环境变量，结果也与加载顺序无关。

应用由**显式的工厂函数** :func:`build_sim_app` 按需构造，由调用方给出配置（开关、
模拟账号后端地址）。生效条件（契约 K9 逐字）：**仅当环境变量 ``JTY_LOCAL_SIM=1``
时生效**；取其它值或未设置时工厂拒绝构造（抛 :class:`SimEntryDisabled`），**不会**
静默退回生产形态。服务的默认行为与现状完全一致（生产入口仍是 ``app.main:app``）。

两种启动写法（都只应在 ``JTY_LOCAL_SIM=1`` 下使用）::

    uvicorn app.local_sim:app                        # 惰性入口：启动进入 lifespan 时才调用工厂
    uvicorn --factory app.local_sim:build_sim_app    # 显式工厂：加载配置时就调用工厂

不设 ``JTY_LOCAL_SIM=1`` 时两种写法都**拒绝启动**：以非 0 退出、给出中文说明、
**不监听任何端口**——不会出现「端口在监听、请求全部 500」的空壳服务。惰性入口在
lifespan 启动阶段回「启动失败」，uvicorn 据此在绑定端口之前退出（退出码 3）；显式
工厂写法则由工厂抛出异常，uvicorn 以未捕获异常退出（退出码 1）。

加载方式（两种都能正常加载，且加载时同样没有副作用）：

- **作为包内模块**（``uvicorn app.local_sim:app``、``import app.local_sim``）：依赖走相对导入；
- **被单独加载**（按文件路径 ``spec_from_file_location``）：依赖走平铺名导入；
  ``jty-extensions/app`` 不在 ``sys.path`` 上时，把同目录的 ``services`` 包按文件位置
  以规范名载入，**不改 ``sys.path``**。

做了什么（只做「注入」，不改任何既有逻辑）::

    app = main.create_app()            # 既有入口，原样调用
    app.state.member_backend     = ...  # 成员接口数据后端
    app.state.member_audit_sink  = ...  # 成员写操作审计
    app.state.audit_view_fetcher = ...  # 运营审计看板取数

注入内容：

- ``member_backend``：:class:`HttpMemberBackend` —— 实现既有
  ``services.member_backend.MemberBackend`` 协议的全部 12 个同步方法，内部经 HTTP
  调用**本机模拟账号后端**（``scripts/member_backend_sim.py``）。数据不落在本进程，
  这样冒烟真正走过「扩展服务 → 外部账号后端」这一跳，而不是进程内自说自话。
  地址由调用方直接给出，缺省取环境变量 ``JTY_LOCAL_MEMBER_BACKEND_URL``。
- ``member_audit_sink``：把六键审计记录追加到**内存列表**（:data:`AUDIT_LOG`），
  供测试与冒烟观测；不写文件、不打日志。
- ``audit_view_fetcher``：返回合成的审计视图快照（四视图各若干行，全为编造数据）。

本模块**不注入** ``app.state.jty_identity_resolver``：角色直接取自令牌声明
（``core/auth.py:97-113`` 的默认分支），与既有单测口径一致。

安全边界（红线 7）：

- 本文件零密钥、零真实地址、零真实数据；
- 模拟账号后端地址只接受 ``http://127.0.0.1:<port>`` 等回环地址，其它一律拒绝
  （构造期抛错）——模拟数据不得被引向外部主机；
- 模型代理所需的上游地址与密钥仍由启动方在**运行期**注入环境变量，本模块不生成、
  不保存；只有在**显式构造应用或启动服务时**（:func:`build_sim_app`、:class:`LazySimApp`）
  才读取它们，加载模块时不读。

红线对应：红线 6（问数门禁与只读看板逻辑未动）、红线 7（仓库安全）。
"""

from __future__ import annotations

import importlib.util
import ipaddress
import json
import os
import sys
import threading
import urllib.error
import urllib.request
from typing import Any, Mapping, Sequence
from urllib.parse import urlencode, urlsplit

#: 本文件所在目录（即 ``jty-extensions/app``）
_APP_DIR = os.path.dirname(os.path.abspath(__file__))
#: 是否以「包内模块」形态加载（``app.local_sim``）；被单独加载（按文件路径）时为空串
_IN_PACKAGE = bool(__package__)


def _ensure_flat_services_package() -> None:
    """保证顶层包 ``services`` 可导入（只在「被单独加载」形态下调用）。

    ``jty-extensions/app`` 不在 ``sys.path`` 上时 ``import services`` 找不到包，本模块
    就加载不了。此时按文件位置把同目录下的 ``services`` 包以它的**规范名**登记进
    ``sys.modules``：之后无论以哪种方式再导入 ``services.*``，拿到的都是同一份模块，
    成员 seam 的异常类与数据类在全进程内保持唯一（路由层靠 ``isinstance`` 识别它们）。

    - ``services`` 已可导入时（含 pytest 经 ``tests/conftest.py`` 注入 ``sys.path`` 的情形）
      本函数不做任何事；
    - 不改 ``sys.path``，不读环境变量；
    - 登记后执行包体若失败，只移除本函数自己刚登记的那一个条目。
    """
    if "services" in sys.modules:
        return
    try:
        import services  # noqa: F401
        return
    except ModuleNotFoundError as exc:
        if exc.name != "services":
            raise
    package_dir = os.path.join(_APP_DIR, "services")
    spec = importlib.util.spec_from_file_location(
        "services", os.path.join(package_dir, "__init__.py"), submodule_search_locations=[package_dir]
    )
    if spec is None or spec.loader is None:  # pragma: no cover - 已存在的 .py 必能给出规格
        raise
    package = importlib.util.module_from_spec(spec)
    sys.modules["services"] = package
    try:
        spec.loader.exec_module(package)
    except BaseException:
        del sys.modules["services"]
        raise


if _IN_PACKAGE:  # 作为包内模块加载（uvicorn app.local_sim:app / import app.local_sim）
    from .services.member_backend import (
        STATUS_ACTIVE,
        ADMIN_ROLE_KEY,
        MemberBackendConflict,
        MemberBackendError,
        MemberBackendNotConfigured,
        MemberBackendNotFound,
        MemberBackendRejected,
        MemberBackendUnavailable,
        MemberPage,
        MemberRecord,
        NewMember,
    )
else:  # 被单独加载（按文件路径）；app 目录不在 sys.path 上时由下面的函数补位，不改 sys.path
    _ensure_flat_services_package()
    from services.member_backend import (  # noqa: E402 - 须先保证 services 可导入
        STATUS_ACTIVE,
        ADMIN_ROLE_KEY,
        MemberBackendConflict,
        MemberBackendError,
        MemberBackendNotConfigured,
        MemberBackendNotFound,
        MemberBackendRejected,
        MemberBackendUnavailable,
        MemberPage,
        MemberRecord,
        NewMember,
    )

__all__ = [
    "AUDIT_LOG",
    "ENV_NAME_LOCAL_SIM",
    "ENV_NAME_MEMBER_BACKEND_URL",
    "LazySimApp",
    "SIM_FLAG",
    "SimEntryDisabled",
    "audit_view_fetcher",
    "build_sim_app",
    "is_loopback_url",
    "local_audit_sink",
]

# ---------------------------------------------------------------------------
# 环境变量名与常量（值均为「名字字符串」，非任何密钥本体）
# ---------------------------------------------------------------------------
#: 模拟模式开关的环境变量名（契约 K9：仅 ``JTY_LOCAL_SIM=1`` 时生效）
ENV_NAME_LOCAL_SIM = "JTY_LOCAL_SIM"
#: 模拟账号后端地址的环境变量名（由 scripts/run_local_smoke.py 注入）
ENV_NAME_MEMBER_BACKEND_URL = "JTY_LOCAL_MEMBER_BACKEND_URL"
#: 开关生效的唯一取值
SIM_FLAG = "1"
#: 模拟账号后端的缺省地址（仅回环；与 scripts/member_backend_sim.py 的缺省端口一致）
DEFAULT_MEMBER_BACKEND_URL = "http://127.0.0.1:8091"
#: 单次模拟账号后端调用的超时秒数（经验阈值；调参入口即本常量，回退路径为改回 5.0）
MEMBER_BACKEND_TIMEOUT_SECONDS = 5.0
#: 模拟审计视图每视图行数（经验阈值；调参入口即本常量，回退路径为改回 12）
AUDIT_VIEW_ROW_COUNT = 12

#: 成员写操作审计记录（六键；内存列表，随进程存亡）
AUDIT_LOG: list[dict[str, Any]] = []


# ---------------------------------------------------------------------------
# 回环地址校验（模拟数据不得被引向外部主机）
# ---------------------------------------------------------------------------
def is_loopback_url(url: str) -> bool:
    """地址是否为 ``http://`` + 回环主机名 + 端口的形态（不含路径 / 查询串 / 凭据）。

    接受的主机名：``127.0.0.1``、``localhost``、``[::1]``；端口必须显式给出。
    """
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    if parts.scheme != "http" or not parts.netloc or port is None:
        return False
    if parts.username or parts.password or parts.query or parts.fragment:
        return False
    if parts.path not in ("", "/"):
        return False
    host = parts.hostname or ""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


# ---------------------------------------------------------------------------
# member_backend seam：经 HTTP 调用本机模拟账号后端
# ---------------------------------------------------------------------------
class _SimHttpError(Exception):
    """模拟账号后端调用失败的内部载体（消息不含口令、手机号与令牌）。"""


def _extract_detail(payload: Any) -> str:
    """从错误响应里取 ``detail``（FastAPI ``HTTPException`` 形态或纯串）。"""
    if isinstance(payload, dict):
        detail = payload.get("detail")
        if isinstance(detail, str):
            return detail
    return "模拟账号后端返回了无法识别的错误"


def _to_error(message: str) -> MemberBackendError:
    """把模拟后端的错误消息映射回 seam 的异常体系（路由层据此映射状态码）。

    模拟后端以 ``类别: 说明`` 形态回错误，类别取值 ``CONFLICT`` / ``NOT_FOUND`` /
    ``REJECTED`` / ``BAD_CALL`` / ``UNAVAILABLE``；类别之外的文字不参与判定，也不外泄给调用方。
    ``BAD_CALL``（调用不合约）与 ``UNAVAILABLE`` 都映射为「后端不可用」：调用方传参
    形态有问题时应当表现为 503，而不是被伪装成 409「业务被拒」而掩盖根因。
    """
    head, _, _rest = message.partition(":")
    kind = head.strip().upper()
    if kind == "CONFLICT":
        return MemberBackendConflict("模拟账号后端：用户名已存在")
    if kind == "NOT_FOUND":
        return MemberBackendNotFound("模拟账号后端：成员不存在")
    if kind == "REJECTED":
        return MemberBackendRejected("模拟账号后端：拒绝了本次操作")
    return MemberBackendUnavailable("模拟账号后端不可用")


def _record_from_json(item: Mapping[str, Any]) -> MemberRecord:
    """把模拟后端的成员 JSON 转成 :class:`MemberRecord`（缺键即抛错，不带病构造）。"""
    return MemberRecord(
        id=int(item["id"]),
        username=str(item["username"]),
        display_name=str(item["display_name"]),
        dept_id=None if item.get("dept_id") is None else int(item["dept_id"]),
        dept_name=str(item.get("dept_name") or ""),
        role=str(item["role"]),
        email=item.get("email"),
        phone=item.get("phone"),
        status=str(item["status"]),
        is_system_admin=bool(item.get("is_system_admin")),
        last_login_at=item.get("last_login_at"),
        created_at=item.get("created_at"),
    )


class HttpMemberBackend:
    """经 HTTP 访问模拟账号后端的 :class:`MemberBackend` 实现（同步，协议 12 方法）。

    方法签名与 ``services.member_backend.MemberBackend`` 协议**逐字一致**
    （证据：``member_backend.py:487-548``），由 ``tests/test_ext_api_smoke.py``
    用 ``inspect.signature`` 断言。
    """

    def __init__(self, base_url: str, *, timeout: float = MEMBER_BACKEND_TIMEOUT_SECONDS) -> None:
        if not is_loopback_url(base_url):
            raise ValueError(
                "模拟账号后端地址必须是 http://127.0.0.1:<端口> 形态的回环地址"
                f"（环境变量 {ENV_NAME_MEMBER_BACKEND_URL}）"
            )
        self._base_url = base_url.rstrip("/")
        self._timeout = timeout

    def __repr__(self) -> str:
        """固定脱敏形态：只回显端口。"""
        return f"HttpMemberBackend(loopback:{urlsplit(self._base_url).port})"

    def _call(self, method: str, path: str, body: Any = None) -> Any:
        """发一次请求并返回 JSON；任何失败收敛为 :class:`_SimHttpError`。"""
        url = f"{self._base_url}{path}"
        data = None
        headers = {"Accept": "application/json"}
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            # nosec B310 - 基址在构造期经 is_loopback_url() 强制 http + 回环地址，路径为本类内部常量
            with urllib.request.urlopen(request, timeout=self._timeout) as response:  # nosec B310
                raw = response.read()
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except Exception:  # noqa: BLE001 - 任何解析失败都按「无法识别」处理
                payload = None
            raise _SimHttpError(_extract_detail(payload)) from None
        except (urllib.error.URLError, OSError, ValueError) as exc:
            raise _SimHttpError(f"UNAVAILABLE: {type(exc).__name__}") from None
        if not raw:
            return None
        return json.loads(raw.decode("utf-8"))

    def _checked(self, method: str, path: str, body: Any = None) -> Any:
        """同 :meth:`_call`，但把内部异常收敛为 seam 的 ``MemberBackendError`` 子类。"""
        try:
            return self._call(method, path, body)
        except _SimHttpError as exc:
            raise _to_error(str(exc)) from None
        except (KeyError, TypeError, ValueError) as exc:
            raise MemberBackendUnavailable("模拟账号后端返回的数据形态不符合约定") from exc

    # -- 协议实现（与 MemberBackend 逐字对应）--------------------------------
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
        # 值为 None 的过滤条件**不进查询串**：urlencode 会把 None 序列化成字面量 "None"，
        # 那是「按角色/状态/部门 = "None" 过滤」而不是「不过滤」。
        query = urlencode(
            {name: value for name, value in (
                ("keyword", keyword), ("role", role), ("status", status),
                ("dept_id", dept_id), ("page", page), ("page_size", page_size),
            ) if value is not None}
        )
        payload = self._checked("GET", f"/members?{query}")
        return MemberPage(
            total=int(payload["total"]),
            page=int(payload["page"]),
            page_size=int(payload["page_size"]),
            items=tuple(_record_from_json(item) for item in payload["items"]),
        )

    def get_meta(self) -> dict[str, list[dict[str, Any]]]:
        payload = self._checked("GET", "/meta")
        if not isinstance(payload, dict) or not {"roles", "departments", "statuses"} <= set(payload):
            raise MemberBackendUnavailable("模拟账号后端返回的数据形态不符合约定")
        return {
            "roles": [dict(item) for item in payload["roles"]],
            "statuses": [dict(item) for item in payload["statuses"]],
            "departments": [dict(item) for item in payload["departments"]],
        }

    def get_member(self, member_id: int) -> MemberRecord | None:
        payload = self._checked("GET", f"/members/{int(member_id)}")
        return None if payload is None else _record_from_json(payload)

    def username_exists(self, username: str) -> bool:
        payload = self._checked("GET", f"/members/exists?{urlencode({'username': username})}")
        return bool(payload["exists"])

    def count_active_admins(self) -> int:
        payload = self._checked("GET", "/meta/count-active-admins")
        return int(payload["count"])

    def is_system_admin(self, member_id: int) -> bool:
        payload = self._checked("GET", f"/members/{int(member_id)}/is-system-admin")
        return bool(payload["is_system_admin"])

    def create_member(self, member: NewMember, *, password: str) -> MemberRecord:
        return self.create_members([member], passwords=[password])[0]

    def create_members(
        self, members: Sequence[NewMember], *, passwords: Sequence[str]
    ) -> list[MemberRecord]:
        payload = self._checked(
            "POST",
            "/members/batch",
            body={
                "members": [
                    {
                        "username": item.username,
                        "display_name": item.display_name,
                        "dept_id": item.dept_id,
                        "role": item.role,
                        "email": item.email,
                        "phone": item.phone,
                    }
                    for item in members
                ],
                "passwords": list(passwords),
            },
        )
        return [_record_from_json(item) for item in payload]

    def update_member(self, member_id: int, changes: Mapping[str, Any]) -> MemberRecord:
        payload = self._checked("PATCH", f"/members/{int(member_id)}", body=dict(changes))
        return _record_from_json(payload)

    def set_status(self, member_id: int, status: str) -> MemberRecord:
        payload = self._checked(
            "POST", f"/members/{int(member_id)}/status", body={"status": status}
        )
        return _record_from_json(payload)

    def reset_password(self, member_id: int, *, new_password: str) -> None:
        self._checked("POST", f"/members/{int(member_id)}/reset-password", body={"new_password": new_password})

    def revoke_sessions(self, member_id: int) -> None:
        self._checked("POST", f"/members/{int(member_id)}/revoke-sessions", body={})


# ---------------------------------------------------------------------------
# 审计 sink 与审计视图取数 seam
# ---------------------------------------------------------------------------
def local_audit_sink(record: Mapping[str, Any]) -> None:
    """``member_audit_sink``：把六键审计记录追加到内存列表（永不抛错、不打日志）。"""
    AUDIT_LOG.append(dict(record))


def audit_view_fetcher(view_name: str) -> dict[str, Any]:
    """``audit_view_fetcher``：返回一个审计只读视图的**合成**快照（零真实数据）。

    列定义与既有单测桩同口径（``tests/test_audit_views_api.py::_stub_fetcher``），
    行数据全部为编造值；视图名不在白名单时返回空行（路由层已先行 404，此处兜底）。
    """
    known = {
        "v_jty_daily_chat_metrics",
        "v_jty_dept_token_usage",
        "v_jty_kb_asset_summary",
        "v_jty_audit_events",
    }
    if view_name not in known:
        return {"columns": ["stat_date", "dept_name", "metric_value"], "rows": [], "truncated": False}
    rows = [
        {
            "stat_date": f"2026-11-{(index % 28) + 1:02d}",
            "dept_name": f"合成部门{index % 4 + 1}",
            "metric_value": (index + 1) * 17,
        }
        for index in range(AUDIT_VIEW_ROW_COUNT)
    ]
    return {
        "columns": ["stat_date", "dept_name", "metric_value"],
        "rows": rows,
        "truncated": False,
    }


# ---------------------------------------------------------------------------
# 应用构造：显式工厂（调用才构造；加载模块时不构造）
# ---------------------------------------------------------------------------
class SimEntryDisabled(RuntimeError):
    """模拟入口未启用（``JTY_LOCAL_SIM`` 不恰为 ``"1"``）——Fail-Closed，拒绝构造。"""


def _import_main():
    """导入应用入口模块 ``main``，导入方式与本模块的加载形态一致。

    - 包内形态：相对导入；
    - 单独加载形态：平铺导入。``app`` 目录不在 ``sys.path`` 上时 ``main`` 及其依赖都
      导不进来，此时给出明确说明，而不是让调用方去猜 ``ModuleNotFoundError``。
      （pytest 进程内该导入由 ``tests/conftest.py`` 的守卫改以唯一私有名 ``jty_app_main``
      落地，不会污染通用顶层名 ``main``。）
    """
    if _IN_PACKAGE:
        from . import main as main_module

        return main_module
    try:
        import main as main_module
    except ModuleNotFoundError as exc:
        if exc.name != "main":
            raise
        raise ImportError(
            "模拟入口是被单独加载的，且 jty-extensions/app 不在 sys.path 上，无法导入应用入口 main；"
            "请先 sys.path.insert(0, 'jty-extensions/app')，或改以包内形态启动（uvicorn app.local_sim:app）"
        ) from None
    expected = os.path.join(_APP_DIR, "main.py")
    actual = getattr(main_module, "__file__", None)
    try:
        is_own_entry = bool(actual) and os.path.samefile(actual, expected)
    except OSError:
        is_own_entry = False
    if not is_own_entry:
        raise ImportError(
            f"顶层名 main 指向了别的模块（{actual!r}），不是 {expected}；拒绝在它之上构造模拟应用"
        )
    return main_module


def build_sim_app(
    environ: Mapping[str, str] | None = None,
    *,
    backend_url: str | None = None,
):
    """构造「模拟模式」应用：既有 ``create_app()`` + 三个 seam 注入（**显式调用才构造**）。

    :param environ: 开关与模拟账号后端地址的来源；``None`` 时读 ``os.environ``。
        测试可直接传入映射，使构造结果不依赖进程环境。
    :param backend_url: 直接指定模拟账号后端地址；缺省取 ``environ`` 里的
        ``JTY_LOCAL_MEMBER_BACKEND_URL``，再缺省 :data:`DEFAULT_MEMBER_BACKEND_URL`。
    :raises SimEntryDisabled: ``JTY_LOCAL_SIM`` 不恰为 ``"1"``（Fail-Closed；
        是 ``RuntimeError`` 的子类）。此时不导入 ``main``、不构造任何对象。
    :raises Exception: 模拟模式**不绕过**既有 Fail-Closed——模型代理必填变量缺失、
        模拟账号后端地址非回环等，照常抛出。
    """
    source = os.environ if environ is None else environ
    if source.get(ENV_NAME_LOCAL_SIM) != SIM_FLAG:
        current = (
            "当前未设置" if ENV_NAME_LOCAL_SIM not in source
            else f"当前值为 {source[ENV_NAME_LOCAL_SIM]!r}"
        )
        raise SimEntryDisabled(
            f"模拟入口未启用：需要环境变量 {ENV_NAME_LOCAL_SIM}=1（{current}）；"
            "生产入口为 app.main:app，本机模拟请用 python scripts/run_local_smoke.py 启动"
        )
    if backend_url is None:
        backend_url = source.get(ENV_NAME_MEMBER_BACKEND_URL) or DEFAULT_MEMBER_BACKEND_URL

    main_module = _import_main()
    backend = HttpMemberBackend(backend_url)
    app = main_module.create_app()
    app.state.member_backend = backend
    app.state.member_audit_sink = local_audit_sink
    app.state.audit_view_fetcher = audit_view_fetcher
    return app


# ---------------------------------------------------------------------------
# 模块级 ASGI 入口（uvicorn app.local_sim:app）
# ---------------------------------------------------------------------------
class LazySimApp:
    """``uvicorn app.local_sim:app`` 的模块级入口：**首次被调用时才构造应用**。

    加载 :mod:`app.local_sim` 时本对象即被创建，但只是一个空壳——不读环境变量、不导入
    应用入口、不构造应用。uvicorn 启动后先向应用发来 lifespan 启动消息，本对象此时才
    调用 :func:`build_sim_app`：

    - 构造成功：把 lifespan 消息原样转交给真正的应用，之后所有请求都由它处理；
    - 构造被拒或失败：回 ``lifespan.startup.failed`` 并附中文原因。uvicorn 收到后在
      **绑定端口之前**退出（非 0），不会留下「端口在监听、请求全部 500」的空壳服务。

    这里必须「回启动失败消息」而不能「抛异常」：uvicorn 默认 ``lifespan=auto`` 会把
    抛异常当成「应用不支持 lifespan」，然后照常绑定端口。
    """

    def __init__(self) -> None:
        self._app: Any | None = None
        self._lock = threading.Lock()

    @property
    def built(self) -> bool:
        """真正的应用是否已构造（供测试断言「加载模块时不构造」）。"""
        return self._app is not None

    def _try_build(self) -> str | None:
        """按需构造应用；成功返回 ``None``，被拒或失败返回中文原因。"""
        with self._lock:
            if self._app is not None:
                return None
            try:
                self._app = build_sim_app()
            except SimEntryDisabled as exc:
                return str(exc)
            except Exception as exc:  # noqa: BLE001 - 任何构造失败都必须成为「拒绝启动」，不得带病运行
                return f"模拟入口启动失败：{type(exc).__name__}: {exc}"
            return None

    def _ensure_built(self) -> Any:
        """返回已构造的应用；构造被拒或失败时抛错（此时已没有 lifespan 通道可回）。"""
        reason = self._try_build()
        if reason is not None:
            raise RuntimeError(reason)
        return self._app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        """ASGI 入口。三个参数都必须显式给出：uvicorn 加载配置时会无参调用一次来探测
        「这是不是工厂」，本对象须在该探测中抛 ``TypeError`` 才会被当作应用本身。"""
        if scope["type"] != "lifespan":
            await self._ensure_built()(scope, receive, send)
            return
        first = await receive()
        if first["type"] == "lifespan.startup":
            reason = self._try_build()
            if reason is not None:
                await send({"type": "lifespan.startup.failed", "message": reason})
                return
        app = self._ensure_built()
        replayed = False

        async def replay() -> Any:
            """把刚取走的那条 lifespan 消息原样回放给真正的应用。"""
            nonlocal replayed
            if not replayed:
                replayed = True
                return first
            return await receive()

        await app(scope, replay, send)


#: 模块级 ASGI 入口。创建它不做任何事；应用要到 uvicorn 发来 lifespan 启动消息时才构造。
app = LazySimApp()
