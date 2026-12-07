#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_bisheng_patches.py —— bisheng_patches.py（K4 补丁工具）单元/闭环测试（K5b）。

派单契约要点：
  * CI 无基座 clone，本文件必须全合成可跑：在 tmp_path 里 ``git init`` 合成 clone
    （``src/backend/bisheng/…`` 布局；提交用 ``git -c user.name=… -c user.email=…``；
    文件以字节写入保证 LF；git 调用一律 ``-c core.autocrlf=false`` 防 Windows 换行污染）；
  * 夹具含「未打补丁时核验失败、打补丁后通过」的基线与对应合成补丁
    （tests/fixtures/synthetic_patch_src/**，形态参照 synthetic_bisheng_src/protected）；
  * 覆盖：check 通过 / 补丁过期失败 / 已应用幂等 / CRLF 补丁被拒 / apply 改动合成
    clone 且幂等 / apply 对错误 rev 拒绝 / verify 成功 / verify --canary 失败 /
    语法错误补丁态被拦 / 退出码 3。每个用例都要真的能失败。

纪律：全部数据脱敏合成（红线 7）；临时目录一律 pytest tmp_path（系统临时目录）；
CLI 级断言只认真实退出码与真实 stdout（严禁管道取码）。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_DIR = REPO_ROOT / "scripts"
TOOL_NAME = "bisheng_patches.py"
ASSERT_NAME = "assert_bisheng_cve.py"

FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "synthetic_patch_src"
#: baseline 夹具镜像「基座包内」结构（src/backend/bisheng 之下）；不得含名为 bisheng
#: 的路径段——.gitignore 的 `bisheng/` 规则在任意层级生效（否则夹具不入库、diff 缺料）
BASELINE_TREE = FIXTURE_ROOT / "baseline"
SYNTH_PATCH = FIXTURE_ROOT / "patches" / "synth_111363_guard.patch"

#: 合成 clone 内的目标文件（相对 clone 根）
TARGET_REL = Path("src/backend/bisheng/knowledge/domain/services/knowledge_service.py")
#: 合成补丁落盘文件名（repo/bisheng-patches/backend/ 下）
PATCH_NAME = "synth_111363_guard.patch"

NOCRLF = ("-c", "core.autocrlf=false")
GUARD_MARK = "ensure_knowledge_read_sync"
UNCHECKED_MARK = "def get_file_bbox_unchecked("


# ---------------------------------------------------------------------------
# 合成 mini-repo 装配（CLI 默认解析路径与真实仓库一致）
# ---------------------------------------------------------------------------
def _git(cwd: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", *NOCRLF, *args], cwd=str(cwd), capture_output=True,
        text=True, encoding="utf-8", errors="replace", timeout=60,
    )
    if check and proc.returncode != 0:
        raise AssertionError(f"git {' '.join(args)} 失败 rc={proc.returncode}: {proc.stderr}")
    return proc


def build_mini_repo(tmp_path: Path) -> tuple[Path, Path]:
    """在 tmp_path 下装配 mini-repo：<repo>/scripts + <repo>/bisheng-patches + <repo>/clone。

    :return: (repo, clone)。repo 根含 scripts/ 与 bisheng-patches/（工具默认解析路径）。
    """
    repo = tmp_path / "minirepo"
    (repo / "scripts").mkdir(parents=True)
    shutil.copyfile(SCRIPT_DIR / TOOL_NAME, repo / "scripts" / TOOL_NAME)
    shutil.copyfile(SCRIPT_DIR / ASSERT_NAME, repo / "scripts" / ASSERT_NAME)
    patches_dir = repo / "bisheng-patches" / "backend"
    patches_dir.mkdir(parents=True)
    patch_bytes = SYNTH_PATCH.read_bytes()
    assert b"\r" not in patch_bytes, "前提失效：合成补丁夹具必须是纯 LF"
    (patches_dir / PATCH_NAME).write_bytes(patch_bytes)

    clone = repo / "clone"
    clone.mkdir()
    for src in BASELINE_TREE.rglob("*"):
        rel = src.relative_to(BASELINE_TREE)
        # 夹具为包内布局，落到 clone 的 src/backend/bisheng/ 之下
        dst = clone / "src" / "backend" / "bisheng" / rel
        if src.is_dir():
            dst.mkdir(parents=True, exist_ok=True)
        else:
            dst.parent.mkdir(parents=True, exist_ok=True)
            data = src.read_bytes()
            assert b"\r" not in data, f"前提失效：夹具 {rel} 必须纯 LF"
            dst.write_bytes(data)

    _git(clone, "init", "-q")
    _git(clone, "add", "-A")
    _git(
        clone,
        "-c", "user.name=synthetic", "-c", "user.email=synthetic@example.invalid",
        "-c", "commit.gpgsign=false",
        "commit", "-q", "-m", "synthetic vulnerable baseline", "--no-verify",
    )
    status = _git(clone, "status", "--porcelain")
    assert status.stdout.strip() == "", f"合成 clone 提交后应干净: {status.stdout}"
    return repo, clone


def clone_head(clone: Path) -> str:
    return _git(clone, "rev-parse", "HEAD").stdout.strip()


def run_tool(repo: Path, *args: str, timeout: int = 240) -> subprocess.CompletedProcess:
    """以当前解释器真实执行 mini-repo 内的 bisheng_patches.py。"""
    return subprocess.run(
        [sys.executable, str(repo / "scripts" / TOOL_NAME), *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, env={**os.environ, "PYTHONUTF8": "1"},
    )


def run_assert(clone: Path, tmp_path: Path) -> subprocess.CompletedProcess:
    """对合成 clone 的源码树直接跑核验脚本（前提自证用）。"""
    src = clone / "src" / "backend" / "bisheng"
    return subprocess.run(
        [sys.executable, str(clone.parent / "scripts" / ASSERT_NAME),
         "--source-dir", str(src),
         "--json", str(tmp_path / "premise_cve.json")],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=120, env={**os.environ, "PYTHONUTF8": "1"},
    )


# ---------------------------------------------------------------------------
# 退出码 3（参数错误）
# ---------------------------------------------------------------------------
def test_usage_errors_exit_3(tmp_path: Path) -> None:
    repo, _clone = build_mini_repo(tmp_path)
    # 无参
    proc = run_tool(repo)
    assert proc.returncode == 3, f"无参应退出 3，实际 {proc.returncode}: {proc.stderr}"
    assert "参数错误" in proc.stderr
    # 未知子命令
    proc = run_tool(repo, "definitely-not-a-subcommand")
    assert proc.returncode == 3, f"未知子命令应退出 3，实际 {proc.returncode}"
    # check 缺 --clone
    proc = run_tool(repo, "check")
    assert proc.returncode == 3, f"缺 --clone 应退出 3，实际 {proc.returncode}"
    assert "--clone" in proc.stderr


# ---------------------------------------------------------------------------
# check 通过
# ---------------------------------------------------------------------------
def test_check_passes_on_fresh_clone(tmp_path: Path) -> None:
    repo, clone = build_mini_repo(tmp_path)
    proc = run_tool(repo, "check", "--clone", str(clone))
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, f"check 应退出 0，实际 {proc.returncode}:\n{combined}"
    assert "RESULT: PASS" in combined
    assert PATCH_NAME in combined and "可干净应用" in combined


# ---------------------------------------------------------------------------
# check 失败：补丁过期（基线漂移 → 正反向 --check 均失败）
# ---------------------------------------------------------------------------
def test_check_fails_when_patch_outdated(tmp_path: Path) -> None:
    repo, clone = build_mini_repo(tmp_path)
    target = clone / TARGET_REL
    text = target.read_text(encoding="utf-8")
    mutated = text.replace("record = file_info[0]", "record = file_info[9]")
    assert mutated != text, "前提失效：待替换上下文不存在"
    target.write_text(mutated, encoding="utf-8", newline="\n")
    proc = run_tool(repo, "check", "--clone", str(clone))
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 1, f"补丁过期应退出 1，实际 {proc.returncode}:\n{combined}"
    assert "RESULT: FAIL" in combined
    assert PATCH_NAME in combined, "失败输出必须指认补丁名"


# ---------------------------------------------------------------------------
# CRLF 补丁被拒（补丁卫生）
# ---------------------------------------------------------------------------
def test_crlf_patch_rejected(tmp_path: Path) -> None:
    repo, clone = build_mini_repo(tmp_path)
    patch_path = repo / "bisheng-patches" / "backend" / PATCH_NAME
    patch_path.write_bytes(patch_path.read_bytes().replace(b"\n", b"\r\n"))
    proc = run_tool(repo, "check", "--clone", str(clone))
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 1, f"CRLF 补丁应退出 1，实际 {proc.returncode}:\n{combined}"
    assert "CRLF" in combined, f"失败输出应点名 CRLF:\n{combined}"


# ---------------------------------------------------------------------------
# 已应用幂等（apply 后 check 仍通过）
# ---------------------------------------------------------------------------
def test_check_idempotent_after_apply(tmp_path: Path) -> None:
    repo, clone = build_mini_repo(tmp_path)
    head = clone_head(clone)
    first = run_tool(repo, "apply", "--clone", str(clone), "--expect-rev", head[:7])
    assert first.returncode == 0, f"首次 apply 应退出 0:\n{first.stdout}{first.stderr}"
    second = run_tool(repo, "check", "--clone", str(clone))
    combined = second.stdout + second.stderr
    assert second.returncode == 0, f"已应用后 check 应幂等通过:\n{combined}"
    assert "已应用" in combined, f"check 应识别已应用状态:\n{combined}"


# ---------------------------------------------------------------------------
# apply 改动合成 clone 且幂等
# ---------------------------------------------------------------------------
def test_apply_changes_clone_and_is_idempotent(tmp_path: Path) -> None:
    repo, clone = build_mini_repo(tmp_path)
    head = clone_head(clone)
    target = clone / TARGET_REL
    before = target.read_bytes()

    first = run_tool(repo, "apply", "--clone", str(clone), "--expect-rev", head[:7])
    combined = first.stdout + first.stderr
    assert first.returncode == 0, f"apply 应退出 0:\n{combined}"
    after = target.read_bytes()
    assert after != before, "apply 必须真实改动合成 clone"
    text = after.decode("utf-8")
    assert GUARD_MARK in text, "补丁态应含归属校验形态"
    assert UNCHECKED_MARK in text, "补丁态应拆出 unchecked 内部方法"
    status1 = _git(clone, "status", "--porcelain").stdout
    assert f" M {TARGET_REL.as_posix()}" in status1, f"工作区应出现修改: {status1}"

    second = run_tool(repo, "apply", "--clone", str(clone), "--expect-rev", head[:7])
    combined2 = second.stdout + second.stderr
    assert second.returncode == 0, f"重复 apply 应幂等退出 0:\n{combined2}"
    assert "已应用过" in combined2 or "幂等" in combined2
    assert target.read_bytes() == after, "幂等 apply 不得再次改动文件"
    status2 = _git(clone, "status", "--porcelain").stdout
    assert status1 == status2, "幂等 apply 后工作区状态不得变化"


# ---------------------------------------------------------------------------
# apply 对错误 rev 拒绝
# ---------------------------------------------------------------------------
def test_apply_rejects_wrong_rev(tmp_path: Path) -> None:
    repo, clone = build_mini_repo(tmp_path)
    target = clone / TARGET_REL
    before = target.read_bytes()
    proc = run_tool(repo, "apply", "--clone", str(clone), "--expect-rev", "deadbee")
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 1, f"错误 rev 应退出 1，实际 {proc.returncode}:\n{combined}"
    assert "RESULT: FAIL" in combined
    assert target.read_bytes() == before, "rev 不符时不得改动任何文件"
    assert _git(clone, "status", "--porcelain").stdout.strip() == "", "rev 不符时工作区必须保持干净"


# ---------------------------------------------------------------------------
# verify 成功（合成 clone 全链：打补丁 → 语法 → CVE 3/3 → 不变量）
# ---------------------------------------------------------------------------
def test_verify_success_on_synthetic_clone(tmp_path: Path) -> None:
    repo, clone = build_mini_repo(tmp_path)
    proc = run_tool(repo, "verify", "--clone", str(clone))
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, f"verify 应退出 0，实际 {proc.returncode}:\n{combined}"
    assert "PATCHES=1" in combined
    assert "SYNTAX_OK=1" in combined
    assert "CVE_PASS=3/3" in combined
    assert "INVARIANT=OK" in combined
    assert "RESULT: PASS" in combined
    assert "KEEP_DIR=" not in combined, "未指定 --keep 不得保留临时目录"


# ---------------------------------------------------------------------------
# verify --canary 失败（前提自证：未打补丁核验必为 2/3）
# ---------------------------------------------------------------------------
def test_verify_canary_fails_with_premise_proof(tmp_path: Path) -> None:
    repo, clone = build_mini_repo(tmp_path)
    premise = run_assert(clone, tmp_path)
    assert premise.returncode == 1, (
        f"前提失效：未打补丁的合成基线核验应失败（2/3），实际 {premise.returncode}:\n{premise.stdout}"
    )
    assert "结论: 2/3" in premise.stdout, f"前提自证输出异常:\n{premise.stdout}"

    proc = run_tool(repo, "verify", "--clone", str(clone), "--canary")
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 1, f"canary 必须退出 1，实际 {proc.returncode}:\n{combined}"
    assert "CVE_PASS=2/3" in combined, f"canary 必须输出 CVE_PASS=2/3:\n{combined}"
    assert "RESULT: FAIL" in combined


# ---------------------------------------------------------------------------
# 语法错误补丁态被拦（行数等量替换，hunk 仍合法）
# ---------------------------------------------------------------------------
def test_verify_blocks_syntax_error_patch(tmp_path: Path) -> None:
    repo, clone = build_mini_repo(tmp_path)
    patch_path = repo / "bisheng-patches" / "backend" / PATCH_NAME
    patch_text = patch_path.read_text(encoding="utf-8")
    good_line = "+        cls.permission_service.ensure_knowledge_read_sync(login_user, file_id)"
    bad_line = "+        cls.permission_service.ensure_(((broken("
    assert good_line in patch_text, "前提失效：补丁中未找到待替换新增行"
    patch_path.write_text(
        patch_text.replace(good_line, bad_line, 1), encoding="utf-8", newline="\n"
    )
    proc = run_tool(repo, "verify", "--clone", str(clone))
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 1, f"语法错误补丁态必须退出 1，实际 {proc.returncode}:\n{combined}"
    assert "SYNTAX_OK=0" in combined, f"语法检查必须拦截（SYNTAX_OK=0）:\n{combined}"
    assert "语法不合格" in combined
    assert "RESULT: FAIL" in combined


# ---------------------------------------------------------------------------
# Fail-Closed：补丁目录为空不得通过
# ---------------------------------------------------------------------------
def test_empty_patches_dir_fails_closed(tmp_path: Path) -> None:
    repo, clone = build_mini_repo(tmp_path)
    (repo / "bisheng-patches" / "backend" / PATCH_NAME).unlink()
    proc = run_tool(repo, "check", "--clone", str(clone))
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 1, f"空补丁目录应 Fail-Closed 退出 1，实际 {proc.returncode}:\n{combined}"
    assert "RESULT: FAIL" in combined
