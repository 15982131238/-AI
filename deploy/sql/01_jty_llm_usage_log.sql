-- =============================================================================
-- jty_llm_usage_log —— LLM Token 用量流水表（批次 20261128-2322-phase1a · 红线 8）
-- 用途：jty-model-proxy 异步落账每次模型调用的 Token 用量与耗时，
--       供运营审计看板只读视图（v_jty_dept_token_usage，Phase 1C 交付）聚合。
-- 口径：client_type ∈ {web, desktop_chat, desktop_work, smart_query}
--       与 jty-extensions/app/jty_usage_log.py 的 VALID_CLIENT_TYPES 保持一致。
-- 说明：本批（Phase 1A）交付 DDL；Python 侧 MySQL Sink 实装留 Phase 1C
--       （当前为 jty_usage_log.InMemorySink，按同一 UsageLogSink 协议替换）。
-- =============================================================================

CREATE TABLE IF NOT EXISTS jty_llm_usage_log (
    id                BIGINT       NOT NULL AUTO_INCREMENT COMMENT '自增主键',
    user_id           VARCHAR(64)  NOT NULL COMMENT '用户标识（网关注入 X-JTY-User-Id）',
    dept_id           VARCHAR(64)  NOT NULL COMMENT '部门标识（网关注入 X-JTY-Dept-Id）',
    client_type       VARCHAR(16)  NOT NULL COMMENT '调用端类型：web|desktop_chat|desktop_work|smart_query',
    model_name        VARCHAR(128) NOT NULL COMMENT '模型名称（如 DeepSeek Flash）',
    prompt_tokens     INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '输入 Token 数',
    completion_tokens INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '输出 Token 数',
    latency_ms        INT UNSIGNED NOT NULL DEFAULT 0 COMMENT '上游耗时（毫秒）',
    status_code       SMALLINT     NOT NULL DEFAULT 200 COMMENT 'HTTP 状态码（默认 200，含 400/502/504 等代理侧结果）',
    created_at        DATETIME     NOT NULL DEFAULT CURRENT_TIMESTAMP COMMENT '落账时间',
    PRIMARY KEY (id),
    KEY idx_created_dept (created_at, dept_id),
    KEY idx_user_model (user_id, model_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci
  COMMENT='LLM Token 用量流水（jty-model-proxy 异步写入；红线 8 计量误差<1% 为运行时指标）';
