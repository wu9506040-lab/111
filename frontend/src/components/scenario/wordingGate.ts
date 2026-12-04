// 措辞门禁（前端）：与 backend/app/services/business_shared/annotation.py 同一组规则。
// 拦截 P10 / P50 / P90（忽略大小写、容忍空格）与 置信 / 把握 / 概率。
// 展示前自检：命中即不渲染 uplift 文案，绝不绕过门禁。

export const BANNED_PATTERNS: readonly string[] = ['P10', 'P50', 'P90', '置信', '把握', '概率'];

/** 返回命中的违禁措辞（去重、保序）；空数组即通过。 */
export function findBannedWording(text: string): string[] {
  const hits: string[] = [];
  const regex = /P\s*10|P\s*50|P\s*90|置信|把握|概率/gi;
  let match: RegExpExecArray | null;
  while ((match = regex.exec(text)) !== null) {
    const token = match[0].replace(/\s+/g, '');
    const normalized = /^[pP]/.test(token) ? token.toUpperCase() : token;
    if (!hits.includes(normalized)) hits.push(normalized);
  }
  return hits;
}

export function isAllowedWording(text: string): boolean {
  return findBannedWording(text).length === 0;
}

/** 命中即抛错，禁止进入对外展示。 */
export function assertAllowedWording(text: string, field = 'text'): void {
  const hits = findBannedWording(text);
  if (hits.length > 0) {
    throw new Error(`${field} 命中统计区间/概率措辞：${hits.join('、')}`);
  }
}
