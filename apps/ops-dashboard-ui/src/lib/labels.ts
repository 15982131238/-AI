/**
 * src/lib/labels.ts —— 看板界面文案与展示映射（单一真源）
 *
 * docs/ui-spec.md 第 6 节第 8 条：用户可见面零技术术语。列名、操作类型、状态、调用端
 * 类型一律在这里映射为通俗中文；界面组件只引用本模块导出的文案，不自行拼技术词汇。
 * 「关于」类说明集中在此（ABOUT_LINES），界面其他位置不出现数据来源类脚注。
 *
 * 取数口径（ui-spec 第 4 节 B「布局落地口径」）：
 *   - 日活用户：最新一个统计日的活跃用户数（不随时间范围变化）；
 *   - 知识库文档总数：各知识空间文档数量合计（实时存量，不随时间范围变化）；
 *   - Token 消耗：所选时间范围内提示与补全用量合计；
 *   - 安全拦截次数：所选时间范围内安全拦截类记录数（口径见 auditActions）。
 * 导出「所见即所得」：导出行集与表格使用同一筛选函数，筛选为空时只导出列名（空表）。
 */

import { pickNumber, pickText } from './api';
import {
  actionLabel,
  describeDetail,
  isBlockedAction,
  selectAuditEvents,
} from './auditActions';
import type { AuditRecordScope, DetailItem } from './auditActions';
import type { CsvRow } from './csv';
import { CLIENT_TYPE, COL, TIME_RANGE_OPTIONS } from './types';
import type { AuditViewResponse, AuditViewRow, TimeRange, ViewLoadResult } from './types';
import {
  aggregateDeptMetric,
  filterRowsByRecentDays,
  formatDateTime,
  formatNumber,
  hasNumericValue,
  latestDailyRow,
  monthDay,
  resolveDateRange,
  sumColumns,
  sumNumber,
  toKbSpaces,
  topDepartments,
  yearOf,
} from './view';
import type { AuditEventItem, DateRange, DeptMetric, KbSpaceItem } from './view';

// ---------------------------------------------------------------------------
// 顶栏
// ---------------------------------------------------------------------------
export const PAGE_TITLE = '交勘院AI运营与安全审计看板';
export const BACK_TO_WORKBENCH_LABEL = '返回工作台';
export const ABOUT_LABEL = '关于';
export const ABOUT_TITLE = '关于本看板';
export const TIME_RANGE_LABEL = '时间范围';
export const EXPORT_LABEL = '导出报表';

/** 「关于」说明：用通俗中文交代数据范围与口径（技术细节不在界面出现） */
export const ABOUT_LINES: readonly string[] = [
  '日活用户：取最新一个统计日的活跃用户数，不随时间范围变化。',
  '知识库文档总数：各知识空间当前的文档数量合计，不随时间范围变化。',
  'Token 消耗、各部门调用分布、Token 趋势、安全拦截次数：随所选时间范围变化。',
  '敏感操作与安全审计记录：平台保留最近 180 天，这里展示所选时间范围内的记录。',
  '知识空间明细：当前的实际数量，不随时间范围变化。',
  '以上数据来自平台后台的运营统计与安全审计记录，仅供管理员查看。',
];

// ---------------------------------------------------------------------------
// 通用状态文案
// ---------------------------------------------------------------------------
export const LOADING_LABEL = '加载中…';
export const LOAD_FAILED_LABEL = '暂时无法加载';
export const LOAD_FAILED_MESSAGE = '部分数据暂时无法加载，请稍后重试';
export const RETRY_LABEL = '重试';
export const EMPTY_LABEL = '暂无数据';
export const MISSING_VALUE = '--';
export const SCOPE_RANGE_LABEL = '统计区间';
export const SCOPE_STOCK_LABEL = '实时存量';
export const BLOCKED_TAG_LABEL = '安全拦截';
export const YES_LABEL = '是';
export const NO_LABEL = '否';

// ---------------------------------------------------------------------------
// 鉴权失败固定中文提示（401 与 403 文案不同，不得混用）
// ---------------------------------------------------------------------------
/** 未登录（会话失效）标题 */
export const AUTH_EXPIRED_TITLE = '登录已失效';
/** 未登录（会话失效）说明 */
export const AUTH_EXPIRED_DESCRIPTION = '请返回工作台重新登录后再使用本页面';
/** 已登录但无权限标题 */
export const AUTH_DENIED_TITLE = '无权访问';
/** 已登录但无权限说明 */
export const AUTH_DENIED_DESCRIPTION = '您没有权限查看此页面，请联系管理员开通';
/** 提示页返回工作台链接文案 */
export const AUTH_NOTICE_BACK_LABEL = '返回工作台';

// ---------------------------------------------------------------------------
// 页签（恰两个；「待复核清单」「技能下载排行」待数据接入后再启用，当前不渲染）
// ---------------------------------------------------------------------------
export type DashboardTab = 'audit' | 'kb';

export const DASHBOARD_TABS: readonly { readonly key: DashboardTab; readonly label: string }[] = [
  { key: 'audit', label: '敏感操作与安全审计记录' },
  { key: 'kb', label: '知识空间明细' },
];

// ---------------------------------------------------------------------------
// KPI 四卡
// ---------------------------------------------------------------------------
export const KPI_TITLE_DAU = '日活用户';
export const KPI_TITLE_KB_DOCS = '知识库文档总数';
export const KPI_TITLE_TOKENS = 'Token 消耗';
export const KPI_TITLE_BLOCKED = '安全拦截次数';
/** KPI 区的无障碍名称 */
export const KPI_GROUP_LABEL = '核心指标';
/** 日活卡片在数据未带统计日时的说明（有数值但无法给出「截至某日」） */
export const KPI_NOTE_LATEST_DAY = '取最新一个统计日';

export type KpiKey = 'dau' | 'kbDocs' | 'tokens' | 'blocked';
export type KpiStatus = 'loading' | 'error' | 'ready';

export interface KpiCardModel {
  key: KpiKey;
  title: string;
  status: KpiStatus;
  /** 指标数值（未就绪时为空串；列缺失时为占位符） */
  value: string;
  /** 一行辅助说明（截至日期 / 统计区间 / 实时存量） */
  note: string;
}

// ---------------------------------------------------------------------------
// 图表
// ---------------------------------------------------------------------------
export const DEPT_CHART_TITLE = '各部门调用分布';
export const TREND_CHART_TITLE = 'Token 趋势';
export const TREND_SERIES_NAME = 'Token 用量';

export const DEPT_METRIC_OPTIONS: readonly { readonly value: DeptMetric; readonly label: string }[] = [
  { value: 'calls', label: '调用量' },
  { value: 'tokens', label: 'Token 用量' },
];

/** 左图最多展示的部门数 */
export const DEPT_CHART_TOP_N = 10;

export const CLIENT_TYPE_LABELS: Readonly<Record<string, string>> = {
  [CLIENT_TYPE.web]: '网页端',
  [CLIENT_TYPE.desktopChat]: '桌面端（对话）',
  [CLIENT_TYPE.desktopWork]: '桌面端（工作）',
  [CLIENT_TYPE.smartQuery]: '安全问数页',
};
export const UNKNOWN_CLIENT_TYPE_LABEL = '其他来源';
export const UNASSIGNED_DEPT_LABEL = '未归属部门';

// ---------------------------------------------------------------------------
// 敏感操作与安全审计记录
// ---------------------------------------------------------------------------
export const AUDIT_SCOPE_LABEL = '记录范围';

export const AUDIT_SCOPE_OPTIONS: readonly { readonly value: AuditRecordScope; label: string }[] = [
  { value: 'all', label: '全部记录' },
  { value: 'blocked', label: '仅安全拦截记录' },
];

/** 表格最多展示的记录数（更早的记录可通过导出获得） */
export const AUDIT_TABLE_MAX_ROWS = 50;

export const AUDIT_COLUMNS = {
  time: '时间',
  action: '操作类型',
  blocked: '是否属于安全拦截',
  target: '对象编号',
  reason: '说明',
  detail: '详情',
} as const;

export const DETAIL_SHOW_LABEL = '查看详情';
export const DETAIL_HIDE_LABEL = '收起';
export const DETAIL_EMPTY_LABEL = '暂无可展示的详情';

export interface AuditRowModel {
  key: string;
  timeText: string;
  actionText: string;
  blocked: boolean;
  targetText: string;
  reasonText: string;
  details: DetailItem[];
}

// ---------------------------------------------------------------------------
// 知识空间明细
// ---------------------------------------------------------------------------
export const KB_COLUMNS = {
  name: '知识空间',
  docCount: '文档数',
  folderCount: '目录数',
  lastUpdated: '最近更新',
} as const;

export interface KbRowModel {
  key: string;
  nameText: string;
  docCountText: string;
  folderCountText: string;
  lastUpdatedText: string;
}

// ---------------------------------------------------------------------------
// 口径标签与辅助说明
// ---------------------------------------------------------------------------

/** 统计区间文案，如「统计区间 11-06 ~ 12-05」；跨年时写完整日期 */
export function rangeScopeLabel(range: DateRange): string {
  const sameYear = yearOf(range.start) === yearOf(range.end);
  const start = sameYear ? monthDay(range.start) : range.start;
  const end = sameYear ? monthDay(range.end) : range.end;
  return `${SCOPE_RANGE_LABEL} ${start} ~ ${end}`;
}

/** 时间范围在导出文件名中的写法，如「近30天」 */
export function timeRangeFileLabel(range: TimeRange): string {
  const option = TIME_RANGE_OPTIONS.find((item) => item.value === range);
  return option === undefined ? '' : option.fileLabel;
}

/** 调用端类型 → 通俗中文 */
export function clientTypeLabel(clientType: string): string {
  return CLIENT_TYPE_LABELS[clientType] ?? UNKNOWN_CLIENT_TYPE_LABEL;
}

/** 部门名 → 展示文案（空串表示未归属） */
export function deptLabel(deptName: string): string {
  return deptName === '' ? UNASSIGNED_DEPT_LABEL : deptName;
}

/** 左图辅助说明：无数据时统一「暂无数据」，不产生「展示前 N 个」之类的占位文案 */
export function deptCoverageHint(total: number, shown: number): string {
  if (total <= 0) {
    return EMPTY_LABEL;
  }
  if (shown < total) {
    return `共 ${total} 个部门，图中显示用量最高的前 ${shown} 个`;
  }
  return `共 ${total} 个部门`;
}

/** 审计记录辅助说明：条数、仅显示最近若干条、平台仅提供了一部分 */
export function auditCountHint(total: number, shown: number, capped: boolean): string {
  const parts: string[] = [];
  if (total > shown) {
    parts.push(`仅显示最近 ${shown} 条，导出可获得当前范围内的全部 ${total} 条`);
  } else if (total > 0) {
    parts.push(`共 ${total} 条记录`);
  }
  if (capped) {
    parts.push('记录较多，平台仅提供了一部分');
  }
  return parts.join('；');
}

/** 知识空间明细辅助说明 */
export function kbCountHint(items: readonly KbSpaceItem[]): string {
  if (items.length === 0) {
    return EMPTY_LABEL;
  }
  const counts = items.map((item) => item.docCount);
  if (!counts.some((count) => count !== null)) {
    return `共 ${items.length} 个知识空间`;
  }
  const docs = counts.reduce<number>((total, count) => total + (count ?? 0), 0);
  return `共 ${items.length} 个知识空间，文档合计 ${formatNumber(docs)} 份`;
}

// ---------------------------------------------------------------------------
// KPI 四卡取数
// ---------------------------------------------------------------------------

function kpiFromResult(
  key: KpiKey,
  title: string,
  result: ViewLoadResult,
  compute: (resp: AuditViewResponse) => { value: string; note: string },
): KpiCardModel {
  if (result.resp === null) {
    return result.error === null
      ? { key, title, status: 'loading', value: '', note: '' }
      : { key, title, status: 'error', value: '', note: '' };
  }
  const { value, note } = compute(result.resp);
  return { key, title, status: 'ready', value, note };
}

/** KPI 四卡模型：每卡 = 标题 + 数值 + 一行辅助说明 */
export function buildKpiCards(
  daily: ViewLoadResult,
  token: ViewLoadResult,
  kb: ViewLoadResult,
  audit: ViewLoadResult,
  timeRange: TimeRange,
  now: Date = new Date(),
): KpiCardModel[] {
  const scope = rangeScopeLabel(resolveDateRange(timeRange, now));
  return [
    kpiFromResult('dau', KPI_TITLE_DAU, daily, (resp) => {
      const latest = latestDailyRow(resp.rows);
      const statDate = latest === null ? null : pickText(latest, [COL.statDate]);
      const dau = latest === null ? null : pickNumber(latest, [COL.dauUsers]);
      return {
        value: dau === null ? MISSING_VALUE : formatNumber(dau),
        note: statDate !== null
          ? `截至 ${monthDay(statDate)}`
          : dau === null ? EMPTY_LABEL : KPI_NOTE_LATEST_DAY,
      };
    }),
    kpiFromResult('kbDocs', KPI_TITLE_KB_DOCS, kb, (resp) => {
      const known = resp.rows.length === 0 || hasNumericValue(resp.rows, [COL.docCount]);
      return {
        value: known ? formatNumber(sumNumber(resp.rows, [COL.docCount])) : MISSING_VALUE,
        note: SCOPE_STOCK_LABEL,
      };
    }),
    kpiFromResult('tokens', KPI_TITLE_TOKENS, token, (resp) => {
      const rows = filterRowsByRecentDays(resp.rows, [COL.statDate], timeRange, now);
      const keys = [COL.promptTokens, COL.completionTokens];
      const known = rows.length === 0 || hasNumericValue(rows, keys);
      return { value: known ? formatNumber(sumColumns(rows, keys)) : MISSING_VALUE, note: scope };
    }),
    kpiFromResult('blocked', KPI_TITLE_BLOCKED, audit, (resp) => {
      const rows = filterRowsByRecentDays(resp.rows, [COL.eventTime], timeRange, now);
      const blocked = rows.filter((row) => isBlockedAction(row[COL.action])).length;
      return { value: formatNumber(blocked), note: scope };
    }),
  ];
}

// ---------------------------------------------------------------------------
// 表格行模型
// ---------------------------------------------------------------------------

/** 审计记录 → 表格行（操作类型中文化；未知类型统一「其他操作」） */
export function toAuditRowModels(items: readonly AuditEventItem[]): AuditRowModel[] {
  return items.map((item, index) => ({
    key: `audit-${index}`,
    timeText: item.time === null ? MISSING_VALUE : formatDateTime(item.time),
    actionText: actionLabel(item.action),
    blocked: isBlockedAction(item.action),
    targetText: item.target ?? MISSING_VALUE,
    reasonText: item.reason ?? MISSING_VALUE,
    details: describeDetail(item.detail),
  }));
}

/** 知识空间 → 表格行 */
export function toKbRowModels(items: readonly KbSpaceItem[]): KbRowModel[] {
  return items.map((item, index) => ({
    key: `kb-${index}`,
    nameText: item.name ?? MISSING_VALUE,
    docCountText: item.docCount === null ? MISSING_VALUE : formatNumber(item.docCount),
    folderCountText: item.folderCount === null ? MISSING_VALUE : formatNumber(item.folderCount),
    lastUpdatedText: item.lastUpdated === null ? MISSING_VALUE : formatDateTime(item.lastUpdated),
  }));
}

// ---------------------------------------------------------------------------
// 导出（所见即所得）
// ---------------------------------------------------------------------------

export interface ExportTable {
  /** 中文列名 */
  headers: string[];
  rows: CsvRow[];
}

function joinDetailItem(item: DetailItem): string {
  return `${item.label}：${item.value}`;
}

/**
 * 审计记录导出表：与表格共用同一筛选函数。
 * 筛选结果为空时 rows 为空（仅列名行），绝不回退为导出全量。
 */
export function buildAuditExportTable(
  resp: AuditViewResponse | null,
  timeRange: TimeRange,
  scope: AuditRecordScope,
  now: Date = new Date(),
): ExportTable {
  const items = selectAuditEvents(resp, timeRange, scope, now);
  return {
    headers: [
      AUDIT_COLUMNS.time,
      AUDIT_COLUMNS.action,
      AUDIT_COLUMNS.blocked,
      AUDIT_COLUMNS.target,
      AUDIT_COLUMNS.reason,
      AUDIT_COLUMNS.detail,
    ],
    rows: items.map((item) => [
      item.time === null ? '' : formatDateTime(item.time),
      actionLabel(item.action),
      isBlockedAction(item.action) ? YES_LABEL : NO_LABEL,
      item.target ?? '',
      item.reason ?? '',
      describeDetail(item.detail).map(joinDetailItem).join('；'),
    ]),
  };
}

/** 知识空间明细导出表（实时存量，全部行） */
export function buildKbExportTable(resp: AuditViewResponse | null): ExportTable {
  return {
    headers: [KB_COLUMNS.name, KB_COLUMNS.docCount, KB_COLUMNS.folderCount, KB_COLUMNS.lastUpdated],
    rows: toKbSpaces(resp?.rows ?? []).map((item) => [
      item.name ?? '',
      item.docCount === null ? '' : String(item.docCount),
      item.folderCount === null ? '' : String(item.folderCount),
      item.lastUpdated === null ? '' : formatDateTime(item.lastUpdated),
    ]),
  };
}

/** 页签对应的范围写法：时序页签用时间范围，存量页签写「实时存量」 */
export function tabScopeLabel(tab: DashboardTab, timeRange: TimeRange): string {
  return tab === 'audit' ? timeRangeFileLabel(timeRange) : SCOPE_STOCK_LABEL;
}

/** 导出文件名：页签名_范围_导出时间.csv（页签名与范围均为中文，便于归档识别） */
export function buildExportFilename(tabLabel: string, scopeLabel: string, now: Date = new Date()): string {
  const pad = (value: number): string => String(value).padStart(2, '0');
  const stamp = `${now.getFullYear()}${pad(now.getMonth() + 1)}${pad(now.getDate())}-${pad(now.getHours())}${pad(now.getMinutes())}`;
  return `${tabLabel}_${scopeLabel}_${stamp}.csv`;
}

// ---------------------------------------------------------------------------
// 左图数据（部门中文化 + 取前 N 个）
// ---------------------------------------------------------------------------

export interface DeptChartData {
  /** 图中展示的部门（已按用量降序、取前 N 个并转为展示名） */
  labels: string[];
  values: number[];
  /** 部门总数（用于辅助说明） */
  total: number;
}

export function buildDeptChartData(
  rows: readonly AuditViewRow[],
  metric: DeptMetric,
  topN: number = DEPT_CHART_TOP_N,
): DeptChartData {
  const all = aggregateDeptMetric(rows, metric);
  const shown = topDepartments(all, topN);
  return {
    labels: shown.map((item) => deptLabel(item.deptName)),
    values: shown.map((item) => item.value),
    total: all.length,
  };
}
