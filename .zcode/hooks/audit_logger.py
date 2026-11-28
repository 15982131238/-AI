#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""JTY 多智能体机器审计账本（Hooks 自动日记）。

设计要点（对应 docs/多智能体工厂配置方案.md 红线）：
1. 根目录永远锁定主仓库根：优先 ZCODE_PROJECT_DIR / CLAUDE_PROJECT_DIR 环境变量，
   缺失时由脚本自身位置（<root>/.zcode/hooks/audit_logger.py）反推，绝不使用子进程 cwd。
2. 仅追加 JSONL 单行到 .workflow/runs/<批次号>/00_hooks_audit.jsonl，批次号读自 .workflow/CURRENT_BATCH。
3. 只记录、不判断：无论发生什么都恒返回退出码 0，绝不阻断正常流程。
"""

import datetime
import json
import os
import sys


def _find_root() -> str:
    env = os.environ.get("ZCODE_PROJECT_DIR") or os.environ.get("CLAUDE_PROJECT_DIR")
    if env:
        return env
    # <root>/.zcode/hooks/audit_logger.py -> parents[2] 即仓库根
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_batch(root: str) -> str:
    try:
        with open(os.path.join(root, ".workflow", "CURRENT_BATCH"), encoding="utf-8") as f:
            return f.read().strip() or "default"
    except Exception:
        return "default"


def main() -> None:
    try:
        event = "Unknown"
        argv = sys.argv[1:]
        for i, a in enumerate(argv):
            if a == "--event" and i + 1 < len(argv):
                event = argv[i + 1]
                break

        root = _find_root()
        batch = _read_batch(root)

        # stdin 里的 hook 载荷（JSON，格式尽力解析，字段尽力提取）
        raw = ""
        try:
            if not sys.stdin.isatty():
                raw = sys.stdin.read()
        except Exception:
            raw = ""
        payload = {}
        if raw.strip():
            try:
                payload = json.loads(raw)
                if not isinstance(payload, dict):
                    payload = {"raw": str(payload)[:500]}
            except Exception:
                payload = {"raw_stdin": raw[:500]}

        tool = payload.get("tool_name") or payload.get("toolName") or ""
        detail = ""
        resp = ""
        if tool:
            ti = payload.get("tool_input") or payload.get("toolInput") or {}
            try:
                detail = json.dumps(ti, ensure_ascii=False)
            except Exception:
                detail = str(ti)
            tr = payload.get("tool_response") or payload.get("toolResponse") or ""
            try:
                resp = json.dumps(tr, ensure_ascii=False)
            except Exception:
                resp = str(tr)
        else:
            detail = json.dumps(payload, ensure_ascii=False)
        if len(detail) > 800:
            detail = detail[:800] + "...(截断)"
        if len(resp) > 800:
            resp = resp[:800] + "...(截断)"

        record = {
            "ts": datetime.datetime.now().isoformat(timespec="milliseconds"),
            "event": event,
            "tool": tool,
            "session": os.environ.get("CLAUDE_SESSION_ID", ""),
            "cwd": os.getcwd(),
            "detail": detail,
            "resp": resp,
        }

        run_dir = os.path.join(root, ".workflow", "runs", batch)
        os.makedirs(run_dir, exist_ok=True)
        with open(os.path.join(run_dir, "00_hooks_audit.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        # 审计失败也绝不阻断业务流程
        pass
    finally:
        sys.exit(0)


if __name__ == "__main__":
    main()
