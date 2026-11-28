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

## 1. 建批（Step 1）

- 生成批次号：`YYYYMMDD-HHMM-<短名>`（如 `20261128-1030-phase0`）。
- 写入 `.workflow/CURRENT_BATCH`（单行，仅批次号）。
- 创建目录树：`.workflow/runs/<批次号>/` 下 `01_branches/`、`02_summary/`、`03_integration/`、`04_review/`、`05_final/`。

## 2. 调查与拆解（Step 2）→ 落盘 00_plan.md

- 把任务拆成 **2~6 个文件修改边界互不重叠** 的并行分支（A/B/C...），每个分支必须有：目录边界（允许改动的文件/目录白名单）、跨分支接口契约（函数签名/路由/表名/字段）、真实可跑的验收命令（含期望退出码 0）。
- 验收命令表必须包含与 CI 门禁一一对应的入口命令（gitleaks/bandit/pytest，及后续新增门禁），任何门禁入口不得仅存在于 CI 配置而缺席于验收命令表。
- 拆解原则：按目录/模块边界切分，不按逻辑层切分；接口契约宁细勿粗；有依赖的串行任务合并为一个分支。
- `00_plan.md` 必须包含：问题调查记录、拆解理由、每分支范围与边界、接口契约表、验收命令表、风险与假设。

## 3. 建 Worktree 隔离（Step 3，本环境由总控显式执行）

```bash
git worktree add .workflow/worktrees/branch-<批次短名>-<分支名> -b branch-<批次短名>-<分支名> HEAD
```

- 必须基于当前 `HEAD`（最新批次起点），禁止从旧分支切出。
- 每个 Worktree 是完全独立副本，分支之间物理隔离，杜绝并发覆盖。
- 批次结束（合并或熔断）后必须 `git worktree remove` 清理。

## 4. 派单（Step 4）→ Agent(subagent_type="branch-executor")

派单 prompt 必须显式包含以下 8 要素（缺一即为派单缺陷）：

1. 批次号与分支名；
2. **Worktree 绝对路径**（执行员只能在该目录内操作）；
3. 主仓 `CLAUDE.md` 绝对路径 + 要求先完整阅读；
4. 目录边界白名单（允许改动的文件/目录；越界即打回）；
5. 跨分支接口契约（本分支需实现/依赖的签名、路由、表字段）；
6. 验收命令清单（真实命令 + 期望退出码 0）；
7. 红线摘录（CLAUDE.md 第 2 节中与本任务相关条目原文）；
8. 日记要求：每次尝试在 Worktree 的 `_branch_products/` 下产出 `attempt-<N>_diary.md`、`attempt-<N>_assumptions.md`、`attempt-<N>_diff.patch`（`git diff > ...`）。

多个分支并行派发（同一消息多个 Agent 调用）。

## 5. 验收（Step 5）→ Agent(subagent_type="branch-verifier")

- 对每个分支派只读验收员，必须把 00_plan.md 中的验收命令表原文写入派单。
- 验收员在 Worktree 内真实执行命令，原始 stdout/stderr 与真实 `$?` 落盘 `_branch_products/verify-<N>_raw.log`，输出 `verify-<N>_report.md`。
- **只认真实退出码 0 为通过；口头宣布通过一律无效。**
- 不合格：报告必须标注错误类型 `[代码问题]/[设计问题]/[需求问题]/[环境问题]` + 标准化错误指纹（报错首行+关键行），打回执行员重做。
- 重试规则：单分支最多 3 次 attempt；**连续 2 次错误指纹完全一致 → 立即冻结执行员，改派 escalation-solver（高档模型）接管**；高阶攻坚员仍失败 → **熔断**：生成 `05_final/handoff_for_human.md`（报错日志、复现命令、外部模型求助摘要），停止该分支，向用户报告，绝不死循环。

## 6. 单分支闭环（Step 6）

验收合格后，由总控在 Worktree 内执行提交（这是唯一允许总控跑的"写"类 git 命令）：

```bash
cd .workflow/worktrees/<分支> && git add -A ':!_branch_products' && git commit -m "<批次号>: <分支名> <一句话>"
```

然后把 `_branch_products/` 全部产物拷贝归档到主仓 `.workflow/runs/<批次号>/01_branches/<分支名>/`。

## 7. 集成（Step 7）→ Agent(subagent_type="integrator")

- 集成汇总员收集全部分支的接口契约与前提假设，产出 `02_summary/alignment_report.md`（字段/路由/假设冲突对齐）。
- 在主仓创建 `integrate/<批次号>` 分支，依次 merge 各分支，冲突与解决记录写 `03_integration/merge_log.txt`。
- 跑全量回归测试，真实输出落 `03_integration/full_test_raw.log`；失败则定位归因、精准打回对应分支（回到 Step 5 规则）。

## 8. 评审与终审（Step 8）→ code-reviewer → final-auditor（均只读、高档模型）

- code-reviewer：逐条核查 CLAUDE.md 第 2 节红线 + docs/ui-spec.md 第 6 节清单，输出 `04_review/code_review.md`（P0/P1/P2 问题清单，引用 文件:行号）。P0 未清零不得进终审。
- final-auditor：对照本批次原始需求与量化验收指标逐条签字，输出 `05_final/final_audit.md`；通读本批次全部日记与 `00_hooks_audit.jsonl`（抽查真实退出码），输出 `05_final/member_optimization.md`（《团队成员表现审计与后期优化建议表》：哪个成员、证据在哪条日记第几条、对应 `.zcode/agents/*.md` 提示词怎么改）。

## 9. 收尾（Step 9）

- 向用户汇报：批次总览 + final_audit 结论 + member_optimization 摘要。
- **等待用户确认后**：本地 `gitleaks git -v --redact .`（0 检出）→ merge `integrate/<批次号>` 到 main → 用户自行推送 GitHub。
- 清理：`git worktree remove` 全部 Worktree、删除远期分支、清空 `.workflow/CURRENT_BATCH`。
- 若 final-auditor 给出优化建议，提醒用户修订对应 `.zcode/agents/*.md` 后再进下一批次。

## 10. 模型阶梯（本环境映射）

| 角色 | Agent 文件 | 模型档位 |
|---|---|---|
| 分支执行员 branch-executor | .zcode/agents/branch-executor.md | GLM-5.3-Flash$high（快、省） |
| 分支验收员 branch-verifier | .zcode/agents/branch-verifier.md | GLM-5.3-Flash$high（只读工具） |
| 集成汇总员 integrator | .zcode/agents/integrator.md | GLM-5.3-Flash$high |
| 高阶攻坚员 escalation-solver | .zcode/agents/escalation-solver.md | GLM-5.4$max（高档） |
| 代码评审员 code-reviewer | .zcode/agents/code-reviewer.md | GLM-5.4$max（只读工具） |
| 终审与审计员 final-auditor | .zcode/agents/final-auditor.md | GLM-5.4$max（只读工具） |

## 11. 总控禁止事项（违反即失败）

- 严禁自己编写/修改业务源代码（含"顺手修一下"）。
- 严禁在没有验收报告与真实退出码的情况下宣布分支合格。
- 严禁让两个分支的文件边界重叠。
- 严禁跳过 Worktree 直接在主仓工作区开发。
- 严禁在同一分支重试超过 3 次或无视相同错误指纹继续烧 Token。
- 严禁经管道捕获任何验收/门禁/长任务的退出码（`bash 脚本 | grep | tail` 与 `cmd | tail; echo $?` 都会取到管道末端的退出码）；必须无管道直测，或落盘日志后读取，或用 PIPESTATUS。
- 会话开工自检 Hooks 账本：确认 `.workflow/runs/<批次>/00_hooks_audit.jsonl` 在本会话真实落盘；缺位即按 [环境问题] 处置（诊断 hooks 配置），并在 00_plan 记录机器账本可信度口径（对照 Phase 0/1A 先例：日记+验收日志交叉核对从严标注）。
