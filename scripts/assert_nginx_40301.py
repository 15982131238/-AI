#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
assert_nginx_40301.py —— C-4 门禁断言：Nginx 40301 拦截层静态验收（Phase 1C 分支 deploy；
Phase 1D 分支 deploy 增补 NG-20~22：成员管理页静态接入）

依据：
  - CLAUDE.md 第 2 节红线 3（Web 端技能执行面三层封堵之 Nginx 拦截层）
  - 00_plan.md §3-K4（40301 断言口径）/ §3-K3（/ext-api/ 结尾斜杠剥前缀映射）
  - 00_plan.md §3-K6（Phase 1D：/apps/member-admin/ 静态接入 + 三应用目录口径一致 +
    回退目标前缀约束，断言 NG-20/21/22）
  - docs/交通院企业AI平台实施方案.md §6.1 关键代码示例 3

断言设计（防空转 / 防跨注释命中）：
  1. 全部结构断言在**剔除注释后**的配置正文上执行 —— 注释里出现 40301 /
     拦截路径等字样一律不算命中（Phase 0 CMD7 教训：正则不得跨注释命中）；
  2. 采用轻量花括号块解析器提取 upstream / server / location 块，
     proxy_buffering off、return 403 等指令必须落在**对应块内**才算通过；
  3. 403 响应体逐字比对（恰为 K4 报文，多一字少一字都失败）；
  4. 全文（含注释）禁止真实内网 IP / loopback 地址（红线 7）；
  5. NG-20/21/22（Phase 1D）：member-admin location 块 alias/try_files 逐字
     断言、三应用静态目录口径一致断言、try_files 回退目标前缀断言。

用法（退出码一律重定向落盘后直测，严禁管道取码）：
  python scripts/assert_nginx_40301.py            # B1：校验 deploy/nginx/jty-ai.conf
                                                  #     全部通过 → exit 0；任一失败 → exit 1
  python scripts/assert_nginx_40301.py --canary   # B2：对 tests/fixtures/synthetic_nginx_canary.conf
                                                  #     （缺 403 块的合成反例）执行同套断言：
                                                  #   exit 1 = 反例被拦截（且失败项恰含 403 相关指纹）——
                                                  #            非空转证明成立（验收期望的「非 0」形态）
                                                  #   exit 0 = 反例未被拦截 —— 断言空转（坏）
                                                  #   exit 2 = 拦截但失败项不含 403 相关指纹 ——
                                                  #            canary 样本无效（坏）

本脚本只读仓库文件，不写任何文件；仅依赖标准库。
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]

#: B1 默认校验目标
MAIN_CONF = REPO_ROOT / "deploy" / "nginx" / "jty-ai.conf"
#: B2 canary 反例（缺 403 块的合成样本）
CANARY_CONF = REPO_ROOT / "tests" / "fixtures" / "synthetic_nginx_canary.conf"

#: 红线 3 / K4：403 响应体逐字报文
EXPECT_403_BODY = (
    '{"status_code":40301,'
    '"status_message":"企业技能执行仅限桌面端本地沙箱调用，Web 端已禁用"}'
)
#: 红线 3 / K4：四条执行类路由前缀（逐字）。
#: 批次 20261210-2100-deploy-smoke：拦截前缀扩为 `^/(workspace/)?api/v1/`。
#: 原因：上游工作台前端以 /workspace 为基路径，接口请求形如 /workspace/api/v1/...，
#: 上游前端容器会把该前缀归一为 /api 再转发；只匹配 ^/api/v1/ 时经工作台前缀可绕过
#: 拦截（已用 re 实测：旧正则对 /workspace/api/v1/linsight/tasks 不命中）。
EXPECT_403_LOCATION = (
    "location ~* ^/(workspace/)?api/v1/"
    "(linsight/tasks|linsight/skills|mcp/stdio|validate/code)"
)

#: 内网 / loopback 地址形态（红线 7：禁真实内网 IP；本 conf 只允许域名与容器名）
PRIVATE_IP_RE = re.compile(
    r"\b(?:"
    r"10\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r"|172\.(?:1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}"
    r"|192\.168\.\d{1,3}\.\d{1,3}"
    r"|127\.\d{1,3}\.\d{1,3}\.\d{1,3}"
    r")\b"
)

#: K3 剥前缀映射注释（必须写在 conf 注释里）
PREFIX_MAP_PATTERNS = (
    ("/ext-api/v1/smart-query/validate", "/v1/smart-query/validate"),
    ("/ext-api/v1/audit/views/{view}", "/v1/audit/views/{view}"),
)

#: 403 拦截面相关指纹（canary 拦截判据）
GATE_403_FINGERPRINTS = {
    "NG-06-403-BLOCK-PATHS",
    "NG-07-403-DEFAULT-TYPE",
    "NG-08-403-RESPONSE-BODY",
    # NG-08b 同属 403 拦截面：拦截块缺失时它必然失败，须计入拦截判据
    "NG-08b-403-COVERS-WORKSPACE-PREFIX",
}


# ---------------------------------------------------------------------------
# 文本预处理：剔除 nginx 注释（引号字面量内的 # 不算注释）
# ---------------------------------------------------------------------------
def strip_nginx_comments(text: str) -> str:
    """剔除整行注释与行尾注释；单引号/双引号字符串字面量内的 # 原样保留。

    return 403 '{"status_code":40301,...}' 这类含 JSON 字面量的指令行不受影响
    （字面量内无 #，且有引号状态机保护）。
    """
    out_lines: list[str] = []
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
                break  # 行尾注释开始，截断其后内容
            buf.append(ch)
        out_lines.append("".join(buf).rstrip())
    return "\n".join(out_lines)


# ---------------------------------------------------------------------------
# 轻量块解析：提取 upstream / server / location 块（header, body）
# ---------------------------------------------------------------------------
def parse_blocks(code: str) -> list[tuple[str, str]]:
    """按花括号配对提取配置块（带引号字面量状态机）。

    返回 [(header, body)]；header 为块开始前的指令文本（如
    ``location /ext-api/``），body 为块内原文（含嵌套块）。仅服务于本
    断言脚本的受控输入（deploy/nginx/jty-ai.conf 与其 canary 派生样本），
    不追求通用 nginx 语法完备性。

    关键：引号字面量内的 ``{`` ``}`` ``;`` 按普通字符处理 —— 403 响应体
    JSON 报文（``{"status_code":40301,...}``）中的花括号绝不能被误认为
    配置块括号，否则块 body 会被切碎（冒烟实证，见 attempt-1 日记）。
    """
    blocks: list[tuple[str, str]] = []
    header_buf: list[str] = []
    stack: list[list] = []  # 每层 [header, body 字符列表]
    quote: str | None = None
    for ch in code:
        if quote is not None:
            # 引号字面量内：一切字符（含 { } ;）原样进最内层 body
            if stack:
                stack[-1][1].append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            if stack:
                stack[-1][1].append(ch)
            continue
        if ch == "{":
            stack.append(["".join(header_buf).strip(), ["{"]])
            header_buf = []
        elif ch == "}":
            if stack:
                hdr, body = stack.pop()
                body.append("}")
                blocks.append((hdr, "".join(body).strip()))
            header_buf = []
        elif ch == ";":
            # 指令结束：丢弃 header 候选缓冲（防止裸指令污染下一块 header）
            header_buf = []
            if stack:
                stack[-1][1].append(ch)
        else:
            header_buf.append(ch)
            if stack:
                stack[-1][1].append(ch)
    return blocks


def find_block(blocks: list[tuple[str, str]], prefix: str) -> str | None:
    """按 header 前缀查找块 body；命中多个时取第一个。"""
    for hdr, body in blocks:
        if hdr.startswith(prefix):
            return body
    return None


# ---------------------------------------------------------------------------
# 断言主体：一次性产出全部检查项（含通过项，供逐项 OK 打印）
# ---------------------------------------------------------------------------
def collect_items(raw_text: str) -> list[tuple[str, bool, str]]:
    """对一份 nginx 配置文本执行 K4 全套断言。

    返回 [(fingerprint, ok, message)]；ok=True 为通过项（message 为正向描述），
    ok=False 为失败项（message 为失败原因）。
    """
    items: list[tuple[str, bool, str]] = []
    code = strip_nginx_comments(raw_text)
    blocks = parse_blocks(code)
    server_body = find_block(blocks, "server")

    def add(fingerprint: str, ok: bool, ok_msg: str, fail_msg: str) -> None:
        items.append((fingerprint, ok, ok_msg if ok else fail_msg))

    # ---- NG-01/02：upstream 定义（容器名 + 端口） ----
    up_bisheng = find_block(blocks, "upstream bisheng_backend")
    add(
        "NG-01-UPSTREAM-BISHENG",
        up_bisheng is not None and "server bisheng-backend:7860;" in up_bisheng,
        "upstream bisheng_backend 含 server bisheng-backend:7860;",
        "必须存在 upstream bisheng_backend 且含 server bisheng-backend:7860;",
    )
    up_ext = find_block(blocks, "upstream jty_extensions")
    add(
        "NG-02-UPSTREAM-EXT",
        up_ext is not None and "server jty-extensions:8090;" in up_ext,
        "upstream jty_extensions 含 server jty-extensions:8090;",
        "必须存在 upstream jty_extensions 且含 server jty-extensions:8090;",
    )

    # ---- NG-03~05：server 入口要素 ----
    add(
        "NG-03-LISTEN-443-SSL-HTTP2",
        server_body is not None
        and re.search(r"\blisten\s+443\s+ssl\s+http2\s*;", server_body) is not None,
        "server 块含 listen 443 ssl http2;",
        "server 块必须含 listen 443 ssl http2;",
    )
    add(
        "NG-04-SERVERNAME-PLACEHOLDER",
        server_body is not None
        and re.search(r"\bserver_name\s+ai\.jty\.internal\s*;", server_body) is not None,
        "server_name 为占位域名 ai.jty.internal（无真实内网 IP）",
        "server 块必须含 server_name ai.jty.internal;（占位域名，严禁真实内网 IP）",
    )
    add(
        "NG-05-CLIENT-MAX-BODY-200M",
        server_body is not None
        and re.search(r"\bclient_max_body_size\s+200M\s*;", server_body) is not None,
        "client_max_body_size 200M",
        "server 块必须含 client_max_body_size 200M;",
    )

    # ---- NG-06/07/08：40301 拦截块（红线 3 核心） ----
    loc403_body = None
    loc403_header = ""
    for hdr, body in blocks:
        if (
            hdr.startswith("location")
            and "^/(workspace/)?api/v1/" in hdr
            and hdr.strip().endswith("(linsight/tasks|linsight/skills|mcp/stdio|validate/code)")
        ):
            loc403_body = body
            loc403_header = hdr
            break
    add(
        "NG-06-403-BLOCK-PATHS",
        loc403_body is not None,
        f"403 拦截块存在（{EXPECT_403_LOCATION}，剔除注释后的正文层面）",
        f"必须存在拦截块 `{EXPECT_403_LOCATION}`（剔除注释后的正文层面）",
    )
    if loc403_body is not None:
        add(
            "NG-07-403-DEFAULT-TYPE",
            "default_type application/json;" in loc403_body,
            "403 块含 default_type application/json;",
            "403 拦截块必须含 default_type application/json;",
        )
        m = re.search(r"return\s+403\s+'([^']+)'\s*;", loc403_body)
        add(
            "NG-08-403-RESPONSE-BODY",
            m is not None and m.group(1) == EXPECT_403_BODY,
            "403 响应体逐字等于 K4 报文",
            "403 响应体必须逐字等于 " + EXPECT_403_BODY,
        )
    else:
        items.append(("NG-07-403-DEFAULT-TYPE", False, "403 拦截块缺失，无法断言 default_type"))
        items.append(("NG-08-403-RESPONSE-BODY", False, "403 拦截块缺失，无法断言响应体"))

    # ---- NG-08b：拦截正则必须覆盖工作台前缀（红线 3 防绕过）----
    # 对拦截块的 location 文本做**行为级**验证：用它与 nginx 相同的不区分大小写语义
    # 编译后，两个前缀下的四条执行类路径都必须命中。旧正则 ^/api/v1/ 在此断言下失败。
    # 定位条件与上面 NG-06 取 loc403 块头是同一块（loc403_header），避免两处各写一套条件。
    bypass_ok = False
    match = re.match(r"location\s+~\*?\s*(\S+)", loc403_header) if loc403_header else None
    if match is not None:
        try:
            compiled = re.compile(match.group(1), re.IGNORECASE)
        except re.error:
            compiled = None
        if compiled is not None:
            probes = [
                f"{prefix}api/v1/{tail}"
                for prefix in ("/", "/workspace/")
                for tail in ("linsight/tasks", "linsight/skills", "mcp/stdio", "validate/code")
            ]
            bypass_ok = all(compiled.search(probe) is not None for probe in probes)
    add(
        "NG-08b-403-COVERS-WORKSPACE-PREFIX",
        bypass_ok,
        "403 拦截正则同时覆盖 /api/v1/ 与 /workspace/api/v1/ 两前缀（工作台前缀不可绕过）",
        "403 拦截正则必须同时覆盖 /api/v1/ 与 /workspace/api/v1/ 两前缀下的四条执行类路径",
    )

    # ---- NG-09/10：BISHENG 双 SPA 静态托管 ----
    root_body = None
    for hdr, body in blocks:
        if hdr.strip() == "location /":
            root_body = body
            break
    add(
        "NG-09-LOCATION-ROOT",
        root_body is not None
        and "/usr/share/nginx/bisheng/client/build" in root_body
        and "try_files" in root_body,
        "location / 托管 BISHENG client SPA（root build 目录 + try_files）",
        "location / 必须托管 BISHENG client SPA（root build 目录 + try_files）",
    )
    platform_body = find_block(blocks, "location /platform")
    add(
        "NG-10-LOCATION-PLATFORM",
        platform_body is not None
        and "/usr/share/nginx/bisheng/platform/build" in platform_body
        and "try_files" in platform_body,
        "location /platform 托管 BISHENG platform SPA（alias build 目录 + try_files）",
        "location /platform 必须托管 BISHENG platform SPA（alias build 目录 + try_files）",
    )

    # ---- NG-11/12：/api/ SSE/WebSocket 零缓冲 ----
    api_body = find_block(blocks, "location /api/")
    add(
        "NG-11-API-SSE-ZERO-BUFFER",
        api_body is not None
        and "proxy_pass http://bisheng_backend;" in api_body
        and "proxy_buffering off;" in api_body
        and "proxy_read_timeout 600s;" in api_body,
        "location /api/ 零缓冲 + read_timeout 600s（SSE 流式）",
        "location /api/ 必须 proxy_pass http://bisheng_backend 且 "
        "proxy_buffering off + proxy_read_timeout 600s（SSE/WebSocket 零缓冲）",
    )
    add(
        "NG-12-API-WEBSOCKET-HEADERS",
        api_body is not None
        and "proxy_set_header Upgrade $http_upgrade;" in api_body
        and 'proxy_set_header Connection "upgrade";' in api_body,
        "location /api/ 含 Upgrade / Connection upgrade 头",
        "location /api/ 必须含 Upgrade / Connection \"upgrade\" 头（WebSocket 支持）",
    )

    # ---- NG-13/14：/ext-api/ 结尾斜杠剥前缀（K3） ----
    ext_body = find_block(blocks, "location /ext-api/")
    add(
        "NG-13-EXT-API-PREFIX-STRIP",
        ext_body is not None
        and re.search(r"proxy_pass\s+http://jty_extensions/\s*;", ext_body) is not None,
        "location /ext-api/ 结尾斜杠剥 /ext-api 前缀（proxy_pass http://jty_extensions/）",
        "location /ext-api/ 必须 proxy_pass http://jty_extensions/（结尾斜杠剥 /ext-api 前缀）",
    )
    add(
        "NG-14-EXT-API-ZERO-BUFFER",
        ext_body is not None
        and "proxy_buffering off;" in ext_body
        and "proxy_read_timeout 300s;" in ext_body,
        "location /ext-api/ 零缓冲 + read_timeout 300s",
        "location /ext-api/ 必须 proxy_buffering off + proxy_read_timeout 300s",
    )

    # ---- NG-15：/apps/ 两个同域前端 ----
    for app in ("smart-query", "ops-dashboard"):
        app_body = find_block(blocks, f"location /apps/{app}/")
        add(
            f"NG-15-APPS-{app.upper()}",
            app_body is not None
            and f"/usr/share/nginx/jty-apps/{app}/dist/" in app_body
            and "try_files" in app_body,
            f"location /apps/{app}/ alias dist + try_files（SPA 回退）",
            f"location /apps/{app}/ 必须 alias dist 目录 + try_files（SPA 回退）",
        )

    # ---- NG-16/17：desktop-updates 清单无缓存 + 常规长缓存 ----
    yml_body = None
    for hdr, body in blocks:
        if hdr.startswith("location") and "desktop-updates" in hdr and ".ya?ml" in hdr:
            yml_body = body
            break
    add(
        "NG-16-DESKTOP-UPDATES-YML-NO-CACHE",
        yml_body is not None
        and re.search(r'Cache-Control\s+"[^"]*no-store[^"]*"', yml_body) is not None
        and re.search(r'Cache-Control\s+"[^"]*no-cache[^"]*"', yml_body) is not None
        and re.search(r'Cache-Control\s+"[^"]*must-revalidate[^"]*"', yml_body) is not None,
        "desktop-updates yml 正则块 Cache-Control 含 no-store, no-cache, must-revalidate",
        "desktop-updates yml 正则块必须 Cache-Control 含 no-store, no-cache, must-revalidate",
    )
    long_body = find_block(blocks, "location /desktop-updates/")
    add(
        "NG-17-DESKTOP-UPDATES-LONG-CACHE",
        long_body is not None
        and re.search(r'Cache-Control\s+"[^"]*max-age=86400[^"]*"', long_body) is not None,
        "desktop-updates 常规块长缓存（max-age=86400）",
        "desktop-updates 常规块必须长缓存（Cache-Control 含 max-age=86400）",
    )

    # ---- NG-18：红线 7 —— 全文（含注释）禁真实内网 IP / loopback ----
    ip_hits = PRIVATE_IP_RE.findall(raw_text)
    add(
        "NG-18-NO-REAL-IP",
        not ip_hits,
        "全文（含注释）无内网/loopback IP",
        f"全文（含注释）禁止出现内网/loopback IP，命中：{sorted(set(ip_hits))}",
    )

    # ---- NG-19：K3 剥前缀映射注释（派单要求写在 conf 注释中） ----
    for src, dst in PREFIX_MAP_PATTERNS:
        add(
            "NG-19-PREFIX-MAP-DOC",
            f"{src} → {dst}" in raw_text,
            f"注释已写明剥前缀映射：{src} → {dst}",
            f"conf 注释必须写明剥前缀映射：{src} → {dst}",
        )

    # ---- NG-20：成员管理页静态接入（Phase 1D K6，alias/try_files 逐字） ----
    member_admin_header = "location /apps/member-admin/"
    member_body = find_block(blocks, member_admin_header)
    add(
        "NG-20-MEMBER-ADMIN-LOCATION",
        member_body is not None
        and "alias /usr/share/nginx/jty-apps/member-admin/dist/;" in member_body
        and "try_files $uri $uri/ /apps/member-admin/index.html;" in member_body,
        "location /apps/member-admin/ 存在且 alias/try_files 逐字符合 K6 契约（剔除注释后的正文层面）",
        "必须存在 location /apps/member-admin/ 且含逐字指令 alias "
        "/usr/share/nginx/jty-apps/member-admin/dist/; 与 try_files $uri $uri/ "
        "/apps/member-admin/index.html;（K6）",
    )

    # ---- NG-21：三应用静态目录口径一致（Phase 1D K6） ----
    apps_three = ("smart-query", "ops-dashboard", "member-admin")
    consistent = True
    for app in apps_three:
        app_body = find_block(blocks, f"location /apps/{app}/")
        if app_body is None or f"alias /usr/share/nginx/jty-apps/{app}/dist/;" not in app_body:
            consistent = False
            break
    add(
        "NG-21-APPS-STATIC-DIR-CONSISTENT",
        consistent,
        "三应用静态目录口径一致：alias /usr/share/nginx/jty-apps/<app>/dist/"
        "（smart-query / ops-dashboard / member-admin）",
        "三应用（smart-query / ops-dashboard / member-admin）必须统一口径 "
        "alias /usr/share/nginx/jty-apps/<app>/dist/;",
    )

    # ---- NG-22：member-admin try_files 回退目标前缀（Phase 1D K6） ----
    fallback_ok = False
    if member_body is not None:
        m_try = re.search(r"try_files\s+([^;]+);", member_body)
        if m_try is not None:
            try_tokens = m_try.group(1).split()
            fallback_ok = bool(try_tokens) and try_tokens[-1].startswith("/apps/member-admin/")
    add(
        "NG-22-MEMBER-ADMIN-FALLBACK-PREFIX",
        fallback_ok,
        "member-admin 的 try_files 回退目标落在 /apps/member-admin/ 前缀下（SPA 回退不出应用边界）",
        "member-admin 的 try_files 最后回退目标必须以 /apps/member-admin/ 为前缀",
    )

    return items


def run_checks(raw_text: str) -> list[tuple[str, str]]:
    """断言入口：返回失败项 [(fingerprint, message)]；空清单 = 全部通过。"""
    return [(fp, msg) for fp, ok, msg in collect_items(raw_text) if not ok]


# ---------------------------------------------------------------------------
# CLI 入口
# ---------------------------------------------------------------------------
def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    canary_mode = "--canary" in argv

    target = CANARY_CONF if canary_mode else MAIN_CONF
    print(f"[assert_nginx_40301] 目标文件 = {target}")
    if not target.is_file():
        print(f"[FAIL] NG-00-FILE-MISSING 目标文件不存在：{target}")
        return 2 if canary_mode else 1
    raw_text = target.read_text(encoding="utf-8")

    items = collect_items(raw_text)
    fails = [(fp, msg) for fp, ok, msg in items if not ok]
    for fp, ok, msg in items:
        print(("[OK]   " if ok else "[FAIL] ") + f"{fp} {msg}")

    print()
    if canary_mode:
        gate_hits = sorted({fp for fp, _ in fails if fp in GATE_403_FINGERPRINTS})
        if not fails:
            print("CANARY_FAIL: 反例未被拦截 —— 断言空转（非空转证明不成立）")
            return 0
        if gate_hits:
            print(
                "CANARY_OK: 缺 403 块的反例被同套断言拦截 "
                f"（命中 {gate_hits}）—— 非空转证明成立；"
                "按验收口径 B2 退出非 0（exit 1）"
            )
            return 1
        print("CANARY_INVALID: 有失败项但不含 403 相关指纹 —— canary 样本无效")
        return 2

    if fails:
        print(f"RESULT: FAIL（{len(fails)} 项断言未通过，共 {len(items)} 项）")
        return 1
    print(f"RESULT: PASS（K4 全部 {len(items)} 项静态断言通过）")
    return 0


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:  # pragma: no cover - 老版本 Python 兜底
        pass
    sys.exit(main())
