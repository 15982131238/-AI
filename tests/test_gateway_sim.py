#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_gateway_sim.py —— 网关模拟器的用例（批次 20261210-2100-deploy-smoke · 分支 A · 契约 K4）

目的：
    验证 ``scripts/gateway_sim.py`` 按 ``deploy/nginx/jty-ai.conf`` 的 location 规则工作：
    * 403 拦截：响应体与配置文件里的响应体**逐字一致**（红线 3）；
    * 两个前缀（/api/v1/ 与 /workspace/api/v1/）下的执行类路径都被拦截（裁决 J8）；
    * 反向代理：/api/ 透传、/workspace/api/ 剥前缀、/ext-api/ 剥前缀；
    * 静态托管：工作台 / 管理后台 / 三个自研应用，SPA 回退，构建产物缺失返回 404；
    * 安全：只绑定 127.0.0.1；路径穿越不得越出所属目录；
    * 配置驱动：路由表来自配置文件，模拟器不手抄规则。

纪律：
    * 模拟器以唯一模块名加载，加载后先登记 ``sys.modules`` 再执行模块体（含 dataclass）；
    * 每个用例自己启动模拟器与模拟上游，teardown 只关闭自己启动的服务、只删除自己建的临时目录；
    * 静态文件夹具为 ``tests/fixtures/synthetic_gateway/`` 下的合成数据（红线 7）。
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SIMULATOR = REPO_ROOT / "scripts" / "gateway_sim.py"
MAIN_CONF = REPO_ROOT / "deploy" / "nginx" / "jty-ai.conf"

_SIM_MODULE_NAME = "jty_scripts_gateway_sim_under_test"

#: 红线 3 规定的 403 响应体（宪法第 2 节原文；用于核对配置与模拟器行为）
EXPECTED_403_BODY = (
    '{"status_code":40301,'
    '"status_message":"企业技能执行仅限桌面端本地沙箱调用，Web 端已禁用"}'
)


def _load_simulator():
    """以唯一模块名加载模拟器（同一进程内只加载一次）。"""
    if _SIM_MODULE_NAME in sys.modules:
        return sys.modules[_SIM_MODULE_NAME]
    spec = importlib.util.spec_from_file_location(_SIM_MODULE_NAME, SIMULATOR)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_SIM_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


class _RecordingUpstream(BaseHTTPRequestHandler):
    """模拟上游：把收到的请求记到自己所属服务器的 ``seen`` 列表，并回报端口与路径。"""

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def _handle(self) -> None:
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        self.server.seen.append((self.command, self.path))  # type: ignore[attr-defined]
        payload = json.dumps(
            {
                "port": self.server.server_address[1],
                "method": self.command,
                "path": self.path,
                "body": body.decode("utf-8", errors="replace"),
                "echo": self.headers.get("X-Synthetic-Echo"),
            }
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_DELETE = _handle


class _UpstreamServer(ThreadingHTTPServer):
    """带请求记录的模拟上游服务器（每个实例一份独立的 ``seen``）。"""

    def __init__(self, address, handler) -> None:
        super().__init__(address, handler)
        self.seen: list[tuple[str, str]] = []


#: 合成静态文件的内容：相对路径 → 文件内容。运行时写入每个用例自己的临时目录。
#: 不放在 tests/fixtures 下：其中的目录名 build/ 会被 .gitignore 排除，入库后其它机器上会缺失。
#: 三个自研应用为直出布局（裁决 J29：<apps-dist>/<app>/ 下直接是 index.html，无 dist 层）。
#: ops-dashboard 故意不提供（用于验证「构建产物缺失时返回 404」）。
SYNTHETIC_STATIC_FILES: dict[str, str] = {
    "static/client/build/index.html": "<!doctype html><title>synthetic-client</title><body>client-shell</body>\n",
    "static/client/build/assets/app.js": "// synthetic client asset\n",
    "static/platform/build/index.html": "<!doctype html><title>synthetic-platform</title><body>platform-shell</body>\n",
    "apps/smart-query/index.html": "<!doctype html><title>synthetic-smart-query</title><body>smart-query-shell</body>\n",
    "apps/smart-query/assets/app.js": "// synthetic smart-query asset\n",
    "apps/member-admin/index.html": "<!doctype html><title>synthetic-member-admin</title><body>member-admin-shell</body>\n",
}


def _write_synthetic_static(root: Path) -> None:
    """把合成静态文件写到 root 下（root 由调用方创建并在用例结束后删除）。"""
    for relative, text in SYNTHETIC_STATIC_FILES.items():
        target = root / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode("utf-8"))


class _Gateway:
    """一个用例专用的模拟环境：基座后端、扩展服务各一个模拟上游 + 一个模拟网关。

    静态文件在各用例自己的临时目录里生成，不读取仓库里的文件夹具。
    """

    def __init__(self, sim, static_root: Path) -> None:
        self.sim = sim
        self.static_root = static_root
        _write_synthetic_static(static_root)
        self.backend = self._start(_RecordingUpstream)
        self.ext = self._start(_RecordingUpstream)
        conf_text = MAIN_CONF.read_text(encoding="utf-8")
        self.context = sim.SimContext(
            backend=self.url(self.backend),
            ext=self.url(self.ext),
            apps_dist=static_root / "apps",
            static_root=static_root / "static",
            locations=sim.parse_locations(conf_text),
            upstreams=sim.parse_upstreams(conf_text),
        )
        self.gateway = self._start(sim.build_handler(self.context))

    @staticmethod
    def _start(handler: type[BaseHTTPRequestHandler]) -> _UpstreamServer:
        server = _UpstreamServer(("127.0.0.1", 0), handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        return server

    @staticmethod
    def url(server: ThreadingHTTPServer) -> str:
        return f"http://127.0.0.1:{server.server_address[1]}"

    def request(self, method: str, path: str, body: bytes | None = None, headers: dict[str, str] | None = None):
        """经模拟网关发一次请求，返回 (状态码, 响应头字典, 响应体字节)。"""
        req = urllib.request.Request(self.url(self.gateway) + path, data=body, method=method, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as response:
                return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()

    def close(self) -> None:
        for server in (self.gateway, self.ext, self.backend):
            server.shutdown()
            server.server_close()


@pytest.fixture()
def gateway(tmp_path: Path):
    """每个用例一套独立环境；静态文件写在 pytest 管理的 tmp_path 下，用例结束后由 pytest 回收。"""
    sim = _load_simulator()
    env = _Gateway(sim, tmp_path / "synthetic-static")
    try:
        yield env
    finally:
        env.close()


# ---------------------------------------------------------------------------
# 配置驱动：路由表来自配置文件
# ---------------------------------------------------------------------------
class TestConfigDriven:
    def test_routes_come_from_conf(self) -> None:
        """模拟器注册的路由 = 配置文件里的 location（逐字、按顺序）。"""
        sim = _load_simulator()
        conf_text = MAIN_CONF.read_text(encoding="utf-8")
        raw_lines = [
            line.strip()[len("location ") :].rstrip("{").strip()
            for line in conf_text.splitlines()
            if line.strip().startswith("location ")
        ]
        registered = [route["location"] for route in sim.registered_routes(sim.parse_locations(conf_text))]
        assert registered == raw_lines

    def test_block_regex_and_body_are_read_from_conf(self) -> None:
        """拦截正则与 403 响应体取自配置，不是模拟器里的常量。"""
        sim = _load_simulator()
        locations = sim.parse_locations(MAIN_CONF.read_text(encoding="utf-8"))
        block = next(loc for loc in locations if loc.kind == "regex" and "api/v1/" in loc.pattern)
        assert block.pattern == "^/(workspace/)?api/v1/(linsight/tasks|linsight/skills|mcp/stdio|validate/code)"
        assert block.get("return") == ["403", EXPECTED_403_BODY]
        source = SIMULATOR.read_text(encoding="utf-8")
        assert EXPECTED_403_BODY not in source, "模拟器不得手抄 403 响应体"
        assert "linsight/tasks" not in source, "模拟器不得手抄拦截路径"

    def test_unsupported_location_modifier_is_rejected(self) -> None:
        """未实现的 location 修饰符直接报错，不静默误判。"""
        sim = _load_simulator()
        with pytest.raises(ValueError):
            sim.parse_locations("server {\n    location = /x {\n        return 200 'x';\n    }\n}\n")

    def test_locations_in_comments_are_ignored(self) -> None:
        sim = _load_simulator()
        conf = "server {\n    # location /in-comment/ { return 418; }\n    location /real/ {\n        return 200 'ok';\n    }\n}\n"
        assert [loc.prefix for loc in sim.parse_locations(conf)] == ["/real/"]


# ---------------------------------------------------------------------------
# 红线 3：403 拦截
# ---------------------------------------------------------------------------
class TestBlocking:
    @pytest.mark.parametrize(
        "path",
        [
            "/api/v1/linsight/tasks",
            "/api/v1/linsight/skills",
            "/api/v1/mcp/stdio",
            "/api/v1/validate/code",
            "/api/v1/linsight/tasks/abc/def",
        ],
    )
    def test_exec_paths_under_api_are_blocked(self, gateway: _Gateway, path: str) -> None:
        status, headers, body = gateway.request("GET", path)
        assert status == 403
        assert body.decode("utf-8") == EXPECTED_403_BODY
        assert headers["content-type"].startswith("application/json")

    @pytest.mark.parametrize(
        "path",
        [
            "/workspace/api/v1/linsight/tasks",
            "/workspace/api/v1/linsight/skills",
            "/workspace/api/v1/mcp/stdio",
            "/workspace/api/v1/validate/code",
        ],
    )
    def test_exec_paths_under_workspace_prefix_are_blocked(self, gateway: _Gateway, path: str) -> None:
        """裁决 J8：经工作台前缀访问执行类接口同样被拦截，响应体逐字一致。"""
        status, _headers, body = gateway.request("GET", path)
        assert status == 403
        assert body.decode("utf-8") == EXPECTED_403_BODY

    def test_blocked_requests_never_reach_upstream(self, gateway: _Gateway) -> None:
        """被拦截的请求由网关直接回 403，两个模拟上游都不应收到任何请求。"""
        gateway.request("GET", "/api/v1/linsight/tasks")
        gateway.request("POST", "/workspace/api/v1/validate/code", body=b"{}")
        assert gateway.backend.seen == []
        assert gateway.ext.seen == []
        # 对照：一个不被拦截的请求确实会到达上游（证明上面的空列表不是因为上游根本收不到请求）
        gateway.request("GET", "/api/v1/synthetic-probe")
        assert gateway.backend.seen == [("GET", "/api/v1/synthetic-probe")]

    def test_block_is_case_insensitive(self, gateway: _Gateway) -> None:
        status, _headers, body = gateway.request("GET", "/Workspace/API/V1/LINSIGHT/TASKS")
        assert status == 403
        assert body.decode("utf-8") == EXPECTED_403_BODY

    def test_post_to_exec_path_is_blocked(self, gateway: _Gateway) -> None:
        status, _headers, body = gateway.request("POST", "/api/v1/linsight/tasks", body=b'{"x":1}')
        assert status == 403
        assert body.decode("utf-8") == EXPECTED_403_BODY


# ---------------------------------------------------------------------------
# 反向代理
# ---------------------------------------------------------------------------
class TestProxy:
    def test_api_is_passed_through_to_backend(self, gateway: _Gateway) -> None:
        status, _headers, body = gateway.request("GET", "/api/v1/users?page=2")
        assert status == 200
        assert json.loads(body) == {
            "port": gateway.backend.server_address[1],
            "method": "GET",
            "path": "/api/v1/users?page=2",
            "body": "",
            "echo": None,
        }

    def test_workspace_api_has_prefix_stripped(self, gateway: _Gateway) -> None:
        status, _headers, body = gateway.request("GET", "/workspace/api/v1/users")
        assert status == 200
        assert json.loads(body)["path"] == "/api/v1/users"
        assert json.loads(body)["port"] == gateway.backend.server_address[1]

    def test_ext_api_has_prefix_stripped_and_goes_to_ext(self, gateway: _Gateway) -> None:
        payload = b'{"sql":"select 1"}'
        status, _headers, body = gateway.request(
            "POST", "/ext-api/v1/smart-query/validate", body=payload, headers={"Content-Type": "application/json"}
        )
        assert status == 200
        data = json.loads(body)
        assert data["path"] == "/v1/smart-query/validate"
        assert data["port"] == gateway.ext.server_address[1]
        assert data["body"] == payload.decode("utf-8")
        assert data["method"] == "POST"

    def test_request_headers_are_forwarded(self, gateway: _Gateway) -> None:
        _status, _headers, body = gateway.request("GET", "/api/v1/x", headers={"X-Synthetic-Echo": "echo-me"})
        assert json.loads(body)["echo"] == "echo-me"

    def test_upstream_down_returns_502(self, tmp_path: Path) -> None:
        sim = _load_simulator()
        env = _Gateway(sim, tmp_path / "synthetic-static")
        try:
            env.backend.shutdown()
            env.backend.server_close()
            status, _headers, body = env.request("GET", "/api/v1/anything")
            assert status == 502
            assert b"upstream unreachable" in body
        finally:
            # backend 已关闭，这里只需关闭其余两个
            for server in (env.gateway, env.ext):
                server.shutdown()
                server.server_close()


# ---------------------------------------------------------------------------
# 静态托管
# ---------------------------------------------------------------------------
class TestStatic:
    @pytest.mark.parametrize(
        ("path", "marker"),
        [
            ("/", "client-shell"),
            ("/workspace/", "client-shell"),
            ("/workspace/some/deep/route", "client-shell"),
            ("/platform", "platform-shell"),
            ("/platform/settings/users", "platform-shell"),
            ("/apps/smart-query/", "smart-query-shell"),
            ("/apps/member-admin/", "member-admin-shell"),
        ],
    )
    def test_pages_are_served(self, gateway: _Gateway, path: str, marker: str) -> None:
        status, headers, body = gateway.request("GET", path)
        assert status == 200
        assert marker in body.decode("utf-8")
        assert headers["content-type"].startswith("text/html")

    def test_assets_are_served_with_js_content_type(self, gateway: _Gateway) -> None:
        status, headers, body = gateway.request("GET", "/apps/smart-query/assets/app.js")
        assert status == 200
        assert headers["content-type"].startswith("application/javascript")
        assert b"smart-query" in body

    def test_workspace_assets_are_served(self, gateway: _Gateway) -> None:
        status, _headers, body = gateway.request("GET", "/workspace/assets/app.js")
        assert status == 200
        assert b"client" in body

    def test_missing_app_build_returns_404(self, gateway: _Gateway) -> None:
        """ops-dashboard 的构建产物在夹具里故意不存在：页面返回 404，而不是落到别的应用。"""
        status, _headers, _body = gateway.request("GET", "/apps/ops-dashboard/")
        assert status == 404

    @pytest.mark.parametrize(
        "path",
        [
            "/apps/smart-query/../../client/build/index.html",
            "/apps/smart-query/..%2f..%2fclient%2fbuild%2findex.html",
            "/apps/smart-query/%2e%2e/%2e%2e/platform/build/index.html",
        ],
    )
    def test_path_traversal_stays_inside_app_dir(self, gateway: _Gateway, path: str) -> None:
        status, _headers, body = gateway.request("GET", path)
        assert status in (200, 404)
        text = body.decode("utf-8", errors="replace")
        assert "client-shell" not in text
        assert "platform-shell" not in text

    def test_unknown_path_falls_back_to_client_spa(self, gateway: _Gateway) -> None:
        """没有更具体 location 匹配的路径落到 location /（工作台 SPA）。"""
        status, _headers, body = gateway.request("GET", "/apps/kb-drawer/")
        assert status == 200
        assert "client-shell" in body.decode("utf-8")


# ---------------------------------------------------------------------------
# 直出布局防再发（裁决 J29 · attempt-2 定向返修）
# ---------------------------------------------------------------------------
class TestAppsDistDirectLayout:
    """三个自研应用的产物布局钉死为直出：<apps-dist>/<app>/index.html，无 dist 层。

    J29 裁决背景：attempt-1 的 conf alias 与 map_static 按 <app>/dist/ 旧两段布局实现，
    与 B 分支 vite outDir 直出、D 分支 deploy/README.md §3 互斥（B 布局经实测全 404）。
    本类钉住直出映射，防止 dist 两段形态被再次引入。
    """

    def _context(self, tmp_path: Path):
        sim = _load_simulator()
        return sim, sim.SimContext(
            backend="http://127.0.0.1:1",
            ext="http://127.0.0.1:2",
            apps_dist=tmp_path / "apps-dist",
            static_root=tmp_path / "static",
        )

    def test_map_static_maps_app_root_directly(self, tmp_path: Path) -> None:
        """容器内 <jty-apps>/<app>/ 一步映射到宿主 <apps-dist>/<app>/，不拼接 dist 段。"""
        _sim, ctx = self._context(tmp_path)
        host_dir, prefix = ctx.map_static("/usr/share/nginx/jty-apps/smart-query/")
        assert prefix == "/usr/share/nginx/jty-apps/"
        assert host_dir == tmp_path / "apps-dist" / "smart-query"

    def test_map_static_rejects_dist_two_segment_form(self, tmp_path: Path) -> None:
        """旧 dist 两段形态（<app>/dist/）不再被映射（fail-closed）：dist 层不是任何环节的依赖。"""
        _sim, ctx = self._context(tmp_path)
        assert ctx.map_static("/usr/share/nginx/jty-apps/smart-query/dist/") is None

    def test_direct_layout_serves_pages_and_assets_without_dist_dirs(self, gateway: _Gateway) -> None:
        """夹具树为纯直出布局（无任何 dist/ 目录）时，页面与资产请求必须 200。"""
        # 前提自证：夹具树不含任何 dist 层路径
        dist_paths = [rel for rel in SYNTHETIC_STATIC_FILES if "dist" in Path(rel).parts]
        assert dist_paths == [], f"夹具必须为纯直出布局，实得 dist 路径：{dist_paths}"
        for path, marker in (
            ("/apps/smart-query/", "smart-query-shell"),
            ("/apps/member-admin/", "member-admin-shell"),
        ):
            status, headers, body = gateway.request("GET", path)
            assert status == 200
            assert marker in body.decode("utf-8")
            assert headers["content-type"].startswith("text/html")
        status, headers, body = gateway.request("GET", "/apps/smart-query/assets/app.js")
        assert status == 200
        assert headers["content-type"].startswith("application/javascript")
        assert b"smart-query" in body

    def test_dist_layer_url_is_not_a_dependency(self, gateway: _Gateway) -> None:
        """dist 层 URL 只是普通路径：按 nginx try_files 语义回退 SPA 入口，绝非 dist 专用映射。

        夹具树中没有 dist/ 目录仍能正常工作（上一用例）——证明 dist 层不是依赖；
        本用例再证 dist 形态 URL 不会经由某种 dist 拼接被特殊满足。
        """
        status, headers, body = gateway.request("GET", "/apps/smart-query/dist/index.html")
        assert status == 200  # 200 来自 try_files 回退到 /apps/smart-query/index.html（nginx 同语义）
        assert "smart-query-shell" in body.decode("utf-8")
        assert headers["content-type"].startswith("text/html")


# ---------------------------------------------------------------------------
# 安全：只绑定回环地址
# ---------------------------------------------------------------------------
class TestLoopbackOnly:
    def test_bind_host_is_loopback_constant(self) -> None:
        assert _load_simulator().BIND_HOST == "127.0.0.1"

    def test_started_gateway_listens_on_loopback(self, gateway: _Gateway) -> None:
        assert gateway.gateway.server_address[0] == "127.0.0.1"

    def test_cli_has_no_bind_address_argument(self) -> None:
        """命令行不提供任何可改绑定地址的参数。"""
        source = SIMULATOR.read_text(encoding="utf-8")
        for forbidden in ("--host", "--bind", "--address"):
            assert forbidden not in source, f"模拟器不应提供改绑定地址的参数：{forbidden}"

    def test_cli_accepts_the_fixed_argument_names(self, tmp_path: Path) -> None:
        """契约 K4：五个参数名固定（其它分支依赖），必须全部被命令行识别。

        做法：把五个参数全部传入，并让 --conf 指向一个不存在的文件。若参数名不被识别，
        argparse 会抛 SystemExit(2)；全部被识别时 main 会走到「配置文件不存在」并**返回** 2。
        """
        sim = _load_simulator()
        missing = tmp_path / "synthetic-missing.conf"
        code = sim.main(
            [
                "--port", "8443",
                "--backend", "http://127.0.0.1:1",
                "--ext", "http://127.0.0.1:2",
                "--apps-dist", str(tmp_path),
                "--static-root", str(tmp_path),
                "--conf", str(missing),
            ]
        )
        assert code == 2

    def test_cli_declares_default_port_8443(self) -> None:
        """契约 K4：--port 默认 8443。

        这是静态核对（读 argparse 的声明），证据强度有限：它只说明声明如此，不说明运行期取值如此。
        不用「占住端口再启动」的方式验证——那样在默认端口空闲时 serve_forever 不会返回，用例会挂起。
        """
        source = SIMULATOR.read_text(encoding="utf-8")
        match = re.search(r'add_argument\("--port",\s*type=int,\s*default=(\d+)', source)
        assert match is not None, "找不到 --port 参数声明"
        assert match.group(1) == "8443"

    def test_unknown_upstream_is_rejected_at_startup(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        """配置里出现模拟器无法提供地址的上游时，启动即以退出码 2 拒绝，不启动服务。"""
        sim = _load_simulator()
        conf = tmp_path / "synthetic_unknown_upstream.conf"
        conf.write_text(
            "upstream synthetic_other {\n    server synthetic-other:7000;\n}\n"
            "server {\n    location /x/ {\n        proxy_pass http://synthetic_other;\n    }\n}\n",
            encoding="utf-8",
        )
        monkeypatch.setattr(sim, "DEFAULT_CONF", conf)
        monkeypatch.setattr(sim, "build_server", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("不应启动服务")))
        assert sim.main(["--conf", str(conf)]) == 2
