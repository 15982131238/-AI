import type { AuditViewResponse } from '../lib/types';
import { cellToText, formatNumber, sumNumber } from '../lib/view';
import { tokens } from '../theme/tokens';

/**
 * src/components/KbAssetSummaryCard.tsx —— 数据区三：知识库资产汇总卡
 * （数据源 v_jty_kb_asset_summary；空间明细列表 + 头部合计指标）。
 */

export interface KbAssetSummaryCardProps {
  resp: AuditViewResponse | null;
  error: string | null;
  loading: boolean;
}

export function KbAssetSummaryCard({ resp, error, loading }: KbAssetSummaryCardProps) {
  const rows = resp?.rows ?? [];
  const spaceCount = rows.length;
  const docTotal = sumNumber(rows, ['doc_count']);
  const folderTotal = sumNumber(rows, ['folder_count']);
  const previewRows = rows.slice(0, 8);

  return (
    <section className="jty-card p-3" data-testid="ops-kb-asset-summary">
      <div className="mb-2 flex items-center gap-2">
        <h2 className="text-sm font-semibold" style={{ color: tokens.colors.textMain }}>
          知识库资产汇总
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
            data-testid="ops-kb-asset-ok-dot"
          />
        )}
      </div>
      <div className="grid grid-cols-3 gap-2">
        <div className="rounded border p-2" style={{ borderColor: tokens.colors.border }}>
          <p className="text-xs" style={{ color: tokens.colors.textMuted }}>知识空间数</p>
          <p className="mt-1 text-lg font-semibold" style={{ color: tokens.colors.textMain }}>
            {formatNumber(spaceCount)}
          </p>
        </div>
        <div className="rounded border p-2" style={{ borderColor: tokens.colors.border }}>
          <p className="text-xs" style={{ color: tokens.colors.textMuted }}>文档总数</p>
          <p className="mt-1 text-lg font-semibold" style={{ color: tokens.colors.textMain }}>
            {formatNumber(docTotal)}
          </p>
        </div>
        <div className="rounded border p-2" style={{ borderColor: tokens.colors.border }}>
          <p className="text-xs" style={{ color: tokens.colors.textMuted }}>目录总数</p>
          <p className="mt-1 text-lg font-semibold" style={{ color: tokens.colors.textMain }}>
            {formatNumber(folderTotal)}
          </p>
        </div>
      </div>
      <ul className="mt-2 max-h-40 overflow-y-auto" data-testid="ops-kb-asset-list">
        {previewRows.map((row, index) => (
          <li
            key={`kb-asset-row-${index}`}
            className="flex items-center justify-between border-b py-1 text-xs last:border-b-0"
            style={{ borderColor: tokens.colors.border, color: tokens.colors.textMain }}
          >
            <span className="truncate">{cellToText(row['space_name'])}</span>
            <span style={{ color: tokens.colors.textMuted }}>
              文档 {cellToText(row['doc_count'])} · 目录 {cellToText(row['folder_count'])}
              · 更新 {cellToText(row['last_updated_at'])}
            </span>
          </li>
        ))}
        {rows.length > previewRows.length ? (
          <li className="pt-1 text-xs" style={{ color: tokens.colors.textMuted }}>
            其余 {rows.length - previewRows.length} 个空间从略（接口共返回 {rows.length} 行
            {resp?.truncated ? '，结果集已被服务端截断' : ''}）
          </li>
        ) : null}
      </ul>
      <p className="mt-1 text-xs" style={{ color: tokens.colors.textMuted }}>
        数据源：v_jty_kb_asset_summary
      </p>
    </section>
  );
}

export default KbAssetSummaryCard;
