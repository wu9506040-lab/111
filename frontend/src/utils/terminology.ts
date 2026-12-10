/**
 * 全站统一商业化白话净化工具：
 * 消除前端界面中残留的产线编号前缀（L1~L9）、算法黑话与内部规则编号，
 * 让所有页面保持与「经营总览 / 智能排产」一致的商业产品体验。
 */

export function stripLinePrefix(name: string | null | undefined, fallback = ''): string {
  const raw = (name || fallback || '').trim();
  if (!raw) return '';
  return raw.replace(/^L\d+\s*/i, '').trim() || raw;
}

export function cleanAdvicePrefix(text: string | null | undefined): string {
  return (text || '').replace(/^(?:AI\s*建议[：:]\s*)+/i, '').trim();
}

export function humanizeRuleText(text: string | null | undefined): string {
  let out = (text || '').trim();
  if (!out) return '';
  out = out
    .replace(/\bWAPE\b/gi, '预测误差率')
    .replace(/\bFVA\b/gi, '提准贡献')
    .replace(/P10\s*[~～-]\s*P90/gi, '备货安全区间')
    .replace(/\bP90\b/gi, '高备货上限')
    .replace(/\bP50\b/gi, '主预测值')
    .replace(/\bP10\b/gi, '低备货下限')
    .replace(/\bGlobal-LGBM\b/gi, '全局预测模型')
    .replace(/\bCIP\s*清洗/gi, '深层清洗')
    .replace(/\bCIP\b/gi, '深层清洗')
    .replace(/\bPOS\b/gi, '销售单据')
    .replace(/\b3σ\b/gi, '异常尖峰阈值');
  return out;
}
