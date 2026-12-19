# deploy/README.md —— 交勘院智汇交通 AI 平台 · 部署手册（批次 20261210-2100-deploy-smoke · 分支 D）

> 本文是部署机上的**可照做步骤**。路由规则的唯一真源是 `deploy/nginx/jty-ai.conf`；
> 编排真源是 `deploy/docker-compose.jty.yml`；配置项占位符的唯一真源是 `deploy/.env.example`。
> 全文不含任何真实内网 IP / 域名 / 密钥（红线 7），一律 `<占位符>` 形态，部署时按实际环境替换。

## 0. 组件一览

| 组件 | 编排服务名 | 说明 |
|---|---|---|
| 统一入口网关 | `jty-gateway` | Nginx，加载 `deploy/nginx/nginx.conf` + `deploy/nginx/jty-ai.conf`，对外唯一入口 |
| BISHENG 基座后端 | `bisheng-backend` | v3.0.2（锁定 `81071da`），含 CVE 补丁只读挂载 |
| BISHENG 基座前端容器 | `bisheng-frontend` | 基座自带 |
| 自研扩展服务 | `jty-extensions` | FastAPI :8090（**只绑回环**，经网关 `/ext-api/` 访问） |
| 三个自研前端 | —（静态托管于网关） | 构建产物落 `deploy/apps-dist/<应用名>/` |

## 1. 前置条件

1. **Docker**（含 compose 插件）已安装并可运行容器；部署机已获得本仓库代码与 `bisheng` 基座 clone（v3.0.2 = `81071da`，获取方式见 `bisheng-patches/README.md` §2）。
2. **证书放置**（J11 登记）：`deploy/nginx/jty-ai.conf` 的 `listen 443 ssl` 依赖证书与私钥两个文件，**文件不入库**（红线 7），宿主目录经编排变量 `JTY_GATEWAY_TLS_CERT_DIR` 指定，容器内挂载为 `/etc/nginx/jty-tls/`（只读）。目录内需有：
   - `tls-cert.pem` —— 证书链；
   - `tls-key.pem` —— 私钥。
   两种来源二选一：
   - **企业内网证书**：向院内证书管理方申请签发，把证书链与私钥文件放入 `<证书宿主目录>`；
   - **部署机自签**（仅内网试用）：`openssl req -x509 -newkey rsa:2048 -nodes -days 365 -keyout <证书宿主目录>/tls-key.pem -out <证书宿主目录>/tls-cert.pem -subj "/CN=<网关域名>"`。
   自签证书会被浏览器告警、冒烟脚本默认也会校验失败——自签场景给冒烟脚本加 `--insecure`（见 §7）。
3. **Python ≥ 3.11**（冒烟脚本与补丁门禁工具均为纯标准库，无需 pip 安装）。

## 2. `.env` 准备

```bash
cp deploy/.env.example deploy/.env
# 逐项填写 deploy/.env 中所有 changeme-* / 占位值：
#   BISHENG_JWT_SECRET     必须 64 位高熵随机串（缺失或长度不符时扩展服务启动即失败）
#   JTY_MODEL_*            模型代理上游（占位：<上游地址> / <上游凭据>）
#   JTY_GATEWAY_PORT       对外端口（默认 443）
#   JTY_GATEWAY_TLS_CERT_DIR   证书宿主目录（§1.2）
#   JTY_EXTENSIONS_BIND_ADDR   保持默认 127.0.0.1（扩展服务只绑回环，红线要求）
#   其余 JTY_* / BISHENG_* 按 deploy/.env.example 注释逐项确认
```

核验：`python scripts/phase0_audit.py --env-example deploy/.env.example --strict` 退出码 0
（该命令审计样例文件；对已填写的 `deploy/.env` 由人工核对同样的键集合，**严禁把真实值提交回仓库**）。

## 3. 三个自研前端构建产物（生成 `deploy/apps-dist/<应用名>/`）

```bash
# 每个应用先装依赖再构建（构建产物不入库，.gitignore 已登记 deploy/apps-dist/）
npm --prefix apps/smart-query-ui install && npm --prefix apps/smart-query-ui run build
npm --prefix apps/member-admin-ui install && npm --prefix apps/member-admin-ui run build
npm --prefix apps/ops-dashboard-ui install && npm --prefix apps/ops-dashboard-ui run build
```

构建完成后确认目录形态：

```bash
ls deploy/apps-dist/smart-query deploy/apps-dist/member-admin deploy/apps-dist/ops-dashboard
# 每个目录下应有 index.html 与 assets/
```

编排变量 `JTY_APPS_DIST_DIR`（默认 `./apps-dist`，相对 `deploy/`）把该目录整体挂载进网关容器。

产物目录形态以 `deploy/nginx/jty-ai.conf` 的 alias 与 `scripts/assert_nginx_40301.py` 的 NG-21 为准（直出，无 dist 层）。

## 4. 基座双前端构建产物

网关从宿主机挂载基座 client / platform 的构建目录（编排变量 `BISHENG_CLIENT_BUILD_DIR` /
`BISHENG_PLATFORM_BUILD_DIR`，默认指向 `../bisheng/src/frontend/{client,platform}/build`）。
按上游构建文档生成两份 build 目录；client 构建需以 `/workspace` 为基路径（上游
`client/vite.config.ts` 既有配置，`jty-ai.conf` 第 1b 节即按此托管）。

## 5. 部署验证第一步：`nginx -t` 语法检查（启动任何服务之前，强制）

```bash
cd deploy
docker compose -f docker-compose.jty.yml run --no-deps --rm jty-gateway nginx -t
# 期望输出包含：syntax is ok 与 test is successful；退出码 0 才允许继续
```

说明：该命令以**与正式启动完全相同的挂载**（主配置、路由配置、证书目录）起一个一次性
容器跑 `nginx -t` 后即删除。任何语法错误、证书文件缺失都会在这里暴露，而不是让网关
容器启动即崩、反复重启。**此步不过，禁止 `up -d`，严禁绕过。**

## 6. 基座补丁（顺序与门禁，见 `bisheng-patches/README.md` §2/§3）

```bash
python scripts/bisheng_patches.py check  --clone <基座clone目录>
python scripts/bisheng_patches.py apply  --clone <基座clone目录>
python scripts/bisheng_patches.py verify --clone <基座clone目录>
# verify 必须输出 CVE_PASS=3/3 与 RESULT: PASS，退出码 0 才继续
```

## 7. 编排启动与冒烟

```bash
cd deploy
docker compose -f docker-compose.jty.yml up -d
docker compose -f docker-compose.jty.yml ps        # 全部服务 Up / healthy
```

等待健康检查就绪（bisheng-backend 与 jty-extensions 自带 healthcheck），然后跑部署冒烟：

```bash
# 先备好两枚合成登录态（来自基座账号系统的真实登录态，经环境变量注入，严禁写进任何文件）
export JTY_SMOKE_TOKEN_ADMIN="<管理员登录态JWT>"
export JTY_SMOKE_TOKEN_EMPLOYEE="<普通员工登录态JWT>"

python scripts/deploy_smoke.py \
  --base-url "https://<网关域名或地址>:<JTY_GATEWAY_PORT>" \
  --timeout 10 \
  --json <留档路径>/deploy_smoke_<日期>.json
# 期望：16 项全部「通过」，冒烟结论 PASS，退出码 0
# 自签证书场景追加 --insecure
```

脚本覆盖计划书 §4.2 冒烟清单的 S1-1~S1-9、S2-1~S2-6、S4-3 共 16 个 HTTP 可脚本化项；
结果 JSON 含每项 `{name, title, passed, reason}` 与总 `verdict`，作为部署留档。
任一项失败退出码 1，处置见 §9。

## 8. 人工验收清单（脚本覆盖不了的部分，逐项留档）

以下三项需要真实浏览器，逐页面人工执行（页面 = 工作台 `/`、管理后台 `/platform/`、
`/apps/smart-query/`、`/apps/ops-dashboard/`、`/apps/member-admin/`）：

| # | 检查项 | 合格判据 |
|---|---|---|
| S3 | 按钮逐个点击 | 成员管理 19 项 / 审计看板 6 项 / 问数页 4 项，行为与计划书 §4.2 S3 清单逐条一致（筛选、弹窗开合、导入三步、口令显示、分页、导出、清空等） |
| S4-1 | 浏览器控制台 0 Error | 每个页面打开后控制台无任何 Error 级条目（Warning 允许） |
| S4-2 | 每个页面无横向滚动条 | 常见分辨率（1920×1080 / 1366×768）下页面主体不出横向滚动条 |

另：`bisheng-patches/README.md` §3 的部署期实测清单（容器内补丁落地计数、双账号越权
实测、三 CVE 终态确认）属**上线验收必做**，与本文档并行执行、逐项留档。

## 9. 失败处置指引

| 现象 | 首查 | 处置 |
|---|---|---|
| `nginx -t` 报证书相关错误 | §1.2 | 确认 `<证书宿主目录>` 内两文件名与权限（容器内只读挂载路径 `/etc/nginx/jty-tls/`） |
| `nginx -t` 语法错误 | `deploy/nginx/jty-ai.conf` | 以仓库版本为准恢复，禁止手改网关容器内配置 |
| 冒烟 S1-3/4/5 资产 404 | §3/§4 | 确认 `deploy/apps-dist/<应用名>/` 与基座 build 目录已生成且路径与编排变量一致 |
| 冒烟 S1-6 有探针未 403(40301) | `jty-ai.conf` 拦截块 | **安全缺口**，立即停线比对拦截正则与探针路径（2 前缀 × 4 类） |
| 冒烟 S1-7 失败 | `jty-extensions` | `docker compose logs jty-extensions`；多为 `BISHENG_JWT_SECRET` 缺失或非 64 位 |
| 冒烟 S1-8 失败 | `bisheng-backend` | 网关到基座后端的转发链路（服务未就绪 / 端口不通） |
| 冒烟 S1-9 报端口暴露 | 编排 `JTY_EXTENSIONS_BIND_ADDR` | 必须 `127.0.0.1`；查出谁改了绑定立即回退 |
| 冒烟 S2 系列状态码不符 | 令牌与环境 | 确认两枚令牌有效、角色正确（管理员 / 普通员工），且未过期 |
| 冒烟连不上（全部连接失败） | 网关本身 | `docker compose ps` 网关状态 + `--base-url` 拼写（含端口与协议） |
| 全部通过但页面异常 | §8 人工清单 | 按页面记录控制台报错与复现步骤，回到对应前端工程修复后重新构建 |

## 10. 红线对照（部署期同样生效）

- 仓库与部署配置**零密钥**：真实值只存在于部署机 `.env` 与运行时环境；任何密钥不得回写仓库。
- 扩展服务只绑回环（`JTY_EXTENSIONS_BIND_ADDR=127.0.0.1`）；对外只暴露网关一个入口。
- Web 端技能执行面三层封堵缺一不可（RBAC / Nginx 40301 / `JTY_DISABLE_WEB_BUILTIN_SKILLS=true`）。
- 基座锁定 v3.0.2（`81071da`），补丁与核验按 `bisheng-patches/README.md` 顺序强制执行。
