/**
 * src/lib/csv.ts —— CSV 导出（纯前端 Blob，无后端写接口）
 *
 * 红线 6：看板只读，不自建写接口；导出仅把已拉取的只读数据在浏览器本地转存。
 * 「所见即所得」：调用方传入的行集就是用户当前筛选范围内的数据，本模块不做任何
 * 回退或补全 —— 筛选结果为空时只输出列名行（空表），绝不回退为导出全量。
 * BOM 头保证 Excel 打开中文不乱码；含逗号/引号/换行的单元格按 RFC 4180 转义。
 */

/** 一行导出数据（每个元素对应一列的展示文本，列名由调用方以中文传入） */
export type CsvRow = readonly string[];

function escapeCsvCell(text: string): string {
  if (text.includes('"') || text.includes(',') || text.includes('\n') || text.includes('\r')) {
    // ES2020 兼容写法（replaceAll 需 ES2021 lib，本工程 lib 锁 ES2020）
    return `"${text.replace(/"/g, '""')}"`;
  }
  return text;
}

/** 行集 → CSV 文本（首行为列名；行集为空时仅有列名行） */
export function toCsv(headers: readonly string[], rows: readonly CsvRow[]): string {
  const lines: string[] = [headers.map((header) => escapeCsvCell(header)).join(',')];
  for (const row of rows) {
    lines.push(row.map((cell) => escapeCsvCell(cell)).join(','));
  }
  return lines.join('\r\n');
}

/** 触发浏览器下载 CSV（带 BOM） */
export function downloadCsv(filename: string, headers: readonly string[], rows: readonly CsvRow[]): void {
  const blob = new Blob([`\uFEFF${toCsv(headers, rows)}`], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}
