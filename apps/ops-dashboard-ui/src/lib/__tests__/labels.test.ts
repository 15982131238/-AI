import { describe, expect, it } from 'vitest';
import * as auditActions from '../auditActions';
import * as labels from '../labels';
import type { KpiCardModel } from '../labels';
import { SECURITY_BLOCKED_ACTIONS, UNKNOWN_ACTION_LABEL } from '../auditActions';
import { CLIENT_TYPE, COL } from '../types';
import type { AuditViewResponse, TimeRange, ViewLoadResult } from '../types';
import { findBannedTerms } from './bannedTerms';

/**
 * src/lib/labels.ts 单测（合成脱敏样例）：页签、口径标签、KPI 四卡取数、导出表与文件名。
 */

const NOW = new Date(2026, 11, 5, 10, 0, 0);

function ready(viewName: ViewLoadResult['viewName'], resp: AuditViewResponse): ViewLoadResult {
  return { viewName, resp, error: null };
}

const DAILY: AuditViewResponse = {
  columns: [COL.statDate, COL.dauUsers],
  rows: [
    { [COL.statDate]: '2026-11-25', [COL.dauUsers]: 120 },
    { [COL.statDate]: '2026-11-27', [COL.dauUsers]: 158 },
    { [COL.statDate]: '2026-11-26', [COL.dauUsers]: 133 },
  ],
  truncated: false,
};

const TOKEN: AuditViewResponse = {
  columns: [COL.statDate, COL.deptName, COL.clientType, COL.callCount, COL.promptTokens, COL.completionTokens],
  rows: [
    { [COL.statDate]: '2026-11-27', [COL.deptName]: '合成部门甲', [COL.clientType]: CLIENT_TYPE.web, [COL.callCount]: 30, [COL.promptTokens]: 1000, [COL.completionTokens]: 500 },
    { [COL.statDate]: '2026-12-01', [COL.deptName]: '合成部门乙', [COL.clientType]: CLIENT_TYPE.web, [COL.callCount]: 12, [COL.promptTokens]: 800, [COL.completionTokens]: 200 },
    // 09-20 的记录：在近 90 天内、近 30 天外（用于核对时间范围作用域）
    { [COL.statDate]: '2026-09-20', [COL.deptName]: '合成部门丙', [COL.clientType]: CLIENT_TYPE.web, [COL.callCount]: 99, [COL.promptTokens]: 9000, [COL.completionTokens]: 9000 },
  ],
  truncated: false,
};

const KB: AuditViewResponse = {
  columns: [COL.spaceName, COL.docCount, COL.folderCount, COL.lastUpdatedAt],
  rows: [
    { [COL.spaceName]: '合成知识空间甲', [COL.docCount]: 120, [COL.folderCount]: 9, [COL.lastUpdatedAt]: '2026-11-20T10:00:00' },
    { [COL.spaceName]: '合成知识空间乙', [COL.docCount]: 35, [COL.folderCount]: 4, [COL.lastUpdatedAt]: '2026-10-01T08:30:00' },
  ],
  truncated: false,
};

const AUDIT: AuditViewResponse = {
  columns: ['id', COL.eventTime, COL.action, COL.targetId, COL.reason, COL.detail],
  rows: [
    { [COL.eventTime]: '2026-11-27T09:00:00', [COL.action]: SECURITY_BLOCKED_ACTIONS[0], [COL.targetId]: 'SYNTHETIC-APP-0001' },
    { [COL.eventTime]: '2026-11-26T09:00:00', [COL.action]: 'some.unknown_action', [COL.targetId]: 'SYNTHETIC-APP-0002' },
    { [COL.eventTime]: '2026-09-26T09:00:00', [COL.action]: SECURITY_BLOCKED_ACTIONS[0], [COL.targetId]: 'SYNTHETIC-APP-0003' },
  ],
  truncated: false,
};

describe('页签', () => {
  it('恰两个页签，名称与规范一致', () => {
    expect(labels.DASHBOARD_TABS.length).toBe(2);
    expect(labels.DASHBOARD_TABS.map((tab) => tab.label)).toEqual(['敏感操作与安全审计记录', '知识空间明细']);
  });
});

describe('口径标签与辅助说明', () => {
  it('统计区间：同年显示月-日，跨年显示完整日期', () => {
    const sameYear = { start: '2026-11-06', end: '2026-12-05' };
    expect(labels.rangeScopeLabel(sameYear)).toBe('统计区间 11-06 ~ 12-05');
    expect(labels.rangeScopeLabel({ start: '2025-12-07', end: '2026-01-05' })).toBe('统计区间 2025-12-07 ~ 2026-01-05');
  });

  it('部门覆盖说明：空数据统一「暂无数据」，不出现「展示前 N 个」占位文案', () => {
    expect(labels.deptCoverageHint(0, 0)).toBe('暂无数据');
    expect(labels.deptCoverageHint(0, 0)).not.toContain('展示前');
    expect(labels.deptCoverageHint(12, 10)).toBe('共 12 个部门，图中显示用量最高的前 10 个');
    expect(labels.deptCoverageHint(3, 3)).toBe('共 3 个部门');
  });

  it('审计记录条数说明', () => {
    expect(labels.auditCountHint(0, 0, false)).toBe('');
    expect(labels.auditCountHint(12, 12, false)).toBe('共 12 条记录');
    expect(labels.auditCountHint(120, 50, false)).toBe('仅显示最近 50 条，导出可获得当前范围内的全部 120 条');
    expect(labels.auditCountHint(120, 50, true)).toBe('仅显示最近 50 条，导出可获得当前范围内的全部 120 条；记录较多，平台仅提供了一部分');
    expect(labels.auditCountHint(30, 30, true)).toBe('共 30 条记录；记录较多，平台仅提供了一部分');
  });

  it('知识空间说明：空数据「暂无数据」', () => {
    expect(labels.kbCountHint([])).toBe('暂无数据');
    expect(labels.kbCountHint([{ name: '合成知识空间甲', docCount: 12, folderCount: 3, lastUpdated: null }])).toBe('共 1 个知识空间，文档合计 12 份');
    expect(labels.kbCountHint([{ name: '合成知识空间甲', docCount: null, folderCount: null, lastUpdated: null }])).toBe('共 1 个知识空间');
  });

  it('调用端类型与部门中文化', () => {
    expect(labels.clientTypeLabel(CLIENT_TYPE.web)).toBe('网页端');
    expect(labels.clientTypeLabel(CLIENT_TYPE.desktopChat)).toBe('桌面端（对话）');
    expect(labels.clientTypeLabel(CLIENT_TYPE.desktopWork)).toBe('桌面端（工作）');
    expect(labels.clientTypeLabel(CLIENT_TYPE.smartQuery)).toBe('安全问数页');
    expect(labels.clientTypeLabel('unknown_client')).toBe(labels.UNKNOWN_CLIENT_TYPE_LABEL);
    expect(labels.deptLabel('')).toBe('未归属部门');
    expect(labels.deptLabel('合成部门甲')).toBe('合成部门甲');
  });
});

describe('KPI 四卡取数', () => {
  const views = {
    daily: ready('v_jty_daily_chat_metrics', DAILY),
    token: ready('v_jty_dept_token_usage', TOKEN),
    kb: ready('v_jty_kb_asset_summary', KB),
    audit: ready('v_jty_audit_events', AUDIT),
  };

  it('日活用户取最新统计日；知识库文档总数为合计且标注实时存量', () => {
    const cards = labels.buildKpiCards(views.daily, views.token, views.kb, views.audit, '30d', NOW);
    expect(cards.map((card) => card.title)).toEqual(['日活用户', '知识库文档总数', 'Token 消耗', '安全拦截次数']);
    expect(cards[0]).toMatchObject({ status: 'ready', value: '158', note: '截至 11-27' });
    expect(cards[1]).toMatchObject({ status: 'ready', value: '155', note: '实时存量' });
  });

  it('Token 消耗与安全拦截次数只统计所选时间范围', () => {
    const cards30 = labels.buildKpiCards(views.daily, views.token, views.kb, views.audit, '30d', NOW);
    expect(cards30[2]).toMatchObject({ status: 'ready', value: '2,500', note: '统计区间 11-06 ~ 12-05' });
    expect(cards30[3]).toMatchObject({ status: 'ready', value: '1', note: '统计区间 11-06 ~ 12-05' });
    // 时间范围之外的记录不计入
    const cards7d = labels.buildKpiCards(views.daily, views.token, views.kb, views.audit, '7d', NOW);
    expect(cards7d[2].value).toBe('1,000');
    expect(cards7d[3].value).toBe('0');
    const cards90d = labels.buildKpiCards(views.daily, views.token, views.kb, views.audit, '90d', NOW);
    expect(cards90d[2].value).toBe('20,500');
    expect(cards90d[3].value).toBe('2');
  });

  it('加载中与加载失败状态：不显示数值', () => {
    const pending: ViewLoadResult = { viewName: 'v_jty_daily_chat_metrics', resp: null, error: null };
    const failed: ViewLoadResult = { viewName: 'v_jty_daily_chat_metrics', resp: null, error: '合成错误：/ext-api/ 请求失败 HTTP 500' };
    const cards = labels.buildKpiCards(pending, failed, failed, failed, '30d', NOW);
    expect(cards[0]).toMatchObject({ status: 'loading', value: '', note: '' });
    expect(cards[1]).toMatchObject({ status: 'error', value: '', note: '' });
    expect(cards[2]).toMatchObject({ status: 'error', value: '', note: '' });
    expect(cards[3]).toMatchObject({ status: 'error', value: '', note: '' });
    // 错误原文不得进入卡片文案
    const text = cards.map((card) => `${card.title}|${card.value}|${card.note}`).join('\n');
    expect(text).not.toContain('/ext-api/');
    expect(findBannedTerms(text)).toEqual([]);
  });

  it('空数据：日活显示占位与「暂无数据」；文档总数为 0', () => {
    const empty = ready('v_jty_daily_chat_metrics', { columns: [], rows: [], truncated: false });
    const cards = labels.buildKpiCards(empty, empty, empty, empty, '30d', NOW);
    expect(cards[0]).toMatchObject({ status: 'ready', value: '--', note: '暂无数据' });
    expect(cards[1]).toMatchObject({ status: 'ready', value: '0', note: '实时存量' });
    expect(cards[2]).toMatchObject({ status: 'ready', value: '0' });
    expect(cards[3]).toMatchObject({ status: 'ready', value: '0' });
  });

  it('日活有数值但数据未带统计日时，说明改为「取最新一个统计日」而非「暂无数据」', () => {
    const noDate = ready('v_jty_daily_chat_metrics', { columns: [COL.dauUsers], rows: [{ [COL.dauUsers]: 88 }], truncated: false });
    const cards = labels.buildKpiCards(noDate, noDate, noDate, noDate, '30d', NOW);
    expect(cards[0]).toMatchObject({ status: 'ready', value: '88', note: '取最新一个统计日' });
  });

  it('列缺失时显示占位符而不伪造为 0', () => {
    const missing = ready('v_jty_kb_asset_summary', { columns: [COL.spaceName], rows: [{ [COL.spaceName]: '合成知识空间甲' }], truncated: false });
    const cards = labels.buildKpiCards(missing, missing, missing, missing, '30d', NOW);
    expect(cards[0].value).toBe('--');
    expect(cards[1].value).toBe('--');
    expect(cards[2].value).toBe('--');
  });

  it('KPI 卡片文案不含禁用词', () => {
    const cards: KpiCardModel[] = labels.buildKpiCards(views.daily, views.token, views.kb, views.audit, '30d', NOW);
    expect(findBannedTerms(cards.map((card) => `${card.title} ${card.value} ${card.note}`).join('\n'))).toEqual([]);
  });
});

describe('表格行模型', () => {
  it('审计记录：未知操作类型显示「其他操作」，时间已整理', () => {
    const rows = labels.toAuditRowModels(auditActions.selectAuditEvents(AUDIT, '30d', 'all', NOW));
    expect(rows.length).toBe(2);
    expect(rows[0]).toMatchObject({ timeText: '2026-11-27 09:00:00', blocked: true, targetText: 'SYNTHETIC-APP-0001', reasonText: '--' });
    expect(rows[1]).toMatchObject({ actionText: UNKNOWN_ACTION_LABEL, blocked: false });
  });

  it('知识空间行：缺失数量显示占位符', () => {
    const rows = labels.toKbRowModels([{ name: null, docCount: null, folderCount: 3, lastUpdated: null }]);
    expect(rows[0]).toEqual({ key: 'kb-0', nameText: '--', docCountText: '--', folderCountText: '3', lastUpdatedText: '--' });
  });
});

describe('导出范围与文件名', () => {
  it('导出文件名含页签名与范围，以 .csv 结尾', () => {
    expect(labels.buildExportFilename('敏感操作与安全审计记录', '近30天', NOW)).toBe('敏感操作与安全审计记录_近30天_20261205-1000.csv');
    expect(labels.buildExportFilename('知识空间明细', '实时存量', NOW)).toBe('知识空间明细_实时存量_20261205-1000.csv');
  });

  it('页签范围：审计页签用时间范围，存量页签写实时存量', () => {
    const ranges: TimeRange[] = ['7d', '30d', '90d'];
    expect(ranges.map((range) => labels.tabScopeLabel('audit', range))).toEqual(['近7天', '近30天', '近90天']);
    expect(ranges.map((range) => labels.tabScopeLabel('kb', range))).toEqual(['实时存量', '实时存量', '实时存量']);
  });
});

describe('左图数据', () => {
  it('空数据：标签与数值为空，部门总数为 0', () => {
    expect(labels.buildDeptChartData([], 'calls')).toEqual({ labels: [], values: [], total: 0 });
  });

  it('部门名已中文化并取前 N 个', () => {
    const data = labels.buildDeptChartData(TOKEN.rows, 'tokens', 2);
    expect(data.labels).toEqual(['合成部门丙', '合成部门甲']);
    expect(data.values).toEqual([18000, 1500]);
    expect(data.total).toBe(3);
  });
});

describe('文案常量零技术术语', () => {
  it('labels 与 auditActions 导出的全部文案常量不含禁用词', () => {
    const stringsOf = (module: Record<string, unknown>): string[] => Object.values(module)
      .filter((value): value is string => typeof value === 'string');
    const all = [...stringsOf(labels), ...stringsOf(auditActions), ...labels.ABOUT_LINES].join('\n');
    expect(labels.ABOUT_LINES.length).toBeGreaterThan(0);
    expect(findBannedTerms(all)).toEqual([]);
  });
});
