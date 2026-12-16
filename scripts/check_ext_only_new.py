#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/check_ext_only_new.py —— 「扩展服务目录只许新增」守卫（批次 20261210-2100-deploy-smoke · 分支 C）。

从**标准输入**读取文件路径列表（每行一个），若有路径属于「修改 / 删除 ``jty-extensions/app/``
下的**既有**文件」，则退出非 0。

「既有文件」的判据：该路径在**基线提交**中已存在（用 ``git cat-file -e`` 查询，不自行
维护清单）。因此本守卫拦两类越界：

- **修改**既有文件（内容变了）；
- **删除**既有文件（基线有、现在没了）——同样是动了既有文件。

配合命令（契约 K9 / 验收命令 C4）::

    git diff --name-only 462966b -- jty-extensions/app | python scripts/check_ext_only_new.py

**职责边界（如实说明，不夸大）**：``git diff --name-only`` 的输出里不含**未跟踪**的
新文件，所以本守卫证明的是「没有既有文件被修改或删除」；「新增文件都落在允许的
位置」需另由 ``git status`` 核对。

退出码：``0`` 未发现越界；``1`` 发现既有文件被修改 / 删除；``2`` 用法错误或 git 不可用。

用法::

    git diff --name-only <基线> -- jty-extensions/app | python scripts/check_ext_only_new.py
    git diff --name-only <基线> -- jty-extensions/app | python scripts/check_ext_only_new.py --base <基线>
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

#: 受保护的目录前缀（仅此目录下的既有文件受本守卫保护）
PROTECTED_PREFIX = "jty-extensions/app/"
#: 缺省基线提交（批次 20261210-2100-deploy-smoke 四个分支的共同基线）
DEFAULT_BASE = "462966b"

EXIT_OK = 0
EXIT_VIOLATION = 1
EXIT_USAGE = 2


def normalize(path: str) -> str:
    """统一路径分隔符为正斜杠，并去掉首尾空白与首部 ``./``。"""
    cleaned = path.strip().replace("\\", "/")
    if cleaned.startswith("./"):
        cleaned = cleaned[2:]
    return cleaned


def exists_in_base(path: str, base: str, repo_root: Path) -> bool:
    """路径在基线提交 ``base`` 中是否已存在（Git 对象库查询，不检出、不改动工作区）。"""
    completed = subprocess.run(  # noqa: S603 - 参数列表形态，无 shell
        ["git", "cat-file", "-e", f"{base}:{path}"],
        cwd=str(repo_root),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return completed.returncode == 0


def check(paths: list[str], base: str, repo_root: Path) -> list[str]:
    """返回越界路径清单（受保护目录下、且在基线中已存在的文件）。"""
    violations: list[str] = []
    for raw in paths:
        path = normalize(raw)
        if not path.startswith(PROTECTED_PREFIX):
            continue
        if exists_in_base(path, base, repo_root):
            violations.append(path)
    return violations


def main(argv: list[str] | None = None) -> int:
    """读标准输入、判定、输出；返回退出码（0 / 1 / 2）。"""
    parser = argparse.ArgumentParser(prog="check_ext_only_new.py", description="jty-extensions/app 只许新增的守卫")
    parser.add_argument("--base", default=DEFAULT_BASE, help=f"基线提交（默认 {DEFAULT_BASE}）")
    parser.add_argument("--repo-root", default="", help="仓库根目录（默认取本脚本所在仓库）")
    args = parser.parse_args(argv)
    repo_root = Path(args.repo_root).resolve() if args.repo_root else Path(__file__).resolve().parents[1]

    # 基线提交必须可解析，否则「既有文件」判定无从谈起（Fail-Closed）
    probe = subprocess.run(  # noqa: S603 - 参数列表形态，无 shell
        ["git", "rev-parse", "--verify", "--quiet", f"{args.base}^{{commit}}"],
        cwd=str(repo_root),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if probe.returncode != 0:
        print(f"[失败] 无法解析基线提交 {args.base}（仓库：{repo_root}）", file=sys.stderr, flush=True)
        return EXIT_USAGE

    paths = [line for line in sys.stdin.read().splitlines() if line.strip()]
    protected = [normalize(item) for item in paths if normalize(item).startswith(PROTECTED_PREFIX)]
    print(f"收到路径 {len(paths)} 个，其中位于 {PROTECTED_PREFIX} 下 {len(protected)} 个；基线 {args.base}")
    violations = check(paths, args.base, repo_root)
    if violations:
        print("[失败] 以下既有文件被修改或删除（契约 K9：只允许新增）：", file=sys.stderr, flush=True)
        for item in violations:
            print(f"  {item}", file=sys.stderr, flush=True)
        return EXIT_VIOLATION
    print("[通过] 未发现 jty-extensions/app/ 下的既有文件被修改或删除")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())
