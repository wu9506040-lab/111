/**
 * v12.7 统一动态计量单位格式化工具
 * 所有业务页与弹窗禁止硬编码“箱/万箱/箱/h”，统一通过 useUnitConfig() 消费行业包单位。
 */

export interface UnitConfig {
  baseUom: string;
  rateUom: string;
  currencySymbol: string;
  currencyUnit: string;
}

export function formatQty(val: number | null | undefined, uom: Pick<UnitConfig, 'baseUom'>, digits = 0): string {
  const n = Number(val ?? 0);
  if (!Number.isFinite(n)) return `0 ${uom.baseUom}`;
  return `${n.toLocaleString('zh-CN', { maximumFractionDigits: digits })} ${uom.baseUom}`;
}

export function formatRate(val: number | null | undefined, uom: Pick<UnitConfig, 'rateUom'>, digits = 1): string {
  const n = Number(val ?? 0);
  if (!Number.isFinite(n)) return `0 ${uom.rateUom}`;
  return `${n.toLocaleString('zh-CN', { maximumFractionDigits: digits })} ${uom.rateUom}`;
}

export function formatScaleQty(val: number | null | undefined, uom: Pick<UnitConfig, 'baseUom'>): string {
  const n = Number(val ?? 0);
  if (!Number.isFinite(n)) return `0 ${uom.baseUom}`;
  if (Math.abs(n) >= 10000) {
    return `${(n / 10000).toFixed(2)} 万${uom.baseUom}`;
  }
  return `${n.toLocaleString('zh-CN', { maximumFractionDigits: 0 })} ${uom.baseUom}`;
}

export function formatMoney(val: number | null | undefined, uom: Pick<UnitConfig, 'currencySymbol' | 'currencyUnit'>): string {
  const n = Number(val ?? 0);
  if (!Number.isFinite(n)) return `${uom.currencySymbol}0`;
  if (Math.abs(n) >= 10000) {
    return `${uom.currencySymbol}${(n / 10000).toFixed(2)} ${uom.currencyUnit}`;
  }
  return `${uom.currencySymbol}${n.toLocaleString('zh-CN', { maximumFractionDigits: 0 })}`;
}
