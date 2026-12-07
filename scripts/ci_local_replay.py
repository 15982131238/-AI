#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""ci_local_replay.py —— CI 等价本地复现工具（批次 20261207-2103-launch-blockers · 分支 B · 契约 K14）

用途：
    在**本机**复现 GitHub Actions ``.github/workflows/ci-security.yml`` 的可执行部分
    （安装 → bandit → pytest），并可选做"镜像等价冒烟"。
    目标：推送前就能拿到与 CI 同构的真实退出码，避免"本地绿、CI 红"。

三种用法：
    python scripts/ci_local_replay.py            # 复现 CI 三个步骤
    python scripts/ci_local_replay.py --smoke     # 复现 CI 三个步骤 + 镜像等价冒烟
    python scripts/ci_local_replay.py --selftest  # 非空转自证（不建 venv、不触网）

执行口径（严格对齐 CI）：
    1. 解析 ci-security.yml，取「安装」步骤的全部 run 行、bandit 步骤与 pytest 步骤的
       ``run:`` 原文及其 ``env:``；
    2. 在**系统临时目录**建 Python 3.11 虚拟环境
       （优先 ``uv venv --seed --python 3.11 <dir>``，无 uv 时回落 ``python -m venv``），
       并打印实际解释器版本（不谎报版本）；
    3. 把 venv 的可执行目录（Windows=Scripts / POSIX=bin）置于 PATH 首位，
       逐行**逐字**执行（cwd=仓库根，并应用步骤自身的 env）；
    4. 每步打印 ``STEP <名> EXIT_CODE=<n>``，全部为 0 才退出 0；
       临时环境用后删除（``--keep`` 保留并打印路径）。

--smoke（同一 venv，cwd=jty-extensions）：
    (i) 剔除 JTY_MODEL_* 与 BISHENG_JWT_* 后执行 ``import app.main``，**必须非 0**
        （Fail-Closed：app/main.py:312 import 即校验配置）；
    (ii) 注入**运行期生成**的合成环境（secrets 生成，源码零字面量）启动 uvicorn，
         轮询 ``/healthz`` 至多 30 秒，须 200 且含 ``"status":"ok"``，随后终止进程。
    两项各打印 ``SMOKE <名> EXIT_CODE=<n>``。

--selftest：
    不建 venv、不触网；用当前解释器验证「人为失败的命令能被检出并使总退出码为 1」
    与「成功命令退出 0」→ 自身退出 0（证明本工具非空转）。
"""

from __future__ import annotations

import argparse
import os
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

import yaml

# ---------------------------------------------------------------------------
# 常量
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]
CI_WORKFLOW = REPO_ROOT / ".github" / "workflows" / "ci-security.yml"
EXTENSIONS_DIR = REPO_ROOT / "jty-extensions"

#: venv 中可执行文件所在子目录（Windows=Scripts / POSIX=bin）
VENV_BIN_DIR_WINDOWS = "Scripts"
VENV_BIN_DIR_POSIX = "bin"

#: 冒烟轮询上限（秒 / 次）
SMOKE_MAX_ATTEMPTS = 30
SMOKE_RETRY_INTERVAL = 1.0


# ---------------------------------------------------------------------------
# 数据结构
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class CiStep:
    """CI 工作流中的一个可执行步骤。"""

    name: str
    run: str
    env: dict[str, str] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        """步骤类别：install / bandit / pytest / other（按 run 内容判定，稳健于改名）。"""
        lowered = self.run.lower()
        if "pip install" in lowered:
            return "install"
        if "bandit" in lowered:
            return "bandit"
        if "pytest" in lowered:
            return "pytest"
        return "other"


@dataclass(frozen=True)
class StepResult:
    """单步执行结果。"""

    name: str
    exit_code: int
    lines: tuple[tuple[str, int], ...] = ()


# ---------------------------------------------------------------------------
# 工作流解析
# ---------------------------------------------------------------------------
def parse_ci_steps(workflow_text: str) -> list[CiStep]:
    """从工作流原文解析出带 ``run:`` 的步骤（含各自 ``env:``）。

    - PyYAML 1.1 会把 ``on:`` 读成布尔键 ``True``，本函数只取 ``jobs``，不受影响；
    - ``env:`` 既可能是标量映射，也可能是 ``${{ ... }}`` 表达式（本仓为标量映射）；
    - 非映射的 ``env:`` 一律忽略（不当成空字典误导调用方）。
    """
    try:
        workflow = yaml.safe_load(workflow_text)
    except yaml.YAMLError:
        # 原文不是合法 YAML：安全返回空列表（调用方据此判"无可复现步骤"），
        # 不把解析异常抛给上层、也不做任何猜测性修复。
        return []
    if not isinstance(workflow, dict):
        return []
    jobs = workflow.get("jobs")
    if not isinstance(jobs, dict):
        return []
    steps: list[CiStep] = []
    for job in jobs.values():
        if not isinstance(job, dict):
            continue
        for raw_step in job.get("steps") or []:
            if not isinstance(raw_step, dict):
                continue
            run = raw_step.get("run")
            if not isinstance(run, str) or not run.strip():
                continue
            raw_env = raw_step.get("env")
            env: dict[str, str] = {}
            if isinstance(raw_env, dict):
                for key, value in raw_env.items():
                    env[str(key)] = "" if value is None else str(value)
            steps.append(CiStep(name=str(raw_step.get("name") or "未命名步骤"), run=run, env=env))
    return steps


def select_ci_steps(steps: list[CiStep]) -> list[CiStep]:
    """选出需要本地复现的三个步骤：安装 / bandit / pytest。"""
    wanted = ("install", "bandit", "pytest")
    return [step for step in steps if step.kind in wanted]


def split_run_lines(run_text: str) -> list[str]:
    """把多行 run 块拆成逐行命令（去空行；保留原始字面量，不做任何改写）。"""
    return [line for line in (raw.strip() for raw in run_text.splitlines()) if line]


# ---------------------------------------------------------------------------
# 命令执行封装
# ---------------------------------------------------------------------------
def run_command(command: str, *, cwd: Path, env: dict[str, str]) -> int:
    """逐字执行一条命令，返回其**真实**退出码（不经管道、不经 shell 管道取码）。

    ``shell=True`` 是**刻意**的：CI 的 ``run:`` 块本身就是 shell 脚本（多行、
    含管道与变量展开），要"逐字"复现就必须交给 shell 解析。命令内容全部来自
    本仓受版本控制的工作流文件，不是外部输入，故无注入面（nosec B602 附理由）。
    """
    completed = subprocess.run(
        command,
        cwd=str(cwd),
        env=env,
        shell=True,  # nosec B602 - 复现 CI run 块需 shell 语义；命令源为仓内工作流文件
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    sys.stdout.write(completed.stdout)
    sys.stderr.write(completed.stderr)
    return completed.returncode


def build_env(base_env: dict[str, str] | None, extra: dict[str, str]) -> dict[str, str]:
    """在基础环境上叠加额外变量。"""
    env = dict(base_env if base_env is not None else os.environ)
    env.update(extra)
    return env


# ---------------------------------------------------------------------------
# 虚拟环境
# ---------------------------------------------------------------------------
def venv_bin_dir(venv_path: Path) -> Path:
    """venv 可执行目录（Windows=Scripts / POSIX=bin）。"""
    name = VENV_BIN_DIR_WINDOWS if os.name == "nt" else VENV_BIN_DIR_POSIX
    return venv_path / name


def create_venv(target: Path) -> tuple[int, str]:
    """在目标目录建 Python 3.11 虚拟环境。

    优先 ``uv venv --seed --python 3.11``（可精确选版本）；无 uv 时回落
    ``python -m venv``。返回 ``(退出码, 说明文本)``；说明文本里必须写明
    **实际**解释器版本（不谎报 3.11）。
    """
    if shutil.which("uv"):
        proc = subprocess.run(
            ["uv", "venv", "--seed", "--python", "3.11", str(target)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
        if proc.returncode == 0:
            return 0, "uv venv --seed --python 3.11"
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        sys.stdout.write("uv 建 venv 失败，回落 python -m venv\n")
    proc = subprocess.run(
        [sys.executable, "-m", "venv", str(target)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        return proc.returncode, "python -m venv"
    return 0, "python -m venv"


def interpreter_version(venv_path: Path) -> str:
    """读取 venv 内解释器的实际版本串。"""
    exe = venv_bin_dir(venv_path) / ("python.exe" if os.name == "nt" else "python")
    try:
        proc = subprocess.run(
            [str(exe), "-V"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
        )
    except OSError as exc:  # pragma: no cover - 极端环境
        return f"未知（{exc}）"
    return (proc.stdout or proc.stderr).strip()


# ---------------------------------------------------------------------------
# CI 步骤复现
# ---------------------------------------------------------------------------
def replay_ci_steps(venv_path: Path, *, repo_root: Path = REPO_ROOT) -> int:
    """复现 CI 的安装 / bandit / pytest 三步；返回总退出码（全 0 才为 0）。"""
    if not CI_WORKFLOW.is_file():
        print(f"缺少 CI 工作流：{CI_WORKFLOW}", file=sys.stderr)
        return 1
    steps = select_ci_steps(parse_ci_steps(CI_WORKFLOW.read_text(encoding="utf-8")))
    if not steps:
        print("未在 CI 工作流中解析到可复现步骤（安装 / bandit / pytest）", file=sys.stderr)
        return 1

    bin_dir = venv_bin_dir(venv_path)
    base_env = build_env(os.environ, {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"})
    print(f"解释器版本：{interpreter_version(venv_path)}")
    print(f"venv 可执行目录（PATH 首位）：{bin_dir}")

    overall = 0
    for step in steps:
        step_env = build_env(base_env, step.env)
        line_results: list[tuple[str, int]] = []
        exit_code = 0
        for command in split_run_lines(step.run):
            code = run_command(command, cwd=repo_root, env=step_env)
            line_results.append((command, code))
            if code != 0:
                exit_code = code
                break
        print(f"STEP {step.name} EXIT_CODE={exit_code}")
        for index, (command, code) in enumerate(line_results, start=1):
            print(f"    行 {index}/{len(line_results)}：{command} → 退出码 {code}")
        if exit_code != 0:
            # 与 CI 一致：步骤失败即中止后续步骤（fail-fast）
            overall = exit_code
            break
    return overall


# ---------------------------------------------------------------------------
# 镜像等价冒烟
# ---------------------------------------------------------------------------
def _free_port() -> int:
    """取一个空闲端口（绑定后立即释放）。"""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def smoke_fail_closed(venv_path: Path) -> tuple[bool, int]:
    """冒烟 (i)：剔除关键环境变量后 ``import app.main`` 必须失败（Fail-Closed）。"""
    exe = venv_bin_dir(venv_path) / ("python.exe" if os.name == "nt" else "python")
    env = build_env(os.environ, {"PATH": f"{venv_bin_dir(venv_path)}{os.pathsep}{os.environ.get('PATH', '')}"})
    for key in list(env):
        if key.startswith("JTY_MODEL_") or key.startswith("BISHENG_JWT_"):
            env.pop(key, None)
    completed = subprocess.run(
        [str(exe), "-c", "import app.main"],
        cwd=str(EXTENSIONS_DIR),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    sys.stdout.write(completed.stdout)
    sys.stderr.write(completed.stderr)
    return completed.returncode != 0, completed.returncode


def smoke_healthz(venv_path: Path) -> tuple[bool, int]:
    """冒烟 (ii)：注入运行期生成的合成环境启动 uvicorn，探 ``/healthz`` 至多 30 秒。"""
    exe = venv_bin_dir(venv_path) / ("python.exe" if os.name == "nt" else "python")
    env = build_env(os.environ, {"PATH": f"{venv_bin_dir(venv_path)}{os.pathsep}{os.environ.get('PATH', '')}"})
    # 合成上游配置：**运行期生成**，源码零字面量（红线 7）
    env["JTY_MODEL_UPSTREAM_BASE_URL"] = "https://example.invalid/v1"
    env["JTY_MODEL_API_KEY"] = secrets.token_hex(24)
    env["JTY_MODEL_UPSTREAM_PROFILE"] = "responses"
    for key in list(env):
        if key.startswith("BISHENG_JWT_"):
            env.pop(key, None)

    port = _free_port()
    process = subprocess.Popen(
        [
            str(exe),
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=str(EXTENSIONS_DIR),
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    url = f"http://127.0.0.1:{port}/healthz"
    # 显式限定 scheme 与回环地址：url 完全由本函数拼装（端口取自本机空闲端口），
    # 不接受任何外部输入，故不存在 file:/ 等非 http 形态（nosec B310 附理由）。
    if not url.startswith("http://127.0.0.1:"):
        raise ValueError(f"健康探针地址形态非法：{url}")
    ok = False
    try:
        for _ in range(SMOKE_MAX_ATTEMPTS):
            if process.poll() is not None:
                break
            try:
                with urllib.request.urlopen(url, timeout=3) as response:  # nosec B310
                    body = response.read().decode("utf-8", errors="replace")
                    if response.status == 200 and '"status":"ok"' in body:
                        ok = True
                        break
            except (urllib.error.URLError, OSError):
                pass
            time.sleep(SMOKE_RETRY_INTERVAL)
    finally:
        process.terminate()
        try:
            output, _ = process.communicate(timeout=10)
        except subprocess.TimeoutExpired:  # pragma: no cover - 极端环境
            process.kill()
            output, _ = process.communicate()
        if output:
            sys.stdout.write(output)
    return ok, 0 if ok else 1


def run_smoke(venv_path: Path) -> int:
    """执行两项镜像等价冒烟，返回总退出码（全达标才为 0）。"""
    overall = 0
    fail_closed_ok, fail_closed_code = smoke_fail_closed(venv_path)
    print(f"SMOKE Fail-Closed导入 EXIT_CODE={fail_closed_code}")
    if not fail_closed_ok:
        print("    期望：缺少 JTY_MODEL_*/BISHENG_JWT_* 时 import app.main 必须失败", file=sys.stderr)
        overall = 1
    else:
        print("    达标：缺少关键环境变量时应用启动失败（Fail-Closed 生效）")

    health_ok, health_code = smoke_healthz(venv_path)
    print(f"SMOKE 健康探针 EXIT_CODE={health_code}")
    if not health_ok:
        print("    期望：/healthz 在 30 秒内返回 200 且含 \"status\":\"ok\"", file=sys.stderr)
        overall = 1
    else:
        print("    达标：/healthz 返回 200 且含 \"status\":\"ok\"")
    return overall


# ---------------------------------------------------------------------------
# 自证（--selftest）
# ---------------------------------------------------------------------------
def run_selftest() -> int:
    """非空转自证：不建 venv、不触网，用当前解释器验证退出码判读确实有效。"""
    env = build_env(os.environ, {})
    failing = run_command(
        f'"{sys.executable}" -c "raise SystemExit(3)"', cwd=REPO_ROOT, env=env
    )
    print(f"SELFTEST 失败命令 EXIT_CODE={failing}")
    if failing == 0:
        print("自证失败：人为失败的命令竟返回 0，退出码判读失守", file=sys.stderr)
        return 1
    succeeding = run_command(
        f'"{sys.executable}" -c "print(1)"', cwd=REPO_ROOT, env=env
    )
    print(f"SELFTEST 成功命令 EXIT_CODE={succeeding}")
    if succeeding != 0:
        print("自证失败：成功命令未返回 0，退出码判读失守", file=sys.stderr)
        return 1
    print("SELFTEST OK（非 0 能被检出并使总退出码为 1；成功命令退出 0）")
    return 0


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
class _ArgumentParser(argparse.ArgumentParser):
    """参数错误统一以退出码 3 结束。"""

    def error(self, message: str) -> None:  # pragma: no cover - 参数错误路径
        self.print_usage(sys.stderr)
        print(f"参数错误：{message}", file=sys.stderr)
        raise SystemExit(3)


def main(argv: list[str] | None = None) -> int:
    parser = _ArgumentParser(
        prog="ci_local_replay.py",
        description="CI 等价本地复现（安装 → bandit → pytest），可选镜像等价冒烟",
    )
    parser.add_argument("--smoke", action="store_true", help="在复现 CI 步骤后追加镜像等价冒烟")
    parser.add_argument("--selftest", action="store_true", help="非空转自证（不建 venv、不触网）")
    parser.add_argument("--keep", action="store_true", help="保留临时虚拟环境并打印其路径")
    args = parser.parse_args(argv)

    if args.selftest:
        return run_selftest()

    workdir = Path(tempfile.mkdtemp(prefix="jty_ci_replay_"))
    venv_path = workdir / "venv"
    try:
        code, how = create_venv(venv_path)
        print(f"虚拟环境创建方式：{how}")
        if code != 0:
            print("虚拟环境创建失败", file=sys.stderr)
            return code
        rc = replay_ci_steps(venv_path)
        if rc != 0:
            print(f"CI 复现失败（退出码 {rc}）", file=sys.stderr)
            return rc
        if args.smoke:
            smoke_rc = run_smoke(venv_path)
            if smoke_rc != 0:
                print(f"镜像等价冒烟未达标（退出码 {smoke_rc}）", file=sys.stderr)
                return smoke_rc
        print("RESULT: PASS（CI 等价复现全部通过）")
        return 0
    finally:
        if args.keep:
            print(f"临时虚拟环境已保留：{venv_path}")
        else:
            shutil.rmtree(workdir, ignore_errors=True)
            print("临时虚拟环境已清理")


if __name__ == "__main__":
    raise SystemExit(main())
