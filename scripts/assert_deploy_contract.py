#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""assert_deploy_contract.py —— 部署契约断言（批次 20261207-2103-launch-blockers · 分支 B · 契约 K13）

用途：
    把"上线阻断项"里与**部署形态**相关的硬约束固化成一条可重复执行的断言：
    依赖清单 / 镜像定义 / 编排实配 / 环境变量模板 / CI 工作流 / 全仓 YAML 可解析性。
    任何一条被改动后本脚本立即红，避免"文档改了、编排没改"的静默漂移。

分区（每区独立判定，互不掩盖）：
    DEP-A  requirements.txt 逐行精确钉版 + K7 必需集合齐备 + 既有四项钉版值未变 + 无范围写法
    IMG-A  Dockerfile 满足 K8 各条（基础镜像/ENV/WORKDIR/安装顺序/非 root/EXPOSE/CMD）
    IMG-B  .dockerignore 最小排除集
    IMG-C  语义口径文件存在 + app/main.py 含 `app = create_app()`（import 即 Fail-Closed）
    CMP-A  compose 可解析 + jty-extensions 服务满足 K9 全部条目（默认启动，不挂 profiles）
           + jty-gateway 网关服务满足 K1 + 与 Nginx upstream 一致
    CMP-B  后端/worker 的补丁挂载容器目标齐备 + bisheng-patches 全部补丁目标 ⊆ 挂载集合
    CMP-C  统一入口网关 jty-gateway 满足 K1（只读挂载 / 端口 / 依赖两个上游 / 不 build）
    ENV-A  compose 引用到的变量都在 .env.example 有定义；未被引用的键仅允许显式保留清单
    ENV-B  敏感名变量的值必须是占位或空；基座镜像锁定 :v3.0.2；全文件无 beta / v3.1
    APP-A  部署契约文件里的产物目录**不得出现多余的 dist 层**（三个自研前端为直出布局：
           deploy/apps-dist/<应用名>/ 下直接是 index.html、favicon.svg 与 assets/）
    CI-A   ci-security.yml 要点（单一真源安装行 + bandit + pytest）
    CI-B   ci-image.yml 要点（构建 + Fail-Closed 负向 + 冒烟）与触发器
    FILE   全仓 .yml/.yaml 可 safe_load；.gitleaks.toml 可解析；无 >2048KB 文件；
           git 跟踪清单无 _branch_products/ 路径（FILE-TRACKED-PRODUCTS）
    PRODUCT-HISTORY  git 全历史提交（git log --all --name-only）中出现过的路径
           不得含 _branch_products/（任意嵌套层）；非 git 目录 → FAIL 带中文原因
           （批次 20261225-1841-regtail：堵"提交过又删掉"的历史面，gitleaks 对
           _branch_products/ 的豁免只覆盖工作区，堵不住历史提交）

退出码：
    0  全部分区通过（并打印 ``RESULT: PASS``）
    1  存在违例（并打印 ``RESULT: FAIL``）
    2  --canary 模式下存在**无法被检出**的空转分区（守卫失守）
    3  参数错误

--canary（非空转自证）：
    在系统临时目录用**合成违规副本**逐分区验证"都能失败"：
    全部分区均命中 → 打印 ``CANARY OK`` 并以退出码 **1** 结束（这是 canary 的预期值：
    守卫自身在违规副本上必须失败；注意 1 是"预期的失败"，不是脚本故障）。
    任一分区无法检出 → 退出码 2。

依赖：PyYAML（解析 compose / 工作流）、tomllib（解析 .gitleaks.toml，Python 3.11+ 标准库）。
"""

from __future__ import annotations

import argparse
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Callable, Iterable

import yaml

# ---------------------------------------------------------------------------
# 仓库根与常量
# ---------------------------------------------------------------------------
REPO_ROOT = Path(__file__).resolve().parents[1]

#: 大文件上限（CLAUDE.md 第 5 节：≤2048KB）
MAX_FILE_KB = 2048

#: K7 必需运行时依赖集合与钉版值（派单 K7 逐项列明）
K7_REQUIRED_PINS: tuple[str, ...] = (
    "fastapi==0.136.3",
    "starlette==0.52.1",
    "uvicorn==0.48.0",
    "PyYAML==6.0.2",
    "PyJWT==2.13.0",
    "redis==5.0.0",
    "sqlglot==30.35.0",
    "httpx==0.28.1",
    "python-multipart==0.0.30",
    "pypdfium2==5.10.1",
)

#: 既有四项钉版值（值不得被顺手改动 —— 跨分支口径一致性依赖它们）
K7_LEGACY_PINS: tuple[str, ...] = (
    "sqlglot==30.35.0",
    "PyJWT==2.13.0",
    "redis==5.0.0",
    "httpx==0.28.1",
)

#: K9 要求的 jty-extensions 环境变量键集合（**恰为**，多一个少一个都判违例）
K9_ENV_KEYS: frozenset[str] = frozenset(
    {
        "TZ",
        "JTY_MODEL_UPSTREAM_BASE_URL",
        "JTY_MODEL_API_KEY",
        "JTY_MODEL_UPSTREAM_PROFILE",
        "JTY_MODEL_TIMEOUT_SECONDS",
        "BISHENG_JWT_SECRET",
        "BISHENG_JWT_ALG",
        "JTY_MEMBER_BACKEND_BASE_URL",
        "JTY_MEMBER_BACKEND_TOKEN",
        "JTY_DISABLE_WEB_BUILTIN_SKILLS",
    }
)

#: K9 要求的补丁挂载容器目标（三条，后端与 worker 各一份）
K10_PATCH_CONTAINER_TARGETS: tuple[str, ...] = (
    "/app/bisheng/main.py",
    "/app/bisheng/knowledge/domain/services/knowledge_service.py",
    "/app/bisheng/citation/domain/services/citation_resolve_service.py",
)

#: .dockerignore 最小排除集（契约 K8）
DOCKERIGNORE_MINIMAL: tuple[str, ...] = (
    ".env",
    "__pycache__",
    "*.pyc",
    ".pytest_cache",
    "_branch_products",
    ".git",
)

#: .env.example 中"允许存在但 compose 未引用"的键（必须带中文理由）
KEEP_UNREFERENCED_ENV_KEYS: dict[str, str] = {
    "REDIS_PASSWORD": (
        "官方 v3.0.2 config.yaml 的 Redis DSN 需带密码时启用（与官方加密逻辑联动），"
        "compose 当前不引用，属显式保留"
    ),
}

#: 敏感名变量的占位形态标记（值命中其一即视为占位；空值同样允许）
PLACEHOLDER_MARKERS: tuple[str, ...] = (
    "changeme",
    "replace",
    "example",
    "placeholder",
    "请替换",
    "invalid",
)

#: 敏感变量名匹配模式（ENV-B）
SENSITIVE_NAME_RE = re.compile(r"PASSWORD|SECRET|TOKEN|API_KEY", re.IGNORECASE)

#: compose 变量引用形态：${VAR} / ${VAR:-默认} / ${VAR:?错误提示}
COMPOSE_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)")

#: 单条钉版行：Name==x.y.z
PIN_LINE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*==[A-Za-z0-9][A-Za-z0-9._-]*$")

#: 范围/排除写法（任何一条出现即判"非精确钉版"）
RANGE_TOKENS: tuple[str, ...] = (">=", "~=", "<=", ">", "<", "!=")

#: FILE-TRACKED-PRODUCTS：git 跟踪清单中不得出现的目录（含任意嵌套层级）。
#: .gitleaks.toml 对 `_branch_products/` 的豁免只允许覆盖「未入库的流程产物」；
#: 若该目录下出现被 git 跟踪（进入索引，含 git add -N）的路径，等于豁免被用于
#: 掩盖已跟踪内容，必须判违例（批次 20261207-2103-launch-blockers 裁决 J9/J11）。
TRACKED_PRODUCT_DIR = "_branch_products/"

#: PRODUCT-HISTORY 的合成 canary 泄漏文件名（内容为可判别合成串；严禁任何真实
#: 密钥或 AWS 文档示例密钥形态 —— 后者被 gitleaks 内置放行清单排除，无判别力）。
CANARY_PRODUCT_LEAK_NAME = "leak.txt"

#: APP-A 扫描的部署契约文件（相对仓库根）。
#: 这四个文件是部署机操作员真正会照着准备产物的地方；网关别名的唯一真源
#: （deploy/nginx/jty-ai.conf）与操作手册（deploy/README.md）一并纳入，
#: 避免"改了手册、忘了编排"这类单边漂移再次无门禁漏过。
APPS_DIST_CONTRACT_FILES: tuple[str, ...] = (
    "deploy/docker-compose.jty.yml",
    "deploy/.env.example",
    "deploy/README.md",
    "deploy/nginx/jty-ai.conf",
)

#: APP-A 的漂移形态正则：**独立成词**的 ``dist/`` 目录层。
#:
#: 意图：三个自研前端的构建产物为**直出布局** —— ``deploy/apps-dist/<应用名>/`` 下
#: 直接是 ``index.html``、``favicon.svg`` 与 ``assets/``，**没有 dist 这一层**；
#: 网关别名 ``alias /usr/share/nginx/jty-apps/<app>/;``（deploy/nginx/jty-ai.conf，
#: NG-21）与之一致。若契约文件里仍写着 ``.../dist/``，操作员照抄准备产物，
#: 网关别名将取不到 index.html，三个自研应用会全部 404。
#:
#: 正则 ``(?<![\w\-])dist/``：左侧不得紧邻词字符或连字符 —— 于是目录名本身含 dist 的
#: ``apps-dist/`` **不命中**（它不是"多出来的一层"），而 ``<应用名>/dist/``、
#: ``各含 dist/``、``jty-apps/smart-query/dist/`` 等真正的多余层一律命中。
APPS_DIST_LAYER_RE = re.compile(r"(?<![\w\-])dist/")


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------
def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _read_yaml(path: Path) -> object:
    """安全解析 YAML（不构造任意 Python 对象）。"""
    return yaml.safe_load(_read_text(path))


def _effective_pins(text: str) -> list[str]:
    """从 requirements 全文取"有效行"（去注释、去空行）。"""
    out: list[str] = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        out.append(line.split("#", 1)[0].strip())
    return out


def _env_example_keys(root: Path) -> dict[str, str]:
    """解析 deploy/.env.example 的键值对（忽略注释与空行）。"""
    result: dict[str, str] = {}
    for raw in _read_text(root / "deploy" / ".env.example").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        result[key.strip()] = value.strip()
    return result


def _is_placeholder(value: str) -> bool:
    """值是否属于"占位或空"。"""
    if not value:
        return True
    lowered = value.lower()
    return any(marker.lower() in lowered for marker in PLACEHOLDER_MARKERS)


def _compose_service(compose: dict, name: str) -> dict | None:
    services = compose.get("services")
    if not isinstance(services, dict):
        return None
    service = services.get(name)
    return service if isinstance(service, dict) else None


def _volume_targets(service: dict) -> set[str]:
    """取服务的 volumes 列表中的**容器目标路径**（短语部分）。

    兼容字符串形态（``宿主:容器:ro``）与 dict 形态（``{"target": ...}``）。
    注意：宿主路径里可能含 ``${VAR:-默认值}`` 形态的变量表达式（内含冒号），
    直接按 ":" 切分会切错位置 —— 故先把变量表达式整体替换为无冒号记号再切分。
    """
    targets: set[str] = set()
    volumes = service.get("volumes") or []
    if isinstance(volumes, list):
        for item in volumes:
            if isinstance(item, str):
                masked = re.sub(r"\$\{[^}]*\}", "VAREXPR", item)
                parts = masked.split(":")
                if len(parts) >= 2:
                    targets.add(parts[1])
            elif isinstance(item, dict) and isinstance(item.get("target"), str):
                targets.add(item["target"])
    return targets


def _patch_targets(root: Path) -> list[str]:
    """解析 bisheng-patches/backend/*.patch 的目标文件（``+++ b/<path>``）。"""
    targets: list[str] = []
    patch_dir = root / "bisheng-patches" / "backend"
    if not patch_dir.is_dir():
        return targets
    for patch in sorted(patch_dir.glob("*.patch")):
        for raw in _read_text(patch).splitlines():
            if not raw.startswith("+++ "):
                continue
            path = raw[4:].strip()
            if path.startswith("b/"):
                path = path[2:]
            if path and path != "/dev/null":
                targets.append(path)
    return targets


def _patch_path_to_container(path: str) -> str:
    """补丁目标路径 → 容器内路径。

    上游 Dockerfile（bisheng/src/backend/Dockerfile）：``WORKDIR /app`` + ``COPY ./ ./``，
    故构建上下文 src/backend 下的 ``bisheng/x.py`` 落在容器 ``/app/bisheng/x.py``。
    """
    normalized = path.replace("\\", "/")
    for prefix in ("src/backend/", "backend/"):
        if normalized.startswith(prefix):
            normalized = normalized[len(prefix) :]
            break
    return "/app/" + normalized.lstrip("/")


def _workflow_triggers(workflow: dict) -> set[str]:
    """取工作流触发器键集合。

    PyYAML 1.1 会把 ``on:`` 读成布尔键 ``True``（契约背景第 9 条），两种形态都要认。
    """
    for key in ("on", True):
        value = workflow.get(key)
        if isinstance(value, dict):
            return {str(k) for k in value}
        if isinstance(value, list):
            return {str(v) for v in value}
        if isinstance(value, str):
            return {value}
    return set()


def _workflow_run_text(workflow: dict) -> str:
    """拼接工作流全部步骤的 run 原文（供子串断言）。"""
    chunks: list[str] = []
    jobs = workflow.get("jobs")
    if not isinstance(jobs, dict):
        return ""
    for job in jobs.values():
        if not isinstance(job, dict):
            continue
        for step in job.get("steps") or []:
            if not isinstance(step, dict):
                continue
            run = step.get("run")
            if isinstance(run, str):
                chunks.append(run)
    return "\n".join(chunks)


#: 遍历仓内文件时排除的目录名（任一层级命中即跳过）。
#: bisheng：上游 BISHENG v3.0.2 只读基座的本地 clone（已 gitignore、不入库）。其内的上游
#: helm 模板与多文档 YAML 不属本仓门禁范围，与 .gitleaks.toml 对 `^bisheng/` 的豁免同理
#: （批次 20261210-2100-deploy-smoke 裁决 J4：此前未排除，导致在主仓根目录运行时把上游
#: 模板当成「无法解析」而失败）。
EXCLUDED_DIR_NAMES: frozenset[str] = frozenset(
    {".git", "node_modules", "_branch_products", ".venv", "dist", "__pycache__", "bisheng"}
)


def _repo_files(root: Path, suffixes: Iterable[str]) -> list[Path]:
    """列出仓内指定后缀的文件（排除 EXCLUDED_DIR_NAMES 中的目录）。"""
    excluded = EXCLUDED_DIR_NAMES
    out: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in excluded for part in path.relative_to(root).parts):
            continue
        if path.suffix.lower() in suffixes:
            out.append(path)
    return out


def _all_files(root: Path) -> list[Path]:
    """仓内全部文件（排除 EXCLUDED_DIR_NAMES 中的目录）。"""
    excluded = EXCLUDED_DIR_NAMES
    out: list[Path] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        if any(part in excluded for part in path.relative_to(root).parts):
            continue
        out.append(path)
    return out


def _tracked_files(root: Path) -> list[Path]:
    """仓内受版本控制 + 未忽略的新增文件清单。"""
    try:
        proc = subprocess.run(
            ["git", "ls-files", "-co", "--exclude-standard"],
            cwd=str(root),
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:  # pragma: no cover - 无 git 环境
        proc = None
    if proc is not None and proc.returncode == 0 and proc.stdout.strip():
        names = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
        return [root / name for name in names]
    # 无 git 环境（如合成夹具副本）：退化为遍历全树，覆盖面只增不减
    return _all_files(root)


def _git_ls_files(root: Path) -> list[str] | None:
    """git 索引（跟踪）清单的原始相对路径列表；无 git 环境返回 None。

    与 ``_tracked_files`` 不同：本函数只取**已进入索引**的路径（含 git add -N
    的意图添加条目），供 FILE-TRACKED-PRODUCTS 守卫判定使用。
    """
    try:
        proc = subprocess.run(
            ["git", "ls-files"],
            cwd=str(root),
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError:  # pragma: no cover - 无 git 可执行文件
        return None
    if proc.returncode != 0:
        return None
    return [line.strip() for line in proc.stdout.splitlines() if line.strip()]


# ---------------------------------------------------------------------------
# 分区检查实现：每个函数返回违例描述列表（空列表 = 通过）
# ---------------------------------------------------------------------------
def check_dep_a(root: Path) -> list[str]:
    """DEP-A：requirements.txt 逐行精确钉版 + K7 必需集合齐备 + 无范围写法。"""
    problems: list[str] = []
    path = root / "jty-extensions" / "requirements.txt"
    if not path.is_file():
        return [f"缺少依赖清单文件: {path}"]
    text = _read_text(path)
    for line in _effective_pins(text):
        if not PIN_LINE_RE.match(line):
            problems.append(f"非精确钉版行（必须是 Name==x.y.z）: {line}")
        for token in RANGE_TOKENS:
            if token in line:
                problems.append(f"存在范围/排除写法 {token!r}: {line}")
    for pin in K7_REQUIRED_PINS:
        if pin not in text:
            problems.append(f"K7 必需依赖缺失或版本不符: {pin}")
    for pin in K7_LEGACY_PINS:
        if pin not in text:
            problems.append(f"既有钉版值被改动或缺失: {pin}")
    return problems


def check_img_a(root: Path) -> list[str]:
    """IMG-A：Dockerfile 满足 K8 各条。"""
    problems: list[str] = []
    path = root / "jty-extensions" / "Dockerfile"
    if not path.is_file():
        return [f"缺少镜像定义文件: {path}"]
    text = _read_text(path)
    lines = [line.strip() for line in text.splitlines()]
    joined = "\n".join(lines)
    # 构建层顺序判定只看**指令行**（注释里也会出现 pip install / requirements.txt 字样）
    instruction_lines = [line for line in lines if line and not line.startswith("#")]

    if "ARG BASE_IMAGE=python:3.11-slim-bookworm" not in joined:
        problems.append("缺少固定基础镜像声明: ARG BASE_IMAGE=python:3.11-slim-bookworm")
    if "FROM ${BASE_IMAGE}" not in joined:
        problems.append("缺少 FROM ${BASE_IMAGE}（必须引用 ARG，不写死 latest）")
    if re.search(r"FROM\s+\S*latest", joined, re.IGNORECASE):
        problems.append("基础镜像使用了 latest（禁 beta/latest 形态）")
    for key, value in (
        ("PYTHONDONTWRITEBYTECODE", "1"),
        ("PYTHONUNBUFFERED", "1"),
        ("PYTHONUTF8", "1"),
        ("PIP_DISABLE_PIP_VERSION_CHECK", "1"),
    ):
        if not re.search(rf"{key}={value}\b", joined):
            problems.append(f"缺少 ENV {key}={value}")
    if not re.search(r"WORKDIR\s+/srv/jty-extensions\b", joined):
        problems.append("缺少 WORKDIR /srv/jty-extensions")
    if not re.search(r"COPY\s+requirements\.txt\s+\./", joined):
        problems.append("缺少 COPY requirements.txt ./（依赖层需先于源码层）")
    if not re.search(r"RUN\s+pip install --no-cache-dir -r requirements\.txt", joined):
        problems.append("缺少 RUN pip install --no-cache-dir -r requirements.txt")
    if not re.search(r"COPY\s+app\s+\./app", joined):
        problems.append("缺少 COPY app ./app")
    if not re.search(r"COPY\s+config\s+\./config", joined):
        problems.append("缺少 COPY config ./config")
    if "groupadd --system app" not in joined:
        problems.append("缺少非 root 用户组创建: groupadd --system app")
    if "useradd --system --gid app --home /srv/jty-extensions app" not in joined:
        problems.append("缺少非 root 用户创建: useradd --system --gid app --home /srv/jty-extensions app")
    if not re.search(r"^USER\s+app$", joined, re.MULTILINE):
        problems.append("缺少 USER app（容器不得以 root 运行）")
    if not re.search(r"EXPOSE\s+8090\b", joined):
        problems.append("缺少 EXPOSE 8090")
    if (
        'CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090", "--workers", "1"]'
        not in joined
    ):
        problems.append("缺少规定的 CMD（uvicorn app.main:app，端口 8090，单 worker）")
    if re.search(r"^\s*ADD\s+https?://", joined, re.MULTILINE):
        problems.append("出现 ADD <url>（远端内容不可审计，禁用）")
    for token in ("API_KEY=", "PASSWORD=", "SECRET=", "TOKEN="):
        if token in joined:
            problems.append(f"镜像定义中疑似出现密钥赋值: {token}")
    # 顺序：requirements 复制 → pip install → 源码复制
    try:
        idx_copy_req = next(
            i for i, l in enumerate(instruction_lines) if re.match(r"COPY\s+requirements\.txt", l)
        )
        idx_install = next(
            i
            for i, l in enumerate(instruction_lines)
            if "pip install" in l and "requirements.txt" in l
        )
        idx_copy_app = next(i for i, l in enumerate(instruction_lines) if re.match(r"COPY\s+app\s", l))
    except StopIteration:
        problems.append("无法定位 COPY requirements.txt / pip install / COPY app 的先后顺序")
    else:
        if not (idx_copy_req < idx_install < idx_copy_app):
            problems.append("构建层顺序错误：必须 COPY requirements.txt → pip install → COPY app")
    return problems


def check_img_b(root: Path) -> list[str]:
    """IMG-B：.dockerignore 最小排除集齐备。"""
    problems: list[str] = []
    path = root / "jty-extensions" / ".dockerignore"
    if not path.is_file():
        return [f"缺少 .dockerignore: {path}"]
    text = _read_text(path)
    entries = {
        line.strip()
        for line in text.splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    for required in DOCKERIGNORE_MINIMAL:
        if required not in entries:
            problems.append(f".dockerignore 缺少最小排除项: {required}")
    return problems


def check_img_c(root: Path) -> list[str]:
    """IMG-C：语义口径文件存在 + main.py 含 `app = create_app()`。"""
    problems: list[str] = []
    catalog = root / "jty-extensions" / "config" / "semantic_catalog.yaml"
    if not catalog.is_file():
        problems.append(f"缺少语义口径文件: {catalog}")
    main_py = root / "jty-extensions" / "app" / "main.py"
    if not main_py.is_file():
        problems.append(f"缺少应用入口: {main_py}")
    else:
        text = _read_text(main_py)
        if "app = create_app()" not in text:
            problems.append("app/main.py 缺少 `app = create_app()`（import 即 Fail-Closed 部署入口）")
    return problems


def check_cmp_a(root: Path) -> list[str]:
    """CMP-A：compose 可解析 + jty-extensions 满足 K9 + 与 Nginx upstream 一致。"""
    problems: list[str] = []
    compose_path = root / "deploy" / "docker-compose.jty.yml"
    if not compose_path.is_file():
        return [f"缺少编排文件: {compose_path}"]
    try:
        compose = _read_yaml(compose_path)
    except yaml.YAMLError as exc:
        return [f"编排文件无法解析: {exc}"]
    if not isinstance(compose, dict):
        return ["编排文件顶层结构不是映射"]
    service = _compose_service(compose, "jty-extensions")
    if service is None:
        return ["编排中缺少 jty-extensions 服务"]

    profiles = service.get("profiles") or []
    if profiles:
        problems.append(
            f"jty-extensions 服务不得挂 profiles（须默认启动，统一入口网关的上游依赖它）: {profiles!r}"
        )
    if service.get("container_name") != "jty-extensions":
        problems.append(f"jty-extensions 容器名被改动: {service.get('container_name')!r}")
    build = service.get("build") or {}
    if build.get("context") != "${JTY_EXTENSIONS_BUILD_CONTEXT:-../jty-extensions}":
        problems.append(f"build.context 不符: {build.get('context')!r}")
    if build.get("dockerfile") != "Dockerfile":
        problems.append(f"build.dockerfile 不符: {build.get('dockerfile')!r}")
    if service.get("image") != "${JTY_EXTENSIONS_IMAGE:-jty-extensions:local}":
        problems.append(f"image 不符: {service.get('image')!r}")
    if service.get("init") is not True:
        problems.append("缺少 init: true")
    expected_port = "${JTY_EXTENSIONS_BIND_ADDR:-127.0.0.1}:${JTY_EXTENSIONS_PORT:-8090}:8090"
    if list(service.get("ports") or []) != [expected_port]:
        problems.append(f"端口发布不符: {service.get('ports')!r}")
    env = service.get("environment") or {}
    if not isinstance(env, dict):
        problems.append("environment 结构不是映射")
    else:
        actual = set(env)
        if actual != K9_ENV_KEYS:
            missing = sorted(K9_ENV_KEYS - actual)
            extra = sorted(actual - K9_ENV_KEYS)
            if missing:
                problems.append(f"environment 缺少键: {missing}")
            if extra:
                problems.append(f"environment 多出键: {extra}")
    health = service.get("healthcheck") or {}
    test = health.get("test")
    if not isinstance(test, list) or len(test) < 4 or test[0] != "CMD" or test[1] != "python" or test[2] != "-c":
        problems.append("healthcheck 必须是 [\"CMD\", \"python\", \"-c\", <探针脚本>]")
    else:
        probe = str(test[3])
        if "127.0.0.1:8090/healthz" not in probe:
            problems.append(f"healthcheck 探针未指向 http://127.0.0.1:8090/healthz: {probe!r}")
    for key, value in (
        ("start_period", "20s"),
        ("interval", "30s"),
        ("timeout", "10s"),
    ):
        if str(health.get(key)) != value:
            problems.append(f"healthcheck.{key} 应为 {value}，实得 {health.get(key)!r}")
    if health.get("retries") != 3:
        problems.append(f"healthcheck.retries 应为 3，实得 {health.get('retries')!r}")
    depends = service.get("depends_on") or {}
    if not isinstance(depends, dict) or (depends.get("bisheng-backend") or {}).get("condition") != "service_started":
        problems.append("depends_on 缺少 bisheng-backend: condition: service_started")
    if service.get("restart") != "unless-stopped":
        problems.append(f"restart 应为 unless-stopped，实得 {service.get('restart')!r}")
    if list(service.get("cap_drop") or []) != ["ALL"]:
        problems.append(f"cap_drop 应为 [ALL]，实得 {service.get('cap_drop')!r}")
    if "no-new-privileges:true" not in (service.get("security_opt") or []):
        problems.append("security_opt 缺少 no-new-privileges:true")
    nginx = root / "deploy" / "nginx" / "jty-ai.conf"
    if not nginx.is_file():
        problems.append(f"缺少 Nginx 配置: {nginx}")
    else:
        if "server jty-extensions:8090" not in _read_text(nginx):
            problems.append("Nginx upstream 与 jty-extensions 服务名/端口不一致（须为 server jty-extensions:8090）")
    return problems


def check_cmp_b(root: Path) -> list[str]:
    """CMP-B：后端/worker 补丁挂载容器目标齐备 + 补丁目标 ⊆ 挂载集合。"""
    problems: list[str] = []
    compose_path = root / "deploy" / "docker-compose.jty.yml"
    if not compose_path.is_file():
        return [f"缺少编排文件: {compose_path}"]
    try:
        compose = _read_yaml(compose_path)
    except yaml.YAMLError as exc:
        return [f"编排文件无法解析: {exc}"]
    mounted_by_service: dict[str, set[str]] = {}
    for name in ("bisheng-backend", "bisheng-worker"):
        service = _compose_service(compose, name)
        if service is None:
            problems.append(f"编排中缺少 {name} 服务")
            continue
        targets = _volume_targets(service)
        mounted_by_service[name] = targets
        for required in K10_PATCH_CONTAINER_TARGETS:
            if required not in targets:
                problems.append(f"{name} 的 volumes 缺少补丁挂载目标: {required}")
    for name, targets in mounted_by_service.items():
        if name == "bisheng-backend" and not targets:
            problems.append("bisheng-backend 未挂载任何卷")
    # 补丁目标 ⊆ 挂载容器路径集合（两个服务都必须覆盖）
    for patch_target in _patch_targets(root):
        container_path = _patch_path_to_container(patch_target)
        for name, targets in mounted_by_service.items():
            if container_path not in targets:
                problems.append(
                    f"{name} 未挂载补丁目标文件（补丁 {patch_target} → 容器 {container_path}）"
                )
    return problems


def check_cmp_c(root: Path) -> list[str]:
    """CMP-C：统一入口网关 jty-gateway 满足 K1（批次 20261210-2100-deploy-smoke）。

    只断言契约明文规定的条目；镜像版本号等可调实现细节不作硬约束（经 JTY_GATEWAY_IMAGE 调整）。
    """
    problems: list[str] = []
    compose_path = root / "deploy" / "docker-compose.jty.yml"
    if not compose_path.is_file():
        return [f"缺少编排文件: {compose_path}"]
    try:
        compose = _read_yaml(compose_path)
    except yaml.YAMLError as exc:
        return [f"编排文件无法解析: {exc}"]
    if not isinstance(compose, dict):
        return ["编排文件顶层结构不是映射"]
    service = _compose_service(compose, "jty-gateway")
    if service is None:
        return ["编排中缺少 jty-gateway 服务（统一入口网关，契约 K1）"]
    if service.get("container_name") != "jty-gateway":
        problems.append(f"jty-gateway 容器名被改动: {service.get('container_name')!r}")
    if list(service.get("ports") or []) != ["${JTY_GATEWAY_PORT:-443}:443"]:
        problems.append(f"jty-gateway 端口发布不符: {service.get('ports')!r}")

    volumes = service.get("volumes")
    if not isinstance(volumes, list):
        problems.append("jty-gateway 的 volumes 必须是列表")
        volumes = []
    masked = [(re.sub(r"\$\{[^}]*\}", "VAREXPR", item) if isinstance(item, str) else "") for item in volumes]
    targets = [parts[1] for parts in (item.split(":") for item in masked) if len(parts) >= 2]
    read_only = {
        parts[1]: parts[-1] == "ro"
        for parts in (item.split(":") for item in masked)
        if len(parts) >= 2
    }
    for required in ("/etc/nginx/nginx.conf", "/etc/nginx/jty/jty-ai.conf", "/usr/share/nginx/jty-apps"):
        if required not in targets:
            problems.append(f"jty-gateway 未挂载契约要求的目标: {required}")
        elif not read_only.get(required):
            problems.append(f"jty-gateway 的挂载必须是只读（:ro）: {required}")
    if service.get("build") is not None:
        problems.append("jty-gateway 应使用官方 Nginx 镜像，不应在编排内 build")
    if "${JTY_GATEWAY_IMAGE" not in str(service.get("image")):
        problems.append("jty-gateway 的 image 须引用 ${JTY_GATEWAY_IMAGE}")

    depends = service.get("depends_on")
    if not isinstance(depends, dict):
        problems.append("jty-gateway 的 depends_on 必须是映射")
    else:
        for upstream in ("bisheng-backend", "jty-extensions"):
            if upstream not in depends:
                problems.append(f"jty-gateway 的 depends_on 缺少 {upstream}（契约 K1）")

    # 红线 3：网关加载的路由规则文件必须是 deploy/nginx/jty-ai.conf（40301 拦截层的所在），
    # 否则拦截层可能被换成别的文件而不被发现。
    routes_mount = next((item for item in volumes if isinstance(item, str) and item.endswith(":/etc/nginx/jty/jty-ai.conf:ro")), None)
    if routes_mount is not None:
        source = re.sub(r"\$\{[A-Z_]+:-([^}]*)\}", r"\1", routes_mount.split(":/etc/nginx")[0])
        if source.lstrip("./") != "nginx/jty-ai.conf":
            problems.append(f"jty-gateway 的路由规则文件来源应为 deploy/nginx/jty-ai.conf，实得 {source!r}")
    if service.get("restart") != "unless-stopped":
        problems.append(f"jty-gateway 的 restart 应为 unless-stopped，实得 {service.get('restart')!r}")
    return problems


def check_env_a(root: Path) -> list[str]:
    """ENV-A：compose 引用的变量都在 .env.example 定义；未引用键仅允许显式保留清单。"""
    problems: list[str] = []
    compose_path = root / "deploy" / "docker-compose.jty.yml"
    env_path = root / "deploy" / ".env.example"
    if not compose_path.is_file() or not env_path.is_file():
        return ["缺少 deploy/docker-compose.jty.yml 或 deploy/.env.example"]
    compose_text = _read_text(compose_path)
    referenced = set(COMPOSE_VAR_RE.findall(compose_text))
    defined = _env_example_keys(root)
    for name in sorted(referenced):
        if name not in defined:
            problems.append(f"compose 引用了未在 .env.example 定义的变量: {name}")
    for name in sorted(defined):
        if name in referenced:
            continue
        if name not in KEEP_UNREFERENCED_ENV_KEYS:
            problems.append(f".env.example 中的键未被 compose 引用且不在显式保留清单: {name}")
        elif not KEEP_UNREFERENCED_ENV_KEYS[name].strip():
            problems.append(f"显式保留键缺少理由: {name}")
    return problems


def check_env_b(root: Path) -> list[str]:
    """ENV-B：敏感变量值为占位或空；基座镜像锁定 :v3.0.2；全文件无 beta / v3.1。"""
    problems: list[str] = []
    env_path = root / "deploy" / ".env.example"
    if not env_path.is_file():
        return [f"缺少环境变量模板: {env_path}"]
    text = _read_text(env_path)
    for name, value in _env_example_keys(root).items():
        if SENSITIVE_NAME_RE.search(name) and not _is_placeholder(value):
            problems.append(f"敏感变量的值不是占位或空: {name}")
    values = _env_example_keys(root)
    for image_key in ("BISHENG_BACKEND_IMAGE", "BISHENG_FRONTEND_IMAGE"):
        value = values.get(image_key, "")
        if not value.endswith(":v3.0.2"):
            problems.append(f"{image_key} 必须锁定 :v3.0.2，实得 {value!r}")
    lowered = text.lower()
    for token in ("beta", "v3.1"):
        if token in lowered:
            problems.append(f".env.example 出现被禁版本标识: {token}")
    return problems


def check_app_a(root: Path) -> list[str]:
    """APP-A：部署契约文件里的产物目录不得出现多余的 dist 层（直出布局）。

    见 ``APPS_DIST_LAYER_RE`` 的意图说明：三个自研前端的构建产物是直出布局
    （``deploy/apps-dist/<应用名>/`` 下直接是 index.html、favicon.svg 与 assets/），
    与网关别名 ``alias /usr/share/nginx/jty-apps/<app>/;`` 一致；契约文件里若残留
    ``.../dist/`` 形态，操作员照抄就会导致三个应用全部 404。
    """
    problems: list[str] = []
    scanned = 0
    for rel in APPS_DIST_CONTRACT_FILES:
        path = root / rel
        if not path.is_file():
            # 文件不存在（合成夹具可能不含 README）→ 跳过，不作违例，
            # 但只要一个都没扫到就说明守卫可能空转，故在末尾统一兜底。
            continue
        scanned += 1
        for lineno, line in enumerate(_read_text(path).splitlines(), 1):
            if APPS_DIST_LAYER_RE.search(line):
                problems.append(
                    f"产物目录出现多余的 dist 层（三个自研前端为直出布局，无 dist 层）: "
                    f"{rel}:{lineno}: {line.strip()}"
                )
    if scanned == 0:
        problems.append(
            "未找到任何部署契约文件（"
            + "、".join(APPS_DIST_CONTRACT_FILES)
            + "），APP-A 守卫无法生效"
        )
    return problems


def check_ci_a(root: Path) -> list[str]:
    """CI-A：ci-security.yml 要点（单一真源安装行 + bandit + pytest）。"""
    problems: list[str] = []
    path = root / ".github" / "workflows" / "ci-security.yml"
    if not path.is_file():
        return [f"缺少安全门禁工作流: {path}"]
    try:
        workflow = _read_yaml(path)
    except yaml.YAMLError as exc:
        return [f"ci-security.yml 无法解析: {exc}"]
    if not isinstance(workflow, dict):
        return ["ci-security.yml 顶层结构不是映射"]
    text = _read_text(path)
    install_lines = [
        line.strip() for line in text.splitlines() if line.strip().startswith("pip install bandit")
    ]
    if not install_lines:
        problems.append("ci-security.yml 中找不到 pip install bandit 安装行")
    else:
        line = install_lines[0]
        if "-r jty-extensions/requirements.txt" not in line:
            problems.append("CI 安装行未引用单一真源 jty-extensions/requirements.txt")
        if "bandit==1.7.4" not in line:
            problems.append("CI 安装行缺少 bandit==1.7.4")
        if "pbr" not in line or "pytest" not in line:
            problems.append("CI 安装行缺少 pbr / pytest")
    run_text = _workflow_run_text(workflow)
    if "bandit -ll -r jty-extensions scripts" not in run_text:
        problems.append("ci-security.yml 缺少 bandit 扫描步骤")
    if "pytest tests/ -q" not in run_text:
        problems.append("ci-security.yml 缺少 pytest 回归步骤")
    triggers = _workflow_triggers(workflow)
    for trigger in ("push", "pull_request"):
        if trigger not in triggers:
            problems.append(f"ci-security.yml 触发器缺少 {trigger}")
    return problems


def check_ci_b(root: Path) -> list[str]:
    """CI-B：ci-image.yml 要点（构建 + Fail-Closed 负向 + 冒烟）与触发器。"""
    problems: list[str] = []
    path = root / ".github" / "workflows" / "ci-image.yml"
    if not path.is_file():
        return [f"缺少镜像构建工作流: {path}"]
    try:
        workflow = _read_yaml(path)
    except yaml.YAMLError as exc:
        return [f"ci-image.yml 无法解析: {exc}"]
    if not isinstance(workflow, dict):
        return ["ci-image.yml 顶层结构不是映射"]
    text = _read_text(path)
    run_text = _workflow_run_text(workflow)
    if "docker build -t jty-extensions:ci ./jty-extensions" not in run_text:
        problems.append("ci-image.yml 缺少镜像构建命令")
    if "docker run --rm jty-extensions:ci" not in run_text:
        problems.append("ci-image.yml 缺少 Fail-Closed 负向步骤（无环境变量运行镜像）")
    if "exit 1" not in run_text:
        problems.append("ci-image.yml 负向步骤缺少失败判定 exit 1")
    if "JTY_MODEL_UPSTREAM_BASE_URL" not in run_text:
        problems.append("ci-image.yml 冒烟缺少 JTY_MODEL_UPSTREAM_BASE_URL")
    if "import secrets" not in run_text:
        problems.append("ci-image.yml 冒烟的上游密钥必须运行期用 secrets 生成（源码零字面量）")
    if "JTY_MODEL_UPSTREAM_PROFILE=responses" not in run_text:
        problems.append("ci-image.yml 冒烟缺少 JTY_MODEL_UPSTREAM_PROFILE=responses")
    if "docker run -d --rm --name jty-ext-ci" not in run_text:
        problems.append("ci-image.yml 冒烟缺少后台容器启动命令")
    if "127.0.0.1:18090:8090" not in run_text:
        problems.append("ci-image.yml 冒烟缺少 127.0.0.1:18090:8090 端口映射")
    if "http://127.0.0.1:18090/healthz" not in run_text:
        problems.append("ci-image.yml 冒烟缺少健康探针地址")
    if "seq 1 30" not in run_text:
        problems.append("ci-image.yml 冒烟健康轮询次数须为 30")
    if '"status":"ok"' not in run_text:
        problems.append("ci-image.yml 冒烟缺少 \"status\":\"ok\" 断言")
    if "docker logs jty-ext-ci" not in run_text:
        problems.append("ci-image.yml 冒烟缺少 docker logs 排障输出")
    if "docker stop jty-ext-ci" not in run_text:
        problems.append("ci-image.yml 冒烟缺少 docker stop 清理")
    triggers = _workflow_triggers(workflow)
    for trigger in ("push", "pull_request"):
        if trigger not in triggers:
            problems.append(f"ci-image.yml 触发器缺少 {trigger}")
    return problems


def check_file(root: Path) -> list[str]:
    """FILE：全仓 YAML 可解析 + .gitleaks.toml 可解析 + 无 >2048KB 文件。"""
    problems: list[str] = []
    for path in _repo_files(root, {".yml", ".yaml"}):
        try:
            yaml.safe_load(_read_text(path))
        except yaml.YAMLError as exc:
            problems.append(f"YAML 无法解析: {path.relative_to(root).as_posix()}: {exc}")
    gitleaks = root / ".gitleaks.toml"
    if not gitleaks.is_file():
        problems.append(f"缺少 .gitleaks.toml: {gitleaks}")
    else:
        try:
            tomllib.loads(_read_text(gitleaks))
        except tomllib.TOMLDecodeError as exc:
            problems.append(f".gitleaks.toml 无法解析: {exc}")
    for path in _tracked_files(root):
        if not path.is_file():
            continue
        size_kb = path.stat().st_size / 1024
        if size_kb > MAX_FILE_KB:
            problems.append(
                f"存在超过 {MAX_FILE_KB}KB 的文件: {path.relative_to(root).as_posix()}（{size_kb:.1f}KB）"
            )
    # FILE-TRACKED-PRODUCTS：防止 .gitleaks.toml 对 _branch_products/ 的豁免被用于
    # 掩盖已跟踪内容（git ls-files 输出中不得出现该目录下的路径）
    tracked_names = _git_ls_files(root)
    if tracked_names is not None:
        for name in tracked_names:
            if name.startswith(TRACKED_PRODUCT_DIR) or f"/{TRACKED_PRODUCT_DIR}" in name:
                problems.append(
                    f"FILE-TRACKED-PRODUCTS：_branch_products/ 下出现被 git 跟踪的路径: {name}"
                )
    return problems


def check_product_history(root: Path) -> list[str]:
    """PRODUCT-HISTORY：git 全历史提交中 `_branch_products/` 路径零出现（Fail-Closed）。

    背景（批次 20261225-1841-regtail，launch-blockers 评审 §probe1 实证）：把文件
    强制提交进 ``_branch_products/leak.txt`` 后再删除，``git log`` 历史里仍含该路径，
    而 ``.gitleaks.toml`` 对 ``_branch_products/`` 的豁免会把 gitleaks 放行 ——
    索引级守卫（FILE-TRACKED-PRODUCTS）只看当下，堵不住"提交过又删掉"的历史面。
    本分区对 ``git log --all --name-only --pretty=format:`` 收集的**全历史路径清单**
    做零命中断言：任一路径落于 ``_branch_products/``（任意嵌套层）即 FAIL 并列出。

    Fail-Closed 口径：
    * 非 git 目录（无 ``.git``）→ 带中文原因 FAIL，不空转通过、不崩溃；
    * ``git log`` 子进程失败（含空仓无提交）→ 带中文原因 FAIL（无法证明 ≠ 通过）。
    * 在 worktree 内执行时 cwd 即 worktree 根（共享主仓对象库），
      ``git log --all`` 覆盖全部分支的完整历史，属合法口径。
    """
    problems: list[str] = []
    git_dir = root / ".git"
    if not git_dir.exists():
        return [
            "PRODUCT-HISTORY：目标目录不是 git 仓库（缺少 .git），"
            "全历史断言无法执行（Fail-Closed，不空转通过）"
        ]
    try:
        proc = subprocess.run(
            ["git", "log", "--all", "--name-only", "--pretty=format:"],
            cwd=str(root),
            capture_output=True,
            text=True,
            check=False,
        )
    except OSError as exc:  # 无 git 可执行文件等环境问题：不崩溃，按违例收敛
        return [f"PRODUCT-HISTORY：git 子进程无法执行，全历史断言无法完成（Fail-Closed）: {exc}"]
    if proc.returncode != 0:
        return [
            "PRODUCT-HISTORY：git log --all 执行失败"
            f"（退出码 {proc.returncode}，无法证明历史干净，Fail-Closed）: "
            f"{proc.stderr.strip()}"
        ]
    seen: set[str] = set()
    for line in proc.stdout.splitlines():
        name = line.strip()
        if not name or name in seen:
            continue
        seen.add(name)
        if name.startswith(TRACKED_PRODUCT_DIR) or f"/{TRACKED_PRODUCT_DIR}" in name:
            problems.append(
                f"PRODUCT-HISTORY：全历史提交中出现过 _branch_products/ 路径: {name}"
            )
    return problems


#: 分区注册表（顺序即报告顺序）
SECTION_CHECKS: tuple[tuple[str, Callable[[Path], list[str]]], ...] = (
    ("DEP-A", check_dep_a),
    ("IMG-A", check_img_a),
    ("IMG-B", check_img_b),
    ("IMG-C", check_img_c),
    ("CMP-A", check_cmp_a),
    ("CMP-B", check_cmp_b),
    ("CMP-C", check_cmp_c),
    ("ENV-A", check_env_a),
    ("ENV-B", check_env_b),
    ("APP-A", check_app_a),
    ("CI-A", check_ci_a),
    ("CI-B", check_ci_b),
    ("FILE", check_file),
    ("PRODUCT-HISTORY", check_product_history),
)


# ---------------------------------------------------------------------------
# 正跑
# ---------------------------------------------------------------------------
def run_checks(root: Path) -> int:
    """执行全部分区检查并打印中文报告；返回进程退出码。"""
    print(f"部署契约断言 · 仓库根：{root}")
    failed = 0
    for name, checker in SECTION_CHECKS:
        problems = checker(root)
        if problems:
            failed += 1
            print(f"分区 {name}：FAIL（{len(problems)} 项违例）")
            for item in problems:
                print(f"    - {item}")
        else:
            print(f"分区 {name}：PASS")
    if failed:
        print(f"RESULT: FAIL（{failed} 个分区未通过）")
        return 1
    print("RESULT: PASS（全部分区通过）")
    return 0


# ---------------------------------------------------------------------------
# canary（非空转自证）
# ---------------------------------------------------------------------------
#: canary 复制到临时目录的仓内对象（相对仓库根）
CANARY_COPY_TARGETS: tuple[str, ...] = (
    "jty-extensions",
    "deploy",
    "bisheng-patches",
    ".github",
    ".gitleaks.toml",
)


def _canary_mutations() -> dict[str, Callable[[Path], None]]:
    """每个分区对应一个"合成违规"施加器（必须能被该分区检出）。"""
    return {
        "DEP-A": lambda root: _append_to_file(
            root / "jty-extensions" / "requirements.txt", "synthetic-range-spec>=1.0\n"
        ),
        "IMG-A": lambda root: _replace_in_file(
            root / "jty-extensions" / "Dockerfile", "USER app", "USER root"
        ),
        "IMG-B": lambda root: _replace_in_file(
            root / "jty-extensions" / ".dockerignore", "__pycache__", "synthetic_removed"
        ),
        "IMG-C": lambda root: (root / "jty-extensions" / "config" / "semantic_catalog.yaml").unlink(),
        "CMP-A": lambda root: _replace_in_file(
            root / "deploy" / "docker-compose.jty.yml",
            "${JTY_EXTENSIONS_BIND_ADDR:-127.0.0.1}:${JTY_EXTENSIONS_PORT:-8090}:8090",
            "${JTY_EXTENSIONS_BIND_ADDR:-127.0.0.1}:${JTY_EXTENSIONS_PORT:-18090}:8090",
        ),
        "CMP-B": lambda root: _replace_in_file(
            root / "deploy" / "docker-compose.jty.yml",
            "      - ${BISHENG_SRC_DIR:-../bisheng/src/backend}/bisheng/citation/domain/services/citation_resolve_service.py:/app/bisheng/citation/domain/services/citation_resolve_service.py:ro\n",
            "",
        ),
        "CMP-C": lambda root: _replace_in_file(
            root / "deploy" / "docker-compose.jty.yml",
            "      jty-extensions:\n        condition: service_started\n",
            "",
        ),
        "ENV-A": lambda root: _append_to_file(
            root / "deploy" / "docker-compose.jty.yml",
            "\n# synthetic: ${JTY_SYNTHETIC_UNDEFINED_VARIABLE}\n",
        ),
        "ENV-B": lambda root: _replace_in_file(
            root / "deploy" / ".env.example",
            "BISHENG_BACKEND_IMAGE=cr.dataelem.com/dataelement/bisheng-backend:v3.0.2",
            "BISHENG_BACKEND_IMAGE=cr.dataelem.com/dataelement/bisheng-backend:v3.1.0",
        ),
        "APP-A": lambda root: _append_to_file(
            root / "deploy" / ".env.example",
            "# synthetic: 三个子目录各含 dist/。\n",
        ),
        "CI-A": lambda root: _replace_in_file(
            root / ".github" / "workflows" / "ci-security.yml",
            "pip install bandit==1.7.4 pbr pytest -r jty-extensions/requirements.txt",
            "pip install bandit==1.7.4 pbr pytest",
        ),
        "CI-B": lambda root: _replace_in_file(
            root / ".github" / "workflows" / "ci-image.yml",
            "  push:\n  pull_request:",
            "  push:",
        ),
        "FILE": _canary_file_violation,
        "PRODUCT-HISTORY": _canary_product_history_violation,
    }


def _canary_file_violation(root: Path) -> None:
    """FILE 分区 canary 合成违规：YAML 破损 + FILE-TRACKED-PRODUCTS 双触发。

    FILE-TRACKED-PRODUCTS 的违例形态是「_branch_products/ 下出现被 git 跟踪的
    路径」，故在临时副本内 git init 并把该目录下的合成文件加入索引（全部在
    系统临时目录的沙箱副本内操作，与本仓索引无关）。
    """
    _append_to_file(root / "deploy" / "synthetic_broken.yaml", "a: [1, 2\nb: {\n")
    products = root / "_branch_products"
    products.mkdir(parents=True, exist_ok=True)
    (products / "synthetic_tracked.txt").write_text("synthetic\n", encoding="utf-8")
    for argv in (
        ["git", "init", "-q"],
        ["git", "add", "--", "_branch_products/synthetic_tracked.txt"],
    ):
        proc = subprocess.run(argv, cwd=str(root), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"canary FILE-TRACKED-PRODUCTS 无法施加（{' '.join(argv)} 失败）: {proc.stderr.strip()}"
            )


def _canary_product_history_violation(root: Path) -> None:
    """PRODUCT-HISTORY 分区 canary 合成违规：合成 git 仓提交 `_branch_products/` 路径。

    在系统临时目录的沙箱副本内 ``git init`` 并把 ``_branch_products/leak.txt``
    （内容为可判别合成串，零真实密钥形态）真实 ``git commit`` 进历史 —— 分区判定
    基于全历史提交而非工作区现状，故必须走一次真实提交（非仅工作区放置）才能
    证明"历史泄漏可检出"。施加后先自证样本能命中（见本批日记 B7 记录）再纳入。
    """
    products = root / "_branch_products"
    products.mkdir(parents=True, exist_ok=True)
    (products / CANARY_PRODUCT_LEAK_NAME).write_text(
        "synthetic-history-leak-marker（可判别合成串，非任何真实凭据）\n",
        encoding="utf-8",
    )
    for argv in (
        ["git", "init", "-q"],
        ["git", "add", "--", "_branch_products/" + CANARY_PRODUCT_LEAK_NAME],
        [
            "git", "-c", "user.name=jty-synthetic-canary",
            "-c", "user.email=synthetic-canary@example.invalid",
            "commit", "-q", "-m", "synthetic: history leak probe",
        ],
    ):
        proc = subprocess.run(argv, cwd=str(root), capture_output=True, text=True, check=False)
        if proc.returncode != 0:
            raise RuntimeError(
                f"canary PRODUCT-HISTORY 无法施加（{' '.join(argv)} 失败）: {proc.stderr.strip()}"
            )


def _append_to_file(path: Path, text: str) -> None:
    with path.open("a", encoding="utf-8") as handle:
        handle.write(text)


def _replace_in_file(path: Path, old: str, new: str) -> None:
    content = path.read_text(encoding="utf-8")
    if old not in content:
        raise RuntimeError(f"canary 合成违规无法施加：{path} 中找不到片段 {old!r}")
    path.write_text(content.replace(old, new, 1), encoding="utf-8")


def _rmtree_force(path: Path) -> None:
    """Windows 安全删除：git 在本平台会给 ``.git/objects`` 松散对象文件加**只读**
    属性，裸 ``shutil.rmtree`` 对只读文件抛 ``PermissionError``（WinError 5）。

    该缺陷此前被隐藏顺序依赖掩盖：FILE 分区（旧注册表最后一项）的 canary 会
    ``git add`` 写入只读 blob，但循环在 FILE 轮后即结束、``rmtree(work)``
    不再执行；tempfile 自清理又自带只读重试。PRODUCT-HISTORY 分区（commit 会写
    更多只读对象）入表后，循环中的 ``rmtree(work)`` 必然踩中。此处失败时逐文件
    重置写权限位后重试（tempfile.TemporaryDirectory 内置重试的同款语义），
    顺带消除"FILE 必须是最后一个分区"的顺序依赖。
    """
    try:
        shutil.rmtree(path)
    except PermissionError:
        for item in path.rglob("*"):
            try:
                item.chmod(stat.S_IWRITE)
            except OSError:
                pass
        shutil.rmtree(path)


def run_canary(root: Path) -> int:
    """在系统临时目录用合成违规副本逐分区验证"都能失败"。"""
    mutations = _canary_mutations()
    missing: list[str] = []
    with tempfile.TemporaryDirectory(prefix="jty_deploy_contract_canary_") as tmp:
        snapshot = Path(tmp) / "snapshot"
        snapshot.mkdir(parents=True, exist_ok=True)
        for target in CANARY_COPY_TARGETS:
            source = root / target
            if not source.exists():
                continue
            if source.is_dir():
                shutil.copytree(source, snapshot / target)
            else:
                (snapshot / target).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, snapshot / target)
        work = Path(tmp) / "work"
        for name, checker in SECTION_CHECKS:
            if work.exists():
                _rmtree_force(work)
            shutil.copytree(snapshot, work)
            mutate = mutations.get(name)
            if mutate is None:
                missing.append(name)
                print(f"CANARY {name}：MISS（该分区未注册合成违规）")
                continue
            mutate(work)
            problems = checker(work)
            if problems:
                print(f"CANARY {name}：HIT（检出 {len(problems)} 项违例）")
                # 逐项打印命中明细，使输出直接指明命中的规则（如 FILE-TRACKED-PRODUCTS）
                for item in problems:
                    print(f"    - {item}")
            else:
                missing.append(name)
                print(f"CANARY {name}：MISS（合成违规未被检出 —— 空转分区，守卫失守）")
    if missing:
        print(f"CANARY FAIL：{len(missing)} 个分区无法检出违规：{missing}")
        return 2
    print("CANARY OK（全部分区均能在合成违规副本上失败 —— 守卫非空转）")
    # canary 的预期值：守卫自身在违规副本上必须失败 → 退出码 1
    return 1


# ---------------------------------------------------------------------------
# 入口
# ---------------------------------------------------------------------------
class _ArgumentParser(argparse.ArgumentParser):
    """参数错误统一以退出码 3 结束（契约 K13 规定）。"""

    def error(self, message: str) -> None:  # pragma: no cover - 参数错误路径
        self.print_usage(sys.stderr)
        print(f"参数错误：{message}", file=sys.stderr)
        raise SystemExit(3)


def main(argv: list[str] | None = None) -> int:
    parser = _ArgumentParser(
        prog="assert_deploy_contract.py",
        description="部署契约断言（依赖 / 镜像 / 编排 / 环境变量 / CI / 全仓 YAML）",
    )
    parser.add_argument(
        "--canary",
        action="store_true",
        help="非空转自证：在系统临时目录用合成违规副本逐分区验证守卫都能失败",
    )
    args = parser.parse_args(argv)
    if args.canary:
        return run_canary(REPO_ROOT)
    return run_checks(REPO_ROOT)


if __name__ == "__main__":
    raise SystemExit(main())
