import type { TimeRange } from '../lib/types';
import type { AuditViewResponse } from '../lib/types';
import { cellToText, filterRowsByRecentDays } from '../lib/view';
import { tokens } from '../theme/tokens';

/**
 * src/components/AuditEventsTable.tsx —— 数据区四：高敏操作与异常审计流水表
 * （数据源 v_jty_audit_events；列结构完全由 K3 响应 columns 驱动，不假设列名；
 * 时间范围在展示层按 event_time 过滤；长文本单元格截断展示）。
 */

const MAX_PREVIEW_ROWS = 30;
const METADATA_PREVIEW_LIMIT = 60;

export interface AuditEventsTableProps {
  resp: AuditViewResponse | null;
  error: string | null;
  loading: boolean;
  timeRange: TimeRange;
}

export function AuditEventsTable({ resp, error, loading, timeRange }: AuditEventsTableProps) {
  const filtered = filterRowsByRecentDays(resp, ['event_time'], timeRange);
  const columns = resp?.columns ?? [];
  const previewRows = filtered.slice(0, MAX_PREVIEW_ROWS);
  const hiddenCount = filtered.length - previewRows.length;

  return (
    <section className="jty-card p-3" data-testid="ops-audit-events">
      <div className="mb-2 flex items-center gap-2">
        <h2 className="text-sm font-semibold" style={{ color: tokens.colors.textMain }}>
          高敏操作与异常审计流水
        </h2>
        {loading ? (
          <span className="text-xs" style={{ color: tokens.colors.textMuted }}>加载中…</span>
        ) : error !== null ? (
          <span className="text-xs" style={{ color: tokens.colors.danger }}>{error}</span>
        ) : (
          <span
            className="inline-block h-2 w-2 rounded-full"
            style={{ backgroundColor: tokens.colors.success }}
            title="数据加载正常"
            data-testid="ops-audit-events-ok-dot"
          />
        )}
        <span className="ml-auto text-xs" style={{ color: tokens.colors.textMuted }}>
          窗口内 {filtered.length} 条
        </span>
      </div>
      <div className="max-h-72 overflow-auto">
        <table className="w-full border-collapse text-left text-xs" data-testid="ops-audit-events-table">
          <thead>
            <tr>
              {columns.map((column) => (
                <th
                  key={column}
                  className="border-b px-2 py-1 font-medium"
                  style={{ borderColor: tokens.colors.border, color: tokens.colors.textMuted }}
                >
                  {column}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {previewRows.map((row, rowIndex) => (
              <tr key={`audit-event-row-${rowIndex}`} className="align-top">
                {columns.map((column) => {
                  const text = cellToText(row[column]);
                  const display = column === 'metadata' && text.length > METADATA_PREVIEW_LIMIT
                    ? `${text.slice(0, METADATA_PREVIEW_LIMIT)}…`
                    : text;
                  return (
                    <td
                      key={`${column}-${rowIndex}`}
                      className="border-b px-2 py-1"
                      style={{ borderColor: tokens.colors.border, color: tokens.colors.textMain }}
                    >
                      {display}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
        {error === null && !loading && filtered.length === 0 ? (
          <p className="py-2 text-xs" style={{ color: tokens.colors.textMuted }}>
            当前时间范围内暂无审计事件。
          </p>
        ) : null}
      </div>
      <p className="mt-1 text-xs" style={{ color: tokens.colors.textMuted }}>
        {hiddenCount > 0 ? `仅展示前 ${MAX_PREVIEW_ROWS} 条，其余 ${hiddenCount} 条可用「导出报表」获取。` : ''}
        {resp?.truncated ? ' 结果集已被服务端截断（truncated=true）。' : ''}
        数据源：v_jty_audit_events（近 180 天窗口）
      </p>
    </section>
  );
}

export default AuditEventsTable;
