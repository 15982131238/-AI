#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gateway_sim.py —— 本机网关模拟器：按 deploy/nginx/jty-ai.conf 的 location 规则提供静态文件与反向代理。

用途（批次 20261210-2100-deploy-smoke · 分支 A · 契约 K4）：
    本机没有 nginx 与 Docker。本工具用 Python 标准库按**同一套路由规则**模拟统一入口网关，
    供本机冒烟使用。它不是 nginx，只实现 jty-ai.conf 实际用到的那部分指令语义。

路由规则的唯一真源是 deploy/nginx/jty-ai.conf：
    本工具**不手抄**任何 location / 正则 / 响应体，全部在启动时从该文件解析得到，
    因此配置变更后模拟器自动跟随。两者是否一致由 scripts/assert_gateway_routes.py 断言。

参数（名称固定，其它分支依赖，不可改）：
    --port         监听端口，默认 8443
    --backend      模拟基座后端地址（对应 upstream bisheng_backend）
    --ext          扩展服务地址（对应 upstream jty_extensions）
    --apps-dist    三个自研前端构建产物的根目录（其下按应用名分子目录，直出布局，无 dist 层）
    --static-root  基座双前端构建产物的根目录（其下需有 client/build 与 platform/build）
    --conf         路由规则文件路径，默认 deploy/nginx/jty-ai.conf

安全：
    只绑定 127.0.0.1（契约 K10），不提供任何绑定其它地址的参数；
    静态文件解析后必须仍位于对应根目录内（防路径穿越）；仅用于本机冒烟，不用于生产。

依赖：仅标准库。
"""

from __future__ import annotations

import argparse
import http.client
import re
import sys
import urllib.parse
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONF = REPO_ROOT / "deploy" / "nginx" / "jty-ai.conf"

#: 只绑定回环地址（契约 K10）
BIND_HOST = "127.0.0.1"

#: 容器内的静态根路径 → 模拟器宿主目录的映射键
#: （jty-ai.conf 写的是容器内路径，模拟器把其中几个前缀映射到本机目录）
CONTAINER_STATIC_PREFIXES: tuple[tuple[str, str], ...] = (
    ("/usr/share/nginx/jty-apps/", "apps_dist"),
    ("/usr/share/nginx/bisheng/client/build", "client_build"),
    ("/usr/share/nginx/bisheng/platform/build", "platform_build"),
)


# ---------------------------------------------------------------------------
# nginx 配置解析
# ---------------------------------------------------------------------------
def strip_nginx_comments(text: str) -> str:
    """剔除注释（引号字面量内的 # 不算注释）。"""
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
        out.append("".join(buf).rstrip())
    return "\n".join(out)


def split_args(segment: str) -> list[str]:
    """把一段指令文本按空白切成参数，引号字面量保留内容、去掉引号。

    ``return 403 '{"a":1}'`` 的参数段 ``403 '{"a":1}'`` → ``["403", '{"a":1}']``。
    """
    args: list[str] = []
    buf: list[str] = []
    quote: str | None = None
    for ch in segment:
        if quote is not None:
            if ch == quote:
                quote = None
            else:
                buf.append(ch)
            continue
        if ch in ("'", '"'):
            quote = ch
            continue
        if ch.isspace():
            if buf:
                args.append("".join(buf))
                buf = []
            continue
        buf.append(ch)
    if buf:
        args.append("".join(buf))
    return args


def parse_directives(body: str) -> list[tuple[str, list[str]]]:
    """把块体内的顶层指令解析成 [(指令名, [参数...])]（按出现顺序；嵌套块的内容跳过）。"""
    result: list[tuple[str, list[str]]] = []
    quote: str | None = None
    depth = 0
    buf: list[str] = []
    for ch in body:
        if quote is not None:
            buf.append(ch)
            if ch == quote:
                quote = None
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            continue
        if ch == "{":
            depth += 1
            continue
        if ch == "}":
            depth -= 1
            continue
        if ch == ";" and depth == 0:
            args = split_args("".join(buf))
            if args:
                result.append((args[0], args[1:]))
            buf = []
            continue
        if depth == 0:
            buf.append(ch)
    return result


@dataclass(frozen=True)
class Location:
    """jty-ai.conf 中的一个 location 块（解析后的形态）。"""

    raw: str  # 原始 location 参数，如 /ext-api/ 或 ~* ^/(workspace/)?api/v1/(...)
    kind: str  # "prefix" | "regex"
    prefix: str  # kind == "prefix" 时有效
    pattern: str  # kind == "regex" 时有效：正则原文
    flags: int  # kind == "regex" 时有效：re.IGNORECASE 或 0
    directives: tuple[tuple[str, tuple[str, ...]], ...]

    def compiled(self) -> re.Pattern[str]:
        return re.compile(self.pattern, self.flags)

    def get(self, name: str) -> list[str] | None:
        for key, args in self.directives:
            if key == name:
                return list(args)
        return None


def _build_location(raw: str, body: str) -> Location:
    if raw.startswith("~* "):
        kind, pattern, flags, prefix = "regex", raw[3:].strip(), re.IGNORECASE, ""
    elif raw.startswith("~ "):
        kind, pattern, flags, prefix = "regex", raw[2:].strip(), 0, ""
    else:
        if raw[:1] in ("=", "^") or raw.startswith("^~"):
            raise ValueError(f"模拟器不支持的 location 修饰符：{raw!r}")
        kind, pattern, flags, prefix = "prefix", "", 0, raw
    return Location(
        raw=raw,
        kind=kind,
        prefix=prefix,
        pattern=pattern,
        flags=flags,
        directives=tuple((name, tuple(args)) for name, args in parse_directives(body)),
    )


def parse_locations(conf_text: str) -> list[Location]:
    """解析 jty-ai.conf 中全部 location 块，按出现顺序返回。

    只识别本配置实际使用的形态：前缀、``~*``（不区分大小写）、``~``（区分大小写）。
    注释里的 location 在剔除注释后自然不出现。
    """
    code = strip_nginx_comments(conf_text)
    locations: list[Location] = []
    for m in re.finditer(r"(?m)^\s*location\s+", code):
        head_start = m.end()
        quote: str | None = None
        j = head_start
        while j < len(code):
            ch = code[j]
            if quote is not None:
                if ch == quote:
                    quote = None
            elif ch in ("'", '"'):
                quote = ch
            elif ch == "{":
                break
            j += 1
        else:
            raise ValueError("location 块头没有对应的 '{'")
        raw = code[head_start:j].strip()
        depth = 0
        k = j
        quote = None
        while k < len(code):
            ch = code[k]
            if quote is not None:
                if ch == quote:
                    quote = None
            elif ch in ("'", '"'):
                quote = ch
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    break
            k += 1
        else:
            raise ValueError(f"location 块没有闭合：{raw!r}")
        locations.append(_build_location(raw, code[j + 1 : k]))
    return locations


def parse_upstreams(conf_text: str) -> dict[str, str]:
    """解析 upstream 块，返回 {upstream 名: "host:port"}。"""
    code = strip_nginx_comments(conf_text)
    result: dict[str, str] = {}
    for m in re.finditer(r"upstream\s+(\S+)\s*\{", code):
        end = code.find("}", m.end())
        server = re.search(r"server\s+(\S+?);", code[m.end() : end])
        if server:
            result[m.group(1)] = server.group(1)
    return result


def match_location(locations: list[Location], path: str) -> Location | None:
    """按 nginx 的 location 选择规则选出处理 path 的 location。

    nginx 规则：先记住最长的前缀匹配；再按配置中的出现顺序检查正则，首个命中的正则生效；
    正则都不命中时才用之前记住的前缀匹配。
    """
    best: Location | None = None
    for loc in locations:
        if loc.kind == "prefix" and path.startswith(loc.prefix):
            if best is None or len(loc.prefix) > len(best.prefix):
                best = loc
    for loc in locations:
        if loc.kind == "regex" and loc.compiled().search(path) is not None:
            return loc
    return best


def registered_routes(locations: list[Location]) -> list[dict[str, str]]:
    """导出模拟器注册的路由表（供路由一致性断言逐条比对）。"""
    return [{"location": loc.raw, "kind": loc.kind} for loc in locations]


# ---------------------------------------------------------------------------
# 运行期上下文
# ---------------------------------------------------------------------------
@dataclass
class SimContext:
    """模拟器的运行期配置（由命令行参数与解析后的配置组成）。"""

    backend: str  # 基座后端地址（upstream bisheng_backend 的本机替身）
    ext: str  # 扩展服务地址（upstream jty_extensions 的本机替身）
    apps_dist: Path  # /usr/share/nginx/jty-apps 对应的宿主目录
    static_root: Path  # 其下需有 client/build 与 platform/build
    locations: list[Location] = field(default_factory=list)
    upstreams: dict[str, str] = field(default_factory=dict)

    def upstream_base(self, name: str) -> str:
        """upstream 名 → 本机模拟地址（补全 scheme，去掉结尾斜杠）。

        只认识契约内的两个 upstream；其它名字在启动时已被 ``load_context`` 拒绝，
        这里再遇到属于不应出现的状态，抛错。
        """
        server = self.upstreams.get(name, "")
        host = server.split(":", 1)[0]
        if host == "bisheng-backend":
            base = self.backend
        elif host == "jty-extensions":
            base = self.ext
        else:
            raise ValueError(f"配置中出现了未提供模拟地址的上游：{server!r}（upstream {name}）")
        if "://" not in base:
            base = "http://" + base
        return base.rstrip("/")

    def unknown_upstreams(self) -> list[str]:
        """返回配置里出现、但模拟器无法提供地址的 upstream（空列表表示全部可用）。"""
        unknown: list[str] = []
        for name, server in self.upstreams.items():
            host = server.split(":", 1)[0]
            if host not in ("bisheng-backend", "jty-extensions"):
                unknown.append(f"{name}（{server}）")
        return unknown

    def map_static(self, container_path: str) -> tuple[Path, str] | None:
        """容器内静态路径 → (宿主目录, 被替换掉的前缀长度)；无法映射返回 None。

        jty-apps 为直出布局（裁决 J29）：/usr/share/nginx/jty-apps/smart-query/ → (<apps-dist>/smart-query, 前缀长度)。
        要求恰含一个应用名段；带更深路径段（如旧 dist 布局的两段形态）一律拒绝，保持 fail-closed。
        """
        normalized = container_path if container_path.endswith("/") else container_path + "/"
        for prefix, key in CONTAINER_STATIC_PREFIXES:
            if normalized.startswith(prefix):
                if key == "apps_dist":
                    # /usr/share/nginx/jty-apps/<应用名>/ → <apps-dist>/<应用名>/
                    rest = normalized[len(prefix) :]
                    parts = rest.rstrip("/").split("/")
                    if len(parts) != 1 or not parts[0]:
                        return None
                    host_dir = self.apps_dist.joinpath(parts[0])
                elif key == "client_build":
                    host_dir = self.static_root / "client" / "build"
                else:
                    host_dir = self.static_root / "platform" / "build"
                return host_dir, prefix
        return None


def _safe_child(root: Path, relative: str) -> Path | None:
    """把 relative 拼到 root 下；出现 .. 或结果越出 root 时返回 None（防路径穿越）。"""
    rel = urllib.parse.unquote(relative).replace("\\", "/")
    parts = [p for p in rel.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        return None
    candidate = root.joinpath(*parts) if parts else root
    try:
        candidate.resolve().relative_to(root.resolve())
    except (ValueError, OSError):
        return None
    return candidate


def _expand_vars(token: str, path: str, query: str, match: re.Match[str] | None) -> str:
    """展开 try_files / alias / rewrite 里用到的 nginx 变量。"""
    out = token.replace("$uri", path).replace("$args", query).replace("$request_uri", path)
    if match is not None:
        for index in range(0, 10):
            out = out.replace(f"${index}", match.group(index) or "")
    return out


def resolve_static(loc: Location, path: str, ctx: SimContext, match: re.Match[str] | None) -> Path | None:
    """按 root / alias / try_files 语义解析静态文件，返回命中的文件路径（无则 None）。

    * root  ：请求路径原样拼到 root 目录之后；
    * alias ：请求路径去掉 location 匹配前缀后的剩余部分，拼到 alias 目标之后；
    * try_files ：逐个尝试各候选；回退目标按 nginx 语义重新做一次 location 匹配
      （回退目标通常落在另一个 location，如 /workspace/index.html → location /workspace/）。
    """
    directives = {name: args for name, args in loc.directives}
    try_files = directives.get("try_files") or []
    if "$uri" in try_files:
        candidate = _static_file(loc, path, ctx, match, directives)
        if candidate is not None and candidate.is_file():
            return candidate
    for token in try_files:
        if token in ("$uri", "$uri/") or token.startswith("@"):
            continue
        fallback_uri = _expand_vars(token, path, "", match)
        target_loc = match_location(ctx.locations, fallback_uri)
        if target_loc is None:
            continue
        target_match = target_loc.compiled().search(fallback_uri) if target_loc.kind == "regex" else None
        candidate = _static_file(target_loc, fallback_uri, ctx, target_match, {n: a for n, a in target_loc.directives})
        if candidate is not None and candidate.is_file():
            return candidate
    return None


def _static_file(
    loc: Location,
    path: str,
    ctx: SimContext,
    match: re.Match[str] | None,
    directives: dict[str, list[str]],
) -> Path | None:
    """按单个 location 的 root / alias 计算出 path 对应的文件路径（不检查是否存在）。"""
    if "alias" in directives:
        target = _expand_vars(directives["alias"][0], path, "", match)
        mapping = ctx.map_static(target)
        if mapping is None:
            return None
        host_dir, prefix = mapping
        if loc.kind == "prefix":
            remainder = path[len(loc.prefix) :]
        else:
            remainder = path[match.end() :] if match is not None else path
        return _safe_child(host_dir, remainder)
    if "root" in directives:
        mapping = ctx.map_static(_expand_vars(directives["root"][0], path, "", match))
        if mapping is None:
            return None
        host_dir, prefix = mapping
        # root：<容器内 root 路径> + <完整请求路径> → 宿主目录 + <完整请求路径>
        return _safe_child(host_dir, path)
    return None


def _rewrite_path(loc: Location, path: str) -> str:
    """应用 location 内的 rewrite 指令（仅支持 break 标志）。返回重写后的路径。"""
    for name, args in loc.directives:
        if name != "rewrite":
            continue
        pattern, replacement = args[0], args[1]
        flag = args[2] if len(args) > 2 else ""
        if flag != "break":
            raise ValueError(f"模拟器只支持 rewrite 的 break 标志，实得 {flag!r}")
        # nginx 的替换串用 $1 $2 表示捕获组，Python 的 re.subn 用 \1 \2：先转换再替换
        py_replacement = re.sub(r"\$(\d+)", r"\\1", replacement)
        new_path, count = re.subn(pattern, py_replacement, path)
        if count:
            path = new_path
    return path


def forward_target(loc: Location, path: str, ctx: SimContext) -> tuple[str, str]:
    """计算代理转发的目标：返回 (上游基础地址, 转发路径)。

    proxy_pass 的前缀语义：
        proxy_pass http://upstream;    路径透传
        proxy_pass http://upstream/;   去掉 location 前缀后的剩余部分拼到目标之后
    """
    forwarded = _rewrite_path(loc, path)
    directives = {name: args for name, args in loc.directives}
    target = directives["proxy_pass"][0]
    parsed = re.match(r"https?://([^/]+)(/.*)?$", target)
    if parsed is None:
        raise ValueError(f"无法解析 proxy_pass 目标：{target!r}")
    base = ctx.upstream_base(parsed.group(1))
    tail = parsed.group(2) or ""
    if tail == "":
        return base, forwarded
    if loc.kind != "prefix" or not forwarded.startswith(loc.prefix):
        raise ValueError(
            f"proxy_pass 带路径时要求前缀 location 且路径以 location 前缀开头：{target!r} {forwarded!r}"
        )
    return base, tail + forwarded[len(loc.prefix) :]


# ---------------------------------------------------------------------------
# 请求处理
# ---------------------------------------------------------------------------
#: 不向下游转发的请求头（逐跳头与由模拟器自行计算的头）
_HOP_BY_HOP_HEADERS: frozenset[str] = frozenset(
    {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade", "host", "content-length"}
)
#: 不回写给客户端的响应头（逐跳头）
_HOP_BY_HOP_RESPONSE_HEADERS: frozenset[str] = frozenset(
    {"connection", "keep-alive", "transfer-encoding", "te", "trailer", "upgrade", "proxy-authenticate", "proxy-authorization"}
)

#: 响应的 Content-Type（静态文件按扩展名判断；未知的按 octet-stream）
_CONTENT_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8", ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8", ".svg": "image/svg+xml", ".png": "image/png",
    ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".ico": "image/x-icon",
    ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".map": "application/json; charset=utf-8",
    ".txt": "text/plain; charset=utf-8", ".yml": "text/yaml; charset=utf-8", ".yaml": "text/yaml; charset=utf-8",
    ".exe": "application/octet-stream", ".blockmap": "application/octet-stream", ".wasm": "application/wasm",
}


def _guess_content_type(path: Path) -> str:
    return _CONTENT_TYPES.get(path.suffix.lower(), "application/octet-stream")


class _Handler(BaseHTTPRequestHandler):
    """请求处理器：运行期上下文放在类属性 ``ctx`` 上（由 build_handler 设置）。"""

    ctx: SimContext
    protocol_version = "HTTP/1.1"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002 - 与基类签名一致
        sys.stderr.write("[gateway-sim] %s\n" % (format % args))

    def _respond(self, status: int, body: bytes, content_type: str, extra: dict[str, str] | None = None) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _read_body(self) -> bytes | None:
        length = self.headers.get("Content-Length")
        if not length:
            return None
        return self.rfile.read(int(length))

    def _dispatch(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = urllib.parse.unquote(parsed.path)
        # 规范化：合并重复斜杠（nginx 会做）；保留前导斜杠
        while "//" in path:
            path = path.replace("//", "/")
        loc = match_location(self.ctx.locations, path)
        if loc is None:
            self._respond(404, b'{"detail":"no matching location"}', "application/json; charset=utf-8")
            return
        match = loc.compiled().search(path) if loc.kind == "regex" else None
        directives = {name: args for name, args in loc.directives}
        if "return" in directives:
            args = directives["return"]
            status = int(args[0])
            body = args[1].encode("utf-8") if len(args) > 1 else b""
            self._respond(status, body, directives.get("default_type", ["text/plain"])[0])
            return
        if "proxy_pass" in directives:
            self._proxy(loc, path, parsed.query)
            return
        file_path = resolve_static(loc, path, self.ctx, match)
        if file_path is None:
            self._respond(404, b'{"detail":"not found"}', "application/json; charset=utf-8")
            return
        extra: dict[str, str] = {}
        for name, args in loc.directives:
            if name == "add_header" and len(args) >= 2:
                extra[args[0]] = args[1]
        self._respond(200, file_path.read_bytes(), _guess_content_type(file_path), extra)

    def _proxy(self, loc: Location, path: str, query: str) -> None:
        base, forwarded = forward_target(loc, path, self.ctx)
        target = urllib.parse.urlsplit(base + forwarded)
        body = self._read_body()
        headers: dict[str, str] = {}
        for key, value in self.headers.items():
            if key.lower() not in _HOP_BY_HOP_HEADERS:
                headers[key] = value
        if body is not None:
            headers["Content-Length"] = str(len(body))
        conn = http.client.HTTPConnection(target.hostname, target.port or 80, timeout=30)
        try:
            conn.request(self.command, target.path + (("?" + query) if query else ""), body=body, headers=headers)
            response = conn.getresponse()
            data = response.read()
            out: dict[str, str] = {}
            for key, value in response.getheaders():
                if key.lower() not in _HOP_BY_HOP_RESPONSE_HEADERS and key.lower() != "content-length":
                    out[key] = value
            for name, args in loc.directives:
                if name == "add_header" and len(args) >= 2:
                    out[args[0]] = args[1]
            self.send_response(response.status)
            content_type = out.pop("Content-Type", None)
            self.send_header("Content-Type", content_type or "application/octet-stream")
            self.send_header("Content-Length", str(len(data)))
            for key, value in out.items():
                self.send_header(key, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
        except OSError:
            self._respond(502, b'{"detail":"upstream unreachable"}', "application/json; charset=utf-8")
        finally:
            conn.close()

    do_GET = _dispatch
    do_HEAD = _dispatch
    do_POST = _dispatch
    do_PUT = _dispatch
    do_PATCH = _dispatch
    do_DELETE = _dispatch
    do_OPTIONS = _dispatch


def build_handler(ctx: SimContext) -> type[_Handler]:
    """生成绑定了运行期上下文的处理器类。"""
    return type("_GatewaySimHandler", (_Handler,), {"ctx": ctx})


def build_server(ctx: SimContext, port: int) -> ThreadingHTTPServer:
    """在 127.0.0.1 的指定端口上创建模拟网关（不调用 serve_forever）。"""
    handler = build_handler(ctx)
    return ThreadingHTTPServer((BIND_HOST, port), handler)


def load_context(conf_path: Path, *, backend: str, ext: str, apps_dist: Path, static_root: Path) -> SimContext:
    """读取路由规则文件并构造运行期上下文。"""
    conf_text = conf_path.read_text(encoding="utf-8")
    return SimContext(
        backend=backend,
        ext=ext,
        apps_dist=apps_dist,
        static_root=static_root,
        locations=parse_locations(conf_text),
        upstreams=parse_upstreams(conf_text),
    )


def main(argv: list[str] | None = None) -> int:
    """命令行入口：解析参数、加载配置、启动服务。返回进程退出码（正常停止为 0）。"""
    parser = argparse.ArgumentParser(prog="gateway_sim.py", description="本机网关模拟器（按 jty-ai.conf 的 location 规则）")
    parser.add_argument("--port", type=int, default=8443, help="监听端口（默认 8443）")
    parser.add_argument("--backend", default="", help="模拟基座后端地址（upstream bisheng_backend）")
    parser.add_argument("--ext", default="", help="扩展服务地址（upstream jty_extensions）")
    parser.add_argument("--apps-dist", default="", help="三个自研前端构建产物的根目录")
    parser.add_argument("--static-root", default="", help="基座双前端构建产物的根目录")
    parser.add_argument("--conf", default=str(DEFAULT_CONF), help="路由规则文件路径")
    args = parser.parse_args(argv)
    conf_path = Path(args.conf)
    if not conf_path.is_file():
        print(f"路由规则文件不存在：{conf_path}", file=sys.stderr)
        return 2
    try:
        ctx = load_context(
            conf_path,
            backend=args.backend,
            ext=args.ext,
            apps_dist=Path(args.apps_dist) if args.apps_dist else Path("."),
            static_root=Path(args.static_root) if args.static_root else Path("."),
        )
    except ValueError as exc:
        print(f"路由规则无法解析：{exc}", file=sys.stderr)
        return 2
    unknown = ctx.unknown_upstreams()
    if unknown:
        print(
            "配置中含有模拟器无法提供地址的上游："
            + "、".join(unknown)
            + "。模拟器只支持 upstream bisheng_backend 与 jty_extensions"
            + "（分别对应 --backend 与 --ext）。",
            file=sys.stderr,
        )
        return 2
    try:
        server = build_server(ctx, args.port)
    except OSError as exc:
        print(f"无法在 {BIND_HOST}:{args.port} 启动：{exc}", file=sys.stderr)
        return 1
    print(f"[gateway-sim] 已启动：http://{BIND_HOST}:{server.server_address[1]}/（只绑定回环地址）", flush=True)
    print(f"[gateway-sim] 路由规则来源：{conf_path}", flush=True)
    print(f"[gateway-sim] 已注册 location {len(ctx.locations)} 条", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
