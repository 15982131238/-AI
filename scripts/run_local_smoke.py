#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/run_local_smoke.py —— 本机模拟环境一键启动（批次 20261210-2100-deploy-smoke · 分支 C · 契约 K5）。

在本机依次拉起：

1. **模拟账号后端**（``scripts/member_backend_sim.py``，只绑 ``127.0.0.1``）；
2. **扩展服务（模拟模式）**（``uvicorn --factory app.local_sim:build_sim_app``：显式调用
   工厂构造应用，只绑 ``127.0.0.1``）；
3. 可选：**网关模拟器**（``scripts/gateway_sim.py``，仅当带 ``--with-gateway`` 且该文件
   存在时；该脚本由另一分支提供，本脚本不重复实现）。

并打印各入口地址。

参数：

- ``--check``：启动后自动运行接口冒烟（``scripts/smoke_ext_api.py``），**以退出码
  反映冒烟结果**，结束后关闭自己启动的全部进程；
- ``--with-gateway``：额外拉起网关模拟器。``scripts/gateway_sim.py`` 不存在时给出
  清晰提示并返回非 0（不静默跳过——否则使用者会以为网关已启动）；
- ``--gateway-port`` / ``--backend`` / ``--static-root``：传给网关模拟器的参数
  （``--ext`` 与 ``--apps-dist`` 由本脚本自行给出）。

不带 ``--check`` 时为「常驻」模式：打印入口地址后持续运行，直到用户按
``Ctrl+C``；退出时同样关闭自己启动的全部进程。

安全边界（红线 7）：

- 扩展服务需要的模型代理密钥与登录态验签密钥一律在**运行期用 ``secrets`` 生成**，
  只写进子进程的环境变量；不落盘、不打印、不进命令行参数；
- **运行期密钥 ``JTY_SMOKE_JWT_SECRET`` 的来源与用法**：验签密钥由本脚本在运行期
  生成**一次**（恰 64 位），同一个值交给两个子进程——扩展服务的
  ``BISHENG_JWT_SECRET`` 与冒烟脚本的 ``JTY_SMOKE_JWT_SECRET``。冒烟用它签发登录
  令牌，扩展服务用同一个值验签，两边一致冒烟才过得去。它只经子进程的环境变量传递，
  **不在任何地方写死**；每次启动重新生成，启动结束即失效；
- 模拟开关 ``JTY_LOCAL_SIM`` 由本脚本自己置为 ``1``，不受外壳环境影响；
- 上游模型地址使用 RFC 2606 保留域占位（``example.invalid``），请求发不出去，
  模拟环境**不会产生任何真实模型调用**（红线 8）；
- 所有子进程只绑定回环地址。

退出码：``0`` 正常停止或冒烟全通过；``1`` 冒烟有失败；``2`` 用法错误 / 端口被占 /
网关模拟器缺失；``3`` 有子进程启动失败。

用法::

    python scripts/run_local_smoke.py                  # 常驻，打印入口地址
    python scripts/run_local_smoke.py --check          # 起服务 → 冒烟 → 关闭，退出码反映结果
    python scripts/run_local_smoke.py --check --with-gateway
"""

from __future__ import annotations

import argparse
import os
import secrets
import subprocess
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = REPO_ROOT / "scripts"
EXT_DIR = REPO_ROOT / "jty-extensions"

#: 只绑定回环地址（契约 K10）
BIND_HOST = "127.0.0.1"
#: 各服务缺省端口
DEFAULT_EXT_PORT = 8090
DEFAULT_MEMBER_PORT = 8091
DEFAULT_GATEWAY_PORT = 8443
#: 服务就绪等待上限秒数（经验阈值；调参入口即 ``--ready-timeout`` 参数与本常量，回退路径为改回 40）
DEFAULT_READY_TIMEOUT_SECONDS = 40.0
#: 就绪轮询间隔秒数（经验阈值；回退路径为改回 0.25）
READY_POLL_INTERVAL_SECONDS = 0.25
#: 模型上游占位地址（RFC 2606 保留域，绝不触网）
PLACEHOLDER_UPSTREAM = "https://example.invalid/v1"

#: 子进程环境变量名（均为「名字字符串」，非任何密钥本体）
ENV_NAME_LOCAL_SIM = "JTY_LOCAL_SIM"
ENV_NAME_MEMBER_BACKEND_URL = "JTY_LOCAL_MEMBER_BACKEND_URL"
ENV_NAME_SMOKE_JWT_SECRET = "JTY_SMOKE_JWT_SECRET"
#: 扩展服务读取验签密钥的环境变量名（与 core/auth.py 一致）
ENV_NAME_EXT_JWT = "BISHENG_JWT_SECRET"
ENV_NAME_MODEL_BASE_URL = "JTY_MODEL_UPSTREAM_BASE_URL"
ENV_NAME_MODEL_KEY = "JTY_MODEL_API_KEY"
ENV_NAME_MODEL_PROFILE = "JTY_MODEL_UPSTREAM_PROFILE"

EXIT_OK = 0
EXIT_SMOKE_FAILED = 1
EXIT_USAGE = 2
EXIT_SPAWN_FAILED = 3


# ---------------------------------------------------------------------------
# 端口与进程管理
# ---------------------------------------------------------------------------
def port_in_use(port: int) -> bool:
    """回环地址上的端口是否已被占用。"""
    import socket

    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        probe.settimeout(0.5)
        return probe.connect_ex((BIND_HOST, port)) == 0


def wait_ready(url: str, process: subprocess.Popen[bytes] | None, timeout: float) -> str | None:
    """轮询健康探针直到可用；返回失败原因（``None`` 表示已就绪）。

    子进程在等待期间退出时立即返回「进程已退出」，不再空等。

    读完响应体再关闭连接。``urllib`` 每次请求都带 ``Connection: close``，服务端写完响应就关闭连接；
    只看状态码、不读响应体就关闭，会赶在服务端发出最后一段响应的同一瞬间关套接字，服务端在关闭
    回调里遇到对端的复位（Windows 事件循环下即 ``ConnectionResetError``，服务日志里会出现一条
    未处理的回调异常）。读干净响应体就没有这个竞争。
    """
    deadline = time.monotonic() + timeout
    last = "尚未探测"
    while time.monotonic() < deadline:
        if process is not None and process.poll() is not None:
            return f"进程在就绪前已退出（退出码 {process.returncode}），详见其日志文件"
        try:
            # nosec B310 - 地址由本脚本以 BIND_HOST 常量拼接（http://127.0.0.1:<端口>/healthz），不接受外部地址
            with urllib.request.urlopen(url, timeout=1.0) as response:  # nosec B310
                if response.status == 200:
                    response.read()
                    return None
            last = "健康探针返回非 200"
        except (urllib.error.URLError, OSError) as exc:
            last = type(exc).__name__
        time.sleep(READY_POLL_INTERVAL_SECONDS)
    return f"在 {timeout:g} 秒内未就绪（最后一次：{last}）"


@dataclass
class _Child:
    """本脚本启动的一个子进程（``log_file`` 为本进程持有的日志句柄）。"""

    name: str
    process: subprocess.Popen[bytes]
    log_path: Path
    log_file: Any


class ProcessGroup:
    """只管理**自己启动的**子进程；停止时逐个点名处理，不做任何通配操作。"""

    def __init__(self, log_dir: Path) -> None:
        self._log_dir = log_dir
        self.children: list[_Child] = []

    def spawn(self, name: str, args: list[str], env: dict[str, str]) -> _Child:
        """启动一个子进程，stdout/stderr 重定向到日志文件（不使用 shell）。"""
        self._log_dir.mkdir(parents=True, exist_ok=True)
        log_path = self._log_dir / f"{name}.log"
        log_file = open(log_path, "w", encoding="utf-8")  # noqa: SIM115 - 生命周期由 stop_all 管理
        try:
            process = subprocess.Popen(  # noqa: S603 - 参数列表形态，无 shell
                [sys.executable, *args],
                cwd=str(REPO_ROOT),
                env=env,
                stdout=log_file,
                stderr=subprocess.STDOUT,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError as exc:
            log_file.close()
            raise RuntimeError(f"无法启动 {name}：{exc}") from exc
        child = _Child(name=name, process=process, log_path=log_path, log_file=log_file)
        self.children.append(child)
        return child

    def stop_all(self) -> None:
        """停止全部自己启动的子进程：先 terminate，超时再 kill；逐个点名。"""
        for child in self.children:
            if child.process.poll() is None:
                child.process.terminate()
        for child in self.children:
            try:
                child.process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                child.process.kill()
                child.process.wait(timeout=10)
            if not child.log_file.closed:
                child.log_file.close()


# ---------------------------------------------------------------------------
# 环境与启动
# ---------------------------------------------------------------------------
def build_env(member_port: int) -> tuple[dict[str, str], str]:
    """构造扩展服务（模拟模式）的环境变量，返回 ``(环境, 验签密钥)``。

    验签密钥运行期生成（恰 64 位），**由调用方转交给冒烟**（经环境变量），保证
    冒烟签发的令牌能被扩展服务验签；本函数不落盘、不打印任何密钥。
    """
    env = dict(os.environ)
    jwt_secret = secrets.token_hex(32)
    env["PYTHONUTF8"] = "1"
    env[ENV_NAME_LOCAL_SIM] = "1"
    env[ENV_NAME_MEMBER_BACKEND_URL] = f"http://{BIND_HOST}:{member_port}"
    env[ENV_NAME_MODEL_BASE_URL] = PLACEHOLDER_UPSTREAM
    env[ENV_NAME_MODEL_KEY] = secrets.token_hex(24)
    env[ENV_NAME_MODEL_PROFILE] = "responses"
    env[ENV_NAME_EXT_JWT] = jwt_secret
    return env, jwt_secret


def gateway_script_path() -> Path:
    return SCRIPTS_DIR / "gateway_sim.py"


def gateway_command(
    gateway_port: int, ext_port: int, backend: str, static_root: str
) -> list[str]:
    """网关模拟器的启动参数（该脚本由另一分支提供；参数名以其 ``--help`` 为准）。"""
    args = [
        str(gateway_script_path()),
        "--port",
        str(gateway_port),
        "--ext",
        f"http://{BIND_HOST}:{ext_port}",
        "--apps-dist",
        str(REPO_ROOT / "deploy" / "apps-dist"),
    ]
    if backend:
        args += ["--backend", backend]
    if static_root:
        args += ["--static-root", static_root]
    return args


def run_smoke(ext_port: int, jwt_secret: str) -> int:
    """运行接口冒烟子进程，**原样转发其逐项输出**，返回其真实退出码。

    冒烟输出经管道由本进程转发到自己的 stdout：Windows 上带 ``CREATE_NO_WINDOW``
    的子进程不继承控制台标准句柄，直接继承会让冒烟明细丢失，只剩一句没有依据的
    「冒烟结果」。密钥经环境变量传递，不进命令行。
    """
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    env[ENV_NAME_SMOKE_JWT_SECRET] = jwt_secret
    completed = subprocess.run(  # noqa: S603 - 参数列表形态，无 shell
        [
            sys.executable,
            str(SCRIPTS_DIR / "smoke_ext_api.py"),
            "--ext",
            f"http://{BIND_HOST}:{ext_port}",
        ],
        cwd=str(REPO_ROOT),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    print("—— 接口冒烟 ——", flush=True)
    for line in completed.stdout.splitlines():
        print(line.decode("utf-8", "replace"), flush=True)
    return completed.returncode


def print_entries(ext_port: int, member_port: int, gateway_port: int | None) -> None:
    """打印各入口地址（不含任何密钥）。"""
    print("=" * 62, flush=True)
    print("本机模拟环境入口（只绑定回环地址，全部为合成数据）", flush=True)
    print(f"  扩展服务（模拟模式）  http://{BIND_HOST}:{ext_port}/healthz", flush=True)
    print(f"  模拟账号后端          http://{BIND_HOST}:{member_port}/healthz", flush=True)
    print(f"  成员接口              http://{BIND_HOST}:{ext_port}/v1/admin/members/members", flush=True)
    print(f"  问数校验              http://{BIND_HOST}:{ext_port}/v1/smart-query/validate", flush=True)
    if gateway_port is not None:
        print(f"  网关模拟器            http://{BIND_HOST}:{gateway_port}/", flush=True)
    print("=" * 62, flush=True)


def main(argv: list[str] | None = None) -> int:
    """命令行入口；返回退出码（0 / 1 / 2 / 3，含义见模块文档）。"""
    parser = argparse.ArgumentParser(
        prog="run_local_smoke.py", description="本机模拟环境一键启动（扩展服务 + 模拟账号后端）"
    )
    parser.add_argument("--ext-port", type=int, default=DEFAULT_EXT_PORT, help="扩展服务端口")
    parser.add_argument("--member-port", type=int, default=DEFAULT_MEMBER_PORT, help="模拟账号后端端口")
    parser.add_argument("--gateway-port", type=int, default=DEFAULT_GATEWAY_PORT, help="网关模拟器端口")
    parser.add_argument("--backend", default="", help="传给网关模拟器的模拟基座后端地址")
    parser.add_argument("--static-root", default="", help="传给网关模拟器的基座双前端构建产物根目录")
    parser.add_argument("--check", action="store_true", help="启动后自动运行接口冒烟并以退出码反映结果")
    parser.add_argument("--with-gateway", action="store_true", help="额外拉起网关模拟器（scripts/gateway_sim.py）")
    parser.add_argument(
        "--ready-timeout", type=float, default=DEFAULT_READY_TIMEOUT_SECONDS,
        help="等待各服务就绪的上限秒数",
    )
    parser.add_argument("--log-dir", default="", help="子进程日志目录（默认：系统临时目录下的新建目录）")
    args = parser.parse_args(argv)

    # -- 端口占用检查（启动前即报，不等到超时）--------------------------------
    wanted = [("扩展服务", args.ext_port), ("模拟账号后端", args.member_port)]
    if args.with_gateway:
        wanted.append(("网关模拟器", args.gateway_port))
    busy = [f"{name}端口 {port}" for name, port in wanted if port_in_use(port)]
    if busy:
        print("[失败] 端口已被占用：" + "、".join(busy) + "。请换端口或先停止占用进程。", file=sys.stderr, flush=True)
        return EXIT_USAGE

    # -- 网关模拟器：仅在显式要求且文件存在时才拉起 ---------------------------
    use_gateway = False
    if args.with_gateway:
        if not gateway_script_path().is_file():
            print(
                f"[失败] 未找到网关模拟器 {gateway_script_path()}。",
                file=sys.stderr,
                flush=True,
            )
            print(
                "该脚本由另一分支提供（契约 K4）。请先合入该分支，或去掉 --with-gateway 只启动扩展服务与模拟账号后端。",
                file=sys.stderr,
                flush=True,
            )
            return EXIT_USAGE
        use_gateway = True

    if args.log_dir:
        log_dir = Path(args.log_dir)
    else:
        import tempfile

        log_dir = Path(tempfile.mkdtemp(prefix="jty_extsmoke_"))
    group = ProcessGroup(log_dir)
    ext_port, member_port = args.ext_port, args.member_port
    # 验签密钥运行期生成一次：写进扩展服务子进程环境，并原样转交冒烟
    ext_env, jwt_secret = build_env(member_port)
    try:
        # 1) 模拟账号后端
        try:
            member = group.spawn(
                "member_backend_sim",
                [str(SCRIPTS_DIR / "member_backend_sim.py"), "--port", str(member_port)],
                dict(os.environ, PYTHONUTF8="1"),
            )
        except RuntimeError as exc:
            print(f"[失败] {exc}", file=sys.stderr, flush=True)
            return EXIT_SPAWN_FAILED
        reason = wait_ready(f"http://{BIND_HOST}:{member_port}/healthz", member.process, args.ready_timeout)
        if reason is not None:
            print(f"[失败] 模拟账号后端未能就绪：{reason}（日志：{member.log_path}）", file=sys.stderr, flush=True)
            return EXIT_SPAWN_FAILED

        # 2) 扩展服务（模拟模式）
        try:
            ext = group.spawn(
                "jty_extensions",
                [
                    # 显式调用工厂：应用在 uvicorn 加载配置时由 build_sim_app() 构造。
                    # 加载 app.local_sim 模块本身没有任何副作用（不读环境、不构造应用）。
                    "-m", "uvicorn", "--factory", "app.local_sim:build_sim_app",
                    "--host", BIND_HOST, "--port", str(ext_port),
                    "--app-dir", str(EXT_DIR),
                ],
                ext_env,
            )
        except RuntimeError as exc:
            print(f"[失败] {exc}", file=sys.stderr, flush=True)
            return EXIT_SPAWN_FAILED
        reason = wait_ready(f"http://{BIND_HOST}:{ext_port}/healthz", ext.process, args.ready_timeout)
        if reason is not None:
            print(f"[失败] 扩展服务未能就绪：{reason}（日志：{ext.log_path}）", file=sys.stderr, flush=True)
            return EXIT_SPAWN_FAILED

        # 3) 网关模拟器（可选）
        shown_gateway_port: int | None = None
        if use_gateway:
            try:
                gateway = group.spawn(
                    "gateway_sim",
                    gateway_command(args.gateway_port, ext_port, args.backend, args.static_root),
                    dict(os.environ, PYTHONUTF8="1"),
                )
            except RuntimeError as exc:
                print(f"[失败] {exc}", file=sys.stderr, flush=True)
                return EXIT_SPAWN_FAILED
            shown_gateway_port = args.gateway_port
            print(
                f"网关模拟器已拉起（PID {gateway.process.pid}，日志：{gateway.log_path}）",
                flush=True,
            )

        print_entries(ext_port, member_port, shown_gateway_port)
        print(f"子进程日志目录：{log_dir}", flush=True)

        if not args.check:
            # 常驻模式：等待 Ctrl+C
            print("常驻运行中，按 Ctrl+C 停止。", flush=True)
            while True:
                time.sleep(3600)
        code = run_smoke(ext_port, jwt_secret)
        print("冒烟结果：通过" if code == 0 else f"冒烟结果：未通过（冒烟退出码 {code}）", flush=True)
        return EXIT_OK if code == 0 else EXIT_SMOKE_FAILED
    except KeyboardInterrupt:
        print("收到中断，正在停止本脚本启动的进程……", flush=True)
        return EXIT_OK
    finally:
        group.stop_all()


if __name__ == "__main__":
    sys.exit(main())
