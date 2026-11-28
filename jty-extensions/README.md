# jty-extensions —— 自研 FastAPI 扩展服务

四川省交通勘察设计研究院 · 智汇交通 AI 平台。Phase 1A 交付 **jty-model-proxy**
（CLAUDE.md 第 2 节红线 8：蜀道云控 DeepSeek Flash 模型接入代理）。

## 模块结构

```
jty-extensions/
├── app/
│   ├── __init__.py          # 包说明与运行方式
│   ├── main.py              # FastAPI 入口（import 即 Fail-Closed 配置校验）
│   ├── jty_model_proxy.py   # 核心逻辑：UNSUPPORTED_PARAMS 剔除纯函数 / 双 Profile / 上游客户端 / 配置加载
│   └── jty_usage_log.py     # Token 用量落账：UsageLogSink 协议 / InMemorySink / 异步封装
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
uvicorn app.main:app --host 127.0.0.1 --port 8000

# 单测（仓库根目录；httpx.MockTransport 本地模拟上游，绝不触网）
pytest tests/test_jty_model_proxy.py -q
```

模块亦可平铺导入（验收 A2）：`sys.path.insert(0, 'jty-extensions/app')` 后
`import jty_model_proxy`。

## Phase 1C 待办

- MySQL Sink 实装（替换 InMemorySink，写入 `jty_llm_usage_log`）；
- SSE 流式响应的 Token 分片聚合计量（当前流式请求透传但按 0 Token 计量）；
- `chat_completions` ↔ `responses` 跨协议形态自动转换（当前形态不一致即 400 Fail-Closed，
  转换规格须按蜀道云控实测文档实现）；
- 真实上游联调与计量误差 <1% 的运行时验证。
