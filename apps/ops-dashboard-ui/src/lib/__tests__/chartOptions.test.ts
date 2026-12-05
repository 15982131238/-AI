import { describe, expect, it } from 'vitest';
import { CHART_FONT_SIZE, buildDeptBarOption, buildTrendOption } from '../chartOptions';
import { CLIENT_TYPE, COL } from '../types';
import type { AuditViewRow } from '../types';
import { aggregateDailyTokens } from '../view';

/**
 * src/lib/chartOptions.ts 单测：图表内文字字号下限、序列生成规则、配色白名单。
 */

/** 色板 12 色（docs/ui-spec.md 第 1 节；与共享令牌逐字一致） */
const PALETTE = new Set([
  '#155EEF', '#0E49C6', '#EBF2FF', '#1A73E8', '#0D3B8E', '#FFFFFF',
  '#F4F7FC', '#E2E8F0', '#0F172A', '#475569', '#D93025', '#1E8E3E',
]);

function collectByKey(node: unknown, key: string, found: unknown[]): void {
  if (Array.isArray(node)) {
    node.forEach((item) => collectByKey(item, key, found));
    return;
  }
  if (typeof node === 'object' && node !== null) {
    for (const [name, value] of Object.entries(node)) {
      if (name === key) {
        found.push(value);
      }
      collectByKey(value, key, found);
    }
  }
}

function tokenRow(statDate: string, clientType: string, prompt: number, completion: number): AuditViewRow {
  return { [COL.statDate]: statDate, [COL.clientType]: clientType, [COL.callCount]: 1, [COL.promptTokens]: prompt, [COL.completionTokens]: completion };
}

describe('图表内文字字号', () => {
  it('字号常量不小于 13', () => {
    expect(CHART_FONT_SIZE).toBeGreaterThanOrEqual(13);
  });

  it('两个图表配置中的全部 fontSize 都不小于 13', () => {
    const bar = buildDeptBarOption(['合成部门甲', '合成部门乙'], [30, 12], 'calls');
    const trend = buildTrendOption(aggregateDailyTokens([tokenRow('2026-11-27', CLIENT_TYPE.web, 100, 50)]));
    for (const option of [bar, trend]) {
      const sizes: unknown[] = [];
      collectByKey(option, 'fontSize', sizes);
      expect(sizes.length).toBeGreaterThan(0);
      for (const size of sizes) {
        expect(typeof size).toBe('number');
        expect(size as number).toBeGreaterThanOrEqual(13);
      }
    }
  });
});

describe('Token 趋势序列', () => {
  it('只有网页端数据时只生成一条序列（桌面端未接入不渲染空序列）', () => {
    const trend = aggregateDailyTokens([
      tokenRow('2026-11-27', CLIENT_TYPE.web, 100, 50),
      tokenRow('2026-11-28', CLIENT_TYPE.web, 200, 50),
    ]);
    const option = buildTrendOption(trend);
    const series = option.series as { name: string; type: string; data: number[] }[];
    expect(series.length).toBe(1);
    expect(series[0].name).toBe('网页端');
    expect(series[0].type).toBe('line');
    expect(series[0].data).toEqual([150, 250]);
  });

  it('桌面端有数据后才出现桌面端序列，序列名为通俗中文', () => {
    const trend = aggregateDailyTokens([
      tokenRow('2026-11-27', CLIENT_TYPE.web, 100, 50),
      tokenRow('2026-11-27', CLIENT_TYPE.desktopWork, 30, 10),
    ]);
    const series = buildTrendOption(trend).series as { name: string }[];
    expect(series.map((item) => item.name)).toEqual(['网页端', '桌面端（工作）']);
  });

  it('序列数量不超过有数据的调用端类型数', () => {
    const trend = aggregateDailyTokens([]);
    expect((buildTrendOption(trend).series as unknown[]).length).toBe(0);
  });
});

describe('无阴影', () => {
  const sampleOptions = () => [
    buildDeptBarOption(['合成部门甲', '合成部门乙'], [30, 12], 'calls'),
    buildTrendOption(aggregateDailyTokens([tokenRow('2026-11-27', CLIENT_TYPE.web, 100, 50)])),
  ];

  it('提示框投影显式关闭：模糊半径与偏移均为 0', () => {
    for (const option of sampleOptions()) {
      const tooltip = option.tooltip as Record<string, unknown>;
      expect(tooltip.shadowBlur).toBe(0);
      expect(tooltip.shadowOffsetX).toBe(0);
      expect(tooltip.shadowOffsetY).toBe(0);
    }
  });
});

describe('配色', () => {
  it('图表配置中的全部色值都在 12 色白名单内', () => {
    const trend = aggregateDailyTokens([
      tokenRow('2026-11-27', CLIENT_TYPE.web, 100, 50),
      tokenRow('2026-11-27', CLIENT_TYPE.desktopChat, 30, 10),
      tokenRow('2026-11-27', CLIENT_TYPE.desktopWork, 30, 10),
      tokenRow('2026-11-27', CLIENT_TYPE.smartQuery, 30, 10),
    ]);
    const options = [
      buildDeptBarOption(['合成部门甲'], [30], 'tokens'),
      buildTrendOption(trend),
    ];
    for (const option of options) {
      const colors: unknown[] = [];
      collectByKey(option, 'color', colors);
      for (const color of colors) {
        expect(typeof color).toBe('string');
        expect(PALETTE.has(color as string), `色板外色值 ${String(color)}`).toBe(true);
      }
    }
  });
});
