import type { ReactNode } from 'react';
import { LOAD_FAILED_LABEL, LOADING_LABEL } from '../lib/labels';

/**
 * src/components/OpsSection.tsx —— 区块卡片（标题 + 口径标签 + 状态 + 内容 + 底注）
 *
 * 全页各数据区统一使用本组件，保证标题层级、字号与间距一致（docs/ui-spec.md 第 6 节第 9 条：
 * 区块标题 16px、辅助说明不小于 13px）。标题旁的口径标签用于说明本区是否受时间范围影响。
 * 三种状态在此统一处理：
 *   pending    —— 首次加载尚未返回：主体显示「加载中…」，不渲染底注（避免先闪出「暂无数据」）；
 *   refreshing —— 重新加载：保留已有数据，仅标题行提示「加载中…」；
 *   failed     —— 加载失败：主体显示通俗提示；错误原文只进浏览器控制台，不在此展示。
 */

export interface OpsSectionProps {
  title: string;
  /** 标题旁的口径标签：统计区间 / 实时存量 */
  scope?: string;
  /** 首次加载尚未返回（此时没有数据可显示） */
  pending?: boolean;
  /** 正在重新加载（保留已有数据，仅提示加载中） */
  refreshing?: boolean;
  /** 本区数据加载失败 */
  failed?: boolean;
  /** 标题行右侧控件区 */
  actions?: ReactNode;
  /** 底部辅助说明（加载中与失败状态下不渲染） */
  footer?: ReactNode;
  /** 标题元素 id（供 aria-labelledby 引用） */
  headingId: string;
  testId: string;
  children?: ReactNode;
}

export function OpsSection({
  title,
  scope,
  pending = false,
  refreshing = false,
  failed = false,
  actions,
  footer,
  headingId,
  testId,
  children,
}: OpsSectionProps) {
  let body: ReactNode = children;
  if (pending) {
    body = (
      <p className="jty-empty" role="status">
        {LOADING_LABEL}
      </p>
    );
  } else if (failed) {
    body = (
      <p className="jty-empty jty-text-danger" role="status">
        {LOAD_FAILED_LABEL}
      </p>
    );
  }
  const showFooter = !pending && !failed && footer !== undefined && footer !== null;

  return (
    <section className="jty-card flex min-w-0 flex-col" aria-labelledby={headingId} data-testid={testId}>
      <header className="flex flex-wrap items-center gap-x-3 gap-y-2 px-4 pt-4">
        <h2 id={headingId} className="jty-section-title">
          {title}
        </h2>
        {scope !== undefined ? <span className="jty-tag">{scope}</span> : null}
        {refreshing && !pending ? (
          <span className="jty-hint" role="status">
            {LOADING_LABEL}
          </span>
        ) : null}
        {actions !== undefined ? (
          <div className="ml-auto flex min-w-0 flex-wrap items-center gap-2">{actions}</div>
        ) : null}
      </header>
      <div className="min-w-0 px-4 pb-4 pt-3">{body}</div>
      {showFooter ? <footer className="jty-section-footer">{footer}</footer> : null}
    </section>
  );
}

export default OpsSection;
