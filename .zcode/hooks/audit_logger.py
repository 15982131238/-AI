#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""JTY 多智能体机器审计账本（Hooks 自动日记）v3.1。

v3.1 变更（2026-12-25，RT-1 hooks 账本覆盖修复；microitems 批
member_optimization.md 第 21 行修复项 + 本批裁决 J-RT-1/J-RT-2）：
  根因：microitems 批账本 71/71 行同一 session，子代理/异常载荷场景下
        session 落 json null、PostToolUse 空 resp 与「未捕获」不可区分。
  修复两条（既有 8 键 ts/event/tool/session/cwd/batch/detail/resp 恒在
  不变；仅降级行追加第 9 键，向后兼容 K9 修订口径）：
    1. session 缺失/空串/None → 回落合成标识
       synthetic:{batch}:{sha256(cwd) 前 8 hex}:{紧凑 ts}，并在该行
       追加 "degraded": true——禁止静默丢弃任何事件；正常行绝不携带
       该键。CLI 直调（无 stdin 载荷）同样触发合成。非字符串真值 id
       （如数字）视为在场原样保留。
    2. event==PostToolUse 且 resp 解析后为空串 → 改写 '{"captured":false}'
       标记「未捕获」；tool_name 在场但 tool_response 为空串时 resp 为
       '""'（「无输出」语义），维持原样不改写；其余事件空 resp 维持空串。
  v3 并发加固（O_APPEND/内核锁/单次 os.write）与 fail-safe 契约零改动。

v3 变更（2026-11-29，FA-6 并发追加加固，修复 1B FA-3「账本 1/1822 交错坏行」）：
  根因（1B 终审 final_audit.md §5：第 60 行交错截断碎片）：v2 的 O_EXCL
  锁文件方案存在「锁文件存在 ≠ 持锁者存活」歧义——Windows 下持锁进程
  打开着锁文件句柄期间，其他进程走 PermissionError 分支按 mtime>30s 误判
  为陈锁并 os.remove，随后与仍存活的慢持锁者并发写入 → 行交错截断。
  小规模压测（400 行）不足以暴露该低频竞态，真实 1822 行运行即命中。
  加固三条（接口契约 K9）：
    1. 追加句柄统一 os.open(O_RDWR|O_CREAT|O_APPEND)；整行先在内存完成
       序列化（main 内一次 json.dumps），再以单次 os.write 落盘
       （短写在锁内续写兜底，不会交错）；
    2. 跨进程单写者锁改为内核级文件锁，生命周期与打开句柄绑定：
       Windows 用 msvcrt.locking（锁定文件首 1 字节区域，LK_NBLCK 忙等），
       POSIX 用 fcntl.flock（LOCK_EX|LOCK_NB）——进程崩溃时句柄关闭、
       内核自动释放锁，彻底消灭「陈锁误删」竞态；两平台分支互不调用、
       互不干扰（按 os.name 分派，另一平台的锁模块根本不导入）；
    3. 写入直用 os.write（Python 层零缓冲，无 text/buffered writer），
       行内容即时落盘，杜绝进程退出丢尾行；锁内另检文件尾缺换行的
       历史撕裂残行并先补一个换行，防新行粘连旧残行。
  向后兼容（硬约束，K9）：CLI 形态
  `python .zcode/hooks/audit_logger.py --event <name>` 与 JSONL 字段
  ts/event/tool/session/cwd/batch/detail/resp 不变；既有 JSONL 可继续
  续写（旧格式行在其后正常追加）；任何自身异常绝不抛出到调用方
  （hooks 失败不能弄崩用户会话，失败静默或写 stderr）。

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
import hashlib
import json
import os
import sys
import time

_IS_WINDOWS = os.name == "nt"
if _IS_WINDOWS:
    import msvcrt  # Windows 内核级文件区域锁（仅本平台分支使用）
else:
    import fcntl  # POSIX 全文件排它锁（仅本平台分支使用）

MARKER = os.path.join(".zcode", "hooks", "audit_logger.py")

# Windows CRT _open 不指定 _O_BINARY 时默认文本模式（_fmode=O_TEXT），
# os.write 的 \n 会被翻译成 \r\n、os.read 也会做反向翻译——账本必须
# 字节级忠实写入，故追加句柄强制 O_BINARY（POSIX 无此旗标，兜底为 0）
_O_BINARY = getattr(os, "O_BINARY", 0)

# ---- FA-6 锁参数（模块级常量：压测/单测可覆盖调参；调参失败回落默认值重跑）----
LOCK_BYTES = 1                # msvcrt.locking 锁定的字节数（文件首 1 字节区域）
LOCK_DEADLINE_SECONDS = 60.0  # 获取锁的最长等待（与 v2 deadline 口径一致）
LOCK_RETRY_INTERVAL = 0.005   # 锁忙等重试间隔（秒）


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


def _lock_exclusive(fd: int) -> None:
    """FA-6 跨进程单写者锁：阻塞至获得为止，超时抛 OSError 子类。

    Windows：msvcrt.locking 锁定文件首 LOCK_BYTES 字节区域。该操作相对
    当前文件指针，故先 lseek 到 0；用 LK_NBLCK 非阻塞 + 忙等重试以便受控
    于 deadline（内核锁与句柄生命周期绑定：持锁进程崩溃即自动释放，
    不存在陈锁需要「误删」，这正是 v2 O_EXCL 方案的根因所在）。
    POSIX：fcntl.flock 对整文件加 LOCK_EX|LOCK_NB，同样忙等至 deadline。
    两个平台分支互不调用、互不干扰（_IS_WINDOWS 分派，另一平台模块不导入）。
    """
    deadline = time.time() + LOCK_DEADLINE_SECONDS
    if _IS_WINDOWS:
        os.lseek(fd, 0, os.SEEK_SET)
        while True:
            try:
                msvcrt.locking(fd, msvcrt.LK_NBLCK, LOCK_BYTES)
                return
            except OSError:
                # 区域已被其他进程锁定：忙等重试，超时向上抛（由 safe 包装兜底）
                if time.time() > deadline:
                    raise
                time.sleep(LOCK_RETRY_INTERVAL)
    else:
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except OSError:
                if time.time() > deadline:
                    raise
                time.sleep(LOCK_RETRY_INTERVAL)


def _lock_release(fd: int) -> None:
    """释放单写者锁；失败静默——进程退出时内核亦会随句柄关闭自动释放。"""
    try:
        if _IS_WINDOWS:
            os.lseek(fd, 0, os.SEEK_SET)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, LOCK_BYTES)
        else:
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass


def _tail_needs_newline(fd: int) -> bool:
    """锁内检查：文件末字节若缺换行（历史撕裂残行尾巴），新行前须补一个换行。

    空文件、读取失败一律返回 False——宁可按原样追加也不因辅助检查失败丢行。
    O_APPEND 只约束写入位置，读取仍按当前指针，故 lseek+read 可行。
    """
    try:
        size = os.lseek(fd, 0, os.SEEK_END)
        if size == 0:
            return False
        os.lseek(fd, size - 1, os.SEEK_SET)
        return os.read(fd, 1) != b"\n"
    except OSError:
        return False


def _append_line(path: str, data: bytes) -> None:
    """FA-6 加固后的单行追加核心（异常向上抛，由 append_line_safe 兜底）。

    流程：O_APPEND 追加句柄 → 跨进程单写者锁 →（锁内）残尾补换行 →
    单次 os.write 写整行 → 解锁。data 必须已在调用方完全序列化完毕。
    """
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_APPEND | _O_BINARY,
                 0o644)
    try:
        _lock_exclusive(fd)
        try:
            if _tail_needs_newline(fd):
                os.write(fd, b"\n")
            total = len(data)
            written = os.write(fd, data)
            while written < total:
                # 短写兜底（磁盘满/信号中断等极罕见）：锁内续写不会交错
                written += os.write(fd, data[written:])
        finally:
            _lock_release(fd)
    finally:
        os.close(fd)


def append_line_safe(path: str, line: str) -> bool:
    """fail-safe 对外写入口：任何异常吞掉（stderr 留痕），绝不抛出。

    hooks 失败不能弄崩用户会话——这是 K9 契约的 fail-safe 硬约束。
    返回 True=写入成功；False=静默失败。
    """
    try:
        _append_line(path, line.encode("utf-8"))
        return True
    except Exception as exc:  # fail-safe 必须吞掉一切异常
        try:
            print("audit_logger: append failed (ignored): %r" % (exc,),
                  file=sys.stderr)
        except Exception:
            pass
        return False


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
        # RT-1（J-RT-2）：仅 PostToolUse 且 resp 解析后为空串时改写为
        # {"captured":false} 标记「未捕获」；tool_name 在场但 tool_response
        # 为空串时 resp 序列化为 '""'（「无输出」语义），维持原样不改写；
        # 其余事件空 resp 维持空串。
        if event == "PostToolUse" and resp == "":
            resp = '{"captured":false}'

        cwd = payload.get("cwd") or os.getcwd()
        session = (
            payload.get("session_id")
            or payload.get("sessionId")
            or os.environ.get("CLAUDE_SESSION_ID", "")
            or os.environ.get("MINIMAX_SESSION_ID", "")
        )
        # RT-1（member_opt 第 21 行修复项，J-RT-1）：session 缺失/空串/None
        # 一律不落 json null——回落合成标识
        # synthetic:{batch}:{sha256(cwd) 前 8 hex}:{紧凑 ts}，并在该行追加
        # 第 9 键 degraded:true，禁止静默丢弃任何事件；正常行绝不携带该键。
        # 仅空白字符的字符串视同空串（更严一侧）；非字符串真值 id（如数字）
        # 视为在场，原样保留不降级。紧凑 ts 与行 ts 字段同源（去除 - : .
        # 分隔符的字母数字形态），保证同行可互推导对账。
        # 判定行保持单行形态：tests 用例④变异守卫以此行文本为精确锚点
        session_blank = isinstance(session, str) and not session.strip()
        degraded = session is None or session_blank
        ts = datetime.datetime.now().isoformat(timespec="milliseconds")
        if degraded:
            digest8 = hashlib.sha256(
                str(cwd).encode("utf-8", "replace")).hexdigest()[:8]
            compact_ts = ts.replace("-", "").replace(":", "").replace(".", "")
            session = "synthetic:%s:%s:%s" % (batch, digest8, compact_ts)

        record = {
            "ts": ts,
            "event": event,
            "tool": tool,
            "session": session,
            "cwd": cwd,
            "batch": batch,
            "detail": detail,
            "resp": resp,
        }
        if degraded:
            # 仅降级行追加第 9 键（J-RT-1：既有 8 键恒在不变）
            record["degraded"] = True

        run_dir = os.path.join(root, ".workflow", "runs", batch)
        os.makedirs(run_dir, exist_ok=True)
        # FA-6：整行已在此完全序列化，append_line_safe 内单次 os.write 落盘
        append_line_safe(os.path.join(run_dir, "00_hooks_audit.jsonl"),
                         json.dumps(record, ensure_ascii=False) + "\n")
    except Exception:
        # 审计失败也绝不阻断业务流程
        pass
    finally:
        sys.exit(0)


if __name__ == "__main__":
    main()
