#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""workflow_sync.py —— /workflow 角色提示词与技能的投影同步 + 漂移门禁。

单一真源（single source of truth）：
  <repo>/.zcode/skills/workflow/SKILL.md   总控手册
  <repo>/.zcode/agents/<role>.md            6 个角色提示词

投影目标（MCode 运行时可发现路径）：
  <repo>/.minimax/skills/workflow/SKILL.md                     项目级技能
  C:/Users/Administrator/.minimax/skills/workflow/SKILL.md      用户级技能（/workflow 任意会话可触发）
  C:/Users/Administrator/.minimax/agents/<role>/agent.md        MCode 自定义 Agent 定义

用法：
  python scripts/workflow_sync.py --sync    # 由真源重建全部投影
  python scripts/workflow_sync.py --check   # 确定性门禁：漂移即 exit 1
  python scripts/workflow_sync.py --check --strict   # 额外要求 MCode Agent 已注册

退出码：0 = 一致；1 = 漂移/缺失（门禁不通过）；2 = 参数错误。
"""

import argparse
import hashlib
import os
import sys

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC_SKILL = os.path.join(REPO_ROOT, ".zcode", "skills", "workflow", "SKILL.md")
SRC_AGENTS_DIR = os.path.join(REPO_ROOT, ".zcode", "agents")

ROLES = [
    "branch-executor",
    "branch-verifier",
    "integrator",
    "escalation-solver",
    "code-reviewer",
    "final-auditor",
]

USER_HOME = os.environ.get("USERPROFILE") or os.environ.get("HOME") or r"C:\Users\Administrator"
MINIMAX_DIR = os.path.join(USER_HOME, ".minimax")

PROJECT_SKILL_DST = os.path.join(REPO_ROOT, ".minimax", "skills", "workflow", "SKILL.md")
USER_SKILL_DST = os.path.join(MINIMAX_DIR, "skills", "workflow", "SKILL.md")
USER_AGENTS_DIR = os.path.join(MINIMAX_DIR, "agents")


def _sha256(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _read(path: str) -> str:
    with open(path, "r", encoding="utf-8") as f:
        return f.read()


def _write(path: str, text: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def _targets():
    """返回 [(真源路径, 投影路径, 标签), ...]"""
    items = [(SRC_SKILL, PROJECT_SKILL_DST, "技能-项目级"),
             (SRC_SKILL, USER_SKILL_DST, "技能-用户级")]
    for role in ROLES:
        src = os.path.join(SRC_AGENTS_DIR, role + ".md")
        dst = os.path.join(USER_AGENTS_DIR, role, "agent.md")
        items.append((src, dst, "Agent-" + role))
    return items


def cmd_sync() -> int:
    ok = 0
    for src, dst, label in _targets():
        if not os.path.isfile(src):
            print("[SKIP] 真源缺失: %s" % src)
            continue
        text = _read(src)
        _write(dst, text)
        print("[SYNC] %-22s %s  ->  %s" % (label, os.path.relpath(src, REPO_ROOT), dst))
        ok += 1
    print("SYNC_DONE count=%d" % ok)
    return 0


def cmd_check(strict: bool = False) -> int:
    """语义门禁按行尾归一后比对（LF 归一），字节级差异单独提示。

    .gitattributes 声明 `* text=auto eol=lf`，git 入库时会把 CRLF 工作树副本
    归一为 LF，因此「工作树 CRLF vs 投影 LF」属行尾归一后的等价态，不算漂移；
    只有归一后内容不同才算真漂移（exit 1）。
    """
    problems = []
    notes = []
    checked = 0
    for src, dst, label in _targets():
        if not os.path.isfile(src):
            problems.append("[真源缺失] %s" % src)
            continue
        if not os.path.isfile(dst):
            problems.append("[投影缺失] %s (%s)" % (dst, label))
            continue
        s_text = _read(src)
        d_text = _read(dst)
        s_norm = s_text.replace("\r\n", "\n").replace("\r", "\n")
        d_norm = d_text.replace("\r\n", "\n").replace("\r", "\n")
        checked += 1
        if s_norm != d_norm:
            problems.append(
                "[内容漂移] %s\n           真源 sha256=%s\n           投影 sha256=%s\n           修复：python scripts/workflow_sync.py --sync"
                % (label, _sha256(src)[:16], _sha256(dst)[:16])
            )
        else:
            s_sha, d_sha = _sha256(src), _sha256(dst)
            if s_sha != d_sha:
                notes.append("[NOTE] %s 字节级差异但行尾归一后一致（.gitattributes eol=lf 入库时归一）"
                             % label)
            print("[OK] %-22s sha256=%s" % (label, _sha256(src)[:16]))

    if strict:
        for role in ROLES:
            d = os.path.join(USER_AGENTS_DIR, role)
            if not os.path.isdir(d):
                problems.append("[Agent 未注册] %s" % d)
            else:
                print("[OK] Agent 已注册       %s" % role)

    for n in notes:
        print(n)

    if problems:
        print("\n=== 漂移问题 %d 项 ===" % len(problems))
        for p in problems:
            print(p)
        print("\nWORKFLOW_SYNC_FAIL")
        return 1
    print("\nWORKFLOW_SYNC_PASS checked=%d" % checked)
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="workflow 提示词投影同步与漂移门禁")
    ap.add_argument("--sync", action="store_true", help="由真源重建全部投影")
    ap.add_argument("--check", action="store_true", help="确定性门禁：漂移即 exit 1")
    ap.add_argument("--strict", action="store_true", help="额外要求 MCode Agent 已注册")
    args = ap.parse_args()

    if args.sync:
        return cmd_sync()
    if args.check:
        return cmd_check(strict=args.strict)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
