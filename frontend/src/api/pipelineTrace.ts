// S-PIPE-T08 状态卡前端 API：路径与 backend trace/api.py 接口 14/15 一致，不自造路径。
// as_of 由调用方显式传入（必填、无默认值）；tenant_id 经 X-Tenant-Id 头由网关注入。
// 纪律：只做主动查询，不做轮询、不自动推送、不弹窗。

export interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

export interface SourceLabelItem {
  from_tier: string;
  to_tier: string;
  reason: string;
  as_of: string;
  evidence_ref: string;
}

export interface TraceEvent {
  event_id: string;
  tenant_id: string;
  source_ref: string;
  from_stage: string | null;
  to_stage: string;
  from_verdict: string | null;
  to_verdict: string;
  from_admission_state: string | null;
  to_admission_state: string;
  stop_reason_code: string | null;
  event_ref: string;
  source_label: SourceLabelItem[];
  subgroup_scope: string | null;
  evidence_ref: string | null;
  as_of: string;
  known_at: string;
  occurred_at: string;
}

export interface TraceCardData {
  tenant_id: string;
  source_ref: string;
  probe_report_ref: string | null;
  stage: string;
  verdict: string;
  admission_state: string;
  source_label: SourceLabelItem[];
  subgroup_scope: string | null;
  stop_reason_code: string | null;
  stop_reason_human: string | null;
  next_action: string | null;
  evidence_ref: string | null;
  as_of: string;
  known_at: string;
  business_known_at: string | null;
  business_known_approval_ref: string | null;
  occurred_at: string;
  upgrade_conditions: Record<string, boolean>;
  missing_upgrade_conditions: string[];
  answer: string;
  delivery_mode: string;
  events?: TraceEvent[];
  push_policy?: string;
}

export interface TraceListData {
  tenant_id: string;
  as_of: string;
  cards: TraceCardData[];
  delivery_mode: string;
}

export interface TraceFilters {
  stage?: string;
  verdict?: string;
  stop_reason_code?: string;
}

export const TRACE_PATH = '/v1/pipeline/trace';

const FIVE_DESTINATION_CODES = [
  'PIPE_NO_TIMESTAMP',
  'PIPE_CALIBER_PENDING',
  'PIPE_MANUAL_MODELING_REQUIRED',
  'PIPE_EVIDENCE_INSUFFICIENT',
  'PIPE_HISTORY_INSUFFICIENT',
] as const;

export const DESTINATION_CODES: readonly string[] = FIVE_DESTINATION_CODES;

function headers(tenantId: string): Record<string, string> {
  return { 'Content-Type': 'application/json', 'X-Tenant-Id': tenantId };
}

async function parse<T>(response: Response): Promise<Envelope<T>> {
  return (await response.json()) as Envelope<T>;
}

/** 接口 14：客户主动查一张表的状态卡与跃迁事件链。 */
export async function getTraceCard(
  sourceRef: string,
  tenantId: string,
  asOf: string,
): Promise<Envelope<TraceCardData>> {
  const query = new URLSearchParams({ as_of: asOf });
  const response = await fetch(
    `${TRACE_PATH}/${encodeURIComponent(sourceRef)}?${query.toString()}`,
    { method: 'GET', headers: headers(tenantId) },
  );
  return parse<TraceCardData>(response);
}

/** 接口 15：租户状态卡清单 + 五去向筛选。 */
export async function listTraceCards(
  tenantId: string,
  asOf: string,
  filters: TraceFilters = {},
): Promise<Envelope<TraceListData>> {
  const params: Record<string, string> = { as_of: asOf };
  for (const [key, value] of Object.entries(filters)) {
    if (value !== undefined && value !== '') params[key] = value;
  }
  const query = new URLSearchParams(params);
  const response = await fetch(`${TRACE_PATH}?${query.toString()}`, {
    method: 'GET',
    headers: headers(tenantId),
  });
  return parse<TraceListData>(response);
}
