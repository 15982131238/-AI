/*
 * 通用确认对话框：启停成员、重置密码等敏感操作前二次确认。
 */
import { useState } from 'react';
import { ApiError, authErrorKind, type AuthFailureKind } from '../lib/api';
import BaseModal from './BaseModal';

interface ConfirmDialogProps {
  title: string;
  description: string;
  confirmLabel: string;
  busyLabel: string;
  onConfirm: () => Promise<void>;
  onClose: () => void;
  onAuthFailure: (kind: AuthFailureKind) => void;
}

export default function ConfirmDialog({
  title,
  description,
  confirmLabel,
  busyLabel,
  onConfirm,
  onClose,
  onAuthFailure,
}: ConfirmDialogProps) {
  const [submitting, setSubmitting] = useState(false);
  const [errorText, setErrorText] = useState('');

  async function handleConfirm(): Promise<void> {
    setErrorText('');
    setSubmitting(true);
    try {
      await onConfirm();
      onClose();
    } catch (error) {
      const kind = authErrorKind(error);
      if (kind !== null) {
        onAuthFailure(kind);
        return;
      }
      setErrorText(error instanceof ApiError ? error.message : '操作失败，请稍后重试');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <BaseModal
      title={title}
      onClose={onClose}
      footer={
        <>
          <button
            type="button"
            onClick={onClose}
            className="rounded-card border border-border px-4 py-2 text-sm text-text-main hover:bg-bg-subtle"
          >
            取消
          </button>
          <button
            type="button"
            disabled={submitting}
            onClick={() => {
              void handleConfirm();
            }}
            className="rounded-card bg-primary px-4 py-2 text-sm text-bg-canvas hover:bg-primary-hover disabled:cursor-not-allowed disabled:text-bg-canvas disabled:opacity-60"
          >
            {submitting ? busyLabel : confirmLabel}
          </button>
        </>
      }
    >
      <p className="text-sm text-text-main">{description}</p>
      {errorText.length > 0 ? (
        <div className="mt-3 rounded-card border border-danger px-3 py-2 text-sm text-danger">
          {errorText}
        </div>
      ) : null}
    </BaseModal>
  );
}
