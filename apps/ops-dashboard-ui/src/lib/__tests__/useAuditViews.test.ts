/*
 * src/lib/__tests__/useAuditViews.test.ts —— 失败汇总纯函数测试
 *
 * 覆盖 F3 缺陷修复：鉴权失败（401 / 403）时整页转固定中文提示页，
 * 该状态下不得产生任何 console.error（ui-spec 第 6 节第 4 条）。
 */
import { describe, expect, it } from 'vitest';
import { summarizeFailures } from '../useAuditViews';

describe('失败汇总（summarizeFailures）', () => {
  it('任一视图鉴权失败即进入鉴权态，且不进控制台（loggable 为空）', () => {
    const summary = summarizeFailures([
      { viewName: 'v_jty_daily_chat_metrics', message: '401', authReason: 'unauthenticated' },
      { viewName: 'v_jty_dept_token_usage', message: '500', authReason: null },
    ]);
    expect(summary.authKind).toBe('unauthenticated');
    expect(summary.loggable).toEqual([]);
  });

  it('403 归为无权限（denied），同样不进控制台', () => {
    const summary = summarizeFailures([
      { viewName: 'v_jty_audit_events', message: '403', authReason: 'denied' },
    ]);
    expect(summary.authKind).toBe('denied');
    expect(summary.loggable).toEqual([]);
  });

  it('全部为非鉴权失败时逐条进控制台（保留既有排查日志行为）', () => {
    const summary = summarizeFailures([
      { viewName: 'v_jty_daily_chat_metrics', message: '500', authReason: null },
      { viewName: 'v_jty_kb_asset_summary', message: '500', authReason: null },
    ]);
    expect(summary.authKind).toBeNull();
    expect(summary.loggable).toHaveLength(2);
  });

  it('无失败时不进入鉴权态且无控制台条目', () => {
    const summary = summarizeFailures([]);
    expect(summary.authKind).toBeNull();
    expect(summary.loggable).toEqual([]);
  });
});
