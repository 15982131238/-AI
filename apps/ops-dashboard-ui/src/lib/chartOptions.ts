/**
 * src/lib/chartOptions.ts —— 图表配置（ECharts option 的纯函数构建）
 *
 * 图表内文字（坐标轴、图例、提示框）字号统一取 CHART_FONT_SIZE（不小于 13）；
 * 配色只用共享色板（src/theme/tokens.ts）；无渐变、无阴影。
 * 本模块只做类型引用、不在运行时加载图表库，便于单测直接核验配置。
 */

import type { EChartsOption, SeriesOption } from 'echarts';
import { tokens } from '../theme/tokens';
import { TREND_SERIES_NAME, clientTypeLabel } from './labels';
import { formatAxisNumber, formatNumber, monthDay } from './view';
import type { DailyTokenTrend, DeptMetric } from './view';

/** 图表内文字字号（坐标轴、图例、提示框共用） */
export const CHART_FONT_SIZE = 14;

/**
 * 提示框统一外观：白底、灰边框、主文字色。
 * 图表库默认给提示框带一层灰色投影（色板之外的灰黑色，且违反「无阴影」），此处显式关闭。
 */
const TOOLTIP_STYLE = {
  backgroundColor: tokens.colors.bgCanvas,
  borderColor: tokens.colors.border,
  textStyle: { color: tokens.colors.textMain, fontSize: CHART_FONT_SIZE },
  shadowBlur: 0,
  shadowOffsetX: 0,
  shadowOffsetY: 0,
} as const;

/** 坐标指示线：细灰色实线（图表库默认的深灰色不在色板内） */
const AXIS_POINTER = {
  type: 'line',
  lineStyle: { color: tokens.colors.border, width: 1 },
} as const;

const VALUE_AXIS_LABEL = {
  color: tokens.colors.textMuted,
  fontSize: CHART_FONT_SIZE,
  formatter: formatAxisNumber,
} as const;

/** 左图度量名称（提示框标题用） */
const DEPT_METRIC_NAMES: Readonly<Record<DeptMetric, string>> = {
  calls: '调用量',
  tokens: TREND_SERIES_NAME,
};

/**
 * 「各部门调用分布」水平条形图：部门在纵轴（用量最高者在最上），用量在横轴。
 * 纵轴标签超长时截断显示，避免撑宽图表产生横向滚动。
 */
export function buildDeptBarOption(
  labels: readonly string[],
  values: readonly number[],
  metric: DeptMetric,
): EChartsOption {
  return {
    grid: { left: 8, right: 24, top: 8, bottom: 8, containLabel: true },
    xAxis: {
      type: 'value',
      axisLabel: VALUE_AXIS_LABEL,
      splitLine: { lineStyle: { color: tokens.colors.border } },
    },
    yAxis: {
      type: 'category',
      inverse: true,
      data: [...labels],
      axisTick: { show: false },
      axisLine: { lineStyle: { color: tokens.colors.border } },
      axisLabel: {
        color: tokens.colors.textMain,
        fontSize: CHART_FONT_SIZE,
        width: 110,
        overflow: 'truncate',
      },
    },
    tooltip: {
      trigger: 'axis',
      axisPointer: { ...AXIS_POINTER, axis: 'y' },
      ...TOOLTIP_STYLE,
      valueFormatter: (value) => formatNumber(Number(value)),
    },
    series: [
      {
        name: DEPT_METRIC_NAMES[metric],
        type: 'bar',
        data: [...values],
        barMaxWidth: 22,
        itemStyle: { color: tokens.colors.primary, borderRadius: [0, 4, 4, 0] },
      },
    ],
  };
}

type LineType = 'solid' | 'dashed' | 'dotted';

/** 趋势图各序列的线型与颜色（按调用端类型固定顺序取用：网页端为主蓝实线，其余为蓝系虚线） */
const TREND_SERIES_STYLES: readonly { color: string; type: LineType }[] = [
  { color: tokens.colors.primary, type: 'solid' },
  { color: tokens.colors.primaryAlt, type: 'dashed' },
  { color: tokens.colors.navDeep, type: 'dashed' },
  { color: tokens.colors.textMuted, type: 'dotted' },
];

/**
 * 「Token 趋势」按日折线：每个有数据的调用端类型一条序列；
 * 无数据的类型不产生序列（桌面端待二期数据接入后自然出现）。
 */
export function buildTrendOption(trend: DailyTokenTrend): EChartsOption {
  return {
    grid: { left: 8, right: 16, top: 48, bottom: 8, containLabel: true },
    legend: {
      top: 0,
      left: 0,
      icon: 'roundRect',
      itemWidth: 16,
      itemHeight: 4,
      textStyle: { color: tokens.colors.textMain, fontSize: CHART_FONT_SIZE },
      // 序列被点击隐藏时的图例颜色（图表库默认的浅灰不在色板内）
      inactiveColor: tokens.colors.border,
    },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: trend.dates.map(monthDay),
      axisTick: { show: false },
      axisLine: { lineStyle: { color: tokens.colors.border } },
      axisLabel: { color: tokens.colors.textMuted, fontSize: CHART_FONT_SIZE, hideOverlap: true },
    },
    yAxis: {
      type: 'value',
      axisLabel: VALUE_AXIS_LABEL,
      splitLine: { lineStyle: { color: tokens.colors.border } },
    },
    tooltip: {
      trigger: 'axis',
      axisPointer: { ...AXIS_POINTER, axis: 'x' },
      ...TOOLTIP_STYLE,
      valueFormatter: (value) => formatNumber(Number(value)),
    },
    series: trend.series.map((item, index): SeriesOption => {
      const fallback = TREND_SERIES_STYLES[TREND_SERIES_STYLES.length - 1];
      const style = TREND_SERIES_STYLES[index] ?? fallback;
      return {
        name: clientTypeLabel(item.clientType),
        type: 'line',
        data: [...item.values],
        showSymbol: trend.dates.length <= 31,
        symbolSize: 6,
        lineStyle: { width: 2, type: style.type },
        itemStyle: { color: style.color },
      };
    }),
  };
}
