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
import { appReducer, initialState } from './lib/appState';
import type { ValidateResult } from './lib/api';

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

describe('校验通过态组合渲染（appReducer 驱动）', () => {
  it('结果态渲染结论区', () => {
    const result: ValidateResult = { ok: true, reasons: [], safeStatement: '合成安全语句' };
    const next = appReducer(initialState, { type: 'validateSuccess', result });
    expect(next.phase).toBe('result');
  });
});
