/*
 * QueryPanel 组件静态渲染测试：语句输入框 + 「安全校验」「清空」按钮
 * （契约 K3 按钮清单的渲染级断言；行为流转由 appState 纯 reducer 单测覆盖）。
 */
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import QueryPanel from './QueryPanel';

const noop = (): void => {};

/** 匹配元素上的真实 disabled 属性（区别于 Tailwind 的 disabled: 状态类名）。 */
function disabledAttrCount(html: string): number {
  return (html.match(/<(?:button|textarea)[^>]*\sdisabled[= >]/g) ?? []).length;
}

describe('校验输入区', () => {
  it('含中文标签、语句输入框与「安全校验」「清空」两个按钮', () => {
    const html = renderToStaticMarkup(
      <QueryPanel value="" busy={false} onChange={noop} onValidate={noop} onClear={noop} />,
    );
    expect(html).toContain('数据查询语句');
    expect(html).toContain('<textarea');
    expect(html).toContain('安全校验');
    expect(html).toContain('清空');
    expect(disabledAttrCount(html)).toBe(0);
  });

  it('校验中两按钮禁用且按钮文案切换为校验中提示', () => {
    const html = renderToStaticMarkup(
      <QueryPanel value="统计今年新签合同额" busy onChange={noop} onValidate={noop} onClear={noop} />,
    );
    expect(html).toContain('正在校验…');
    expect(disabledAttrCount(html)).toBe(3);
  });

  it('占位示例是一条能通过门禁的 SQL 语句（原为自然语言句子，照抄必被拦截）', () => {
    const html = renderToStaticMarkup(
      <QueryPanel value="" busy={false} onChange={noop} onValidate={noop} onClear={noop} />,
    );
    expect(html).toContain('SELECT');
    expect(html).toContain('FROM');
    expect(html).not.toContain('统计今年各专业所新签合同额');
  });

  it('注入的值渲染进输入框', () => {
    const html = renderToStaticMarkup(
      <QueryPanel value="合成语句" busy={false} onChange={noop} onValidate={noop} onClear={noop} />,
    );
    expect(html).toContain('合成语句');
  });
});
