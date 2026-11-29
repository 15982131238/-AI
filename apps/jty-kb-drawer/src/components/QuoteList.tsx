import { truncateQuote } from '../lib/quote';
import type { Citation } from '../lib/types';
import { tokens } from '../theme/tokens';

/**
 * src/components/QuoteList.tsx
 *
 * 渲染引用角标 [1] [2] 与对应 quote 文本。
 * quote 长度硬上限 300 字符（契约 C3）：渲染前统一走 `truncateQuote`，
 * 保证 DOM 内文本长度恒 ≤300 字符。
 */

export interface QuoteListProps {
  citations: Citation[];
  /** 当前激活的角标序号 */
  activeIndex?: number | null;
  /** 点击角标回调（点击后右侧抽屉切至 PDF 溯源页并绘红框） */
  onSelect?: (citation: Citation) => void;
}

export function QuoteList({ citations, activeIndex = null, onSelect }: QuoteListProps) {
  if (!citations || citations.length === 0) {
    return (
      <p className="text-sm" style={{ color: tokens.colors.textMuted }} data-testid="quote-list-empty">
        暂无可溯源引用。
      </p>
    );
  }

  return (
    <ul className="flex flex-col gap-2" data-testid="quote-list">
      {citations.map((citation) => {
        const active = citation.index === activeIndex;
        return (
          <li
            key={`${citation.source_title}-${citation.index}`}
            className="rounded border p-2"
            style={{
              borderColor: active ? tokens.colors.primary : tokens.colors.border,
              backgroundColor: active ? tokens.colors.bgCanvas : tokens.colors.bgCanvas,
            }}
          >
            <div className="flex items-center gap-2">
              <button
                type="button"
                className="rounded border px-2 py-0.5 text-xs font-medium"
                style={{
                  color: tokens.colors.primary,
                  borderColor: tokens.colors.primary,
                  backgroundColor: tokens.colors.bgCanvas,
                }}
                onClick={() => onSelect?.(citation)}
                data-testid={`citation-badge-${citation.index}`}
              >
                [{citation.index}]
              </button>
              <span className="truncate text-xs" style={{ color: tokens.colors.textMuted }}>
                {citation.source_title} · 第 {citation.page_no} 页
              </span>
            </div>
            <p
              className="mt-1 whitespace-pre-wrap break-words text-sm"
              style={{ color: tokens.colors.textMain }}
              data-testid={`citation-quote-${citation.index}`}
            >
              {truncateQuote(citation.quote)}
            </p>
          </li>
        );
      })}
    </ul>
  );
}

export default QuoteList;
