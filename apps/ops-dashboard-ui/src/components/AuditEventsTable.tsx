import { Fragment, useMemo, useState } from 'react';
import type { AuditRecordScope, DetailItem } from '../lib/auditActions';
import { selectAuditEvents } from '../lib/auditActions';
import {
  AUDIT_COLUMNS,
  AUDIT_SCOPE_LABEL,
  AUDIT_SCOPE_OPTIONS,
  AUDIT_TABLE_MAX_ROWS,
  BLOCKED_TAG_LABEL,
  DASHBOARD_TABS,
  DETAIL_EMPTY_LABEL,
  DETAIL_HIDE_LABEL,
  DETAIL_SHOW_LABEL,
  EMPTY_LABEL,
  auditCountHint,
  rangeScopeLabel,
  toAuditRowModels,
} from '../lib/labels';
import type { AuditRowModel } from '../lib/labels';
import { isResponseCapped } from '../lib/types';
import type { AuditViewResponse, TimeRange } from '../lib/types';
import { resolveDateRange } from '../lib/view';
import { OpsSection } from './OpsSection';
import { OpsSelect } from './OpsSelect';

/**
 * src/components/AuditEventsTable.tsx —— 页签一「敏感操作与安全审计记录」
 *
 * 列：时间 / 操作类型 / 对象编号 / 说明 / 详情。列名与操作类型一律通俗中文；
 * 未知或缺失的操作类型显示「其他操作」，可展开查看已中文化的详情；
 * 原始详情文本不直接展示（只展示白名单内字段，见 src/lib/auditActions.ts）。
 * 随时间范围变化（标题旁显示统计区间），另提供「记录范围」筛选；
 * 导出与本表共用同一筛选函数，所见即所得。
 */

const COLUMN_COUNT = 5;
const AUDIT_TAB = DASHBOARD_TABS[0];

export interface AuditEventsTableProps {
  resp: AuditViewResponse | null;
  pending: boolean;
  refreshing: boolean;
  failed: boolean;
  timeRange: TimeRange;
  scope: AuditRecordScope;
  onScopeChange: (scope: AuditRecordScope) => void;
  now: Date;
}

/** 展开后的详情行（纯展示：只输出白名单内已中文化的字段） */
export function AuditDetailRow({ id, details }: { id: string; details: readonly DetailItem[] }) {
  return (
    <tr id={id} data-testid="ops-audit-row-detail">
      <td colSpan={COLUMN_COUNT}>
        {details.length > 0 ? (
          <dl className="jty-detail-list">
            {details.map((item) => (
              <Fragment key={item.label}>
                <dt>{item.label}</dt>
                <dd>{item.value}</dd>
              </Fragment>
            ))}
          </dl>
        ) : (
          <p className="jty-hint">{DETAIL_EMPTY_LABEL}</p>
        )}
      </td>
    </tr>
  );
}

/** 单条审计记录行（纯展示） */
export function AuditRecordRow({ row, open, onToggle }: { row: AuditRowModel; open: boolean; onToggle: () => void }) {
  const detailId = `ops-audit-detail-${row.key}`;
  return (
    <>
      <tr data-testid="ops-audit-row">
        <td className="whitespace-nowrap">{row.timeText}</td>
        <td>
          <span className="inline-flex flex-wrap items-center gap-2">
            {row.actionText}
            {row.blocked ? <span className="jty-tag">{BLOCKED_TAG_LABEL}</span> : null}
          </span>
        </td>
        <td className="max-w-[240px] break-all">{row.targetText}</td>
        <td className="max-w-[360px] whitespace-pre-wrap break-words">{row.reasonText}</td>
        <td>
          <button
            type="button"
            className="jty-btn-link"
            aria-expanded={open}
            aria-controls={detailId}
            onClick={onToggle}
          >
            {open ? DETAIL_HIDE_LABEL : DETAIL_SHOW_LABEL}
          </button>
        </td>
      </tr>
      {open ? <AuditDetailRow id={detailId} details={row.details} /> : null}
    </>
  );
}

export function AuditEventsTable({
  resp,
  pending,
  refreshing,
  failed,
  timeRange,
  scope,
  onScopeChange,
  now,
}: AuditEventsTableProps) {
  const [expandedKeys, setExpandedKeys] = useState<ReadonlySet<string>>(() => new Set<string>());

  const rows = useMemo(
    () => toAuditRowModels(selectAuditEvents(resp, timeRange, scope, now)),
    [resp, timeRange, scope, now],
  );
  const shownRows = rows.slice(0, AUDIT_TABLE_MAX_ROWS);
  const hint = auditCountHint(rows.length, shownRows.length, isResponseCapped(resp));
  const rangeScope = rangeScopeLabel(resolveDateRange(timeRange, now));

  const toggleRow = (key: string): void => {
    setExpandedKeys((prev) => {
      const next = new Set(prev);
      if (next.has(key)) {
        next.delete(key);
      } else {
        next.add(key);
      }
      return next;
    });
  };

  return (
    <OpsSection
      title={AUDIT_TAB.label}
      scope={rangeScope}
      pending={pending}
      refreshing={refreshing}
      failed={failed}
      headingId="ops-audit-heading"
      testId="ops-audit-events"
      actions={
        <>
          <label className="jty-hint" htmlFor="ops-audit-scope">
            {AUDIT_SCOPE_LABEL}
          </label>
          <OpsSelect
            id="ops-audit-scope"
            value={scope}
            options={AUDIT_SCOPE_OPTIONS}
            onChange={onScopeChange}
            testId="ops-audit-scope"
          />
        </>
      }
      footer={hint !== '' ? <p className="jty-hint">{hint}</p> : null}
    >
      <div className="overflow-x-auto" role="tabpanel" id="ops-tabpanel-audit" aria-labelledby="ops-tab-audit">
        <table className="jty-table" data-testid="ops-audit-events-table">
          <thead>
            <tr>
              <th scope="col">{AUDIT_COLUMNS.time}</th>
              <th scope="col">{AUDIT_COLUMNS.action}</th>
              <th scope="col">{AUDIT_COLUMNS.target}</th>
              <th scope="col">{AUDIT_COLUMNS.reason}</th>
              <th scope="col">{AUDIT_COLUMNS.detail}</th>
            </tr>
          </thead>
          <tbody>
            {shownRows.length === 0 ? (
              <tr>
                <td colSpan={COLUMN_COUNT} className="jty-empty">
                  {EMPTY_LABEL}
                </td>
              </tr>
            ) : (
              shownRows.map((row) => (
                <AuditRecordRow
                  key={row.key}
                  row={row}
                  open={expandedKeys.has(row.key)}
                  onToggle={() => toggleRow(row.key)}
                />
              ))
            )}
          </tbody>
        </table>
      </div>
    </OpsSection>
  );
}

export default AuditEventsTable;
