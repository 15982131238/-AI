/*
 * src/lib/format.ts —— 纯展示格式化函数（无副作用，供组件与单测共用）。
 */

/** 最近登录时间：MM-DD HH:mm；空值显示「从未登录」；无法解析显示「—」。 */
export function formatShortDateTime(value: string | null): string {
  if (value === null || value.trim().length === 0) {
    return '从未登录';
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return '—';
  }
  const pad = (input: number): string => String(input).padStart(2, '0');
  return `${pad(parsed.getMonth() + 1)}-${pad(parsed.getDate())} ${pad(parsed.getHours())}:${pad(parsed.getMinutes())}`;
}

/** 总页数（向上取整；无数据时至少 1 页）。 */
export function totalPages(total: number, pageSize: number): number {
  if (total <= 0 || pageSize <= 0) {
    return 1;
  }
  return Math.ceil(total / pageSize);
}

/** 导入预检结论中文文案。 */
export function verdictLabel(verdict: string): string {
  return verdict === 'passed' ? '通过' : '未通过';
}

/** 状态行操作按钮文案：启用中的成员显示「停用」，反之显示「启用」。 */
export function statusActionLabel(status: string): string {
  return status === 'active' ? '停用' : '启用';
}
