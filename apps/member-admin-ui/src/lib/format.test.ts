import { describe, expect, it } from 'vitest';
import { formatShortDateTime, statusActionLabel, totalPages, verdictLabel } from './format';

describe('formatShortDateTime', () => {
  it('按 月-日 时:分 显示最近登录时间', () => {
    expect(formatShortDateTime('2026-11-27T09:12:00')).toBe('11-27 09:12');
  });

  it('空值显示「从未登录」', () => {
    expect(formatShortDateTime(null)).toBe('从未登录');
    expect(formatShortDateTime('   ')).toBe('从未登录');
  });

  it('无法解析的值显示占位符', () => {
    expect(formatShortDateTime('not-a-date')).toBe('—');
  });
});

describe('totalPages', () => {
  it('按页容量向上取整', () => {
    expect(totalPages(128, 20)).toBe(7);
    expect(totalPages(1, 20)).toBe(1);
    expect(totalPages(40, 20)).toBe(2);
    expect(totalPages(41, 20)).toBe(3);
  });

  it('无数据或非法页容量时至少 1 页', () => {
    expect(totalPages(0, 20)).toBe(1);
    expect(totalPages(128, 0)).toBe(1);
    expect(totalPages(-5, 20)).toBe(1);
  });
});

describe('中文文案映射', () => {
  it('导入预检结论映射为「通过 / 未通过」', () => {
    expect(verdictLabel('passed')).toBe('通过');
    expect(verdictLabel('failed')).toBe('未通过');
    expect(verdictLabel('')).toBe('未通过');
  });

  it('启用状态行显示「停用」按钮，停用状态行显示「启用」按钮', () => {
    expect(statusActionLabel('active')).toBe('停用');
    expect(statusActionLabel('disabled')).toBe('启用');
    expect(statusActionLabel('')).toBe('启用');
  });
});
