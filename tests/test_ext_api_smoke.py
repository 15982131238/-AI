# -*- coding: utf-8 -*-
"""tests/test_ext_api_smoke.py —— 接口冒烟与模拟启动入口用例（批次 20261210-2100-deploy-smoke · 分支 C）。

被测：

- ``scripts/smoke_ext_api.py``（唯一模块名加载）；
- ``jty-extensions/app/local_sim.py``（唯一模块名加载）；
- ``scripts/member_backend_sim.py``（唯一模块名加载，作为模拟账号后端）。

覆盖：

- **冒烟全链路**：在本进程内真实拉起「模拟账号后端（临时端口）+ 扩展服务（模拟模式，
  uvicorn 线程、临时端口）」，运行 ``run()``，断言**零失败**且检查项数量不少于下限
  （防止检查组被悄悄删掉后「全通过」）；
- **连不上必须失败**：对无人监听的地址，``main()`` 返回 2（不空转通过）；
- **密钥缺失 / 长度非法**：``main()`` 返回 2，且报错不回显密钥；
- **可重复跑**：同一对服务上连续运行两次冒烟，均零失败；
- **模拟入口加载无副作用**：无论以包内模块还是按文件路径单独加载、无论环境里有没有
  ``JTY_LOCAL_SIM`` 与模型变量，加载都成功、不构造应用、不读环境、不起线程、不导入 ``main``；
- **模拟入口开关**：``build_sim_app`` 的开关取自**显式传入的 ``environ``**，不恰为 ``1``
  即拒绝（不依赖进程环境）；为 ``1`` 时三个注入点齐全、且**未**注入身份复核 seam；
- **不设开关拒绝启动**：``uvicorn app.local_sim:app`` 在开关未设时非 0 退出、给出中文
  说明、**端口从未被监听**；开关为 ``1`` 时正常服务并通过整轮冒烟；
- **回环地址校验**：模拟账号后端地址只接受回环形态；
- **协议签名逐字一致**：``HttpMemberBackend`` 的 12 个方法签名与 seam 协议一致；
- **成员列表脱敏**：经模拟链路取回的成员在列表接口只出脱敏手机号；
- **对端畸形响应**：传输层异常（响应长度不符、状态行非法）与无法解析的响应体一律记为
  「检查失败」并说明是哪一项、什么原因，退出码非 0，不输出未处理的回溯；
- **收集顺序无关（回归）**：以独立子进程在「外部开关未设 / 为 1」两种环境下单独运行本文件；
- **运行栈的关闭有上界、不静默**（回归，第三轮）：uvicorn 自身等待「连接关闭 / 后台任务结束 / 监听器
  关闭」的时间有上限；关闭不干净——事件循环报过回调异常、等满了上限、用到了强制退出、线程被遗留——
  一律让用例明确失败并附定位信息，不静默放过，也不遗留线程；
- **关闭上限必然命中**（回归，第四轮）：「关闭时有请求在途」由测试专用挂起中间件构造——请求永不
  完成、与客户端是否断开无关（第三轮「发半截请求体后断开」的构造依赖服务端对断开的判定，全量
  语境下曾以 1/7 概率提前走完）；用例先确认请求确实被拦截，再关闭服务，消除时序竞态；
- **就绪探测读干净响应体**（回归，第三轮）：不读响应体就关闭连接，会让服务端在发出最后一段响应的
  同一瞬间收到复位；实测正是它让 Windows 事件循环的连接关闭回调抛错，服务因此关不掉（见 ``_wait_up``）。

数据与安全纪律：

- 验签密钥与模型代理密钥一律**运行期** ``secrets`` 生成，只写本进程环境，用后由
  ``monkeypatch`` 还原；源码中不出现任何密钥字面量，因此**无需**夹具文件；
- 模型上游用 RFC 2606 保留域占位，不触网；本文件**不**请求模型代理端点（红线 8）。

环境纪律（结果不得依赖外部环境变量与收集顺序）：

- 工厂所需的开关与模拟账号后端地址作为**显式参数**传入，不经过 ``os.environ``；
- ``main.create_app()`` 与 ``core/auth.py`` 只能读进程环境的那几项，由用例自己经
  ``monkeypatch`` 设置 / 清除，用例结束自动还原；
- 本文件拉起的一切子进程，其环境都从「剔除 ``JTY_*`` / ``BISHENG_*``」的干净环境出发，
  再按场景显式给定——外壳里导出了什么，都不影响结果。

导入纪律：被测模块以 ``spec_from_file_location`` + 唯一模块名加载，不向 pytest 进程注入
``main`` / ``local_sim`` / ``app`` 等通用顶层名，也**不**改动 ``secrets`` 等标准库模块；
按文件路径重新加载的模块与它带出的条目，用后只移除**本次加载自己新增的**那些。
"""

from __future__ import annotations

import ast
import asyncio
import contextlib
import importlib.util
import inspect
import os
import re
import secrets
import socket
import subprocess
import sys
import threading
import time
import traceback
import types
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_DIR = (REPO_ROOT / "jty-extensions" / "app").resolve()
EXT_DIR = REPO_ROOT / "jty-extensions"
SCRIPTS_DIR = REPO_ROOT / "scripts"
LOCAL_SIM_PATH = APP_DIR / "local_sim.py"

_SMOKE_MODULE_NAME = "jty_ext_api_smoke_script"
_SIM_MODULE_NAME = "jty_local_sim_module"
_BACKEND_MODULE_NAME = "jty_member_backend_sim_script_shared"

#: 子进程超时秒数（经验阈值；调参入口即本常量，回退路径为改回 180）。
#: 依据：2026-12-12 实测子进程里跑一条冒烟全链路用例约 13 秒，纯加载类用例约 3 秒。
CHILD_TIMEOUT_SECONDS = 180.0

#: 冒烟检查项数量下限（经验阈值；调参入口即本常量，回退路径为改回 45）。
#: 取值依据：2026-12-11 实测 ``run()`` 共产出 52 项（见 _branch_products/step_s5_e2e_run2.log）。
MIN_CHECK_COUNT = 45

#: 协议 12 个方法名（证据：jty-extensions/app/services/member_backend.py:487-548）
PROTOCOL_METHODS = (
    "list_members", "get_meta", "get_member", "username_exists",
    "count_active_admins", "is_system_admin", "create_member", "create_members",
    "update_member", "set_status", "reset_password", "revoke_sessions",
)

#: 模拟模式所需的环境变量名（均为「名字字符串」，非任何密钥本体）
ENV_NAMES = (
    "JTY_LOCAL_SIM",
    "JTY_LOCAL_MEMBER_BACKEND_URL",
    "JTY_MODEL_UPSTREAM_BASE_URL",
    "JTY_MODEL_API_KEY",
    "JTY_MODEL_UPSTREAM_PROFILE",
    "BISHENG_JWT_SECRET",
)


def _load_script(name: str, path: Path) -> types.ModuleType:
    """以唯一模块名加载被测模块（重复调用复用 ``sys.modules`` 中的同一对象）。"""
    cached = sys.modules.get(name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _free_port() -> int:
    """取一个当前空闲的回环端口。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def _wait_up(url: str, timeout: float = 40.0) -> bool:
    """轮询健康探针直到 200；超时返回 False。

    **读完响应体再关闭连接。** ``urllib`` 每次请求都带 ``Connection: close``，服务端把响应写完就关闭
    连接，而响应头与响应体是先后两次写入。客户端只看状态码、不读响应体就关闭，会赶在服务端发出
    最后一段响应的同一瞬间关套接字，服务端在关闭回调里遇到对端的复位（Windows 上即
    ``ConnectionResetError [WinError 10054]``），回调的后半段——包括监听器引用计数的归还——被跳过，
    之后服务就关不掉（成因与证据见 ``_ExtStack`` 的说明）。
    """
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=1.0) as response:
                if response.status == 200:
                    response.read()
                    return True
        except (urllib.error.URLError, OSError):
            time.sleep(0.2)
    return False


# ---------------------------------------------------------------------------
# 模块夹具
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def smoke() -> types.ModuleType:
    return _load_script(_SMOKE_MODULE_NAME, SCRIPTS_DIR / "smoke_ext_api.py")


@pytest.fixture(scope="module")
def sim_backend() -> types.ModuleType:
    return _load_script(_BACKEND_MODULE_NAME, SCRIPTS_DIR / "member_backend_sim.py")


@pytest.fixture(scope="module")
def local_sim() -> types.ModuleType:
    return _load_script(_SIM_MODULE_NAME, APP_DIR / "local_sim.py")


def _sim_environ(member_port: int) -> dict[str, str]:
    """工厂所需的开关与模拟账号后端地址——作为**显式参数**传给工厂，不经过进程环境。"""
    return {
        "JTY_LOCAL_SIM": "1",
        "JTY_LOCAL_MEMBER_BACKEND_URL": f"http://127.0.0.1:{member_port}",
    }


def _set_process_env(monkeypatch: pytest.MonkeyPatch, jwt_secret: str) -> None:
    """给出只能从进程环境读取的那几项（``main.create_app()`` 与 ``core/auth.py`` 直读）。

    全部经 ``monkeypatch`` 设置 / 清除，用例结束自动还原；密钥一律运行期生成。
    两个可选项若从外部环境漏进来会改变服务行为，一并显式清掉。
    """
    monkeypatch.setenv("JTY_MODEL_UPSTREAM_BASE_URL", "https://example.invalid/v1")
    monkeypatch.setenv("JTY_MODEL_API_KEY", secrets.token_hex(24))
    monkeypatch.setenv("JTY_MODEL_UPSTREAM_PROFILE", "responses")
    monkeypatch.setenv("BISHENG_JWT_SECRET", jwt_secret)
    monkeypatch.delenv("JTY_MODEL_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("BISHENG_JWT_ALG", raising=False)


def _clear_sim_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """清掉进程环境里全部与模拟入口相关的变量（含可选项），得到「什么都没设」的起点。"""
    for name in (*ENV_NAMES, "JTY_MODEL_TIMEOUT_SECONDS", "BISHENG_JWT_ALG"):
        monkeypatch.delenv(name, raising=False)


def _child_env() -> dict[str, str]:
    """子进程环境：剔除继承来的全部 ``JTY_*`` / ``BISHENG_*``，使子进程结果与外壳环境无关。"""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("JTY_", "BISHENG_"))}
    env["PYTHONUTF8"] = "1"
    return env


#: ``uvicorn.Server`` 的测试用子类（首次用到时才构造，之后复用同一个类）
_OBSERVED_SERVER: dict[str, type] = {}


def _observed_server_class() -> type:
    """``uvicorn.Server`` 的测试用子类（沿用本文件的纪律：用到时才导入 uvicorn）。

    在 uvicorn 的两个公开方法上各加一处观测，不碰它的私有接口：

    - ``startup()``：监听建立之后、任何连接被处理之前，给事件循环换上自定义异常处理器——把
      「回调里抛出的异常」记成可断言的事实，而不是只写进日志就过去；
    - ``shutdown()``：记下 uvicorn 自己的关闭流程用了多久。
    """
    cached = _OBSERVED_SERVER.get("class")
    if cached is not None:
        return cached
    import uvicorn

    class _ObservedServer(uvicorn.Server):

        def __init__(self, config: Any) -> None:
            super().__init__(config)
            #: 事件循环报告过的回调异常（消息 + 回溯）。服务线程追加，主线程在服务停止后读取
            self.loop_errors: list[str] = []
            #: uvicorn ``shutdown()`` 的用时秒数；没走到、或没走完时为 ``None``
            self.shutdown_seconds: float | None = None

        async def startup(self, sockets: Any = None) -> None:
            await super().startup(sockets=sockets)
            asyncio.get_running_loop().set_exception_handler(self._record_loop_error)

        async def shutdown(self, sockets: Any = None) -> None:
            started = time.monotonic()
            try:
                await super().shutdown(sockets=sockets)
            finally:
                self.shutdown_seconds = time.monotonic() - started

        def _record_loop_error(self, loop: Any, context: dict[str, Any]) -> None:
            error = context.get("exception")
            detail = "".join(traceback.format_exception(type(error), error, error.__traceback__)) if error else ""
            self.loop_errors.append(f"{context.get('message')}\n{detail}")

    _OBSERVED_SERVER["class"] = _ObservedServer
    return _ObservedServer


class _ExtStack:
    """扩展服务（模拟模式）的真实运行栈：uvicorn 在本进程的子线程里监听。

    关闭流程为什么这样写（第三轮查明的成因，证据见 ``_branch_products/attempt-3_diary.md`` §2~§3）：
    第二轮验收里全量测试时过时不过，报的是「扩展服务线程在优雅关闭与强制退出之后仍未退出」。真正出事
    的时刻在**关闭服务之前**——就绪探测不读响应体就关闭连接（见 ``_wait_up``），服务端这条连接的关闭
    回调 ``_call_connection_lost`` 在 ``sock.shutdown()`` 处抛 ``ConnectionResetError``，``finally`` 的
    后半段被跳过（CPython 3.12 ``asyncio/proactor_events.py:165-172``），其中就有监听器引用计数的归还
    ``server._detach()``。于是 uvicorn 关闭时的 ``await server.wait_closed()``（``uvicorn/server.py:319``）
    永远等不到，而这一句既不受 ``force_exit`` 约束，在 ``timeout_graceful_shutdown`` 未设时也没有上界。

    所以本类做三件事：探测读干净响应体（消除成因）；给 uvicorn 自己的等待设上限（保证有界）；
    关闭不干净时明确失败并附定位信息（不掩盖）。
    """

    #: 请求退出之后等服务线程自行结束的秒数，以及请求强制退出之后再等的秒数
    #: （经验阈值；调参入口即这两个常量，回退路径为改回 15 / 10）
    GRACEFUL_SECONDS = 15.0
    FORCED_SECONDS = 10.0
    #: 交给 uvicorn 的 ``timeout_graceful_shutdown``：uvicorn 等待「连接关闭 / 后台任务结束 / 监听器关闭」
    #: 最多这么多秒，到点就取消剩余任务、继续走应用的关闭流程。不设时这个等待没有上界。
    #: 经验阈值：正常关闭实测 0.13~0.23 秒（``_branch_products/gate3/diag_health_unread_300.log`` 的
    #: ``graceful_seconds_min`` / ``max``），取 5 秒留足余量。调参入口即本常量，回退路径为改回 5.0。
    #: **只作用于本测试夹具，不改产品行为。**
    GRACEFUL_LIMIT_SECONDS = 5.0
    #: 最后手段（关监听器、取消服务任务）之后再等多少秒（经验阈值；回退路径为改回 5.0）
    RESIDUAL_SECONDS = 5.0

    def __init__(self, app: Any, port: int) -> None:
        import uvicorn

        self.port = port
        self.config = uvicorn.Config(
            app,
            host="127.0.0.1",
            port=port,
            log_level="warning",
            lifespan="on",
            timeout_graceful_shutdown=self.GRACEFUL_LIMIT_SECONDS,
        )
        self.server = _observed_server_class()(self.config)
        # ``Server.run()`` 自行建立并关闭事件循环；不调用 uvicorn 的私有 / 已移除接口
        self._thread = threading.Thread(target=self.server.run, daemon=True)
        self._stopped = False

    def start(self) -> "_ExtStack":
        self._thread.start()
        assert _wait_up(f"http://127.0.0.1:{self.port}/healthz"), "扩展服务（模拟模式）未在限时内就绪"
        return self

    def _stack_text(self) -> str:
        """服务线程当前的调用栈（仅用于失败时给出诊断信息）。"""
        frame = sys._current_frames().get(self._thread.ident)
        if frame is None:
            return "（取不到线程调用栈）"
        return "".join(traceback.format_stack(frame)[-12:])

    def stop(self) -> None:
        """关闭服务；返回时服务线程必定已经结束，否则抛出带定位信息的断言失败。

        关闭分三级，每一级都有上界，最坏情况 ``GRACEFUL_SECONDS + FORCED_SECONDS + RESIDUAL_SECONDS``：

        1. 请求退出（``should_exit``），等服务线程自行结束。uvicorn 自己等待「连接 / 后台任务 / 监听器
           关闭」的时间另有上限（``GRACEFUL_LIMIT_SECONDS``），到点就取消剩余任务、继续走应用的关闭
           流程——不设的话这个等待没有上界；
        2. 仍在运行则请求强制退出（``force_exit``，uvicorn 的「不再等」开关），再等一段；
        3. 仍然在运行则关监听器、取消该事件循环上的全部任务（只用 asyncio / uvicorn 的公开接口），
           再等一小段。

        **关闭不干净同样算失败**，不因为线程最终退出了就放过：服务运行期间事件循环报过回调异常、
        优雅关闭等满了上限、用到了强制退出、线程被遗留——任何一条成立都抛 ``AssertionError``，把已知的
        事实（回调异常的回溯、各段用时、线程调用栈）写进失败信息。

        强制退出与最后手段只是测试夹具的收尾兜底，不代表产品行为——一键启动脚本关闭服务用的是终止
        子进程。本方法可重复调用：已经停过的运行栈再调用直接返回。
        """
        if self._stopped:
            return
        self._stopped = True
        self.server.should_exit = True
        self._thread.join(timeout=self.GRACEFUL_SECONDS)
        forced = self._thread.is_alive()
        if forced:
            self.server.force_exit = True
            self._thread.join(timeout=self.FORCED_SECONDS)
        abandoned = self._thread.is_alive()
        if abandoned:
            self._abandon()
            self._thread.join(timeout=self.RESIDUAL_SECONDS)
        problems = self._shutdown_problems(forced=forced, abandoned=abandoned)
        if problems:
            raise AssertionError("扩展服务（模拟模式）没有正常关闭：\n" + "\n".join(problems))

    def _shutdown_problems(self, *, forced: bool, abandoned: bool) -> list[str]:
        """把「关闭不干净」的每一条事实写成一段说明；正常关闭时为空列表。"""
        server = self.server
        seconds = server.shutdown_seconds
        taken = "没有走完" if seconds is None else f"用时 {seconds:.1f} 秒"
        problems: list[str] = []
        if server.loop_errors:
            problems.append(
                f"服务运行期间，事件循环报告了 {len(server.loop_errors)} 处回调异常"
                "（服务端有未被处理的错误；第一处的回溯如下）\n" + server.loop_errors[0].rstrip()
            )
        if seconds is not None and seconds >= self.GRACEFUL_LIMIT_SECONDS:
            problems.append(
                f"优雅关闭等满了 uvicorn 自己的上限 {self.GRACEFUL_LIMIT_SECONDS:g} 秒（uvicorn 的关闭流程{taken}）："
                "关闭时有连接或后台任务一直没结束，uvicorn 是超时后才放弃等待的，不是正常关闭"
            )
        if forced:
            problems.append(
                f"服务线程在 {self.GRACEFUL_SECONDS:g} 秒内没有自行退出，已请求强制退出（uvicorn 的关闭流程{taken}）"
            )
        if self._thread.is_alive():
            problems.append(
                "最后手段（关闭监听器并取消服务任务）之后服务线程仍然存活——线程被遗留；该线程调用栈：\n"
                + self._stack_text()
            )
        elif abandoned:
            problems.append(
                "服务线程在请求退出与强制退出之后都没有自行结束，是靠最后手段（关闭监听器并取消服务任务）"
                "才结束的——关闭流程本身有问题"
            )
        return problems

    def _abandon(self) -> None:
        """最后手段：关监听器、取消该事件循环上的全部任务（只用 asyncio / uvicorn 的公开接口）。"""
        listeners = list(self.server.servers)
        if not listeners:
            return
        loop = listeners[0].get_loop()

        def _teardown() -> None:
            for listener in listeners:
                listener.close()
            for task in asyncio.all_tasks():
                task.cancel()

        try:
            loop.call_soon_threadsafe(_teardown)
        except RuntimeError:
            pass  # 事件循环已经关闭


class _MemberStack:
    """模拟账号后端的真实运行栈（临时端口）。"""

    def __init__(self, module: types.ModuleType) -> None:
        self.server = module.build_server(0)
        self.port = int(self.server.server_address[1])
        self._thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def start(self) -> "_MemberStack":
        self._thread.start()
        assert _wait_up(f"http://127.0.0.1:{self.port}/healthz"), "模拟账号后端未在限时内就绪"
        return self

    def stop(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self._thread.join(timeout=15)
        assert not self._thread.is_alive(), "模拟账号后端线程未在限时内退出"


#: 测试专用挂起路径：``live_stack`` 夹具注入的挂起中间件只拦截这一条路径，其余请求原样透传。
#: 与 ``jty-extensions`` 的任何真实路由（``/healthz``、``/v1/…``）都不重合，冒烟脚本也不会请求它。
_HANG_PATH = "/__test__/never-completes"


class _PendingRequestMiddleware:
    """测试专用 ASGI 中间件：``_HANG_PATH`` 上的请求**永不完成**（第四轮的确定性构造）。

    为什么用它替代第三轮「发半截请求体后断开」的构造（后者在全量语境下以 1/7 概率失效，
    证据见 ``_branch_products/verify-3b_report.md`` §0）：半截请求依赖服务端「请求体没发完 →
    继续等对端」，而少数时序下服务端把连接判为已断开（``ClientDisconnect``），应用回 500、
    连接关闭，关闭流程在优雅上限内干净走完，「等满上限」的场景就不成立了。本中间件的协程
    只做 ``await asyncio.Event().wait()``——不读请求体、不写响应，与客户端是否断开**无关**：

    - uvicorn 关闭时对在途连接调 ``connection.shutdown()``：响应未开始，只把 ``keep_alive`` 置为
      False、**不关连接**（uvicorn 0.48.0 ``protocols/http/httptools_impl.py:348-355``；h11 实现在
      ``h11_impl.py:340-348`` 与其同构——本机 ``http="auto"`` 实测走 httptools，见
      ``sandbox4/on_off_run2.log`` 的回溯帧），连接因此一直占据 ``server_state.connections``；
    - 挂起协程对应的任务一直占据 ``server_state.tasks``（``httptools_impl.py:309-310``）；
    - uvicorn 用 ``asyncio.wait_for(..., timeout=timeout_graceful_shutdown)`` 包住整个等待流程
      （``server.py:278-283``），5 秒优雅上限**必然**到点；到点后取消全部任务、继续走完关闭流程；
    - 任务被取消时 ``run_asgi`` 经 ``except BaseException`` 收尾（``httptools_impl.py:419-429``）：
      响应未开始，发出 500 响应后关闭连接，不产生事件循环回调异常。

    ``hang_requests`` 记录被拦截的请求数：用例先等它变为 1 再关闭服务，把「请求确实已被处理并
    挂住」变成 ``stop()`` 的前置条件，消除「关闭抢在请求处理之前」的时序竞态（否则 ``cycle``
    尚未建立，uvicorn 会把这条连接当空闲连接直接关掉）。

    被测 app 的属性（如 ``.state``）经 ``__getattr__`` 透传：``live_stack`` 的 ``app`` 键语义
    不变，访问 ``.state`` 等与未包装时一致。``__call__`` 与 FastAPI 实例一样需要三个位置参数，
    uvicorn 加载配置时的「无参调用探测工厂」（``config.py:483-491``）同样以 ``TypeError`` 收场、
    照常按应用对象使用。
    """

    def __init__(self, inner: Any, hang_path: str) -> None:
        self._inner = inner
        self._hang_path = hang_path
        #: 已被本中间件拦截（挂住、永不完成）的请求数
        self.hang_requests = 0

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        if scope.get("type") == "http" and scope.get("path") == self._hang_path:
            self.hang_requests += 1
            await asyncio.Event().wait()  # 永不完成；由 uvicorn 的优雅关闭上限取消本任务
            return
        await self._inner(scope, receive, send)

    def __getattr__(self, name: str) -> Any:
        # 只在常规属性查找失败时才会被调用；inner 取用 object.__getattribute__ 以防递归。
        inner = object.__getattribute__(self, "_inner")
        return getattr(inner, name)


@pytest.fixture
def live_stack(
    smoke: types.ModuleType,
    sim_backend: types.ModuleType,
    local_sim: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[dict[str, Any]]:
    """真实运行栈：模拟账号后端 + 扩展服务（模拟模式）。每个用例独立一套。

    开关与模拟账号后端地址作为显式参数传给工厂；模型变量与验签密钥经 ``monkeypatch``
    注入进程环境，用例结束自动还原——**不读、也不改外部环境里的 ``JTY_LOCAL_SIM``**。
    线程与服务在收尾时关闭；两个栈的关闭用嵌套 ``try/finally``：其中一个关闭失败时，
    另一个仍会被关闭。``stop()`` 可重复调用，所以验证「关闭不干净必须报错」的用例可以自己先调它。

    第四轮增补：被测 app 外层包一层 ``_PendingRequestMiddleware``——只拦 ``_HANG_PATH`` 这一条
    测试专用路径（供「关闭上限必然命中」的回归用例使用），其余请求原样透传，冒烟与其它用例
    不受影响。``app`` 键仍是「被测 app」，属性经 ``__getattr__`` 透传，``.state`` 等访问与
    未包装时一致。
    """
    member = _MemberStack(sim_backend).start()
    try:
        jwt_secret = secrets.token_hex(32)
        _set_process_env(monkeypatch, jwt_secret)
        app = _PendingRequestMiddleware(
            local_sim.build_sim_app(_sim_environ(member.port)), _HANG_PATH
        )
        ext = _ExtStack(app, _free_port()).start()
    except BaseException:
        member.stop()
        raise
    try:
        yield {
            "base": f"http://127.0.0.1:{ext.port}",
            "secret": jwt_secret,
            "app": app,
            "member_port": member.port,
            "ext": ext,
        }
    finally:
        try:
            ext.stop()
        finally:
            member.stop()


# ---------------------------------------------------------------------------
# 冒烟全链路（真实进程内服务）
# ---------------------------------------------------------------------------
def test_run_passes_every_check_on_live_stack(smoke: types.ModuleType, live_stack: dict[str, Any]) -> None:
    """对真实运行的模拟环境执行冒烟：零失败，且检查项不少于下限。"""
    report = smoke.run(live_stack["base"], live_stack["secret"])
    assert [item.name for item in report.failed] == []
    assert len(report.checks) >= MIN_CHECK_COUNT


def test_run_checks_cover_required_groups(smoke: types.ModuleType, live_stack: dict[str, Any]) -> None:
    """检查项覆盖派单要求的每一类（防止某一类被悄悄删掉后仍然「全通过」）。"""
    names = [item.name for item in smoke.run(live_stack["base"], live_stack["secret"]).checks]
    required_fragments = (
        "健康检查",            # 健康检查
        "未登录",              # 未登录 → 401
        "普通员工",            # 普通员工 → 403
        "伪造签名",            # 非法令牌 → 401
        "成员列表",            # 管理员访问成员列表
        "成员元数据",          # 管理员访问元数据
        "合法语句通过",        # 问数合法语句
        "违规语句拦截",        # 问数违规语句
        "成员新建", "成员修改", "成员停用", "成员启用",  # 成员写操作
        "重置密码", "导入预检", "导入确认",
    )
    missing = [fragment for fragment in required_fragments if not any(fragment in name for name in names)]
    assert missing == [], f"冒烟缺少这些类别的检查项：{missing}"


def test_run_is_repeatable_on_same_stack(smoke: types.ModuleType, live_stack: dict[str, Any]) -> None:
    """同一对服务上连续运行两次冒烟，均零失败（写操作目标每次唯一）。"""
    for _ in range(2):
        report = smoke.run(live_stack["base"], live_stack["secret"])
        assert report.failed == []


def test_failed_check_makes_exit_code_nonzero(smoke: types.ModuleType, live_stack: dict[str, Any]) -> None:
    """任一检查项失败 → 退出码非 0（用错误密钥制造必然的鉴权失败）。"""
    wrong_secret = secrets.token_hex(32)
    assert wrong_secret != live_stack["secret"]
    report = smoke.run(live_stack["base"], wrong_secret)
    assert report.failed, "用错误密钥签发的令牌必须被拒绝，冒烟应有失败项"


def test_member_list_is_masked_through_sim_chain(
    smoke: types.ModuleType, live_stack: dict[str, Any]
) -> None:
    """经模拟链路取回的成员，在列表接口只出脱敏手机号、不含原始号码。"""
    admin = smoke.issue_token(smoke.ADMIN_PAYLOAD, live_stack["secret"])
    response = smoke.request(
        live_stack["base"], "GET", "/v1/admin/members/members?page=1&page_size=50", token=admin
    )
    assert response.status == 200
    body = response.json()
    assert body["items"], "模拟种子数据应至少有一名成员"
    import re

    assert all("phone" not in item for item in body["items"])
    assert re.search(r"1[0-9]{10}", response.body.decode("utf-8")) is None


def test_model_proxy_endpoints_are_not_called(smoke: types.ModuleType) -> None:
    """冒烟的检查函数里不出现对模型代理端点的请求（红线 8：不新增模型调用）。"""
    import ast

    source = (SCRIPTS_DIR / "smoke_ext_api.py").read_text(encoding="utf-8")
    tree = ast.parse(source)
    called_literals: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "request":
            for argument in node.args[:3]:
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    called_literals.add(argument.value)
    assert called_literals.isdisjoint({"/v1/chat/completions", "/v1/responses"})


# ---------------------------------------------------------------------------
# 连不上 / 密钥问题：必须失败
# ---------------------------------------------------------------------------
def _unused_port() -> int:
    """取一个当前空闲、且本用例不会去监听的回环端口。"""
    return _free_port()


def test_main_returns_2_when_service_unreachable(
    smoke: types.ModuleType, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """服务连不上 → 返回 2，并说明原因；不执行任何检查项。"""
    monkeypatch.setenv(smoke.ENV_NAME_SMOKE_JWT_SECRET, secrets.token_hex(32))
    port = _unused_port()
    code = smoke.main(["--ext", f"http://127.0.0.1:{port}"])
    captured = capsys.readouterr()
    assert code == smoke.EXIT_UNREACHABLE == 2
    assert "连不上" in captured.err
    assert "[通过]" not in captured.out, "服务不可达时不得输出任何「通过」"


def test_main_returns_2_when_secret_missing(
    smoke: types.ModuleType, live_stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """缺少验签密钥 → 返回 2（服务可达也不空转通过）。"""
    monkeypatch.delenv(smoke.ENV_NAME_SMOKE_JWT_SECRET, raising=False)
    code = smoke.main(["--ext", live_stack["base"]])
    assert code == 2
    assert smoke.ENV_NAME_SMOKE_JWT_SECRET in capsys.readouterr().err


def test_main_returns_2_when_secret_length_wrong(
    smoke: types.ModuleType, live_stack: dict[str, Any], monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """验签密钥长度非 64 位 → 返回 2，且报错不回显密钥内容。"""
    short_secret = secrets.token_hex(8)
    monkeypatch.setenv(smoke.ENV_NAME_SMOKE_JWT_SECRET, short_secret)
    code = smoke.main(["--ext", live_stack["base"]])
    captured = capsys.readouterr()
    assert code == 2
    assert short_secret not in captured.err + captured.out


def test_wait_until_up_reports_reason(smoke: types.ModuleType) -> None:
    """就绪探测失败时返回原因文本（``None`` 表示就绪）。"""
    reason = smoke.wait_until_up(f"http://127.0.0.1:{_unused_port()}", attempts=2, interval=0.05)
    assert reason is not None and "未能在" in reason


# ---------------------------------------------------------------------------
# 回归（第三轮）：就绪探测读干净响应体；运行栈的关闭有上界、不静默
#
# 背景：第二轮验收 7 次涉及运行栈的运行里 4 次在收尾阶段报「扩展服务线程在优雅关闭与强制退出之后
# 仍未退出」。查明的原因（证据见 _branch_products/attempt-3_diary.md §2~§4）：夹具的就绪探测不读
# 响应体就关闭连接，客户端因此在服务端发出最后一段响应的同一瞬间关闭套接字，服务端在连接关闭回调
# 里遇到对端的复位（ConnectionResetError 10054），回调的后半段——包括监听器引用计数的归还——被跳过；
# uvicorn 关闭时等监听器归还的 await server.wait_closed() 永远等不到，而 force_exit 管不到这一句。
# ---------------------------------------------------------------------------
#: 探针服务发出响应头之后隔多久才发响应体（要明显短于 ``_wait_up`` 单次请求 1 秒的超时）
_BODY_DELAY_SECONDS = 0.2
#: 就绪探测读完响应体再关闭时，探针服务应当观察到的结果
_CLOSED_AFTER_READING = "对端读完响应体后正常关闭"


class _DelayedBodyProbe:
    """观察「客户端是怎么关闭连接的」的回环探针服务（仅测试用，只绑 ``127.0.0.1``）。

    只服务一条连接：读完请求头 → 发响应头 → 隔 ``_BODY_DELAY_SECONDS`` 再发响应体 → 看对端怎么关闭。
    对端读完响应体再关，本端读到的是正常的结束标记（空字节串）；对端不读响应体就关，稍后到达的
    响应体被对端以复位回绝，本端读到的是 ``ConnectionResetError``。
    """

    def __init__(self) -> None:
        self._listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._listener.bind(("127.0.0.1", 0))
        self._listener.listen(4)
        self.base = f"http://127.0.0.1:{self._listener.getsockname()[1]}"
        self.outcome: str | None = None
        self.failure: str | None = None
        self._thread = threading.Thread(target=self._serve, daemon=True)

    def __enter__(self) -> "_DelayedBodyProbe":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._thread.join(timeout=10.0)
        self._listener.close()

    def _serve(self) -> None:
        body = b'{"status":"ok"}'
        try:
            with self._listener.accept()[0] as conn:
                conn.settimeout(5.0)
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                conn.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nConnection: close\r\n"
                    b"Content-Length: " + str(len(body)).encode("ascii") + b"\r\n\r\n"
                )
                time.sleep(_BODY_DELAY_SECONDS)
                conn.sendall(body)
                self.outcome = _CLOSED_AFTER_READING if conn.recv(65536) == b"" else "对端在关闭前又发来了数据"
        except ConnectionError as exc:
            self.outcome = f"对端以复位关闭（{type(exc).__name__}）"
        except OSError as exc:
            self.failure = f"{type(exc).__name__}: {exc}"


def test_readiness_probe_reads_the_body_before_closing() -> None:
    """就绪探测必须读完响应体再关闭连接（第三轮查明的挂起成因）。

    探针服务先发响应头、隔 0.2 秒再发响应体：只看状态码的探测会在响应体到达之前就关闭连接，
    稍后到达的响应体被它以复位回绝，探针服务读到的是 ``ConnectionResetError``；读完响应体再关，
    探针服务读到的是正常的结束标记。
    """
    with _DelayedBodyProbe() as probe:
        assert _wait_up(f"{probe.base}/healthz", timeout=5.0) is True
    assert probe.failure is None, probe.failure
    assert probe.outcome == _CLOSED_AFTER_READING, probe.outcome


def test_stack_shutdown_is_bounded_and_reported_when_request_is_in_flight(live_stack: dict[str, Any]) -> None:
    """关闭时有请求永远处理不完：关闭必须在有限时间内结束，并明确报告「不是正常关闭」。

    向测试专用挂起路径（``_HANG_PATH``）发一个**完整**请求：处理它的协程永不完成、永不写出响应
    （机制见 ``_PendingRequestMiddleware``），这条连接与这个 ASGI 任务因此与客户端是否断开
    **无关**地一直占据 uvicorn 的等待队列，5 秒优雅上限**必然**到点——第三轮「发半截请求体后
    断开」的构造依赖服务端对断开的判定，全量语境下曾以 1/7 概率提前走完（``DID NOT RAISE``，
    见 ``verify-3b_report.md`` §0），故弃用。uvicorn 到点后取消任务、继续走完关闭流程，服务线程
    随即结束——不设上限时它会一直等下去。关闭不干净不能静默放过：``stop()`` 必须抛出带说明的
    断言失败；线程不得被遗留；端口不得仍在监听。
    """
    ext: _ExtStack = live_stack["ext"]
    conn = socket.create_connection(("127.0.0.1", ext.port), timeout=5.0)
    body = b'{"text": "' + b"x" * 48 + b'"}'
    conn.sendall(
        f"POST {_HANG_PATH} HTTP/1.1\r\nHost: 127.0.0.1\r\n"
        f"Content-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n".encode("ascii")
        + body
    )
    # 同步点：等请求确实被中间件拦截（协程已挂住）再关闭服务（机制见 _PendingRequestMiddleware）。
    deadline = time.monotonic() + 10.0
    while ext.config.app.hang_requests < 1:
        if time.monotonic() > deadline:
            pytest.fail("挂起路由未被命中：测试专用中间件没有拦截到请求")
        time.sleep(0.01)
    started = time.monotonic()
    try:
        with pytest.raises(AssertionError) as excinfo:
            ext.stop()
    finally:
        conn.close()
    elapsed = time.monotonic() - started
    message = str(excinfo.value)
    assert "没有正常关闭" in message and "等满了" in message, message
    # 有界：没有用到「强制退出」那一级（那一级要等满 GRACEFUL_SECONDS）就结束了
    assert elapsed < _ExtStack.GRACEFUL_SECONDS, f"关闭用时 {elapsed:.1f} 秒"
    assert not ext._thread.is_alive(), "服务线程被遗留"
    assert _listening(ext.port) is False, "端口仍在监听"
    assert ext.config.app.hang_requests == 1, "挂起路由应恰被命中一次"


def _raise_inside_server_loop() -> None:
    raise RuntimeError("夹具注入的回调异常（仅用于验证报告路径）")


def test_stack_reports_unhandled_exception_from_server_loop(live_stack: dict[str, Any]) -> None:
    """服务端事件循环里出现未被处理的回调异常：关闭时必须把它原样报出来，不静默放过。

    第二轮验收的挂起正是由一条这样的回调异常（连接关闭回调里的 ``ConnectionResetError``）引起的，
    而它当时只出现在日志里。这里经公开接口往服务端事件循环里放一个必抛错的回调，断言 ``stop()``
    报出它的类型与消息，且线程不被遗留。
    """
    ext: _ExtStack = live_stack["ext"]
    loop = ext.server.servers[0].get_loop()
    loop.call_soon_threadsafe(_raise_inside_server_loop)
    with pytest.raises(AssertionError) as excinfo:
        ext.stop()
    message = str(excinfo.value)
    assert "没有正常关闭" in message and "回调异常" in message, message
    assert "RuntimeError" in message and "夹具注入的回调异常" in message, message
    assert not ext._thread.is_alive(), "服务线程被遗留"
    assert _listening(ext.port) is False, "端口仍在监听"


# ---------------------------------------------------------------------------
# 模拟启动入口（F1）：加载无副作用、显式工厂
# ---------------------------------------------------------------------------
def _main_modules() -> set[str]:
    """``sys.modules`` 里代表「应用入口 ``main`` 已被导入」的名字（含 pytest 守卫改用的私有名）。"""
    return {name for name in sys.modules if name in ("main", "jty_app_main") or name.endswith(".main")}


@contextlib.contextmanager
def _fresh_local_sim(*, package: bool) -> Iterator[types.ModuleType]:
    """以**唯一的新名字**重新执行一遍 ``local_sim`` 的模块体；用后只移除本次新增的条目。

    :param package: ``True`` = 作为包内模块加载（等价于 ``import app.local_sim``）：用唯一的
        私有包名包住 ``app`` 目录，模块的 ``__package__`` 非空，依赖走相对导入；不往
        ``sys.modules`` 里放通用顶层名 ``app``。
        ``False`` = 按文件路径单独加载（``__package__`` 为空串），依赖走平铺导入。
    """
    stem = f"jty_local_sim_fresh_{secrets.token_hex(6)}"
    assert not any(name == stem or name.startswith(stem + ".") for name in sys.modules)
    added: list[str] = []

    def _add(name: str, module: types.ModuleType) -> None:
        # 记录在案：插入前该名字不存在，故以下条目均为本次加载新增
        assert name not in sys.modules, name
        sys.modules[name] = module
        added.append(name)

    try:
        if package:
            pkg_spec = importlib.util.spec_from_file_location(
                stem, str(APP_DIR / "__init__.py"), submodule_search_locations=[str(APP_DIR)]
            )
            assert pkg_spec is not None and pkg_spec.loader is not None
            pkg = importlib.util.module_from_spec(pkg_spec)
            _add(stem, pkg)
            pkg_spec.loader.exec_module(pkg)
            name = f"{stem}.local_sim"
        else:
            name = stem
        spec = importlib.util.spec_from_file_location(name, str(LOCAL_SIM_PATH))
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        _add(name, module)
        spec.loader.exec_module(module)
        yield module
    finally:
        # 包内形态下相对导入会带出以 ``stem.`` 开头的子模块（如 ``stem.services.member_backend``）：
        # 这些名字以本次唯一的 stem 开头，必为本次新增。平铺形态带出的 ``services.*`` 是全仓
        # 共用的规范名模块，非本次独有，一律不动。
        for item in [entry for entry in sys.modules if entry == stem or entry.startswith(stem + ".")]:
            sys.modules.pop(item, None)
        added.clear()


#: 加载时的外部环境状态。前五种沿用第一轮的开关取值；「开关=1 且无模型变量」是第一轮
#: 被打回时的条件（验收员 P5b：当时 import 期就构造应用，在这一状态下直接报错）。
_LOAD_ENV_STATES = ("无相关变量", "开关=0", "开关=true", "开关=yes", "开关=空格1", "开关=1且无模型变量", "配置齐全")


def _apply_load_env_state(monkeypatch: pytest.MonkeyPatch, state: str) -> None:
    """把进程环境置成指定的外部状态（用例结束由 ``monkeypatch`` 还原）。"""
    _clear_sim_env(monkeypatch)
    if state in ("开关=0", "开关=true", "开关=yes", "开关=空格1"):
        monkeypatch.setenv("JTY_LOCAL_SIM", state.split("=", 1)[1].replace("空格", " "))
    elif state == "开关=1且无模型变量":
        monkeypatch.setenv("JTY_LOCAL_SIM", "1")
    elif state == "配置齐全":
        monkeypatch.setenv("JTY_LOCAL_SIM", "1")
        monkeypatch.setenv("JTY_MODEL_UPSTREAM_BASE_URL", "https://example.invalid/v1")
        monkeypatch.setenv("JTY_MODEL_API_KEY", secrets.token_hex(24))
        monkeypatch.setenv("JTY_MODEL_UPSTREAM_PROFILE", "responses")
        monkeypatch.setenv("BISHENG_JWT_SECRET", secrets.token_hex(32))


@pytest.mark.parametrize("package", [False, True], ids=["单独加载", "包内模块"])
@pytest.mark.parametrize("state", _LOAD_ENV_STATES)
def test_module_load_needs_nothing_and_builds_nothing(
    monkeypatch: pytest.MonkeyPatch, state: str, package: bool
) -> None:
    """加载 ``local_sim``：**不需要任何环境变量**，且不构造应用、不导入 ``main``、不起线程、不改 ``sys.path``。

    加载结果与环境状态无关——这正是 F1 要的性质（第一轮：模块一被加载就按环境变量
    决定是否构造整个应用）。
    """
    _apply_load_env_state(monkeypatch, state)
    before_modules = set(sys.modules)
    before_threads = set(threading.enumerate())
    before_path = list(sys.path)
    with _fresh_local_sim(package=package) as module:
        assert isinstance(module.app, module.LazySimApp)
        assert module.app.built is False, "加载模块时不得构造应用"
        assert module._IN_PACKAGE is package
    assert _main_modules() & (set(sys.modules) - before_modules) == set(), "加载时导入了应用入口 main"
    assert set(threading.enumerate()) - before_threads == set(), "加载时启动了线程"
    assert sys.path == before_path, "加载时改动了 sys.path"


class _EnvReadRecorder:
    """``os.environ`` 的替身：记录期间对它的每一次读取（怎么读、读了哪个键、从哪个源文件发起）。"""

    def __init__(self) -> None:
        self.reads: list[str] = []

    def _note(self, how: str, key: object) -> None:
        caller = sys._getframe(2).f_code.co_filename
        self.reads.append(f"{how}({key!r}) @ {os.path.basename(caller)}")

    def get(self, key: object, default: object = None) -> object:
        self._note("get", key)
        return default

    def __getitem__(self, key: object) -> str:
        self._note("[]", key)
        raise KeyError(key)

    def __contains__(self, key: object) -> bool:
        self._note("in", key)
        return False

    def __getattr__(self, name: str) -> Any:
        def _record(*args: object, **kwargs: object) -> None:
            self._note(name, args[0] if args else "")

        return _record


@pytest.mark.parametrize("package", [False, True], ids=["单独加载", "包内模块"])
def test_module_load_reads_no_environment(monkeypatch: pytest.MonkeyPatch, package: bool) -> None:
    """加载 ``local_sim`` 的模块体**不读取环境变量**。

    先按同一形态加载一次做「预热」，把它依赖的模块都缓存下来；再把 ``os.environ`` 换成
    记录器重新加载一遍。此时进程里执行的只剩 ``local_sim`` 自己的模块体，记录器里出现的
    任何读取都只能来自它。
    """
    with _fresh_local_sim(package=package):
        pass
    recorder = _EnvReadRecorder()
    with monkeypatch.context() as patched:
        patched.setattr(os, "environ", recorder)
        with _fresh_local_sim(package=package) as module:
            assert module.app.built is False
    assert recorder.reads == [], "加载 local_sim 时读取了环境变量"


@pytest.mark.parametrize("flag", [None, "0", "true", "yes", " 1", "1 "], ids=["未设", "0", "true", "yes", "空格1", "1空格"])
def test_build_sim_app_refuses_unless_flag_is_exactly_one(
    local_sim: types.ModuleType, flag: str | None
) -> None:
    """工厂的开关取自**显式传入的 ``environ``**，且必须恰为 ``"1"``；其它取值一律拒绝（Fail-Closed）。"""
    environ = {} if flag is None else {"JTY_LOCAL_SIM": flag}
    with pytest.raises(local_sim.SimEntryDisabled) as excinfo:
        local_sim.build_sim_app(environ, backend_url="http://127.0.0.1:1")
    assert isinstance(excinfo.value, RuntimeError)
    assert local_sim.ENV_NAME_LOCAL_SIM in str(excinfo.value)


def test_build_sim_app_flag_comes_from_explicit_environ_not_process_env(
    local_sim: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """开关只认显式传入的 ``environ``：进程环境里的 ``JTY_LOCAL_SIM`` 既不能「放行」，也不能「拦下」。"""
    # 进程环境里开关为 1，显式参数里没有 → 照样拒绝
    monkeypatch.setenv("JTY_LOCAL_SIM", "1")
    with pytest.raises(local_sim.SimEntryDisabled):
        local_sim.build_sim_app({}, backend_url="http://127.0.0.1:1")

    # 进程环境里没有开关，显式参数里有 → 通过开关检查，随后按既有 Fail-Closed 轮到模型变量把关
    monkeypatch.delenv("JTY_LOCAL_SIM", raising=False)
    monkeypatch.delenv("JTY_MODEL_API_KEY", raising=False)
    with pytest.raises(Exception) as excinfo:  # noqa: PT011 - 断言的是异常类型名（被测模块自有类）
        local_sim.build_sim_app({"JTY_LOCAL_SIM": "1"}, backend_url="http://127.0.0.1:1")
    assert type(excinfo.value).__name__ == "ProxyConfigError"


def test_build_sim_app_refuses_when_flag_unset(
    local_sim: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """开关关闭时直接调用构造函数也被拒绝（不静默退回生产形态）。"""
    monkeypatch.delenv("JTY_LOCAL_SIM", raising=False)
    with pytest.raises(RuntimeError):
        local_sim.build_sim_app()


def test_build_sim_app_injects_three_seams_only(live_stack: dict[str, Any]) -> None:
    """模拟模式恰注入三个 seam，且不注入身份复核 seam。"""
    state = live_stack["app"].state
    assert hasattr(state, "member_backend")
    assert callable(state.member_audit_sink)
    assert callable(state.audit_view_fetcher)
    assert not hasattr(state, "jty_identity_resolver")


def test_build_sim_app_still_fails_closed_without_model_env(
    local_sim: types.ModuleType, monkeypatch: pytest.MonkeyPatch
) -> None:
    """模拟模式不绕过既有 Fail-Closed：缺模型代理变量时构造失败。"""
    monkeypatch.setenv("JTY_LOCAL_SIM", "1")
    monkeypatch.delenv("JTY_MODEL_API_KEY", raising=False)
    with pytest.raises(Exception) as excinfo:
        local_sim.build_sim_app()
    assert type(excinfo.value).__name__ == "ProxyConfigError"


# ---------------------------------------------------------------------------
# 惰性入口（uvicorn app.local_sim:app）
# ---------------------------------------------------------------------------
def _run_lifespan(entry: Any, messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """按 uvicorn 的 lifespan 协议驱动一个 ASGI 入口，返回它发回的全部消息。"""
    incoming = iter(messages)
    sent: list[dict[str, Any]] = []

    async def receive() -> dict[str, Any]:
        return next(incoming)

    async def send(message: dict[str, Any]) -> None:
        sent.append(message)

    scope = {"type": "lifespan", "asgi": {"version": "3.0", "spec_version": "2.0"}, "state": {}}
    asyncio.run(entry(scope, receive, send))
    return sent


def test_lazy_entry_is_an_app_not_a_factory(local_sim: types.ModuleType) -> None:
    """模块级 ``app`` 是 ASGI 应用，不是工厂。

    uvicorn 0.48.0 加载配置时会**无参调用一次** ``loaded_app`` 来探测「这是不是工厂」：
    只有无参调用抛 ``TypeError`` 时才把它当作应用本身；``__call__`` 还须是协程函数，
    uvicorn 才按 ASGI 3 处理。
    """
    with pytest.raises(TypeError):
        local_sim.app()
    assert inspect.iscoroutinefunction(local_sim.app.__call__)


@pytest.mark.parametrize("package", [False, True], ids=["单独加载", "包内模块"])
def test_lazy_entry_refuses_lifespan_startup_when_disabled(
    monkeypatch: pytest.MonkeyPatch, package: bool
) -> None:
    """开关未设：惰性入口在 lifespan 启动阶段回「启动失败」并附中文原因，不构造应用。

    必须是「回失败消息」而不是「抛异常」——uvicorn 默认 ``lifespan=auto`` 会把抛异常
    当成「应用不支持 lifespan」并照常绑定端口（uvicorn 0.48.0 ``LifespanOn.main``）。
    """
    _clear_sim_env(monkeypatch)
    with _fresh_local_sim(package=package) as module:
        sent = _run_lifespan(module.app, [{"type": "lifespan.startup"}])
        assert [item["type"] for item in sent] == ["lifespan.startup.failed"]
        assert module.ENV_NAME_LOCAL_SIM in sent[0]["message"]
        assert module.app.built is False


def test_lazy_entry_builds_on_startup_and_forwards_lifespan(monkeypatch: pytest.MonkeyPatch) -> None:
    """开关为 1：惰性入口到 lifespan 启动时才调用工厂，并把 lifespan **原样转交**给真正的应用。

    「启动完成 → 关闭完成」两条消息都由真正的应用发出：它的关闭钩子（释放上游连接池）
    不会被惰性入口截掉。
    """
    _set_process_env(monkeypatch, secrets.token_hex(32))
    monkeypatch.setenv("JTY_LOCAL_SIM", "1")
    monkeypatch.setenv("JTY_LOCAL_MEMBER_BACKEND_URL", "http://127.0.0.1:1")
    with _fresh_local_sim(package=False) as module:
        assert module.app.built is False
        sent = _run_lifespan(
            module.app, [{"type": "lifespan.startup"}, {"type": "lifespan.shutdown"}]
        )
        assert [item["type"] for item in sent] == [
            "lifespan.startup.complete", "lifespan.shutdown.complete",
        ]
        assert module.app.built is True


def test_audit_sink_records_six_keys_only(
    local_sim: types.ModuleType, live_stack: dict[str, Any]
) -> None:
    """成员写操作的审计记录只含六键，不含口令与请求体。"""
    before = len(local_sim.AUDIT_LOG)
    live_stack["app"].state.member_audit_sink({
        "operator_id": 1, "action": "member.create", "target_id": "x",
        "result": "success", "client_ip": "127.0.0.1", "ts": "2026-12-11T00:00:00+00:00",
    })
    assert len(local_sim.AUDIT_LOG) == before + 1
    assert set(local_sim.AUDIT_LOG[-1]) == {
        "operator_id", "action", "target_id", "result", "client_ip", "ts",
    }


def test_audit_view_fetcher_returns_synthetic_shape(live_stack: dict[str, Any]) -> None:
    """审计取数 seam 的返回形态合约，且行数据为编造值。"""
    fetcher = live_stack["app"].state.audit_view_fetcher
    payload = fetcher("v_jty_audit_events")
    assert set(payload) == {"columns", "rows", "truncated"}
    assert isinstance(payload["columns"], list) and isinstance(payload["rows"], list)
    assert isinstance(payload["truncated"], bool)
    assert all(row["dept_name"].startswith("合成") for row in payload["rows"])
    assert fetcher("not_a_view")["rows"] == []


# ---------------------------------------------------------------------------
# 回环地址校验与协议一致性
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1:8091",
        "http://localhost:8091",
        "http://[::1]:8091",
        "http://127.0.0.1:8091/",
    ],
)
def test_is_loopback_url_accepts_loopback_forms(local_sim: types.ModuleType, url: str) -> None:
    assert local_sim.is_loopback_url(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1",                      # 缺端口
        "https://127.0.0.1:8091",                # 非 http
        "http://127.0.0.1:8091/api",             # 带路径
        "http://user:pw@127.0.0.1:8091",         # 内嵌凭据
        "http://127.0.0.1:8091?x=1",             # 带查询串
        "http://192.0.2.10:8091",                # 非回环地址
        "http://example.invalid:8091",           # 外部主机名
        "ftp://127.0.0.1:8091",                  # 其它协议
        "not a url",
    ],
)
def test_is_loopback_url_rejects_non_loopback_forms(local_sim: types.ModuleType, url: str) -> None:
    assert local_sim.is_loopback_url(url) is False


def test_http_backend_refuses_non_loopback_url(local_sim: types.ModuleType) -> None:
    with pytest.raises(ValueError):
        local_sim.HttpMemberBackend("http://example.invalid:8091")


def test_http_member_backend_signatures_match_protocol(local_sim: types.ModuleType) -> None:
    """``HttpMemberBackend`` 的 12 个方法签名与 seam 协议逐字一致（含参数名与默认值）。"""
    from services.member_backend import MemberBackend

    backend_cls = local_sim.HttpMemberBackend
    for name in PROTOCOL_METHODS:
        protocol_signature = inspect.signature(getattr(MemberBackend, name))
        backend_signature = inspect.signature(getattr(backend_cls, name))
        assert backend_signature == protocol_signature, name


def test_http_backend_maps_errors_to_seam_exceptions(
    local_sim: types.ModuleType, live_stack: dict[str, Any]
) -> None:
    """模拟后端的错误类别正确映射回 seam 异常体系。"""
    backend = live_stack["app"].state.member_backend
    from services.member_backend import (
        MemberBackendConflict,
        MemberBackendNotFound,
        MemberBackendRejected,
        MemberBackendUnavailable,
        NewMember,
    )

    with pytest.raises(MemberBackendNotFound):
        backend.get_member(999999)
    with pytest.raises(MemberBackendConflict):
        backend.create_member(
            NewMember(
                username="synthetic_zhang", display_name="合成重复", dept_id=2, role="member"
            ),
            password=secrets.token_hex(8),
        )
    with pytest.raises(MemberBackendUnavailable):
        local_sim.HttpMemberBackend("http://127.0.0.1:1", timeout=0.5).get_meta()
    assert issubclass(MemberBackendNotFound, MemberBackendRejected)
    assert issubclass(MemberBackendConflict, MemberBackendRejected)


# ---------------------------------------------------------------------------
# 回归：对「在读请求体之前就应答并关闭连接」的端点不得带请求体（否则间歇性连接中止）
# ---------------------------------------------------------------------------
def test_query_probes_carry_no_body(smoke: types.ModuleType) -> None:
    """问数路由两端点的鉴权探测**不带请求体**。

    该路由的鉴权先于请求体解析（``smart_query.py:207-233``），未登录 / 无权限时服务端在
    读请求体之前就应答并关闭连接；客户端此时若仍发送请求体，会与服务端关闭连接发生
    时序竞争，Windows 上表现为 ``ConnectionAbortedError``。实测 200 次：``validate``
    带请求体中止 28 次、``ask`` 带请求体中止 34 次；不带请求体均 0 次
    （``_branch_products/gate/G1_early_response_evidence.log``）。
    """
    for path in ("/v1/smart-query/validate", "/v1/smart-query/ask"):
        assert f"POST {path}" not in smoke.AUTH_PROBE_BODIES, path
        assert smoke._auth_probe_kwargs("POST", path) == {}, path
    # 对照：成员写端点的探测**必须**带请求体（请求体依赖先于鉴权，不带会得到 422）
    for method, path in (
        ("POST", "/v1/admin/members/members"),
        ("POST", "/v1/admin/members/members/import"),
        ("POST", "/v1/admin/members/members/import-preview"),
        ("PATCH", "/v1/admin/members/members/1"),
        ("POST", "/v1/admin/members/members/1/status"),
    ):
        assert smoke._auth_probe_kwargs(method, path) != {}, f"{method} {path}"


def test_smoke_is_stable_across_repeated_full_runs(
    smoke: types.ModuleType, live_stack: dict[str, Any]
) -> None:
    """整轮冒烟连续重复多轮，**每一轮零失败**（覆盖全部端点的全部探测组合）。

    回归背景：单轮冒烟曾以约三成的概率因连接时序问题把某组检查误报为「服务连不上」，
    单跑一轮往往撞不上。轮数取 30：若单轮失败率仍有 10%，30 轮全过的概率不足 5%。
    """
    failures: list[str] = []
    for index in range(30):
        report = smoke.run(live_stack["base"], live_stack["secret"])
        failures += [f"第 {index + 1} 轮：{item.name} —— {item.detail}" for item in report.failed]
    assert failures == []


# ---------------------------------------------------------------------------
# 子进程类用例的公共装置：全新解释器，环境由本文件显式给定
# ---------------------------------------------------------------------------
#: 回归用例的外部开关取值：「未设」是普通情形；「=1」是第一轮被打回时外壳里的外部环境
_EXTERNAL_FLAGS: list[str | None] = [None, "1"]
#: 不显示控制台窗口的进程创建标志（Windows 下有定义，其它平台为 0）
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def _flag_id(flag: str | None) -> str:
    return "外部开关未设" if flag is None else f"外部开关={flag}"


def _with_external_flag(flag: str | None) -> dict[str, str]:
    """干净子进程环境 + 可选的外部 ``JTY_LOCAL_SIM``（模拟「使用者把它导出到了外壳里」）。"""
    env = _child_env()
    if flag is not None:
        env["JTY_LOCAL_SIM"] = flag
    return env


def _listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


class _PortWatcher:
    """子进程存活期间持续探测端口，记录它是否**曾经**可连。"""

    def __init__(self, port: int) -> None:
        self.port = port
        self.ever_listening = False
        self.probes = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.settimeout(0.05)
                self.probes += 1
                if probe.connect_ex(("127.0.0.1", self.port)) == 0:
                    self.ever_listening = True
            time.sleep(0.005)

    def __enter__(self) -> "_PortWatcher":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join(timeout=10)


def _uvicorn_sim_command(uvicorn_args: list[str], port: int) -> list[str]:
    """以包内形态（``--app-dir``）启动模拟入口的 uvicorn 命令行。"""
    return [
        sys.executable, "-m", "uvicorn", *uvicorn_args,
        "--host", "127.0.0.1", "--port", str(port), "--app-dir", str(EXT_DIR),
    ]


def _sim_child_env(member_port: int, *, flag: str | None, jwt_secret: str) -> dict[str, str]:
    """模拟入口子进程的环境：除开关外一应俱全（密钥运行期生成，只进子进程环境）。"""
    env = _with_external_flag(flag)
    env["JTY_LOCAL_MEMBER_BACKEND_URL"] = f"http://127.0.0.1:{member_port}"
    env["JTY_MODEL_UPSTREAM_BASE_URL"] = "https://example.invalid/v1"
    env["JTY_MODEL_API_KEY"] = secrets.token_hex(24)
    env["JTY_MODEL_UPSTREAM_PROFILE"] = "responses"
    env["BISHENG_JWT_SECRET"] = jwt_secret
    return env


# ---------------------------------------------------------------------------
# 加载（续）：不注入 sys.path 的「纯单独加载」
# ---------------------------------------------------------------------------
_BARE_LOAD_PROBE = """\
import importlib.util, sys
path_before = list(sys.path)
spec = importlib.util.spec_from_file_location("bare_probe_local_sim", sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
print("LOADED", type(module.app).__name__, module.app.built)
print("MAIN_IMPORTED", any(n in ("main", "jty_app_main") or n.endswith(".main") for n in sys.modules))
print("PATH_UNCHANGED", sys.path == path_before)
"""


@pytest.mark.parametrize("external_flag", _EXTERNAL_FLAGS, ids=_flag_id)
def test_local_sim_loads_when_bare_and_needs_no_env(external_flag: str | None) -> None:
    """不注入 ``sys.path``、按文件路径**纯单独加载**也能载入，且不需要任何环境变量。

    这是 J18① 所记「不设环境变量单独加载该模块，直接失败」的那一种加载方式
    （第一轮：``ModuleNotFoundError: No module named 'services'``）。放在全新解释器里做：
    pytest 进程内 ``services`` 早已被别的用例导入，走不到按文件位置补位的那条分支。
    """
    completed = subprocess.run(  # noqa: S603 - 参数列表形态，无 shell
        [sys.executable, "-c", _BARE_LOAD_PROBE, LOCAL_SIM_PATH.relative_to(REPO_ROOT).as_posix()],
        cwd=str(REPO_ROOT),
        env=_with_external_flag(external_flag),
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=CHILD_TIMEOUT_SECONDS,
        creationflags=_NO_WINDOW,
    )
    output = completed.stdout.decode("utf-8", "replace")
    assert completed.returncode == 0, completed.stderr.decode("utf-8", "replace")
    assert output.splitlines() == [
        "LOADED LazySimApp False",
        "MAIN_IMPORTED False",
        "PATH_UNCHANGED True",
    ]


# ---------------------------------------------------------------------------
# 不设开关必须拒绝启动（F2）
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("flag", [None, "0", "true"], ids=["未设置", "等于0", "等于true"])
def test_uvicorn_entry_refuses_to_start_without_flag(flag: str | None) -> None:
    """F2：不设 ``JTY_LOCAL_SIM=1``（或取值不为 1）时，``uvicorn app.local_sim:app`` **拒绝启动**。

    断言：非 0 退出；输出里有中文说明并点名开关；从未出现「Uvicorn running on」
    （这一行只在绑定端口之后才打印），端口在进程存活期间也从未可连；没有未处理的回溯。
    模型变量、验签密钥、模拟账号后端地址一应俱全——**唯一缺的就是开关**，拒绝的原因
    只能是它。
    """
    port = _free_port()
    process = subprocess.Popen(  # noqa: S603 - 参数列表形态，无 shell
        _uvicorn_sim_command(["app.local_sim:app"], port),
        cwd=str(REPO_ROOT),
        env=_sim_child_env(_free_port(), flag=flag, jwt_secret=secrets.token_hex(32)),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=_NO_WINDOW,
    )
    with _PortWatcher(port) as watcher:
        try:
            out, _ = process.communicate(timeout=60)
        except subprocess.TimeoutExpired:
            process.kill()
            out, _ = process.communicate()
            pytest.fail(
                "模拟入口在开关未设时没有退出：疑似照常启动并进入常驻服务。输出：\n"
                + out.decode("utf-8", "replace")
            )
    output = out.decode("utf-8", "replace")
    assert process.returncode != 0
    assert "模拟入口未启用" in output and "JTY_LOCAL_SIM=1" in output
    assert "Uvicorn running on" not in output
    assert "Traceback" not in output
    assert watcher.probes > 0
    assert watcher.ever_listening is False
    assert _listening(port) is False


def test_uvicorn_entry_serves_and_passes_smoke_with_flag(
    smoke: types.ModuleType, sim_backend: types.ModuleType, tmp_path: Path
) -> None:
    """``uvicorn app.local_sim:app`` 在 ``JTY_LOCAL_SIM=1`` 下正常服务，并通过整轮冒烟。

    这是「作为包内模块」形态的端到端证据：应用由惰性入口在 lifespan 启动时调用工厂
    构造，加载模块本身不构造。子进程的退出码由本用例终止它产生，不作证据。
    子进程输出写进临时文件而不是管道：uvicorn 逐请求打日志，管道没人读会被写满而卡住服务。
    """
    member = _MemberStack(sim_backend).start()
    jwt_secret = secrets.token_hex(32)
    port = _free_port()
    log_path = tmp_path / "uvicorn_sim.log"
    report: Any = None
    with open(log_path, "wb") as log_file:
        process = subprocess.Popen(  # noqa: S603 - 参数列表形态，无 shell
            _uvicorn_sim_command(["app.local_sim:app"], port),
            cwd=str(REPO_ROOT),
            env=_sim_child_env(member.port, flag="1", jwt_secret=jwt_secret),
            stdout=log_file,
            stderr=subprocess.STDOUT,
            creationflags=_NO_WINDOW,
        )
        try:
            ready = _wait_up(f"http://127.0.0.1:{port}/healthz", timeout=60)
            assert ready, (
                "模拟入口未在限时内就绪；子进程日志：\n"
                + log_path.read_text(encoding="utf-8", errors="replace")
            )
            report = smoke.run(f"http://127.0.0.1:{port}", jwt_secret)
        finally:
            if process.poll() is None:
                process.terminate()
            process.wait(timeout=30)
            member.stop()
    assert report is not None
    assert [item.name for item in report.failed] == []
    assert len(report.checks) >= MIN_CHECK_COUNT
    assert jwt_secret not in log_path.read_text(encoding="utf-8", errors="replace"), "子进程日志里不得出现验签密钥"


# ---------------------------------------------------------------------------
# 回归（F1-①）：本文件单独运行也通过，且与外部开关无关
# ---------------------------------------------------------------------------
def _run_pytest_child(args: list[str], *, external_flag: str | None) -> subprocess.CompletedProcess[bytes]:
    """在**全新解释器**里跑 pytest；环境为干净环境 + 可选的外部开关。"""
    return subprocess.run(  # noqa: S603 - 参数列表形态，无 shell
        [sys.executable, "-m", "pytest", *args, "-q", "-p", "no:cacheprovider"],
        cwd=str(REPO_ROOT),
        env=_with_external_flag(external_flag),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=CHILD_TIMEOUT_SECONDS,
        creationflags=_NO_WINDOW,
    )


@pytest.mark.parametrize("external_flag", _EXTERNAL_FLAGS, ids=_flag_id)
def test_this_file_alone_passes_in_a_fresh_process(external_flag: str | None) -> None:
    """回归（F1-①）：本文件**单独运行**时通过，且与外部环境里有没有 ``JTY_LOCAL_SIM`` 无关。

    子进程是全新的解释器：没有别的测试文件先跑过，也没有它们留在 ``os.environ`` 里的
    模型变量。「外部开关=1」正是第一轮被打回的条件（P5b：当时 4 passed / 34 errors）。
    只挑一条走完整链路的用例（加载模块 → 工厂构造 → 真实服务 → 整轮冒烟）；它不是本
    用例，故不会递归。
    """
    completed = _run_pytest_child(
        ["tests/test_ext_api_smoke.py", "-k", "test_run_passes_every_check_on_live_stack"],
        external_flag=external_flag,
    )
    output = completed.stdout.decode("utf-8", "replace")
    assert completed.returncode == 0, output
    assert "1 passed" in output, output


# ---------------------------------------------------------------------------
# 对端畸形响应（F3）：一律记为「检查失败」，不输出未处理的回溯
# ---------------------------------------------------------------------------
class _FaultServer:
    """故意返回畸形响应的回环服务（仅测试用，只绑 ``127.0.0.1``）。

    :param mode: ``wrong-length``（``Content-Length`` 写 1000，实际只发几个字节就关连接）/
        ``garbage-status``（不发状态行，直接发一段垃圾字节）/
        ``non-json-body``（``200 OK`` 但响应体不是 JSON，长度正确）/
        ``error-truncated``（``401`` 且响应体读不完整）。
    :param healthy_path: 给出时，该路径返回正常的 ``200`` JSON，其余路径按 ``mode`` 出错；
        省略时全部路径都出错。
    """

    def __init__(self, mode: str, *, healthy_path: str | None = None) -> None:
        self.mode = mode
        self.healthy_path = healthy_path
        self._socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._socket.bind(("127.0.0.1", 0))
        self._socket.listen(8)
        self.port = int(self._socket.getsockname()[1])
        self.base = f"http://127.0.0.1:{self.port}"
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)

    def __enter__(self) -> "_FaultServer":
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._socket.close()
        self._thread.join(timeout=10)

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._socket.accept()
            except OSError:
                return
            threading.Thread(target=self._handle, args=(conn,), daemon=True).start()

    def _handle(self, conn: socket.socket) -> None:
        """读完请求（含请求体）再应答并关闭——先应答后关闭会与客户端发送请求体竞争。"""
        with conn:
            conn.settimeout(5)
            try:
                data = b""
                while b"\r\n\r\n" not in data:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    data += chunk
                head, _, body = data.partition(b"\r\n\r\n")
                length = 0
                for line in head.split(b"\r\n")[1:]:
                    name, _, value = line.partition(b":")
                    if name.strip().lower() == b"content-length":
                        length = int(value.strip() or b"0")
                while len(body) < length:
                    chunk = conn.recv(65536)
                    if not chunk:
                        break
                    body += chunk
                parts = head.split(b" ", 2)
                conn.sendall(self._response(parts[1] if len(parts) > 1 else b"/"))
            except (OSError, ValueError, IndexError):
                pass

    @staticmethod
    def _framed(status: str, payload: bytes, *, declared_length: int | None = None) -> bytes:
        head = (
            f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\nContent-Length: "
            f"{len(payload) if declared_length is None else declared_length}\r\nConnection: close\r\n\r\n"
        )
        return head.encode("ascii") + payload

    def _response(self, path: bytes) -> bytes:
        if self.healthy_path is not None and path.startswith(self.healthy_path.encode("ascii")):
            return self._framed("200 OK", b'{"status":"ok"}')
        if self.mode == "wrong-length":
            return self._framed("200 OK", b'{"status":', declared_length=1000)
        if self.mode == "garbage-status":
            return b"NOT-HTTP \x00\x01\r\n\r\n"
        if self.mode == "error-truncated":
            return self._framed("401 Unauthorized", b'{"detail"', declared_length=500)
        return self._framed("200 OK", b"this is not json")


@pytest.mark.parametrize(
    ("mode", "exception_name"),
    [("wrong-length", "IncompleteRead"), ("garbage-status", "BadStatusLine")],
)
def test_request_turns_malformed_response_into_unreachable(
    smoke: types.ModuleType, mode: str, exception_name: str
) -> None:
    """对端响应在传输层就是坏的 → ``request()`` 抛 ``Unreachable``（标记为畸形响应）。

    不能把 ``http.client.HTTPException`` 漏出去：它不是 ``OSError`` 的子类，第一轮的
    ``request()`` 没有接住它，冒烟以未处理的回溯终止。
    """
    with _FaultServer(mode) as faulty:
        with pytest.raises(smoke.Unreachable) as excinfo:
            smoke.request(faulty.base, "GET", "/anything")
    assert excinfo.value.malformed is True
    assert exception_name in str(excinfo.value)
    assert "/anything" in str(excinfo.value)


def test_error_status_with_unreadable_body_keeps_status_code(smoke: types.ModuleType) -> None:
    """错误码响应的响应体读不完整：状态码仍可判定，原样返回（空体），不记成「连不上」。"""
    with _FaultServer("error-truncated") as faulty:
        response = smoke.request(faulty.base, "GET", "/anything")
    assert response.status == 401
    assert response.body == b""


@pytest.mark.parametrize(
    ("mode", "fragment"),
    [
        ("wrong-length", "IncompleteRead"),
        ("garbage-status", "BadStatusLine"),
        ("non-json-body", "JSONDecodeError"),
    ],
)
def test_malformed_response_is_reported_as_failed_check_without_traceback(
    smoke: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    mode: str,
    fragment: str,
) -> None:
    """F3：检查阶段遇到对端畸形响应 → 记为「检查失败」，写明哪一组、哪个请求、什么原因；
    退出码 1；不输出未处理的回溯。``/healthz`` 保持正常，让故障出现在检查阶段。"""
    monkeypatch.setenv(smoke.ENV_NAME_SMOKE_JWT_SECRET, secrets.token_hex(32))
    with _FaultServer(mode, healthy_path="/healthz") as faulty:
        code = smoke.main(["--ext", faulty.base])
    captured = capsys.readouterr()
    text = captured.out + captured.err
    assert code == smoke.EXIT_FAILED == 1
    assert "Traceback" not in text
    assert fragment in text
    failed_lines = [line for line in text.splitlines() if line.startswith("[失败]")]
    assert failed_lines, "必须有失败项，不能空转通过"
    assert all(" —— " in line for line in failed_lines), "每个失败项都要写明原因"
    assert "冒烟结论：共 " in text


def test_malformed_health_probe_means_unreachable(
    smoke: types.ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """连健康探针拿到的都是畸形响应 → 视为服务连不上：退出码 2、说明最后一次的原因、
    不执行任何检查项、不输出未处理的回溯。"""
    monkeypatch.setenv(smoke.ENV_NAME_SMOKE_JWT_SECRET, secrets.token_hex(32))
    with _FaultServer("garbage-status") as faulty:
        code = smoke.main(["--ext", faulty.base])
    captured = capsys.readouterr()
    assert code == smoke.EXIT_UNREACHABLE == 2
    assert "连不上" in captured.err and "BadStatusLine" in captured.err
    assert "[通过]" not in captured.out and "[失败]" not in captured.out, "服务不可达时不得执行检查项"
    assert "Traceback" not in captured.out + captured.err


# ---------------------------------------------------------------------------
# 文档契约（F4 与验收问题 2）：运行期密钥写清来源与用法；启动行为与实测一致
# ---------------------------------------------------------------------------
def _module_docstring(path: Path) -> str:
    return ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""


def _readme_sim_section() -> str:
    """README 的「本机模拟启动与冒烟」一节（到下一个二级标题为止）。"""
    readme = (REPO_ROOT / "jty-extensions" / "README.md").read_text(encoding="utf-8")
    start = readme.index("## 本机模拟启动与冒烟")
    return readme[start:readme.index("\n## ", start + 1)]


def test_docs_explain_the_runtime_smoke_secret() -> None:
    """F4：冒烟脚本自带说明、一键脚本自带说明与 README 都写清 ``JTY_SMOKE_JWT_SECRET``
    的来源（一键脚本在运行期生成，同时交给扩展服务与冒烟）与用法（只经环境变量传递、不写死）。

    第一轮的用法示例 ``JTY_LOCAL_SIM=1 python scripts/smoke_ext_api.py --ext …`` 漏了密钥
    变量，照抄即退出码 2（验收问题 4）。这里断言：凡调用冒烟脚本的命令行示例都必须带上
    ``JTY_SMOKE_JWT_SECRET``。
    """
    documents = {
        "smoke_ext_api.py 模块文档": _module_docstring(SCRIPTS_DIR / "smoke_ext_api.py"),
        "run_local_smoke.py 模块文档": _module_docstring(SCRIPTS_DIR / "run_local_smoke.py"),
        "README「本机模拟启动与冒烟」": _readme_sim_section(),
    }
    for name, text in documents.items():
        assert "JTY_SMOKE_JWT_SECRET" in text and "BISHENG_JWT_SECRET" in text, name
        assert "run_local_smoke.py" in text and "运行期" in text, f"{name}：未写明密钥由一键脚本在运行期生成"
        assert "不在任何地方写死" in text, f"{name}：未写明密钥不写死"
        assert "命令行" in text, f"{name}：未写明密钥不进命令行参数"
        # 文档里不得出现「像密钥的字面值」
        assert re.search(r"JTY_SMOKE_JWT_SECRET=[A-Za-z0-9_\-+/=]{8,}", text) is None, name
        for line in text.splitlines():
            if "scripts/smoke_ext_api.py" in line and "--ext" in line:
                assert "JTY_SMOKE_JWT_SECRET" in line, f"{name}：调用冒烟脚本的示例漏了密钥变量：{line}"


def test_docs_match_actual_startup_behaviour() -> None:
    """验收问题 2：原文档称不设开关时「模块级应用对象为 None，无法启动」，实测却是照常启动、
    监听端口、请求全 500。修复后模块级 ``app`` 是惰性入口，不设开关时在绑定端口之前拒绝
    启动（行为由 ``test_uvicorn_entry_refuses_to_start_without_flag`` 实测）；文档须与之一致，
    不得再出现那句不实表述。
    """
    readme_section = _readme_sim_section()
    assert "应用对象为 `None`" not in readme_section
    assert "不监听任何端口" in readme_section and "退出码 3" in readme_section
    local_sim_doc = _module_docstring(APP_DIR / "local_sim.py")
    assert "``app`` 为 ``None``" not in local_sim_doc
    assert "不监听任何端口" in local_sim_doc and "退出码 3" in local_sim_doc
    assert "没有任何副作用" in local_sim_doc
