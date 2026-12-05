import { describe, expect, it } from 'vitest';
import {
  aggregateDailyTokens,
  aggregateDeptMetric,
  filterRowsByRecentDays,
  formatAxisNumber,
  formatDateTime,
  formatNumber,
  hasNumericValue,
  latestDailyRow,
  monthDay,
  resolveDateRange,
  sumColumns,
  sumNumber,
  timeRangeDays,
  toAuditEvents,
  toKbSpaces,
  todayPrefix,
  topDepartments,
  yearOf,
} from '../view';
import { CLIENT_TYPE, COL } from '../types';
import type { AuditViewRow } from '../types';

/**
 * src/lib/view.ts 纯函数单测（数据全部为合成脱敏样例）。
 * 重点覆盖派单点名的缺陷：空数据不得产生「前 N 个」占位项。
 */

/** 固定基准时刻：2026-12-05 10:00（本地时区） */
const NOW = new Date(2026, 11, 5, 10, 0, 0);

function tokenRow(
  statDate: string,
  deptName: string | null,
  clientType: string,
  calls: number,
  prompt: number,
  completion: number,
): AuditViewRow {
  return {
    [COL.statDate]: statDate,
    [COL.deptName]: deptName,
    [COL.clientType]: clientType,
    [COL.callCount]: calls,
    [COL.promptTokens]: prompt,
    [COL.completionTokens]: completion,
  };
}

describe('时间范围与统计区间', () => {
  it('时间范围映射为天数', () => {
    expect(timeRangeDays('7d')).toBe(7);
    expect(timeRangeDays('30d')).toBe(30);
    expect(timeRangeDays('90d')).toBe(90);
  });

  it('统计区间为闭区间：今天-(天数-1) ~ 今天，跨月正确', () => {
    expect(resolveDateRange('30d', NOW)).toEqual({ start: '2026-11-06', end: '2026-12-05' });
    expect(resolveDateRange('7d', NOW)).toEqual({ start: '2026-11-29', end: '2026-12-05' });
    expect(todayPrefix(NOW)).toBe('2026-12-05');
  });

  it('统计区间跨年时起止日期带年份', () => {
    const range = resolveDateRange('90d', new Date(2026, 0, 15, 8, 0, 0));
    expect(range.end).toBe('2026-01-15');
    expect(range.start).toBe('2025-10-18');
    expect(yearOf(range.start)).toBe('2025');
    expect(yearOf(range.end)).toBe('2026');
  });

  it('按统计区间过滤：两端边界包含，区间外排除', () => {
    const rows = [
      tokenRow('2026-11-05', '合成部门甲', CLIENT_TYPE.web, 1, 10, 5),
      tokenRow('2026-11-06', '合成部门甲', CLIENT_TYPE.web, 2, 20, 5),
      tokenRow('2026-12-05', '合成部门乙', CLIENT_TYPE.web, 3, 30, 5),
      tokenRow('2026-12-06', '合成部门乙', CLIENT_TYPE.web, 4, 40, 5),
    ];
    const filtered = filterRowsByRecentDays(rows, [COL.statDate], '30d', NOW);
    expect(filtered.map((row) => row[COL.statDate])).toEqual(['2026-11-06', '2026-12-05']);
  });

  it('日期无法解析的行予以保留，不静默丢弃', () => {
    const rows = [
      tokenRow('2026-11-06', '合成部门甲', CLIENT_TYPE.web, 1, 10, 5),
      { [COL.deptName]: '合成部门丙', [COL.callCount]: 9 },
      tokenRow('不是日期', '合成部门丁', CLIENT_TYPE.web, 2, 1, 1),
    ];
    const filtered = filterRowsByRecentDays(rows, [COL.statDate], '7d', NOW);
    expect(filtered.length).toBe(2);
  });
});

describe('日活与求和', () => {
  it('最新统计日：按日期取最大者，与行顺序无关；空数据返回 null', () => {
    const rows = [
      { [COL.statDate]: '2026-11-20', [COL.dauUsers]: 11 },
      { [COL.statDate]: '2026-11-27', [COL.dauUsers]: 18 },
      { [COL.statDate]: '2026-11-25', [COL.dauUsers]: 15 },
    ];
    expect(latestDailyRow(rows)?.[COL.dauUsers]).toBe(18);
    expect(latestDailyRow([])).toBeNull();
  });

  it('多列求和与数值存在性判断', () => {
    const rows = [
      tokenRow('2026-11-06', '合成部门甲', CLIENT_TYPE.web, 1, 100, 40),
      tokenRow('2026-11-07', '合成部门乙', CLIENT_TYPE.web, 2, 200, 60),
    ];
    expect(sumColumns(rows, [COL.promptTokens, COL.completionTokens])).toBe(400);
    expect(sumNumber(rows, [COL.callCount])).toBe(3);
    expect(hasNumericValue(rows, [COL.promptTokens])).toBe(true);
    expect(hasNumericValue(rows, ['不存在的列'])).toBe(false);
    expect(hasNumericValue([], [COL.promptTokens])).toBe(false);
  });
});

describe('各部门调用分布', () => {
  const rows = [
    tokenRow('2026-11-06', '合成部门甲', CLIENT_TYPE.web, 5, 100, 50),
    tokenRow('2026-11-07', '合成部门甲', CLIENT_TYPE.web, 2, 200, 100),
    tokenRow('2026-11-07', '合成部门乙', CLIENT_TYPE.web, 9, 10, 5),
    tokenRow('2026-11-08', null, CLIENT_TYPE.web, 1, 600, 400),
  ];

  it('调用量与 Token 用量分别聚合，降序排列', () => {
    const calls = aggregateDeptMetric(rows, 'calls');
    expect(calls).toEqual([
      { deptName: '合成部门乙', value: 9 },
      { deptName: '合成部门甲', value: 7 },
      { deptName: '', value: 1 },
    ]);
    const tokens = aggregateDeptMetric(rows, 'tokens');
    expect(tokens).toEqual([
      { deptName: '', value: 1000 },
      { deptName: '合成部门甲', value: 450 },
      { deptName: '合成部门乙', value: 15 },
    ]);
  });

  it('用量相同的部门按名称排序，结果稳定', () => {
    const tied = [
      tokenRow('2026-11-06', '合成部门乙', CLIENT_TYPE.web, 3, 0, 0),
      tokenRow('2026-11-06', '合成部门甲', CLIENT_TYPE.web, 3, 0, 0),
    ];
    expect(aggregateDeptMetric(tied, 'calls').map((item) => item.deptName)).toEqual(['合成部门甲', '合成部门乙']);
  });

  it('空数据不产生虚假的「前 N 个」：聚合结果与截取结果均为空', () => {
    expect(aggregateDeptMetric([], 'calls')).toEqual([]);
    expect(aggregateDeptMetric([], 'tokens')).toEqual([]);
    expect(topDepartments([], 8)).toEqual([]);
    // 基线缺陷形态：topN 被 Math.max(1, topN) 抬成 1 —— 空数据仍不得出现占位项
    expect(topDepartments([], 1)).toEqual([]);
    expect(topDepartments([], 0)).toEqual([]);
    expect(topDepartments([], -3)).toEqual([]);
  });

  it('截取前 N 个：上限为 0、负数或非数值时不返回任何项', () => {
    const all = aggregateDeptMetric(rows, 'calls');
    expect(topDepartments(all, 2).length).toBe(2);
    expect(topDepartments(all, 99).length).toBe(all.length);
    expect(topDepartments(all, 2.9).length).toBe(2);
    expect(topDepartments(all, 0)).toEqual([]);
    expect(topDepartments(all, -1)).toEqual([]);
    expect(topDepartments(all, Number.NaN)).toEqual([]);
  });
});

describe('Token 趋势', () => {
  it('按日 × 调用端类型聚合：日期升序、缺日补 0、无数据类型不产生序列', () => {
    const rows = [
      tokenRow('2026-11-07', '合成部门甲', CLIENT_TYPE.web, 1, 100, 50),
      tokenRow('2026-11-06', '合成部门甲', CLIENT_TYPE.web, 1, 10, 5),
      tokenRow('2026-11-07', '合成部门乙', CLIENT_TYPE.smartQuery, 1, 7, 3),
      tokenRow('2026-11-07', '合成部门甲', CLIENT_TYPE.web, 1, 200, 100),
    ];
    const trend = aggregateDailyTokens(rows);
    expect(trend.dates).toEqual(['2026-11-06', '2026-11-07']);
    expect(trend.series).toEqual([
      { clientType: CLIENT_TYPE.web, values: [15, 450] },
      { clientType: CLIENT_TYPE.smartQuery, values: [0, 10] },
    ]);
  });

  it('桌面端未接入时不渲染空序列：只有网页端数据则只有一条序列', () => {
    const trend = aggregateDailyTokens([
      tokenRow('2026-11-07', '合成部门甲', CLIENT_TYPE.web, 1, 100, 50),
    ]);
    expect(trend.series.map((item) => item.clientType)).toEqual([CLIENT_TYPE.web]);
  });

  it('日期无法解析的行不进入按日趋势；空数据返回空结构', () => {
    expect(aggregateDailyTokens([{ [COL.deptName]: '合成部门甲' }])).toEqual({ dates: [], series: [] });
    expect(aggregateDailyTokens([])).toEqual({ dates: [], series: [] });
  });
});

describe('审计事件与知识空间行整理', () => {
  it('审计事件按时间倒序，详情解析为对象；非法详情为 null', () => {
    const items = toAuditEvents([
      { [COL.eventTime]: '2026-11-26T08:00:00', [COL.action]: 'a.b', [COL.detail]: '{"latency_ms":12}' },
      { [COL.eventTime]: '2026-11-27T09:00:00', [COL.action]: 'c.d', [COL.detail]: '不是结构化文本' },
      { [COL.eventTime]: null, [COL.action]: null, [COL.detail]: '[1,2]' },
    ]);
    // 最新在前；时间不明的记录排在最后
    expect(items.map((item) => item.time)).toEqual(['2026-11-27T09:00:00', '2026-11-26T08:00:00', null]);
    expect(items[1].detail).toEqual({ latency_ms: 12 });
    expect(items[0].detail).toBeNull();
    expect(items[2].detail).toBeNull();
    expect(items[2].action).toBeNull();
  });

  it('知识空间行整理：缺失数量保持 null，不伪造为 0', () => {
    const items = toKbSpaces([
      { [COL.spaceName]: '合成知识空间甲', [COL.docCount]: 12, [COL.folderCount]: 3, [COL.lastUpdatedAt]: '2026-11-20T10:00:00' },
      { [COL.spaceName]: '合成知识空间乙' },
    ]);
    expect(items[0]).toEqual({ name: '合成知识空间甲', docCount: 12, folderCount: 3, lastUpdated: '2026-11-20T10:00:00' });
    expect(items[1]).toEqual({ name: '合成知识空间乙', docCount: null, folderCount: null, lastUpdated: null });
  });
});

describe('展示用格式化', () => {
  it('时间文本去掉 T 与秒以后的小数、时区标记；无法识别时原样返回', () => {
    expect(formatDateTime('2026-11-27T09:12:33')).toBe('2026-11-27 09:12:33');
    expect(formatDateTime('2026-11-27T09:12:33.000')).toBe('2026-11-27 09:12:33');
    expect(formatDateTime('2026-11-27 09:12:33')).toBe('2026-11-27 09:12:33');
    expect(formatDateTime('2026-11-27T09:12')).toBe('2026-11-27 09:12');
    expect(formatDateTime('昨天')).toBe('昨天');
  });

  it('日期取月-日与年份；非标准日期原样返回 / 返回空串', () => {
    expect(monthDay('2026-11-27')).toBe('11-27');
    expect(monthDay('n/a')).toBe('n/a');
    expect(yearOf('2026-11-27')).toBe('2026');
    expect(yearOf('n/a')).toBe('');
  });

  it('数字千分位；坐标轴紧凑数字以万 / 亿为单位', () => {
    expect(formatNumber(0)).toBe('0');
    expect(formatNumber(1234567)).toBe('1,234,567');
    expect(formatAxisNumber(9999)).toBe('9,999');
    expect(formatAxisNumber(10000)).toBe('1万');
    expect(formatAxisNumber(12500)).toBe('1.3万');
    expect(formatAxisNumber(120000000)).toBe('1.2亿');
    expect(formatAxisNumber(Number.NaN)).toBe('');
  });
});
