// F-T03 滚动需求感知 API 封装：路径与 backend demand_sensing/api.py 一致，不自造路径。
// as_of 由调用方显式传入（必填、无默认值）；tenant_id 经 X-Tenant-Id 头由网关注入。
// 证据不足是业务终态（code=EVIDENCE_INSUFFICIENT）：原样返回 envelope，前端如实显示
// 「今日无新观测」，不回退成假曲线、不抛错伪装成网络失败。

export interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

export interface SensePoint {
  horizon: number;
  point: number | null;
}

export interface SenseAdjustment {
  horizon: number;
  before: number | null;
  after: number | null;
  delta: number | null;
}

export interface DemandSenseData {
  sense_run_id: string | null;
  forecast_run_ref: string;
  origin_date: string;
  as_of: string;
  signal_source: string;
  before_curve: SensePoint[];
  after_curve: SensePoint[] | null;
  adjustments: SenseAdjustment[];
  adjustment_magnitude: number | null;
  used_observation_count: number;
  filtered_future_count: number;
  impact_direction: string;
  distribution_ref: string | null;
  protocol_ref: string;
  evidence_grade: string;
  simulation_flag: boolean;
  state: string;
  verdict: string;
  reason: string;
  last_updated_at: string | null;
}

export interface SenseSignalInput {
  occurred_at: string;
  value: number;
  known_at: string;
}

export interface AdjustPayload {
  forecast_run_ref: string;
  origin_date: string;
  as_of: string;
  sku_id: string;
  signal_source: 'POS' | '早期销售' | '模拟信号';
  before_curve: SensePoint[];
  signals: SenseSignalInput[];
  protocol_ref?: string;
  location_id?: string;
}

export interface SenseStatus {
  has_run: boolean;
  sense_run_id?: string;
  state: string;
  verdict?: string;
  last_updated_at: string | null;
  origin_date: string | null;
  used_observation_count: number;
  reason: string;
}

export const ADJUST_PATH = '/v1/demand-sensing/adjust';
export const STATUS_PATH = '/v1/demand-sensing/status';

// 演示租户：与 F-T01/F-T02 一致；真实接入后由网关注入，前端不自行决定租户。
const DEMO_TENANT_ID = '22222222-2222-2222-2222-222222222222';

function headers(tenantId: string): Record<string, string> {
  return { 'Content-Type': 'application/json', 'X-Tenant-Id': tenantId };
}

async function post<T>(
  path: string,
  payload: object,
  tenantId: string,
): Promise<Envelope<T>> {
  const response = await fetch(path, {
    method: 'POST',
    headers: headers(tenantId),
    body: JSON.stringify(payload),
  });
  const envelope = (await response.json().catch(() => null)) as Envelope<T> | null;
  if (!response.ok) {
    const detail = envelope?.message || envelope?.code || `HTTP ${response.status}`;
    throw new Error(`${envelope?.code || '请求失败'}：${detail}`);
  }
  if (!envelope || typeof envelope.code !== 'string') {
    throw new Error('需求感知响应格式不符合约定');
  }
  return envelope;
}

/** 用早期销售观测修正基批次曲线；无新观测时返回 code=EVIDENCE_INSUFFICIENT。 */
export function adjustDemandSensing(
  payload: AdjustPayload,
  tenantId: string = DEMO_TENANT_ID,
): Promise<Envelope<DemandSenseData>> {
  return post<DemandSenseData>(ADJUST_PATH, payload, tenantId);
}

/** 查询「每日更新」状态：最近修正时间与依据的新观测数。 */
export async function fetchSenseStatus(
  asOf: string,
  forecastRunRef?: string,
  tenantId: string = DEMO_TENANT_ID,
): Promise<SenseStatus> {
  const query = new URLSearchParams({ as_of: asOf });
  if (forecastRunRef) query.set('forecast_run_ref', forecastRunRef);
  const response = await fetch(`${STATUS_PATH}?${query.toString()}`, {
    headers: headers(tenantId),
  });
  const envelope = (await response.json().catch(() => null)) as Envelope<SenseStatus> | null;
  if (!response.ok || !envelope || envelope.code !== 'OK') {
    throw new Error(`${envelope?.code || '请求失败'}：${envelope?.message || `HTTP ${response.status}`}`);
  }
  return envelope.data;
}
