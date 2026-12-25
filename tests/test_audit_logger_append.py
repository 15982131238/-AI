# -*- coding: utf-8 -*-
"""FA-6 audit_logger 并发追加加固单测（分支 E · E2 验收口径）。

覆盖六块：
1. 小规模多进程并发追加（4 进程 × 25 行）：行数、逐行可解析、8 契约字段
   齐、(proc, seq) 全覆盖不重复；
2. 旧格式 JSONL 续写兼容：既有行字节不动，新行在其后正常追加；
3. 撕裂尾行修复：文件末字节缺换行（历史坏行尾巴）时新行不粘连；
4. fail-safe ON/OFF 双向沙箱：
   ON  —— 注入 os.write 失败 / 锁超时时 append_line_safe 不向调用方抛出
          （守卫生效）；
   OFF —— 同样注入下内部 _append_line 必须抛出（证明失败真实注入、
          守卫不是恒真断言、真实错误不被掩盖）；
5. 单次 os.write 断言：正常追加恰发生一次 os.write 且写入整行字节
   （行内先完全序列化 + 单次系统调用落盘）。
6. RT-1 hooks 账本覆盖修复（regtail 批 J-RT-1/J-RT-2）：
   ① session 缺失（含 CLI 直调无 stdin 载荷）→ 合成标识
      synthetic:{batch}:{sha256(cwd) 前 8 hex}:{紧凑 ts} + degraded:true，
      事件完整入账不丢弃；
   ② PostToolUse 空 resp → '{"captured":false}'（未捕获）；带 tool_name
      而 tool_response 空串 → resp='""'（无输出）不改写；非 PostToolUse
      空 resp 维持空串；
   ③ 正常带 session 载荷 → session 原样、无 degraded 第 9 键；
   ④ 变异守卫（常驻形态）：把合成回落逻辑文本回退为旧行为（session 直落）
      在临时副本上复跑用例①流程 → 旧行为必与①的断言相悖（可检出为红）；
      与 A2 命令级真源变异红绿留痕互证。

导入纪律：被测模块经 importlib.util.spec_from_file_location 以唯一私有
模块名加载，不向 pytest 进程注入 sys.path 平铺顶层名。
"""

import hashlib
import importlib.util
import io
import json
import multiprocessing
import os
import sys
import time
from unittest import mock

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
WORKTREE_ROOT = os.path.dirname(HERE)
AUDIT_LOGGER_PATH = os.path.join(
    WORKTREE_ROOT, ".zcode", "hooks", "audit_logger.py")
MODULE_NAME = "jty_audit_logger_under_test"  # 唯一私有模块名
FIELDS = ("ts", "event", "tool", "session", "cwd", "batch", "detail", "resp")

# RT-1 用例沙箱仓库根使用的在办批次号（100% 合成，与真实批次无涉）
_RT1_BATCH = "test-rt1-sandbox"

# RT-1 用例④的变异锚点：源码合成回落判定行的精确文本（漂移即守卫红）
_MUTATION_ANCHOR = "degraded = session is None or session_blank"


def _load_module():
    """以唯一私有模块名加载被测模块（每次返回独立实例，便于打补丁）。"""
    spec = importlib.util.spec_from_file_location(MODULE_NAME,
                                                  AUDIT_LOGGER_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _record(proc_index: int, seq: int) -> dict:
    """构造一条 8 契约字段的测试账本记录（detail 内含进程号与序号）。"""
    return {
        "ts": "2026-11-29T00:00:00.000",
        "event": "TestAppend",
        "tool": "",
        "session": "test-proc-%d" % proc_index,
        "cwd": WORKTREE_ROOT,
        "batch": "test",
        "detail": json.dumps({"proc": proc_index, "seq": seq}),
        "resp": "",
    }


def _spawn_worker(proc_index: int, lines: int, target: str) -> None:
    """子进程入口：在子进程内重新加载被测模块并并发写 lines 行。"""
    mod = _load_module()
    failed = 0
    for seq in range(lines):
        line = json.dumps(_record(proc_index, seq)) + "\n"
        if not mod.append_line_safe(target, line):
            failed += 1
    if failed:
        print("[worker %d] %d/%d 行写失败" % (proc_index, failed, lines),
              file=sys.stderr)
        sys.exit(1)


def _read_lines(target) -> list:
    """读回 JSONL 并按换行切分；文件末尾缺换行由用例自行断言暴露。"""
    with open(str(target), "rb") as f:
        text = f.read().decode("utf-8")
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


# ---------------------------------------------------------------------------
# 1. 小规模多进程并发追加
# ---------------------------------------------------------------------------
def test_small_scale_concurrent_append(tmp_path):
    target = str(tmp_path / "concurrent.jsonl")
    proc_count, line_count = 4, 25
    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_spawn_worker,
                         args=(i, line_count, target))
             for i in range(proc_count)]
    for p in procs:
        p.start()
    deadline = time.time() + 60
    for p in procs:
        p.join(max(0.1, deadline - time.time()))
    for i, p in enumerate(procs):
        assert p.exitcode == 0, "子进程 %d 异常退出 exitcode=%r" % (i, p.exitcode)

    lines = _read_lines(target)
    assert len(lines) == proc_count * line_count, \
        "总行数 %d != 期望 %d" % (len(lines), proc_count * line_count)

    seen = set()
    for idx, line_text in enumerate(lines, 1):
        obj = json.loads(line_text)  # 交错坏行在此直接抛错暴露
        for field in FIELDS:
            assert field in obj, "第 %d 行缺字段 %s" % (idx, field)
        detail = json.loads(obj["detail"])
        seen.add((detail["proc"], detail["seq"]))
    expected = {(p, s) for p in range(proc_count) for s in range(line_count)}
    assert seen == expected, "(进程,序号) 覆盖不全：缺 %d 个" % (
        len(expected - seen))


# ---------------------------------------------------------------------------
# 2. 旧格式 JSONL 续写兼容（既有行字节不动，新行在其后正常追加）
# ---------------------------------------------------------------------------
def test_legacy_jsonl_continuation(tmp_path):
    target = tmp_path / "legacy.jsonl"
    mod = _load_module()

    # 模拟 v2 时代账本：文本模式追加（Windows 下产生 \r\n），
    # 行字段与 K9 契约一致，含中文字段值（ensure_ascii 两种形态各一行）
    old_line_1 = json.dumps(_record(0, 0), ensure_ascii=False) + "\n"
    old_line_2 = json.dumps(_record(0, 1), ensure_ascii=True) + "\n"
    with open(str(target), "a", encoding="utf-8") as f:
        f.write(old_line_1)
        f.write(old_line_2)
    legacy_bytes = target.read_bytes()
    assert legacy_bytes.endswith(b"\n")

    new_line = json.dumps(_record(1, 2)) + "\n"
    assert mod.append_line_safe(str(target), new_line) is True

    content = target.read_bytes()
    # 旧行区域字节级未动（新追加不得改写既有内容）
    assert content.startswith(legacy_bytes), "既有账本字节被改写"
    assert content[len(legacy_bytes):] == new_line.encode("utf-8"), \
        "新行未按原样追加到末尾"

    # 旧格式行 + 新行全部仍可解析（兼容 \r\n 与 \n 混合行尾）
    lines = _read_lines(target)
    assert len(lines) == 3
    for idx, line_text in enumerate(lines, 1):
        obj = json.loads(line_text)  # 尾部 \r 属 JSON 允许空白
        for field in FIELDS:
            assert field in obj, "第 %d 行缺字段 %s" % (idx, field)


# ---------------------------------------------------------------------------
# 3. 撕裂尾行修复（末字节缺换行时新行不粘连旧残行）
# ---------------------------------------------------------------------------
def test_torn_tail_repair(tmp_path):
    target = tmp_path / "torn.jsonl"
    # 模拟历史进程崩溃残留的撕裂尾行（无换行收尾）
    torn = b'{"ts": "old", "event": "Torn", "partial": tru'
    with open(str(target), "wb") as f:
        f.write(torn)

    mod = _load_module()
    new_line = json.dumps(_record(2, 3)) + "\n"
    assert mod.append_line_safe(str(target), new_line) is True

    content = target.read_bytes()
    # 残行被独立成行（补了一个换行），新行完整且自身成行
    assert content.startswith(torn + b"\n"), "撕裂残行未被分隔，新行粘连"
    assert content[len(torn) + 1:] == new_line.encode("utf-8"), \
        "补换行后新行内容不完整"
    # 新行必须可解析
    obj = json.loads(content.decode("utf-8").split("\n")[1])
    assert obj["session"] == "test-proc-2"


# ---------------------------------------------------------------------------
# 4. fail-safe ON/OFF 双向沙箱（守卫必须真实起效，且 OFF 侧必须真失败）
# ---------------------------------------------------------------------------
def test_fail_safe_write_failure_on_off(tmp_path):
    mod = _load_module()
    target = str(tmp_path / "failsafe.jsonl")
    line = json.dumps(_record(0, 0)) + "\n"

    # OFF（对照）：同样注入下内部写入路径必须真实抛出——证明注入有效、
    # 守卫不是恒真断言、真实错误不会被静默掩盖
    with mock.patch("os.write", side_effect=OSError("injected write failure")):
        with pytest.raises(OSError):
            mod._append_line(target, line.encode("utf-8"))

    # ON：同一注入下 fail-safe 入口吞掉异常，绝不向调用方传播
    with mock.patch("os.write", side_effect=OSError("injected write failure")):
        assert mod.append_line_safe(target, line) is False

    # 恢复后照常写入成功（异常注入未留下持久性损伤）
    assert mod.append_line_safe(target, line) is True
    assert json.loads(_read_lines(target)[0])["event"] == "TestAppend"


def test_fail_safe_lock_timeout(tmp_path):
    mod = _load_module()
    target = str(tmp_path / "locktimeout.jsonl")
    # 锁超时（TimeoutError）同样必须被 fail-safe 吞掉，不向调用方抛出
    with mock.patch.object(mod, "_lock_exclusive",
                           side_effect=TimeoutError("injected lock timeout")):
        assert mod.append_line_safe(target, "x\n") is False


# ---------------------------------------------------------------------------
# 5. 单次 os.write 断言（整行一次系统调用，无多次分片写）
# ---------------------------------------------------------------------------
def test_single_write_full_line(tmp_path):
    mod = _load_module()
    target = str(tmp_path / "single.jsonl")
    data = (json.dumps(_record(1, 1)) + "\n").encode("utf-8")

    real_write = os.write
    calls = []

    def spy(fd, buf):
        calls.append(bytes(buf))
        return real_write(fd, buf)

    with mock.patch("os.write", side_effect=spy):
        assert mod.append_line_safe(target, data.decode("utf-8")) is True

    assert len(calls) == 1, "应恰一次 os.write，实测 %d 次" % len(calls)
    assert calls[0] == data, "单次 os.write 未写入完整整行"


# ---------------------------------------------------------------------------
# 6. RT-1 hooks 账本覆盖修复（regtail 批 J-RT-1/J-RT-2）
# ---------------------------------------------------------------------------
def _make_hook_root(base_path) -> str:
    """搭建 JTY_AUDIT_ROOT 沙箱仓库根：标记文件 + 在办批次文件。

    audit_logger._find_root 优先采信 JTY_AUDIT_ROOT，但必须通过
    「自身含 .zcode/hooks/audit_logger.py 标记」校验，故两文件都须真实落盘。
    """
    root = os.path.join(str(base_path), "hookroot")
    os.makedirs(os.path.join(root, ".zcode", "hooks"))
    os.makedirs(os.path.join(root, ".workflow"))
    with open(os.path.join(root, ".zcode", "hooks", "audit_logger.py"),
              "w", encoding="utf-8") as f:
        f.write("# sandbox marker\n")
    with open(os.path.join(root, ".workflow", "CURRENT_BATCH"),
              "w", encoding="utf-8") as f:
        f.write(_RT1_BATCH)
    return root


def _run_hook(mod, payload, root: str, argv=("--event", "Unknown")) -> list:
    """受控环境直调被测模块 main()，落盘后读回账本行（JSON 对象列表）。

    环境变量整仓清空（仅保留 JTY_AUDIT_ROOT）：隔离宿主会话可能残留的
    CLAUDE_SESSION_ID / MINIMAX_SESSION_ID，保证 session 来源可判定。
    payload=None 表示 CLI 直调形态（无 stdin 载荷）。main 以
    finally: sys.exit(0) 收尾，SystemExit 属预期。
    """
    stdin_text = json.dumps(payload) if payload else ""
    with mock.patch.dict(os.environ, {"JTY_AUDIT_ROOT": root}, clear=True):
        with mock.patch.object(sys, "stdin", io.StringIO(stdin_text)):
            with mock.patch.object(sys, "argv",
                                   ["audit_logger.py"] + list(argv)):
                with pytest.raises(SystemExit):
                    mod.main()
    ledger = os.path.join(root, ".workflow", "runs", _RT1_BATCH,
                          "00_hooks_audit.jsonl")
    with open(ledger, "rb") as f:
        text = f.read().decode("utf-8")
    return [json.loads(x) for x in text.splitlines() if x.strip()]


def _expected_synthetic(cwd_value: str, ts: str) -> str:
    """按 J-RT-1 契约推导合成标识期望值（紧凑 ts 从行 ts 字段同源推导）。"""
    digest8 = hashlib.sha256(cwd_value.encode("utf-8")).hexdigest()[:8]
    compact_ts = ts.replace("-", "").replace(":", "").replace(".", "")
    return "synthetic:%s:%s:%s" % (_RT1_BATCH, digest8, compact_ts)


# ---- 用例①：session 缺失 → 合成标识 + degraded:true，事件不丢弃 ----
def test_rt1_missing_session_degrades_to_synthetic(tmp_path):
    mod = _load_module()
    root = _make_hook_root(tmp_path)
    cwd_value = os.path.join(str(tmp_path), "proj")
    payload = {
        "hook_event_name": "PreToolUse",
        "cwd": cwd_value,
        "tool_name": "Bash",
        "tool_input": {"command": "echo hi"},
        # 无 session_id / sessionId
    }
    objs = _run_hook(mod, payload, root)
    assert len(objs) == 1, "session 缺失事件被静默丢弃（禁止）"
    obj = objs[0]
    for field in FIELDS:
        assert field in obj, "降级行缺契约字段 %s" % field
    assert obj["event"] == "PreToolUse" and obj["tool"] == "Bash", \
        "事件内容未完整入账"
    assert obj["session"] == _expected_synthetic(cwd_value, obj["ts"]), \
        "合成标识形态/取值与契约不符: %r" % obj["session"]
    assert obj["degraded"] is True, "降级行缺少 degraded:true 第 9 键"

    # CLI 直调（无 stdin 载荷，仅 --event 参数）同样触发合成
    objs_cli = _run_hook(mod, None, root, argv=("--event", "PreToolUse"))
    assert len(objs_cli) == 2, "CLI 直调事件未入账"
    obj_cli = objs_cli[-1]
    assert obj_cli["session"].startswith("synthetic:"), \
        "CLI 直调未触发合成回落: %r" % obj_cli["session"]
    assert obj_cli["degraded"] is True, "CLI 直调降级行缺 degraded:true"


# ---- 用例②：PostToolUse 空 resp → captured:false；其余事件维持空串 ----
def test_rt1_post_tool_use_empty_resp_captured_false(tmp_path):
    mod = _load_module()
    root = _make_hook_root(tmp_path)
    base = {"cwd": str(tmp_path), "session_id": "sess-test-normal-001"}

    # PostToolUse 且 resp 解析后为空串（无 tool_name ⇒ 未捕获形态）→ 改写
    post = dict(base, hook_event_name="PostToolUse")
    obj_post = _run_hook(mod, post, root)[0]
    assert obj_post["event"] == "PostToolUse"
    assert obj_post["resp"] == '{"captured":false}', \
        "PostToolUse 空 resp 未改写为 captured:false: %r" % obj_post["resp"]

    # 带 tool_name 而 tool_response 为空串 ⇒ resp='""'（无输出语义），
    # 维持原样不改写——这正是 captured:false 要区分的对照面
    post_tool = dict(base, hook_event_name="PostToolUse",
                     tool_name="Bash", tool_response="")
    obj_tool = _run_hook(mod, post_tool, root)[-1]  # 账本累加，取末行
    assert obj_tool["resp"] == '""', \
        "「无输出」形态被误改写: %r" % obj_tool["resp"]

    # 非 PostToolUse（PreToolUse 同形态）空 resp 维持空串
    pre = dict(base, hook_event_name="PreToolUse")
    obj_pre = _run_hook(mod, pre, root)[-1]  # 账本累加，取末行
    assert obj_pre["resp"] == "", "非 PostToolUse 空 resp 被误改写"
    assert "degraded" not in obj_pre, "带 session 的行不得带降级键"


# ---- 用例③：正常带 session 载荷 → session 原样、无 degraded 键 ----
def test_rt1_normal_session_no_degraded_key(tmp_path):
    mod = _load_module()
    root = _make_hook_root(tmp_path)
    payload = {
        "hook_event_name": "SessionStart",
        "cwd": str(tmp_path),
        "session_id": "sess-test-synthetic-abc",
    }
    obj = _run_hook(mod, payload, root)[0]
    assert obj["session"] == "sess-test-synthetic-abc", \
        "正常 session 被改写: %r" % obj["session"]
    assert "degraded" not in obj, "正常行不得携带 degraded 键"
    for field in FIELDS:
        assert field in obj

    # 驼峰别名 sessionId 与环境变量回退同样视为在场，不降级
    payload_camel = dict(payload, sessionId="sess-test-camel-002")
    del payload_camel["session_id"]
    obj_camel = _run_hook(mod, payload_camel, root)[-1]  # 账本累加，取末行
    assert obj_camel["session"] == "sess-test-camel-002"
    assert "degraded" not in obj_camel

    # 环境变量回退：载荷不带任何 session 字段，由 CLAUDE_SESSION_ID 兜住
    payload_env = {"hook_event_name": "SessionStart", "cwd": str(tmp_path)}
    env = {"JTY_AUDIT_ROOT": root, "CLAUDE_SESSION_ID": "sess-test-env-003"}
    with mock.patch.dict(os.environ, env, clear=True):
        with mock.patch.object(sys, "stdin",
                               io.StringIO(json.dumps(payload_env))):
            with mock.patch.object(sys, "argv", ["audit_logger.py"]):
                with pytest.raises(SystemExit):
                    mod.main()
    ledger = os.path.join(root, ".workflow", "runs", _RT1_BATCH,
                          "00_hooks_audit.jsonl")
    with open(ledger, "rb") as f:
        lines = [x for x in f.read().decode("utf-8").splitlines() if x.strip()]
    obj_env = json.loads(lines[-1])
    assert obj_env["session"] == "sess-test-env-003"
    assert "degraded" not in obj_env


# ---- 用例④：变异守卫——合成逻辑回退旧行为必被检出（临时副本形态） ----
def test_rt1_mutation_guard_synthetic_revert_detected(tmp_path):
    """常驻变异守卫：把源码合成回落判定行文本回退为旧行为（session 直落、
    无 degraded 标记），在临时副本上复跑用例①流程，断言旧行为必与①的
    断言相悖——即用例①的断言集足以把该变异检出为红。真源级回退红绿
    留痕由 A2 命令另行落盘，两者互证。
    """
    mod = _load_module()
    root = _make_hook_root(tmp_path)
    cwd_value = os.path.join(str(tmp_path), "proj")
    payload = {
        "hook_event_name": "PreToolUse",
        "cwd": cwd_value,
        "tool_name": "Bash",
        "tool_input": {"command": "echo hi"},
    }

    # 绿侧：现行实现满足①的断言（合成标识 + degraded:true）
    obj = _run_hook(mod, payload, root)[0]
    assert obj["session"] == _expected_synthetic(cwd_value, obj["ts"])
    assert obj["degraded"] is True

    # 红侧：源码文本回退为旧行为后，同一流程结果必与①的断言相悖
    with open(AUDIT_LOGGER_PATH, encoding="utf-8") as f:
        src = f.read()
    assert src.count(_MUTATION_ANCHOR) == 1, \
        "变异锚点漂移/重复，守卫失效（须同步更新 _MUTATION_ANCHOR）"
    mutated_src = src.replace(
        _MUTATION_ANCHOR,
        "degraded = False  # A2 变异回退：旧行为 session 直落")
    assert mutated_src != src
    mut_path = os.path.join(str(tmp_path), "audit_logger_mutated.py")
    with open(mut_path, "w", encoding="utf-8", newline="") as f:
        f.write(mutated_src)
    spec = importlib.util.spec_from_file_location(
        MODULE_NAME + "_mutated_rt1", mut_path)
    mut_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mut_mod)

    root2 = _make_hook_root(os.path.join(str(tmp_path), "mutside"))
    obj_mut = _run_hook(mut_mod, payload, root2)[0]
    assert not str(obj_mut["session"]).startswith("synthetic:"), \
        "旧行为未复现（session 仍为合成形态），守卫失去检出能力"
    assert "degraded" not in obj_mut, \
        "旧行为未复现（degraded 键仍在），守卫失去检出能力"
