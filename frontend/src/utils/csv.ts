/** 统一 CSV 导出：UTF-8 BOM，防止中文在 Excel 中乱码，并阻断含前导空白/Tab/CR 的公式注入（#194）。 */
export type CsvCell = string | number | null | undefined;

function safeCell(value: CsvCell): string {
  const raw = String(value ?? '');
  const isPureNumber = typeof value === 'number' || /^\s*-?\d+(\.\d+)?\s*$/.test(raw);
  const needsEscape = typeof value === 'string' && !isPureNumber && /^[\s]*[=+\-@\t\r]/.test(raw);
  const text = needsEscape ? `'${raw}` : raw;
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
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}
