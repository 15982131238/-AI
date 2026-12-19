import {
  AUTH_DENIED_DESCRIPTION,
  AUTH_DENIED_TITLE,
  AUTH_EXPIRED_DESCRIPTION,
  AUTH_EXPIRED_TITLE,
  AUTH_NOTICE_BACK_LABEL,
} from '../lib/labels';
import type { AuthKind } from '../lib/useAuditViews';
import { OpsHeaderShell } from './OpsHeaderShell';

/**
 * src/components/OpsAuthNotice.tsx —— 鉴权失败固定中文提示页
 *
 * 未登录（会话失效）与已登录但无权限分两种文案，绝不混用：
 * 登录过期不得被引导去「联系管理员开通」（F3 缺陷修复）。
 * 该状态下页面不展示任何数据面板与「加载失败 / 重试」提示条，
 * 也不向浏览器控制台输出错误（ui-spec 第 6 节第 4 条：控制台 0 Error）。
 *
 * 视觉口径（总控 Chromium 截图复核后修正）：
 *   - 页头复用 OpsHeaderShell（与登录态顶栏逐像素一致：标准高度 + 返回箭头）；
 *   - 正文「返回工作台」链接用主色文字链接类 .jty-link，
 *     不再沿用顶栏的 .jty-topbar-link（深蓝底白字，浅色画布上白字白底不可见）。
 */

interface OpsAuthNoticeProps {
  /** 鉴权失败种类：未登录 / 无权限 */
  kind: AuthKind;
}

export function OpsAuthNotice({ kind }: OpsAuthNoticeProps) {
  const title = kind === 'unauthenticated' ? AUTH_EXPIRED_TITLE : AUTH_DENIED_TITLE;
  const description =
    kind === 'unauthenticated' ? AUTH_EXPIRED_DESCRIPTION : AUTH_DENIED_DESCRIPTION;
  return (
    <div className="jty-page flex h-full min-w-0 flex-col" data-testid="ops-auth-notice">
      <OpsHeaderShell testId="ops-notice-topbar" />
      <main className="flex min-w-0 flex-1 items-center justify-center px-4 py-6">
        <div className="text-center" data-testid="ops-auth-notice-body">
          <p className="jty-section-title">{title}</p>
          <p className="jty-hint mt-2">{description}</p>
          <a href="/" className="jty-link mt-4 inline-block">
            {AUTH_NOTICE_BACK_LABEL}
          </a>
        </div>
      </main>
    </div>
  );
}

export default OpsAuthNotice;
