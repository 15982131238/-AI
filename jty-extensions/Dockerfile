# =============================================================================
# jty-extensions 容器镜像定义（批次 20261207-2103-launch-blockers · 分支 B · 契约 K8）
# ----------------------------------------------------------------------------
# 依据：
#   - CLAUDE.md 第 2 节红线 7（仓库零密钥：镜像内不得含任何密钥/真实地址）
#   - CLAUDE.md 第 2 节红线 8（模型代理只读既有 JTY_MODEL_* 配置，不改逻辑）
#   - 契约 K8（基础镜像固定 / 非 root / 单一依赖真源 / 禁 ADD <url>）
# 纪律：
#   1. 基础镜像用 ARG 固定为 python:3.11-slim-bookworm（禁 latest、禁 beta 形态）；
#   2. 依赖安装行只允许 `pip install -r requirements.txt`（单一真源，禁止另写清单）；
#   3. 禁 `ADD <url>`（远端内容不可审计、不可复现）；
#   4. 禁在镜像内写入任何密钥/真实内网地址——运行期配置一律由 compose 环境变量注入。
# =============================================================================

# 基础镜像（可由构建参数覆盖，但默认必须锁死具体版本，禁 latest）
ARG BASE_IMAGE=python:3.11-slim-bookworm
FROM ${BASE_IMAGE}

# 运行时环境：字节码不落盘（镜像只读友好）、日志不缓冲、UTF-8 强制、pip 静默
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONUTF8=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# 工作目录：<WORKDIR>/app 与 <WORKDIR>/config 的相对布局必须保持
# （app/routers/smart_query.py 以 parents[2] 定位 ../config/semantic_catalog.yaml，
#  布局变动会直接导致问数语义口径文件定位失败 —— 红线 6）
WORKDIR /srv/jty-extensions

# 依赖层优先：requirements.txt 不变时该层命中构建缓存
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# 应用源码与配置（配置含语义口径文件，红线 6）
COPY app ./app
COPY config ./config

# 非 root 运行（红线 7：容器内不持任何写权限根身份）
RUN groupadd --system app \
    && useradd --system --gid app --home /srv/jty-extensions app \
    && chown -R app:app /srv/jty-extensions
USER app

# 端口契约 8090（deploy/nginx/jty-ai.conf:19 upstream jty_extensions 指向 jty-extensions:8090）
EXPOSE 8090

# 单 worker 口径：用量落账与 Token 计量在本批为进程内实现，多 worker 会割裂统计口径
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8090", "--workers", "1"]
