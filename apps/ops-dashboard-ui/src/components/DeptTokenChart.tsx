import { useEffect, useMemo, useRef } from 'react';
import * as echarts from 'echarts';
import type { TimeRange } from '../lib/types';
import type { AuditViewResponse } from '../lib/types';
import { aggregateDeptTokens, filterRowsByRecentDays, formatNumber } from '../lib/view';
import { tokens } from '../theme/tokens';

/**
 * src/components/DeptTokenChart.tsx —— 数据区二：部门 Token 消耗水平条形图
 * （数据源 v_jty_dept_token_usage；提示+补全 Token 按部门聚合，单序列主蓝；
 * 时间范围在展示层按 stat_date 过滤，视图 DDL 固定窗口）。
 */

export interface DeptTokenChartProps {
  resp: AuditViewResponse | null;
  error: string | null;
  loading: boolean;
  timeRange: TimeRange;
}

export function DeptTokenChart({ resp, error, loading, timeRange }: DeptTokenChartProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);

  useEffect(() => {
    if (!containerRef.current) {
      return undefined;
    }
    const chart = echarts.init(containerRef.current);
    chartRef.current = chart;
    return () => {
      chart.dispose();
      chartRef.current = null;
    };
  }, []);

  const filtered = useMemo(
    () => filterRowsByRecentDays(resp, ['stat_date'], timeRange),
    [resp, timeRange],
  );
  const aggregates = useMemo(() => aggregateDeptTokens(filtered), [filtered]);

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) {
      return;
    }
    chart.setOption({
      grid: { left: 96, right: 24, top: 12, bottom: 24 },
      xAxis: {
        type: 'value',
        splitLine: { lineStyle: { color: tokens.colors.border } },
        axisLabel: { color: tokens.colors.textMuted },
      },
      yAxis: {
        type: 'category',
        inverse: true,
        data: aggregates.map((item) => item.deptName),
        axisLine: { lineStyle: { color: tokens.colors.border } },
        axisLabel: { color: tokens.colors.textMuted },
      },
      series: [
        {
          type: 'bar',
          data: aggregates.map((item) => item.totalTokens),
          itemStyle: { color: tokens.colors.primary },
          barMaxWidth: 18,
        },
      ],
      tooltip: { trigger: 'axis' },
    });
  }, [aggregates]);

  const totalTokens = aggregates.reduce((acc, item) => acc + item.totalTokens, 0);

  return (
    <section className="jty-card p-3" data-testid="ops-dept-token-chart">
      <div className="mb-2 flex items-center gap-2">
        <h2 className="text-sm font-semibold" style={{ color: tokens.colors.textMain }}>
          各部门 Token 消耗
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
            data-testid="ops-dept-token-ok-dot"
          />
        )}
        <span className="ml-auto text-xs" style={{ color: tokens.colors.textMuted }}>
          窗口合计 {formatNumber(totalTokens)} tokens
        </span>
      </div>
      <div ref={containerRef} className="h-56 w-full" style={{ backgroundColor: tokens.colors.bgCanvas }} />
      <p className="mt-1 text-xs" style={{ color: tokens.colors.textMuted }}>
        数据源：v_jty_dept_token_usage（提示 + 补全 Token 按部门聚合，展示前 {aggregates.length} 个部门）
      </p>
    </section>
  );
}

export default DeptTokenChart;
