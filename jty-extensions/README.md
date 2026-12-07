# jty-extensions —— 自研 FastAPI 扩展服务

四川省交通勘察设计研究院 · 智汇交通 AI 平台。Phase 1A 交付 **jty-model-proxy**
（CLAUDE.md 第 2 节红线 8：蜀道云控 DeepSeek Flash 模型接入代理）；
后续批次依次叠加知识库 PDF 流水线、问数 AST 门禁、运营审计视图与成员管理接口。

## 模块结构

```
jty-extensions/
├── app/
│   ├── __init__.py          # 包说明与运行方式
│   ├── main.py              # FastAPI 入口（import 即 Fail-Closed 配置校验）
│   ├── jty_model_proxy.py   # 核心逻辑：UNSUPPORTED_PARAMS 剔除纯函数 / 双 Profile / 上游客户端 / 配置加载
│   ├── jty_usage_log.py     # Token 用量落账：UsageLogSink 协议 / InMemorySink / 异步封装
│   ├── core/auth.py         # JWT 验签与角色校验（请求时 Fail-Closed）
│   ├── kb_sync/             # 知识库 SSE 实时同步（broker / events）
│   ├── pdf_pipeline/        # 三级 PDF 流水线（路由 / 分块 / 适配器）
│   ├── routers/             # smart_query / audit_views / kb_sync / pdf_pipeline / admin_members
│   └── services/            # sql_security_gate / member_backend / member_import
├── config/
│   └── semantic_catalog.yaml # 问数语义口径（红线 6；镜像内必须与 app/ 同级）
├── requirements.txt         # 运行时依赖锁定（**单一真源**，镜像与 CI 共用）
├── Dockerfile               # 容器镜像定义（python:3.11-slim-bookworm，非 root）
├── .dockerignore            # 构建上下文排除清单
├── .env.example             # 环境变量占位样例（纯占位符，红线 7）
└── README.md                # 本文件
```

## 环境变量（缺任一关键变量即启动失败 —— Fail-Closed，红线 7）

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `JTY_MODEL_UPSTREAM_BASE_URL` | 是 | 上游基址（如 `https://host/v1`，末尾斜杠自动去除） |
| `JTY_MODEL_API_KEY` | 是 | 上游密钥；仅驻内存，绝不入日志/入库（红线 7） |
| `JTY_MODEL_UPSTREAM_PROFILE` | 是 | 上游协议形态：`responses`（蜀道云控 DeepSeek Flash 当前形态）或 `chat_completions` |
| `JTY_MODEL_TIMEOUT_SECONDS` | 否 | 上游超时秒数，默认 60；非法值同样 Fail-Closed |
| `BISHENG_JWT_SECRET` | 否（生产必填） | 与基座后端同源的登录态签名密钥；请求验签时缺失即 Fail-Closed |
| `BISHENG_JWT_ALG` | 否 | 签名算法，默认 `HS256`（与基座后端一致） |
| `JTY_MEMBER_BACKEND_BASE_URL` | 否 | 成员管理后端代理的基座地址；未配置时成员接口 Fail-Closed 返回 503 |
| `JTY_MEMBER_BACKEND_TOKEN` | 否 | 成员管理后端代理的服务令牌；未配置时同上 |

容器化部署时这 8 个变量由 `deploy/docker-compose.jty.yml` 的 `jty-extensions`
服务从 `deploy/.env` 注入；**镜像内不含任何 .env 文件**。


## 端点

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| POST | `/v1/chat/completions` | chat/completions 形态入口；转发前统一剔除 4 个不支持参数 |
| POST | `/v1/responses` | responses 形态入口（同上）；与上游 Profile 不一致的请求一律 400 Fail-Closed |
| GET | `/healthz` | 存活探针（只回显 status/profile，绝不回显密钥与上游地址） |

自动剔除参数（红线 8）：`UNSUPPORTED_PARAMS = {temperature, top_p, max_output_tokens, max_tokens}`，
顶层与任意嵌套层（含 messages 列表元素）均剔除，剔除路径经响应头 `X-JTY-Stripped-Params` 回显（仅参数名）。

## 客户端元信息头（用量落账归因，网关/调用方注入）

| 头 | 缺省 | 说明 |
| --- | --- | --- |
| `X-JTY-Client-Type` | `web` | 取值必须是 `web` / `desktop_chat` / `desktop_work` / `smart_query`，非法值 400 |
| `X-JTY-User-Id` | `unknown` | 用户标识 |
| `X-JTY-Dept-Id` | `unknown` | 部门标识 |

Token 用量经 FastAPI BackgroundTasks 异步落账（响应返回后执行，不阻塞主链路），
落账目标表 `jty_llm_usage_log`（DDL 见 `deploy/sql/01_jty_llm_usage_log.sql`）。

## 运行与测试

```bash
# 运行（在 jty-extensions/ 目录下，环境变量先注入）
uvicorn app.main:app --host 127.0.0.1 --port 8090

# 单测（仓库根目录；httpx.MockTransport 本地模拟上游，绝不触网）
pytest tests/test_jty_model_proxy.py -q
```

> 端口口径更正：容器与 compose 统一使用 **8090**（`deploy/nginx/jty-ai.conf`
> 的 `upstream jty_extensions` 指向 `jty-extensions:8090`）。本地裸跑可自行换端口，
> 但不得改容器端口契约。

模块亦可平铺导入（验收 A2）：`sys.path.insert(0, 'jty-extensions/app')` 后
`import jty_model_proxy`。

## 镜像构建与部署

### 构建

```bash
# 构建（依赖清单为单一真源 jty-extensions/requirements.txt）
docker build -t jty-extensions:local ./jty-extensions
```

镜像口径：`python:3.11-slim-bookworm` 基础镜像（禁 `latest`）、非 root 运行
（`USER app`）、`WORKDIR /srv/jty-extensions`（保持 `app/` 与 `config/` 同级布局，
问数语义口径文件 `config/semantic_catalog.yaml` 的相对定位依赖该布局，红线 6）。

### 启用 profile

`jty-extensions` 服务挂在 `profiles: ["jty-extensions"]` 上，**默认不随基座启动**：

```bash
# 启动（先落补丁，再起 compose）
python scripts/bisheng_patches.py apply --clone bisheng
docker compose -f deploy/docker-compose.jty.yml --profile jty-extensions up -d
```

### 必填环境变量（由 `deploy/.env` 提供，compose 注入容器）

| 变量 | 必填 | 说明 |
| --- | --- | --- |
| `JTY_MODEL_UPSTREAM_BASE_URL` | 是 | 上游基址；缺失即 compose 报错拒绝启动 |
| `JTY_MODEL_API_KEY` | 是 | 上游密钥；缺失即 compose 报错拒绝启动 |
| `JTY_MODEL_UPSTREAM_PROFILE` | 否 | 默认 `responses` |
| `JTY_MODEL_TIMEOUT_SECONDS` | 否 | 默认 `60` |
| `BISHENG_JWT_SECRET` | 是 | 与基座后端同一密钥；缺失即 compose 报错拒绝启动 |
| `BISHENG_JWT_ALG` | 否 | 默认 `HS256` |
| `JTY_MEMBER_BACKEND_BASE_URL` | 否 | 可空；未配置时成员接口 Fail-Closed 返回 503 |
| `JTY_MEMBER_BACKEND_TOKEN` | 否 | 可空；同上 |
| `JTY_DISABLE_WEB_BUILTIN_SKILLS` | 否 | 默认 `true`（红线 3 第 ③ 层，容器内同样封堵） |

### 健康探针

`GET /healthz` 返回 `{"status":"ok","profile":"<上游形态>"}`（只回显非敏感字段）。
compose 的 healthcheck 用镜像内 python 标准库 `urllib` 探
`http://127.0.0.1:8090/healthz`（镜像内无 curl）：`start_period 20s / interval 30s /
timeout 10s / retries 3`。

### 单 worker 口径

镜像 `CMD` 固定 `--workers 1`：当前 Token 用量落账为进程内实现，多 worker 会把
计量口径割裂成多份。扩缩容前必须先把用量落账改为共享存储。

### 重依赖不进核心镜像

PDF 三级流水线里 **docling** 与 **paddleocr** 属 GB 级重依赖，**不进核心镜像**；
核心镜像只带数字版一级解析所需的 `pypdfium2`（Apache-2.0/BSD-3，宪法红线 2
点名许可）。`docling` / `paddleocr` 的延迟导入路径在 `app/pdf_pipeline/adapters.py`
内，缺包时对应能力不可用，部署前需另行规划独立解析镜像。

### 证据分层（如实说明）

* 本机（开发机）**只做了 Python 3.11 干净环境的等价验证**：
  `scripts/ci_local_replay.py --smoke` 在临时 venv 内按 CI 清单安装依赖、
  跑 bandit 与 pytest，并以合成环境拉起应用验证 Fail-Closed 与 `/healthz`。
* **本机没有 Docker**，因此镜像**未经真实构建**；真实构建与冒烟以推送后
  `.github/workflows/ci-image.yml`（`docker build` + Fail-Closed 负向 + 健康探针
  冒烟）的结果为准。
* 部署契约（依赖钉版 / 镜像定义 / 编排实配 / 环境变量模板 / CI 工作流 /
  全仓 YAML 可解析）由 `scripts/assert_deploy_contract.py` 断言，
  `--canary` 模式验证各分区在合成违规副本上都能失败（守卫非空转）。

## Phase 1C 待办

- MySQL Sink 实装（替换 InMemorySink，写入 `jty_llm_usage_log`）；
- SSE 流式响应的 Token 分片聚合计量（当前流式请求透传但按 0 Token 计量）；
- `chat_completions` ↔ `responses` 跨协议形态自动转换（当前形态不一致即 400 Fail-Closed，
  转换规格须按蜀道云控实测文档实现）；
- 真实上游联调与计量误差 <1% 的运行时验证。
