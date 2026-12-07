import { useMemo } from 'react';
import { TREND_CHART_TITLE, EMPTY_LABEL, rangeScopeLabel } from '../lib/labels';
import { buildTrendOption } from '../lib/chartOptions';
import { useEchart } from '../lib/useEchart';
import { COL } from '../lib/types';
import type { AuditViewResponse, TimeRange } from '../lib/types';
import { aggregateDailyTokens, filterRowsByRecentDays, resolveDateRange } from '../lib/view';
import { OpsSection } from './OpsSection';

/**
 * src/components/TokenTrendChart.tsx —— 右图「Token 趋势」按日折线
 *
 * 随时间范围变化（标题旁显示统计区间）。每个有数据的调用端类型一条序列；
 * 无数据的类型不产生序列（桌面端待二期数据接入后自然出现，接入前不渲染空序列）。
 * 无数据时不渲染图表，统一显示「暂无数据」。
 */

export interface TokenTrendChartProps {
  resp: AuditViewResponse | null;
  pending: boolean;
  refreshing: boolean;
  failed: boolean;
  timeRange: TimeRange;
  now: Date;
}

export function TokenTrendChart({ resp, pending, refreshing, failed, timeRange, now }: TokenTrendChartProps) {
  const filtered = useMemo(
    () => filterRowsByRecentDays(resp?.rows ?? [], [COL.statDate], timeRange, now),
    [resp, timeRange, now],
  );
  const trend = useMemo(() => aggregateDailyTokens(filtered), [filtered]);
  const hasData = trend.dates.length > 0;
  const option = useMemo(() => buildTrendOption(trend), [trend]);
  const containerRef = useEchart(option, hasData);
  const scope = rangeScopeLabel(resolveDateRange(timeRange, now));

  return (
    <OpsSection
      title={TREND_CHART_TITLE}
      scope={scope}
      pending={pending}
      refreshing={refreshing}
      failed={failed}
      headingId="ops-token-trend-heading"
      testId="ops-token-trend-chart"
    >
      {hasData ? (
        <div ref={containerRef} className="h-72 w-full min-w-0" data-testid="ops-token-trend-chart-canvas" />
      ) : (
        <p className="jty-empty" data-testid="ops-token-trend-chart-empty">
          {EMPTY_LABEL}
        </p>
      )}
    </OpsSection>
  );
}

export default TokenTrendChart;
