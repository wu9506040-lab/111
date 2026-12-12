/** 统一 CSV 导出：UTF-8 BOM，防止中文在 Excel 中乱码，并阻断公式注入。 */
export type CsvCell = string | number | null | undefined;

function safeCell(value: CsvCell): string {
  const raw = String(value ?? '');
  // 只对文本做公式防注入；负数等数值仍按数值导出，避免财务列变成文本。
  const text = typeof value === 'string' && /^[=+\-@]/.test(raw) ? `'${raw}` : raw;
  return `"${text.replace(/"/g, '""')}"`;
}

export function downloadCsv(rows: CsvCell[][], filename: string): void {
  const csv = '\ufeff' + rows.map((row) => row.map(safeCell).join(',')).join('\r\n');
  const blob = new Blob([csv], { type: 'text/csv;charset=utf-8' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  URL.revokeObjectURL(url);
}
