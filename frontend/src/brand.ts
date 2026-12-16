// 品牌集中配置：只改这里（或同名 VITE_* 环境变量）即可整体换名
export const BRAND = {
  name: import.meta.env.VITE_BRAND_NAME || '产销一体智能平台',
  shortName: import.meta.env.VITE_BRAND_SHORT_NAME || '产销一体',
  tagline: import.meta.env.VITE_BRAND_TAGLINE || '需求预测 · 库存齐套 · 智能排产',
  logoChar: import.meta.env.VITE_BRAND_LOGO_CHAR || '产',
  workspaceFallback: import.meta.env.VITE_BRAND_WORKSPACE || '产销一体工作台',
} as const;
