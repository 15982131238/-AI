# AGENTS.md —— 交勘院智汇交通 AI 平台（工作区指令，自动加载）

## 0. 最高规则

**每次会话开始，必须先完整阅读仓库根目录 `CLAUDE.md`（项目总宪法）并逐条遵守；两者冲突时以 CLAUDE.md 为准。**

## 1. 八条架构红线速览（详版与验收指标见 CLAUDE.md 第 2 节）

1. 基座锁定 BISHENG **v3.0.2**，禁 beta、禁 v3.1.x；改动收敛 `bisheng-patches/`；上线前核验三 CVE（130840 / 135211 / 111363）。
2. PDF 解析禁 MinerU / PyMuPDF / CC BY-NC；只用 pypdfium2 + Docling + PaddleOCR（PP-StructureV3 + PP-OCRv6）+ DeepSeek Flash 三级按页路由。
3. 企业技能仅桌面端沙箱可执行；Web 端 RBAC + Nginx 403(40301) + `JTY_DISABLE_WEB_BUILTIN_SKILLS=true` 三层封堵。
4. 双前端铁律：client=Recoil+`~/api/*`+useLocalize；platform=Zustand+`@/controllers/API/*`+useTranslation+bs-ui；apps/*=React+TS+Vite+Tailwind+ECharts。严禁混用。
5. 单租户；普通员工仅 workstation/home/knowledge_space/apps 四菜单；知识库 SSE≤5 秒 + source_locators 红框溯源。
6. 问数必须过 semantic_catalog + sqlglot AST 门禁（Fail-Closed，LIMIT≤500，10 秒超时）；看板只读视图 + `jty_audit_ro`。
7. 仓库零密钥：禁硬编码密钥/真实内网 IP/真实工程文件/真实业务数据；配置走 `.env.example` 占位；提交前 gitleaks 必过。
8. 模型接入走 jty-model-proxy，自动剔除 DeepSeek Flash 不支持参数（temperature/top_p/max_output_tokens/max_tokens），Token 流水入 `jty_llm_usage_log`。

## 2. 目录纪律

产出必须放进对应目录（见 CLAUDE.md 第 1 节结构图），严禁散落仓库根目录。`.workflow/`、`data/`、`backups/`、`bisheng/`（上游源码）永不入库。

## 3. 工作方式

- 中文交流、中文文档、中文注释。
- 多智能体开发任务一律通过 `/workflow` 技能（`.zcode/skills/workflow/SKILL.md`）走闭环：总控拆解派单 → Worktree 隔离开发 → 只读验收员真实退出码把关 → 集成回归 → 只读评审/终审 → 用户确认后才提交推送。
- **严禁绕过验收闭环私自修改业务代码；严禁伪造测试结果；验收只认真实 stdout/stderr 与退出码。**
- UI 一切产出对照 `docs/ui-spec.md` 第 6 节硬验收清单。
