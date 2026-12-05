/*
 * 通用对话框骨架：遮罩（.jty-overlay，色相取自共享令牌深海军蓝）+ 居中卡片。
 */
import type { ReactNode } from 'react';

interface BaseModalProps {
  title: string;
  onClose: () => void;
  children: ReactNode;
  footer?: ReactNode;
  wide?: boolean;
}

export default function BaseModal({ title, onClose, children, footer, wide }: BaseModalProps) {
  return (
    <div className="fixed inset-0 z-40 flex items-center justify-center p-4">
      <div className="jty-overlay" aria-hidden="true" />
      <div
        className={`relative w-full rounded-card border border-border bg-bg-canvas ${wide === true ? 'max-w-3xl' : 'max-w-lg'}`}
      >
        <div className="flex items-center justify-between border-b border-border px-5 py-3">
          <h2 className="text-lg font-medium text-text-main">{title}</h2>
          <button
            type="button"
            onClick={onClose}
            className="rounded-card border border-border px-3 py-1 text-sm text-text-muted hover:bg-bg-subtle"
          >
            关闭
          </button>
        </div>
        <div className="px-5 py-4">{children}</div>
        {footer !== undefined && footer !== null ? (
          <div className="flex justify-end gap-2 border-t border-border px-5 py-3">{footer}</div>
        ) : null}
      </div>
    </div>
  );
}
