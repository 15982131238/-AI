/*
 * 初始密码对话框：仅在密码产生时展示一次，提供复制按钮；
 * 关闭后密码从内存清除，不落任何本地存储。
 */
import { useState } from 'react';
import BaseModal from './BaseModal';

interface PasswordModalProps {
  username: string;
  password: string;
  onClose: () => void;
}

function copyWithFallback(text: string): void {
  const area = document.createElement('textarea');
  area.value = text;
  area.setAttribute('readonly', '');
  area.style.position = 'fixed';
  area.style.left = '-9999px';
  document.body.appendChild(area);
  area.select();
  document.execCommand('copy');
  area.remove();
}

export default function PasswordModal({ username, password, onClose }: PasswordModalProps) {
  const [copied, setCopied] = useState(false);

  async function handleCopy(): Promise<void> {
    const clipboardApi = navigator.clipboard as Clipboard | undefined;
    try {
      if (clipboardApi !== undefined) {
        await clipboardApi.writeText(password);
      } else {
        copyWithFallback(password);
      }
    } catch {
      copyWithFallback(password);
    }
    setCopied(true);
  }

  return (
    <BaseModal
      title="初始密码"
      onClose={onClose}
      footer={
        <button
          type="button"
          onClick={onClose}
          className="rounded-card bg-primary px-4 py-2 text-sm text-bg-canvas hover:bg-primary-hover"
        >
          我已保存
        </button>
      }
    >
      <p className="text-sm text-text-main">
        已为成员「{username}」生成初始密码。密码仅显示这一次，请立即复制并妥善保存。
      </p>
      <div className="mt-3 flex items-center gap-2">
        <div className="flex-1 rounded-card border border-border bg-bg-subtle px-3 py-2 text-base tracking-widest text-text-main">
          {password}
        </div>
        <button
          type="button"
          onClick={() => {
            void handleCopy();
          }}
          className="rounded-card border border-primary px-3 py-2 text-sm text-primary hover:bg-primary-soft"
        >
          {copied ? '已复制' : '复制'}
        </button>
      </div>
    </BaseModal>
  );
}
