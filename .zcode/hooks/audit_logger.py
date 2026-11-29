#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""JTY 多智能体机器审计账本（Hooks 自动日记）v2。

v2 变更（2026-11-29，修复「Phase 0 / Phase 1A 账本缺位」根因）：
  根因：旧版账本配置写在 .zcode/config.json（ZCode 运行时的 schema），
        而本机实际运行时为 MiniMax Code（MCode），MCode 只读
        <项目根>/.minimax/hooks.json 与 {DATA_DIR}/hooks.json，
        因此 hooks 从未加载 → 00_hooks_audit.jsonl 全程缺位。
  修复：配置迁到 MCode schema（.minimax/hooks.json）；本脚本升级为
        兼容 MCode stdin 载荷（hook_event_name / session_id / cwd /
        tool_name / tool_input / tool_response），并保留旧字段兼容。

设计要点（对应 docs/多智能体工厂配置方案.md 红线）：
1. 根目录永远锁定主仓库根：优先 JTY_AUDIT_ROOT；其次校验环境变量
   ZCODE_PROJECT_DIR / CLAUDE_PROJECT_DIR / MINIMAX_PROJECT_DIR
   （必须自身含 .zcode/hooks/audit_logger.py 才采信，防止用户级 hook
   在别的项目会话里把账本写错仓库）；最后由脚本自身位置反推。
   绝不使用子进程 cwd 作为仓库根。
2. 仅追加 JSONL 单行到 .workflow/runs/<批次号>/00_hooks_audit.jsonl，
   批次号读自 .workflow/CURRENT_BATCH。
3. 批次闸门：.workflow/CURRENT_BATCH 不存在（无在办批次）时静默跳过，
   不建目录、不落盘——避免在无关项目会话里污染账本。
4. 只记录、不判断：无论发生什么都恒返回退出码 0，绝不阻断正常流程。
"""

import datetime
import json
import os
import sys
import time

MARKER = os.path.join(".zcode", "hooks", "audit_logger.py")


def _is_project_root(path: str) -> bool:
    """判定目录是否确为本仓库根（含 .zcode/hooks/audit_logger.py 标记）。"""
    if not path:
        return False
    try:
        return os.path.isfile(os.path.join(path, MARKER))
    except Exception:
        return False


def _find_root() -> str:
    # 1) 显式指定优先
    explicit = os.environ.get("JTY_AUDIT_ROOT")
    if explicit and _is_project_root(explicit):
        return explicit
    # 2) 环境变量：必须通过标记校验，防止写错仓库
    for key in ("ZCODE_PROJECT_DIR", "CLAUDE_PROJECT_DIR", "MINIMAX_PROJECT_DIR"):
        val = os.environ.get(key)
        if val and _is_project_root(val):
            return val
    # 3) 脚本自身位置反推：<root>/.zcode/hooks/audit_logger.py -> parents[2]
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _read_batch(root: str):
    """读取在办批次号；无在办批次返回 None（调用方应当跳过落盘）。"""
    try:
        with open(os.path.join(root, ".workflow", "CURRENT_BATCH"), encoding="utf-8") as f:
            batch = f.read().strip()
        return batch or None
    except Exception:
        return None


def _truncate(text: str, limit: int = 800) -> str:
    if len(text) > limit:
        return text[:limit] + "...(截断)"
    return text


def _atomic_append(path: str, line: str) -> None:
    """并发安全地追加一行 JSONL。

    背景：多个会话 / 子 Agent 并发写同一账本时，普通文本追加会被拆成多次系统
    调用而互相穿插，导致整行 JSON 损坏（审计账本一旦有坏行就不可机器解析）。
    实测（8 进程 × 50 行并发压测，Windows）：
        文本模式 f.write      → 330/400 行，7 行损坏
        O_APPEND + os.write  → 370/400 行，9 行损坏（Windows 上 O_APPEND 非原子）
        O_EXCL 锁文件 + 追加 → 400/400 行，0 行损坏  ✅
    故采用独占锁文件（O_CREAT|O_EXCL 原子创建）串行化写入，并带陈旧锁兜底，
    防止进程崩溃遗留锁导致死锁。
    """
    lock_path = path + ".lock"
    deadline = time.time() + 60
    fd = None
    while fd is None:
        try:
            fd = os.open(lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o644)
        except FileExistsError:
            pass
        except PermissionError:
            # Windows：锁文件已被他人打开且未共享 -> 同样视为被占用
            try:
                if time.time() - os.path.getmtime(lock_path) > 30:
                    os.remove(lock_path)
                    continue
            except OSError:
                pass
            if time.time() > deadline:
                raise
            time.sleep(0.003)
            continue
        if fd is None:
            if time.time() > deadline:
                raise RuntimeError("audit ledger lock timeout")
            time.sleep(0.003)
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
    finally:
        os.close(fd)
        try:
            os.remove(lock_path)
        except OSError:
            pass


def _dumps(value) -> str:
    try:
        return json.dumps(value, ensure_ascii=False)
    except Exception:
        return str(value)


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
        if not batch:
            # 无在办批次 -> 静默跳过，不建目录不落盘
            sys.exit(0)

        # stdin 里的 hook 载荷（JSON，格式尽力解析，字段尽力提取）
        # 字节级读取：按 utf-8-sig -> utf-8 -> gbk 顺序尝试，容忍 BOM 与
        # Windows 控制台默认 GBK 编码，杜绝载荷解析失败导致账本降级为原文。
        raw = ""
        try:
            if not sys.stdin.isatty():
                stream = getattr(sys.stdin, "buffer", None)
                if stream is not None:
                    data = stream.read()
                    for enc in ("utf-8-sig", "utf-8", "gbk"):
                        try:
                            raw = data.decode(enc)
                            break
                        except Exception:
                            continue
                    if not raw:
                        raw = data.decode("utf-8", errors="replace")
                else:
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

        # MCode 事件名优先，其次旧版 --event 参数
        event = payload.get("hook_event_name") or event

        tool = payload.get("tool_name") or payload.get("toolName") or ""
        detail = ""
        resp = ""
        if tool:
            ti = payload.get("tool_input") or payload.get("toolInput") or {}
            try:
                detail = _dumps(ti)
            except Exception:
                detail = str(ti)
            tr = payload.get("tool_response") or payload.get("toolResponse") or ""
            try:
                resp = _dumps(tr)
            except Exception:
                resp = str(tr)
        elif payload.get("prompt"):
            detail = _truncate(str(payload.get("prompt")), 800)
        else:
            detail = _dumps(payload)
        detail = _truncate(detail)
        resp = _truncate(resp)

        session = (
            payload.get("session_id")
            or payload.get("sessionId")
            or os.environ.get("CLAUDE_SESSION_ID", "")
            or os.environ.get("MINIMAX_SESSION_ID", "")
        )
        cwd = payload.get("cwd") or os.getcwd()

        record = {
            "ts": datetime.datetime.now().isoformat(timespec="milliseconds"),
            "event": event,
            "tool": tool,
            "session": session,
            "cwd": cwd,
            "batch": batch,
            "detail": detail,
            "resp": resp,
        }

        run_dir = os.path.join(root, ".workflow", "runs", batch)
        os.makedirs(run_dir, exist_ok=True)
        _atomic_append(os.path.join(run_dir, "00_hooks_audit.jsonl"),
                       json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        # 审计失败也绝不阻断业务流程
        pass
    finally:
        sys.exit(0)


if __name__ == "__main__":
    main()
