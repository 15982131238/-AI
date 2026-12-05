import { describe, expect, it } from 'vitest';
import { toCsv } from '../csv';
import { buildAuditExportTable, buildKbExportTable } from '../labels';
import { SECURITY_BLOCKED_ACTIONS } from '../auditActions';
import { COL } from '../types';
import type { AuditViewResponse, AuditViewRow } from '../types';
import { findBannedTerms } from './bannedTerms';

/**
 * src/lib/csv.ts 与导出所见即所得单测（合成脱敏样例）。
 * 重点覆盖派单点名的缺陷：筛选为空时不得回退为导出全量。
 */

/** 固定基准时刻：2026-12-05 10:00（本地时区） */
const NOW = new Date(2026, 11, 5, 10, 0, 0);

function auditResp(rows: AuditViewRow[]): AuditViewResponse {
  return {
    columns: ['id', COL.eventTime, COL.action, COL.targetId, COL.reason, COL.detail],
    rows,
    truncated: false,
  };
}

const IN_RANGE: AuditViewRow = {
  [COL.eventTime]: '2026-11-27T09:12:33',
  [COL.action]: SECURITY_BLOCKED_ACTIONS[0],
  [COL.targetId]: 'SYNTHETIC-APP-0001',
  [COL.reason]: '合成说明：发布前检查未通过',
  [COL.detail]: '{"result":"failed","latency_ms":812}',
};
const OUT_OF_RANGE: AuditViewRow = {
  [COL.eventTime]: '2026-08-01T09:12:33',
  [COL.action]: SECURITY_BLOCKED_ACTIONS[0],
  [COL.targetId]: 'SYNTHETIC-APP-0002',
  [COL.reason]: '合成说明：八月的历史记录',
  [COL.detail]: null,
};

describe('toCsv', () => {
  it('空行集只输出列名行（空表）', () => {
    expect(toCsv(['时间', '操作类型'], [])).toBe('时间,操作类型');
  });

  it('行之间用 CRLF 分隔', () => {
    expect(toCsv(['甲', '乙'], [['1', '2'], ['3', '4']])).toBe('甲,乙\r\n1,2\r\n3,4');
  });

  it('含逗号、引号、换行的单元格按规则转义', () => {
    expect(toCsv(['说明'], [['a,b']])).toBe('说明\r\n"a,b"');
    expect(toCsv(['说明'], [['他说"好"']])).toBe('说明\r\n"他说""好"""');
    expect(toCsv(['说明'], [['第一行\n第二行']])).toBe('说明\r\n"第一行\n第二行"');
    expect(toCsv(['说明'], [['不含特殊字符']])).toBe('说明\r\n不含特殊字符');
  });
});

describe('导出所见即所得', () => {
  it('筛选为空时导出空表，不回退为全量', () => {
    // 全部记录都落在所选时间范围之外 → 筛选结果为空
    const resp = auditResp([OUT_OF_RANGE]);
    const table = buildAuditExportTable(resp, '30d', 'all', NOW);
    expect(table.rows).toEqual([]);
    const csv = toCsv(table.headers, table.rows);
    // 空表 = 仅一行列名
    expect(csv.split('\r\n').length).toBe(1);
    expect(csv).toBe(table.headers.join(','));
    // 基线缺陷形态：filtered.length > 0 ? filtered : resp.rows → 空筛选回退成全量；此处不得出现任何数据行
    expect(csv).not.toContain('SYNTHETIC-APP-0002');
    expect(csv).not.toContain('八月的历史记录');
  });

  it('响应为空（尚未加载）时同样导出空表', () => {
    const table = buildAuditExportTable(null, '30d', 'all', NOW);
    expect(table.rows).toEqual([]);
    expect(table.headers.length).toBeGreaterThan(0);
  });

  it('筛选有结果时只导出范围内的记录，列名为中文、单元格已中文化', () => {
    const resp = auditResp([OUT_OF_RANGE, IN_RANGE]);
    const table = buildAuditExportTable(resp, '30d', 'all', NOW);
    expect(table.rows.length).toBe(1);
    expect(table.headers).toEqual(['时间', '操作类型', '是否属于安全拦截', '对象编号', '说明', '详情']);
    const [time, action, blocked, target, reason, detail] = table.rows[0];
    expect(time).toBe('2026-11-27 09:12:33');
    expect(blocked).toBe('是');
    expect(target).toBe('SYNTHETIC-APP-0001');
    expect(reason).toBe('合成说明：发布前检查未通过');
    expect(detail).toBe('处理结果：失败；耗时（毫秒）：812');
    // 操作类型列不得是原始动作名
    expect(action).not.toBe(SECURITY_BLOCKED_ACTIONS[0]);
    expect(findBannedTerms(toCsv(table.headers, table.rows))).toEqual([]);
  });

  it('仅安全拦截记录筛选下，非拦截记录不进入导出', () => {
    const resp = auditResp([
      IN_RANGE,
      { ...IN_RANGE, [COL.action]: 'some.unknown_action', [COL.targetId]: 'SYNTHETIC-APP-0003' },
    ]);
    const table = buildAuditExportTable(resp, '30d', 'blocked', NOW);
    expect(table.rows.length).toBe(1);
    expect(table.rows[0][3]).toBe('SYNTHETIC-APP-0001');
    const emptyScope = buildAuditExportTable(
      auditResp([{ ...IN_RANGE, [COL.action]: 'some.unknown_action' }]),
      '30d',
      'blocked',
      NOW,
    );
    expect(emptyScope.rows).toEqual([]);
  });

  it('知识空间明细导出：中文列名，空数据为空表', () => {
    const resp: AuditViewResponse = {
      columns: [COL.spaceName, COL.docCount, COL.folderCount, COL.lastUpdatedAt],
      rows: [{ [COL.spaceName]: '合成知识空间甲', [COL.docCount]: 12, [COL.folderCount]: 3, [COL.lastUpdatedAt]: '2026-11-20T10:00:00' }],
      truncated: false,
    };
    const table = buildKbExportTable(resp);
    expect(table.headers).toEqual(['知识空间', '文档数', '目录数', '最近更新']);
    expect(table.rows).toEqual([['合成知识空间甲', '12', '3', '2026-11-20 10:00:00']]);
    expect(buildKbExportTable({ columns: [], rows: [], truncated: false }).rows).toEqual([]);
    expect(buildKbExportTable(null).rows).toEqual([]);
  });
});
