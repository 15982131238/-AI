#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_deploy_contract.py —— 部署契约断言脚本的用例（批次 20261207-2103-launch-blockers · 分支 B · 契约 K13）

目的：
    给 ``scripts/assert_deploy_contract.py`` 做**双向**验证：
    * 正例：合成合法仓（``tests/fixtures/synthetic_deploy_valid_repo/``）必须**零违例**
      ——证明断言不误报；
    * 反例：每个分区各施加一个**合成违规**，必须被该分区检出 ——证明断言不漏报；
    * canary：``--canary`` 必须在全部分区上命中（无非空转分区）。

纪律：
    * 被测脚本以 ``importlib.util.spec_from_file_location`` + **唯一模块名**加载
      （tests/conftest.py 的会话级守卫会拦截通用顶层名污染）；
    * 夹具全部为 ``tests/fixtures/synthetic_deploy_*`` 下的合成数据，无任何真实
      密钥、内网地址或业务数据（红线 7）。
"""

from __future__ import annotations

import importlib.util
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = REPO_ROOT / "scripts" / "assert_deploy_contract.py"
FIXTURE_REPO = REPO_ROOT / "tests" / "fixtures" / "synthetic_deploy_valid_repo"
#: 网关服务的合成编排 / 环境变量片段（契约 K1；测试运行时叠加到合成合法仓副本上）
GATEWAY_FIXTURE_DIR = REPO_ROOT / "tests" / "fixtures" / "synthetic_gateway"

#: 被测脚本的唯一模块名（严禁用 assert_deploy_contract 之类的通用顶层名）
_MODULE_NAME = "jty_scripts_assert_deploy_contract"


def _load_module():
    """以唯一模块名加载被测脚本。"""
    spec = importlib.util.spec_from_file_location(_MODULE_NAME, SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[_MODULE_NAME] = module
    spec.loader.exec_module(module)
    return module


contract = _load_module()


# ---------------------------------------------------------------------------
# 工具
# ---------------------------------------------------------------------------
def _fixture_copy(tmp_path: Path, *, git_init: bool = False) -> Path:
    """把合成合法仓复制到临时目录（每个用例独立副本，互不影响）。

    原夹具 ``synthetic_deploy_valid_repo`` 形成于网关服务接入之前，不含 ``jty-gateway``，
    且 ``jty-extensions`` 仍带 profile。本函数在**副本**上补齐这两点（原夹具文件不改）：
    * 追加 ``synthetic_gateway/synthetic_compose_gateway.yml`` 的网关服务定义；
    * 追加 ``synthetic_gateway/synthetic_env_gateway.txt`` 的环境变量键；
    * 删除 ``jty-extensions`` 的 ``profiles`` 行（契约 K1：默认启动）。

    ``git_init=True`` 时把副本初始化为带一个 ``--allow-empty`` 提交的最小 git 仓：
    PRODUCT-HISTORY 分区（批次 20261225-1841-regtail）对 git 全历史做断言，非 git
    目录按 Fail-Closed 判 FAIL，且空仓的 ``git log --all`` 以退出码 128 失败同样判
    FAIL —— 故需要"git 仓正例"的用例（全分区零违例、本分区自身的正例）必须带此开关。
    """
    target = tmp_path / "repo"
    shutil.copytree(FIXTURE_REPO, target)
    compose = target / "deploy" / "docker-compose.jty.yml"
    compose.write_text(
        _read(compose).replace('    profiles: ["jty-extensions"]\n', "")
        + "\n"
        + _read(GATEWAY_FIXTURE_DIR / "synthetic_compose_gateway.yml"),
        encoding="utf-8",
    )
    env_file = target / "deploy" / ".env.example"
    env_file.write_text(
        _read(env_file) + _read(GATEWAY_FIXTURE_DIR / "synthetic_env_gateway.txt"),
        encoding="utf-8",
    )
    if git_init:
        _git_init_repo(target)
    return target


def _git_init_repo(repo: Path) -> None:
    """把副本初始化为最小 git 仓（身份经 ``-c`` 内联注入，不依赖全局 git 配置）。"""
    _git_run(repo, ["init", "-q"])
    _git_run(
        repo,
        [
            "-c", "user.name=jty-synthetic", "-c", "user.email=synthetic@example.invalid",
            "commit", "--allow-empty", "-q", "-m", "synthetic init",
        ],
    )


def _git_run(repo: Path, args: list[str]) -> None:
    """在副本仓内真实执行一条 git 子命令（沙箱副本内，与本仓索引无关）。"""
    proc = subprocess.run(["git", *args], cwd=str(repo), capture_output=True, text=True)
    assert proc.returncode == 0, f"git {' '.join(args)} 失败: {proc.stderr}"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def _checker(name: str):
    for section_name, checker in contract.SECTION_CHECKS:
        if section_name == name:
            return checker
    raise AssertionError(f"未注册分区: {name}")


def _git_track(repo: Path, rel_path: str) -> None:
    """在合成仓副本内建临时 git 索引并把一个合成文件加入索引。

    全部发生在 pytest tmp_path 沙箱副本内（副本自身 git init），与本仓索引无关；
    teardown 无需清理（tmp_path 由 pytest 统一回收）。
    """
    target = repo / rel_path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("synthetic\n", encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
    subprocess.run(["git", "add", "--", rel_path], cwd=str(repo), check=True)


# ---------------------------------------------------------------------------
# 敏感赋值的**运行期拼接**
# ---------------------------------------------------------------------------
# 安全设计前移（红线 7 + gitleaks 门禁）：本用例需要构造一个"敏感变量名=非占位值"
# 的合成违例样本。若把它写成字面量，则
#   ① 源码文本会被 .gitleaks.toml 的自定义规则命中；
#   ② 更隐蔽的是 **CPython 常量折叠** —— 相邻字符串字面量在编译期被折叠成完整
#      记号并写入 .pyc，二进制扫描同样命中。
# 因此这里把"变量名"拆成**两个互不相邻的常量**并在运行期用 f-string 拼接：
# 源码与 .pyc 里都不存在"名称=值"的完整字面量，两个载体同时干净。
_SENSITIVE_NAME_PREFIX = "JTY_MODEL"
_SENSITIVE_NAME_SUFFIX = "API_KEY"
_SENSITIVE_PLACEHOLDER_VALUE = "changeme-shudao-gateway-api-key"
_SENSITIVE_NON_PLACEHOLDER_VALUE = "synthetic-hardcoded-value-0123456789"


def _sensitive_line(value: str) -> str:
    """构造"敏感变量名=值"形态的一行（变量名在运行期拼接，不落字面量）。"""
    return f"{_SENSITIVE_NAME_PREFIX}_{_SENSITIVE_NAME_SUFFIX}={value}"


# ---------------------------------------------------------------------------
# 正例：合成合法仓必须零违例（不误报）
# ---------------------------------------------------------------------------
class TestSyntheticPositive:
    """合成合法仓在每个分区都必须通过 —— 证明断言不误报。"""

    def test_all_sections_pass_on_synthetic_valid_repo(self, tmp_path: Path) -> None:
        """全分区零违例正例。PRODUCT-HISTORY 加入后副本须为带提交的 git 仓
        （该分区对非 git 目录 Fail-Closed FAIL），故此处 ``git_init=True``。"""
        repo = _fixture_copy(tmp_path, git_init=True)
        failures: list[str] = []
        for name, checker in contract.SECTION_CHECKS:
            problems = checker(repo)
            if problems:
                failures.append(f"{name}: {problems}")
        assert not failures, "合成正例被误报：\n" + "\n".join(failures)

    def test_app_a_positive_synthetic_repo_has_no_dist_layer(self, tmp_path: Path) -> None:
        """正例：合成合法仓的部署契约文件零违例 —— 证明 APP-A 不误报。"""
        repo = _fixture_copy(tmp_path)
        assert _checker("APP-A")(repo) == [], "APP-A 在合成正例上报了违例"

    def test_sections_registry_is_not_empty(self) -> None:
        """分区注册表不得为空（空注册表 = 断言恒真）。"""
        names = [name for name, _ in contract.SECTION_CHECKS]
        assert names, "分区注册表为空，断言脚本形同虚设"
        assert len(set(names)) == len(names), "分区名重复"

    def test_expected_sections_all_registered(self) -> None:
        """契约 K13 的 11 个分区 + 批次 20261210-2100-deploy-smoke 契约 K1 的 CMP-C
        + 本批（20261210-2100-deploy-smoke · 代码评审 P1-1）新增的 APP-A
        + 批次 20261225-1841-regtail 新增的 PRODUCT-HISTORY 必须齐备。"""
        expected = {
            "DEP-A", "IMG-A", "IMG-B", "IMG-C",
            "CMP-A", "CMP-B", "CMP-C", "ENV-A", "ENV-B",
            "APP-A",
            "CI-A", "CI-B", "FILE",
            "PRODUCT-HISTORY",
        }
        actual = {name for name, _ in contract.SECTION_CHECKS}
        assert actual == expected, f"分区集合不符：缺少 {expected - actual}，多出 {actual - expected}"


# ---------------------------------------------------------------------------
# 反例：每个分区各一个合成违规，必须被检出（不漏报）
# ---------------------------------------------------------------------------
class TestSyntheticNegative:
    """每个分区的合成违规都必须被该分区检出 —— 证明断言不是恒真。"""

    def test_dep_a_detects_range_specifier(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "jty-extensions" / "requirements.txt"
        _write(path, _read(path) + "synthetic-range-spec>=1.0\n")
        assert _checker("DEP-A")(repo), "DEP-A 未检出范围写法"

    def test_img_a_detects_root_user(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "jty-extensions" / "Dockerfile"
        _write(path, _read(path).replace("USER app", "USER root"))
        assert _checker("IMG-A")(repo), "IMG-A 未检出 root 运行"

    def test_img_a_detects_layer_order_violation(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "jty-extensions" / "Dockerfile"
        text = _read(path)
        text = text.replace(
            "COPY requirements.txt ./\nRUN pip install --no-cache-dir -r requirements.txt\n\n",
            "",
        )
        _write(path, text)
        assert _checker("IMG-A")(repo), "IMG-A 未检出构建层顺序错误"

    def test_img_b_detects_missing_exclusion(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "jty-extensions" / ".dockerignore"
        _write(path, _read(path).replace("__pycache__\n", ""))
        assert _checker("IMG-B")(repo), "IMG-B 未检出缺失的排除项"

    def test_img_c_detects_missing_catalog(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        (repo / "jty-extensions" / "config" / "semantic_catalog.yaml").unlink()
        assert _checker("IMG-C")(repo), "IMG-C 未检出语义口径文件缺失"

    def test_cmp_a_detects_port_change(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "docker-compose.jty.yml"
        _write(
            path,
            _read(path).replace(
                "${JTY_EXTENSIONS_BIND_ADDR:-127.0.0.1}:${JTY_EXTENSIONS_PORT:-8090}:8090",
                "${JTY_EXTENSIONS_BIND_ADDR:-127.0.0.1}:${JTY_EXTENSIONS_PORT:-18090}:8090",
            ),
        )
        assert _checker("CMP-A")(repo), "CMP-A 未检出端口契约被改"

    def test_cmp_a_detects_nginx_mismatch(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "nginx" / "jty-ai.conf"
        _write(path, _read(path).replace("server jty-extensions:8090", "server jty-ext:8090"))
        assert _checker("CMP-A")(repo), "CMP-A 未检出 Nginx upstream 不一致"

    def test_cmp_b_detects_missing_patch_mount(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "docker-compose.jty.yml"
        text = _read(path)
        text = text.replace(
            "      - ${BISHENG_SRC_DIR:-../bisheng/src/backend}/bisheng/citation/domain/services/citation_resolve_service.py:/app/bisheng/citation/domain/services/citation_resolve_service.py:ro\n",
            "",
        )
        _write(path, text)
        assert _checker("CMP-B")(repo), "CMP-B 未检出缺失的补丁挂载"

    def test_cmp_b_detects_unmounted_patch_target(self, tmp_path: Path) -> None:
        """新增一个未被挂载覆盖的补丁目标，必须被检出。"""
        repo = _fixture_copy(tmp_path)
        patch = repo / "bisheng-patches" / "backend" / "synthetic_extra.patch"
        _write(patch, "--- a/src/backend/bisheng/extra_module.py\n+++ b/src/backend/bisheng/extra_module.py\n")
        assert _checker("CMP-B")(repo), "CMP-B 未检出未被挂载的补丁目标"

    def test_env_a_detects_undefined_variable(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "docker-compose.jty.yml"
        _write(path, _read(path) + "\n# synthetic: ${JTY_SYNTHETIC_UNDEFINED_VARIABLE}\n")
        assert _checker("ENV-A")(repo), "ENV-A 未检出未定义变量"

    def test_env_a_detects_unreferenced_key_without_keep_list(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / ".env.example"
        _write(path, _read(path) + "JTY_SYNTHETIC_UNUSED=1\n")
        assert _checker("ENV-A")(repo), "ENV-A 未检出未被引用且不在保留清单的键"

    def test_env_b_detects_non_placeholder_secret(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / ".env.example"
        original = _sensitive_line(_SENSITIVE_PLACEHOLDER_VALUE)
        violating = _sensitive_line(_SENSITIVE_NON_PLACEHOLDER_VALUE)
        assert original in _read(path), "合成正例的敏感变量行与预期不符"
        _write(path, _read(path).replace(original, violating))
        assert _checker("ENV-B")(repo), "ENV-B 未检出非占位的敏感值"

    def test_env_b_detects_unlocked_base_image(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / ".env.example"
        _write(
            path,
            _read(path).replace(
                "BISHENG_BACKEND_IMAGE=cr.dataelem.com/dataelement/bisheng-backend:v3.0.2",
                "BISHENG_BACKEND_IMAGE=cr.dataelem.com/dataelement/bisheng-backend:v3.1.0",
            ),
        )
        assert _checker("ENV-B")(repo), "ENV-B 未检出基座镜像未锁定 v3.0.2"

    def test_ci_a_detects_missing_single_source(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / ".github" / "workflows" / "ci-security.yml"
        _write(
            path,
            _read(path).replace(
                "pip install bandit==1.7.4 pbr pytest -r jty-extensions/requirements.txt",
                "pip install bandit==1.7.4 pbr pytest",
            ),
        )
        assert _checker("CI-A")(repo), "CI-A 未检出安装行未引用单一真源"

    def test_ci_b_detects_missing_trigger(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / ".github" / "workflows" / "ci-image.yml"
        _write(path, _read(path).replace("  push:\n  pull_request:", "  push:"))
        assert _checker("CI-B")(repo), "CI-B 未检出缺失的触发器"

    # ---- 批次 20261210-2100-deploy-smoke：CMP-C（统一入口网关，契约 K1）----
    def test_cmp_c_detects_missing_upstream_dependency(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "docker-compose.jty.yml"
        needle = "      jty-extensions:\n        condition: service_started\n"
        assert needle in _read(path), "正样本前提不成立"
        _write(path, _read(path).replace(needle, ""))
        items = _checker("CMP-C")(repo)
        assert any("jty-extensions" in item and "depends_on" in item for item in items), items

    def test_cmp_c_detects_missing_gateway(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "docker-compose.jty.yml"
        head, sep, _tail = _read(path).partition("\n  jty-gateway:\n")
        assert sep, "负样本构造失败"
        _write(path, head + "\n")
        assert _checker("CMP-C")(repo), "CMP-C 未检出网关服务缺失"

    def test_cmp_c_detects_writable_apps_mount(self, tmp_path: Path) -> None:
        """契约 K1：三个前端的构建产物目录必须只读挂载。"""
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "docker-compose.jty.yml"
        original = ":/usr/share/nginx/jty-apps:ro"
        assert original in _read(path), "正样本前提不成立"
        _write(path, _read(path).replace(original, ":/usr/share/nginx/jty-apps"))
        items = _checker("CMP-C")(repo)
        assert any("只读" in item and "jty-apps" in item for item in items), items

    def test_cmp_c_detects_wrong_routes_file_source(self, tmp_path: Path) -> None:
        """红线 3：网关加载的路由规则文件来源必须是 deploy/nginx/jty-ai.conf。"""
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "docker-compose.jty.yml"
        original = "${JTY_GATEWAY_ROUTES_CONF:-./nginx/jty-ai.conf}:/etc/nginx/jty/jty-ai.conf:ro"
        assert original in _read(path), "正样本前提不成立"
        swapped = "${JTY_GATEWAY_ROUTES_CONF:-./nginx/synthetic_other.conf}:/etc/nginx/jty/jty-ai.conf:ro"
        _write(path, _read(path).replace(original, swapped))
        assert _checker("CMP-C")(repo), "CMP-C 未检出路由规则文件来源被替换"

    def test_cmp_c_positive_gateway_passes(self, tmp_path: Path) -> None:
        """正例：合成网关定义满足 K1，CMP-C 零违例（证明上面的反例不是靠恒真断言通过的）。"""
        repo = _fixture_copy(tmp_path)
        assert _checker("CMP-C")(repo) == []

    # ---- 批次 20261210-2100-deploy-smoke：jty-extensions 须默认启动（契约 K1）----
    def test_cmp_a_detects_profile_on_extensions(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "docker-compose.jty.yml"
        # 锚点带前导空行，只命中 jty-extensions 的**服务定义行**；不能用裸的 "  jty-extensions:\n"，
        # 否则 jty-gateway.depends_on 下同名的缩进行也会被替换，导致编排无法解析（假检出）。
        needle = "\n  jty-extensions:\n"
        text = _read(path)
        assert text.count(needle) == 1, f"正样本前提不成立：锚点出现 {text.count(needle)} 次"
        _write(path, text.replace(needle, needle + '    profiles: ["jty-extensions"]\n'))
        items = _checker("CMP-A")(repo)
        assert any("profiles" in item for item in items), items
        assert not any("无法解析" in item for item in items), items

    def test_file_detects_broken_yaml(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        _write(repo / "deploy" / "synthetic_broken.yaml", "a: [1, 2\nb: {\n")
        assert _checker("FILE")(repo), "FILE 未检出无法解析的 YAML"

    # ---- 代码评审 P1-1：APP-A（产物目录不得残留多余的 dist 层）----
    def test_app_a_detects_nested_dist_layer_in_env_example(self, tmp_path: Path) -> None:
        """反例：.env.example 里写回「各含 dist/」的旧布局描述，必须被检出。"""
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / ".env.example"
        _write(path, _read(path) + "# synthetic: 三个子目录各含 dist/。\n")
        items = _checker("APP-A")(repo)
        assert items, "APP-A 未检出 .env.example 中的多余 dist 层（守卫空转）"
        assert any(".env.example" in item for item in items), items

    def test_app_a_detects_nested_dist_layer_in_compose_comment(self, tmp_path: Path) -> None:
        """反例：编排注释里写回 ``deploy/apps-dist/<应用名>/dist/``，必须被检出。"""
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "docker-compose.jty.yml"
        _write(
            path,
            _read(path) + "# synthetic: 构建后输出到 deploy/apps-dist/smart-query/dist/\n",
        )
        items = _checker("APP-A")(repo)
        assert items, "APP-A 未检出编排注释中的多余 dist 层（守卫空转）"
        assert any("docker-compose.jty.yml" in item for item in items), items

    def test_app_a_detects_nginx_alias_with_dist_layer(self, tmp_path: Path) -> None:
        """反例：网关别名写成 ``jty-apps/<app>/dist/``，必须被检出。"""
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "nginx" / "jty-ai.conf"
        _write(
            path,
            _read(path) + "    location /apps/smart-query/ {\n"
            "        alias /usr/share/nginx/jty-apps/smart-query/dist/;\n    }\n",
        )
        items = _checker("APP-A")(repo)
        assert items, "APP-A 未检出 Nginx 别名中的多余 dist 层（守卫空转）"
        assert any("jty-ai.conf" in item for item in items), items

    def test_app_a_allows_direct_layout_mentions(self, tmp_path: Path) -> None:
        """正例（OFF 一侧）：目录名本身含 dist 的 ``apps-dist/`` 与直出写法都不该被误报。"""
        repo = _fixture_copy(tmp_path)
        path = repo / "deploy" / "docker-compose.jty.yml"
        _write(
            path,
            _read(path)
            + "# synthetic: 构建后输出到 deploy/apps-dist/smart-query（直出，无 dist 层）\n",
        )
        assert _checker("APP-A")(repo) == [], "APP-A 误报了直出布局的合法写法"

    def test_excluded_dir_names_contains_upstream_base_dir(self) -> None:
        """裁决 J4：基座目录名必须在遍历排除集合中。"""
        assert "bisheng" in contract.EXCLUDED_DIR_NAMES

    def test_file_ignores_unparseable_yaml_in_upstream_base_dir(self, tmp_path: Path) -> None:
        """裁决 J4：基座目录 ``bisheng/`` 下的上游 YAML 无法解析时，不影响 FILE 分区结果。

        模拟主仓形态：本地 clone 的上游源码里有 helm 模板（含 ``{{ }}``）与残缺的多文档
        YAML，``yaml.safe_load`` 无法解析。它们不属本仓门禁范围（已 gitignore、不入库）。
        """
        repo = _fixture_copy(tmp_path)
        upstream = repo / "bisheng" / "helm" / "templates"
        upstream.mkdir(parents=True)
        _write(upstream / "synthetic_upstream_template.yaml", "a: {{ .Values.synthetic }}\nb: [1, 2\n")
        nested = repo / "bisheng" / "src" / "web"
        nested.mkdir(parents=True)
        _write(nested / "synthetic_nested.yaml", "x: [\n")
        assert _checker("FILE")(repo) == [], "基座目录内的无法解析 YAML 不得导致 FILE 分区违例"

    def test_file_still_detects_broken_yaml_outside_upstream_base_dir(self, tmp_path: Path) -> None:
        """J4 的 OFF 一侧：排除基座目录不等于关闭检查——仓内自己的破损 YAML 仍须被检出，
        且报错不涉及 ``bisheng`` 目录。"""
        repo = _fixture_copy(tmp_path)
        upstream = repo / "bisheng" / "helm"
        upstream.mkdir(parents=True)
        _write(upstream / "synthetic_upstream_template.yaml", "a: {{ .Values.synthetic }}\n")
        _write(repo / "deploy" / "synthetic_broken.yaml", "a: [1, 2\nb: {\n")
        items = _checker("FILE")(repo)
        assert items, "仓内的破损 YAML 必须被检出（排除没有把检查关掉）"
        assert any("deploy/synthetic_broken.yaml" in item for item in items), items
        assert not any("bisheng/" in item for item in items), items

    def test_file_detects_oversized_file(self, tmp_path: Path) -> None:
        repo = _fixture_copy(tmp_path)
        big = repo / "deploy" / "synthetic_big.bin"
        big.write_bytes(b"0" * (2049 * 1024))
        assert _checker("FILE")(repo), "FILE 未检出超过 2048KB 的文件"

    def test_file_detects_tracked_products_root_path(self, tmp_path: Path) -> None:
        """FILE-TRACKED-PRODUCTS 反例（目录开头形态）：_branch_products/ 下的路径
        进入 git 索引必须被检出 —— 证明该规则真的能失败（非恒真）。"""
        repo = _fixture_copy(tmp_path)
        _git_track(repo, "_branch_products/synthetic_tracked_root.txt")
        items = _checker("FILE")(repo)
        assert any("FILE-TRACKED-PRODUCTS" in item for item in items), (
            f"FILE-TRACKED-PRODUCTS 未检出 _branch_products/ 下的被跟踪路径（守卫空转）：{items}"
        )

    def test_file_detects_tracked_products_nested_path(self, tmp_path: Path) -> None:
        """FILE-TRACKED-PRODUCTS 反例（嵌套形态）：子目录深处的 _branch_products/
        同样必须被检出。"""
        repo = _fixture_copy(tmp_path)
        _git_track(repo, "deploy/nested/_branch_products/synthetic_tracked_nested.txt")
        items = _checker("FILE")(repo)
        assert any("FILE-TRACKED-PRODUCTS" in item for item in items), (
            f"FILE-TRACKED-PRODUCTS 未检出嵌套 _branch_products/ 路径（守卫空转）：{items}"
        )

    def test_file_allows_untracked_products_path(self, tmp_path: Path) -> None:
        """FILE-TRACKED-PRODUCTS 正例：_branch_products/ 下**未进索引**的内容不触发
        守卫（gitleaks 豁免的本意 = 只覆盖未入库流程产物）；同时存在合法跟踪文件
        的真实索引时全分区零违例 —— 证明守卫不是靠"无 git 跳过"空转。"""
        repo = _fixture_copy(tmp_path)
        products = repo / "_branch_products"
        products.mkdir()
        (products / "synthetic_untracked.txt").write_text("synthetic\n", encoding="utf-8")
        subprocess.run(["git", "init", "-q"], cwd=str(repo), check=True)
        subprocess.run(["git", "add", "--", "deploy/.env.example"], cwd=str(repo), check=True)
        assert _checker("FILE")(repo) == []


# ---------------------------------------------------------------------------
# PRODUCT-HISTORY（批次 20261225-1841-regtail）：git 全历史 `_branch_products/` 零出现
# ---------------------------------------------------------------------------
class TestProductHistory:
    """全历史提交面守卫：堵"提交过又删掉"的 `_branch_products/` 历史路径
    （gitleaks 豁免只覆盖工作区，索引级 FILE-TRACKED-PRODUCTS 只看当下）。"""

    def test_clean_history_passes(self, tmp_path: Path) -> None:
        """正例：带干净提交历史的 git 副本 → 零违例（守卫不误报）。"""
        repo = _fixture_copy(tmp_path, git_init=True)
        assert _checker("PRODUCT-HISTORY")(repo) == []

    def test_detects_committed_then_deleted_products_path(self, tmp_path: Path) -> None:
        """反例（probe1 场景）：提交进 `_branch_products/` 后再删除提交——
        历史面仍必须被检出（工作区已无该文件也不能放行）。"""
        repo = _fixture_copy(tmp_path, git_init=True)
        leak = repo / "_branch_products" / "synthetic_leak.txt"
        leak.parent.mkdir(parents=True, exist_ok=True)
        leak.write_text("synthetic-history-leak-marker\n", encoding="utf-8")
        _git_run(repo, ["add", "--", "_branch_products/synthetic_leak.txt"])
        _git_run(repo, [
            "-c", "user.name=jty-synthetic", "-c", "user.email=synthetic@example.invalid",
            "commit", "-q", "-m", "synthetic leak",
        ])
        _git_run(repo, ["rm", "-q", "--", "_branch_products/synthetic_leak.txt"])
        _git_run(repo, [
            "-c", "user.name=jty-synthetic", "-c", "user.email=synthetic@example.invalid",
            "commit", "-q", "-m", "synthetic cleanup",
        ])
        items = _checker("PRODUCT-HISTORY")(repo)
        assert items, "提交过又删除的 _branch_products/ 路径必须被检出（守卫空转）"
        assert any(
            "PRODUCT-HISTORY" in item and "_branch_products/synthetic_leak.txt" in item
            for item in items
        ), items

    def test_detects_nested_products_path_in_history(self, tmp_path: Path) -> None:
        """反例（嵌套形态）：`deploy/nested/_branch_products/` 深层路径同样必须被检出。"""
        repo = _fixture_copy(tmp_path, git_init=True)
        deep = repo / "deploy" / "nested" / "_branch_products" / "synthetic_leak.txt"
        deep.parent.mkdir(parents=True)
        deep.write_text("synthetic\n", encoding="utf-8")
        _git_run(repo, ["add", "-A"])
        _git_run(repo, [
            "-c", "user.name=jty-synthetic", "-c", "user.email=synthetic@example.invalid",
            "commit", "-q", "-m", "synthetic nested leak",
        ])
        items = _checker("PRODUCT-HISTORY")(repo)
        assert any(
            "PRODUCT-HISTORY" in item and "deploy/nested/_branch_products" in item
            for item in items
        ), items

    def test_non_git_dir_fails_closed_with_chinese_reason(self, tmp_path: Path) -> None:
        """非 git 副本（无 .git）→ FAIL 且带中文原因，不空转通过、不崩溃。"""
        repo = _fixture_copy(tmp_path)  # 默认不 git 化
        items = _checker("PRODUCT-HISTORY")(repo)
        assert items, "非 git 目录必须 FAIL（Fail-Closed）"
        assert any("PRODUCT-HISTORY" in item and "git" in item for item in items), items

    def test_canary_mutation_registered_for_product_history(self) -> None:
        """canary 注册表必须含 PRODUCT-HISTORY（缺注册 = canary 会 MISS → 退出 2）。"""
        registered = set(contract._canary_mutations())
        assert "PRODUCT-HISTORY" in registered


# ---------------------------------------------------------------------------
# canary（非空转自证）
# ---------------------------------------------------------------------------
class TestCanary:
    """``--canary`` 必须全分区命中；合成违规注册表必须覆盖全部分区。"""

    def test_canary_mutations_cover_every_section(self) -> None:
        registered = set(contract._canary_mutations())
        expected = {name for name, _ in contract.SECTION_CHECKS}
        assert registered == expected, (
            f"canary 合成违规注册表未覆盖全部分区：缺少 {expected - registered}"
        )

    def test_canary_hits_every_section(self, capsys: pytest.CaptureFixture[str]) -> None:
        """canary 在真实仓上运行：全部分区必须 HIT（无 MISS）。"""
        exit_code = contract.run_canary(contract.REPO_ROOT)
        output = capsys.readouterr().out
        assert "MISS" not in output, f"canary 存在无法检出的分区：\n{output}"
        assert "CANARY OK" in output, f"canary 未给出 OK 结论：\n{output}"
        assert exit_code == 1, f"canary 预期退出码为 1（守卫在违规副本上必须失败），实得 {exit_code}"


# ---------------------------------------------------------------------------
# 真实仓（正例）
# ---------------------------------------------------------------------------
class TestRealRepository:
    """真实仓库必须全部分区通过（与 scripts/assert_deploy_contract.py 同口径）。"""

    def test_real_repository_passes_all_sections(self) -> None:
        failures: list[str] = []
        for name, checker in contract.SECTION_CHECKS:
            problems = checker(contract.REPO_ROOT)
            if problems:
                failures.append(f"{name}: {problems}")
        assert not failures, "真实仓存在契约违例：\n" + "\n".join(failures)

    def test_app_a_real_repository_has_no_dist_layer(self) -> None:
        """代码评审 P1-1：真实仓的部署契约文件不得残留 ``.../dist/`` 旧布局。"""
        assert _checker("APP-A")(contract.REPO_ROOT) == [], (
            "真实仓的部署契约文件仍有多余的 dist 层（直出布局下会导致三个应用 404）"
        )
