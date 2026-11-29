/**
 * src/lib/csv.ts —— 审计事件 CSV 导出（纯前端 Blob，无后端写接口）
 *
 * 红线 6：看板只读，不自建写接口；导出仅把已拉取的只读视图结果本地转存。
 * BOM 头保证 Excel 打开中文不乱码；含逗号/引号/换行的单元格按 RFC 4180 转义。
 */

import type { AuditViewRow } from './types';

function escapeCsvCell(text: string): string {
  if (text.includes('"') || text.includes(',') || text.includes('\n') || text.includes('\r')) {
    // ES2020 兼容写法（replaceAll 需 ES2021 lib，本工程 lib 锁 ES2020）
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

/** 行集 → CSV 文本（首行列名） */
export function toCsv(columns: readonly string[], rows: readonly AuditViewRow[]): string {
  const lines: string[] = [columns.map((c) => escapeCsvCell(c)).join(',')];
  for (const row of rows) {
    const cells = columns.map((c) => escapeCsvCell(cellText(row[c])));
    lines.push(cells.join(','));
  }
  return lines.join('\r\n');
}

function cellText(cell: AuditViewRow[string] | undefined): string {
  if (cell === undefined || cell === null) {
    return '';
  }
  return String(cell);
}

/** 触发浏览器下载 CSV（带 BOM） */
export function downloadCsv(filename: string, columns: readonly string[], rows: readonly AuditViewRow[]): void {
  const blob = new Blob([`\uFEFF${toCsv(columns, rows)}`], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
