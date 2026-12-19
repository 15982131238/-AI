/*
 * src/components/__tests__/AuthNotice.test.tsx —— 鉴权失败固定中文提示页静态渲染测试
 *
 * F3 缺陷修复：401（登录已失效）与 403（无权访问）必须分别提示，
 * 登录过期不得被引导去「联系管理员开通」。
 */
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import AuthNotice, { AUTH_NOTICE } from '../AuthNotice';

describe('鉴权失败提示页（401 与 403 分别处理）', () => {
  it('401 渲染「登录已失效」与重新登录说明，不出现「联系管理员开通」', () => {
    const html = renderToStaticMarkup(<AuthNotice kind="unauthenticated" />);
    expect(html).toContain('登录已失效');
    expect(html).toContain('请返回工作台重新登录后再使用本页面');
    expect(html).not.toContain('联系管理员开通');
    expect(html).toContain('href="/"');
  });

  it('403 渲染「无权访问」与联系管理员说明', () => {
    const html = renderToStaticMarkup(<AuthNotice kind="denied" />);
    expect(html).toContain('无权访问');
    expect(html).toContain('您没有权限查看此页面，请联系管理员开通');
    expect(html).toContain('href="/"');
  });

  it('两类文案的标题与说明互不相同（不得混用）', () => {
    expect(AUTH_NOTICE.unauthenticated.title).not.toBe(AUTH_NOTICE.denied.title);
    expect(AUTH_NOTICE.unauthenticated.description).not.toBe(AUTH_NOTICE.denied.description);
  });
});
