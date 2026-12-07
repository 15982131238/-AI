/*
 * 分页条：共 N 人 · 第 X / Y 页。
 */
import { totalPages } from '../lib/format';

interface PaginationBarProps {
  total: number;
  page: number;
  pageSize: number;
  onPageChange: (page: number) => void;
}

const PAGE_BUTTON_CLASS =
  'rounded-card border border-border px-3 py-1.5 text-sm text-text-main hover:bg-bg-subtle disabled:cursor-not-allowed disabled:text-text-muted';

export default function PaginationBar({ total, page, pageSize, onPageChange }: PaginationBarProps) {
  const pages = totalPages(total, pageSize);
  return (
    <div className="flex shrink-0 items-center justify-between border-t border-border px-4 py-3 text-sm text-text-muted">
      <span>共 {total} 人</span>
      <div className="flex items-center gap-3">
        <button
          type="button"
          disabled={page <= 1}
          onClick={() => onPageChange(page - 1)}
          className={PAGE_BUTTON_CLASS}
        >
          上一页
        </button>
        <span>
          第 {page} / {pages} 页
        </span>
        <button
          type="button"
          disabled={page >= pages}
          onClick={() => onPageChange(page + 1)}
          className={PAGE_BUTTON_CLASS}
        >
          下一页
        </button>
      </div>
    </div>
  );
}
