import { describe, expect, it } from 'vitest';
import {
  AUDIT_ACTION_LABELS,
  DETAIL_TEXT_MAX_LENGTH,
  SECURITY_BLOCKED_ACTIONS,
  UNKNOWN_ACTION_LABEL,
  actionLabel,
  countBlockedRows,
  describeDetail,
  isBlockedAction,
  isKnownAction,
  selectAuditEvents,
} from '../auditActions';
import { parseDetailObject } from '../api';
import { findBannedTerms } from './bannedTerms';
import { COL } from '../types';
import type { AuditViewResponse, AuditViewRow } from '../types';

/**
 * src/lib/auditActions.ts 单测（合成脱敏样例）。
 * 安全拦截类集合的成员待总控裁决，故这里只断言结构不变量与行为，
 * 样例动作一律取自常量本身（集合内断言），不把具体成员写死为期望。
 */

const NOW = new Date(2026, 11, 5, 10, 0, 0);
const SAMPLE_BLOCKED = SECURITY_BLOCKED_ACTIONS[0];
/** 一个在已知范围内、但不属于安全拦截类的动作 */
const SAMPLE_NOT_BLOCKED = Object.keys(AUDIT_ACTION_LABELS).find(
  (name) => !SECURITY_BLOCKED_ACTIONS.includes(name),
) ?? '';

function auditResp(rows: AuditViewRow[]): AuditViewResponse {
  return {
    columns: ['id', COL.eventTime, COL.action, COL.targetId, COL.reason, COL.detail],
    rows,
    truncated: false,
  };
}

describe('安全拦截类操作集合', () => {
  it('非空、无重复，且每个成员都有中文名称', () => {
    expect(SECURITY_BLOCKED_ACTIONS.length).toBeGreaterThan(0);
    expect(new Set(SECURITY_BLOCKED_ACTIONS).size).toBe(SECURITY_BLOCKED_ACTIONS.length);
    for (const action of SECURITY_BLOCKED_ACTIONS) {
      expect(AUDIT_ACTION_LABELS[action], `动作 ${action} 缺少中文名称`).toBeTruthy();
      expect(isBlockedAction(action)).toBe(true);
    }
  });

  it('集合外的已知动作与未知动作都不计入拦截', () => {
    expect(SAMPLE_NOT_BLOCKED).not.toBe('');
    expect(isBlockedAction(SAMPLE_NOT_BLOCKED)).toBe(false);
    expect(isBlockedAction('some.unknown_action')).toBe(false);
    expect(isBlockedAction(null)).toBe(false);
    expect(isBlockedAction('')).toBe(false);
    expect(isBlockedAction(undefined)).toBe(false);
    expect(isBlockedAction(42)).toBe(false);
  });

  it('动作名大小写与首尾空白不影响判定', () => {
    expect(isBlockedAction(`  ${SAMPLE_BLOCKED.toUpperCase()} `)).toBe(true);
    expect(actionLabel(` ${SAMPLE_NOT_BLOCKED.toUpperCase()}`)).toBe(AUDIT_ACTION_LABELS[SAMPLE_NOT_BLOCKED]);
  });
});

describe('动作类型中文化', () => {
  it('已知动作显示中文名称；未知或缺失统一显示「其他操作」', () => {
    expect(actionLabel(SAMPLE_BLOCKED)).toBe(AUDIT_ACTION_LABELS[SAMPLE_BLOCKED]);
    expect(actionLabel('some.unknown_action')).toBe(UNKNOWN_ACTION_LABEL);
    expect(actionLabel(null)).toBe(UNKNOWN_ACTION_LABEL);
    expect(actionLabel('   ')).toBe(UNKNOWN_ACTION_LABEL);
    expect(UNKNOWN_ACTION_LABEL).toBe('其他操作');
    expect(isKnownAction(SAMPLE_BLOCKED)).toBe(true);
    expect(isKnownAction('some.unknown_action')).toBe(false);
  });

  it('原型链上的属性名不会被误判为已知动作', () => {
    expect(isKnownAction('toString')).toBe(false);
    expect(isKnownAction('constructor')).toBe(false);
    expect(actionLabel('toString')).toBe(UNKNOWN_ACTION_LABEL);
  });

  it('动作名称表与「其他操作」不含禁用词', () => {
    expect(findBannedTerms(UNKNOWN_ACTION_LABEL)).toEqual([]);
    expect(findBannedTerms(Object.values(AUDIT_ACTION_LABELS).join('｜'))).toEqual([]);
  });
});

describe('安全拦截计数与记录筛选', () => {
  const rows: AuditViewRow[] = [
    { [COL.eventTime]: '2026-11-27T09:00:00', [COL.action]: SAMPLE_BLOCKED },
    { [COL.eventTime]: '2026-11-26T09:00:00', [COL.action]: SAMPLE_NOT_BLOCKED },
    { [COL.eventTime]: '2026-11-25T09:00:00', [COL.action]: 'some.unknown_action' },
    { [COL.eventTime]: '2026-11-24T09:00:00', [COL.action]: null },
  ];

  it('只统计集合内动作，未知与缺失动作不计入', () => {
    expect(countBlockedRows(rows)).toBe(1);
    expect(countBlockedRows([])).toBe(0);
  });

  it('按时间范围与记录范围筛选；筛选为空返回空数组', () => {
    const resp = auditResp([
      ...rows,
      { [COL.eventTime]: '2026-08-01T09:00:00', [COL.action]: SAMPLE_BLOCKED },
    ]);
    const all = selectAuditEvents(resp, '30d', 'all', NOW);
    expect(all.length).toBe(4);
    expect(all[0].time).toBe('2026-11-27T09:00:00');
    const blockedOnly = selectAuditEvents(resp, '30d', 'blocked', NOW);
    expect(blockedOnly.length).toBe(1);
    expect(blockedOnly[0].action).toBe(SAMPLE_BLOCKED);
    // 时间范围之外的记录不出现（30 天区间自 2026-11-06 起）
    expect(all.some((item) => item.time === '2026-08-01T09:00:00')).toBe(false);
  });

  it('响应为空（尚未加载）时返回空数组', () => {
    expect(selectAuditEvents(null, '30d', 'all', NOW)).toEqual([]);
  });
});

describe('详情字段白名单', () => {
  it('只输出白名单内字段；未知字段与嵌套结构不输出', () => {
    const items = describeDetail({
      result: 'failed',
      latency_ms: 812,
      channel: 'mcp',
      credential_id: 7,
      trace_id: 'SYNTHETIC-TRACE-0001',
      nested: { inner_note: 'x' },
      list: [1, 2, 3],
    });
    expect(items).toEqual([
      { label: '处理结果', value: '失败' },
      { label: '调用渠道', value: '外部工具通道' },
      { label: '耗时（毫秒）', value: '812' },
      { label: '凭据编号', value: '7' },
    ]);
  });

  it('枚举取值未登记时不输出该字段', () => {
    expect(describeDetail({ result: 'some_new_state', channel: 3 })).toEqual([]);
  });

  it('数值字段：非数值不输出，数值字符串按数值格式化；编号类数值不加千分位', () => {
    expect(describeDetail({ http_status: 503, error_code: '4001', version_no: 'abc' })).toEqual([
      { label: '响应状态码', value: '503' },
      { label: '错误代码', value: '4001' },
    ]);
    expect(describeDetail({ latency_ms: 81234 })).toEqual([{ label: '耗时（毫秒）', value: '81,234' }]);
  });

  it('长文字按上限截断并加省略号；空值不输出', () => {
    const long = '合成'.repeat(200);
    const items = describeDetail({ reason: long, app_id: '   ', actor_id: '' });
    expect(items.length).toBe(1);
    expect(items[0].value.length).toBe(DETAIL_TEXT_MAX_LENGTH + 1);
    expect(items[0].value.endsWith('…')).toBe(true);
  });

  it('详情为空时返回空数组', () => {
    expect(describeDetail(null)).toEqual([]);
    expect(describeDetail({})).toEqual([]);
  });

  it('字段中文名不含禁用词', () => {
    const items = describeDetail({
      result: 'ok', channel: 'mcp', actor_kind: 'system', http_status: 200, error_code: 0, latency_ms: 1,
      version_no: 1, app_id: 'SYNTHETIC-APP-0001', actor_id: 0, credential_id: 0, reason: '合成原因',
    });
    expect(items.length).toBe(11);
    expect(findBannedTerms(items.map((item) => `${item.label}：${item.value}`).join('；'))).toEqual([]);
  });
});

describe('详情单元格解析', () => {
  it('仅接受对象形态文本；非法文本、数组、空值返回 null', () => {
    expect(parseDetailObject('{"a":1}')).toEqual({ a: 1 });
    expect(parseDetailObject('  ')).toBeNull();
    expect(parseDetailObject('不是结构化文本')).toBeNull();
    expect(parseDetailObject('[1,2]')).toBeNull();
    expect(parseDetailObject('"文本"')).toBeNull();
    expect(parseDetailObject(null)).toBeNull();
    expect(parseDetailObject(42)).toBeNull();
    expect(parseDetailObject(undefined)).toBeNull();
  });
});
