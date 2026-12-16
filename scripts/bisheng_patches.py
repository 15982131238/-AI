#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
bisheng_patches.py —— bisheng-patches 补丁应用 / 核验门禁工具（批次 20261207-2103 分支 A · K4）。

职责（派单契约 K4）：
  check   对 <仓库根>/bisheng-patches/backend/*.patch（文件名排序）逐个做
          ``git -C <clone> apply --check``；正向失败而 ``--check --reverse`` 成功
          = 已应用（幂等，视为 OK）；两者皆失败 = 门禁失败（退出 1，指认补丁与原因）。
          同时做补丁卫生：任一补丁含 CRLF（按字节计）或非 UTF-8 → 退出 1。对 clone 只读。
  apply   部署机真实打补丁（``git -C <clone> apply <补丁>``），幂等（已应用则跳过）；
          先校验 ``git -C <clone> rev-parse HEAD`` 以 --expect-rev（默认 81071da）开头，
          不符即拒绝（退出 1）。
  verify  ①check 语义须通过；②在系统临时目录建 <tmp>/src/backend/bisheng 副本；
          ③clone 为原版时对副本 git apply 全部补丁（已打过则跳过；副本不是 git
          仓库，git apply 在仓库外作为补丁工具使用——已实测可用）；④对补丁触及的
          全部 .py 做 ast.parse(feature_version=(3,11)) 与 compile()；⑤子进程运行
          scripts/assert_bisheng_cve.py --source-dir <tmp>/src/backend/bisheng
          --json <tmp>/cve.json，须退出 0 且三项 PASS；⑥不变量核查（补丁后全树
          ``get_file_bbox, None, None`` 零命中；``get_file_bbox_unchecked(`` 恰 2 次）；
          ⑦输出机器可读行 PATCHES=<n> / SYNTAX_OK=<n> / CVE_PASS=x/3 / RESULT: PASS|FAIL，
          全部成立才退出 0。--canary = 跳过③（负向对照，必须退出 1 且 CVE_PASS=2/3）；
          --keep = 保留并打印临时副本路径。

依赖约束：仅 Python 标准库（≥3.11）；Windows / Linux 通用；中文输出。
退出码：0 = 通过；1 = 门禁失败；3 = 参数错误。

安全纪律：
  * 本工具对真实基座 clone 只做只读操作（apply --check / rev-parse）；
    真实 ``apply`` 仅应由部署流程对受控 clone 执行，自测一律走系统临时目录副本。
  * 临时目录一律 tempfile（系统临时目录），用后清理（--keep 例外，路径显式打印）。
"""

from __future__ import annotations

import argparse
import ast
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Iterable

# ---------------------------------------------------------------------------
# 退出码常量（派单契约固定语义）
# ---------------------------------------------------------------------------
EXIT_OK = 0            # 通过
EXIT_GATE_FAIL = 1     # 门禁失败（补丁冲突 / 卫生不合格 / rev 不符 / CVE 核验未过 / 不变量被破坏）
EXIT_USAGE_ERROR = 3   # 参数错误

#: 补丁目录（相对脚本所在仓库根）
PATCHES_REL = Path("bisheng-patches") / "backend"
#: CVE 核验脚本（相对脚本所在仓库根）
ASSERT_SCRIPT_REL = Path("scripts") / "assert_bisheng_cve.py"
#: 部署机基座锁定 rev 前缀（BISHENG v3.0.2 = 81071da7ec5a30c1528a111db12bcf175af84471）
DEFAULT_EXPECT_REV = "81071da"

#: 补丁后全树不变量（派单契约 K4-⑥，精确字面量）
FORBIDDEN_LITERAL = "get_file_bbox, None, None"   # 越权内部调用形态，必须零命中
REQUIRED_LITERAL = "get_file_bbox_unchecked("     # 显式内部方法，必须恰 2 次（def + cls 调用）
REQUIRED_UNCHECKED_COUNT = 2

#: 子进程超时（秒）
GIT_TIMEOUT = 120
ASSERT_TIMEOUT = 300


def repo_root() -> Path:
    """脚本所在仓库根（scripts/ 的上一级）。"""
    return Path(__file__).resolve().parents[1]


def default_patches_dir() -> Path:
    return repo_root() / PATCHES_REL


def default_assert_script() -> Path:
    return repo_root() / ASSERT_SCRIPT_REL


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------
def _setup_stdio() -> None:
    """Windows 控制台中文输出：显式重配为 UTF-8，避免 GBK 编码报错。"""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream.encoding and stream.encoding.lower() not in ("utf-8", "utf8"):
                stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, OSError):
            pass


def run_git(args: list[str], cwd: Path | None = None) -> subprocess.CompletedProcess:
    """执行 git 命令（文本模式，UTF-8 解码；不做任何写操作决策，由调用方把关）。

    统一注入 ``-c core.autocrlf=false``（P2-3 / J14③）：Windows 本机
    ``core.autocrlf`` 可能开启，``git apply`` 写出的补丁态副本会被转成 CRLF，
    与 clone 原版字节不一致（副本 CR 计数恰为补丁新增行数）。该配置只在本次
    子进程生效，不改变用户全局 git 配置；对 rev-parse / apply --check 等只读
    调用无行为影响。
    """
    return subprocess.run(
        ["git", "-c", "core.autocrlf=false", *args],
        cwd=None if cwd is None else str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=GIT_TIMEOUT,
    )


def child_env() -> dict[str, str]:
    """子进程环境：强制 UTF-8，避免 Windows 控制台 GBK 报错。"""
    env = dict(os.environ)
    env.setdefault("PYTHONUTF8", "1")
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def patch_files(patches_dir: Path) -> list[Path]:
    """bisheng-patches/backend/*.patch，按文件名排序。"""
    if not patches_dir.is_dir():
        return []
    return sorted(patches_dir.glob("*.patch"))


def check_patch_hygiene(patch: Path) -> list[str]:
    """补丁卫生检查：CRLF（按字节计）与非 UTF-8 即违规。"""
    violations: list[str] = []
    data = patch.read_bytes()
    # 行尾检查按字节计数（总控实测 grep -c $'\r' 在纯 LF 文件上会误报，禁用）
    cr_count = data.count(b"\r")
    if cr_count > 0:
        violations.append(f"含 CRLF（CR 字节数={cr_count}），补丁必须纯 LF 行尾")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError as exc:
        violations.append(f"非 UTF-8 编码（{exc}）")
    return violations


def _touched_py_paths(patches: Iterable[Path]) -> list[str]:
    """从补丁头（+++ b/ 路径）提取触及的全部 .py 相对路径（保持补丁顺序去重）。"""
    seen: dict[str, None] = {}
    for patch in patches:
        text = patch.read_text(encoding="utf-8")
        for line in text.splitlines():
            if line.startswith("+++ b/"):
                rel = line[len("+++ b/"):].strip()
                if rel.endswith(".py") and rel not in seen:
                    seen[rel] = None
    return list(seen.keys())


def _count_literal(tree_root: Path, literal: str) -> int:
    """统计目录下全部 .py 文件中某字面量的出现总次数（文本级）。"""
    total = 0
    for path in tree_root.rglob("*.py"):
        try:
            total += path.read_text(encoding="utf-8", errors="replace").count(literal)
        except OSError:
            continue
    return total


# ---------------------------------------------------------------------------
# 补丁状态判定与 check 语义
# ---------------------------------------------------------------------------
def classify_patch_state(clone: Path, patch: Path) -> tuple[str, str]:
    """判定单个补丁相对 clone 的状态。

    :return: (状态, 说明)。状态 = "clean"（可干净应用）| "applied"（已应用，幂等 OK）
             | "conflict"（正反向都失败）。
    """
    fwd = run_git(["-C", str(clone), "apply", "--check", str(patch.resolve())])
    if fwd.returncode == 0:
        return "clean", "可干净应用"
    rev = run_git(["-C", str(clone), "apply", "--check", "--reverse", str(patch.resolve())])
    if rev.returncode == 0:
        return "applied", "已应用（幂等通过）"
    detail = (fwd.stderr or fwd.stdout or "").strip().splitlines()
    reason = detail[0] if detail else "git apply --check 失败（无详细输出）"
    return "conflict", reason


def run_gate(clone: Path, patches_dir: Path) -> tuple[bool, list[str]]:
    """check 语义：卫生 + 逐补丁可应用（或已应用幂等）。

    :return: (是否全部通过, 逐补丁说明行列表)
    """
    messages: list[str] = []
    patches = patch_files(patches_dir)
    if not patches:
        messages.append(f"补丁目录无 *.patch（Fail-Closed，不视作通过）: {patches_dir}")
        return False, messages
    all_ok = True
    for patch in patches:
        violations = check_patch_hygiene(patch)
        if violations:
            all_ok = False
            for v in violations:
                messages.append(f"卫生不合格 {patch.name}: {v}")
            continue
        state, reason = classify_patch_state(clone, patch)
        messages.append(f"{patch.name}: {reason}")
        if state == "conflict":
            all_ok = False
    return all_ok, messages


def build_patched_copy(clone: Path, workdir: Path, patches_dir: Path | None = None) -> Path:
    """在 workdir 下建 <workdir>/src/backend/bisheng 副本并应用全部补丁。

    副本不是 git 仓库，``git apply`` 以 cwd=workdir 在仓库外作为补丁工具使用
    （已实测：git apply --check / apply 均可在非仓库目录工作）。
    clone 已打过某补丁时，副本同样已含该改动 → --check 失败而 --reverse 成功 → 跳过。

    :param clone: 原版（或已打补丁）基座 clone 目录。
    :param workdir: 系统临时目录下的工作目录（由调用方创建/管理生命周期）。
    :param patches_dir: 补丁目录；缺省用脚本所在仓库的 bisheng-patches/backend。
    :return: workdir 路径（其下 src/backend/bisheng 为补丁态源码）。
    """
    patches = patch_files(patches_dir if patches_dir is not None else default_patches_dir())
    src_in_clone = clone / "src" / "backend" / "bisheng"
    if not src_in_clone.is_dir():
        raise FileNotFoundError(f"clone 内未找到基座包目录: {src_in_clone}")
    target = workdir / "src" / "backend" / "bisheng"
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src_in_clone, target)
    for patch in patches:
        fwd = run_git(["apply", "--check", str(patch.resolve())], cwd=workdir)
        if fwd.returncode == 0:
            applied = run_git(["apply", str(patch.resolve())], cwd=workdir)
            if applied.returncode != 0:
                raise RuntimeError(
                    f"副本应用补丁失败 {patch.name}: {applied.stderr or applied.stdout}"
                )
            continue
        rev = run_git(["apply", "--check", "--reverse", str(patch.resolve())], cwd=workdir)
        if rev.returncode == 0:
            continue  # 副本已含该补丁改动（clone 本身已打补丁）
        raise RuntimeError(
            f"副本补丁既不可应用也非已应用（补丁过期?） {patch.name}: "
            f"{fwd.stderr or fwd.stdout}"
        )
    return workdir


# ---------------------------------------------------------------------------
# 子命令
# ---------------------------------------------------------------------------
def cmd_check(clone: Path, patches_dir: Path) -> int:
    """check：对 clone 只读，逐补丁可应用性 + 卫生。"""
    print("[补丁门禁 check]")
    print(f"  clone（只读）: {clone}")
    print(f"  补丁目录     : {patches_dir}")
    if not clone.is_dir():
        print(f"RESULT: FAIL（clone 不存在: {clone}）")
        return EXIT_GATE_FAIL
    ok, messages = run_gate(clone, patches_dir)
    for msg in messages:
        print(f"  - {msg}")
    if ok:
        print("RESULT: PASS")
        return EXIT_OK
    print("RESULT: FAIL")
    return EXIT_GATE_FAIL


def cmd_apply(clone: Path, patches_dir: Path, expect_rev: str) -> int:
    """apply：部署机真实打补丁（幂等），先校验 HEAD 前缀。"""
    print("[补丁部署 apply]")
    print(f"  clone: {clone}")
    print(f"  期望 rev 前缀: {expect_rev}")
    if not clone.is_dir():
        print(f"RESULT: FAIL（clone 不存在: {clone}）")
        return EXIT_GATE_FAIL
    head = run_git(["-C", str(clone), "rev-parse", "HEAD"])
    if head.returncode != 0:
        print(f"RESULT: FAIL（rev-parse 失败: {head.stderr.strip()}）")
        return EXIT_GATE_FAIL
    head_sha = head.stdout.strip()
    if not head_sha.startswith(expect_rev):
        print(
            f"RESULT: FAIL（基座 HEAD={head_sha} 不以期望前缀 {expect_rev} 开头，"
            "拒绝打补丁——基座版本锁定红线）"
        )
        return EXIT_GATE_FAIL
    patches = patch_files(patches_dir)
    if not patches:
        print(f"RESULT: FAIL（补丁目录无 *.patch: {patches_dir}）")
        return EXIT_GATE_FAIL
    all_ok = True
    for patch in patches:
        violations = check_patch_hygiene(patch)
        if violations:
            all_ok = False
            for v in violations:
                print(f"  - 卫生不合格 {patch.name}: {v}")
            continue
        fwd = run_git(["-C", str(clone), "apply", "--check", str(patch.resolve())])
        if fwd.returncode == 0:
            applied = run_git(["-C", str(clone), "apply", str(patch.resolve())])
            if applied.returncode == 0:
                print(f"  - {patch.name}: 已应用")
            else:
                all_ok = False
                print(f"  - {patch.name}: 应用失败: {applied.stderr.strip()}")
            continue
        rev = run_git(["-C", str(clone), "apply", "--check", "--reverse", str(patch.resolve())])
        if rev.returncode == 0:
            print(f"  - {patch.name}: 已应用过（幂等跳过）")
            continue
        all_ok = False
        print(f"  - {patch.name}: 冲突（正反向 --check 均失败，补丁过期或基座不符）")
    if all_ok:
        print("RESULT: PASS")
        return EXIT_OK
    print("RESULT: FAIL")
    return EXIT_GATE_FAIL


def cmd_verify(
    clone: Path,
    patches_dir: Path,
    canary: bool = False,
    keep: bool = False,
    assert_script: Path | None = None,
) -> int:
    """verify：check 语义 + 补丁态临时副本 + 语法 + CVE 核验 + 不变量。"""
    print("[补丁门禁 verify]")
    print(f"  clone（只读）: {clone}")
    print(f"  补丁目录     : {patches_dir}")
    if canary:
        print("  canary 模式：跳过副本打补丁步骤（负向对照，预期 CVE_PASS=2/3 且退出 1）")
    assert_path = assert_script if assert_script is not None else default_assert_script()

    patches = patch_files(patches_dir)
    n_patches = len(patches)

    # ① check 语义
    gate_ok, gate_messages = run_gate(clone, patches_dir)
    for msg in gate_messages:
        print(f"  - {msg}")
    if not gate_ok:
        print("RESULT: FAIL（check 语义未通过）")
        return EXIT_GATE_FAIL
    if not assert_path.is_file():
        print(f"RESULT: FAIL（核验脚本不存在: {assert_path}）")
        return EXIT_GATE_FAIL

    tmp_dir = Path(tempfile.mkdtemp(prefix="jty_patch_verify_"))
    kept = False
    try:
        src_in_clone = clone / "src" / "backend" / "bisheng"
        if not src_in_clone.is_dir():
            print(f"RESULT: FAIL（clone 内未找到基座包目录: {src_in_clone}）")
            return EXIT_GATE_FAIL
        # ② 副本（③ canary 跳过打补丁）
        target = tmp_dir / "src" / "backend" / "bisheng"
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copytree(src_in_clone, target)
        if not canary:
            for patch in patches:
                fwd = run_git(["apply", "--check", str(patch.resolve())], cwd=tmp_dir)
                if fwd.returncode == 0:
                    applied = run_git(["apply", str(patch.resolve())], cwd=tmp_dir)
                    if applied.returncode != 0:
                        print(
                            f"RESULT: FAIL（副本应用补丁失败 {patch.name}: "
                            f"{applied.stderr.strip()}）"
                        )
                        return EXIT_GATE_FAIL
                    print(f"  - 副本已应用 {patch.name}")
                else:
                    rev = run_git(
                        ["apply", "--check", "--reverse", str(patch.resolve())], cwd=tmp_dir
                    )
                    if rev.returncode == 0:
                        print(f"  - 副本已含 {patch.name}（幂等跳过）")
                        continue
                    print(f"RESULT: FAIL（副本补丁既不可应用也非已应用: {patch.name}）")
                    return EXIT_GATE_FAIL

        # ④ 补丁触及的全部 .py：ast.parse(feature_version=(3,11)) + compile()
        touched_py = _touched_py_paths(patches)
        syntax_ok = 0
        syntax_fail_lines: list[str] = []
        for rel in touched_py:
            py_path = tmp_dir / rel
            if not py_path.is_file():
                syntax_fail_lines.append(f"语法检查目标不存在: {rel}")
                continue
            source = py_path.read_text(encoding="utf-8", errors="replace")
            try:
                ast.parse(source, filename=rel, feature_version=(3, 11))
                compile(source, rel, "exec")
                syntax_ok += 1
            except (SyntaxError, ValueError) as exc:
                syntax_fail_lines.append(f"语法不合格 {rel}: {exc}")
        for line in syntax_fail_lines:
            print(f"  - {line}")

        # ⑤ 子进程 CVE 核验
        cve_json = tmp_dir / "cve.json"
        assert_run = subprocess.run(
            [
                sys.executable, str(assert_path),
                "--source-dir", str(target),
                "--json", str(cve_json),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=ASSERT_TIMEOUT,
            env=child_env(),
        )
        cve_pass_total = 0
        cve_pass = 0
        if cve_json.is_file():
            try:
                report = json.loads(cve_json.read_text(encoding="utf-8"))
                cve_pass_total = int(report.get("summary", {}).get("total_cves", 0))
                cve_pass = int(report.get("summary", {}).get("passed", 0))
            except (json.JSONDecodeError, OSError, ValueError):
                pass
        cve_ok = assert_run.returncode == 0 and cve_pass_total == 3 and cve_pass == 3
        if assert_run.returncode != 0:
            tail = (assert_run.stdout or "").strip().splitlines()
            hint = tail[-1] if tail else (assert_run.stderr or "").strip()
            print(f"  - CVE 核验子进程退出码={assert_run.returncode}（{hint}）")

        # ⑥ 不变量核查（补丁后全树）
        forbidden_hits = _count_literal(target, FORBIDDEN_LITERAL)
        unchecked_hits = _count_literal(target, REQUIRED_LITERAL)
        invariant_ok = (
            forbidden_hits == 0
            and unchecked_hits == REQUIRED_UNCHECKED_COUNT
            and n_patches > 0
        )
        if forbidden_hits != 0:
            print(f"  - 不变量违规：全树 {FORBIDDEN_LITERAL} 命中 {forbidden_hits} 次（应为 0）")
        if unchecked_hits != REQUIRED_UNCHECKED_COUNT:
            print(
                f"  - 不变量违规：全树 {REQUIRED_LITERAL} 命中 {unchecked_hits} 次"
                f"（应为 {REQUIRED_UNCHECKED_COUNT}）"
            )

        # ⑦ 机器可读汇总
        all_ok = (not canary) and syntax_ok == len(touched_py) and cve_ok and invariant_ok
        print(f"PATCHES={n_patches}")
        print(f"SYNTAX_OK={syntax_ok}")
        print(f"SYNTAX_EXPECTED={len(touched_py)}")
        print(f"CVE_PASS={cve_pass}/{cve_pass_total if cve_pass_total else 3}")
        print(f"INVARIANT={'OK' if invariant_ok else 'VIOLATED'}")
        if keep:
            kept = True
            print(f"KEEP_DIR={tmp_dir}")
            print(f"  临时副本已保留: {tmp_dir}")
        if all_ok:
            print("RESULT: PASS")
            return EXIT_OK
        print("RESULT: FAIL")
        return EXIT_GATE_FAIL
    finally:
        if kept:
            pass  # --keep：保留临时目录，路径已打印
        else:
            shutil.rmtree(tmp_dir, ignore_errors=True)


# ---------------------------------------------------------------------------
# CLI 装配（参数错误统一退出 3）
# ---------------------------------------------------------------------------
class GateArgumentParser(argparse.ArgumentParser):
    """argparse 参数错误统一退出 3（覆盖默认退出码 2，符合派单契约）。"""

    def error(self, message: str):  # noqa: D401 - argparse 约定接口
        self.print_usage(sys.stderr)
        sys.stderr.write(f"参数错误（退出码 3）: {message}\n")
        raise SystemExit(EXIT_USAGE_ERROR)


def build_parser() -> GateArgumentParser:
    parser = GateArgumentParser(
        prog="bisheng_patches.py",
        description=(
            "bisheng-patches 补丁应用 / 核验门禁工具。"
            "退出码：0=通过；1=门禁失败；3=参数错误"
        ),
    )
    sub = parser.add_subparsers(dest="command")

    p_check = sub.add_parser("check", help="对 clone 只读核验全部补丁可应用性（幂等）")
    p_check.add_argument("--clone", required=True, metavar="DIR", help="基座 clone 目录（只读）")

    p_apply = sub.add_parser("apply", help="部署机真实打补丁（幂等；先校验 HEAD 前缀）")
    p_apply.add_argument("--clone", required=True, metavar="DIR", help="基座 clone 目录")
    p_apply.add_argument(
        "--expect-rev", default=DEFAULT_EXPECT_REV, metavar="PREFIX",
        help=f"基座 HEAD 必须以该前缀开头（默认 {DEFAULT_EXPECT_REV}）",
    )

    p_verify = sub.add_parser("verify", help="补丁态临时副本全量核验（语法 + CVE + 不变量）")
    p_verify.add_argument("--clone", required=True, metavar="DIR", help="基座 clone 目录（只读）")
    p_verify.add_argument(
        "--canary", action="store_true",
        help="金丝雀负向对照：跳过副本打补丁，预期 CVE_PASS=2/3 且退出 1",
    )
    p_verify.add_argument("--keep", action="store_true", help="保留临时副本并打印路径")

    return parser


def main(argv: list[str] | None = None) -> int:
    _setup_stdio()
    parser = build_parser()
    args = parser.parse_args(argv)
    if not args.command:
        parser.print_usage(sys.stderr)
        sys.stderr.write("参数错误（退出码 3）: 缺少子命令（check / apply / verify）\n")
        return EXIT_USAGE_ERROR
    clone = Path(args.clone)
    patches_dir = default_patches_dir()
    if args.command == "check":
        return cmd_check(clone, patches_dir)
    if args.command == "apply":
        return cmd_apply(clone, patches_dir, args.expect_rev)
    if args.command == "verify":
        return cmd_verify(clone, patches_dir, canary=args.canary, keep=args.keep)
    # 不可达（argparse 已约束子命令集合）
    sys.stderr.write(f"参数错误（退出码 3）: 未知子命令: {args.command}\n")
    return EXIT_USAGE_ERROR


if __name__ == "__main__":
    sys.exit(main())
