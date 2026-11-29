#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gitleaks 相对单路径包装器（M-4 / J18）。

设计动机（1B J14 / O-1 / J18 教训）：
  gitleaks dir 只接受**一个**路径参数；多路径形态（如
  `gitleaks dir <绝对路径A> <绝对路径B>`）中第二个路径被**静默忽略**，
  实际扫描的是进程 cwd——曾导致「以为扫了 A 实际扫了 B」（J14/O-1）；
  且绝对 cwd 形态下 `.gitleaks.toml` 的 allowlist（^\\.workflow/ 等）
  会失效（J18）。本包装器把调用侧统一收敛为「先回仓库根 + 相对单路径」：
    1. 先 chdir 到 --repo-root（chdir 失败 exit 3）；
    2. 再以相对单路径形态调用
       [gitleaks, "dir", "--redact", "--config", ".gitleaks.toml", "."]；
    3. 透传子进程真实退出码（绝不经 shell 管道取码），
       stdout/stderr 原样透传（字节级，不做编码重排）；
    4. 解析工具自报的扫描字节数（本机 8.30.1 形态为
       "scanned ~N bytes (X MB) in T"；另兼容旧版 "X MB scanned" 字面），
       追加输出一行 `SCANNED_BYTES=<n>`；解析失败不报错，输出
       `SCANNED_BYTES=unknown`。

用法：
  python scripts/run_gitleaks.py --repo-root <仓库根绝对或相对路径> \\
      [--gitleaks-bin <绝对路径>] [--redact | --no-redact]

gitleaks 二进制解析顺序：--gitleaks-bin 显式指定 > 环境变量
JTY_GITLEAKS_BIN > 缺省回落 C:\\Users\\Administrator\\tools\\gitleaks\\gitleaks.exe
（本机环境事实；硬编码仅为缺省值，必须可被上两层覆盖）。

--redact/--no-redact 与 gitleaks 的映射：gitleaks 8.x 的 --redact 是
布尔开关（无 --no-redact 反义旗标）；故 --redact（默认）时命令行带
--redact，--no-redact 时**省略**该旗标。

退出码约定：
  0    gitleaks 扫描完成且自身退出码为 0（0 检出）
  2    用法错误（缺 --repo-root 等；argparse 用法错误同码）
  3    chdir 失败（--repo-root 不存在/不可进入）
  127  gitleaks 二进制不存在/不可执行
  其他 gitleaks 自身退出码原样透传
"""

import argparse
import os
import re
import subprocess
import sys

DEFAULT_BIN = r"C:\Users\Administrator\tools\gitleaks\gitleaks.exe"
ENV_BIN = "JTY_GITLEAKS_BIN"
CONFIG = ".gitleaks.toml"

# gitleaks 自报扫描量的两种实测形态（本机 8.30.1 为形态一）：
#   形态一（精确字节数，优先）："INF scanned ~4435682 bytes (4.44 MB) in 292ms"
#   形态二（人工单位换算，兼容旧版/派单字面）："12 MB scanned"
# 注意形态一含 ANSI 着色码仅包在行首 INF 处，数字段无着色码。
_SCANNED_EXACT_RE = re.compile(r"scanned\s*~\s*([0-9]+)\s+bytes", re.IGNORECASE)
_SCANNED_HUMAN_RE = re.compile(
    r"([0-9]+(?:\.[0-9]+)?)\s*"
    r"(B|KB|MB|GB|TB|KiB|MiB|GiB|TiB)\s+scanned",
    re.IGNORECASE)

_UNIT_MULTIPLIERS = {
    "b": 1,
    "kb": 10 ** 3, "mb": 10 ** 6, "gb": 10 ** 9, "tb": 10 ** 12,
    "kib": 1 << 10, "mib": 1 << 20, "gib": 1 << 30, "tib": 1 << 40,
}


def _resolve_gitleaks_bin(explicit: str) -> str:
    if explicit:
        return explicit
    env_val = os.environ.get(ENV_BIN, "")
    if env_val:
        return env_val
    return DEFAULT_BIN


def _parse_scanned_bytes(text: str):
    """从工具输出解析扫描字节数；失败返回 None（不报错）。

    优先取形态一的精确字节数（scanned ~N bytes），回落形态二的人工
    单位换算（X MB scanned，SI 十进制；KiB 形态按 IEC 二进制）。
    """
    exact = _SCANNED_EXACT_RE.search(text)
    if exact:
        try:
            return int(exact.group(1))
        except ValueError:
            pass
    match = _SCANNED_HUMAN_RE.search(text)
    if not match:
        return None
    try:
        value = float(match.group(1))
    except ValueError:
        return None
    multiplier = _UNIT_MULTIPLIERS.get(match.group(2).lower())
    if multiplier is None:
        return None
    return int(value * multiplier)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="gitleaks 相对单路径包装器：先回仓库根，再 dir 相对单路径")
    parser.add_argument("--repo-root", required=True,
                        help="仓库根（绝对或相对路径）；先 chdir 到此再扫描")
    parser.add_argument("--gitleaks-bin", default=None,
                        help="gitleaks 二进制绝对路径（覆盖缺省与环境变量）")
    redact_group = parser.add_mutually_exclusive_group()
    redact_group.add_argument("--redact", dest="redact",
                              action="store_true", default=True,
                              help="命中脱敏（默认开启，命令行带 --redact）")
    redact_group.add_argument("--no-redact", dest="redact",
                              action="store_false",
                              help="关闭脱敏（命令行省略 --redact 旗标）")
    args = parser.parse_args(argv)  # 用法错误时 argparse 自带 exit 2

    repo_root = args.repo_root
    try:
        os.chdir(repo_root)
    except OSError as exc:
        print("[run_gitleaks] chdir 失败（repo-root=%r）：%r"
              % (repo_root, exc), file=sys.stderr)
        return 3

    cmd = [_resolve_gitleaks_bin(args.gitleaks_bin), "dir",
           "--config", CONFIG, "."]
    if args.redact:
        cmd.insert(2, "--redact")  # [bin, dir, --redact, --config, ..., "."]

    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE)
    except FileNotFoundError:
        print("[run_gitleaks] gitleaks 二进制不存在：%s" % cmd[0],
              file=sys.stderr)
        return 127
    except OSError as exc:
        print("[run_gitleaks] gitleaks 不可执行：%r" % (exc,), file=sys.stderr)
        return 127

    # stdout/stderr 字节级原样透传（不经 shell 管道、不做编码转换）
    sys.stdout.buffer.write(proc.stdout)
    sys.stdout.buffer.flush()
    sys.stderr.buffer.write(proc.stderr)
    sys.stderr.buffer.flush()

    combined = (proc.stdout + b"\n" + proc.stderr).decode(
        "utf-8", errors="replace")
    scanned = _parse_scanned_bytes(combined)
    print("SCANNED_BYTES=%s" % (scanned if scanned is not None else "unknown"))
    sys.stdout.flush()
    # 子进程真实退出码直通返回（不经管道）
    return proc.returncode


if __name__ == "__main__":
    sys.exit(main())
