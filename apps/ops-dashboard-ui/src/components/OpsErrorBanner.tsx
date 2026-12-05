import { LOAD_FAILED_MESSAGE, RETRY_LABEL } from '../lib/labels';

/**
 * src/components/OpsErrorBanner.tsx —— 加载失败提示横幅
 *
 * 任一数据区加载失败时显示通俗中文提示（docs/ui-spec.md 第 6 节第 8 条）：
 * 界面不出现接口路径、状态码等技术细节，排查信息只进浏览器控制台。
 */

export interface OpsErrorBannerProps {
  /** 加载失败的数据区数量（≤ 0 时不渲染） */
  failedCount: number;
  onRetry: () => void;
}

export function OpsErrorBanner({ failedCount, onRetry }: OpsErrorBannerProps) {
  if (failedCount <= 0) {
    return null;
  }
  return (
    <div className="jty-banner" role="alert" data-testid="ops-error-banner">
      <span>{LOAD_FAILED_MESSAGE}</span>
      <button type="button" className="jty-control jty-btn-primary" onClick={onRetry} data-testid="ops-retry">
        {RETRY_LABEL}
      </button>
    </div>
  );
}

export default OpsErrorBanner;
