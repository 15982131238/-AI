#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""assert_gateway_routes.py —— 路由一致性断言（批次 20261210-2100-deploy-smoke · 分支 A · 契约 K6）

用途：
    把「本机网关模拟器实际注册的路由」与「deploy/nginx/jty-ai.conf 声明的 location」逐条比对，
    防止两处漂移（本机冒烟走的是模拟器，真实部署走的是 nginx；两者规则不一致时，
    本机冒烟通过并不能说明部署后的行为）。

    模拟器的路由表是在运行时从 jty-ai.conf 解析出来的，所以正常情况下两者必然一致；
    本断言的价值在于：①用**另一套独立的解析逻辑**交叉验证解析结果（模拟器的解析器若出错，
    本断言不会跟着错）；②固定「配置里有哪些 location」这一事实，任何一方被改动都会红；
    ③对红线 3 的拦截面做**行为级**验证（真实发请求，看响应）。

检查项：
    GR-01  配置里的 location 数量不少于最小集合（防止解析器整体失效后「空对空」通过）
    GR-02  配置中的每个 location（按出现顺序）都与模拟器注册的同序号路由逐字一致
    GR-03  模拟器没有注册配置里不存在的 location
    GR-04  剔除注释后的正文里，location 的个数与解析结果一致（注释里的 location 不计入）
    GR-05  行为级（裁决 J8）：/workspace/api/v1/linsight/tasks 经模拟器返回 403，
           响应体与配置文件里的 403 响应体逐字一致且含 40301
    GR-06  行为级：/api/v1/linsight/tasks 同上
    GR-07  行为级：/workspace/api/ 下非执行类路径不被拦截块误伤（命中转发放行规则）
    GR-08  模拟器只绑定 127.0.0.1（契约 K10）

退出码：
    0  全部通过
    1  存在不一致或行为验证失败
    2  无法执行（配置文件缺失、解析失败等）

--canary（非空转自证）：
    在内存中人为删掉模拟器的一条路由，再执行同一套比对。此时 GR-02 必须失败，
    脚本退出码为 1（验收 A3 期望的非 0）。若删掉路由后仍退出 0，说明断言空转。

依赖：仅标准库。
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import re
import shutil
import sys
import tempfile
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
MAIN_CONF = REPO_ROOT / "deploy" / "nginx" / "jty-ai.conf"
SIMULATOR = REPO_ROOT / "scripts" / "gateway_sim.py"

#: 模拟器模块的唯一模块名（不向本进程注入通用顶层名）
_SIM_MODULE_NAME = "jty_scripts_gateway_sim_for_routes"

#: 契约要求必须存在的 location（最少集合；多出来的也必须被模拟器注册）
REQUIRED_LOCATIONS: tuple[str, ...] = (
    "/",
    "/platform",
    "/api/",
    "/ext-api/",
    "/apps/smart-query/",
    "/apps/ops-dashboard/",
    "/apps/member-admin/",
)


# ---------------------------------------------------------------------------
# 配置侧：独立解析（不复用模拟器的解析器）
# ---------------------------------------------------------------------------
def strip_comments(text: str) -> str:
    """剔除 nginx 注释（引号字面量内的 # 不算）。"""
    out: list[str] = []
    for line in text.splitlines():
        buf: list[str] = []
        quote: str | None = None
        for ch in line:
            if quote is not None:
                buf.append(ch)
                if ch == quote:
                    quote = None
                continue
            if ch in ("'", '"'):
                quote = ch
                buf.append(ch)
                continue
            if ch == "#":
                break
            buf.append(ch)
        out.append("".join(buf))
    return "\n".join(out)


def conf_locations(text: str) -> list[str]:
    """从配置正文中按出现顺序取出每个 location 的参数文本（剔除注释后）。"""
    code = strip_comments(text)
    result: list[str] = []
    for m in re.finditer(r"(?m)^[ \t]*location[ \t]+(.+?)[ \t]*\{", code):
        result.append(m.group(1).strip())
    return result


def conf_block_body(text: str, marker: str) -> str | None:
    """取出 location 参数含 marker 的那个块的正文（用于读取 403 响应体原文）。"""
    code = strip_comments(text)
    m = re.search(r"(?m)^[ \t]*location[ \t]+(?P<hdr>[^\n]*" + re.escape(marker) + r")[^\n]*\{", code)
    if m is None:
        return None
    depth = 0
    quote: str | None = None
    for index in range(m.end() - 1, len(code)):
        ch = code[index]
        if quote is not None:
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
        elif ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return code[m.end() : index]
    return None


#: 契约形态的拦截块 location 正则：同时覆盖 /api/v1/ 与 /workspace/api/v1/ 两前缀（裁决 J8）。
#: conf_403_body 与 derive_probes 共用这一个模式，保证「读期望响应体」与「推导探针」定位到同一个块。
BLOCK_PATTERN_RE = re.compile(r"~\*?\s*\^/\(workspace/\)\?api/v1/\((?P<alternatives>[^)]+)\)")


def conf_403_body(text: str) -> str | None:
    """读取契约形态拦截块里 `return 403 '<响应体>';` 的响应体原文。

    找不到契约形态的拦截块、或块内没有 403 响应体时返回 None。
    """
    header = None
    for raw in conf_locations(text):
        if BLOCK_PATTERN_RE.match(raw):
            header = raw
            break
    if header is None:
        return None
    body = conf_block_body(text, header)
    if body is None:
        return None
    m = re.search(r"return\s+403\s+'([^']*)'\s*;", body)
    return m.group(1) if m else None


# ---------------------------------------------------------------------------
# 模拟器侧
# ---------------------------------------------------------------------------
def load_simulator():
    """以唯一模块名加载网关模拟器。"""
    spec = importlib.util.spec_from_file_location(_SIM_MODULE_NAME, SIMULATOR)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载模拟器：{SIMULATOR}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[_SIM_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


class _Upstream(BaseHTTPRequestHandler):
    """行为验证用的空上游：任何请求都回 200，并记录收到的路径。"""

    seen: list[str] = []

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def _handle(self) -> None:
        _Upstream.seen.append(self.path)
        payload = json.dumps({"ok": True, "path": self.path}).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = _handle
    do_POST = _handle


def _start(handler: type[BaseHTTPRequestHandler]) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


#: 允许请求的唯一形态：本机回环地址上的 http（行为检查只访问本函数自己启动的模拟网关）
_ALLOWED_TARGET_PREFIX = "http://127.0.0.1:"


def _fetch(base: str, path: str) -> tuple[int, bytes]:
    """向模拟器发一次 GET，返回 (状态码, 响应体)。连接失败抛异常。

    ``base`` 由调用方用本函数所在模块启动的服务端口拼装，``path`` 由配置推导，
    二者都不来自外部输入；这里仍然显式限定目标只允许「回环地址上的 http」，
    避免出现 file: 等非预期协议或非回环主机。
    """
    url = base + path
    if not base.startswith(_ALLOWED_TARGET_PREFIX):
        raise ValueError(f"行为检查只允许访问回环地址上的 http，实得：{base!r}")
    try:
        with urllib.request.urlopen(url, timeout=5) as response:  # nosec B310 - 目标已限定为回环 http
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def run_checks(conf_text: str, sim_module, drop_route: int | None = None) -> list[tuple[str, bool, str]]:
    """执行全部检查，返回 [(指纹, 是否通过, 说明)]。

    drop_route：不为 None 时，从模拟器路由表中删掉该下标的路由（仅 --canary 使用）。
    """
    items: list[tuple[str, bool, str]] = []

    def add(fingerprint: str, ok: bool, ok_msg: str, fail_msg: str) -> None:
        items.append((fingerprint, ok, ok_msg if ok else fail_msg))

    declared = conf_locations(conf_text)
    registered = [route["location"] for route in sim_module.registered_routes(sim_module.parse_locations(conf_text))]
    if drop_route is not None:
        if not 0 <= drop_route < len(registered):
            raise IndexError(f"canary 要删除的路由下标超出范围：{drop_route} / {len(registered)}")
        removed = registered.pop(drop_route)
    else:
        removed = ""

    add(
        "GR-01-CONF-LOCATION-MINIMUM",
        len(declared) >= len(REQUIRED_LOCATIONS) and all(loc in declared for loc in REQUIRED_LOCATIONS),
        f"配置含契约要求的最小 location 集合（共 {len(declared)} 个）",
        "配置中的 location 不足契约要求的最小集合，缺失："
        + str([loc for loc in REQUIRED_LOCATIONS if loc not in declared]),
    )
    add(
        "GR-02-CONF-AND-SIM-ROUTES-IDENTICAL",
        declared == registered,
        f"配置的 {len(declared)} 个 location 与模拟器注册的路由按顺序逐字一致",
        f"配置与模拟器路由不一致（配置 {len(declared)} 个，模拟器 {len(registered)} 个）："
        + (f"不一致的首项为第 {next((i for i, (a, b) in enumerate(zip(declared, registered)) if a != b), min(len(declared), len(registered)))} 项"
           + (f"，被删除的路由为 {removed!r}" if removed else "")
           + "）"),
    )
    add(
        "GR-03-SIM-HAS-NO-EXTRA-ROUTE",
        len(registered) <= len(declared) and all(route in declared for route in registered),
        "模拟器没有注册配置之外的 location",
        "模拟器注册了配置中不存在的 location",
    )
    # 注释里的 location 不计入：用「正文行首 location 计数」对照解析结果
    code_line_count = len(re.findall(r"(?m)^[ \t]*location[ \t]+", strip_comments(conf_text)))
    comment_location_count = len(re.findall(r"(?m)^[ \t]*#[^\n]*\blocation\b", conf_text))
    add(
        "GR-04-COMMENT-LOCATIONS-EXCLUDED",
        code_line_count == len(declared),
        f"仅统计正文中的 location（正文 {code_line_count} 个；注释中的 location 字样 {comment_location_count} 处未计入）",
        f"正文行首 location 计数（{code_line_count}）与解析结果（{len(declared)}）不一致",
    )
    add(
        "GR-08-SIM-BINDS-LOOPBACK-ONLY",
        getattr(sim_module, "BIND_HOST", None) == "127.0.0.1",
        "模拟器只绑定 127.0.0.1",
        f"模拟器的绑定地址不是 127.0.0.1：{getattr(sim_module, 'BIND_HOST', None)!r}",
    )
    return items


def derive_probes(conf_text: str) -> dict[str, str]:
    """从配置自身推导行为级探针路径（不写死任何具体路径）。

    拦截正则形如 ``^/(workspace/)?api/v1/(a|b|c|d)``：取第一可选项 a 作为执行类路径，
    分别在 ``/`` 与 ``/workspace/`` 两个前缀下构造应被拦截的探针；另取同前缀下不匹配该正则的
    一个路径作为应放行的探针（放行路径取 ``api/v1/`` 后接一个不在可选项中的名字）。
    配置里没有这样的拦截块时返回空字典（行为级检查不执行）。
    """
    block = None
    for raw in conf_locations(conf_text):
        match = BLOCK_PATTERN_RE.match(raw)
        if match:
            block = match
            break
    if block is None:
        return {}
    first_option = block.group("alternatives").split("|")[0]
    return {
        "blocked_bare": f"/api/v1/{first_option}",
        "blocked_workspace": f"/workspace/api/v1/{first_option}",
        "forwarded_workspace": "/workspace/api/v1/synthetic-non-exec-probe",
    }


def run_behavior_checks(conf_text: str, sim_module) -> list[tuple[str, bool, str]]:
    """行为级验证：真实启动模拟器并发请求。只对含契约拦截块的配置执行。

    返回 [(指纹, 是否通过, 说明)]；配置里没有拦截块时返回空列表。
    """
    probes = derive_probes(conf_text)
    if not probes:
        return []
    items: list[tuple[str, bool, str]] = []
    expected_body = conf_403_body(conf_text)

    def add(fingerprint: str, ok: bool, ok_msg: str, fail_msg: str) -> None:
        items.append((fingerprint, ok, ok_msg if ok else fail_msg))

    upstream = _start(_Upstream)
    tmp = Path(tempfile.mkdtemp(prefix="jty_gw_routes_"))
    gateway = None
    try:
        _Upstream.seen = []
        backend_base = f"http://127.0.0.1:{upstream.server_address[1]}"
        context = sim_module.SimContext(
            backend=backend_base,
            ext=backend_base,
            apps_dist=tmp / "apps",
            static_root=tmp / "static",
            locations=sim_module.parse_locations(conf_text),
            upstreams=sim_module.parse_upstreams(conf_text),
        )
        gateway = _start(sim_module.build_handler(context))
        base = f"http://127.0.0.1:{gateway.server_address[1]}"
        for fingerprint, key in (
            ("GR-05-WORKSPACE-PREFIX-BLOCKED", "blocked_workspace"),
            ("GR-06-API-PREFIX-BLOCKED", "blocked_bare"),
        ):
            path = probes[key]
            status, body = _fetch(base, path)
            text = body.decode("utf-8", errors="replace")
            ok = status == 403 and expected_body is not None and text == expected_body and "40301" in text
            add(
                fingerprint,
                ok,
                f"{path} 返回 403，响应体与配置逐字一致且含 40301",
                f"{path} 未按配置拦截：状态 {status}，响应体 {text[:80]!r}，配置中的响应体 {str(expected_body)[:80]!r}",
            )
        forwarded_path = probes["forwarded_workspace"]
        status, _body = _fetch(base, forwarded_path)
        stripped = forwarded_path[len("/workspace") :]
        forwarded = stripped in _Upstream.seen
        add(
            "GR-07-WORKSPACE-API-NON-EXEC-FORWARDED",
            status == 200 and forwarded,
            f"{forwarded_path} 未被拦截，剥离前缀后转发到基座后端",
            f"{forwarded_path} 应转发却未正确转发：状态 {status}，上游收到 {_Upstream.seen}",
        )
        add(
            "GR-09-GATEWAY-ACTUALLY-ON-LOOPBACK",
            gateway.server_address[0] == "127.0.0.1",
            "实际启动的模拟网关监听在 127.0.0.1",
            f"实际启动的模拟网关监听地址为 {gateway.server_address[0]!r}",
        )
    finally:
        for server in (gateway, upstream):
            if server is not None:
                server.shutdown()
                server.server_close()
        shutil.rmtree(tmp, ignore_errors=True)
    return items


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    canary_mode = "--canary" in args
    target = MAIN_CONF
    print(f"[assert_gateway_routes] 目标文件 = {target}" + ("（canary：人为删除一条路由）" if canary_mode else ""))
    if not target.is_file():
        print(f"[FAIL] GR-00-FILE-MISSING 目标文件不存在：{target}")
        return 2
    conf_text = target.read_text(encoding="utf-8")
    try:
        sim_module = load_simulator()
        items = run_checks(conf_text, sim_module, drop_route=0 if canary_mode else None)
        if not canary_mode:
            # 行为级检查针对真实配置执行（canary 只验证一致性比对能否检出删路由）
            items.extend(run_behavior_checks(conf_text, sim_module))
    except (ValueError, RuntimeError, IndexError, OSError) as exc:
        print(f"[ERROR] 无法执行断言：{type(exc).__name__}: {exc}")
        return 2

    fails = [(fingerprint, message) for fingerprint, ok, message in items if not ok]
    for fingerprint, ok, message in items:
        print(("[OK]   " if ok else "[FAIL] ") + fingerprint + " " + message)
    print()
    if canary_mode:
        hit = [fingerprint for fingerprint, _ in fails if fingerprint == "GR-02-CONF-AND-SIM-ROUTES-IDENTICAL"]
        if hit:
            print("CANARY_OK: 人为删除一条路由后被 GR-02 拦截 —— 非空转证明成立；按验收口径 A3 退出非 0（exit 1）")
            return 1
        if fails:
            print("CANARY_INVALID: 有失败项但不含 GR-02 —— 删除路由未被检出")
            return 2
        print("CANARY_FAIL: 删除一条路由后仍然全部通过 —— 断言空转")
        return 0
    if fails:
        print(f"RESULT: FAIL（{len(fails)} 项断言未通过，共 {len(items)} 项）")
        return 1
    print(f"RESULT: PASS（路由一致性全部 {len(items)} 项断言通过）")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # pragma: no cover
        pass
    sys.exit(main())
