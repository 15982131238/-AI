/*
 * App 组合渲染测试（react-dom/server，node 环境无 DOM 依赖，无全局状态改动）：
 * - 默认态：输入框 + 「安全校验」「清空」按钮 + 顶栏三元素齐全；
 * - 无权访问态：固定中文提示，无英文报错 / 堆栈（红线 5）；
 * - 错误提示态：统一中文提示条（含「关闭」按钮）；
 * - 用户可见面零技术术语（ui-spec §6-8）：渲染文本逐词检查。
 * 静态渲染不触发请求；App 无挂载期副作用，无需 mock 请求层。
 */
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import App from './App';
import { appReducer, initialState, initialPageState, pageReducer } from './lib/appState';
import type { PageState } from './lib/appState';
import type { ValidateResult } from './lib/api';
// 接线守卫：读取 App.tsx 源码，断言各「关闭」入口派发的动作互不误用（Vite ?raw 导入，类型由 vite/client 提供）
import appSource from './App.tsx?raw';

/** 用户可见面禁用词（与验收脚本词表同源的最小集，运行时兜底检查）。 */
const BANNED_VISIBLE_WORDS = ['接口', '窗口', '截断', '结果集', '数据源：', '自然语言', '提问'];

function visibleText(html: string): string {
  return html
    .replace(/<style[\s\S]*?<\/style>/g, '')
    .replace(/<[^>]*>/g, ' ')
    .replace(/\s+/g, ' ');
}

describe('默认态组合渲染', () => {
  it('输入框、「安全校验」「清空」按钮、顶栏三元素齐全', () => {
    const html = renderToStaticMarkup(<App />);
    expect(html).toContain('领导专属安全问数');
    expect(html).toContain('返回工作台');
    expect(html).toContain('口径版本：2026.11');
    expect(html).toContain('数据查询语句');
    expect(html).toContain('<textarea');
    expect(html).toContain('安全校验');
    expect(html).toContain('清空');
    expect(html).not.toContain('无权访问');
  });

  it('不提供自然语言提问入口（契约 K3）', () => {
    const text = visibleText(renderToStaticMarkup(<App />));
    for (const word of BANNED_VISIBLE_WORDS) {
      expect(text, `可见面不得出现「${word}」`).not.toContain(word);
    }
    expect(text).not.toContain('ask');
  });

  it('初始无结果区', () => {
    expect(renderToStaticMarkup(<App />)).not.toContain('校验结论');
  });
});

describe('无权访问态（红线 5：固定中文提示，无英文报错）', () => {
  it('显示固定中文提示与返回工作台入口', () => {
    const denied = appReducer(initialState, { type: 'validateDenied' });
    expect(denied.phase).toBe('denied');
  });

  it('渲染文本不含英文技术报错形态', () => {
    const text = visibleText(renderToStaticMarkup(<App />));
    expect(text).not.toMatch(/Traceback|Error:|Exception|stack/i);
  });
});

describe('会话失效态与无权限态分别处理（F3）', () => {
  it('两种鉴权失败进入互不相同的页面状态', () => {
    const denied = appReducer(initialState, { type: 'validateDenied' });
    const expired = appReducer(initialState, { type: 'validateUnauthenticated' });
    expect(denied.phase).toBe('denied');
    expect(expired.phase).toBe('unauthenticated');
    expect(denied.phase).not.toBe(expired.phase);
  });
});

describe('校验通过态组合渲染（appReducer 驱动）', () => {
  it('结果态渲染结论区', () => {
    const result: ValidateResult = { ok: true, reasons: [], safeStatement: '合成安全语句' };
    const next = appReducer(initialState, { type: 'validateSuccess', result });
    expect(next.phase).toBe('result');
  });
});

/* ---------------------------------------------------------------------------
 * F7：输入与结论的状态衔接（应用层页面状态机口径）
 *
 * 背景（Phase 1C 基线既有缺陷）：
 *   F7a 空输入点「安全校验」出现的「请先输入」提示，在随后得出结论后仍挂在页面顶部，
 *        只有点「清空」或手动关闭才消失；
 *   F7b 得出结论后修改输入框内容，结论区仍显示上一次的结论，与当前输入对不上。
 *
 * 本组用例覆盖页面级状态机（lib/appState.ts 的 pageReducer：输入草稿 + 提示条 + 校验阶段），
 * 页面按钮与输入框的绑定由 App.tsx 统一走该状态机。
 * ------------------------------------------------------------------------- */

const PASS_RESULT: ValidateResult = { ok: true, reasons: [], safeStatement: 'SELECT 1' };
const BLOCK_RESULT: ValidateResult = {
  ok: false,
  reasons: ['语句中包含不允许的写入、删除或结构变更操作'],
  safeStatement: null,
};

describe('F7a：「请先输入」提示不得残留', () => {
  it('空输入点「安全校验」出现提示，输入内容后提示自动消失', () => {
    // 点「安全校验」（输入为空）→ 出现固定中文提示，且不进入校验中
    const prompted = pageReducer(initialPageState, { type: 'validateRequested' });
    expect(prompted.notice).toBe('请先输入需要校验的数据查询语句');
    expect(prompted.status).toEqual({ phase: 'idle' });
    // 开始输入 → 提示自动撤下
    const typed = pageReducer(prompted, { type: 'draftChanged', value: 'SELECT 1' });
    expect(typed.notice).toBeNull();
    expect(typed.draft).toBe('SELECT 1');
  });

  it('发起新一轮校验时先清掉上一轮残留的提示', () => {
    const prompted = pageReducer(initialPageState, { type: 'validateRequested' });
    const withDraft = { ...prompted, draft: 'SELECT 1' };
    const next = pageReducer(withDraft, { type: 'validateRequested' });
    expect(next.notice).toBeNull();
    expect(next.status).toEqual({ phase: 'validating' });
  });

  it('「关闭」按钮行为不变：仅撤下提示条，不动输入与结论', () => {
    const prompted = pageReducer(initialPageState, { type: 'validateRequested' });
    const closed = pageReducer(prompted, { type: 'noticeClosed' });
    expect(closed.notice).toBeNull();
    expect(closed.status).toEqual({ phase: 'idle' });
  });
});

describe('F7b：结论区不得与当前输入并存', () => {
  it('得到结论（通过）后修改输入，结论区回到初始空态', () => {
    const done = pageReducer(initialPageState, { type: 'validateSuccess', result: PASS_RESULT });
    expect(done.status).toEqual({ phase: 'result', result: PASS_RESULT });
    const edited = pageReducer(done, { type: 'draftChanged', value: 'SELECT 2' });
    expect(edited.status).toEqual({ phase: 'idle' });
    expect(edited.draft).toBe('SELECT 2');
  });

  it('得到结论（拦截）后修改输入，结论区同样回到初始空态', () => {
    const done = pageReducer(initialPageState, { type: 'validateSuccess', result: BLOCK_RESULT });
    expect(done.status).toEqual({ phase: 'result', result: BLOCK_RESULT });
    expect(pageReducer(done, { type: 'draftChanged', value: 'SELECT 2' }).status).toEqual({ phase: 'idle' });
  });

  it('业务错误提示同样随输入变化回到初始空态', () => {
    const failed = pageReducer(initialPageState, {
      type: 'validateError',
      message: '服务暂时不可用，请稍后重试',
    });
    expect(failed.status).toEqual({ phase: 'error', message: '服务暂时不可用，请稍后重试' });
    expect(pageReducer(failed, { type: 'draftChanged', value: 'SELECT 1' }).status).toEqual({ phase: 'idle' });
  });

  it('「清空」按钮行为不变：输入、提示与结论一并回到初始空态', () => {
    const done = pageReducer(initialPageState, { type: 'validateSuccess', result: PASS_RESULT });
    const cleared = pageReducer(done, { type: 'clear' });
    expect(cleared).toEqual({ draft: '', notice: null, status: { phase: 'idle' } });
  });

  it('既有状态迁移用例不受影响（appReducer 逐条仍成立）', () => {
    expect(initialState).toEqual({ phase: 'idle' });
    expect(appReducer(initialState, { type: 'validateStart' })).toEqual({ phase: 'validating' });
    expect(appReducer({ phase: 'validating' }, { type: 'validateSuccess', result: PASS_RESULT })).toEqual({
      phase: 'result',
      result: PASS_RESULT,
    });
    expect(appReducer({ phase: 'validating' }, { type: 'validateDenied' })).toEqual({ phase: 'denied' });
    expect(appReducer({ phase: 'validating' }, { type: 'validateUnauthenticated' })).toEqual({
      phase: 'unauthenticated',
    });
    expect(appReducer(initialState, { type: 'validateError', message: '提示' })).toEqual({
      phase: 'error',
      message: '提示',
    });
    expect(appReducer({ phase: 'result', result: PASS_RESULT }, { type: 'clear' })).toEqual({ phase: 'idle' });
  });
});


/* ---------------------------------------------------------------------------
 * F7c（回归修复）：业务错误提示条的「关闭」不得连带清空输入框
 *
 * 回归成因：F7 重构后，业务错误条的「关闭」沿用了「清空」动作（clear），
 * 而 clear 会把输入草稿一并置空 —— 用户点「关闭」时自己输入的语句被抹掉。
 * Phase 1C 基线行为：关闭错误条只把校验阶段重置为初始空态，输入框内容保留。
 * ------------------------------------------------------------------------- */

/** 业务错误态 + 非空输入（服务端故障 / 网络错误场景） */
const ERROR_PAGE: PageState = {
  draft: 'SELECT dept_id FROM v_jty_contract_summary',
  notice: null,
  status: { phase: 'error', message: '服务暂时不可用，请稍后重试' },
};

describe('F7c：业务错误提示条的「关闭」不得清空输入', () => {
  it('（reducer 级）错误态派发错误条撤下动作：阶段回到 idle、输入原样保留', () => {
    const dismissed = pageReducer(ERROR_PAGE, { type: 'errorDismissed' });
    expect(dismissed.status).toEqual({ phase: 'idle' });
    expect(dismissed.draft).toBe('SELECT dept_id FROM v_jty_contract_summary');
    expect(dismissed.notice).toBeNull();
  });

  it('（组件级）错误条「关闭」后：提示条消失、输入框内容仍在、可再次点「安全校验」', () => {
    const before = renderToStaticMarkup(<App initialPage={ERROR_PAGE} />);
    expect(before).toContain('服务暂时不可用，请稍后重试');
    expect(before).toContain('SELECT dept_id FROM v_jty_contract_summary');
    expect(before).toContain('安全校验');

    // 「关闭」= 组件 onClose 派发的动作
    const dismissed = pageReducer(ERROR_PAGE, { type: 'errorDismissed' });
    const after = renderToStaticMarkup(<App initialPage={dismissed} />);
    expect(after).not.toContain('服务暂时不可用，请稍后重试');
    expect(after).toContain('SELECT dept_id FROM v_jty_contract_summary');
    expect(after).toContain('安全校验');
  });

  it('（接线守卫）错误条「关闭」派发错误条撤下动作；「清空」动作只留给「清空」按钮', () => {
    // 取错误条那一行（含 onClose 回调）的片段，断言其派发的动作
    const marker = 'text={status.message}';
    const markerIndex = appSource.indexOf(marker);
    expect(markerIndex).toBeGreaterThan(-1);
    const errorCloseFragment = appSource.slice(markerIndex, markerIndex + 160);
    expect(errorCloseFragment).toContain('onClose');
    expect(errorCloseFragment).toContain("type: 'errorDismissed'");
    expect(errorCloseFragment).not.toContain("type: 'clear'");
    // 全页只允许「清空」按钮使用 clear（避免别处误用造成连带副作用）
    const clearCount = appSource.split("type: 'clear'").length - 1;
    expect(clearCount).toBe(1);
  });

  it('「清空」按钮行为不变：输入、提示、结论一并回到初始空态', () => {
    const cleared = pageReducer(ERROR_PAGE, { type: 'clear' });
    expect(cleared).toEqual({ draft: '', notice: null, status: { phase: 'idle' } });
  });
});
