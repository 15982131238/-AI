# -*- coding: utf-8 -*-
"""tests/test_workflow_sync.py —— 真源校验增强用例（Phase 1D · 分支 F · 契约 K5）。

验收覆盖（派单 F5/F6）：
- 三种违规（effort 键 / tools 未知工具 / model 格式非法）逐一：tmp_path 合成副本
  上 ``--check --strict`` **非零**退出且输出含对应 ``FAIL <角色文件> <原因>`` 行；
- 无违规副本：真源 + 三处投影齐备 → 退出码 0（门禁非空转的对照面）；
- ``--root`` / ``--user-home`` 生效性（差分证明）：同一脚本、不同参数指向不同
  树，结果随之切换（证明检查的是参数指定的树，而非脚本位置/真实用户目录）。

导入纪律：断言脚本以 ``importlib.util.spec_from_file_location`` 唯一私有名加载；
CLI 级验证用 subprocess 真实退出码（重定向口径由用例内捕获 stdout 直接断言）。

红线对应：红线 7（合成数据可辨识——副本全部位于 tmp_path 且内容为合成口径）。
"""

from __future__ import annotations

import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT = REPO_ROOT / "scripts" / "workflow_sync.py"

ROLES = [
    "branch-executor",
    "branch-verifier",
    "integrator",
    "escalation-solver",
    "code-reviewer",
    "final-auditor",
]

SYNTHETIC_SKILL = """# 合成总控手册（tests 专用，非真源）
用法：仅用于 workflow_sync 门禁测试。
"""

#: 合法角色 frontmatter 模板（model 带 $level；部分角色无 tools —— 合法形态）
def _role_text(name: str, *, tools: list[str] | None = None, model: str = "synthetic/synth-model$medium") -> str:
    lines = [
        "---",
        f"name: {name}",
        'description: "合成角色（tests 专用，非真源）"',
        f"model: {model}",
    ]
    if tools is not None:
        lines.append("tools:")
        lines.extend(f"  - {t}" for t in tools)
    lines.append("---")
    lines.append("")
    lines.append("# 合成角色正文")
    return "\n".join(lines) + "\n"


def _expected_role_text(role: str) -> str:
    """真源/投影共用的标准角色内容（唯一内容源，杜绝补齐时不一致导致假漂移）。"""
    tools = ["Bash", "Read"] if role.endswith(("verifier", "reviewer", "auditor")) else None
    return _role_text(role, tools=tools)


def _make_clean_copy(root: Path, user_home: Path) -> None:
    """构造无违规副本：真源 + 项目级投影 + 用户级投影（全部合成内容）。"""
    skill_src = root / ".zcode" / "skills" / "workflow" / "SKILL.md"
    skill_src.parent.mkdir(parents=True, exist_ok=True)
    skill_src.write_text(SYNTHETIC_SKILL, encoding="utf-8", newline="\n")
    for role in ROLES:
        role_path = root / ".zcode" / "agents" / f"{role}.md"
        role_path.parent.mkdir(parents=True, exist_ok=True)
        role_path.write_text(_expected_role_text(role), encoding="utf-8", newline="\n")
    # 项目级投影
    proj_skill = root / ".minimax" / "skills" / "workflow" / "SKILL.md"
    proj_skill.parent.mkdir(parents=True, exist_ok=True)
    proj_skill.write_text(SYNTHETIC_SKILL, encoding="utf-8", newline="\n")
    # 用户级投影
    user_skill = user_home / ".minimax" / "skills" / "workflow" / "SKILL.md"
    user_skill.parent.mkdir(parents=True, exist_ok=True)
    user_skill.write_text(SYNTHETIC_SKILL, encoding="utf-8", newline="\n")
    for role in ROLES:
        agent_md = user_home / ".minimax" / "agents" / role / "agent.md"
        agent_md.parent.mkdir(parents=True, exist_ok=True)
        agent_md.write_text(_expected_role_text(role), encoding="utf-8", newline="\n")


def _run_check(*extra_args: str) -> tuple[int, str]:
    """subprocess 真实跑 --check --strict，返回 (真实退出码, 合并输出)。"""
    env = dict(os.environ)
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run(
        [sys.executable, "-X", "utf8", str(SCRIPT), "--check", "--strict", *extra_args],
        capture_output=True,
        env=env,
        timeout=60,
    )
    out = proc.stdout.decode("utf-8", errors="replace") + proc.stderr.decode("utf-8", errors="replace")
    return proc.returncode, out


# ---------------------------------------------------------------------------
# 非空转对照面：无违规副本 → 0（且 --root/--user-home 两个参数都生效）
# ---------------------------------------------------------------------------
def test_clean_copy_passes_with_root_and_user_home(tmp_path: Path) -> None:
    """无违规副本：真源 + 全部投影齐备 → exit 0（PASS 尾标）。"""
    root = tmp_path / "repo"
    user_home = tmp_path / "home"
    _make_clean_copy(root, user_home)
    code, out = _run_check("--root", str(root), "--user-home", str(user_home))
    assert code == 0, f"无违规副本必须通过：exit={code}\n{out}"
    assert "WORKFLOW_SYNC_PASS" in out


# ---------------------------------------------------------------------------
# 三种违规逐一：非零 + FAIL 行正确
# ---------------------------------------------------------------------------
def test_effort_key_rejected_with_fail_line(tmp_path: Path) -> None:
    """违规①：植入 effort: medium → 非零 + FAIL 行含角色文件与 effort 原因。"""
    root = tmp_path / "repo"
    user_home = tmp_path / "home"
    _make_clean_copy(root, user_home)
    target = root / ".zcode" / "agents" / "branch-executor.md"
    target.write_text(
        _role_text("branch-executor") + "\n"
        "## 追加\n\n---\neffort: medium\n---\n",
        encoding="utf-8", newline="\n",
    )
    code, out = _run_check("--root", str(root), "--user-home", str(user_home))
    assert code != 0, f"effort 违例必须非零：\n{out}"
    assert "FAIL .zcode/agents/branch-executor.md" in out
    assert "effort" in out


def test_effort_in_frontmatter_rejected(tmp_path: Path) -> None:
    """违规①（frontmatter 内形态）：effort: 位于围栏内 → 同样 FAIL（F6 形态）。"""
    root = tmp_path / "repo"
    user_home = tmp_path / "home"
    _make_clean_copy(root, user_home)
    target = root / ".zcode" / "agents" / "integrator.md"
    target.write_text(
        _role_text("integrator").replace(
            "model: synthetic/synth-model$medium",
            "model: synthetic/synth-model$medium\neffort: medium",
        ),
        encoding="utf-8", newline="\n",
    )
    code, out = _run_check("--root", str(root), "--user-home", str(user_home))
    assert code != 0
    assert "FAIL .zcode/agents/integrator.md" in out
    assert "effort" in out


def test_unknown_tool_rejected_with_fail_line(tmp_path: Path) -> None:
    """违规②：tools 含未知工具 SyntheticTool → 非零 + FAIL 行点名该工具。"""
    root = tmp_path / "repo"
    user_home = tmp_path / "home"
    _make_clean_copy(root, user_home)
    target = root / ".zcode" / "agents" / "branch-verifier.md"
    target.write_text(
        _role_text("branch-verifier", tools=["Bash", "Read", "SyntheticTool"]),
        encoding="utf-8", newline="\n",
    )
    code, out = _run_check("--root", str(root), "--user-home", str(user_home))
    assert code != 0
    assert "FAIL .zcode/agents/branch-verifier.md" in out
    assert "SyntheticTool" in out


def test_invalid_model_format_rejected_with_fail_line(tmp_path: Path) -> None:
    """违规③：model 无斜杠（缺 provider 段）→ 非零 + FAIL 行 model 格式原因。"""
    root = tmp_path / "repo"
    user_home = tmp_path / "home"
    _make_clean_copy(root, user_home)
    target = root / ".zcode" / "agents" / "code-reviewer.md"
    target.write_text(
        _role_text("code-reviewer", tools=["Bash"], model="minimax-M4$high"),
        encoding="utf-8", newline="\n",
    )
    code, out = _run_check("--root", str(root), "--user-home", str(user_home))
    assert code != 0
    assert "FAIL .zcode/agents/code-reviewer.md" in out
    assert "model 格式非法" in out


def test_missing_model_key_rejected(tmp_path: Path) -> None:
    """违规③补充：model 键整体缺失 → FAIL（Fail-Closed）。"""
    root = tmp_path / "repo"
    user_home = tmp_path / "home"
    _make_clean_copy(root, user_home)
    target = root / ".zcode" / "agents" / "escalation-solver.md"
    target.write_text(
        _role_text("escalation-solver").replace("model: synthetic/synth-model$medium\n", ""),
        encoding="utf-8", newline="\n",
    )
    assert "model:" not in target.read_text(encoding="utf-8")
    code, out = _run_check("--root", str(root), "--user-home", str(user_home))
    assert code != 0
    assert "FAIL .zcode/agents/escalation-solver.md" in out


# ---------------------------------------------------------------------------
# --root / --user-home 生效性（差分证明）
# ---------------------------------------------------------------------------
def test_root_flag_switches_checked_tree(tmp_path: Path) -> None:
    """差分：同一脚本，--root 指向违例副本 → 非零；指向洁净副本 → 0。
    （若 --root 被忽略，两次结果必然相同——本用例即失效。）"""
    bad_root = tmp_path / "bad"
    good_root = tmp_path / "good"
    bad_home = tmp_path / "bad-home"
    good_home = tmp_path / "good-home"
    _make_clean_copy(bad_root, bad_home)
    _make_clean_copy(good_root, good_home)
    (bad_root / ".zcode" / "agents" / "final-auditor.md").write_text(
        _role_text("final-auditor", tools=["Bash", "Read", "GhostTool"]),
        encoding="utf-8", newline="\n",
    )
    code_bad, out_bad = _run_check("--root", str(bad_root), "--user-home", str(bad_home))
    code_good, out_good = _run_check("--root", str(good_root), "--user-home", str(good_home))
    assert code_bad != 0 and "FAIL .zcode/agents/final-auditor.md" in out_bad
    assert code_good == 0, out_good


def test_user_home_flag_switches_projection_tree(tmp_path: Path) -> None:
    """差分：--user-home 指向空目录 → strict 因 Agent 未注册非零（并点名该目录）；
    补齐该目录投影后 → 0。（若 --user-home 被忽略而读真实用户目录，两次必同。）"""
    root = tmp_path / "repo"
    empty_home = tmp_path / "empty-home"
    _make_clean_copy(root, empty_home / "unused")  # 确保项目级投影在 root 下齐备
    # 重新构造：项目级投影在 root，用户级投影先不给
    code_bad, out_bad = _run_check("--root", str(root), "--user-home", str(empty_home))
    assert code_bad != 0
    assert "[Agent 未注册]" in out_bad
    assert str(empty_home) in out_bad, "未注册路径必须指向 --user-home 指定目录"
    # 补齐用户级投影（内容与真源完全一致，复用唯一内容源）→ 复跑为 0（ON/OFF 双向证明）
    user_skill = empty_home / ".minimax" / "skills" / "workflow" / "SKILL.md"
    user_skill.parent.mkdir(parents=True, exist_ok=True)
    user_skill.write_text(SYNTHETIC_SKILL, encoding="utf-8", newline="\n")
    for role in ROLES:
        agent_md = empty_home / ".minimax" / "agents" / role / "agent.md"
        agent_md.parent.mkdir(parents=True, exist_ok=True)
        agent_md.write_text(_expected_role_text(role), encoding="utf-8", newline="\n")
    code_ok, out_ok = _run_check("--root", str(root), "--user-home", str(empty_home))
    assert code_ok == 0, out_ok


# ---------------------------------------------------------------------------
# 单元级：validate_role_frontmatter 直接断言（不依赖 subprocess）
# ---------------------------------------------------------------------------
def _load_module():
    spec = importlib.util.spec_from_file_location("jty_workflow_sync_test", str(SCRIPT))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_validate_frontmatter_accepts_legal_forms() -> None:
    """正例：model 带/不带 $level、tools 空、无 tools 键 —— 全部通过。"""
    module = _load_module()
    assert module.validate_role_frontmatter(_role_text("r1")) == []
    assert module.validate_role_frontmatter(
        _role_text("r2", model="synthetic/synth-model")
    ) == []
    assert module.validate_role_frontmatter(
        _role_text("r3", tools=["Bash", "Read", "Grep", "Glob", "Write", "Edit",
                                "WebFetch", "WebSearch", "TodoWrite", "Agent",
                                "SendMessage", "Skill", "AskUserQuestion"])
    ) == []


@pytest.mark.parametrize(
    "text",
    [
        "body without frontmatter\n",
        "---\nname: x\n",  # 缺闭合围栏
        "---\n: : broken\n---\n",  # YAML 解析失败
    ],
    ids=["无围栏", "缺闭合", "坏 YAML"],
)
def test_validate_frontmatter_fail_closed_on_malformed(text: str) -> None:
    """形态非法（无围栏/缺闭合/坏 YAML）→ 至少一条原因（Fail-Closed）。"""
    module = _load_module()
    reasons = module.validate_role_frontmatter(text)
    assert reasons, f"形态非法必须给出原因：{text!r}"


def test_model_pattern_allows_level_and_rejects_bad() -> None:
    """model 正则边界：合法 provider/model$level；非法：无斜杠 / 多斜杠 / 空 level。"""
    module = _load_module()
    match = module.MODEL_PATTERN.match
    assert match("minimax/MiniMax-M3.1-Flash$medium")
    assert match("minimax/MiniMax-M4")
    assert match("synthetic/synth.model_1-x$high")
    assert not match("minimax-M4")           # 无 provider 斜杠
    assert not match("a/b/c")                # 多斜杠
    assert not match("minimax/M4$")          # 空 level
    assert not match("/M4")                  # 空 provider
    assert not match("minimax/ M4")          # 含空白
