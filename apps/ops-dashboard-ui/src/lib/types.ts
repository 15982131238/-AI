/**
 * src/lib/types.ts —— 看板数据形态（K3 契约：GET /ext-api/v1/audit/views/{view_name}）
 *
 * 响应外壳 {columns, rows, truncated} 为 K3 契约锁定；各视图行内列名以
 * deploy/sql/03_jty_ops_audit_views.sql 的视图定义为准，前端一律「宽松取列」
 * （列缺失显示 --），不因后端列演进而崩溃。
 *
 * 本模块与 src/lib/api.ts 是看板内仅有的两个「技术词汇」文件：视图名、原始列名、
 * 契约字段名只允许出现在这里。界面层（组件、页面）与取数纯函数一律经本模块的
 * 常量与中性读取函数访问，不直接书写技术词汇（docs/ui-spec.md 第 6 节第 8 条）。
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

/**
 * 四个数据区的中性别名（界面层经此引用视图，不直接书写视图名）。
 * daily = 每日对话指标；token = 部门 Token 用量；kb = 知识库资产；audit = 审计事件。
 */
export const VIEW = {
  daily: 'v_jty_daily_chat_metrics',
  token: 'v_jty_dept_token_usage',
  kb: 'v_jty_kb_asset_summary',
  audit: 'v_jty_audit_events',
} as const satisfies Record<string, AuditViewName>;

/**
 * 视图列名口径（依据 deploy/sql/03_jty_ops_audit_views.sql，只读；Phase 1D 逐列核对）。
 * 取数与过滤一律经本常量访问，其他文件不直接书写原始列名。
 */
export const COL = {
  // 每日对话指标：stat_date / dau_users / active_sessions / user_questions / ai_answers
  statDate: 'stat_date',
  dauUsers: 'dau_users',
  // 部门 Token 用量：stat_date / dept_name / client_type / model_name / call_count /
  //                 total_prompt_tokens / total_completion_tokens / avg_latency_ms / error_count
  deptName: 'dept_name',
  clientType: 'client_type',
  callCount: 'call_count',
  promptTokens: 'total_prompt_tokens',
  completionTokens: 'total_completion_tokens',
  // 知识库资产：space_id / space_name / folder_count / doc_count / last_updated_at
  spaceName: 'space_name',
  folderCount: 'folder_count',
  docCount: 'doc_count',
  lastUpdatedAt: 'last_updated_at',
  // 审计事件：id / event_time / action / target_id / reason / metadata（详情列的中性别名为 detail）
  eventTime: 'event_time',
  action: 'action',
  targetId: 'target_id',
  reason: 'reason',
  detail: 'metadata',
} as const;

/** 单元格仅消费四类标量（K3 只读视图无嵌套结构，详情字段以文本形式提供） */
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

/**
 * 响应是否因超出平台单次提供上限而不完整。
 * 契约字段的中性读取函数：界面层只调用本函数，不直接书写契约字段名。
 */
export function isResponseCapped(resp: AuditViewResponse | null): boolean {
  return resp !== null && resp.truncated;
}

/** 单视图加载结果（加载中 = resp 与 error 同时为 null） */
export interface ViewLoadResult {
  viewName: AuditViewName;
  resp: AuditViewResponse | null;
  /** 失败原因（仅供浏览器控制台排查，不得直接展示给用户） */
  error: string | null;
}

/** 初始加载态：四视图均为「未加载」（resp 与 error 同时为 null = loading） */
export function createEmptyViewResults(): Record<AuditViewName, ViewLoadResult> {
  return {
    v_jty_daily_chat_metrics: { viewName: 'v_jty_daily_chat_metrics', resp: null, error: null },
    v_jty_dept_token_usage: { viewName: 'v_jty_dept_token_usage', resp: null, error: null },
    v_jty_kb_asset_summary: { viewName: 'v_jty_kb_asset_summary', resp: null, error: null },
    v_jty_audit_events: { viewName: 'v_jty_audit_events', resp: null, error: null },
  };
}

/**
 * 调用端类型取值（依据 deploy/sql/01_jty_llm_usage_log.sql 的列注释与
 * jty-extensions/app/jty_usage_log.py 的 VALID_CLIENT_TYPES，服务端对非法值直接拒绝）。
 */
export const CLIENT_TYPE = {
  web: 'web',
  desktopChat: 'desktop_chat',
  desktopWork: 'desktop_work',
  smartQuery: 'smart_query',
} as const;

/** 图表序列的固定先后顺序（已知类型在前，未知类型按名称排在其后） */
export const CLIENT_TYPE_ORDER: readonly string[] = [
  CLIENT_TYPE.web,
  CLIENT_TYPE.desktopChat,
  CLIENT_TYPE.desktopWork,
  CLIENT_TYPE.smartQuery,
];

/** 顶栏时间范围（前端按日期列做展示层过滤，只作用于时序数据区） */
export type TimeRange = '7d' | '30d' | '90d';

export interface TimeRangeOption {
  value: TimeRange;
  /** 界面显示文案 */
  label: string;
  /** 导出文件名用的紧凑写法（不含空格） */
  fileLabel: string;
  days: number;
}

export const TIME_RANGE_OPTIONS: readonly TimeRangeOption[] = [
  { value: '7d', label: '近 7 天', fileLabel: '近7天', days: 7 },
  { value: '30d', label: '近 30 天', fileLabel: '近30天', days: 30 },
  { value: '90d', label: '近 90 天', fileLabel: '近90天', days: 90 },
] as const;
