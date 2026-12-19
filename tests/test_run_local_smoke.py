# -*- coding: utf-8 -*-
"""tests/test_run_local_smoke.py —— 一键启动与守卫脚本用例（批次 20261210-2100-deploy-smoke · 分支 C）。

被测（均以唯一模块名加载）：

- ``scripts/run_local_smoke.py``（契约 K5）；
- ``scripts/check_ext_only_new.py``（契约 K9 / 验收命令 C4）。

覆盖：

- **检查模式端到端**：以独立子进程真实运行 ``run_local_smoke.py --check``（临时端口），
  断言退出码 0、输出含入口地址与冒烟结论、且冒烟逐项输出未被丢失；结束后两个端口均无残留监听；
- **端口被占**：启动前即报，退出码 2，不拉起任何子进程；
- **网关模拟器缺失**：带 ``--with-gateway`` 而脚本不存在时给出清晰提示，退出码 2（不静默跳过）；
- **验签密钥只生成一次**：``build_env`` 返回的环境与返回值是同一个密钥，长度恰为 64；
- **密钥不进命令行**：传给子进程的参数列表里不含任何密钥；
- **守卫脚本双向**：只有新增文件 → 0；出现既有文件 → 1；受保护目录之外不误伤；坏基线 → 2；
- **收集顺序无关（回归）**：以独立子进程在「外部开关未设 / 为 1」两种环境下单独运行本文件；
- **就绪探测读干净响应体**（回归，第三轮）：``wait_ready`` 读完响应体再关闭连接（不读就关会让服务端
  在关闭回调里遇到复位）；检查模式的扩展服务日志里不得出现未处理的回调异常或回溯。

数据与安全纪律：密钥由被测脚本运行期生成，本文件不构造任何密钥字面量；子进程日志落
``tmp_path``（pytest 管理，不进仓库）；所有服务只绑回环地址。

环境纪律（结果不得依赖外部环境变量与收集顺序）：本文件拉起的每个子进程，环境一律从
「剔除 ``JTY_*`` / ``BISHENG_*``」的干净环境出发——被测脚本自己生成并注入所需的全部
变量，外壳里导出过什么都不该影响结果。

导入纪律：被测脚本以 ``spec_from_file_location`` + 唯一模块名加载。守卫脚本的判定
依赖真实 Git 对象库（只读查询，不改动工作区）。
"""

from __future__ import annotations

import importlib.util
import os
import socket
import subprocess
import sys
import threading
import time
import types
from pathlib import Path
from typing import Any

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
_RUNNER_MODULE_NAME = "jty_run_local_smoke_script"
_GUARD_MODULE_NAME = "jty_check_ext_only_new_script"

#: 检查模式子进程超时秒数（经验阈值；调参入口即本常量，回退路径为改回 180）。
#: 依据：2026-12-11 实测 ``--check`` 全流程约 15 秒（两次服务就绪 + 一轮冒烟）。
CHECK_TIMEOUT_SECONDS = 180

#: 回归用例的外部开关取值：「未设」是普通情形；「=1」是第一轮被打回时外壳里的外部环境
_EXTERNAL_FLAGS: list[str | None] = [None, "1"]


def _flag_id(flag: str | None) -> str:
    return "外部开关未设" if flag is None else f"外部开关={flag}"


def _child_env() -> dict[str, str]:
    """子进程环境：剔除继承来的全部 ``JTY_*`` / ``BISHENG_*``（被测脚本自己会生成并注入所需变量）。"""
    env = {key: value for key, value in os.environ.items() if not key.startswith(("JTY_", "BISHENG_"))}
    env["PYTHONUTF8"] = "1"
    return env


def _load(name: str, path: Path) -> types.ModuleType:
    cached = sys.modules.get(name)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(name, str(path))
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _two_free_ports() -> tuple[int, int]:
    """取两个当前空闲、彼此不同的回环端口。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as first:
        first.bind(("127.0.0.1", 0))
        port_a = int(first.getsockname()[1])
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as second:
        second.bind(("127.0.0.1", 0))
        port_b = int(second.getsockname()[1])
    while port_b == port_a:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as third:
            third.bind(("127.0.0.1", 0))
            port_b = int(third.getsockname()[1])
    return port_a, port_b


def _listening(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", port)) == 0


def _run_script(args: list[str], cwd: Path, timeout: float = CHECK_TIMEOUT_SECONDS) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 - 参数列表形态，无 shell
        [sys.executable, *args],
        cwd=str(cwd),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=timeout,
        env=_child_env(),
    )


@pytest.fixture(scope="module")
def runner() -> types.ModuleType:
    return _load(_RUNNER_MODULE_NAME, SCRIPTS_DIR / "run_local_smoke.py")


@pytest.fixture(scope="module")
def guard() -> types.ModuleType:
    return _load(_GUARD_MODULE_NAME, SCRIPTS_DIR / "check_ext_only_new.py")


# ---------------------------------------------------------------------------
# 检查模式：端到端（独立子进程）
# ---------------------------------------------------------------------------
def test_check_mode_end_to_end(tmp_path: Path) -> None:
    """``--check``：起服务 → 跑冒烟 → 关闭；退出码 0，冒烟逐项输出完整，无残留监听。"""
    ext_port, member_port = _two_free_ports()
    completed = _run_script(
        [
            str(SCRIPTS_DIR / "run_local_smoke.py"), "--check",
            "--ext-port", str(ext_port), "--member-port", str(member_port),
            "--log-dir", str(tmp_path / "logs"),
        ],
        cwd=REPO_ROOT,
    )
    output = completed.stdout.decode("utf-8", "replace")
    assert completed.returncode == 0, output
    # 入口地址
    assert f"http://127.0.0.1:{ext_port}/healthz" in output
    assert f"http://127.0.0.1:{member_port}/healthz" in output
    # 冒烟逐项输出未被丢失（不是只有一句结论）
    assert "—— 接口冒烟 ——" in output
    assert "[失败]" not in output
    assert output.count("[通过]") >= 40, "冒烟逐项输出应被完整转发"
    assert "冒烟结果：通过" in output
    # 输出不含任何密钥（验签密钥 / 模型代理密钥均不得出现）
    import re

    assert re.search(r"(?i)(secret|api[_-]?key|token)\s*[=:]\s*[0-9a-f]{16,}", output) is None
    # 结束后子进程已全部关闭
    assert not _listening(ext_port)
    assert not _listening(member_port)
    # 服务子进程日志里不得出现未处理的回调异常或回溯：冒烟全过说明没有任何请求处理出错，日志里
    # 就不该有回溯（就绪探测不读响应体的旧写法曾让服务端偶发一条 ConnectionResetError 回调异常，
    # 见 ``wait_ready`` 的说明）
    service_log = (tmp_path / "logs" / "jty_extensions.log").read_text(encoding="utf-8", errors="replace")
    assert "Exception in callback" not in service_log, service_log[-2000:]
    assert "Traceback" not in service_log, service_log[-2000:]


def test_port_in_use_is_reported_before_start(tmp_path: Path) -> None:
    """端口被占：启动前即报，退出码 2。"""
    ext_port, member_port = _two_free_ports()
    holder = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    holder.bind(("127.0.0.1", member_port))
    holder.listen(1)
    try:
        completed = _run_script(
            [
                str(SCRIPTS_DIR / "run_local_smoke.py"), "--check",
                "--ext-port", str(ext_port), "--member-port", str(member_port),
                "--log-dir", str(tmp_path / "logs"),
            ],
            cwd=REPO_ROOT,
            timeout=60,
        )
    finally:
        holder.close()
    output = completed.stdout.decode("utf-8", "replace")
    assert completed.returncode == 2
    assert "端口已被占用" in output
    # 未拉起扩展服务
    assert not _listening(ext_port)


def test_with_gateway_missing_script_is_reported(tmp_path: Path) -> None:
    """``--with-gateway`` 而网关模拟器脚本不存在：清晰提示 + 退出码 2，不静默跳过。"""
    if (SCRIPTS_DIR / "gateway_sim.py").is_file():
        pytest.skip("网关模拟器脚本已存在（另一分支已合入），本用例的「缺失」前提不成立")
    ext_port, member_port = _two_free_ports()
    completed = _run_script(
        [
            str(SCRIPTS_DIR / "run_local_smoke.py"), "--check", "--with-gateway",
            "--ext-port", str(ext_port), "--member-port", str(member_port),
            "--log-dir", str(tmp_path / "logs"),
        ],
        cwd=REPO_ROOT,
        timeout=60,
    )
    output = completed.stdout.decode("utf-8", "replace")
    assert completed.returncode == 2
    assert "未找到网关模拟器" in output
    assert "gateway_sim.py" in output
    assert not _listening(ext_port)
    assert not _listening(member_port)


# ---------------------------------------------------------------------------
# 密钥处理（单元级）
# ---------------------------------------------------------------------------
def test_build_env_returns_single_shared_secret(runner: types.ModuleType) -> None:
    """``build_env`` 写进环境的验签密钥与返回值是同一个，长度恰为 64。"""
    env, jwt_secret = runner.build_env(18091)
    assert env[runner.ENV_NAME_EXT_JWT] == jwt_secret
    assert len(jwt_secret) == 64
    assert env[runner.ENV_NAME_LOCAL_SIM] == "1"
    assert env[runner.ENV_NAME_MEMBER_BACKEND_URL] == "http://127.0.0.1:18091"
    assert env[runner.ENV_NAME_MODEL_BASE_URL].endswith(".invalid/v1")
    assert len(env[runner.ENV_NAME_MODEL_KEY]) >= 16


def test_build_env_secret_is_random_per_call(runner: types.ModuleType) -> None:
    """两次构造得到不同的密钥（不是写死的常量）。"""
    _, first = runner.build_env(18091)
    _, second = runner.build_env(18091)
    assert first != second


def test_gateway_command_has_no_secret(runner: types.ModuleType) -> None:
    """传给网关模拟器的参数里不含任何密钥。"""
    args = runner.gateway_command(8443, 8090, "", "")
    joined = " ".join(args)
    assert "--ext" in args and "http://127.0.0.1:8090" in joined
    for name in (runner.ENV_NAME_EXT_JWT, runner.ENV_NAME_MODEL_KEY):
        assert name not in joined


def test_bind_host_is_loopback(runner: types.ModuleType, guard: types.ModuleType) -> None:
    assert runner.BIND_HOST == "127.0.0.1"
    assert runner.DEFAULT_EXT_PORT == 8090


# ---------------------------------------------------------------------------
# 守卫脚本：双向（只许新增）
# ---------------------------------------------------------------------------
def _guard(stdin_text: str, *extra: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(  # noqa: S603 - 参数列表形态，无 shell
        [sys.executable, str(SCRIPTS_DIR / "check_ext_only_new.py"), *extra],
        cwd=str(REPO_ROOT),
        input=stdin_text.encode("utf-8"),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=60,
        env=_child_env(),
    )


def test_guard_passes_when_only_new_files() -> None:
    """只出现新增文件（基线中不存在）→ 0。"""
    completed = _guard("jty-extensions/app/local_sim.py\n")
    assert completed.returncode == 0
    assert "[通过]" in completed.stdout.decode("utf-8", "replace")


def test_guard_blocks_modified_existing_file() -> None:
    """出现既有文件（基线中已存在）→ 1，并点名该文件。"""
    completed = _guard("jty-extensions/app/local_sim.py\njty-extensions/app/main.py\n")
    output = completed.stdout.decode("utf-8", "replace")
    assert completed.returncode == 1
    assert "jty-extensions/app/main.py" in output
    assert "local_sim.py" not in output.split("[失败]")[-1]


def test_guard_blocks_nested_existing_file() -> None:
    completed = _guard("jty-extensions/app/core/auth.py\n")
    assert completed.returncode == 1


def test_guard_ignores_paths_outside_protected_dir() -> None:
    """受保护目录之外的路径不归本守卫管（含前缀相似但不同的目录）。"""
    completed = _guard("jty-extensions/README.md\nscripts/phase0_audit.py\njty-extensions/appx/main.py\n")
    assert completed.returncode == 0


def test_guard_normalizes_separators() -> None:
    """反斜杠与 ``./`` 前缀的写法同样能识别出既有文件（原始字符串，反斜杠不被转义）。"""
    completed = _guard(r".\jty-extensions\app\main.py" + "\n")
    assert completed.returncode == 1


def test_guard_rejects_unresolvable_base() -> None:
    """基线提交无法解析 → 2（Fail-Closed：无法判定「既有」时不放行）。"""
    completed = _guard("jty-extensions/app/local_sim.py\n", "--base", "0000000000000000000000000000000000000000")
    assert completed.returncode == 2


def test_guard_accepts_empty_input() -> None:
    completed = _guard("")
    assert completed.returncode == 0


def test_guard_functions_directly(guard: types.ModuleType) -> None:
    """直接调用判定函数：结果与子进程形态一致。"""
    assert guard.check(["jty-extensions/app/local_sim.py"], guard.DEFAULT_BASE, REPO_ROOT) == []
    assert guard.check(["jty-extensions/app/main.py"], guard.DEFAULT_BASE, REPO_ROOT) == [
        "jty-extensions/app/main.py"
    ]
    assert guard.normalize(r".\jty-extensions\app\main.py") == "jty-extensions/app/main.py"


# ---------------------------------------------------------------------------
# 回归（第三轮）：就绪探测读干净响应体
#
# 背景：``wait_ready`` 原先只看状态码就关闭连接。``urllib`` 每次请求都带 ``Connection: close``，服务端
# 写完响应就关闭连接；不读响应体的关闭会赶在服务端发出最后一段响应的同一瞬间发生，服务端在关闭回调
# 里遇到对端的复位（Windows 事件循环下即 ``ConnectionResetError``，服务日志里出现一条未处理的回调
# 异常）。成因与证据见 ``_branch_products/attempt-3_diary.md`` §2~§4。
# ---------------------------------------------------------------------------
#: 探针服务发出响应头之后隔多久才发响应体（要明显短于 ``wait_ready`` 单次请求 1 秒的超时）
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


def test_wait_ready_reads_the_body_before_closing(runner: types.ModuleType) -> None:
    """就绪探测必须读完响应体再关闭连接。

    探针服务先发响应头、隔 0.2 秒再发响应体：只看状态码的探测会在响应体到达之前就关闭连接，
    稍后到达的响应体被它以复位回绝，探针服务读到的是 ``ConnectionResetError``；读完响应体再关，
    探针服务读到的是正常的结束标记。
    """
    with _DelayedBodyProbe() as probe:
        assert runner.wait_ready(f"{probe.base}/healthz", None, 5.0) is None
    assert probe.failure is None, probe.failure
    assert probe.outcome == _CLOSED_AFTER_READING, probe.outcome


# ---------------------------------------------------------------------------
# 回归（F1-②）：本文件单独运行也通过，且与外部开关无关
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("external_flag", _EXTERNAL_FLAGS, ids=_flag_id)
def test_this_file_alone_passes_in_a_fresh_process(external_flag: str | None) -> None:
    """回归（F1-②）：本文件**单独运行**时通过，且与外部环境里有没有 ``JTY_LOCAL_SIM`` 无关。

    子进程是全新的解释器：没有别的测试文件先跑过。只挑两条各走一个被测模块的纯用例
    （一键脚本的环境构造、守卫脚本的判定函数）；它们不是本用例，故不会递归。
    本文件的端到端用例本身就是以独立子进程运行被测脚本的，天然与收集顺序无关。
    """
    env = _child_env()
    if external_flag is not None:
        env["JTY_LOCAL_SIM"] = external_flag
    completed = subprocess.run(  # noqa: S603 - 参数列表形态，无 shell
        [
            sys.executable, "-m", "pytest", "tests/test_run_local_smoke.py",
            "-q", "-p", "no:cacheprovider",
            "-k", "test_build_env_returns_single_shared_secret or test_guard_functions_directly",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=CHECK_TIMEOUT_SECONDS,
    )
    output = completed.stdout.decode("utf-8", "replace")
    assert completed.returncode == 0, output
    assert "2 passed" in output, output
