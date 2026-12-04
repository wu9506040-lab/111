// F-T02 补货建议 API 封装：路径与 backend replenishment/api.py 一致，不自造路径。
// as_of 由调用方显式传入（必填、无默认值）；tenant_id 经 X-Tenant-Id 头由网关注入。
// 只取建议 / 只记确认状态，不提供任何自动写回（下单 / 排产 / 定价）入口。

export interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

export type EvidenceGrade = '实证' | '品类默认' | '人工假设';

/** 单条建议：数字全部来自后端，字段缺失时后端给 null，前端不补假数。 */
export interface AdviceItem {
  advice_id: string | null;
  sku_id: string;
  location_id: string;
  verdict: string;
  suggested_qty_low: number | null;
  suggested_qty_high: number | null;
  service_level: number | null;
  on_hand_qty: number | null;
  unit: string | null;
  evidence_grade: string | null;
  simulation_flag: boolean | null;
  state: string | null;
  missing_fields?: string[] | null;
  reason?: string | null;
}

export interface BatchAdviceData {
  as_of: string;
  location_id: string;
  total: number;
  items: AdviceItem[];
}

export interface BatchAdvicePayload {
  as_of: string;
  location_id?: string;
}

export type ConfirmDecision = '确认' | '暂不确认';

export interface ConfirmPayload {
  advice_id: string;
  decision: ConfirmDecision;
  reason_code: string;
  confirmation_ref: string;
  as_of: string;
}

export interface ConfirmResult {
  advice_id: string;
  sku_id: string;
  state: string;
  confirmation_ref: string | null;
  reason_code: string;
  simulation_flag: boolean;
  as_of: string;
}

export const BATCH_ADVICE_PATH = '/v1/replenishment/advices/batch';
export const CONFIRM_PATH = '/v1/replenishment/advice/confirm';

function headers(tenantId: string): Record<string, string> {
  return { 'Content-Type': 'application/json', 'X-Tenant-Id': tenantId };
}

/** 后端失败时抛出携带真实错误码 / 文案的异常，绝不回退成假数据。 */
async function post<T>(path: string, payload: object, tenantId: string): Promise<Envelope<T>> {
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
  if (!envelope || envelope.code !== 'OK') {
    throw new Error(`${envelope?.code || '请求失败'}：${envelope?.message || '响应格式不符合约定'}`);
  }
  return envelope;
}

/** 一次取回全部 SKU 的建议；列表来自服务端数据源，不在前端硬编码 SKU。 */
export function fetchBatchAdvice(
  payload: BatchAdvicePayload,
  tenantId: string,
): Promise<Envelope<BatchAdviceData>> {
  return post<BatchAdviceData>(BATCH_ADVICE_PATH, payload, tenantId);
}

/** 人工确认：只追加状态行，不触发排产 / 下单 / 定价。 */
export function confirmAdvice(
  payload: ConfirmPayload,
  tenantId: string,
): Promise<Envelope<ConfirmResult>> {
  return post<ConfirmResult>(CONFIRM_PATH, payload, tenantId);
}
