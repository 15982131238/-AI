#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_ci_local_replay.py —— CI 等价复现工具的单元用例（批次 20261207-2103-launch-blockers · 分支 B · 契约 K14）

范围（**不建虚拟环境、不触网**）：
    * 工作流解析：步骤抽取、run 多行拆分、env 提取、步骤类别判定；
    * PyYAML 1.1 的 ``on:`` 布尔键陷阱必须被兼容（不得抛错、不得漏步骤）；
    * 命令执行封装：退出码必须被**真实**判读（失败非 0 / 成功 0）；
    * 环境变量拼装与 venv 可执行目录判定。

纪律：
    * 被测脚本以 ``importlib.util.spec_from_file_location`` + **唯一模块名**加载
      （tests/conftest.py 的会话级守卫会拦截通用顶层名污染）；
    * 合成工作流夹具位于 ``tests/fixtures/synthetic_deploy_ci_workflow.yml``
      （白名单只允许 ``tests/fixtures/synthetic_deploy_*`` 前缀，故沿用该前缀）。
"""

from __future__ import annotations

import importlib.util
import os
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "ci_local_replay.py"
FIXTURE_WORKFLOW = REPO_ROOT / "tests" / "fixtures" / "synthetic_deploy_ci_workflow.yml"

#: 被测脚本的唯一模块名（严禁用 ci_local_replay 之类可能与入口同名碰撞的名字）
_MODULE_NAME = "jty_scripts_ci_local_replay"


def _load_module():
    spec = importlib.util.spec_from_file_location(_MODULE_NAME, SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


replay = _load_module()


# ---------------------------------------------------------------------------
# 工作流解析
# ---------------------------------------------------------------------------
class TestWorkflowParsing:
    """合成工作流夹具的解析结果必须精确可预期。"""

    def test_parses_expected_steps(self) -> None:
        text = FIXTURE_WORKFLOW.read_text(encoding="utf-8")
        steps = replay.parse_ci_steps(text)
        names = [step.name for step in steps]
        assert names == ["安装 bandit 与 pytest", "Bandit 静态安全扫描", "pytest 回归测试"], names

    def test_step_kinds_are_classified(self) -> None:
        text = FIXTURE_WORKFLOW.read_text(encoding="utf-8")
        kinds = [step.kind for step in replay.parse_ci_steps(text)]
        assert kinds == ["install", "bandit", "pytest"], kinds

    def test_step_env_is_extracted(self) -> None:
        text = FIXTURE_WORKFLOW.read_text(encoding="utf-8")
        steps = replay.parse_ci_steps(text)
        pytest_step = steps[-1]
        assert pytest_step.env == {"PYTHONUTF8": "1"}, pytest_step.env

    def test_steps_without_run_are_ignored(self) -> None:
        """``uses:`` 步骤（检出仓库）没有 run，必须被忽略。"""
        text = FIXTURE_WORKFLOW.read_text(encoding="utf-8")
        steps = replay.parse_ci_steps(text)
        assert all("检出仓库" != step.name for step in steps)

    def test_on_boolean_key_is_tolerated(self) -> None:
        """PyYAML 1.1 把 ``on:`` 读成布尔键 True，解析不得抛错、不得漏步骤。"""
        text = FIXTURE_WORKFLOW.read_text(encoding="utf-8")
        assert "on:" in text
        steps = replay.parse_ci_steps(text)  # 不抛异常即为通过
        assert len(steps) == 3

    def test_select_ci_steps_picks_three(self) -> None:
        text = FIXTURE_WORKFLOW.read_text(encoding="utf-8")
        selected = replay.select_ci_steps(replay.parse_ci_steps(text))
        assert [step.kind for step in selected] == ["install", "bandit", "pytest"]

    def test_split_run_lines_keeps_verbatim(self) -> None:
        text = FIXTURE_WORKFLOW.read_text(encoding="utf-8")
        install = next(
            step for step in replay.parse_ci_steps(text) if step.kind == "install"
        )
        lines = replay.split_run_lines(install.run)
        assert lines == [
            "python -m pip install --upgrade pip",
            "pip install bandit==1.7.4 pbr pytest -r jty-extensions/requirements.txt",
        ]

    def test_malformed_workflow_yields_no_steps(self) -> None:
        """反例：结构不合法的原文必须被安全忽略（返回空列表，不抛异常）。"""
        assert replay.parse_ci_steps("not: [a, b") == [] or replay.parse_ci_steps("not: [a, b") == []
        assert replay.parse_ci_steps("just a string") == []
        assert replay.parse_ci_steps("jobs: 123") == []

    def test_real_workflow_uses_single_source_requirements(self) -> None:
        """真实 ci-security.yml 的安装行必须引用单一真源（契约 K12）。"""
        text = (REPO_ROOT / ".github" / "workflows" / "ci-security.yml").read_text(
            encoding="utf-8"
        )
        install = next(
            step for step in replay.parse_ci_steps(text) if step.kind == "install"
        )
        joined = "\n".join(replay.split_run_lines(install.run))
        assert "-r jty-extensions/requirements.txt" in joined
        assert "bandit==1.7.4" in joined


# ---------------------------------------------------------------------------
# 命令执行封装
# ---------------------------------------------------------------------------
class TestCommandExecution:
    """退出码判读必须真实有效（非空转自证）。"""

    def test_failing_command_returns_non_zero(self) -> None:
        env = replay.build_env(os.environ, {})
        code = replay.run_command(
            f'"{sys.executable}" -c "raise SystemExit(3)"', cwd=REPO_ROOT, env=env
        )
        assert code == 3, f"失败命令的退出码应被如实判读为 3，实得 {code}"

    def test_succeeding_command_returns_zero(self) -> None:
        env = replay.build_env(os.environ, {})
        code = replay.run_command(
            f'"{sys.executable}" -c "print(1)"', cwd=REPO_ROOT, env=env
        )
        assert code == 0, f"成功命令的退出码应为 0，实得 {code}"

    def test_build_env_overrides_and_keeps_base(self) -> None:
        env = replay.build_env({"JTY_KEEP": "1"}, {"JTY_EXTRA": "2"})
        assert env["JTY_KEEP"] == "1"
        assert env["JTY_EXTRA"] == "2"

    def test_venv_bin_dir_matches_platform(self, tmp_path: Path) -> None:
        expected = "Scripts" if os.name == "nt" else "bin"
        assert replay.venv_bin_dir(tmp_path).name == expected
