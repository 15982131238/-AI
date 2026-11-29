/**
 * src/lib/view.ts —— 看板取数纯函数（时间过滤 / 部门聚合 / 单元格展示）
 *
 * 全部为纯函数，便于静态验收与后续单测；列名期望口径见实施方案 §6.3 视图 DDL，
 * 前端宽松取列（列缺失显示 --），不因后端列演进而崩溃。
 */

import { pickNumber, pickText } from './api';
import type { AuditViewResponse, AuditViewRow, TimeRange } from './types';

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

/** 取行内日期字符串（YYYY-MM-DD 前缀口径，DATETIME 取前 10 字符） */
function rowDatePrefix(row: AuditViewRow, keys: readonly string[]): string | null {
  const text = pickText(row, keys);
  if (text === null) {
    return null;
  }
  return text.slice(0, 10);
}

/** 今天（本地时区）的 YYYY-MM-DD；纯函数化便于核对（真实运行取系统时钟） */
export function todayPrefix(now: Date = new Date()): string {
  const y = now.getFullYear();
  const m = String(now.getMonth() + 1).padStart(2, '0');
  const d = String(now.getDate()).padStart(2, '0');
  return `${y}-${m}-${d}`;
}

/** 按「日期列 ∈ [今天-(days-1), 今天]」过滤行（日期无法解析的行保留，交由展示层标 --） */
export function filterRowsByRecentDays(
  resp: AuditViewResponse | null,
  dateKeys: readonly string[],
  range: TimeRange,
  now: Date = new Date(),
): AuditViewRow[] {
  if (resp === null) {
    return [];
  }
  const days = timeRangeDays(range);
  const today = new Date(now);
  today.setDate(today.getDate() - (days - 1));
  const startPrefix = todayPrefix(today);
  const endPrefix = todayPrefix(now);
  return resp.rows.filter((row) => {
    const prefix = rowDatePrefix(row, dateKeys);
    if (prefix === null || prefix.length !== 10) {
      return true;
    }
    return prefix >= startPrefix && prefix <= endPrefix;
  });
}

/** 日活对话指标卡口径：按 stat_date 升序排序后取最新一天 */
export function latestDailyRow(
  resp: AuditViewResponse | null,
  dateKeys: readonly string[] = ['stat_date'],
): AuditViewRow | null {
  if (resp === null || resp.rows.length === 0) {
    return null;
  }
  const sorted = [...resp.rows].sort((a, b) => {
    const da = rowDatePrefix(a, dateKeys) ?? '';
    const db = rowDatePrefix(b, dateKeys) ?? '';
    return da.localeCompare(db);
  });
  return sorted[sorted.length - 1];
}

/** 行集求和（列缺失或非数值按 0 计） */
export function sumNumber(rows: AuditViewRow[], keys: readonly string[]): number {
  let total = 0;
  for (const row of rows) {
    const value = pickNumber(row, keys);
    if (value !== null) {
      total += value;
    }
  }
  return total;
}

/** 部门 Token 消耗聚合：按部门名合并提示/补全 Token，降序，供水平条形图 */
export interface DeptTokenAggregate {
  deptName: string;
  totalTokens: number;
}

export function aggregateDeptTokens(
  rows: readonly AuditViewRow[],
  topN: number = 8,
): DeptTokenAggregate[] {
  const byDept = new Map<string, number>();
  for (const row of rows) {
    const deptName = pickText(row, ['dept_name']) ?? '未归属部门';
    const prompt = pickNumber(row, ['total_prompt_tokens']) ?? 0;
    const completion = pickNumber(row, ['total_completion_tokens']) ?? 0;
    byDept.set(deptName, (byDept.get(deptName) ?? 0) + prompt + completion);
  }
  return [...byDept.entries()]
    .map(([deptName, totalTokens]) => ({ deptName, totalTokens }))
    .sort((a, b) => b.totalTokens - a.totalTokens)
    .slice(0, Math.max(1, topN));
}

/** 单元格 → 展示文本（null/缺失 → --；布尔 → 是/否） */
export function cellToText(cell: AuditViewRow[string] | undefined): string {
  if (cell === undefined || cell === null) {
    return '--';
  }
  if (typeof cell === 'boolean') {
    return cell ? '是' : '否';
  }
  return String(cell);
}

/** 数字千分位展示 */
export function formatNumber(value: number): string {
  return value.toLocaleString('zh-CN');
}
