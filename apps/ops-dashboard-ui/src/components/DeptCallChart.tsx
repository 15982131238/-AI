import { useMemo, useState } from 'react';
import {
  DEPT_CHART_TITLE,
  DEPT_METRIC_OPTIONS,
  EMPTY_LABEL,
  buildDeptChartData,
  deptCoverageHint,
  rangeScopeLabel,
} from '../lib/labels';
import { buildDeptBarOption } from '../lib/chartOptions';
import { useEchart } from '../lib/useEchart';
import { COL } from '../lib/types';
import type { AuditViewResponse, TimeRange } from '../lib/types';
import { filterRowsByRecentDays, resolveDateRange } from '../lib/view';
import type { DeptMetric } from '../lib/view';
import { OpsSection } from './OpsSection';

/**
 * src/components/DeptCallChart.tsx —— 左图「各部门调用分布」水平条形图
 *
 * 按部门聚合调用量或 Token 用量（可切换），用量最高者在最上，最多展示前 N 个部门；
 * 随时间范围变化（标题旁显示统计区间）。无数据时不渲染图表，统一显示「暂无数据」。
 */

export interface DeptCallChartProps {
  resp: AuditViewResponse | null;
  pending: boolean;
  refreshing: boolean;
  failed: boolean;
  timeRange: TimeRange;
  now: Date;
}

export function DeptCallChart({ resp, pending, refreshing, failed, timeRange, now }: DeptCallChartProps) {
  const [metric, setMetric] = useState<DeptMetric>('calls');

  const filtered = useMemo(
    () => filterRowsByRecentDays(resp?.rows ?? [], [COL.statDate], timeRange, now),
    [resp, timeRange, now],
  );
  const data = useMemo(() => buildDeptChartData(filtered, metric), [filtered, metric]);
  const hasData = data.labels.length > 0;
  const option = useMemo(() => buildDeptBarOption(data.labels, data.values, metric), [data, metric]);
  const containerRef = useEchart(option, hasData);
  const scope = rangeScopeLabel(resolveDateRange(timeRange, now));

  return (
    <OpsSection
      title={DEPT_CHART_TITLE}
      scope={scope}
      pending={pending}
      refreshing={refreshing}
      failed={failed}
      headingId="ops-dept-call-heading"
      testId="ops-dept-call-chart"
      actions={
        <div className="jty-seg" role="group" aria-label={DEPT_CHART_TITLE}>
          {DEPT_METRIC_OPTIONS.map((optionItem) => (
            <button
              key={optionItem.value}
              type="button"
              className="jty-seg-item"
              aria-pressed={metric === optionItem.value}
              onClick={() => setMetric(optionItem.value)}
              data-testid={`ops-dept-metric-${optionItem.value}`}
            >
              {optionItem.label}
            </button>
          ))}
        </div>
      }
      footer={hasData ? <p className="jty-hint">{deptCoverageHint(data.total, data.labels.length)}</p> : null}
    >
      {hasData ? (
        <div ref={containerRef} className="h-72 w-full min-w-0" data-testid="ops-dept-call-chart-canvas" />
      ) : (
        <p className="jty-empty" data-testid="ops-dept-call-chart-empty">
          {EMPTY_LABEL}
        </p>
      )}
    </OpsSection>
  );
}

export default DeptCallChart;
