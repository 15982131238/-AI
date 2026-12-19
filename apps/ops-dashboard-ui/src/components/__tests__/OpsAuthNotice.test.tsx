/*
 * src/components/__tests__/OpsAuthNotice.test.tsx —— 鉴权失败固定中文提示页静态渲染测试
 *
 * F3 缺陷修复：审计看板未登录 / 无权限时整页转固定中文提示页，
 * 401 与 403 文案必须不同，且不出现「加载失败 / 重试」提示。
 */
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import OpsAuthNotice from '../OpsAuthNotice';
import OpsTopBar from '../OpsTopBar';

describe('鉴权失败提示页（401 与 403 分别处理）', () => {
  it('401 渲染「登录已失效」与重新登录说明，不出现「联系管理员开通」', () => {
    const html = renderToStaticMarkup(<OpsAuthNotice kind="unauthenticated" />);
    expect(html).toContain('登录已失效');
    expect(html).toContain('请返回工作台重新登录后再使用本页面');
    expect(html).not.toContain('联系管理员开通');
    expect(html).toContain('href="/"');
  });

  it('403 渲染「无权访问」与联系管理员说明', () => {
    const html = renderToStaticMarkup(<OpsAuthNotice kind="denied" />);
    expect(html).toContain('无权访问');
    expect(html).toContain('您没有权限查看此页面，请联系管理员开通');
    expect(html).toContain('href="/"');
  });

  it('不渲染「加载失败 / 重试」提示与数据面板', () => {
    const html = renderToStaticMarkup(<OpsAuthNotice kind="denied" />);
    expect(html).not.toContain('部分数据暂时无法加载');
    expect(html).not.toContain('重试');
    expect(html).not.toContain('ops-error-banner');
  });
});

/* ---------------------------------------------------------------------------
 * 提示页视觉复核（总控 Chromium 截图复核发现的两处缺陷）：
 *   ① 正文「返回工作台」链接沿用顶栏白字链接类 → 浅色画布上白字白底不可见；
 *   ② 页头手写 <header>，无标准高度与返回箭头 → 与登录态顶栏不一致。
 * ------------------------------------------------------------------------- */

/** 取出正文区（<main>…</main>）标记，用于逐段断言页头与正文互不串样式 */
function sectionOf(html: string, tag: 'header' | 'main'): string {
  const matched = new RegExp(`<${tag}[\\s\\S]*?</${tag}>`).exec(html);
  return matched === null ? '' : matched[0];
}

describe('提示页视觉：正文链接可见且页头为标准顶栏', () => {
  it('正文「返回工作台」链接使用主色文字链接类，不沿用顶栏白字链接类', () => {
    const html = renderToStaticMarkup(<OpsAuthNotice kind="denied" />);
    const body = sectionOf(html, 'main');
    expect(body).toContain('jty-link');
    expect(body).not.toContain('jty-topbar-link');
  });

  it('页头复用标准顶栏：含返回箭头、标准高度与页面标题', () => {
    const html = renderToStaticMarkup(<OpsAuthNotice kind="denied" />);
    const header = sectionOf(html, 'header');
    expect(header).toContain('jty-topbar');
    expect(header).toContain('height:56px');
    expect(header).toContain('data-testid="ops-back-workbench"');
    expect(header).toContain('<svg');
    expect(header).toContain('返回工作台');
  });

  it('提示页与登录态顶栏的页头左侧逐字一致（同一共享组件渲染）', () => {
    const noticeHeader = sectionOf(renderToStaticMarkup(<OpsAuthNotice kind="denied" />), 'header');
    const topBarHeader = sectionOf(
      renderToStaticMarkup(
        <OpsTopBar timeRange="30d" onTimeRangeChange={() => {}} onExport={() => {}} exportDisabled={false} />,
      ),
      'header',
    );
    // 页头左侧（返回箭头链接 + 页面标题）必须逐字相同；右侧操作区按状态不同，不参与比较
    const brand = (html: string): string => {
      const matched = /(<a[\s\S]*?<\/a>)(<h1[\s\S]*?<\/h1>)/.exec(html);
      return matched === null ? '' : matched[0];
    };
    expect(brand(noticeHeader)).not.toBe('');
    expect(brand(noticeHeader)).toBe(brand(topBarHeader));
  });
});
