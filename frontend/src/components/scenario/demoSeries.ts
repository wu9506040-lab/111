// 演示租户的历史序列构造：与后端 R1-T02 验收脚本同一结构，系数不写死在预测层。
// 序列相对用户所选 as_of 生成（不预填日期），历史观测的 known_at 均 <= as_of，
// 不偷看未来。页面对该序列标注「演示数据 · 模拟水印」，不当作真实证据。

import type { PromoForecastPayload } from '../../api/scenario';

export const DEMO_HORIZONS: readonly number[] = [1, 2, 4, 8];
export const ACTIVITY_INDEX = 3; // 第 4 期（horizon=8）为活动期
const DAY_MS = 86_400_000;
const COUNT = 420;

/**
 * 生成一条历史含 0.8 / 0.9 / 1.0 三档折扣的演示序列。
 * 促销与销量的关联由数值结构决定，前端不写死系数、不合成 uplift。
 */
export function buildDemoPromoPayload(asOfIso: string, discount: number): PromoForecastPayload {
  const asOfMs = Date.parse(asOfIso);
  if (!Number.isFinite(asOfMs)) {
    throw new Error('统计时点格式无效，无法构造演示序列');
  }
  if (!(discount > 0 && discount < 1)) {
    throw new Error('促销折扣必须落在 (0, 1)');
  }

  const observations = Array.from({ length: COUNT }, (_, index) => {
    const dow = index % 7;
    const value =
      100 +
      dow * 0.5 +
      (dow === 4 ? 25 : dow === 5 ? 12 : 0) +
      (index / COUNT) * 5;
    const occurredMs = asOfMs - (COUNT + 1 - index) * DAY_MS;
    const knownMs = occurredMs + 2 * DAY_MS;
    return {
      occurred_at: new Date(occurredMs).toISOString(),
      value,
      known_at: new Date(knownMs).toISOString(),
      exogenous: {
        discount: dow === 4 ? 0.8 : dow === 5 ? 0.9 : 1.0,
        is_promo: dow === 4 || dow === 5 ? 1.0 : 0.0,
      },
    };
  });

  return {
    as_of: asOfIso,
    horizons: [...DEMO_HORIZONS],
    series: [
      {
        series_id: 'R1-T02-PROMO-SKU',
        level: 'base',
        observations,
      },
    ],
    future_exogenous: DEMO_HORIZONS.map((_, index) =>
      index === ACTIVITY_INDEX
        ? { discount, is_promo: 1.0 }
        : { discount: 1.0, is_promo: 0.0 },
    ),
  };
}
