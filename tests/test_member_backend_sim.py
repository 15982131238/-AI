# -*- coding: utf-8 -*-
"""tests/test_member_backend_sim.py —— 模拟账号后端用例（批次 20261210-2100-deploy-smoke · 分支 C · 契约 K7）。

被测：``scripts/member_backend_sim.py``（以唯一模块名 ``spec_from_file_location`` 加载）。

覆盖：

- **只绑回环**：``SimServer`` 拒绝非 ``127.0.0.1`` 地址；服务在临时端口上真实监听并可访问；
- **seam 协议齐全**：模拟后端支撑 ``MemberBackend`` 协议的全部 12 个方法所需的 HTTP 接口；
- **数据合成**：种子成员的用户名 / 姓名 / 邮箱均为合成形态；
- **读写语义**（经真实 HTTP，回环流量）：列表分页与过滤、元数据、查重、单个查询、
  新建、更新、启停、重置口令、吊销会话、批量创建（**原子**）；
- **错误报文形态**：业务错误为 ``{"detail": "类别: 说明"}``；调用不合约回 ``BAD_CALL``
  （不得伪装成 ``REJECTED``）；未知方法回 JSON 而非框架默认的 HTML；
- **口令不落明文**：任何操作后 fake 内部状态里都不出现明文口令；
- **收集顺序无关（回归）**：分支 C 的三个测试文件**逆序**放在同一个全新解释器里运行也通过。

数据与安全纪律：全部数据为运行期生成的合成值；口令运行期生成；不触网（只连回环）。
teardown 纪律：脚本模块只在 ``sys.path`` **已有**该路径时不再插入（conftest 已注入同一条
绝对路径）；本文件**不**在收尾时动 ``sys.path`` / ``sys.modules`` 里非本人新增的条目。

环境纪律：本文件自身不依赖任何环境变量；它拉起的子进程，环境一律从「剔除
``JTY_*`` / ``BISHENG_*``」的干净环境出发，再按场景显式给定。
"""

from __future__ import annotations

import importlib.util
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import types
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "member_backend_sim.py"
_MODULE_NAME = "jty_member_backend_sim_script"

#: 回归子进程的超时秒数（经验阈值；调参入口即本常量，回退路径为改回 180）。
#: 依据：2026-12-12 实测逆序同跑三个文件（各一条用例）约 15 秒。
CHILD_TIMEOUT_SECONDS = 180

#: 回归用例的外部开关取值：「未设」是普通情形；「=1」是第一轮被打回时外壳里的外部环境
_EXTERNAL_FLAGS: list[str | None] = [None, "1"]


def _flag_id(flag: str | None) -> str:
    return "外部开关未设" if flag is None else f"外部开关={flag}"


def _child_env() -> dict[str, str]:
    """子进程环境：剔除继承来的全部 ``JTY_*`` / ``BISHENG_*``。"""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("JTY_", "BISHENG_"))}
    env["PYTHONUTF8"] = "1"
    return env

#: 协议 12 个方法名（证据：jty-extensions/app/services/member_backend.py:487-548）
PROTOCOL_METHODS = frozenset({
    "list_members", "get_meta", "get_member", "username_exists",
    "count_active_admins", "is_system_admin", "create_member", "create_members",
    "update_member", "set_status", "reset_password", "revoke_sessions",
})


def _load() -> types.ModuleType:
    """以唯一模块名加载被测脚本（重复调用复用 ``sys.modules`` 中的同一对象）。"""
    cached = sys.modules.get(_MODULE_NAME)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(_MODULE_NAME, str(SCRIPT_PATH))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


class _Server:
    """测试装置：真实监听的模拟后端 + 便捷请求方法。"""

    def __init__(self, module: types.ModuleType, port: int = 0) -> None:
        self.module = module
        self.server = module.build_server(port)
        self.port = int(self.server.server_address[1])
        self.base = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> "_Server":
        self._thread.start()
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=10)

    def call(self, method: str, path: str, body: Any = None) -> tuple[int, Any]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        request = urllib.request.Request(
            self.base + path, data=data, method=method,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                raw = response.read()
                return response.status, json.loads(raw.decode("utf-8")) if raw else None
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            return exc.code, json.loads(raw.decode("utf-8")) if raw else None


@pytest.fixture
def sim() -> Any:
    """模块级夹具：加载脚本模块。"""
    return _load()


@pytest.fixture
def server(sim: Any) -> Any:
    """函数级夹具：每个用例一个真实监听的服务（临时端口），用例结束即关闭。"""
    handle = _Server(sim, port=0).start()
    try:
        yield handle
    finally:
        handle.stop()


def _password() -> str:
    """运行期生成一枚满足强度要求的合成口令（四类字符齐全；绝不内联字面量）。"""
    picked = [
        secrets.choice("abcdefghjkmnpqrstuvwxyz"),
        secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ"),
        secrets.choice("23456789"),
        secrets.choice("!@#%*+-=?"),
    ]
    picked += [secrets.choice("ABCDEFGHJKMNPQRSTUVWXYZ23456789") for _ in range(8)]
    secrets.SystemRandom().shuffle(picked)
    return "".join(picked)


def _new_member_payload(username: str) -> dict[str, Any]:
    return {
        "username": username,
        "display_name": "合成测试成员",
        "dept_id": 2,
        "role": "member",
        "email": None,
        "phone": None,
        "password": _password(),
    }


# ---------------------------------------------------------------------------
# 只绑回环
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("host", ["0.0.0.0", "192.0.2.10", "localhost"])
def test_server_refuses_non_loopback_bind(sim: Any, host: str) -> None:
    """``SimServer`` 只允许绑定 127.0.0.1；其它地址（含 localhost 这个主机名）一律拒绝。

    ``localhost`` 也被拒是刻意的：契约 K7 逐字为「监听 127.0.0.1」，不给名称解析留余地。
    """
    with pytest.raises(ValueError):
        sim.SimServer((host, 0), sim.build_backend())


def test_server_binds_loopback_only(server: _Server) -> None:
    """真实监听地址恰为 127.0.0.1。"""
    assert server.server.server_address[0] == "127.0.0.1"


def test_bind_host_constant_is_loopback(sim: Any) -> None:
    assert sim.BIND_HOST == "127.0.0.1"


# ---------------------------------------------------------------------------
# 协议齐全
# ---------------------------------------------------------------------------
def test_protocol_methods_are_all_served(server: _Server) -> None:
    """协议 12 个方法对应的 HTTP 接口全部可用（逐个真实调用）。"""
    status, _ = server.call("GET", "/healthz")
    assert status == 200
    status, meta = server.call("GET", "/meta")  # get_meta
    assert status == 200 and {"roles", "statuses", "departments"} <= set(meta)
    status, page = server.call("GET", "/members?page=1&page_size=2")  # list_members
    assert status == 200 and {"total", "page", "page_size", "items"} <= set(page)
    status, exists = server.call("GET", "/members/exists?username=synthetic_zhang")  # username_exists
    assert status == 200 and exists["exists"] is True
    status, count = server.call("GET", "/meta/count-active-admins")  # count_active_admins
    assert status == 200 and isinstance(count["count"], int)
    status, flag = server.call("GET", "/members/1/is-system-admin")  # is_system_admin
    assert status == 200 and flag["is_system_admin"] is True
    status, one = server.call("GET", "/members/3")  # get_member
    assert status == 200 and one["id"] == 3


def test_protocol_names_match_seam(sim: Any, server: _Server) -> None:
    """模拟后端支撑的操作与 seam 协议方法名一一对应（防止协议扩项后模拟后端漏实现）。"""
    from services.member_backend import MemberBackend

    protocol_names = frozenset(name for name in vars(MemberBackend) if not name.startswith("_"))
    assert protocol_names == PROTOCOL_METHODS
    # 每个协议方法都已被本文件的 HTTP 调用覆盖（见上方用例与下方写语义用例）
    covered = {
        "list_members": "/members", "get_meta": "/meta", "get_member": "/members/{id}",
        "username_exists": "/members/exists", "count_active_admins": "/meta/count-active-admins",
        "is_system_admin": "/members/{id}/is-system-admin", "create_member": "POST /members",
        "create_members": "POST /members/batch", "update_member": "PATCH /members/{id}",
        "set_status": "POST /members/{id}/status",
        "reset_password": "POST /members/{id}/reset-password",
        "revoke_sessions": "POST /members/{id}/revoke-sessions",
    }
    assert set(covered) == protocol_names


# ---------------------------------------------------------------------------
# 数据合成
# ---------------------------------------------------------------------------
def test_seed_data_is_synthetic(server: _Server) -> None:
    """种子成员全部为合成形态（用户名以 synthetic_ 开头；姓名以「合成」开头）。"""
    _, page = server.call("GET", "/members?page=1&page_size=100")
    assert page["total"] >= 1
    for item in page["items"]:
        assert item["username"].startswith("synthetic_")
        assert item["display_name"].startswith("合成")
        if item["email"]:
            assert item["email"].endswith("@synthetic.invalid")


# ---------------------------------------------------------------------------
# 读语义
# ---------------------------------------------------------------------------
def test_list_filters_and_pagination(server: _Server) -> None:
    _, full = server.call("GET", "/members?page=1&page_size=100")
    total = full["total"]
    _, first = server.call("GET", "/members?page=1&page_size=2")
    assert first["total"] == total and len(first["items"]) == 2 and first["page"] == 1
    _, second = server.call("GET", "/members?page=2&page_size=2")
    assert len(second["items"]) == 2 and second["page"] == 2
    assert {item["id"] for item in first["items"]}.isdisjoint(
        {item["id"] for item in second["items"]}
    )
    _, by_role = server.call("GET", "/members?role=admin")
    assert by_role["total"] >= 1 and all(item["role"] == "admin" for item in by_role["items"])
    _, by_keyword = server.call("GET", "/members?keyword=synthetic_li")
    assert by_keyword["total"] == 1 and by_keyword["items"][0]["username"] == "synthetic_li"
    _, by_dept = server.call("GET", "/members?dept_id=2")
    assert all(item["dept_id"] == 2 for item in by_dept["items"])


def test_list_none_filters_absent_means_no_filter(server: _Server) -> None:
    """不带过滤参数 = 不过滤（不得把「缺省」当成某个具体取值）。"""
    _, plain = server.call("GET", "/members?page=1&page_size=100")
    _, blank = server.call("GET", "/members?keyword=&role=&status=&dept_id=&page=1&page_size=100")
    assert plain["total"] == blank["total"]


def test_get_missing_member_is_404(server: _Server) -> None:
    status, body = server.call("GET", "/members/999999")
    assert status == 404 and body["detail"].startswith("NOT_FOUND:")


def test_username_exists_is_case_insensitive(server: _Server) -> None:
    _, hit = server.call("GET", "/members/exists?username=SYNTHETIC_ZHANG")
    _, miss = server.call("GET", "/members/exists?username=nobody_here_123")
    assert hit["exists"] is True and miss["exists"] is False


def test_member_record_shape(server: _Server) -> None:
    """成员 JSON 的键集合与 seam 的 ``MemberRecord`` 字段一一对应。"""
    from dataclasses import fields

    from services.member_backend import MemberRecord

    _, one = server.call("GET", "/members/3")
    assert set(one) == {item.name for item in fields(MemberRecord)}


# ---------------------------------------------------------------------------
# 写语义
# ---------------------------------------------------------------------------
def test_create_update_status_reset_revoke(server: _Server) -> None:
    status, created = server.call("POST", "/members", _new_member_payload("t_create_one"))
    assert status == 201 and created["username"] == "t_create_one" and created["status"] == "active"
    member_id = created["id"]

    status, updated = server.call("PATCH", f"/members/{member_id}", {"display_name": "合成改名"})
    assert status == 200 and updated["display_name"] == "合成改名"

    status, disabled = server.call("POST", f"/members/{member_id}/status", {"status": "disabled"})
    assert status == 200 and disabled["status"] == "disabled"
    status, enabled = server.call("POST", f"/members/{member_id}/status", {"status": "active"})
    assert status == 200 and enabled["status"] == "active"

    password = _password()
    status, reset = server.call("POST", f"/members/{member_id}/reset-password", {"new_password": password})
    assert status == 200 and reset["id"] == member_id

    status, revoked = server.call("POST", f"/members/{member_id}/revoke-sessions", {})
    assert status == 200 and member_id in server.server.backend.revoked_session_member_ids
    assert server.server.backend.plaintext_passwords_in_memory([password]) == []


def test_create_duplicate_username_is_409(server: _Server) -> None:
    server.call("POST", "/members", _new_member_payload("t_dup"))
    status, body = server.call("POST", "/members", _new_member_payload("T_DUP"))
    assert status == 409 and body["detail"].startswith("CONFLICT:")


def test_batch_create_is_atomic(server: _Server) -> None:
    """批量创建原子：批次内任一行失败则整批不写入。"""
    first = _new_member_payload("t_batch_ok")
    second = _new_member_payload("synthetic_zhang")  # 种子已有 -> 冲突
    status, body = server.call("POST", "/members/batch", {
        "members": [
            {key: value for key, value in first.items() if key != "password"},
            {key: value for key, value in second.items() if key != "password"},
        ],
        "passwords": [first["password"], second["password"]],
    })
    assert status == 409 and body["detail"].startswith("CONFLICT:")
    _, check = server.call("GET", "/members/exists?username=t_batch_ok")
    assert check["exists"] is False, "整批失败时不得留下任何成员"


def test_batch_create_success(server: _Server) -> None:
    members = [_new_member_payload("t_b1"), _new_member_payload("t_b2")]
    status, created = server.call("POST", "/members/batch", {
        "members": [{k: v for k, v in item.items() if k != "password"} for item in members],
        "passwords": [item["password"] for item in members],
    })
    assert status == 201 and [item["username"] for item in created] == ["t_b1", "t_b2"]


# ---------------------------------------------------------------------------
# 错误报文形态
# ---------------------------------------------------------------------------
def test_bad_call_is_not_disguised_as_rejected(server: _Server) -> None:
    """调用不合约（如把 None 序列化成字面量 "None"）必须回 ``BAD_CALL``，不得回 ``REJECTED``。

    回 ``REJECTED`` 会被 seam 映射成 409「业务被拒」，掩盖调用方的传参错误。
    """
    status, body = server.call("GET", "/members?dept_id=None")
    assert status == 422
    assert body["detail"].startswith("BAD_CALL:")
    status, body = server.call("GET", "/members?page_size=0")
    assert status == 422 and body["detail"].startswith("BAD_CALL:")


def test_error_detail_is_category_colon_message(server: _Server) -> None:
    status, body = server.call("GET", "/members/999999")
    assert status == 404
    category, _, message = body["detail"].partition(": ")
    assert category in {"CONFLICT", "NOT_FOUND", "REJECTED", "BAD_CALL", "UNAVAILABLE"}
    assert message


def test_unknown_path_is_404_json(server: _Server) -> None:
    status, body = server.call("GET", "/no/such/path")
    assert status == 404 and body["detail"].startswith("NOT_FOUND:")


def test_unsupported_method_returns_json_not_html(server: _Server) -> None:
    """未知 HTTP 方法不得回框架默认的 HTML 错误页（响应须为可解析的 JSON）。"""
    status, body = server.call("DELETE", "/members/3")
    assert status in (405, 501)
    assert isinstance(body, dict) and "detail" in body


def test_malformed_body_is_json_error(server: _Server) -> None:
    request = urllib.request.Request(
        server.base + "/members", data=b"not-json", method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            status, raw = response.status, response.read()
    except urllib.error.HTTPError as exc:
        status, raw = exc.code, exc.read()
    assert status == 400
    assert json.loads(raw.decode("utf-8"))["detail"].startswith("REJECTED:")


def test_create_without_password_is_rejected(server: _Server) -> None:
    payload = _new_member_payload("t_no_password")
    payload.pop("password")
    status, body = server.call("POST", "/members", payload)
    assert status == 422 and body["detail"].startswith("REJECTED:")


# ---------------------------------------------------------------------------
# 命令行入口
# ---------------------------------------------------------------------------
def test_main_reports_port_in_use(sim: Any, server: _Server, capsys: pytest.CaptureFixture[str]) -> None:
    """端口被占时 ``main`` 返回非 0 并说明原因（不抛未处理异常，也不进入常驻服务）。

    ``main`` 在端口可用时会进入 ``serve_forever`` 永久阻塞，故放在线程里限时等待：
    若「端口被占」未被如实暴露（例如开启地址复用导致绑定成功），本用例以**失败**收场，
    而不是把整个测试进程挂死。
    """
    outcome: dict[str, Any] = {}

    def runner() -> None:
        outcome["code"] = sim.main(["--port", str(server.port)])

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join(timeout=15)
    assert not thread.is_alive(), "main 未在限时内返回：疑似在已占端口上绑定成功并进入常驻服务"
    assert outcome["code"] == 1
    assert "无法在" in capsys.readouterr().err


def test_load_is_cached(sim: Any) -> None:
    """重复加载得到同一模块对象（不重复执行模块体）。"""
    assert _load() is sim


# ---------------------------------------------------------------------------
# 回归（F1-③）：三个测试文件逆序运行也通过
# ---------------------------------------------------------------------------
#: 分支 C 的三个测试文件，按与派单清单**相反**的先后给出
_THREE_FILES_REVERSED = (
    "tests/test_run_local_smoke.py",
    "tests/test_member_backend_sim.py",
    "tests/test_ext_api_smoke.py",
)
#: 每个文件里各挑一条不依赖别的测试文件的自足用例（与上面三个文件一一对应）
_ONE_CASE_PER_FILE = (
    "test_guard_functions_directly",              # 一键启动 / 守卫脚本：判定函数直调
    "test_server_binds_loopback_only",            # 本文件：真实监听
    "test_run_passes_every_check_on_live_stack",  # 冒烟：加载模块 → 工厂 → 真实服务 → 整轮冒烟
)


def _run_pytest_child(
    args: list[str], *, external_flag: str | None, verbose: bool = False
) -> subprocess.CompletedProcess[bytes]:
    """在**全新解释器**里跑 pytest；环境为干净环境 + 可选的外部开关。"""
    env = _child_env()
    if external_flag is not None:
        env["JTY_LOCAL_SIM"] = external_flag
    return subprocess.run(  # noqa: S603 - 参数列表形态，无 shell
        [sys.executable, "-m", "pytest", *args, "-v" if verbose else "-q", "-p", "no:cacheprovider"],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=CHILD_TIMEOUT_SECONDS,
    )


@pytest.mark.parametrize("external_flag", _EXTERNAL_FLAGS, ids=_flag_id)
def test_this_file_alone_passes_in_a_fresh_process(external_flag: str | None) -> None:
    """回归：本文件**单独运行**时通过（「三个文件逐个逆序单独运行」的读法里本文件排最前）。

    只挑两条走真实监听的自足用例；它们不是本用例，故不会递归。
    """
    completed = _run_pytest_child(
        ["tests/test_member_backend_sim.py", "-k", "test_protocol_methods_are_all_served or test_create_update_status_reset_revoke"],
        external_flag=external_flag,
    )
    output = completed.stdout.decode("utf-8", "replace")
    assert completed.returncode == 0, output
    assert "2 passed" in output, output


@pytest.mark.parametrize("external_flag", _EXTERNAL_FLAGS, ids=_flag_id)
def test_three_files_pass_in_reverse_order_in_a_fresh_process(external_flag: str | None) -> None:
    """回归（F1-③）：分支 C 的三个测试文件**逆序**放在同一个全新解释器里运行也通过。

    第一轮的缺陷是「模块一被加载就按环境变量构造应用」，成败取决于谁先加载了什么；
    这里的加载先后与全量测试的字母序正好相反，并断言 pytest 确实按给出的先后执行。
    """
    completed = _run_pytest_child(
        [*_THREE_FILES_REVERSED, "-k", " or ".join(_ONE_CASE_PER_FILE)],
        external_flag=external_flag,
        verbose=True,
    )
    output = completed.stdout.decode("utf-8", "replace")
    assert completed.returncode == 0, output
    assert "3 passed" in output, output
    positions = [output.find(f"{path}::{case}") for path, case in zip(_THREE_FILES_REVERSED, _ONE_CASE_PER_FILE)]
    assert all(position >= 0 for position in positions), output
    assert positions == sorted(positions), "pytest 未按给出的逆序执行"
