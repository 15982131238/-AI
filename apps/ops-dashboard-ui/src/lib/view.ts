/**
 * src/lib/view.ts —— 看板取数纯函数（时间过滤 / 指标计算 / 聚合 / 行整理）
 *
 * 全部为纯函数，不产生任何界面文案；列名一律经 src/lib/types.ts 的 COL 常量访问。
 * 「宽松取列」：列缺失或非数值按 0 / 空处理，不因后端列演进而崩溃。
 * 界面文案（中文列名、提示语等）统一在 src/lib/labels.ts 与 src/lib/auditActions.ts。
 */

import { parseDetailObject, pickNumber, pickText } from './api';
import { CLIENT_TYPE_ORDER, COL } from './types';
import type { AuditViewRow, TimeRange } from './types';

/** 时间范围 → 天数 */
export function timeRangeDays(range: TimeRange): number {
  if (range === '7d') {
    return 7;
  }
  if (range === '30d') {
    return 30;
  }
  return 90;
}

/** 今天（本地时区）的 YYYY-MM-DD；纯函数化便于核对（真实运行取系统时钟） */
export function todayPrefix(now: Date = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

/** 统计区间（闭区间，YYYY-MM-DD） */
export interface DateRange {
  start: string;
  end: string;
}

/** 时间范围 → 统计区间 [今天-(days-1), 今天]（与 filterRowsByRecentDays 同一口径） */
export function resolveDateRange(range: TimeRange, now: Date = new Date()): DateRange {
  const start = new Date(now);
  start.setDate(start.getDate() - (timeRangeDays(range) - 1));
  return { start: todayPrefix(start), end: todayPrefix(now) };
}

/** 取行内日期字符串（YYYY-MM-DD 前缀口径，DATETIME 取前 10 字符） */
function rowDatePrefix(row: AuditViewRow, keys: readonly string[]): string | null {
  const text = pickText(row, keys);
  if (text === null) {
    return null;
  }
  return text.slice(0, 10);
}

/**
 * 按「日期列 ∈ 统计区间」过滤行。
 * 日期无法解析的行予以保留（宁可多显示，也不静默丢弃记录）。
 */
export function filterRowsByRecentDays(
  rows: readonly AuditViewRow[],
  dateKeys: readonly string[],
  range: TimeRange,
  now: Date = new Date(),
): AuditViewRow[] {
  const { start, end } = resolveDateRange(range, now);
  return rows.filter((row) => {
    const prefix = rowDatePrefix(row, dateKeys);
    if (prefix === null || prefix.length !== 10) {
      return true;
    }
    return prefix >= start && prefix <= end;
  });
}

/** 日活口径：按统计日升序排序后取最新一天 */
export function latestDailyRow(
  rows: readonly AuditViewRow[],
  dateKeys: readonly string[] = [COL.statDate],
): AuditViewRow | null {
  if (rows.length === 0) {
    return null;
  }
  const sorted = [...rows].sort((a, b) => {
    const da = rowDatePrefix(a, dateKeys) ?? '';
    const db = rowDatePrefix(b, dateKeys) ?? '';
    return da.localeCompare(db);
  });
  return sorted[sorted.length - 1];
}

/** 行集求和（每行取 keys 中第一个数值单元格；列缺失或非数值按 0 计） */
export function sumNumber(rows: readonly AuditViewRow[], keys: readonly string[]): number {
  let total = 0;
  for (const row of rows) {
    const value = pickNumber(row, keys);
    if (value !== null) {
      total += value;
    }
  }
  return total;
}

/** 多列求和：每行把 keys 中所有数值单元格相加（Token 消耗 = 提示 + 补全） */
export function sumColumns(rows: readonly AuditViewRow[], keys: readonly string[]): number {
  let total = 0;
  for (const row of rows) {
    for (const key of keys) {
      const value = pickNumber(row, [key]);
      if (value !== null) {
        total += value;
      }
    }
  }
  return total;
}

/** 行集内是否存在任一数值单元格（用于区分「合计为 0」与「列缺失」） */
export function hasNumericValue(rows: readonly AuditViewRow[], keys: readonly string[]): boolean {
  return rows.some((row) => pickNumber(row, keys) !== null);
}

// ---------------------------------------------------------------------------
// 各部门调用分布
// ---------------------------------------------------------------------------

/** 左图度量：calls = 调用量；tokens = Token 用量（提示 + 补全） */
export type DeptMetric = 'calls' | 'tokens';

export interface DeptMetricAggregate {
  /** 部门名（原始值；为空串表示未归属，展示文案由 labels 负责中文化） */
  deptName: string;
  value: number;
}

/** 按部门聚合调用量或 Token 用量，降序（同值按部门名排序，保证结果稳定） */
export function aggregateDeptMetric(
  rows: readonly AuditViewRow[],
  metric: DeptMetric,
): DeptMetricAggregate[] {
  const byDept = new Map<string, number>();
  for (const row of rows) {
    const deptName = pickText(row, [COL.deptName]) ?? '';
    const value = metric === 'calls'
      ? pickNumber(row, [COL.callCount]) ?? 0
      : (pickNumber(row, [COL.promptTokens]) ?? 0) + (pickNumber(row, [COL.completionTokens]) ?? 0);
    byDept.set(deptName, (byDept.get(deptName) ?? 0) + value);
  }
  return [...byDept.entries()]
    .map(([deptName, value]) => ({ deptName, value }))
    .sort((a, b) => b.value - a.value || a.deptName.localeCompare(b.deptName, 'zh-CN'));
}

/**
 * 取用量最高的前 limit 个部门。
 * limit 为负数或非数值时视为 0；空数据返回空数组，绝不产生占位项。
 */
export function topDepartments(
  list: readonly DeptMetricAggregate[],
  limit: number,
): DeptMetricAggregate[] {
  const count = Number.isFinite(limit) ? Math.trunc(limit) : 0;
  return list.slice(0, Math.max(0, count));
}

// ---------------------------------------------------------------------------
// Token 趋势
// ---------------------------------------------------------------------------

export interface DailyTokenSeries {
  /** 调用端类型（原始值，展示文案由 labels 负责中文化） */
  clientType: string;
  /** 与 dates 对齐的每日 Token 用量（当天无记录补 0） */
  values: number[];
}

export interface DailyTokenTrend {
  /** 升序去重的统计日（YYYY-MM-DD） */
  dates: string[];
  /** 仅包含有数据的调用端类型（无数据的类型不产生空序列） */
  series: DailyTokenSeries[];
}

/**
 * 按日 × 调用端类型聚合 Token 用量（提示 + 补全）。
 * 日期无法解析的行不进入按日趋势；序列顺序固定为 CLIENT_TYPE_ORDER 在前、其余类型按名称在后。
 */
export function aggregateDailyTokens(rows: readonly AuditViewRow[]): DailyTokenTrend {
  const dateSet = new Set<string>();
  const byType = new Map<string, Map<string, number>>();
  for (const row of rows) {
    const date = rowDatePrefix(row, [COL.statDate]);
    if (date === null || date.length !== 10) {
      continue;
    }
    const clientType = pickText(row, [COL.clientType]) ?? '';
    const value = (pickNumber(row, [COL.promptTokens]) ?? 0) + (pickNumber(row, [COL.completionTokens]) ?? 0);
    dateSet.add(date);
    const perDate = byType.get(clientType) ?? new Map<string, number>();
    perDate.set(date, (perDate.get(date) ?? 0) + value);
    byType.set(clientType, perDate);
  }
  const dates = [...dateSet].sort();
  const rankOf = (clientType: string): number => {
    const index = CLIENT_TYPE_ORDER.indexOf(clientType);
    return index === -1 ? CLIENT_TYPE_ORDER.length : index;
  };
  const series = [...byType.entries()]
    .sort((a, b) => rankOf(a[0]) - rankOf(b[0]) || a[0].localeCompare(b[0]))
    .map(([clientType, perDate]) => ({
      clientType,
      values: dates.map((date) => perDate.get(date) ?? 0),
    }));
  return { dates, series };
}

// ---------------------------------------------------------------------------
// 审计事件与知识空间明细（行整理，不含文案）
// ---------------------------------------------------------------------------

export interface AuditEventItem {
  /** 时间（原始文本） */
  time: string | null;
  /** 动作类型（原始值；为空表示平台未标注类型） */
  action: string | null;
  /** 操作对象编号 */
  target: string | null;
  /** 说明（操作者或平台填写的文字） */
  reason: string | null;
  /** 结构化详情（仅对象形态；解析不出为 null，界面不得原样展示原始文本） */
  detail: Record<string, unknown> | null;
}

/** 审计事件行整理：按时间倒序（最新在前）；时间相同的记录保持原有先后顺序 */
export function toAuditEvents(rows: readonly AuditViewRow[]): AuditEventItem[] {
  return rows
    .map((row) => ({
      time: pickText(row, [COL.eventTime]),
      action: pickText(row, [COL.action]),
      target: pickText(row, [COL.targetId]),
      reason: pickText(row, [COL.reason]),
      detail: parseDetailObject(row[COL.detail]),
    }))
    .sort((a, b) => (b.time ?? '').localeCompare(a.time ?? ''));
}

export interface KbSpaceItem {
  name: string | null;
  docCount: number | null;
  folderCount: number | null;
  lastUpdated: string | null;
}

/** 知识空间明细行整理（保持视图返回顺序，数量缺失时为 null） */
export function toKbSpaces(rows: readonly AuditViewRow[]): KbSpaceItem[] {
  return rows.map((row) => ({
    name: pickText(row, [COL.spaceName]),
    docCount: pickNumber(row, [COL.docCount]),
    folderCount: pickNumber(row, [COL.folderCount]),
    lastUpdated: pickText(row, [COL.lastUpdatedAt]),
  }));
}

// ---------------------------------------------------------------------------
// 展示用格式化（数字与日期，不含文案）
// ---------------------------------------------------------------------------

const DATE_PREFIX_RE = /^\d{4}-\d{2}-\d{2}$/;
const DATE_TIME_RE = /^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2})(?::(\d{2}))?/;

/** 日期 → 月-日（如 11-27）；不是标准日期时原样返回 */
export function monthDay(datePrefix: string): string {
  return DATE_PREFIX_RE.test(datePrefix) ? datePrefix.slice(5) : datePrefix;
}

/** 时间文本整理：2026-11-27T09:12:33 → 2026-11-27 09:12:33（去掉秒以后的小数与时区标记；无法识别时原样返回） */
export function formatDateTime(text: string): string {
  const matched = DATE_TIME_RE.exec(text);
  if (matched === null) {
    return text;
  }
  const seconds = matched[3] !== undefined ? `:${matched[3]}` : '';
  return `${matched[1]} ${matched[2]}${seconds}`;
}

/** 年份（YYYY-MM-DD → YYYY）；不是标准日期时返回空串 */
export function yearOf(datePrefix: string): string {
  return DATE_PREFIX_RE.test(datePrefix) ? datePrefix.slice(0, 4) : '';
}

/** 数字千分位展示 */
export function formatNumber(value: number): string {
  return value.toLocaleString('zh-CN');
}

/** 坐标轴用的紧凑数字：万 / 亿为单位，避免轴标签过长 */
export function formatAxisNumber(value: number): string {
  if (!Number.isFinite(value)) {
    return '';
  }
  const compact = (divided: number, unit: string): string => {
    const rounded = Math.round(divided * 10) / 10;
    return `${rounded % 1 === 0 ? rounded.toFixed(0) : rounded.toFixed(1)}${unit}`;
  };
  const abs = Math.abs(value);
  if (abs >= 100000000) {
    return compact(value / 100000000, '亿');
  }
  if (abs >= 10000) {
    return compact(value / 10000, '万');
  }
  return formatNumber(value);
}
