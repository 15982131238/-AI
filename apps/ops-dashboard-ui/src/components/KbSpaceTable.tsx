import { useMemo } from 'react';
import {
  DASHBOARD_TABS,
  EMPTY_LABEL,
  KB_COLUMNS,
  SCOPE_STOCK_LABEL,
  kbCountHint,
  toKbRowModels,
} from '../lib/labels';
import type { AuditViewResponse } from '../lib/types';
import { toKbSpaces } from '../lib/view';
import { OpsSection } from './OpsSection';

/**
 * src/components/KbSpaceTable.tsx —— 页签二「知识空间明细」（存量区）
 *
 * 列：知识空间 / 文档数 / 目录数 / 最近更新。本区为实时存量，不受时间范围影响，
 * 标题旁固定标注「实时存量」，避免用户误以为受时间范围影响。
 */

const KB_TAB = DASHBOARD_TABS[1];

export interface KbSpaceTableProps {
  resp: AuditViewResponse | null;
  pending: boolean;
  refreshing: boolean;
  failed: boolean;
}

export function KbSpaceTable({ resp, pending, refreshing, failed }: KbSpaceTableProps) {
  const items = useMemo(() => toKbSpaces(resp?.rows ?? []), [resp]);
  const rows = useMemo(() => toKbRowModels(items), [items]);

  return (
    <OpsSection
      title={KB_TAB.label}
      scope={SCOPE_STOCK_LABEL}
      pending={pending}
      refreshing={refreshing}
      failed={failed}
      headingId="ops-kb-heading"
      testId="ops-kb-spaces"
      footer={<p className="jty-hint">{kbCountHint(items)}</p>}
    >
      <div className="overflow-x-auto" role="tabpanel" id="ops-tabpanel-kb" aria-labelledby="ops-tab-kb">
        <table className="jty-table" data-testid="ops-kb-spaces-table">
          <thead>
            <tr>
              <th scope="col">{KB_COLUMNS.name}</th>
              <th scope="col" className="jty-table-num">
                {KB_COLUMNS.docCount}
              </th>
              <th scope="col" className="jty-table-num">
                {KB_COLUMNS.folderCount}
              </th>
              <th scope="col">{KB_COLUMNS.lastUpdated}</th>
            </tr>
          </thead>
          <tbody>
            {rows.length === 0 ? (
              <tr>
                <td colSpan={4} className="jty-empty">
                  {EMPTY_LABEL}
                </td>
              </tr>
            ) : (
              rows.map((row) => (
                <tr key={row.key} data-testid="ops-kb-row">
                  <td className="min-w-[160px]">{row.nameText}</td>
                  <td className="jty-table-num">{row.docCountText}</td>
                  <td className="jty-table-num">{row.folderCountText}</td>
                  <td className="whitespace-nowrap">{row.lastUpdatedText}</td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </OpsSection>
  );
}

export default KbSpaceTable;
