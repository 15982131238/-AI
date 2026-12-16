/*
 * 全局提示条：报错态（红）与一般提示（灰）两种形态，可手动关闭。
 */

export type NoticeKind = 'error' | 'info';

interface NoticeBannerProps {
  kind: NoticeKind;
  text: string;
  onClose: () => void;
}

export default function NoticeBanner({ kind, text, onClose }: NoticeBannerProps) {
  const isError = kind === 'error';
  return (
    <div
      className={`flex items-center justify-between rounded-card border px-4 py-2 text-sm ${
        isError ? 'border-danger text-danger' : 'border-border text-text-muted'
      }`}
      role="status"
    >
      <span>{text}</span>
      <button type="button" onClick={onClose} className="ml-3 hover:underline">
        关闭
      </button>
    </div>
  );
}
