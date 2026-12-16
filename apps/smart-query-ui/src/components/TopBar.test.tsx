/*
 * TopBar 组件静态渲染测试（react-dom/server，node 环境无 DOM 依赖）：
 * 「返回工作台」链接 + 中文标题 + 口径版本徽章。
 */
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import TopBar, { CATALOG_VERSION_LABEL } from './TopBar';

describe('顶栏', () => {
  it('含「返回工作台」链接且指向工作台根路径', () => {
    const html = renderToStaticMarkup(<TopBar title="领导专属安全问数" />);
    expect(html).toContain('返回工作台');
    expect(html).toMatch(/href="\/"/);
  });

  it('含中文标题与口径版本徽章', () => {
    const html = renderToStaticMarkup(<TopBar title="领导专属安全问数" />);
    expect(html).toContain('领导专属安全问数');
    expect(html).toContain(CATALOG_VERSION_LABEL);
    expect(CATALOG_VERSION_LABEL).toBe('口径版本：2026.11');
  });
});
