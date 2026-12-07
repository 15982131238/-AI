#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""workflow_sync.py —— /workflow 角色提示词与技能的投影同步 + 漂移门禁 + 真源校验。

单一真源（single source of truth）：
  <repo>/.zcode/skills/workflow/SKILL.md   总控手册
  <repo>/.zcode/agents/<role>.md            6 个角色提示词

投影目标（MCode 运行时可发现路径）：
  <repo>/.minimax/skills/workflow/SKILL.md                     项目级技能
  <user_home>/.minimax/skills/workflow/SKILL.md                用户级技能（/workflow 任意会话可触发）
  <user_home>/.minimax/agents/<role>/agent.md                  MCode 自定义 Agent 定义

用法：
  python scripts/workflow_sync.py --sync    # 由真源重建全部投影
  python scripts/workflow_sync.py --check   # 确定性门禁：漂移/真源违例即 exit 1
  python scripts/workflow_sync.py --check --strict   # 额外要求 MCode Agent 已注册

可选参数（Phase 1D 契约 K5；缺省行为与既有调用完全一致）：
  --root <目录>       真源与项目级投影的仓库根（缺省按脚本位置推导）
  --user-home <目录>  用户级投影的用户目录（缺省取 USERPROFILE/HOME）

退出码：0 = 一致；1 = 漂移/真源违例/缺失（门禁不通过）；2 = 参数错误。

Phase 1D 真源校验（契约 K5，--check 下对 6 个角色文件执行，任一失败输出一行
可定位的 ``FAIL <角色文件> <原因>`` 且整体非零）：
  ① frontmatter ``tools`` 每项 ⊆ 已知工具注册表；
  ② ``model`` 键格式匹配 ``<provider>/<model>`` 且可带 ``$<level>``；
  ③ 禁止 ``effort:`` 键（档位一律写入 model 的 $level 后缀）。
"""

import argparse
import hashlib
import os
import re
import sys

try:  # PyYAML 缺失时真源校验降级为原文扫描（仍 Fail-Closed 报 FAIL）
    import yaml
except ImportError:  # pragma: no cover
    yaml = None  # type: ignore[assignment]

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

ROLES = [
    "branch-executor",
    "branch-verifier",
    "integrator",
    "escalation-solver",
    "code-reviewer",
    "final-auditor",
]

USER_HOME = os.environ.get("USERPROFILE") or os.environ.get("HOME") or r"C:\Users\Administrator"

# ---------------------------------------------------------------------------
# Phase 1D 契约 K5：真源 frontmatter 校验常量
# ---------------------------------------------------------------------------
#: 已知工具注册表（契约 K5 逐字）
KNOWN_TOOLS = {
    "Bash", "Read", "Grep", "Glob", "Write", "Edit", "WebFetch", "WebSearch",
    "TodoWrite", "Agent", "SendMessage", "Skill", "AskUserQuestion",
}

#: model 键格式：<provider>/<model> 且可带 $<level>（provider/model 段不允许
#: 出现斜杠与空白；level 段为字母数字/下划线/连字符）
MODEL_PATTERN = re.compile(
    r"^[A-Za-z0-9][A-Za-z0-9._-]*/[A-Za-z0-9][A-Za-z0-9._-]*(\$[A-Za-z0-9][A-Za-z0-9_-]*)?$"
)


def _resolve_root(root: str | None) -> str:
    """仓库根：显式 --root 优先，否则按脚本位置推导（既有行为）。"""
    return root if root else REPO_ROOT


def _resolve_user_home(user_home: str | None) -> str:
    """用户目录：显式 --user-home 优先，否则取用户目录（既有行为）。"""
    return user_home if user_home else USER_HOME


def _src_skill(root: str) -> str:
    return os.path.join(root, ".zcode", "skills", "workflow", "SKILL.md")


def _src_agents_dir(root: str) -> str:
    return os.path.join(root, ".zcode", "agents")


def _project_skill_dst(root: str) -> str:
    return os.path.join(root, ".minimax", "skills", "workflow", "SKILL.md")


def _user_skill_dst(user_home: str) -> str:
    return os.path.join(user_home, ".minimax", "skills", "workflow", "SKILL.md")


def _user_agents_dir(user_home: str) -> str:
    return os.path.join(user_home, ".minimax", "agents")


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


def _targets(root: str | None = None, user_home: str | None = None):
    """返回 [(真源路径, 投影路径, 标签), ...]（缺省 = 既有调用形态，零变化）。"""
    r = _resolve_root(root)
    uh = _resolve_user_home(user_home)
    items = [(_src_skill(r), _project_skill_dst(r), "技能-项目级"),
             (_src_skill(r), _user_skill_dst(uh), "技能-用户级")]
    agents_dir = _src_agents_dir(r)
    user_agents_dir = _user_agents_dir(uh)
    for role in ROLES:
        src = os.path.join(agents_dir, role + ".md")
        dst = os.path.join(user_agents_dir, role, "agent.md")
        items.append((src, dst, "Agent-" + role))
    return items


# ---------------------------------------------------------------------------
# Phase 1D 契约 K5：真源 frontmatter 校验（tools / model / 禁 effort）
# ---------------------------------------------------------------------------
def _parse_frontmatter(text: str):
    """解析文件头部 ``---`` 围栏 frontmatter → (dict | None, 错误原因 | None)。

    无围栏 → (None, "缺少 frontmatter 块")；YAML 解析失败或非映射 → (None, 原因)。
    """
    lines = text.split("\n")
    if not lines or lines[0].strip() != "---":
        return None, "缺少 frontmatter 块（须以 --- 行开头）"
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            block = "\n".join(lines[1:idx])
            if yaml is None:
                # 无 PyYAML 环境：降级为逐行键扫描（仍可判定三项违例形态）
                return {"__raw_lines__": block.split("\n")}, None
            try:
                data = yaml.safe_load(block)
            except Exception as exc:
                return None, f"frontmatter 不是合法 YAML：{type(exc).__name__}: {exc}"
            if data is None:
                data = {}
            if not isinstance(data, dict):
                return None, f"frontmatter 必须是键值映射，实际 {type(data).__name__}"
            return data, None
    return None, "frontmatter 缺少闭合 --- 行"


def validate_role_frontmatter(text: str) -> list[str]:
    """契约 K5 三项校验，返回原因清单（空 = 通过；调用方负责拼 FAIL 行）。"""
    data, err = _parse_frontmatter(text)
    reasons: list[str] = []
    if err is not None:
        reasons.append(err)
        return reasons

    raw_mode = "__raw_lines__" in data
    keys = set()
    if raw_mode:
        for line in data["__raw_lines__"]:
            stripped = line.strip()
            if stripped and not stripped.startswith("#") and ":" in stripped:
                keys.add(stripped.split(":", 1)[0].strip())
        tools_lines = [ln.strip().lstrip("- ").strip()
                       for ln in data["__raw_lines__"]
                       if ln.strip().startswith("- ")]
        model_value = None
        for ln in data["__raw_lines__"]:
            if ln.strip().startswith("model:"):
                model_value = ln.split(":", 1)[1].strip()
        effort_value = None
        for ln in data["__raw_lines__"]:
            if ln.strip().startswith("effort:"):
                effort_value = ln.split(":", 1)[1].strip()
    else:
        keys = set(data.keys())
        tools_lines = data.get("tools") if isinstance(data.get("tools"), list) else None
        model_value = data.get("model")
        effort_value = data.get("effort")

    # ③ 禁止 effort 键（档位一律写入 model 的 $level 后缀）。
    #    双形态防御（保守方向，宁可误杀）：frontmatter 键 + 全文行首
    #    ``effort:`` 词法形态（覆盖"植入到正文围栏"等非标准篡改位置）。
    if "effort" in keys or effort_value is not None:
        reasons.append(
            "禁止使用 effort 键（档位写入 model 的 $level 后缀，如 model: provider/model$medium）"
        )
    else:
        for line in text.split("\n"):
            if line.lstrip().startswith("effort:") or line.strip() == "effort:":
                reasons.append(
                    "检测到 effort: 键形态（含正文围栏内），禁止使用"
                    "（档位写入 model 的 $level 后缀）"
                )
                break

    # ① tools 每项 ⊆ 已知工具注册表（tools 缺省合法——部分角色不限定工具）
    if "tools" in keys or tools_lines is not None:
        if tools_lines is None:
            reasons.append("tools 键存在但不是列表")
        else:
            unknown = [str(t) for t in tools_lines if str(t) not in KNOWN_TOOLS]
            if unknown:
                reasons.append("tools 含未知工具: " + ", ".join(sorted(set(unknown))))

    # ② model 键格式（缺 key / 非 str / 不匹配均 FAIL，Fail-Closed）
    if "model" not in keys:
        reasons.append("缺少 model 键（角色文件必须声明 model: provider/model[$level]）")
    elif not isinstance(model_value, str) or not MODEL_PATTERN.match(model_value):
        reasons.append(
            "model 格式非法（须为 <provider>/<model> 且可带 $<level>）: "
            + ("" if model_value is None else str(model_value))
        )

    return reasons


def cmd_sync(root: str | None = None, user_home: str | None = None) -> int:
    r = _resolve_root(root)
    ok = 0
    for src, dst, label in _targets(root, user_home):
        if not os.path.isfile(src):
            print("[SKIP] 真源缺失: %s" % src)
            continue
        text = _read(src)
        _write(dst, text)
        print("[SYNC] %-22s %s  ->  %s" % (label, os.path.relpath(src, r), dst))
        ok += 1
    print("SYNC_DONE count=%d" % ok)
    return 0


def cmd_check(strict: bool = False, root: str | None = None,
              user_home: str | None = None) -> int:
    """语义门禁按行尾归一后比对（LF 归一），字节级差异单独提示。

    .gitattributes 声明 `* text=auto eol=lf`，git 入库时会把 CRLF 工作树副本
    归一为 LF，因此「工作树 CRLF vs 投影 LF」属行尾归一后的等价态，不算漂移；
    只有归一后内容不同才算真漂移（exit 1）。

    Phase 1D 契约 K5：另对 <root>/.zcode/agents/<role>.md 逐文件做真源
    frontmatter 校验（tools 注册表 / model 格式 / 禁 effort），任一失败输出
    一行可定位的 ``FAIL <角色文件> <原因>`` 并计入非零退出。
    """
    r = _resolve_root(root)
    agents_dir = _src_agents_dir(r)
    problems = []
    notes = []
    checked = 0
    for src, dst, label in _targets(root, user_home):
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

    # 真源 frontmatter 校验（契约 K5 三项；角色文件逐一 FAIL 行可定位）
    for role in ROLES:
        src = os.path.join(agents_dir, role + ".md")
        rel = os.path.relpath(src, r).replace("\\", "/")
        if not os.path.isfile(src):
            problems.append("FAIL %s 真源文件缺失" % rel)
            continue
        for reason in validate_role_frontmatter(_read(src)):
            problems.append("FAIL %s %s" % (rel, reason))

    if strict:
        user_agents_dir = _user_agents_dir(_resolve_user_home(user_home))
        for role in ROLES:
            d = os.path.join(user_agents_dir, role)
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
    ap.add_argument("--check", action="store_true", help="确定性门禁：漂移/真源违例即 exit 1")
    ap.add_argument("--strict", action="store_true", help="额外要求 MCode Agent 已注册")
    ap.add_argument("--root", default=None, help="仓库根（缺省按脚本位置推导；Phase 1D K5）")
    ap.add_argument("--user-home", dest="user_home", default=None,
                    help="用户目录（缺省取用户目录；Phase 1D K5）")
    args = ap.parse_args()

    if args.sync:
        return cmd_sync(root=args.root, user_home=args.user_home)
    if args.check:
        return cmd_check(strict=args.strict, root=args.root, user_home=args.user_home)
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
