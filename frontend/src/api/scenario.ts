// F-T05 What-if 场景 API 封装：路径与 backend services/scenario/whatif/api.py 一致。
// as_of 必填、无默认值；tenant_id 经 X-Tenant-Id 头由网关注入。
// 后端失败抛真实错误；SCEN_NO_DISTRIBUTION 是 200 业务终态码，原样返回由页面标注「不可计算」。

export interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

export type ScenarioType = '促销' | '延迟' | '天气';
export type Direction = '上升' | '下降' | '持平' | '不可判定';
export type RangeBasis = '实证分布' | '不可计算';

export interface CurvePoint {
  horizon: number;
  point: number | null;
  label: string;
}

export interface ScenarioData {
  scenario_id: string;
  tenant_id: string;
  version: string;
  base_run_ref: string;
  scenario_type: ScenarioType;
  assumption_params: Record<string, number>;
  param_evidence_grade: Record<string, string>;
  render_mode: 'full' | 'ab_guidance';
  impact_direction: Direction;
  impact_range_low: number | null;
  impact_range_high: number | null;
  range_basis: RangeBasis;
  disclaimer: string;
  baseline_curve: CurvePoint[];
  scenario_curve: CurvePoint[] | null;
  simulation_flag: boolean;
  evidence_grade: string;
  note: string;
  mechanism: string;
  as_of: string;
  amount_field_count: number;
  ranking_rendered: boolean;
}

export interface ScenarioVersion {
  scenario_id: string;
  version: string;
  scenario_type: ScenarioType;
  impact_direction: Direction;
  range_basis: RangeBasis;
  render_mode: 'full' | 'ab_guidance';
  as_of: string;
  note: string;
}

export interface EvaluatePayload {
  as_of: string;
  scenario_type: ScenarioType;
  sku?: string;
  version?: string;
  params?: Record<string, number>;
  param_grades?: Record<string, string>;
  param_refs?: Record<string, string>;
  distribution?: number[];
  direction_hint?: Direction | '';
}

const EVALUATE_PATH = '/v1/whatif/evaluate';
const SCENARIOS_PATH = '/v1/whatif/scenarios';

function headers(tenantId: string): Record<string, string> {
  return { 'Content-Type': 'application/json', 'X-Tenant-Id': tenantId };
}

function readEnvelope<T>(envelope: Envelope<T> | null, check: (data: T) => boolean): Envelope<T> {
  if (!envelope || !envelope.data || !check(envelope.data)) {
    throw new Error('响应格式不符合约定：缺少场景数据');
  }
  return envelope;
}

/** 真错误原样抛出；业务终态码按原样返回。 */
export async function evaluateWhatif(
  payload: EvaluatePayload,
  tenantId: string,
): Promise<Envelope<ScenarioData>> {
  const response = await fetch(EVALUATE_PATH, {
    method: 'POST',
    headers: headers(tenantId),
    body: JSON.stringify(payload),
  });
  const envelope = (await response.json().catch(() => null)) as Envelope<ScenarioData> | null;
  if (!response.ok) {
    const detail = envelope?.message || envelope?.code || `HTTP ${response.status}`;
    throw new Error(`${envelope?.code || '请求失败'}：${detail}`);
  }
  return readEnvelope(envelope, (data) => Array.isArray(data.baseline_curve));
}

export async function listWhatifScenarios(
  asOf: string,
  tenantId: string,
  sku = 'ALL-PRODUCTS',
): Promise<Envelope<{ versions: ScenarioVersion[]; total: number; as_of: string; sku: string }>> {
  const params = new URLSearchParams({ as_of: asOf, sku });
  const response = await fetch(`${SCENARIOS_PATH}?${params.toString()}`, {
    method: 'GET',
    headers: headers(tenantId),
  });
  const envelope = (await response.json().catch(() => null)) as Envelope<{
    versions: ScenarioVersion[];
    total: number;
    as_of: string;
    sku: string;
  }> | null;
  if (!response.ok) {
    const detail = envelope?.message || envelope?.code || `HTTP ${response.status}`;
    throw new Error(`${envelope?.code || '请求失败'}：${detail}`);
  }
  return readEnvelope(envelope, (data) => Array.isArray(data.versions));
}

export async function getWhatifScenario(
  scenarioId: string,
  asOf: string,
  tenantId: string,
): Promise<Envelope<ScenarioData>> {
  const params = new URLSearchParams({ as_of: asOf });
  const response = await fetch(
    `${SCENARIOS_PATH}/${encodeURIComponent(scenarioId)}?${params.toString()}`,
    { method: 'GET', headers: headers(tenantId) },
  );
  const envelope = (await response.json().catch(() => null)) as Envelope<ScenarioData> | null;
  if (!response.ok) {
    const detail = envelope?.message || envelope?.code || `HTTP ${response.status}`;
    throw new Error(`${envelope?.code || '请求失败'}：${detail}`);
  }
  return readEnvelope(envelope, (data) => Array.isArray(data.baseline_curve));
}
