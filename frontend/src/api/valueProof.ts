// F-T04 价值看板 API 封装：路径与 backend value_proof/api.py 一致，不自造路径。
// as_of 必填、无默认值；tenant_id 经 X-Tenant-Id 头由网关注入。
// 后端失败时抛真实错误，前端不回退假数据；业务终态码按原样返回，由页面决定如何标注。

export interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

export interface ActualBasisResult {
  value: number;
  verdict: string;
  n_points: number;
  coverage_rate: number | null;
  error_interval: [number, number] | null;
  rule_version: string | null;
  pollution_rate: number | null;
  pollution_codes: string[];
  note: string;
}

export interface ActualBasisTriple {
  strict: ActualBasisResult;
  restored: ActualBasisResult;
  full: ActualBasisResult;
  disclaimer: string;
}

export interface ValueMetric {
  metric_type: string;
  unit: string;
  before_value: number | null;
  after_value: number | null;
  delta_value: number | null;
  change_pct: number | null;
  verdict: string;
  reason: string;
  actual_basis: ActualBasisTriple | null;
}

export interface ValueMetricsData {
  as_of: string;
  scope: string;
  simulation_flag: boolean;
  evidence_grade: string;
  verdict: string;
  metrics: ValueMetric[];
  sku_count: number;
  observed_days: number;
  disclaimer: string;
}

export const VALUE_METRICS_PATH = '/v1/value/metrics';

function headers(tenantId: string): Record<string, string> {
  return { 'Content-Type': 'application/json', 'X-Tenant-Id': tenantId };
}

/** 真实错误码与文案原样抛出，绝不把失败伪装成一组数字。 */
export async function fetchValueMetrics(
  asOf: string,
  tenantId: string,
  scope = 'LOC-274',
): Promise<Envelope<ValueMetricsData>> {
  const params = new URLSearchParams({ as_of: asOf, scope });
  const response = await fetch(`${VALUE_METRICS_PATH}?${params.toString()}`, {
    method: 'GET',
    headers: headers(tenantId),
  });
  const envelope = (await response.json().catch(() => null)) as Envelope<ValueMetricsData> | null;
  if (!response.ok) {
    const detail = envelope?.message || envelope?.code || `HTTP ${response.status}`;
    throw new Error(`${envelope?.code || '请求失败'}：${detail}`);
  }
  if (!envelope || !envelope.data || !Array.isArray(envelope.data.metrics)) {
    throw new Error('响应格式不符合约定：缺少三组指标');
  }
  return envelope;
}
