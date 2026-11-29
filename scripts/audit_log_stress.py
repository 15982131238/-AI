#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""audit_logger 并发追加压测（FA-6 终验收口径，K9）。

形态：
  python scripts/audit_log_stress.py --processes 8 --lines 1250 --target <jsonl路径>

行为：
  1. 启动 --processes 个独立子进程，各自通过 importlib 以唯一私有模块名
     加载 .zcode/hooks/audit_logger.py（与生产完全同一份代码），并发调用
     其 append_line_safe() 各写 --lines 行；行内容含进程号与序号；
  2. 写毕由主进程校验目标 JSONL：
     a. 总行数 == processes * lines；
     b. 每行可 json.loads（空行/交错坏行在此暴露）；
     c. 8 个契约字段（ts/event/tool/session/cwd/batch/detail/resp）齐全；
     d. (进程号, 序号) 全覆盖且不重复——仅「行数+可解析」仍可能掩盖
        丢行/重行，此为二次校验；
  3. 任一不满足 → exit 1 并输出坏行号样本与缺失/重复样本；
     全部通过 → 打印 `STRESS_PASS total=<n> bad=0` 且 exit 0。

说明：目标文件在压测开始时会被清空重建——压测语义是「N 行全新写入在
并发下全部完好」；若续算旧文件，==processes*lines 判定会失真。
"""

import argparse
import datetime
import importlib.util
import json
import multiprocessing
import os
import sys

# 被测模块路径：本脚本位于 <仓库根>/scripts/ 下，反推仓库根
MODULE_PATH = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    ".zcode", "hooks", "audit_logger.py")
MODULE_NAME = "jty_audit_logger_under_test"  # 唯一私有模块名，防顶层名污染
FIELDS = ("ts", "event", "tool", "session", "cwd", "batch", "detail", "resp")
MAX_PROBLEM_SAMPLES = 20  # 坏行号样本最多输出条数


def _load_audit_logger():
    """以唯一私有模块名加载被测模块（不用 sys.path 平铺导入）。"""
    spec = importlib.util.spec_from_file_location(MODULE_NAME, MODULE_PATH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _record(proc_index: int, seq: int, target: str) -> dict:
    """构造一条含进程号与序号的压测账本记录（8 契约字段与生产一致）。"""
    return {
        "ts": datetime.datetime.now().isoformat(timespec="milliseconds"),
        "event": "StressAppend",
        "tool": "",
        "session": "stress-proc-%d" % proc_index,
        "cwd": os.path.dirname(target),
        "batch": "stress",
        "detail": json.dumps({"proc": proc_index, "seq": seq},
                             ensure_ascii=False),
        "resp": "",
    }


def _worker(proc_index: int, lines: int, target: str) -> None:
    """子进程入口：加载生产同一份模块，并发写 lines 行。失败行数以退出码
    0/1 上报（数据级丢行由主进程 (proc,seq) 覆盖校验兜底，双保险）。"""
    mod = _load_audit_logger()
    failed = 0
    for seq in range(lines):
        line = json.dumps(_record(proc_index, seq, target),
                          ensure_ascii=False) + "\n"
        if not mod.append_line_safe(target, line):
            failed += 1
    if failed:
        print("[worker %d] %d/%d 行写失败" % (proc_index, failed, lines),
              file=sys.stderr)
        sys.exit(1)
    sys.exit(0)


def _verify(target: str, processes: int, lines: int):
    """校验账本完整性；返回 (problems 列表, 总行数, 坏行号样本列表)。"""
    problems = []
    bad_line_samples = []
    with open(target, "rb") as f:
        text = f.read().decode("utf-8", errors="replace")

    if text and not text.endswith("\n"):
        problems.append("文件末尾缺换行（存在撕裂尾行）")
    raw_lines = text.split("\n")
    if raw_lines and raw_lines[-1] == "":
        raw_lines.pop()  # 去掉末尾换行产生的空尾巴
    total = len(raw_lines)

    expected_total = processes * lines
    if total != expected_total:
        problems.append("总行数 %d != 期望 %d（%d 进程 × %d 行）"
                        % (total, expected_total, processes, lines))

    seen = set()
    dup_samples = []
    missing = None
    for idx, line_text in enumerate(raw_lines, 1):
        try:
            obj = json.loads(line_text)
        except Exception:
            if len(bad_line_samples) < MAX_PROBLEM_SAMPLES:
                bad_line_samples.append(idx)
            continue
        if not isinstance(obj, dict):
            if len(bad_line_samples) < MAX_PROBLEM_SAMPLES:
                bad_line_samples.append(idx)
            continue
        missing_fields = [k for k in FIELDS if k not in obj]
        if missing_fields:
            problems.append("第 %d 行缺字段：%s" % (idx, missing_fields))
            continue
        try:
            key = (json.loads(obj["detail"])["proc"],
                   json.loads(obj["detail"])["seq"])
        except Exception:
            problems.append("第 %d 行 detail 无法解析出 proc/seq" % idx)
            continue
        if key in seen:
            if len(dup_samples) < MAX_PROBLEM_SAMPLES:
                dup_samples.append((idx, key))
        seen.add(key)

    expected_keys = {(p, s) for p in range(processes) for s in range(lines)}
    missing = expected_keys - seen
    if missing:
        sample = sorted(missing)[:MAX_PROBLEM_SAMPLES]
        problems.append("缺失 (进程,序号) 共 %d 个，样本：%s"
                        % (len(missing), sample))
    for idx, key in dup_samples:
        problems.append("第 %d 行重复 (进程,序号)=%s" % (idx, (key,)))

    return problems, total, bad_line_samples


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="audit_logger 并发追加压测（FA-6 / K9 口径）")
    parser.add_argument("--processes", type=int, default=8,
                        help="并发进程数（默认 8）")
    parser.add_argument("--lines", type=int, default=1250,
                        help="每进程写入行数（默认 1250）")
    parser.add_argument("--target", required=True,
                        help="目标 JSONL 路径（会被清空重建）")
    args = parser.parse_args(argv)

    if args.processes < 1 or args.lines < 1:
        print("用法错误：--processes 与 --lines 必须为正整数", file=sys.stderr)
        return 2

    target = os.path.abspath(args.target)
    parent_dir = os.path.dirname(target)
    if parent_dir:
        os.makedirs(parent_dir, exist_ok=True)
    with open(target, "wb"):
        pass  # 清空重建（语义见 docstring）

    ctx = multiprocessing.get_context("spawn")
    procs = [ctx.Process(target=_worker,
                         args=(i, args.lines, target),
                         name="stress-%d" % i)
             for i in range(args.processes)]
    for p in procs:
        p.start()
    for p in procs:
        p.join()
    broken_workers = [p.name for p in procs if p.exitcode != 0]
    if broken_workers:
        print("写失败子进程：%s（详见各 worker stderr）" % broken_workers,
              file=sys.stderr)

    problems, total, bad_line_samples = _verify(
        target, args.processes, args.lines)
    if bad_line_samples:
        problems.insert(0, "交错/坏行样本行号：%s" % bad_line_samples)
    if problems or broken_workers:
        for msg in problems:
            print(msg)
        print("STRESS_FAIL total=%d bad>0" % total)
        return 1
    print("STRESS_PASS total=%d bad=0" % total)
    return 0


if __name__ == "__main__":
    sys.exit(main())
