-- =============================================================================
-- 05_jty_smartquery_business_views.sql —— 领导安全问数业务视图（红线 6 · Phase 1C 分支 deploy）
-- 依据：00_plan.md §3-K2（allowed_views 六视图口径）+ sqlglot AST 门禁物理表白名单。
-- ⚠ 合成结构样例，禁入真实业务数据（红线 7）：本文件的两张基表（jty_contract /
--   jty_project）为**人工构造的合成表结构**，列名 / 注释全部为合成口径；
--   本文件严禁出现任何 INSERT / UPDATE / DELETE，严禁装载任何真实合同、项目、
--   产值、回款数据；真实数据只允许在部署期内网实例按审批流程装载。
-- 视图集（恰 2 个，与分支 A semantic_catalog.yaml 对齐，00_plan.md §3-K2）：
--   v_jty_contract_summary / v_jty_project_progress
--   两视图均输出 dept_id（语义口径 rls_dept_column: dept_id，AST 门禁 RLS 原位改写用）。
-- 金额单位统一为万元（_wan 后缀）；dept_id 为 VARCHAR(64)，与 01 号
--   jty_llm_usage_log.dept_id 同口径（部署前 SHOW COLUMNS 核验部门编码形态）。
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1) 合同表（合成结构样例，禁入真实业务数据）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS jty_contract (
    id                   BIGINT        NOT NULL AUTO_INCREMENT COMMENT '自增主键（合成）',
    contract_no          VARCHAR(64)   NOT NULL COMMENT '合同编号（合成样例）',
    contract_name        VARCHAR(255)  NOT NULL COMMENT '合同名称（合成样例）',
    dept_id              VARCHAR(64)   NOT NULL COMMENT '归属部门编码（合成口径，RLS 键）',
    contract_amount_wan  DECIMAL(14,2) NOT NULL DEFAULT 0 COMMENT '合同金额（万元，合成样例）',
    collected_amount_wan DECIMAL(14,2) NOT NULL DEFAULT 0 COMMENT '累计回款金额（万元，合成样例）',
    sign_date            DATE          NULL COMMENT '签订日期（合成样例）',
    contract_status      VARCHAR(16)   NOT NULL DEFAULT 'executing' COMMENT '状态：executing|closed（合成口径）',
    created_at           DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '入库时间',
    PRIMARY KEY (id),
    KEY idx_jty_contract_dept_sign (dept_id, sign_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='问数业务·合同（合成结构样例，禁入真实业务数据）';

-- -----------------------------------------------------------------------------
-- 2) 项目表（合成结构样例，禁入真实业务数据）
-- -----------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS jty_project (
    id                  BIGINT        NOT NULL AUTO_INCREMENT COMMENT '自增主键（合成）',
    project_no          VARCHAR(64)   NOT NULL COMMENT '项目编号（合成样例）',
    project_name        VARCHAR(255)  NOT NULL COMMENT '项目名称（合成样例）',
    dept_id             VARCHAR(64)   NOT NULL COMMENT '归属部门编码（合成口径，RLS 键）',
    plan_output_wan     DECIMAL(14,2) NOT NULL DEFAULT 0 COMMENT '计划产值（万元，合成样例）',
    actual_output_wan   DECIMAL(14,2) NOT NULL DEFAULT 0 COMMENT '实际产值（万元，合成样例）',
    plan_finish_date    DATE          NULL COMMENT '计划完成日期（合成样例）',
    actual_finish_date  DATE          NULL COMMENT '实际完成日期（合成样例）',
    progress_status     VARCHAR(16)   NOT NULL DEFAULT 'in_progress' COMMENT '进度：in_progress|finished|suspended（合成口径）',
    created_at          DATETIME      NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '入库时间',
    PRIMARY KEY (id),
    KEY idx_jty_project_dept_status (dept_id, progress_status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='问数业务·项目（合成结构样例，禁入真实业务数据）';

-- -----------------------------------------------------------------------------
-- 3) 合同汇总视图（部门粒度：合同数 / 合同金额 / 回款金额 / 回款率）
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_jty_contract_summary AS
SELECT
    dept_id                                                              AS dept_id,
    COUNT(*)                                                             AS contract_count,
    SUM(contract_amount_wan)                                             AS total_contract_amount_wan,
    SUM(collected_amount_wan)                                            AS total_collected_amount_wan,
    ROUND(SUM(collected_amount_wan) / NULLIF(SUM(contract_amount_wan), 0), 4)
                                                                         AS collection_rate,
    MIN(sign_date)                                                       AS earliest_sign_date,
    MAX(sign_date)                                                       AS latest_sign_date
FROM jty_contract
GROUP BY dept_id;

-- -----------------------------------------------------------------------------
-- 4) 项目进度视图（部门 × 进度状态粒度：项目数 / 计划产值 / 实际产值 / 完成率）
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_jty_project_progress AS
SELECT
    dept_id                                                              AS dept_id,
    progress_status,
    COUNT(*)                                                             AS project_count,
    SUM(plan_output_wan)                                                 AS total_plan_output_wan,
    SUM(actual_output_wan)                                               AS total_actual_output_wan,
    ROUND(SUM(actual_output_wan) / NULLIF(SUM(plan_output_wan), 0), 4)
                                                                         AS output_completion_rate,
    MAX(actual_finish_date)                                              AS latest_actual_finish_date
FROM jty_project
GROUP BY dept_id, progress_status;
