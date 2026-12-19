#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/member_backend_sim.py —— 本机模拟账号后端（批次 20261210-2100-deploy-smoke · 分支 C · 契约 K7）。

扩展服务的成员接口（``/v1/admin/members/**``）经 ``app.state.member_backend`` 这个
seam 访问「外部账号后端」；部署期对接 BISHENG 账号系统，本机联调时由**本脚本**
顶替。它实现该 seam 所需的**全部操作**（协议 12 个方法，证据：
``jty-extensions/app/services/member_backend.py:471-548``），供
``jty-extensions/app/local_sim.py::HttpMemberBackend`` 经 HTTP 调用。

数据边界（红线 7 / 计划书 §6 风险 4）：

- 数据全部是**合成的虚构数据**：姓名、手机号、部门名、邮箱均为编造；
- 数据实现**复用**既有 ``InMemoryMemberBackend``（线程安全、写操作原子、只存口令摘要），
  不另写一套语义，避免与单测口径漂移；数据只驻内存，进程退出即消失；
- 手机号在列表接口由扩展服务按既有规则脱敏（``mask_phone``）后才对外返回。

网络边界（契约 K7 / K10）：

- **只监听 127.0.0.1**，不提供任何绑定其它地址的参数；
- 使用标准库 ``http.server``，零新增依赖；
- 不含任何密钥；口令只在请求体内走一次，服务端只保存加盐摘要，不写日志。

HTTP 接口（供 ``HttpMemberBackend`` 调用；全部为进程内回环流量）：

======================  =========================================================
方法 / 路径             用途
======================  =========================================================
GET    /healthz         存活探针
GET    /meta            角色 / 状态 / 部门字典
GET    /meta/count-active-admins   启用中的管理员数
GET    /members/exists  用户名是否被占用（``?username=``）
GET    /members/{id}/is-system-admin  是否系统超级管理员
GET    /members         成员列表（keyword / role / status / dept_id / page / page_size）
GET    /members/{id}    单个成员（不存在 404）
PATCH  /members/{id}     更新资料
POST   /members/{id}/status          启用 / 停用
POST   /members/{id}/reset-password  重置口令
POST   /members/{id}/revoke-sessions 吊销登录态
POST   /members         新建单个成员
POST   /members/batch   批量新建（原子）
======================  =========================================================

错误报文：业务错误以 ``{"detail": "类别: 说明"}`` 回复，类别取值
``CONFLICT``（409）/ ``NOT_FOUND``（404）/ ``REJECTED``（409，业务拒绝）/
``BAD_CALL``（422，调用不合约）/ ``UNAVAILABLE``（503），
与 seam 异常体系的映射见 ``local_sim._to_error``。

用法::

    python scripts/member_backend_sim.py                 # 127.0.0.1:8091
    python scripts/member_backend_sim.py --port 18091
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# ---------------------------------------------------------------------------
# 载入既有的成员数据实现（平铺导入 jty-extensions/app，与既有单测同口径）
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = REPO_ROOT / "jty-extensions" / "app"
if str(APP_DIR) not in sys.path:
    sys.path.insert(0, str(APP_DIR))

from services.member_backend import (  # noqa: E402
    InMemoryMemberBackend,
    MemberBackendConflict,
    MemberBackendError,
    MemberBackendNotFound,
    MemberBackendRejected,
    NewMember,
)

#: 只绑定回环地址（契约 K7 / K10）
BIND_HOST = "127.0.0.1"
#: 缺省端口（与 ``local_sim.DEFAULT_MEMBER_BACKEND_URL`` 一致）
DEFAULT_PORT = 8091
#: 单请求体大小上限（经验阈值；调参入口即本常量，回退路径为改回 256 KiB）
MAX_BODY_BYTES = 256 * 1024
#: 列表每页条数上限（经验阈值；回退路径为改回 100）
MAX_PAGE_SIZE = 100

_MEMBER_ID = re.compile(r"^/members/([0-9]{1,9})$")
_MEMBER_ACTION = re.compile(r"^/members/([0-9]{1,9})/(status|reset-password|revoke-sessions)$")
_MEMBER_FLAG = re.compile(r"^/members/([0-9]{1,9})/is-system-admin$")


class SimError(Exception):
    """处理过程中抛出的业务错误（携带 HTTP 状态码与 ``类别: 说明`` 文本）。"""

    def __init__(self, status: int, category: str, message: str) -> None:
        super().__init__(f"{category}: {message}")
        self.status = status
        self.category = category
        self.message = message


def map_backend_error(exc: Exception) -> SimError:
    """把 ``InMemoryMemberBackend`` 抛出的异常映射为带状态码的模拟错误。

    非 seam 异常原样抛回（不吞 ``KeyboardInterrupt`` / 系统错误之外的未知缺陷）。
    """
    if isinstance(exc, MemberBackendConflict):
        return SimError(409, "CONFLICT", "用户名已存在")
    if isinstance(exc, MemberBackendNotFound):
        return SimError(404, "NOT_FOUND", "成员不存在")
    if isinstance(exc, MemberBackendRejected):
        return SimError(409, "REJECTED", "操作被拒绝")
    if isinstance(exc, MemberBackendError):
        return SimError(503, "UNAVAILABLE", "模拟账号后端内部错误")
    raise exc


def record_json(record: Any) -> dict[str, Any]:
    """成员快照 → JSON（原始手机号只在回环链路上流转，由扩展服务脱敏后才对外）。"""
    return {
        "id": record.id,
        "username": record.username,
        "display_name": record.display_name,
        "dept_id": record.dept_id,
        "dept_name": record.dept_name,
        "role": record.role,
        "email": record.email,
        "phone": record.phone,
        "status": record.status,
        "is_system_admin": record.is_system_admin,
        "last_login_at": record.last_login_at,
        "created_at": record.created_at,
    }


def build_backend() -> InMemoryMemberBackend:
    """构造载有合成种子数据的后端实例。"""
    return InMemoryMemberBackend(seed=True)


def query_int(params: dict[str, list[str]], name: str, default: Any) -> Any:
    """取整型查询参数；缺省返回 ``default``，非数字串按「调用不合约」报 ``BAD_CALL``。

    刻意**不**容忍字面量 ``"None"``：那是调用方把「未设置」序列化错了，应当暴露为
    调用不合约（503），而不是被当成业务拒绝（409）掩盖住真正的根因。
    """
    raw = query_str(params, name)
    if raw == "":
        return default
    if not re.fullmatch(r"[0-9]{1,9}", raw):
        raise SimError(422, "BAD_CALL", f"查询参数 {name} 须为非负整数")
    return int(raw)


def query_str(params: dict[str, list[str]], name: str) -> str:
    """取字符串查询参数（缺失返回空串）。"""
    values = params.get(name)
    return values[0] if values else ""


def _optional(value: str) -> str | None:
    return value or None


class _Handler(BaseHTTPRequestHandler):
    """请求处理器：把 HTTP 请求翻译成对 ``InMemoryMemberBackend`` 的调用。"""

    server_version = "JtyMemberSim/0.1"
    sys_version = ""

    # 不打印逐请求访问日志（口令会随请求体传输，日志里不应出现任何请求内容）
    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002 - 框架约定签名
        return None

    @property
    def backend(self) -> InMemoryMemberBackend:
        return self.server.backend  # type: ignore[attr-defined,no-any-return]

    def _send(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self) -> dict[str, Any]:
        raw_length = self.headers.get("Content-Length") or "0"
        try:
            length = int(raw_length)
        except ValueError:
            raise SimError(400, "REJECTED", "请求体长度不合法") from None
        if length > MAX_BODY_BYTES:
            raise SimError(413, "REJECTED", "请求体过大")
        raw = self.rfile.read(length) if length > 0 else b""
        if not raw:
            return {}
        try:
            payload = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise SimError(400, "REJECTED", "请求体不是合法 JSON") from None
        if not isinstance(payload, dict):
            raise SimError(400, "REJECTED", "请求体必须是 JSON 对象")
        return payload

    def _dispatch(self, method: str) -> None:
        parts = urlsplit(self.path)
        path = parts.path.rstrip("/") or "/"
        params = parse_qs(parts.query, keep_blank_values=True)
        backend = self.backend
        try:
            self._route(method, path, params, backend)
        except SimError as exc:
            self._send(exc.status, {"detail": f"{exc.category}: {exc.message}"})
        except MemberBackendError as exc:
            mapped = map_backend_error(exc)
            self._send(mapped.status, {"detail": f"{mapped.category}: {mapped.message}"})
        except Exception:  # noqa: BLE001 - 模拟服务不得因单个请求崩溃
            self._send(500, {"detail": "UNAVAILABLE: 模拟账号后端内部错误"})

    def _route(self, method: str, path: str, params: dict[str, list[str]],
               backend: InMemoryMemberBackend) -> None:
        if method == "GET" and path == "/healthz":
            self._send(200, {"status": "ok", "service": "member-backend-sim"})
        elif method == "GET" and path == "/meta":
            self._send(200, backend.get_meta())
        elif method == "GET" and path == "/meta/count-active-admins":
            self._send(200, {"count": backend.count_active_admins()})
        elif method == "GET" and path == "/members/exists":
            self._send(200, {"exists": bool(backend.username_exists(query_str(params, "username")))})
        elif method == "GET" and path == "/members":
            self._send(200, list_members_json(backend, params))
        elif method == "POST" and path == "/members":
            self._send(201, record_json(create_one(backend, self._read_body())))
        elif method == "POST" and path == "/members/batch":
            self._send(201, [record_json(item) for item in create_many(backend, self._read_body())])
        elif method == "GET" and _MEMBER_FLAG.fullmatch(path):
            member_id = int(_MEMBER_FLAG.fullmatch(path).group(1))  # type: ignore[union-attr]
            self._send(200, {"is_system_admin": bool(backend.is_system_admin(member_id))})
        elif method == "GET" and _MEMBER_ID.fullmatch(path):
            record = backend.get_member(int(_MEMBER_ID.fullmatch(path).group(1)))  # type: ignore[union-attr]
            if record is None:
                raise SimError(404, "NOT_FOUND", "成员不存在")
            self._send(200, record_json(record))
        elif method == "PATCH" and _MEMBER_ID.fullmatch(path):
            changes = self._read_body()
            member_id = int(_MEMBER_ID.fullmatch(path).group(1))  # type: ignore[union-attr]
            self._send(200, record_json(backend.update_member(member_id, changes)))
        elif method == "POST" and _MEMBER_ACTION.fullmatch(path):
            matched = _MEMBER_ACTION.fullmatch(path)  # type: ignore[union-attr]
            self._action(backend, int(matched.group(1)), matched.group(2))
        else:
            self._send(404, {"detail": "NOT_FOUND: 接口不存在"})

    def _action(self, backend: InMemoryMemberBackend, member_id: int, action: str) -> None:
        body = self._read_body()
        if action == "status":
            status = body.get("status")
            if status not in ("active", "disabled"):
                raise SimError(422, "REJECTED", "状态取值不正确")
            self._send(200, record_json(backend.set_status(member_id, status)))
        elif action == "reset-password":
            new_password = body.get("new_password")
            if not isinstance(new_password, str) or not new_password:
                raise SimError(422, "REJECTED", "口令不能为空")
            backend.reset_password(member_id, new_password=new_password)
            self._send(200, {"id": member_id, "status": "ok"})
        else:  # revoke-sessions
            backend.revoke_sessions(member_id)
            self._send(200, {"id": member_id, "status": "ok"})

    # -- http.server 约定的请求方法名（大写）---------------------------------
    def do_GET(self) -> None:  # noqa: N802
        self._dispatch("GET")

    def do_POST(self) -> None:  # noqa: N802
        self._dispatch("POST")

    def do_PATCH(self) -> None:  # noqa: N802
        self._dispatch("PATCH")

    def send_error(self, *args: Any, **kwargs: Any) -> None:  # type: ignore[override]
        """把框架默认的 HTML 错误页（如未知方法的 501）收敛为 JSON 报文。"""
        status = args[0] if args else 500
        self._send(int(status), {"detail": f"REJECTED: 不支持的请求（HTTP {status}）"})


def list_members_json(
    backend: InMemoryMemberBackend, params: dict[str, list[str]]
) -> dict[str, Any]:
    """成员列表 → JSON 分页形态（``total / page / page_size / items``）。"""
    page = query_int(params, "page", 1)
    size = query_int(params, "page_size", 20)
    if not isinstance(page, int) or page < 1 or not isinstance(size, int) or not 1 <= size <= MAX_PAGE_SIZE:
        raise SimError(422, "BAD_CALL", "分页参数不正确")
    result = backend.list_members(
        keyword=query_str(params, "keyword"),
        role=_optional(query_str(params, "role")),
        status=_optional(query_str(params, "status")),
        dept_id=query_int(params, "dept_id", None),
        page=page,
        page_size=size,
    )
    return {
        "total": result.total,
        "page": result.page,
        "page_size": result.page_size,
        "items": [record_json(item) for item in result.items],
    }


def _new_member(payload: dict[str, Any]) -> NewMember:
    try:
        dept_id = payload["dept_id"]
        if isinstance(dept_id, bool) or not isinstance(dept_id, int):
            raise TypeError
        return NewMember(
            username=str(payload["username"]),
            display_name=str(payload["display_name"]),
            dept_id=dept_id,
            role=str(payload["role"]),
            email=payload.get("email"),
            phone=payload.get("phone"),
        )
    except (KeyError, TypeError):
        raise SimError(422, "REJECTED", "成员资料形态不合约") from None


def create_one(backend: InMemoryMemberBackend, body: dict[str, Any]) -> Any:
    password = body.get("password")
    if not isinstance(password, str) or not password:
        raise SimError(422, "REJECTED", "口令不能为空")
    return backend.create_member(_new_member(body), password=password)


def create_many(backend: InMemoryMemberBackend, body: dict[str, Any]) -> list[Any]:
    members = body.get("members")
    passwords = body.get("passwords")
    if not isinstance(members, list) or not isinstance(passwords, list) or len(members) != len(passwords):
        raise SimError(422, "REJECTED", "成员与口令数量不一致或形态不合约")
    if not all(isinstance(item, str) and item for item in passwords):
        raise SimError(422, "REJECTED", "口令不能为空")
    return backend.create_members([_new_member(item) for item in members], passwords=passwords)


class SimServer(ThreadingHTTPServer):
    """只绑回环地址的多线程模拟服务；持有一个后端实例。"""

    daemon_threads = True
    # 刻意**不**开启地址复用：Windows 上 ``SO_REUSEADDR`` 允许绑到已被监听的端口，
    # 会让「端口被占 → 报错退出」形同虚设，第二个实例静默起来却收不到请求。
    # 本服务是短命的本机工具，不需要复用；绑定失败应当如实暴露。
    allow_reuse_address = False

    def __init__(self, address: tuple[str, int], backend: InMemoryMemberBackend) -> None:
        if address[0] != BIND_HOST:
            raise ValueError(f"模拟账号后端只允许绑定 {BIND_HOST}")
        super().__init__(address, _Handler)
        self.backend = backend


def build_server(port: int = DEFAULT_PORT) -> SimServer:
    """在 ``127.0.0.1`` 的指定端口上创建模拟账号后端（不调用 ``serve_forever``）。"""
    return SimServer((BIND_HOST, port), build_backend())


def main(argv: list[str] | None = None) -> int:
    """命令行入口：解析参数、启动服务。返回进程退出码（正常停止为 0）。"""
    parser = argparse.ArgumentParser(
        prog="member_backend_sim.py", description="本机模拟账号后端（合成数据，只绑定回环地址）"
    )
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"监听端口（默认 {DEFAULT_PORT}）")
    args = parser.parse_args(argv)
    try:
        server = build_server(args.port)
    except OSError as exc:
        print(f"无法在 {BIND_HOST}:{args.port} 启动模拟账号后端：{exc}", file=sys.stderr)
        return 1
    print(
        f"[member-sim] 已启动：http://{BIND_HOST}:{server.server_address[1]}/（只绑定回环地址，合成数据）",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
