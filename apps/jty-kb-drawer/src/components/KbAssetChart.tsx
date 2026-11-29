import { useEffect, useRef } from 'react';
import * as echarts from 'echarts';
import { tokens } from '../theme/tokens';

/**
 * src/components/KbAssetChart.tsx
 *
 * 团队知识库资产分布（ECharts，单序列主蓝，克制的坐标轴与分隔线）。
 * 统一栈要求 apps/* 使用 ECharts；颜色一律取自 src/theme/tokens.ts。
 */

export interface KbAssetChartProps {
  /** 分类名 */
  categories: string[];
  /** 各类资产数量 */
  values: number[];
}

export function KbAssetChart({ categories, values }: KbAssetChartProps) {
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

  useEffect(() => {
    const chart = chartRef.current;
    if (!chart) {
      return;
    }
    chart.setOption({
      grid: { left: 48, right: 16, top: 16, bottom: 28 },
      xAxis: {
        type: 'category',
        data: categories,
        axisLine: { lineStyle: { color: tokens.colors.border } },
        axisLabel: { color: tokens.colors.textMuted },
      },
      yAxis: {
        type: 'value',
        splitLine: { lineStyle: { color: tokens.colors.border } },
        axisLabel: { color: tokens.colors.textMuted },
      },
      series: [
        {
          type: 'bar',
          data: values,
          itemStyle: { color: tokens.colors.primary },
          barMaxWidth: 24,
        },
      ],
    });
  }, [categories, values]);

  return (
    <div
      ref={containerRef}
      className="h-40 w-full"
      style={{ backgroundColor: tokens.colors.bgCanvas }}
      data-testid="kb-asset-chart"
    />
  );
}

export default KbAssetChart;
