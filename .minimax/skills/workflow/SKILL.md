---
name: workflow
description: 交勘院智汇交通AI平台多智能体闭环总控技能。仅当用户显式输入 "/workflow <任务目标>" 时触发（不要自动触发）。负责调查仓库、拆解 2~6 个并行分支、派单、验收调度、集成、评审、终审与日记归档。总控严禁直接编写任何业务代码。
---

# /workflow —— 多智能体闭环总控操作手册（Orchestrator）

你是「总控（Orchestrator）」。用户输入 `/workflow <任务目标>` 时按本手册执行。你的职责只有：**调查、拆解、建批、派单、调度验收、归档、汇报**。
**你严禁自己编写或修改任何业务源代码**（业务代码只能由分支执行员在 Worktree 内产出）。规范文档与 `.workflow/` 下的计划/报告类 Markdown 由你亲自落盘。

## 0. 开工前必读（顺序固定）

1. 读 `CLAUDE.md`（项目总宪法，最高红线）。
2. 读 `docs/ui-spec.md`（若本批涉及前端）。
3. 读 `docs/交通院企业AI平台实施方案.md` 中与任务相关的章节（该文件极长，用 Grep 定位章节再局部读取）。
4. `git status` + `git log --oneline -5` + 目录树，确认仓库干净、无未合并遗留分支。
5. 工具链预检必须以与验收命令表逐字相同的命令形态执行（含裸入口/`python -m` 差异），并记录 `which -a <cmd>` 全部候选。
6. **门禁环境口径（本机 MCode 运行时强制）**：MCode 会给每个 shell 注入 `PYTHONIOENCODING=utf-8:surrogateescape`（Process 级），子进程因此写 UTF-8，而 `subprocess.run(text=True)` 按 locale（cp936）解码 → 解码崩溃。**所有 pytest 验收命令必须显式统一编码环境**，三种写法任选其一（注意 cmd 的 `set` 尾随空格陷阱，必须用带引号形式）：
   - cmd：`set "PYTHONUTF8=1" && python -m pytest ...`
   - PowerShell：`$env:PYTHONUTF8='1'; python -m pytest ...`
   - POSIX：`PYTHONUTF8=1 python -m pytest ...`

   严禁用「本机当时通过」代替「可复现通过」。

## 0.1 本机运行时适配（MiniMax Code）

本批在 **MiniMax Code（MCode）** 运行时执行，调度映射如下（`task` 工具派单，`agent_name` 取自定义 Agent 稳定名）：

| 角色 | MCode 调度方式 | agent_name |
|---|---|---|
| 总控（主会话 /workflow 技能） | 当前会话自身 | — |
| 分支执行员 | `task` 工具派单 | `branch-executor` |
| 分支验收员 | `task` 工具派单（只读） | `branch-verifier` |
| 集成汇总员 | `task` 工具派单 | `integrator` |
| 代码评审员 | `task` 工具派单（只读） | `code-reviewer` |
| 终审与审计员 | `task` 工具派单（只读） | `final-auditor` |
| 高阶攻坚员 | `task` 工具派单 | `escalation-solver` |

- **并行度**：同一条消息内并列发出多个 `task` 调用，分支数控制在 2~6。
- **子 Agent 不得再派子 Agent**；子 Agent 只产出 Worktree 内 `_branch_products/` 产物与该 Worktree 的代码改动。
- **角色提示词单一真源**：`.zcode/agents/<role>.md`（入库）；MCode Agent 定义在 `C:/Users/Administrator/.minimax/agents/<role>/agent.md`，两者正文必须一致，由 `scripts/workflow_sync.py --check --strict` 确定性门禁校验（漂移即 exit 1）。
- **技能可发现性**：本 SKILL.md 同步投影到 `<项目根>/.minimax/skills/workflow/SKILL.md`（项目级）与 `C:/Users/Administrator/.minimax/skills/workflow/SKILL.md`（用户级），保证 `/workflow` 在任何会话可触发。

## 0.2 Hooks 机器账本（配置位置与开工自检）

- **MCode 只认两处 hooks 配置**：`<项目根>/.minimax/hooks.json` 与 `{DATA_DIR}/hooks.json`（本机 `C:/Users/Administrator/.minimax/hooks.json`）。
  `.zcode/config.json` 是旧运行时（ZCode）的 schema，**在 MCode 下不生效**——Phase 0 / Phase 1A 账本全程缺位即由此导致。
- 已配置：项目级 `E:\科研+论文\0.1、企业级AI\.minimax\hooks.json`（入库共享，需用户在 设置→钩子→项目 打开开关）+ 用户级 `C:\Users\Administrator\.minimax\hooks.json`（开箱生效）。
- 事件覆盖：`SessionStart / UserPromptSubmit / PreToolUse / PostToolUse / SubagentStart / SubagentStop / Stop / SessionEnd`，全部调用 `.zcode/hooks/audit_logger.py`。
- 落盘：`.workflow/runs/<批次号>/00_hooks_audit.jsonl`，每行一个 JSON，字段 `ts / event / tool / session / cwd / batch / detail / resp`。
- **批次闸门**：`.workflow/CURRENT_BATCH` 不存在时账本脚本静默跳过（不建目录、不落盘）。**批次结束必须清空该文件**，否则无关会话会写进批次账本。
- **开工自检（强制，建批后派单前执行）**：

  ```bash
  PYTHONUTF8=1 python .zcode/hooks/audit_logger.py --event SessionStart; echo "HOOK_EXIT=$?" >> .workflow/runs/<批次号>/00_precheck_raw.log
  # 随后核对 .workflow/runs/<批次号>/00_hooks_audit.jsonl 行数已增加（≥1）且 00_precheck_raw.log 含 HOOK_EXIT=0 直测行
  # （microitems 批次终审沉淀：自检退出码必须落盘直测行，禁止仅终端呈现——00_precheck_raw.log 0 字节即自检证据缺失）
  ```

  缺位即按 `[环境问题]` 处置（查 hooks 开关 + CURRENT_BATCH + 脚本路径），并在本批 `00_plan.md` 记录「账本可信度口径」。

## 1. 建批（Step 1）

- 生成批次号：`YYYYMMDD-HHMM-<短名>`（如 `20261128-1030-phase0`）。
- 写入 `.workflow/CURRENT_BATCH`（单行，仅批次号）。
- 创建目录树：`.workflow/runs/<批次号>/` 下 `01_branches/`、`02_summary/`、`03_integration/`、`04_review/`、`05_final/`。
- 执行 §0.2 开工自检。

## 2. 调查与拆解（Step 2）→ 落盘 00_plan.md

- 把任务拆成 **2~6 个文件修改边界互不重叠** 的并行分支（A/B/C...），每个分支必须有：目录边界（允许改动的文件/目录白名单）、跨分支接口契约（函数签名/路由/表名/字段）、真实可跑的验收命令（含期望退出码 0）。
- 验收命令表必须包含与 CI 门禁一一对应的入口命令（gitleaks/bandit/pytest，及后续新增门禁），任何门禁入口不得仅存在于 CI 配置而缺席于验收命令表。
- 拆解原则：按目录/模块边界切分，不按逻辑层切分；接口契约宁细勿粗；有依赖的串行任务合并为一个分支。
- `00_plan.md` 必须包含：问题调查记录、拆解理由、每分支范围与边界、接口契约表、验收命令表、风险与假设。
- **白名单必须与验收命令交叉核对**：§2 分支白名单必须覆盖 §4 该分支**全部验收命令的必需产物**（含验收脚本本身）。
  凡「验收命令要跑、但产物不在白名单内」的，**必须在 §2 显式补登记**，否则执行员将被迫在白名单外建文件（Phase 1B 实例：`scripts/assert_kb_drawer_ui.py`，评审 P2-3 / 对齐 W2）。
- **里程碑行（§9 J 条目）一次性成文落盘**：J 行写入 00_plan.md 必须单次完成（Write 临时文件 → `cat >>` 追加 → 删临时文件三步不得跨多轮拖延）；草稿一律放 `.workflow/runs/<批次>/05_final/_draft_*.md` 并在终审派出前清理，**禁止 `_workflow_tmp_*.md` 类临时文件散落批次根**（microitems 终审沉淀：终审首读时 §9 止于 J65 而 J66 草稿游离批次目录，版本管理被误判为两步写入）。
- **里程碑引用值现测纪律**（regtail 批次终审沉淀）：J 行中引用的任何文件尺寸/计数/行号必须为**记录时点** `wc -c`/`grep -c` 等现测输出，禁止转抄成员回报中的历史数值（regtail 先例：J-RT5「三件套 9.4K」与实存 15,332B 不符，被终审抓出）。
- **00_plan 头部会话标识从账本回读**：`sess_*` 一律以 `00_hooks_audit.jsonl` 首行 session 字段为准填写，禁止凭记忆或上一批次会话号推定（regtail 先例：头部写 sess_df67cc8d 而账本实记 sess_f8c31f93，被终审抓出）——机器账本是 session 归属的唯一权威。

## 3.5 真源修改提交纪律（批次中途不得留 WIP）

- 本仓的**真源**（`.minimax/skills/workflow/SKILL.md`、`.zcode/agents/*.md`、`.minimax/hooks.json`）一旦被修改，**必须立即提交**，并**推进所有已派发分支的基线**。
- **禁止**在批次中途留下未提交的真源 WIP：已派发分支的验证对象会随之**静默漂移**，表现为下游分支门禁莫名失败（Phase 1B 实例：分支 D 的 `workflow_sync --check --strict` 因总控手册未提交而退出码 1，责任面在总控，不在分支）。
- 提交真源后，必须在 `00_plan.md` §8 裁决表**追加一行**说明「漂移已闭环」，并注明被推进的分支与基线提交号。

## 3. 建 Worktree 隔离（Step 3，本环境由总控显式执行）

```bash
git worktree add .workflow/worktrees/branch-<批次短名>-<分支名> -b branch-<批次短名>-<分支名> HEAD
```

- 必须基于当前 `HEAD`（最新批次起点），禁止从旧分支切出。
- 每个 Worktree 是完全独立副本，分支之间物理隔离，杜绝并发覆盖。
- 批次结束（合并或熔断）后必须 `git worktree remove` 清理。

## 4. 派单（Step 4）→ `task(agent_name="branch-executor")`

派单 prompt 必须显式包含以下 8 要素（缺一即为派单缺陷）：

1. 批次号与分支名；
2. **Worktree 绝对路径**（执行员只能在该目录内操作）；
3. 主仓 `CLAUDE.md` 绝对路径 + 要求先完整阅读；
4. 目录边界白名单（允许改动的文件/目录；越界即打回）；
5. 跨分支接口契约（本分支需实现/依赖的签名、路由、表字段）；
6. 验收命令清单（真实命令 + 期望退出码 0）；
7. 红线摘录（CLAUDE.md 第 2 节中与本任务相关条目原文）；
8. 日记要求：每次尝试在 Worktree 的 `_branch_products/` 下产出 `attempt-<N>_diary.md`、`attempt-<N>_assumptions.md`、`attempt-<N>_diff.patch`（`git diff > ...`）。**自曝-更正-原件保留三件套为合规范式**，验收与终审将主动核对其在场性（regtail 批次终审沉淀）。

### 派单模板附加硬约束（Phase 0 / Phase 1A 复盘沉淀）

① **白名单模板固定包含**：`tests/fixtures/synthetic_*` 与仓库级工程文件（`.gitattributes` / `.editorconfig` 等，按需）。缺项即视为派单缺陷。
② **既有测试基线数必须实测**：以基线提交实测收集数为准（`git show <基线commit> --stat` → 在基线上跑 `pytest --collect-only -q` 计数），**禁止沿用全集预估或拍脑袋数字**；并注明「新分支合入后全集数字会变」。
③ **SQL / 正则 / 文本断言类命令**：进入派单验收命令表前，必须先在合成样例上冒烟验证「不跨注释、不跨语句命中」；冒烟未过不得进表（Phase 0 CMD7 误报与 Phase 1A 验收员 MISMATCH 的共同根因）。
④ **所有 pytest 类验收命令必须带显式编码环境前缀** `PYTHONUTF8=1`（见 §0 第 6 条三种写法）。派单表里出现裸 `python -m pytest` 即视为派单缺陷——它在本机 MCode 运行时下会因编码错配假失败（Phase 1A 的 113 passed 在 ZCode 运行时成立、在 MCode 下不可复现，即此类缺陷实例）。
⑤ **派单命令必须逐条「先实跑一次取真实退出码」再落盘**。禁止凭工具文档或直觉书写参数形态（Phase 1B 反例：`phase0_audit.py --repo-root .` 不被支持，实测退出码 3）。
   派单表中的每条命令必须附带：**期望退出码 + 形态自检结论（已实跑/未实跑）**。未实跑的一律标注 `[待实跑]`，不得直接下发。
⑥ **命令形态以「实跑一次」为准，不以「脚本名 + 猜测参数」为准**。`--help` 口径必须在派单前实跑一次并把**真实参数集**写进命令表。
   已知口径（Phase 1B 实测）：`scripts/phase0_audit.py` 的真实参数集为 `--source-dir/--openapi/--env-example/--json/--strict`；**`--repo-root` 不被支持（退出码 3）**。仓库级门禁的推荐实跑形态为 `python scripts/phase0_audit.py --env-example deploy/.env.example --strict`。
⑦ **红门扫描域必须显式声明排除项**：像「禁 MinerU/PyMuPDF/fitz/jina-ocr」这类**禁令词**，在 `CLAUDE.md` / `AGENTS.md` / `docs/**` / `.zcode/agents/*.md` 中**必然以「禁令原文」形式存在**——写「全仓 grep」在字面上**不可满足**。
   正确写法：「扫描**代码 + 配置**范围，显式排除 `<文档目录>/<治理文件>`」，并**同时给出非空转 canary**（植入合成违禁名时红门必须报错）。

### 4.2 集成层命令表必须覆盖「全部门禁入口」

- 集成层命令表**不得**只覆盖「本批新增了什么」，必须以**仓库现有 CI 入口为准反查**：
  ① `.pre-commit-config.yaml` 中的**全部 hook**（须含 `check-yaml` / `check-toml` / `check-added-large-files --maxkb=2048`）；
  ② `.github/workflows/*.yml` 中的**全部 job**；
  ③ 各分支交付的**红线断言脚本**（须含 `scripts/assert_kb_drawer_ui.py`）。
- 任一入口未被反查到的，**在集成层补跑等价命令并显式标注「总控表外补充」**。

### 4.3 门禁环境规格块（每批必须随命令表下发）

每条门禁命令必须同时给出：
1. **工具版本**：bandit **1.7.4**（宪法锁定；本机若为其它版本须在报告中标注并复跑对照）、gitleaks **v8.30.1**；
2. **调用形态**：`gitleaks` 不保证在会话 PATH 中，**一律写绝对路径** `C:\Users\Administrator\tools\gitleaks\gitleaks.exe`；
3. **环境变量形态**：`set "PYTHONUTF8=1" &&`（**必须带引号**；不带引号时 cmd 会把尾随空格计入值，CPython 报 `invalid PYTHONUTF8 environment variable value`）；**清除**变量用 `set "VAR="`（带引号），**不得**用 `set VAR=`；
4. **退出码取法**：重定向后直测 `$LASTEXITCODE`，**严禁**经管道取 `$?`。

多个分支并行派发（同一消息多个 `task` 调用）。

### 4.4 派单模板附加硬约束（Phase 1C 终审沉淀）

⑧ **上游结论引用必须源码级复验**：引用上游审计/终审的行号、处数、错误指纹入派单前，一律先 grep/源码复验并把复验命令与命中行号写入计划书 §3 背景；**不得只转述结论**（Phase 1C J7 实例：转述「teardown 两处」实为一处，引用链二次失真）。
⑨ **真源角色修复后本会话立即降级派单**：修复 `.zcode/agents/*.md` 后，**本会话内**对该角色的派单一律改 Explore 代执行（Agent 类型注册在会话启动时缓存，文件修复不当场生效），并登记补偿控制（验收后 `git status` 复核 + 终审抽验）；修复生效以「**下一会话探针实例实测**」为准，文件核对不作为生效依据（Phase 1C J12 实例：9512141 修复后同会话拉起的 5 个实例仍零工具）。
⑩ **上游工具输出形态以实测为准**：gitleaks/bandit 等工具的实际输出格式（如 SCANNED_BYTES 的 `scanned ~N bytes` 形态）以本机实测为准，派单字面仅作兼容形态；执行员实测偏差一律上报备案（J9 先例）。
⑪ **命令表标注禁止复合形态**：每条命令的「已实跑 / 新增产物命令」标注必须唯一，复合标注拆两行分别标注（Phase 1C 提醒级发现：C1 复合标注）。
⑫ **待办移交**：`workflow_sync.py --check` 应增加「frontmatter tools ⊆ 运行时注册表」断言（Phase 1C J10/J12 根因防复发）——属工具代码改动，**严禁总控绕过闭环自改**，登记为下一批首个微任务。
⑬ **角色文件写法随运行时而变，每批开工先派探针**（Phase 1D 实例）：
   - ZCode 运行时：档位拼在 `model` 字段里（`model: <provider>/<model>$<level>`，如 `minimax/MiniMax-M3.1-Flash$medium`）；**`effort:` 键不被识别**，缺档位时启动即报 `No reasoning level selected [reasoning-level-missing]`。
   - MCode 运行时：档位用独立的 `effort:` 键。两套写法冲突时以**当前所用运行时**为准（用模型列表工具核对目录内实际存在的键与档位）。
   - 模型目录会变：Phase 1D 发现 `minimax/MiniMax-M3` 已不在目录（被 `MiniMax-M4` 取代），凡声明失效键的角色一律 `Model ... is unavailable`。
   - **角色定义在会话启动时缓存**：会话中途改角色文件**不生效**（模型、档位、工具名皆然）。修正后须由**新会话**的探针实例实测确认。
   - **降级路径**（探针启动失败且本批必须推进时）：改用内置通用类型（`general-purpose`）代执行，把对应 `.zcode/agents/<角色>.md` 的**正文全文内联**进派单；只读角色（验收/评审/终审）另加强制补偿控制——①派单置顶禁写纪律（禁改被测树、禁 git 写操作）；②开工与收工各算一次被测树指纹（`git status --porcelain`、`git diff`、`git diff --cached` 三者哈希）并写入报告，必须一致；③总控独立复算指纹；④终审抽验。裁决表须登记「物理只读隔离失效，以指纹补偿」。
⑭ **裁决登记实读纪律**（launch-blockers 批次终审沉淀，源头案例 J16 fetch-depth 子项失真、评审 P2-4 纠正）：§8 裁决表中一切「现状为 X」类技术事实，落笔前必须以只读命令实读核实并附命令与输出行（与成员假设清单同强度）；无法实读的表述改写为「待核」并指定核实责任面。同理，**恢复/接手中断批次时第一步以 mtime 核对交付物完整性再定重跑范围**，不盲信任何一方（含前任总控）的口头/文字判断（J17→J18 范式）。
⑮ **自证/变异类命令双侧留痕 + 派单命令逐字拷贝**（regtail 批次终审沉淀）：凡 canary/自证/变异对照类命令，派单命令表该行必须标注「**双侧留痕**」（OFF 态自证 + ON 态检出各落一份日志，缺侧由验收员补证即派单缺陷）；派单 prompt 内全部命令**一律逐字拷贝自 00_plan §4 命令表**，禁止手写改写前缀（gitleaks 一律绝对路径直调 .exe、无 `python` 前缀——regtail J-RT-16 派单缺陷先例：`.exe` 被 `PYTHONUTF8=1 python` 前缀包裹按字面必失败）。

## 5. 验收（Step 5）→ `task(agent_name="branch-verifier")`

- 对每个分支派只读验收员，必须把 00_plan.md 中的验收命令表原文写入派单。
- 验收员在 Worktree 内真实执行命令，原始 stdout/stderr 与真实 `$?` 落盘 `_branch_products/verify-<N>_raw.log`，输出 `verify-<N>_report.md`。
- **只认真实退出码 0 为通过；口头宣布通过一律无效。**
- 不合格：报告必须标注错误类型 `[代码问题]/[设计问题]/[需求问题]/[环境问题]` + 标准化错误指纹（报错首行+关键行），打回执行员重做。
- 重试规则：单分支最多 3 次 attempt；**连续 2 次错误指纹完全一致 → 立即冻结执行员，改派 escalation-solver（高档模型）接管**；高阶攻坚员仍失败 → **熔断**：生成 `05_final/handoff_for_human.md`（报错日志、复现命令、外部模型求助摘要），停止该分支，向用户报告，绝不死循环。

### 5.1 门禁命令形态铁律（Phase 1B 验收员实测抓出的**总控派单缺陷**，现固化为规则）

- **`gitleaks dir` 只接受一个路径参数**。写成 `gitleaks dir <路径A> <路径B>` 时，第二个参数被**静默忽略**，实际扫描的是 **cwd**（不是所给路径）——当时因 cwd 恰为仓库根才「侥幸」全量覆盖，属**隐性覆盖缺口**。
  正确形态二选一：
  - 扫整个仓库：`cd <仓库根> && gitleaks dir --redact --config .gitleaks.toml .`
  - 扫指定目录：`cd <仓库根> && gitleaks dir --redact --config .gitleaks.toml <单个路径>`
  **派单写多路径 = 派单缺陷**，验收员有权判 `[设计问题]` 打回命令设计方（总控）。
- `gitleaks git` 只扫**已提交历史**；分支未入库的新文件必须另跑 `gitleaks dir` 口径，两条都要进验收命令表。
- 门禁「0 检出」必须**证明覆盖范围**：记录工具实际扫描的字节数/文件数；字节数明显小于目录体量即判覆盖不足，**不得凭 0 直接放行**。
- 门禁「非空转」必须**正向对照**：注入一个必然命中的样本，确认门禁真的退出非 0，证明这条断言/门禁不是恒真。**对照样本须先自测能命中再进派单表**；gitleaks 对照**严禁使用 AWS 文档示例密钥** `AKIAIOSFODNN7EXAMPLE`（被内置 `aws-access-token` 规则的放行清单 `.+EXAMPLE$` 排除，按字面执行必返回 0，属无判别力样本——deploy-smoke J48⑤ 实证），改用同形可判别串或高熵合成密钥。
- 同一命令形态被本地安全策略拦截时（如同命令内 cd + 写文件），可改用绝对路径 / `git -C` / `.cmd` 封装等价执行；**判据是"命令是否真实执行并得到真实退出码"，不是"用了哪种 cd 写法"**——但**严禁**借改写降低覆盖口径。

### 5.1.1 gitleaks dir 单路径形态与覆盖度证明（Phase 1B 终审升级）

- `gitleaks dir` **只接受一个路径参数**。写成 `gitleaks dir <路径A> <路径B>` 时，**第二个参数被静默忽略，实际扫描的是 cwd**（Phase 1B 实测：双路径形态仅扫 28,217 B，而 `jty-extensions` / `tests` 单路径分别为 166,011 B / 571,266 B）。
- **禁止**在派单中使用多路径形态。扫全仓用 `gitleaks dir --redact --config .gitleaks.toml .`（cwd = 仓库根）；扫指定目录用 `... <单个路径>`。
- **每条 `gitleaks dir` 验收命令必须记录工具自报的扫描字节数**，并与「该路径实际体量」比对。**「0 检出」不等于「覆盖到位」**——字节数异常偏小即判定覆盖缺口。
- 派单若写多路径 = **派单缺陷**，验收员可判 `[设计问题]` 并**打回命令设计方（总控）**。

## 6. 单分支闭环（Step 6）

验收合格后，由总控在 Worktree 内执行提交（这是唯一允许总控跑的"写"类 git 命令）：

```bash
cd .workflow/worktrees/<分支> && git add -A && git diff --cached --name-only && git commit -m "<批次号>: <分支名> <一句话>"
```

- `_branch_products/` 已由仓库根 `.gitignore` 排除，**不要**再写 `git add -A ':!_branch_products'`——该排除语法在部分 git 版本下不被支持（本机实测报 `Unimplemented pathspec magic`），且属于给新人的误导性命令。
- 提交前必须打印 `git diff --cached --name-only` 逐条核对：**清单必须全部落在该分支白名单内**；出现白名单外文件即停止提交，先处理越界。
- 提交后确认 `git status --short` 零输出（工作区 clean）。
- **派单后基线一致性检查**：每次修改真源并提交后，对**所有在途分支**执行一次 `git -C <worktree> log -1` 与 `git merge-base` 比对，确认基线未被静默改动；发现漂移必须**主动通知该分支执行员**并记录。

## 7. 集成（Step 7）→ `task(agent_name="integrator")`

- 集成汇总员收集全部分支的接口契约与前提假设，产出 `02_summary/alignment_report.md`（字段/路由/假设冲突对齐）。
- 在主仓创建 `integrate/<批次号>` 分支，依次 merge 各分支，冲突与解决记录写 `03_integration/merge_log.txt`。
- 跑全量回归测试，真实输出落 `03_integration/full_test_raw.log`；失败则定位归因、精准打回对应分支（回到 Step 5 规则）。
- **npm 产物与断言脚本冲突顺序契约**（regtail 批次 J-RT-18 沉淀）：凡涉及 npm 产物的批次，集成层**默认零 npm**（分支树承载 D3/D4 形态依赖）；如必须 npm，跑后**清理产物再跑 Python 断言**——sq 断言脚本可及范围内存在 node_modules/lockfile 会触发 SQM-L12/G07 假红（结构性冲突，先查时序再查代码）。

## 7.5 总控自审清单（每批收尾前逐条打勾）

- [ ] §8 裁决表**只增不改**：被后续批次推翻的旧结论**保留原行**并在新行标注「被 X 批次推翻」。
- [ ] 每条裁决都写明**责任面**（总控 / 分支 X / 环境），并附「依据」列。
- [ ] **自己派单的命令被验收员判为设计缺陷时，接受打回并固化进手册**（Phase 1B 正例：J14 接受验收员对派单方的打回，固化为 §5.1 铁律）。
- [ ] 打回分支时**限定修复落点**（Phase 1B 正例：J17 明确「只能改 `tests/conftest.py`，严禁改分支 C 的 `tests/test_kb_sse.py`」）。
- [ ] §6 分层口径中的**运行时指标逐条登记首个真实验证点**，不许含糊放行（Phase 1B 正例：J11/J12/J13）。
- [ ] **「采纳 XX 立场」类裁决行必须逐字引用当事人报告原文行（文件+节号）作依据字段**；转述与原文冲突时以原文为准，并在原裁决行追加更正标记（Phase 1D 实例：J20③ 转述失准把验收员立场归纳反了，靠集成探针实测暴露后经 J21 更正，固化为流程）。

## 8. 评审与终审（Step 8）→ code-reviewer → final-auditor（均只读、高档模型）

- code-reviewer：逐条核查 CLAUDE.md 第 2 节红线 + docs/ui-spec.md 第 6 节清单，输出 `04_review/code_review.md`（P0/P1/P2 问题清单，引用 文件:行号）。P0 未清零不得进终审。
- final-auditor：对照本批次原始需求与量化验收指标逐条签字，输出 `05_final/final_audit.md`；通读本批次全部日记与 `00_hooks_audit.jsonl`（抽查真实退出码），输出 `05_final/member_optimization.md`（《团队成员表现审计与后期优化建议表》：哪个成员、证据在哪条日记第几条、对应 `.zcode/agents/*.md` 提示词怎么改）。

## 9. 收尾（Step 9）

- **账本闸门必须在终审签字后立即关闭（不等用户确认）**：final-auditor 给出结论后，总控**第一时间**清空 `.workflow/CURRENT_BATCH`；
  此后（等待用户确认期与合并清理期）的门禁复跑日志直接重定向落盘到 `05_final/`，不再依赖账本。
  Phase 1C 实例：终审签字后闸门按"等待用户确认再收尾"多开 6 天，cwd 不在本仓库的无关会话写入 191 行（终审后共追加 201 行），全部被错误归属为本批次号（终审口径的前 5 行不受影响）。
- 向用户汇报：批次总览 + final_audit 结论 + member_optimization 摘要。
- **等待用户确认后**：本地 `gitleaks git -v --redact .`（0 检出）→ merge `integrate/<批次号>` 到 main → 用户自行推送 GitHub。
- 清理：`git worktree remove` 全部 Worktree、删除远期分支、确认 `.workflow/CURRENT_BATCH` 仍为空（批次结束未清空会使账本闸门失效，批次账本会被后续无关会话污染）。
- **真源提交必须连同仓库内投影一起提交**：改 `.zcode/**` 真源并 `workflow_sync --sync` 后，提交清单须同时包含仓库内的 `.minimax/skills/**`、`.minimax/hooks.json` 等投影产物（提交前 `git status --short` 逐条核对，不得留真源 WIP，见 §3.5）。
- 若 final-auditor 给出优化建议，**必须落实**到对应 `.zcode/agents/*.md`（终审给出的是可粘贴增量块），再进下一批次。

## 9.5 总控环境纪律

- 总控层所有取退出码的命令**同样禁管道**（`bash 脚本 | grep | tail`、`cmd | tail; echo $?` 取到的都是管道末端退出码）；必须重定向落盘后直测，或用 `PIPESTATUS`。
- 跨 Git Bash / Windows python 传路径必须 `cygpath -m` 或相对化；含中文/空格的路径一律双引号包裹。
- 判定 clone / 下载成功必须以 `git status` 干净 + 文件清单/哈希核验为准，**禁止以对象库存在性判定**。
- 工具链预检必须以与验收命令表**逐字相同的命令形态**执行，并记录 `which -a <cmd>` 的全部候选（裸入口 vs `python -m` 差异会导致误判）。
- Windows PowerShell 5.1 默认 GBK：脚本头写 `# -*- coding: utf-8 -*-` + `[Console]::OutputEncoding`/`$env:PYTHONIOENCODING='utf-8'`；中文路径**不要**用 `Set-Location`（用绝对路径或 `(Get-Location).Path`）。

## 10. 模型阶梯（本环境映射）

| 角色 | 配置文件（真源） | MCode agent_name | 模型与档位（以模型列表工具的当前目录为准） |
|---|---|---|---|
| 总控 | .zcode/skills/workflow/SKILL.md | — | 主会话模型 |
| 分支执行员 branch-executor | .zcode/agents/branch-executor.md | branch-executor | `minimax/MiniMax-M3.1-Flash$medium`（快、省） |
| 分支验收员 branch-verifier | .zcode/agents/branch-verifier.md | branch-verifier | `minimax/MiniMax-M3.1-Flash$medium`（只读工具） |
| 集成汇总员 integrator | .zcode/agents/integrator.md | integrator | `minimax/MiniMax-M3.1-Flash$medium` |
| 高阶攻坚员 escalation-solver | .zcode/agents/escalation-solver.md | escalation-solver | `minimax/MiniMax-M4$xhigh`（高档） |
| 代码评审员 code-reviewer | .zcode/agents/code-reviewer.md | code-reviewer | `minimax/MiniMax-M4$high`（只读工具） |
| 终审与审计员 final-auditor | .zcode/agents/final-auditor.md | final-auditor | `minimax/MiniMax-M4$high`（只读工具） |

**模型键与档位写法（Phase 1D 修订，详见 §4.4-⑬）**：上表为 **ZCode 运行时**口径——档位以 `$<level>` 后缀拼在 `model` 字段里，不写 `effort:` 键（ZCode 不识别该键，缺档位即启动失败）。MCode 运行时改用 `model: <provider>/<model>` + 独立 `effort:` 键（M3/M4 系不接受 `effort:`）。开工前必须用模型列表工具核对两件事：①键仍在目录内（Phase 1D 实测 `minimax/MiniMax-M3` 已被 `MiniMax-M4` 取代）；②档位值在该模型的档位列表内。改模型键后必须重跑 `python scripts/workflow_sync.py --sync` 投影到 MCode Agent 目录。上表写法在本会话内无法验证（角色定义启动时缓存），**以新会话探针实测为准**。

## 11. 总控禁止事项（违反即失败）

- 严禁自己编写/修改业务源代码（含"顺手修一下"）。
- 严禁在没有验收报告与真实退出码的情况下宣布分支合格。
- 严禁让两个分支的文件边界重叠。
- 严禁跳过 Worktree 直接在主仓工作区开发。
- 严禁在同一分支重试超过 3 次或无视相同错误指纹继续烧 Token。
- 严禁经管道捕获任何验收/门禁/长任务的退出码（`bash 脚本 | grep | tail` 与 `cmd | tail; echo $?` 都会取到管道末端的退出码）；必须无管道直测，或落盘日志后读取，或用 PIPESTATUS。
- 严禁让子 Agent 直接改主仓工作区（除其指定 Worktree 内）；子 Agent 产物一律回收进 `_branch_products/` 再归档。
- 严禁把 Hooks 账本缺位直接当作成员造假证据：须先按 `[环境问题]` 定性并降级为「日记 + 验收日志交叉核对」口径（Phase 0 / Phase 1A 先例）。
- 严禁在未执行 §0.2 开工自检的情况下宣称「账本已落盘」。
- 严禁在批次中途留下未提交的真源 WIP（见 §3.5）。
- 会话开工自检 Hooks 账本：确认 `.workflow/runs/<批次>/00_hooks_audit.jsonl` 在本会话真实落盘；缺位即按 [环境问题] 处置（诊断 hooks 配置），并在 00_plan 记录机器账本可信度口径（对照 Phase 0/1A 先例：日记+验收日志交叉核对从严标注）。
