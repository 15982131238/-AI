/*
 * src/lib/appState.test.ts —— 页面状态流转行为级测试：
 * 「安全校验」按钮与「清空」按钮触发的每一条状态迁移（契约 K3 行为面）。
 */
import { describe, expect, it } from 'vitest';
import type { ValidateResult } from './api';
import { appReducer, initialState } from './appState';

const PASS_RESULT: ValidateResult = { ok: true, reasons: [], safeStatement: 'SELECT 1' };
const BLOCK_RESULT: ValidateResult = {
  ok: false,
  reasons: ['禁止修改数据的语句'],
  safeStatement: null,
};

describe('「安全校验」按钮行为链', () => {
  it('初始为空态', () => {
    expect(initialState).toEqual({ phase: 'idle' });
  });

  it('点击后进入校验中（busy）', () => {
    expect(appReducer(initialState, { type: 'validateStart' })).toEqual({ phase: 'validating' });
  });

  it('校验通过进入结果态（含安全语句）', () => {
    const next = appReducer({ phase: 'validating' }, { type: 'validateSuccess', result: PASS_RESULT });
    expect(next).toEqual({ phase: 'result', result: PASS_RESULT });
  });

  it('校验拦截进入结果态（含原因列表）', () => {
    const next = appReducer({ phase: 'validating' }, { type: 'validateSuccess', result: BLOCK_RESULT });
    expect(next).toEqual({ phase: 'result', result: BLOCK_RESULT });
  });

  it('无权限进入固定中文提示态（红线 5）', () => {
    expect(appReducer({ phase: 'validating' }, { type: 'validateDenied' })).toEqual({ phase: 'denied' });
  });

  it('会话失效进入「登录已失效」提示态（与无权限分别处理）', () => {
    expect(appReducer({ phase: 'validating' }, { type: 'validateUnauthenticated' })).toEqual({
      phase: 'unauthenticated',
    });
  });

  it('普通失败进入错误提示态', () => {
    const next = appReducer({ phase: 'validating' }, { type: 'validateError', message: '服务暂时不可用，请稍后重试' });
    expect(next).toEqual({ phase: 'error', message: '服务暂时不可用，请稍后重试' });
  });
});

describe('「清空」按钮行为链', () => {
  it('从结果态清空回初始空态（结果区消失）', () => {
    const result = appReducer({ phase: 'validating' }, { type: 'validateSuccess', result: PASS_RESULT });
    expect(appReducer(result, { type: 'clear' })).toEqual({ phase: 'idle' });
  });

  it('从错误提示态清空回初始空态', () => {
    const error = appReducer(initialState, { type: 'validateError', message: '提示' });
    expect(appReducer(error, { type: 'clear' })).toEqual({ phase: 'idle' });
  });
});
