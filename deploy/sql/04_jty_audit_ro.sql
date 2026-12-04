-- =============================================================================
-- 04_jty_audit_ro.sql —— 运营审计专用只读账号 jty_audit_ro（红线 6/7 · Phase 1C 分支 deploy）
-- 依据：CLAUDE.md 第 2 节红线 6（看板只读视图 + 只读账号 jty_audit_ro）、
--       00_plan.md §3-K2（GRANT 仅 SELECT 于全部 v_jty_* 视图）。
-- 口径：
--   1. 仅授予 6 个 v_jty_* 视图的 SELECT（03 号 4 个审计视图 + 05 号 2 个问数业务视图），
--      不授予任何基表 / 其他对象权限；
--   2. 本文件严禁出现任何 INSERT / UPDATE / DELETE 及任何写类授权（红线 6 + 派单 B3）；
--      含 REVOKE / 删除匿名账号的加固语句（防默认匿名访问）；
--   3. 密码为纯占位符（红线 7）：生产部署严禁执行本文件原文，必须以环境变量注入的高熵
--      口令替换后再执行，!env 形态：部署包装脚本读取 ${JTY_AUDIT_RO_PASSWORD}
--      （见 deploy/.env.example 口径），MySQL 侧执行
--      CREATE USER ... IDENTIFIED BY '<运行时注入>'（禁止口令落任何入库文件）。
-- 视图归属库：bisheng（deploy/docker-compose.jty.yml 的 MYSQL_DATABASE 默认值）。
-- =============================================================================

-- 1) 创建专用只读账号（密码占位符 CHANGE_ME_HIGH_ENTROPY，生产由环境变量注入替换）
CREATE USER IF NOT EXISTS 'jty_audit_ro'@'localhost'
    IDENTIFIED BY 'CHANGE_ME_HIGH_ENTROPY';

-- 2) 仅 SELECT：全部 v_jty_* 视图（6 个，恰为 semantic_catalog allowed_views 全集）
GRANT SELECT ON `bisheng`.`v_jty_daily_chat_metrics`   TO 'jty_audit_ro'@'localhost';
GRANT SELECT ON `bisheng`.`v_jty_dept_token_usage`     TO 'jty_audit_ro'@'localhost';
GRANT SELECT ON `bisheng`.`v_jty_kb_asset_summary`     TO 'jty_audit_ro'@'localhost';
GRANT SELECT ON `bisheng`.`v_jty_audit_events`         TO 'jty_audit_ro'@'localhost';
GRANT SELECT ON `bisheng`.`v_jty_contract_summary`     TO 'jty_audit_ro'@'localhost';
GRANT SELECT ON `bisheng`.`v_jty_project_progress`     TO 'jty_audit_ro'@'localhost';

-- 3) 加固：回收匿名账号的全部权限并删除匿名账号（防 MySQL 默认匿名访问）
REVOKE ALL PRIVILEGES, GRANT OPTION FROM ''@'localhost';
DROP USER IF EXISTS ''@'localhost';
