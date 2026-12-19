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
│   ├── local_sim.py         # 本机模拟启动入口（仅 JTY_LOCAL_SIM=1 时生效；见「本机模拟启动与冒烟」）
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

## 本机模拟启动与冒烟

扩展服务默认不带任何业务数据：成员接口依赖外部账号后端，未接入时一律返回 503；
审计看板依赖只读数据源，未接入时同样返回 503。要在本机把服务**真实启动并逐个访问
对外接口**，用下面这套模拟环境（批次 20261210-2100-deploy-smoke）。

| 文件 | 作用 |
| --- | --- |
| `app/local_sim.py` | 模拟启动入口（新增模块，不改动 `main.py` 等既有文件）。加载无副作用；应用由工厂函数 `build_sim_app()` 按需构造 |
| `scripts/member_backend_sim.py` | 模拟账号后端（合成数据，只监听 `127.0.0.1`） |
| `scripts/smoke_ext_api.py` | 对外接口冒烟（逐项输出通过 / 失败与原因） |
| `scripts/run_local_smoke.py` | 一键启动；`--check` 启动后自动跑冒烟 |
| `scripts/check_ext_only_new.py` | 守卫：`app/` 下只允许新增文件 |

### 一键启动

在仓库根目录执行：

```bash
# 常驻：启动模拟账号后端与扩展服务（模拟模式），打印入口地址，Ctrl+C 停止
python scripts/run_local_smoke.py

# 检查：启动 → 自动跑冒烟 → 关闭；退出码 0 表示冒烟全部通过
python scripts/run_local_smoke.py --check

# 额外拉起网关模拟器（scripts/gateway_sim.py 由另一分支提供；文件不存在时给出提示并退出）
python scripts/run_local_smoke.py --check --with-gateway
```

默认端口：扩展服务 `8090`、模拟账号后端 `8091`（与容器端口口径一致）。端口被占时启动前
即报错，可用 `--ext-port` / `--member-port` 更换。

### 模拟模式的生效条件

模拟入口是 `app/local_sim.py`，与生产入口 `app.main:app` 是两个模块：

- **加载 `local_sim` 没有任何副作用**：不读环境变量、不导入应用入口、不构造应用、不启动任何东西。
  所以无论怎样加载它（`import app.local_sim`，或被测试按文件路径单独加载），都不需要预先设置
  环境变量，结果也与加载顺序无关；
- 应用由**显式的工厂函数** `build_sim_app()` 按需构造，开关与模拟账号后端地址由调用方给出；
- **仅当环境变量 `JTY_LOCAL_SIM=1` 时生效**；取其它值或未设置时工厂拒绝构造——
  **不会**静默退回生产形态；
- 模拟模式**不绕过**既有 Fail-Closed：模型代理的三个必填变量缺失时，模拟入口同样启动失败；
- 模拟模式只做三处注入，不改任何既有逻辑：

  | 注入点 | 模拟实现 | 说明 |
  | --- | --- | --- |
  | `app.state.member_backend` | `HttpMemberBackend` | 经 HTTP 调用本机模拟账号后端，实现成员 seam 协议的全部 12 个方法 |
  | `app.state.member_audit_sink` | 内存列表 | 成员写操作的六键审计记录，不写文件、不打日志 |
  | `app.state.audit_view_fetcher` | 合成数据函数 | 四个审计只读视图的编造数据 |

- 角色**不**经身份复核 seam，直接取自登录令牌里的 `roles` 声明（与既有单测口径一致）；
- 模拟账号后端地址取自 `JTY_LOCAL_MEMBER_BACKEND_URL`，**只接受回环地址**
  （`http://127.0.0.1:<端口>`），其它主机一律拒绝构造。

**不设开关时拒绝启动。** 未设 `JTY_LOCAL_SIM`（或取值不为 `1`）时，模拟入口**不会启动**：
uvicorn 在绑定端口之前退出（退出码 3），输出一行中文说明
（`模拟入口未启用：需要环境变量 JTY_LOCAL_SIM=1（当前未设置）；生产入口为 app.main:app，…`），
**不监听任何端口**。开关为 `1` 但模型变量缺失时同理，也是在绑定端口之前退出——
不会出现「端口在监听、请求全部 500」的空壳服务。

### 手动启动（需要单独观察某个进程时）

日常请用上一节的一键脚本。手动启动时，密钥一律在**运行期**生成，只放在当前终端会话的环境变量里；
下面的三步在同一个终端会话中执行（bash / Git Bash）：

```bash
# 0) 在运行期生成两个密钥类变量（只存在于本会话的环境变量里；不要写进命令历史或仓库）
export BISHENG_JWT_SECRET="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export JTY_MODEL_API_KEY="$(python -c 'import secrets; print(secrets.token_hex(24))')"

# 1) 模拟账号后端
python scripts/member_backend_sim.py --port 8091

# 2) 扩展服务（模拟模式）。三个 JTY_MODEL_* 变量缺一即启动失败；BISHENG_JWT_SECRET 必须 64 位
cd jty-extensions
JTY_LOCAL_SIM=1 JTY_LOCAL_MEMBER_BACKEND_URL=http://127.0.0.1:8091 \
JTY_MODEL_UPSTREAM_BASE_URL=https://example.invalid/v1 \
JTY_MODEL_UPSTREAM_PROFILE=responses \
python -m uvicorn app.local_sim:app --host 127.0.0.1 --port 8090
```

`uvicorn app.local_sim:app` 是**惰性入口**：加载模块时不构造应用，uvicorn 启动进入 lifespan 时才调用
工厂。等价的显式写法是 `python -m uvicorn --factory app.local_sim:build_sim_app --host 127.0.0.1 --port 8090`
（一键脚本内部用的就是它）。两种写法在开关未设时都拒绝启动、不监听端口；区别只在输出：惰性入口
给出一行中文说明并以退出码 3 退出，显式工厂写法则由工厂抛出异常、uvicorn 打印异常回溯并以退出码 1 退出。

### 接口冒烟

冒烟自己签发登录令牌，因此需要一个与服务相同的验签密钥，经环境变量 `JTY_SMOKE_JWT_SECRET` 传入。

**来源与用法：**

- **来源**：一键启动脚本 `scripts/run_local_smoke.py` 在**运行期**生成它（恰 64 位，每次启动重新
  生成）。同一个值交给双方——扩展服务进程的 `BISHENG_JWT_SECRET`，和冒烟脚本的
  `JTY_SMOKE_JWT_SECRET`；
- **用法**：只经环境变量传递，不进命令行参数（命令行会出现在进程列表里）；缺失或长度不是
  64 位时，冒烟以退出码 2 结束，且不回显密钥；
- **不在任何地方写死**：仓库里没有它的字面值，冒烟脚本自己不生成、不打印、不保存密钥。

```bash
# 推荐：一键脚本在运行期生成密钥，并同时交给扩展服务与冒烟脚本
python scripts/run_local_smoke.py --check

# 手动：服务已启动时，用与服务的 BISHENG_JWT_SECRET 相同的值（上一节在同一会话里生成的那个）
JTY_SMOKE_JWT_SECRET="$BISHENG_JWT_SECRET" python scripts/smoke_ext_api.py --ext http://127.0.0.1:8090
```

冒烟覆盖：健康检查；未登录访问各受保护接口得到 401；普通员工身份访问管理员接口得到 403；
管理员身份访问成员列表与元数据；伪造 / 篡改 / 乱串令牌得到 401；问数校验对合法语句通过、
对违规语句拦截；成员新建、修改、启停、重置密码、导入预检、导入确认各调用一次；
知识库按页路由与分块。

退出码：`0` 全部通过；`1` 有检查项失败；`2` 服务连不上、验签密钥缺失或长度不合法。
**服务连不上时不会空转通过**，并以非 0 退出说明原因。目标地址只接受 `http` / `https`
（`--ext` 是命令行传入的外部输入，`file:` 等其它协议一律拒绝）。

**对端返回畸形响应时**（状态行非法、`Content-Length` 与实际不符、响应体不是 JSON 等），冒烟同样把
它记为「检查失败」，写明是哪一组、哪个请求、什么原因，以非 0 退出，不输出未处理的回溯；
连健康探针都拿不到完整响应时按「服务连不上」处理，不执行任何检查项。

两点如实说明：

- 冒烟**不向**模型代理两端点（`/v1/chat/completions`、`/v1/responses`）发请求，只核对它们
  存在于路由表——这两个端点会真实转发上游，本机模拟环境不产生任何模型调用。因此这两个
  端点没有本机冒烟证据，留待真实模型联调时验证；
- 冒烟对「未登录 / 普通员工身份」的探测会带上形态合法的请求体。成员写端点的鉴权依赖与
  请求体依赖是并列声明的，不带请求体时可能先得到 422（请求内容为空）而不是 401 / 403。

### 数据与安全边界

- 模拟数据全部是**合成数据**：姓名、手机号、部门名、邮箱均为编造；数据只驻内存，进程
  退出即消失；手机号在成员列表接口按既有规则脱敏后才对外返回；
- 模拟账号后端只监听 `127.0.0.1`，不提供绑定其它地址的参数；
- 模拟环境用到的密钥（验签密钥、模型代理密钥）一律在**运行期随机生成**，只写入子进程
  环境变量，不落盘、不打印；源码中不含任何密钥；
- 模型上游地址使用保留域占位（`example.invalid`），请求发不出去。

### 只允许新增文件

`app/` 目录下的既有文件不得修改（契约 K9）。守卫脚本从标准输入读取路径列表，发现
「基线提交中已存在的 `app/` 文件」即以非 0 退出：

```bash
git diff --name-only <基线提交> -- jty-extensions/app | python scripts/check_ext_only_new.py
```

该命令的输出不含未跟踪的新文件，因此它证明的是「没有既有文件被修改或删除」；
「新增文件都落在允许的位置」需另由 `git status` 核对。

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
