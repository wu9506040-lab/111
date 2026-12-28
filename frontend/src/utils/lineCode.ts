/** 产线编码自然排序（L1 < L2 < L10，兼容多工厂前缀如 DG-L2 < FS-L1）（#192）。 */
export function compareLineCode(a: unknown, b: unknown): number {
  const sa = String(a || '').trim().toUpperCase();
  const sb = String(b || '').trim().toUpperCase();
  const ma = sa.match(/^([A-Z_-]*?)(\d+)(.*)$/);
  const mb = sb.match(/^([A-Z_-]*?)(\d+)(.*)$/);
  if (ma && mb) {
    if (ma[1] !== mb[1]) return ma[1].localeCompare(mb[1]);
    const na = Number(ma[2]);
    const nb = Number(mb[2]);
    if (na !== nb) return na - nb;
    return ma[3].localeCompare(mb[3]);
  }
  return sa.localeCompare(sb);
}
