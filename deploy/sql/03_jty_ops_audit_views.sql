-- =============================================================================
-- 03_jty_ops_audit_views.sql —— 运营审计只读视图（红线 6 · Phase 1C 分支 deploy）
-- 依据：docs/交通院企业AI平台实施方案.md §6.3 关键代码示例 5（只读运营审计视图 DDL）
--       视图字段名照实施方案原文（chat_message / department / knowledge /
--       knowledgefile / audit_log / jty_llm_usage_log）。
-- 视图集（恰 4 个，与分支 A semantic_catalog.yaml 对齐，见 00_plan.md §3-K2）：
--   v_jty_daily_chat_metrics / v_jty_dept_token_usage /
--   v_jty_kb_asset_summary   / v_jty_audit_events
-- 本文件只创建视图（零修改 BISHENG 原生表）；jty_llm_usage_log 表 DDL
-- 已由 deploy/sql/01_jty_llm_usage_log.sql 交付（Phase 1A），此处不重复建表。
--
-- ⚠ 部署前必须核验：先对 v3.0.2 实例运行
--     SHOW COLUMNS FROM chat_message / knowledge / knowledgefile / audit_log;
--   核验时间字段名、operator 字段名及 knowledgefile.status 枚举码后再创建视图。
--   已登记的类型差异核验点：实施方案 §6.3 示例中 jty_llm_usage_log.dept_id /
--   user_id 为 INT，而本仓 01 号表为 VARCHAR(64)（网关注入 X-JTY-*-Id 口径）；
--   本文件视图仅引用字段名不写类型，JOIN 兼容性以部署期 SHOW COLUMNS 实测为准。
-- 红线 7：本文件不含任何真实业务数据 / 真实内网地址 / 任何口令。
-- =============================================================================

-- -----------------------------------------------------------------------------
-- 1) 每日对话运营指标（DAU / 活跃会话 / 用户提问数 / AI 回答数，近 90 天）
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_jty_daily_chat_metrics AS
SELECT
    DATE(cm.create_time)                          AS stat_date,
    COUNT(DISTINCT cm.user_id)                    AS dau_users,
    COUNT(DISTINCT cm.chat_id)                    AS active_sessions,
    SUM(CASE WHEN cm.is_bot = 0 THEN 1 ELSE 0 END) AS user_questions,
    SUM(CASE WHEN cm.is_bot = 1 THEN 1 ELSE 0 END) AS ai_answers
FROM chat_message cm
WHERE cm.create_time >= DATE_SUB(CURDATE(), INTERVAL 90 DAY)
GROUP BY DATE(cm.create_time);

-- -----------------------------------------------------------------------------
-- 2) 部门 Token 用量聚合（按日 × 部门 × 调用端 × 模型；数据源 jty_llm_usage_log）
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_jty_dept_token_usage AS
SELECT
    DATE(u.created_at)                                          AS stat_date,
    COALESCE(d.name, '未归属部门')                                AS dept_name,
    u.client_type,
    u.model_name,
    COUNT(*)                                                    AS call_count,
    SUM(u.prompt_tokens)                                        AS total_prompt_tokens,
    SUM(u.completion_tokens)                                    AS total_completion_tokens,
    ROUND(AVG(u.latency_ms), 0)                                 AS avg_latency_ms,
    SUM(CASE WHEN u.status_code >= 400 THEN 1 ELSE 0 END)       AS error_count
FROM jty_llm_usage_log u
LEFT JOIN department d ON d.dept_id = u.dept_id
GROUP BY DATE(u.created_at), COALESCE(d.name, '未归属部门'), u.client_type, u.model_name;

-- -----------------------------------------------------------------------------
-- 3) 知识库资产汇总（空间粒度：目录数 / 文档数 / 最后更新时间）
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_jty_kb_asset_summary AS
SELECT
    k.id                                          AS space_id,
    k.name                                        AS space_name,
    COUNT(CASE WHEN kf.file_type = 0 THEN 1 END)  AS folder_count,
    COUNT(CASE WHEN kf.file_type = 1 THEN 1 END)  AS doc_count,
    MAX(kf.update_time)                           AS last_updated_at
FROM knowledge k
LEFT JOIN knowledgefile kf ON kf.knowledge_id = k.id
WHERE k.type = 3
GROUP BY k.id, k.name;

-- -----------------------------------------------------------------------------
-- 4) 审计事件流（近 180 天 audit_log 原样只读投影）
-- -----------------------------------------------------------------------------
CREATE OR REPLACE VIEW v_jty_audit_events AS
SELECT
    a.id,
    a.create_time AS event_time,
    a.action,
    a.target_id,
    a.reason,
    a.metadata
FROM audit_log a
WHERE a.create_time >= DATE_SUB(NOW(), INTERVAL 180 DAY);
