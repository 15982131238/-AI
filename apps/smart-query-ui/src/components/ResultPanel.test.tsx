/*
 * ResultPanel 组件静态渲染测试（契约 K3 结果区三态）：
 * 通过（含改写后安全语句）/ 拦截（含原因列表）/ 原因列表多行渲染。
 */
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import type { ValidateResult } from '../lib/api';
import ResultPanel from './ResultPanel';

describe('校验结论区', () => {
  it('通过态显示通过结论与改写后的安全语句', () => {
    const result: ValidateResult = { ok: true, reasons: [], safeStatement: 'SELECT 统计口径 LIMIT 500' };
    const html = renderToStaticMarkup(<ResultPanel result={result} />);
    expect(html).toContain('校验通过');
    expect(html).toContain('改写后的安全语句');
    expect(html).toContain('LIMIT 500');
    expect(html).not.toContain('拦截');
  });

  it('拦截态显示拦截结论与全部原因，不显示安全语句', () => {
    const result: ValidateResult = {
      ok: false,
      reasons: ['禁止修改数据的语句', '禁止一次取出全部数据列'],
      safeStatement: null,
    };
    const html = renderToStaticMarkup(<ResultPanel result={result} />);
    expect(html).toContain('已拦截');
    expect(html).toContain('拦截原因');
    expect(html).toContain('禁止修改数据的语句');
    expect(html).toContain('禁止一次取出全部数据列');
    expect(html).not.toContain('改写后的安全语句');
  });

  it('多行原因逐条渲染（含重复文案行）', () => {
    const result: ValidateResult = {
      ok: false,
      reasons: ['禁止修改数据的语句', '禁止修改数据的语句'],
      safeStatement: null,
    };
    const html = renderToStaticMarkup(<ResultPanel result={result} />);
    expect((html.match(/禁止修改数据的语句/g) ?? []).length).toBe(2);
  });
});
