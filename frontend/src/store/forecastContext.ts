// 当前运行上下文：run_id / as_of / sku 一律存 URL query string。
// 刷新、分享、浏览器回退天然可复现；不引入新状态库，只用 react-router 自带的钩子。
import { useCallback } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';

/** null / undefined / 空串都表示从 URL 中移除该键（避免空参数污染深链）。 */
export type ContextOverrides = Record<string, string | null | undefined>;

export interface ForecastContextValue {
  /** 任务运行 ID（POST /runs 返回），详情与解释接口只认它。 */
  runId: string;
  /** 知识时间；只从 URL 读取，绝不自动预填（承重墙：as_of 无默认值）。 */
  asOf: string;
  /** 当前商品编码，统一使用 sku 键。 */
  sku: string;
  /** 构造带上下文的目标路径，不触发跳转。 */
  pathWithContext: (path: string, overrides?: ContextOverrides) => string;
  /** 跳转并带上当前上下文；overrides 可覆盖或移除指定键。 */
  navigateWithContext: (path: string, overrides?: ContextOverrides) => void;
  /** 用 replace 把当前页 URL 的上下文同步为最新值（如刚生成的 run_id）。 */
  syncContext: (overrides?: ContextOverrides) => void;
}

export function useForecastContext(): ForecastContextValue {
  const location = useLocation();
  const navigate = useNavigate();
  const { search, pathname } = location;

  const params = new URLSearchParams(search);
  const runId = params.get('run_id') ?? '';
  const asOf = params.get('as_of') ?? '';
  const sku = params.get('sku') ?? '';

  const pathWithContext = useCallback(
    (path: string, overrides: ContextOverrides = {}) => {
      const next = new URLSearchParams(search);
      Object.entries(overrides).forEach(([key, value]) => {
        if (value === null || value === undefined || value === '') {
          next.delete(key);
        } else {
          next.set(key, value);
        }
      });
      const query = next.toString();
      return query ? `${path}?${query}` : path;
    },
    [search],
  );

  const navigateWithContext = useCallback(
    (path: string, overrides: ContextOverrides = {}) => {
      navigate(pathWithContext(path, overrides));
    },
    [navigate, pathWithContext],
  );

  const syncContext = useCallback(
    (overrides: ContextOverrides = {}) => {
      navigate(pathWithContext(pathname, overrides), { replace: true });
    },
    [navigate, pathWithContext, pathname],
  );

  return { runId, asOf, sku, pathWithContext, navigateWithContext, syncContext };
}
