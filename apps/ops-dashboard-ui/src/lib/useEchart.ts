/**
 * src/lib/useEchart.ts —— 图表实例生命周期（React Hook）
 *
 * 职责：容器挂载后初始化图表、配置变化时整体刷新、容器尺寸变化时自适应重绘、卸载时销毁。
 * enabled 为 false 时不初始化（无数据时组件不渲染图表容器，直接显示「暂无数据」）。
 * 统一栈（宪法红线 4）：apps/* 图表一律使用 ECharts。
 */

import { useEffect, useRef } from 'react';
import * as echarts from 'echarts';
import type { EChartsOption } from 'echarts';

export function useEchart(option: EChartsOption, enabled: boolean) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const chartRef = useRef<echarts.ECharts | null>(null);
  const latestOptionRef = useRef<EChartsOption>(option);

  // 每次渲染后同步最新配置（声明在初始化 effect 之前，保证初始化时能取到最新配置）
  useEffect(() => {
    latestOptionRef.current = option;
  });

  // 初始化 / 销毁：仅在 enabled 变化时执行
  useEffect(() => {
    const container = containerRef.current;
    if (!enabled || container === null) {
      return undefined;
    }
    const chart = echarts.init(container);
    chartRef.current = chart;
    chart.setOption(latestOptionRef.current, true);
    const observer = new ResizeObserver(() => {
      chart.resize();
    });
    observer.observe(container);
    return () => {
      observer.disconnect();
      chart.dispose();
      chartRef.current = null;
    };
  }, [enabled]);

  // 配置变化：整体刷新（不合并旧配置，避免序列残留）
  useEffect(() => {
    chartRef.current?.setOption(option, true);
  }, [option]);

  return containerRef;
}
