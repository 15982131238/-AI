import type { ReactNode } from 'react';
import { BACK_TO_WORKBENCH_LABEL, PAGE_TITLE } from '../lib/labels';
import { tokens } from '../theme/tokens';

/**
 * src/components/OpsHeaderShell.tsx —— 顶栏外壳（登录态顶栏与鉴权提示页共用）
 *
 * 总控 Chromium 截图复核发现：鉴权提示页此前手写了一个 <header>，
 * 既无标准高度（实测 24px，规范 56px）也无返回箭头，与登录态顶栏不一致。
 * 本组件把顶栏左侧（带箭头的「返回工作台」链接 + 页面标题）与标准高度
 * （tokens.headerHeight = 56px，ui-spec 顶栏口径）收敛为唯一出处，
 * OpsTopBar 与 OpsAuthNotice 共用，保证两处页头逐像素一致。
 *
 * 右侧操作区（关于 / 时间范围 / 导出）属登录态专属，由调用方以 children 传入；
 * 鉴权提示页不传 children，页头仅保留左侧品牌区。
 */

export interface OpsHeaderShellProps {
  /** 顶栏右侧操作区（登录态顶栏的时间范围与导出；鉴权提示页不传） */
  children?: ReactNode;
  /** 顶栏容器的 data-testid（各页面自取，避免同一页面内重复） */
  testId: string;
}

export function OpsHeaderShell({ children, testId }: OpsHeaderShellProps) {
  return (
    <header
      className="jty-topbar flex items-center gap-2 px-3 sm:gap-3 sm:px-4"
      style={{ height: tokens.headerHeight }}
      data-testid={testId}
    >
      <a
        href="/"
        className="jty-topbar-link inline-flex shrink-0 items-center gap-1 rounded"
        data-testid="ops-back-workbench"
      >
        <svg width="14" height="14" viewBox="0 0 14 14" aria-hidden="true">
          <path
            d="M8.5 3 4.5 7l4 4"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.6"
            strokeLinecap="round"
            strokeLinejoin="round"
          />
        </svg>
        <span className="hidden sm:inline">{BACK_TO_WORKBENCH_LABEL}</span>
      </a>
      <h1 className="jty-topbar-title min-w-0 truncate">{PAGE_TITLE}</h1>
      {children}
    </header>
  );
}

export default OpsHeaderShell;
