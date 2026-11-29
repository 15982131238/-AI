# -*- coding: utf-8 -*-
"""FA-6 audit_logger 并发追加加固单测（分支 E · E2 验收口径）。

覆盖五块：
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

导入纪律：被测模块经 importlib.util.spec_from_file_location 以唯一私有
模块名加载，不向 pytest 进程注入 sys.path 平铺顶层名。
"""

import importlib.util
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
