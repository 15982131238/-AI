/**
 * src/lib/auditActions.ts —— 审计动作口径（单一真源）
 *
 * 「敏感操作与安全审计记录」页签里的每条记录对应一个动作类型。本模块集中维护三件事：
 *   1. 已知动作类型 → 通俗中文名称；
 *   2. 安全拦截类操作集合（「安全拦截次数」指标与「仅安全拦截记录」筛选共用同一集合）；
 *   3. 展开详情时可展示的字段白名单（字段名中文化；不在白名单内的字段一律不展示）。
 *
 * 口径依据（基座 BISHENG v3.0.2 · 81071da，2026-12-05 只读核对）：
 *   - 动作取值清单：database/models/audit_log.py 的 _UI_VISIBLE_V2_ACTIONS；
 *     另含开放访问中间件对每次调用都写入的 open_api.call。
 *   - 中文底稿：前端 public/locales/zh-Hans/bs.json 的 log.eventTypeEnum；
 *     含英文缩写的条目在此改写为通俗说法（上游原文见各条行尾注）。
 *   - 传统写入路径只填旧列、不填动作列，这类记录的动作为空，同样按「其他操作」展示。
 *
 * 不在已知范围内的动作类型一律显示「其他操作」，且不计入安全拦截次数。
 */

import { filterRowsByRecentDays, formatNumber, toAuditEvents } from './view';
import type { AuditEventItem } from './view';
import { COL } from './types';
import type { AuditViewResponse, AuditViewRow, TimeRange } from './types';

/** 未知或缺失动作类型在界面上的统一名称 */
export const UNKNOWN_ACTION_LABEL = '其他操作';

/** 已知动作类型 → 通俗中文名称 */
export const AUDIT_ACTION_LABELS: Readonly<Record<string, string>> = {
  // ---- 租户 ----
  'tenant.mount': '挂载子租户',
  'tenant.unmount': '解绑子租户',
  'tenant.disable': '停用子租户',
  // ---- 模型供应方 ----
  'llm.server.create': '新建模型供应方',
  'llm.server.update': '更新模型供应方',
  'llm.server.delete': '删除模型供应方',
  // ---- 审批 ----
  'approval.request.submit': '发起审批申请',
  'approval.task.approve': '审批通过',
  'approval.task.reject': '审批拒绝',
  'approval.request.withdraw': '撤回审批申请',
  'approval.route.pass': '分支直接通过',
  'approval.handler.success': '业务执行成功',
  'approval.handler.failed': '业务执行失败',
  'approval.exception.retry': '重试异常流程',
  'approval.exception.assign_approver': '指定异常审批人',
  'approval.exception.cancel': '取消异常审批',
  'approval.flow.update': '更新审批流程',
  'approval.scenario.toggle': '审批场景启停',
  'approval.scenario.create': '创建审批场景',
  'approval.exception.skip_node': '跳过审批节点',
  'approval.menu_access.revoke_grant': '撤回菜单授权',
  // ---- 开放访问（含英文缩写的上游文案已改写为通俗说法）----
  'open_api.call': '外部系统访问',
  'open_api.service_account.create': '创建服务账号',
  'open_api.service_account.update': '更新服务账号',
  'open_api.service_account.enable': '启用服务账号',
  'open_api.service_account.disable': '停用服务账号',
  'open_api.service_account.delete': '删除服务账号',
  'open_api.api_key.issue': '签发访问密钥', // 上游：签发 API 密钥
  'open_api.api_key.update': '更新访问密钥', // 上游：更新 API 密钥
  'open_api.api_key.revoke': '撤销访问密钥', // 上游：撤销 API 密钥
  'open_api.api_key.revoke_all': '批量撤销访问密钥', // 上游：批量撤销 API 密钥
  'open_api.api_key.expire': '访问密钥到期失效', // 上游：API 密钥到期失效
  'open_api.api_key.invalidate_by_subject': '所属账号停用致密钥失效', // 上游：主体停用致密钥失效
  'open_api.grant.add': '新增资源授权',
  'open_api.grant.update': '变更资源授权',
  'open_api.grant.remove': '撤销资源授权',
  'open_api.grant.remove_all': '批量撤销资源授权',
  'open_api.share_link.revoke': '撤销分享链接',
  'open_api.share_link.expire': '分享链接到期',
  'open_api.ws.connect': '外部系统建立长连接', // 上游：开放 API 建立长连接
  'open_api.mcp.tool_call': '外部工具调用', // 上游：MCP 工具调用
  // ---- 托管应用 ----
  'app.publish': '托管应用上线',
  'app.publish_pending': '托管应用待上线（资源不足）',
  'app.manual_publish': '托管应用手动上线',
  'app.stop': '托管应用下线',
  'app.resume': '托管应用恢复上线',
  'app.delete': '托管应用删除',
  'app.delete_hook_failed': '托管应用删除后置处理失败',
  'app.meta_update': '托管应用信息更新', // 上游：托管应用元信息更新
  'app.data_row_edit': '托管应用数据编辑',
  'app.data_export': '托管应用数据导出',
  'app.data_restore': '恢复托管应用数据快照',
  'app.visibility_change': '可见范围变更',
  'app.tier_update': '资源档位调整',
  // ---- 托管应用发布流程 ----
  'app.release.submit': '提交发布',
  'app.release.precheck_failed': '托管预检失败',
  'app.release.scan_blocked': '密钥扫描阻断',
  'app.release.version_created': '生成版本记录',
  'app.release.approval_created': '生成发布审批单',
  'app.release.approval_exception': '审批异常（审批人为空）',
  'app.release.self_approval': '自审通过',
  'app.release.approved': '发布审批通过',
  'app.release.rejected': '发布审批驳回',
  'app.release.withdrawn': '撤回发布申请',
  'app.release.cancelled': '发布申请取消',
  'app.release.online': '发布上线',
  'app.release.pending_online': '待上线（未能启动）',
  'app.release.iteration_failed': '新版本未上线（线上未受影响）',
  'app.release.schema_migration_failed': '数据表迁移失败，未上线',
  'app.release.manual_publish': '手动上线',
  'app.release.capability_declared': '声明能力依赖',
  'app.release.preview_started': '拉起审批预览实例',
  'app.release.preview_reclaimed': '回收审批预览实例',
  'app.release.rollback': '发布回滚',
  'app.secret.set': '保存应用环境变量',
  'app.secret.delete': '删除应用环境变量',
  'app.secret.rebuild': '确认重建应用实例',
};

/**
 * 安全拦截类操作集合（Phase 1D 口径：被平台或审批流程拒绝、未放行的操作）。
 * 「安全拦截次数」指标与「仅安全拦截记录」筛选共用本常量；调整口径只改这一处。
 * 不在集合内的动作类型（含未知类型）一律不计入。
 */
export const SECURITY_BLOCKED_ACTIONS: readonly string[] = [
  'app.release.scan_blocked',
  'app.release.precheck_failed',
  'app.release.rejected',
  'approval.task.reject',
] as const;

function normalizeAction(action: unknown): string {
  return typeof action === 'string' ? action.trim().toLowerCase() : '';
}

/** 动作类型是否在已知范围内 */
export function isKnownAction(action: unknown): boolean {
  const key = normalizeAction(action);
  return key !== '' && Object.prototype.hasOwnProperty.call(AUDIT_ACTION_LABELS, key);
}

/** 动作类型是否属于安全拦截类 */
export function isBlockedAction(action: unknown): boolean {
  const key = normalizeAction(action);
  return key !== '' && SECURITY_BLOCKED_ACTIONS.includes(key);
}

/** 动作类型 → 通俗中文名称（未知或缺失统一为「其他操作」） */
export function actionLabel(action: unknown): string {
  const key = normalizeAction(action);
  return isKnownAction(key) ? AUDIT_ACTION_LABELS[key] : UNKNOWN_ACTION_LABEL;
}

/** 统计行集中属于安全拦截类的记录数（未知动作类型不计入） */
export function countBlockedRows(rows: readonly AuditViewRow[]): number {
  return rows.reduce((count, row) => (isBlockedAction(row[COL.action]) ? count + 1 : count), 0);
}

/** 审计记录筛选范围：all = 全部记录；blocked = 仅安全拦截记录 */
export type AuditRecordScope = 'all' | 'blocked';

/**
 * 当前筛选范围内的审计记录（时间倒序）。
 * 导出与表格共用本函数，保证「所见即所得」；筛选结果为空时返回空数组，不做任何回退。
 */
export function selectAuditEvents(
  resp: AuditViewResponse | null,
  range: TimeRange,
  scope: AuditRecordScope,
  now: Date = new Date(),
): AuditEventItem[] {
  const rows = filterRowsByRecentDays(resp?.rows ?? [], [COL.eventTime], range, now);
  const items = toAuditEvents(rows);
  return scope === 'blocked' ? items.filter((item) => isBlockedAction(item.action)) : items;
}

// ---------------------------------------------------------------------------
// 展开详情：可展示字段的白名单（字段名中文化）
// ---------------------------------------------------------------------------

interface DetailFieldSpec {
  /** 详情内的原始字段名 */
  key: string;
  /** 中文字段名 */
  label: string;
  /** enum = 取值需在 values 内；number = 数值（千分位）；code = 编号类数值（不加千分位）；id = 编号；text = 文字 */
  kind: 'enum' | 'number' | 'code' | 'id' | 'text';
  values?: Readonly<Record<string, string>>;
}

export interface DetailItem {
  label: string;
  value: string;
}

/** 详情文字的最大展示长度（超出部分以省略号收尾，完整内容不展示） */
export const DETAIL_TEXT_MAX_LENGTH = 120;

/**
 * 详情字段白名单。
 * 不在此表内的字段（含各类追踪编号、身份细节、嵌套结构）一律不展示 —— 详情为自由结构，
 * 基座自身的审计页同样只输出派生命名字段、从不原样输出（api/services/audit_log.py）。
 */
const DETAIL_FIELDS: readonly DetailFieldSpec[] = [
  { key: 'result', label: '处理结果', kind: 'enum', values: { success: '成功', succeeded: '成功', ok: '成功', failed: '失败', failure: '失败', error: '出错' } },
  { key: 'channel', label: '调用渠道', kind: 'enum', values: { mcp: '外部工具通道' } },
  { key: 'actor_kind', label: '操作者类型', kind: 'enum', values: { natural_person: '个人用户', service_account: '服务账号', system: '系统' } },
  { key: 'http_status', label: '响应状态码', kind: 'code' },
  { key: 'error_code', label: '错误代码', kind: 'code' },
  { key: 'latency_ms', label: '耗时（毫秒）', kind: 'number' },
  { key: 'version_no', label: '版本号', kind: 'code' },
  { key: 'app_id', label: '应用编号', kind: 'id' },
  { key: 'actor_id', label: '操作者编号', kind: 'id' },
  { key: 'credential_id', label: '凭据编号', kind: 'id' },
  { key: 'reason', label: '原因', kind: 'text' },
];

function formatDetailValue(spec: DetailFieldSpec, value: unknown): string | null {
  // 只接受字符串与数值；空值、布尔、嵌套结构（对象 / 数组）一律不展示
  if (typeof value !== 'string' && typeof value !== 'number') {
    return null;
  }
  const text = typeof value === 'number' ? String(value) : value.trim();
  switch (spec.kind) {
    case 'enum': {
      const label = spec.values?.[text];
      return label === undefined ? null : label;
    }
    case 'code': {
      const num = typeof value === 'number' ? value : Number(text);
      if (text === '' || !Number.isFinite(num)) {
        return null;
      }
      // 编号类数值（状态码、错误代码、版本号）按原样输出，不加千分位
      return typeof value === 'number' ? String(value) : text;
    }
    case 'number': {
      const num = typeof value === 'number' ? value : Number(text);
      return text !== '' && Number.isFinite(num) ? formatNumber(num) : null;
    }
    case 'id': {
      return text !== '' && text.length <= 64 ? text : null;
    }
    default: {
      if (text === '') {
        return null;
      }
      return text.length > DETAIL_TEXT_MAX_LENGTH ? `${text.slice(0, DETAIL_TEXT_MAX_LENGTH)}…` : text;
    }
  }
}

/**
 * 结构化详情 → 「中文字段名 + 取值」清单。
 * 只输出白名单内且取值可识别的字段；无内容时返回空数组（界面显示「暂无可展示的详情」）。
 */
export function describeDetail(detail: Record<string, unknown> | null): DetailItem[] {
  if (detail === null) {
    return [];
  }
  const items: DetailItem[] = [];
  for (const spec of DETAIL_FIELDS) {
    if (!Object.prototype.hasOwnProperty.call(detail, spec.key)) {
      continue;
    }
    const text = formatDetailValue(spec, detail[spec.key]);
    if (text !== null) {
      items.push({ label: spec.label, value: text });
    }
  }
  return items;
}
