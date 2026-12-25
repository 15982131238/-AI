#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
test_bisheng_cve_assert.py —— assert_bisheng_cve.py（K8 三 CVE 源码级核验）测试。

硬约束（派单契约 + 红线 7 + 测试纪律）：
  * 合成夹具：tests/fixtures/synthetic_bisheng_src/protected/**（全部合成、
    SYNTHETIC 可辨识、位于 gitleaks allowlist 前缀 tests/fixtures/synthetic_ 之下）；
  * "缺任一证据 → 1" 的反例在运行时以 tmp_path 副本做文本手术构造，
    不在仓库内新增多棵反例树；替换值一律 SYNTHETIC 可辨识、非真实密钥形态；
  * 被测模块以 importlib.util.spec_from_file_location 唯一名加载，
    不向 pytest 进程注入通用顶层名（tests/conftest.py 守卫纪律）；
  * 通过 subprocess 真实调用 CLI，只认真实退出码与真实 stdout/JSON 输出；
  * 基座真实源码不在本测试触达（E3 由验收命令单独对真实基座执行）。
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# 被测脚本与合成夹具树
SCRIPT_PATH = Path(__file__).resolve().parents[1] / "scripts" / "assert_bisheng_cve.py"
FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "synthetic_bisheng_src"
PROTECTED_TREE = FIXTURE_ROOT / "protected"

# 合成树内的目标文件（相对路径，与核验脚本的 target 常量一致）
REL_SETTINGS = "core/config/settings.py"
REL_JWT_SECRET = "user/domain/services/jwt_secret.py"
REL_WORKFLOW = "api/v1/workflow.py"
REL_OPEN_WORKFLOW = "open_endpoints/api/endpoints/workflow.py"
REL_KNOWLEDGE_SERVICE = "knowledge/domain/services/knowledge_service.py"


def load_script_module():
    """以唯一模块名加载被测脚本（仅用于纯函数级单元断言）。

    Python 3.12 的 dataclass 装饰器在应用期会经 ``sys.modules`` 解析模块级
    注解名字，因此执行前须把模块注册进 ``sys.modules``；执行后按 ``__file__``
    归属校验撤销**本人插入**的条目（teardown 纪律：非本人新增一律不删）。
    """
    name = "jty_assert_bisheng_cve"
    spec = importlib.util.spec_from_file_location(name, SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        registered = sys.modules.get(name)
        if registered is not None and getattr(registered, "__file__", None) == str(SCRIPT_PATH):
            del sys.modules[name]
    return module


def run_cli(args: list[str]) -> subprocess.CompletedProcess:
    """以当前解释器真实执行 assert_bisheng_cve.py，捕获 stdout/stderr 与退出码。"""
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=60,
    )


def copy_protected_tree(tmp_path: Path) -> Path:
    """把 protected 合成树复制到临时目录（反例手术只改副本，不污染夹具）。"""
    target = tmp_path / "src"
    shutil.copytree(PROTECTED_TREE, target)
    return target


def rewrite(target: Path, rel: str, old: str, new: str, count: int = 1) -> None:
    """对副本内指定文件做文本手术，并断言替换确实发生（前提自证）。"""
    path = target / rel
    text = path.read_text(encoding="utf-8")
    assert old in text, f"前提失效：{rel} 中未找到待替换片段"
    replaced = text.replace(old, new, count)
    path.write_text(replaced, encoding="utf-8")


def assert_three_cves(stdout: str) -> None:
    """stdout 必须逐项列出三 CVE 结论行。"""
    for cve in ("CVE-2026-130840", "CVE-2026-135211", "CVE-2026-111363"):
        assert cve in stdout, f"stdout 缺少 {cve} 结论行:\n{stdout}"


def assert_cve_evidence_lines(stdout: str, cve: str, min_count: int = 1) -> int:
    """统计某 CVE 段内 '证据 <file>:<line>:' 形态的行数（证据必须带 文件:行号）。"""
    in_section = False
    count = 0
    for line in stdout.splitlines():
        if line.strip().startswith(f"[{cve}]"):
            in_section = True
            continue
        if in_section and line.strip().startswith("[CVE-"):
            break
        if in_section and "证据 " in line and ":" in line.split("证据 ", 1)[1]:
            count += 1
    assert count >= min_count, f"{cve} 证据行不足 {min_count} 条:\n{stdout}"
    return count


# ---------------------------------------------------------------------------
# 参数错误 → 退出码 3
# ---------------------------------------------------------------------------
def test_usage_errors_exit_3(tmp_path: Path) -> None:
    # 无参（--source-dir 缺失）
    proc = run_cli([])
    assert proc.returncode == 3, f"无参应退出 3，实际 {proc.returncode}\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    assert "--source-dir" in proc.stderr

    # --source-dir 指向不存在的路径
    proc = run_cli(["--source-dir", str(tmp_path / "no_such_dir")])
    assert proc.returncode == 3, f"不存在路径应退出 3，实际 {proc.returncode}"

    # --source-dir 指向文件而非目录
    plain_file = tmp_path / "plain.txt"
    plain_file.write_text("synthetic", encoding="utf-8")
    proc = run_cli(["--source-dir", str(plain_file)])
    assert proc.returncode == 3, f"非目录应退出 3，实际 {proc.returncode}"

    # 未知参数
    proc = run_cli(["--definitely-not-a-flag"])
    assert proc.returncode == 3, f"未知参数应退出 3，实际 {proc.returncode}"


# ---------------------------------------------------------------------------
# 正例：protected 合成树（含全部防护证据）→ 0 且三 CVE 证据齐
# ---------------------------------------------------------------------------
def test_protected_tree_all_pass() -> None:
    proc = run_cli(["--source-dir", str(PROTECTED_TREE)])
    assert proc.returncode == 0, (
        f"protected 树应退出 0，实际 {proc.returncode}\nstdout: {proc.stdout}\nstderr: {proc.stderr}"
    )
    assert_three_cves(proc.stdout)
    # 三 CVE 各自至少一条 文件:行号 证据
    assert_cve_evidence_lines(proc.stdout, "CVE-2026-130840", min_count=2)
    assert_cve_evidence_lines(proc.stdout, "CVE-2026-135211", min_count=5)
    assert_cve_evidence_lines(proc.stdout, "CVE-2026-111363", min_count=2)
    assert "结论: 3/3" in proc.stdout


def test_json_report_valid_and_three_cves(tmp_path: Path) -> None:
    report_path = tmp_path / "report.json"
    proc = run_cli(["--source-dir", str(PROTECTED_TREE), "--json", str(report_path)])
    assert proc.returncode == 0

    assert report_path.is_file(), "JSON 报告未落盘"
    report = json.loads(report_path.read_text(encoding="utf-8"))  # 合法 JSON
    assert report["schema"] == "bisheng_cve_assert_report/v1"
    assert len(report["results"]) == 3, f"JSON 必须含三项结论: {report['results']}"
    assert {r["cve"] for r in report["results"]} == {
        "CVE-2026-130840", "CVE-2026-135211", "CVE-2026-111363",
    }
    assert all(r["status"] == "pass" for r in report["results"])
    # 每项的证据均带 文件:行号 + 代码行
    for cve_result in report["results"]:
        codes = [ev for c in cve_result["checks"] for ev in c["evidence"]]
        assert codes, f"{cve_result['cve']} 无证据"
        for ev in codes:
            assert ev["file"] and ev["line"] >= 1 and ev["code"].strip()


# ---------------------------------------------------------------------------
# 反例：缺任一防护证据 → 1（在 tmp 副本上做文本手术）
# ---------------------------------------------------------------------------
def test_missing_service_ownership_guard_fail(tmp_path: Path) -> None:
    """CVE-2026-111363 服务层归属校验缺失（真实基座当前形态）→ 1。"""
    target = copy_protected_tree(tmp_path)
    rewrite(
        target, REL_KNOWLEDGE_SERVICE,
        "        cls.permission_service.ensure_knowledge_read_sync(login_user, file_id)\n",
        "",
    )
    proc = run_cli(["--source-dir", str(target)])
    assert proc.returncode == 1, f"缺归属校验应退出 1，实际 {proc.returncode}\n{proc.stdout}"
    assert_three_cves(proc.stdout)
    # 无法静态证明的输出必须含"已检索"位置与"无法静态证明"表述
    assert "无法静态证明" in proc.stdout
    assert "已检索" in proc.stdout

    report = _run_json(tmp_path, target)
    by_cve = {r["cve"]: r["status"] for r in report["results"]}
    assert by_cve == {
        "CVE-2026-130840": "pass",
        "CVE-2026-135211": "pass",
        "CVE-2026-111363": "fail",
    }


def test_missing_run_once_login_dependency_fail(tmp_path: Path) -> None:
    """CVE-2026-135211 内部 run_once 端点登录依赖被移除 → 1。"""
    target = copy_protected_tree(tmp_path)
    rewrite(
        target, REL_WORKFLOW,
        "    login_user: UserPayload = Depends(UserPayload.get_login_user),\n",
        "",
    )
    proc = run_cli(["--source-dir", str(target)])
    assert proc.returncode == 1, f"缺 run_once 登录依赖应退出 1，实际 {proc.returncode}\n{proc.stdout}"
    report = _run_json(tmp_path, target)
    by_cve = {r["cve"]: r["status"] for r in report["results"]}
    assert by_cve["CVE-2026-135211"] == "fail"
    assert by_cve["CVE-2026-130840"] == "pass"


def test_missing_open_api_scope_fail(tmp_path: Path) -> None:
    """CVE-2026-135211 open 端点作用域装饰器被移除 → 1。"""
    target = copy_protected_tree(tmp_path)
    rewrite(
        target, REL_OPEN_WORKFLOW,
        '@open_api_scope("workflow:invoke", session=True)\n',
        "",
        count=2,
    )
    proc = run_cli(["--source-dir", str(target)])
    assert proc.returncode == 1, f"缺 open_api_scope 应退出 1，实际 {proc.returncode}\n{proc.stdout}"
    report = _run_json(tmp_path, target)
    by_cve = {r["cve"]: r["status"] for r in report["results"]}
    assert by_cve["CVE-2026-135211"] == "fail"


def test_hardcoded_literal_in_settings_fail(tmp_path: Path) -> None:
    """CVE-2026-130840 settings 出现非空字面量默认 → 1（空默认/环境注入才合规）。"""
    target = copy_protected_tree(tmp_path)
    rewrite(
        target, REL_SETTINGS,
        'jwt_secret: str = ""',
        'jwt_secret: str = "SYNTHETIC-ROTATED-PLACEHOLDER"',
    )
    proc = run_cli(["--source-dir", str(target)])
    assert proc.returncode == 1, f"字面量默认应退出 1，实际 {proc.returncode}\n{proc.stdout}"
    report = _run_json(tmp_path, target)
    by_cve = {r["cve"]: r["status"] for r in report["results"]}
    assert by_cve["CVE-2026-130840"] == "fail"


def test_missing_jwt_secret_module_fail(tmp_path: Path) -> None:
    """CVE-2026-130840 动态解析模块缺失（无法静态证明）→ 1。"""
    target = copy_protected_tree(tmp_path)
    (target / REL_JWT_SECRET).unlink()
    proc = run_cli(["--source-dir", str(target)])
    assert proc.returncode == 1, f"缺解析模块应退出 1，实际 {proc.returncode}\n{proc.stdout}"
    assert "无法静态证明" in proc.stdout or "FAIL" in proc.stdout


def test_empty_tree_fail(tmp_path: Path) -> None:
    """空目录：所有证据缺失 → 1（不得误判通过）。"""
    target = tmp_path / "empty_src"
    target.mkdir()
    proc = run_cli(["--source-dir", str(target)])
    assert proc.returncode == 1, f"空目录应退出 1，实际 {proc.returncode}\n{proc.stdout}"
    assert_three_cves(proc.stdout)


# ---------------------------------------------------------------------------
# 单元断言：端点窗口提取必须覆盖装饰器链 + def 行 + 函数体
# （回归防护：窗口曾在 def 行处被顶级语句判定截断）
# ---------------------------------------------------------------------------
def test_endpoint_window_covers_def_and_body() -> None:
    module = load_script_module()
    lines = (PROTECTED_TREE / REL_WORKFLOW).read_text(encoding="utf-8").splitlines()
    windows = module.extract_endpoint_windows(lines)
    by_path = {w.path: w for w in windows}
    assert {p for p in by_path} == {"/run_once", "/chat/{workflow_id}", "/report/callback"}

    run_once = by_path["/run_once"]
    window_text = run_once.text(lines)
    # 装饰器、def 行与函数体（含 return）都必须在窗口内
    assert '@router.post("/run_once"' in window_text
    assert "async def run_once(" in window_text
    assert "Depends(UserPayload.get_login_user)" in window_text

    callback = by_path["/report/callback"]
    callback_text = callback.text(lines)
    assert "aget_edit_session" in callback_text
    assert "can_edit" in callback_text
    # 窗口之间不得重叠（下一个装饰器开启新窗口）
    assert run_once.end < callback.start


def _run_json(tmp_path: Path, target: Path) -> dict:
    """对副本树跑 --json 并返回解析后的报告（fail 形态下同样落盘）。"""
    report_path = tmp_path / f"report_{abs(hash(str(target)))}.json"
    proc = run_cli(["--source-dir", str(target), "--json", str(report_path)])
    assert proc.returncode in (0, 1), f"非预期退出码 {proc.returncode}: {proc.stderr}"
    assert report_path.is_file(), "JSON 报告未落盘"
    return json.loads(report_path.read_text(encoding="utf-8"))


# ---------------------------------------------------------------------------
# C2 AST 级判定的合成夹具双向用例（批次 20261225-1841-regtail）
# （夹具全部内联合成源码、SYNTHETIC 可辨识、零真实上游代码）
# ---------------------------------------------------------------------------
def _write_minimal_service(src_root: Path, service_source: str) -> Path:
    """在临时根下落一棵最小合成服务树（仅含 C2 目标文件，相对路径与核验脚本一致）。

    :return: **树根**（即 ``check_service_ownership`` 的 ``source_dir`` 口径；
        首跑曾误返回目标文件路径导致拼接出双重路径，已按责任面修复）。
    """
    rel_dir = src_root / "knowledge" / "domain" / "services"
    rel_dir.mkdir(parents=True, exist_ok=True)
    (rel_dir / "knowledge_service.py").write_text(service_source, encoding="utf-8")
    return src_root


#: 夹具 (i)：补丁态形态（与 bisheng-patches CVE-111363 真身补丁同构的调用形态）——
#: 函数体含**真实 ast.Call**（require_business_action(action="download")，嵌套于
#: run_async_safe 参数位，ast.walk 可达）→ 必须 PASS。
SYNTHETIC_PATCHED_SERVICE_SOURCE = '''\
# SYNTHETIC knowledge service (not real upstream code): patched form.
class KnowledgeService:

    @classmethod
    def get_file_bbox(cls, request, login_user, file_id):
        if login_user is None:
            raise UnAuthorizedError(msg="SYNTHETIC: requires authenticated user")
        run_async_safe(
            require_business_action(
                login_user,
                resource_type="knowledge_file",
                resource_id=file_id,
                action="download",
            ),
            timeout=60,
        )
        record = KnowledgeFileDao.select_list([file_id])[0]
        if not record.bbox_object_name:
            return None
        return {"page": 1, "bbox": [0, 0, 10, 10]}
'''

#: 夹具 (ii)：V3-2 变异语义 —— 函数体**仅注释**含全部认可形态字样、无任何调用 /
#: 比较节点。旧文本级窗口正则会把注释字样误当证据而 PASS（launch-blockers 实证
#: 缺陷），AST 级判定必须 FAIL（注释在 ast.parse 阶段即被丢弃）。
SYNTHETIC_COMMENT_ONLY_SERVICE_SOURCE = '''\
# SYNTHETIC knowledge service (not real upstream code): comment-only form.
class KnowledgeService:

    @classmethod
    def get_file_bbox(cls, request, login_user, file_id):
        # SYNTHETIC ownership guard: require_business_action(action="download") /
        # get_file_share_with_auth / ensure_knowledge_read_sync / can_edit /
        # permission_service.check_access / _load_file_permission / check_user_auth /
        # check_user_is_admin / login_user.user_id == file_id （以上全部仅为注释字样）
        record = file_id.related_record
        if not record.bbox_object_name:
            return None
        return {"page": 1, "bbox": [0, 0, 10, 10]}
'''


def test_c2_real_call_node_passes(tmp_path: Path) -> None:
    """C2 夹具 (i)：函数体含真实 ast.Call（require_business_action 形态）→ PASS。

    证据必须落在真实调用行（含 require_business_action 的代码行），不得来自注释。
    """
    module = load_script_module()
    target = _write_minimal_service(tmp_path / "src", SYNTHETIC_PATCHED_SERVICE_SOURCE)
    result = module.check_service_ownership(target)
    assert result.passed, f"真实调用节点应判 PASS: {result.missing_patterns}"
    assert result.evidence, "PASS 必须带 文件:行号 证据"
    assert any("require_business_action" in ev.code for ev in result.evidence), (
        f"证据必须落在真实调用行: {[ev.code for ev in result.evidence]}"
    )


def test_c2_comment_only_evidence_fails(tmp_path: Path) -> None:
    """C2 夹具 (ii)：函数体仅注释含认可形态字样、无任何调用节点 → FAIL（V3-2 变异语义）。

    旧文本级实现对该夹具会 PASS（注释字样被窗口正则误当证据）——本用例把
    「AST 级判定不再采信注释」固化为回归守卫；变异对照红绿痕迹另见
    _branch_products/logs/（B6 命令）。
    """
    module = load_script_module()
    target = _write_minimal_service(tmp_path / "src", SYNTHETIC_COMMENT_ONLY_SERVICE_SOURCE)
    result = module.check_service_ownership(target)
    assert not result.passed, f"仅注释证据必须判 FAIL: {[ev.code for ev in result.evidence]}"
    assert not result.evidence, "注释不得产生任何证据"
    assert any("无法静态证明" in item for item in result.missing_patterns), result.missing_patterns
