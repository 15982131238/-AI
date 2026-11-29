/**
 * src/lib/types.ts —— 看板数据形态（K3 契约：GET /ext-api/v1/audit/views/{view_name}）
 *
 * 响应外壳 {columns, rows, truncated} 为 K3 契约锁定；各视图行内列名以
 * 实施方案 §6.3 视图 DDL 为期望口径，前端一律「宽松取列」（列缺失显示 --），
 * 不因后端列演进而崩溃。
 */

/** 4 个只读审计视图（K3 白名单枚举，服务端对非法名返回 404） */
export type AuditViewName =
  | 'v_jty_daily_chat_metrics'
  | 'v_jty_dept_token_usage'
  | 'v_jty_kb_asset_summary'
  | 'v_jty_audit_events';

/** 视图名单常量（含顺序，供逐视图拉取与渲染） */
export const AUDIT_VIEW_NAMES: readonly AuditViewName[] = [
  'v_jty_daily_chat_metrics',
  'v_jty_dept_token_usage',
  'v_jty_kb_asset_summary',
  'v_jty_audit_events',
] as const;

/** 单元格仅消费四类标量（K3 只读视图无嵌套结构） */
export type AuditViewCell = string | number | boolean | null;

/** 行：列名 → 标量单元格 */
export type AuditViewRow = Record<string, AuditViewCell>;

/** K3 契约响应外壳 */
export interface AuditViewResponse {
  /** 列名列表（顺序即展示顺序） */
  columns: string[];
  /** 数据行 */
  rows: AuditViewRow[];
  /** 结果集是否被服务端截断（如达上限） */
  truncated: boolean;
}

/** 单视图加载结果（加载中 = resp 与 error 同时为 null） */
export interface ViewLoadResult {
  viewName: AuditViewName;
  resp: AuditViewResponse | null;
  error: string | null;
}

/** 顶栏时间范围（视图 DDL 固定 90/180 天窗口，前端按日期列做展示层过滤） */
export type TimeRange = '7d' | '30d' | '90d';

export interface TimeRangeOption {
  value: TimeRange;
  label: string;
  days: number;
}

export const TIME_RANGE_OPTIONS: readonly TimeRangeOption[] = [
  { value: '7d', label: '近7天', days: 7 },
  { value: '30d', label: '近30天', days: 30 },
  { value: '90d', label: '近90天', days: 90 },
] as const;
