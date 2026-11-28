-- =============================================================================
-- 02_jty_rbac_init.sql —— RBAC 菜单初始化（幂等）· Phase 1A 分支 dept-rbac
-- 生成器: python scripts/rbac_init.py --emit-sql deploy/sql/02_jty_rbac_init.sql
-- 勿手改本文件；调整菜单契约后重新生成并提交。
--
-- 表结构对照 BISHENG v3.0.2 role_access 模型（GitHub tag v3.0.2 逐字核验）:
--   id 自增主键 / role_id / third_id(菜单键) / type(=99 即 WEB_MENU) /
--   tenant_id(默认 1) / create_time / update_time(ON UPDATE CURRENT_TIMESTAMP)
--
-- 幂等性: 逐键"先 DELETE 后 INSERT"，重复执行最终状态一致、不产生重复行。
-- 红线 5: 普通员工角色仅授 workstation/home/knowledge_space/apps 四键，
--         剔除 channel/subscription/linsight_task_mode/build/create_app/
--         create_knowledge/evaluation/dataset/mark_task/mcp/tool；
--         管理员角色保留 admin/knowledge/model/board，前台关闭 linsight_task_mode。
-- 红线 7: 本文件不含真实部门名/真实人员/任何密钥。
-- =============================================================================

CREATE TABLE IF NOT EXISTS `role_access` (
  `id` INT NOT NULL AUTO_INCREMENT,
  `role_id` INT NOT NULL,
  `third_id` VARCHAR(255) NOT NULL,
  `type` INT NOT NULL,
  `tenant_id` INT NOT NULL DEFAULT '1' COMMENT 'Tenant ID',
  `create_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
  `update_time` DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP ON UPDATE CURRENT_TIMESTAMP,
  PRIMARY KEY (`id`),
  KEY `ix_role_access_role_id` (`role_id`),
  KEY `ix_role_access_tenant_id` (`tenant_id`)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

START TRANSACTION;

-- 普通员工角色：剔除清单 11 键（幂等 DELETE 覆盖）
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'channel';
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'subscription';
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'linsight_task_mode';
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'build';
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'create_app';
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'create_knowledge';
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'evaluation';
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'dataset';
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'mark_task';
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'mcp';
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'tool';

-- 普通员工角色：仅授 4 个菜单键（先删后插，防历史残留）
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'workstation';
INSERT INTO role_access (role_id, third_id, type, tenant_id) VALUES (2, 'workstation', 99, 146);
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'home';
INSERT INTO role_access (role_id, third_id, type, tenant_id) VALUES (2, 'home', 99, 146);
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'knowledge_space';
INSERT INTO role_access (role_id, third_id, type, tenant_id) VALUES (2, 'knowledge_space', 99, 146);
DELETE FROM role_access WHERE role_id = 2 AND type = 99 AND third_id = 'apps';
INSERT INTO role_access (role_id, third_id, type, tenant_id) VALUES (2, 'apps', 99, 146);

-- 管理员角色：保留 admin/knowledge/model/board；前台关闭 linsight_task_mode
DELETE FROM role_access WHERE role_id = 1 AND type = 99 AND third_id = 'linsight_task_mode';
DELETE FROM role_access WHERE role_id = 1 AND type = 99 AND third_id = 'admin';
INSERT INTO role_access (role_id, third_id, type, tenant_id) VALUES (1, 'admin', 99, 146);
DELETE FROM role_access WHERE role_id = 1 AND type = 99 AND third_id = 'knowledge';
INSERT INTO role_access (role_id, third_id, type, tenant_id) VALUES (1, 'knowledge', 99, 146);
DELETE FROM role_access WHERE role_id = 1 AND type = 99 AND third_id = 'model';
INSERT INTO role_access (role_id, third_id, type, tenant_id) VALUES (1, 'model', 99, 146);
DELETE FROM role_access WHERE role_id = 1 AND type = 99 AND third_id = 'board';
INSERT INTO role_access (role_id, third_id, type, tenant_id) VALUES (1, 'board', 99, 146);

COMMIT;

-- 统计: DELETE 20 条 / INSERT 8 条（重复执行行数不变，幂等）