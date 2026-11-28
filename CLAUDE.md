# CLAUDE.md —— 项目总宪法（四川省交通勘察设计研究院 · 智汇交通 AI 平台）

> 本文件是本项目**最高权威规范**。所有 AI 成员（总控、分支执行员、高阶攻坚员、分支验收员、集成汇总员、代码评审员、终审与审计员）与所有提交必须逐条遵守。
> 冲突裁决顺序：本文件 > `docs/ui-spec.md` > `docs/交通院企业AI平台实施方案.md`（实施细节参考）> `docs/多智能体工厂配置方案.md`（工作流机制）。

## 0. 项目定位

- 目标：交勘院企业级 AI 平台。路线 A = **BISHENG v3.0.2 开源基座 + 自研扩展服务 jty-extensions（FastAPI）+ Nginx 同域统一入口**。
- 一期（Web 端）：蓝白配色工作台、对标乐享的高精度 PDF 红框溯源知识库、领导专属安全问数、只读运营审计看板。
- 二期（桌面端）：基于 MIT 开源 bisheng-desktop 定制（`desktop-custom/`），本地技能沙箱执行、内网差分更新、离线规范包同步。
- GitHub 远端：https://github.com/15982131238/-AI （本地仓库根 = 本目录，主干 `main`）。推送前必须走第 5 节门禁。
- 开发模式：**多智能体闭环、分 6 批次渐进交付，严禁一次性全量开发**（批次表见第 4 节）。

## 1. 目录结构约定（所有产出必须放入对应目录，严禁散落仓库根目录）

```
E:\科研+论文\0.1、企业级AI\      ← 仓库根（对应 GitHub 15982131238/-AI）
├── CLAUDE.md                    # 本文件：项目总宪法
├── docs/                        # 全部规范与方案文档
│   ├── ui-spec.md               # 蓝白 UI 设计规范（与宪法同级强制）
│   ├── 交通院企业AI平台实施方案.md  # 总体实施方案（唯一权威细节来源）
│   └── 多智能体工厂配置方案.md      # Agent 分工、批次规划、日记体系
├── deploy/                      # docker-compose.jty.yml、nginx/jty-ai.conf、sql/ 视图、.env.example
├── scripts/                     # 运维与核验脚本（如 phase0_audit.py）
├── bisheng/                     # 【本地 clone，已 gitignore】BISHENG v3.0.2 上游源码，只读基座
├── bisheng-patches/             # 对上游的全部微调（补丁、jty-theme.css），git apply --check 验证
├── jty-extensions/              # 自研 FastAPI 扩展服务（模型代理 / PDF 流水线 / AST 门禁 / 技能分发 / 审计聚合）
│   └── app/core/auth.py · app/services/sql_security_gate.py · config/semantic_catalog.yaml
├── apps/                        # 同域扩展前端（统一栈：React+TS+Vite+Tailwind+ECharts，共享 jty-tokens.css）
│   ├── smart-query-ui/          # 领导安全问数（Nginx 路径 /apps/smart-query/）
│   ├── ops-dashboard-ui/        # 运营审计看板（Nginx 路径 /apps/ops-dashboard/）
│   └── jty-kb-drawer/           # 团队知识库抽屉组件
├── desktop-custom/              # 二期：bisheng-desktop(MIT) 定制（蓝白换肤、更新、技能同步）
├── tests/                       # 全部测试；数据 100% 脱敏合成（tests/fixtures/synthetic_*）
├── data/                        # 【gitignore】本地真实工程文档，永不入库
├── backups/                     # 【gitignore】本地备份，永不入库
└── .workflow/                   # 【gitignore】多智能体运行痕迹（日记/审计账本），只留本地
```

**BISHENG v3.0.2 源码获取**（上游已核验存在该 tag，commit `81071da`）：

```bash
git clone -b v3.0.2 --depth 1 https://github.com/dataelement/bisheng.git bisheng
# 或 zip：https://github.com/dataelement/bisheng/archive/refs/tags/v3.0.2.zip
```

## 2. 架构红线（违反任何一条 = 验收不合格，打回重做）

1. **基座版本**：锁定 BISHENG **v3.0.2 稳定版**；严禁 <3.0.0、严禁任何 beta、暂缓 v3.1.0-beta*（其迁移脚本不可回滚）。不魔改上游核心代码，所有微调收敛 `bisheng-patches/`。上线前专项核验三 CVE 防护状态：CVE-2026-130840（硬编码 JWT 密钥）、CVE-2026-135211（workflow 未鉴权 RCE）、CVE-2026-111363（file_bbox IDOR），Phase 0 要求 100% 阻断。
2. **PDF 解析许可**：严禁引入 MinerU、PyMuPDF、jina-ocr-v1 或任何 CC BY-NC / 非商用许可组件；必须采用纯 Apache-2.0 / MIT 的 **pypdfium2 + Docling + PaddleOCR（PP-StructureV3 + PP-OCRv6）+ OpenAI 兼容多模态（蜀道云控 DeepSeek Flash）三级按页路由**；PaddleOCR 容器强制 `numpy<2.0`。
3. **技能安全**：企业技能由管理员维护，员工仅可查看/下载，**仅限二期桌面端本地沙箱执行**。Web 端三层封堵：①RBAC 菜单剔除 ②Nginx 拦截 `^/api/v1/(linsight/tasks|linsight/skills|mcp/stdio|validate/code)` 返回 403 `{"status_code":40301,"status_message":"企业技能执行仅限桌面端本地沙箱调用，Web 端已禁用"}` ③后端 `JTY_DISABLE_WEB_BUILTIN_SKILLS=true` 禁内置技能播种。
4. **双前端铁律**：`src/frontend/client/` = React+Vite+**Recoil**+`~/api/*`+`useLocalize()`；`src/frontend/platform/` = React+Vite+**Zustand**+`@/controllers/API/*`+`useTranslation()`+`bs-ui`。**严禁混用状态管理与请求封装**。新建同域前端（`apps/*`）统一 React+TS+Vite+Tailwind+ECharts。
5. **组织与知识库**：单租户 `multi_tenant.enabled=false`；沿用"交通-agent"现有部门树，暂不做 HR 花名册。普通员工仅授 4 个菜单键 `workstation、home、knowledge_space、apps`（剔除 channel、subscription、linsight_task_mode、build、create_app、create_knowledge、evaluation、dataset、mark_task、mcp、tool）；管理员保留 admin、knowledge、model、board。知识库 SSE 实时同步（新文档 ≤5 秒目录可见）+ `source_locators` 红框溯源（bbox 归一化 0–1000，quote ≤300 字符）；普通员工仅查看/下载。
6. **问数与审计**：语义口径文件 `semantic_catalog.yaml`（version "2026.11"）+ **sqlglot AST 确定性门禁（Fail-Closed）**：仅单条 SELECT；禁 SELECT *（仅豁免 COUNT(*)）与 NATURAL JOIN；禁 Insert/Update/Delete/Drop/Create/Alter/Merge/CTE 隐藏写等全部写节点；物理表白名单；PII 列黑名单；危险函数拦截（sleep/benchmark/load_file/utl_file/xp_cmdshell/extractvalue 等）；RLS 部门行级原位改写；强制 LIMIT ≤500；10 秒查询超时 + 256KiB 响应封顶。看板只读视图（`v_jty_daily_chat_metrics` / `v_jty_dept_token_usage` / `v_jty_kb_asset_summary` / `v_jty_audit_events`）+ 只读账号 `jty_audit_ro` + Token 流水表 `jty_llm_usage_log`。
7. **仓库安全**：最终推送 GitHub，**严禁硬编码任何密钥/密码/真实内网 IP/真实工程 PDF、CAD/真实业务库数据**。所有配置走环境变量 + 纯占位符 `.env.example`（`BISHENG_JWT_SECRET` 必须 64 位高熵注入，jty-extensions 缺失即启动失败）。提交前必过 gitleaks；大文件 ≤2048KB；tests/ 一律脱敏合成数据。
8. **模型接入**：蜀道云控 DeepSeek Flash 走 OpenAI 兼容代理 `jty-model-proxy`；仅支持 `/v1/responses` 协议形态，`UNSUPPORTED_PARAMS = {temperature, top_p, max_output_tokens, max_tokens}` 必须自动剔除，零参数报错；Token 用量异步记入 `jty_llm_usage_log`（计量误差 <1%）。

## 3. UI 硬规则（完整规范见 docs/ui-spec.md）

色板锁定：主蓝 `#155EEF`（hover `#0E49C6`）、深海蓝顶栏 `#0D3B8E`、纯白画布 `#FFFFFF`、冰蓝辅助底 `#F4F7FC`、边框 `#E2E8F0`、主文 `#0F172A`、次文 `#475569`；红框/报错 `#D93025`、同步绿点 `#1E8E3E` 仅克制使用。**严禁渐变花哨卡片、深色霓虹风、色板外杂色**。普通员工视野下"上传/运行技能"控件必须物理不存在。点击引用角标 [1] 必须 1 秒内展开 PDF 对应页并绘红框。浏览器控制台 0 Error，页面无横向滚动条。

## 4. 多智能体工作流与批次约定

**7 角色闭环**（配置文件在工厂搭建批次创建，本机为 ZCode 环境，路径以实际配置为准，机制等同《多智能体工厂配置方案》）：

| 角色 | 职责 | 硬约束 |
|---|---|---|
| 总控（主会话 /workflow 技能） | 调查、拆解 2~6 个无文件重叠分支、派单、合流、状态流转 | **严禁手写业务代码**；派单必须显式携带红线、目录边界、接口契约 |
| 分支执行员 | 独立 Worktree 内编码 + 自测 | 交付 diary.md、assumptions.md、diff.patch；不越界改他分支文件 |
| 高阶攻坚员 | 仅在连续 2 次相同错误指纹时接管 | 深度复盘根因；再败输出《人工/跨模型接管包》并熔断 |
| 分支验收员 | 真实跑构建/单测/安全扫描 | **只读（无 Write/Edit 权限）**；仅认真实退出码 0；输出 verify_raw.log |
| 集成汇总员 | 接口对齐检查 + 集成分支合并 + 全量回归 | 输出 alignment_report.md、full_test_raw.log |
| 代码评审员 | 审计第 2 节全部红线 + UI 规范 | 只读；输出 code_review.md（P0/P1/P2 清单） |
| 终审与审计员 | 对照需求逐条签字 + 审计全部日记账本 | 只读；输出 final_audit.md、member_optimization.md |

**日记体系**：全部运行痕迹落 `.workflow/runs/<批次号>/`（00_hooks_audit.jsonl 机器账本、00_plan.md 总控日记、01_branches/<分支>/attempt-N_diary+assumptions+diff.patch、02_summary/、03_integration/、04_review/、05_final/）；`.workflow/` 已 gitignore，只留本地，不入库。

**打回与熔断**：不合格必须标注错误类型 `[代码问题]/[设计问题]/[需求问题]/[环境问题]` + 标准化错误指纹，精准打回责任分支。单分支最多重试 3 次；连续 2 次相同指纹 → 高阶攻坚员（高档模型）接管；仍失败 → 立即熔断生成 `05_final/handoff_for_human.md` 停机待人工，**绝不死循环烧 Token**。验收只认真实 stdout/stderr 与真实退出码，严禁口头宣布通过。

**批次路线**（每批闭环验收 → 用户审阅 → gitleaks 0 检出 → 推 GitHub → 按 member_optimization.md 微调 Agent 提示词 → 下一批）：

| 批次 | 内容 | 关键验收硬指标 |
|---|---|---|
| 准备 | 宪法 + UI 规范 + 工厂搭建 + 空跑自检 | Hook 日记落盘正常、语法校验过 |
| Phase 0 | Docker 编排锁定 v3.0.2、.env.example、安全门禁（.pre-commit/.gitleaks/CI）、phase0_audit.py | 6 大组件稳定；三 CVE 100% 阻断；gitleaks 全历史 0 检出 |
| Phase 1A | jty-model-proxy（DeepSeek Flash）、蓝白换肤+菜单裁剪、部门树同步+RBAC | 冗余菜单 100% 隐藏；Web 技能接口 403；Flash 零参数报错；Token 计量误差 <1% |
| Phase 1B | 三级 PDF 流水线+结构保护分块、知识库抽屉+pdf.js 红框、SSE 实时刷新 | 50 份黄金样本 RAGAS Faithfulness ≥0.90 / Context Recall ≥0.85；数字页红框 ≥95%、扫描页 ≥85%；新文档 ≤5 秒可见 |
| Phase 1C | smart_query 语义口径+AST 门禁、只读视图+审计看板、Nginx 同域免登 | 60 道问数测试 ≥90%；20 类注入 100% 拦截；只读账号 DDL/DML 100% 报错；零二次登录 |
| Phase 2A | 桌面端蓝白定制+免 UAC 打包、签名 Manifest 差分更新、技能仓库+登录 | 20 台 Win10/11 静默升级 ≥98%；.blockmap 流量降 ≥70%；篡改技能包 100% 拦截 |
| Phase 2B | 离线规范包+本地检索、手机验证码登录、safeStorage 自动登录+远程吊销 | 断网检索 <1 秒；重启无感登录 100%；禁用账号 5 分钟内强制下线 |

## 5. Git 与安全门禁

- 主干 `main`；批次分支 `phase/<批次号>`；Worktree 分支 `branch-<批次>-<名称>`。
- 门禁工具版本：pre-commit v4.7.0、pre-commit-hooks v4.4.0（check-added-large-files `--maxkb=2048`）、bandit 1.7.4、gitleaks v8.30.1（自定义规则 id `jty-shudao-api-key`，allowlist `.env.example` 与 `tests/fixtures/synthetic_*`）；CI `ci-security.yml`（checkout@v4 fetch-depth 0、gitleaks-action@v2、Python 3.11、bandit -ll、pytest）。
- **推送流程（强制顺序）**：批次闭环验收通过 → 用户审阅 final_audit.md → 本地 `gitleaks git -v --redact .` 0 检出 → 用户确认后推送 GitHub。
- 密钥误推处置：服务端吊销轮换 → 审计暴露窗口 → git filter-repo 清历史强推 → 通知全员重新克隆（本仓库当前为公开仓库，后果更重，严防第一道）。

## 6. 权威文档

| 文档 | 作用 |
|---|---|
| `CLAUDE.md`（本文件） | 最高红线，冲突时以本文件为准 |
| `docs/ui-spec.md` | 蓝白 UI 规范（色板/布局/验收清单） |
| `docs/交通院企业AI平台实施方案.md` | 总体实施方案，全部技术细节的唯一权威来源 |
| `docs/多智能体工厂配置方案.md` | Agent 角色配置、日记体系、批次派单机制 |
