// S-PIPE-T02 探查 / 口径确认前端 API：路径与 backend probe/api.py、caliber/api.py 一致。
// 不自造路径；as_of 由调用方显式传入（必填、无默认值）。

export interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

export interface PrefillSuggestion {
  quantity_or_amount: string | null;
  terminal_or_distributor: string | null;
  actual_or_estimated: string | null;
  time_granularity: string;
  note: string;
}

export interface ProbeReport {
  report_id: string;
  tenant_id: string;
  source_ref: string;
  field_type: string;
  time_granularity: string;
  timestamp_column: string | null;
  known_at_derivable: boolean;
  known_at_basis: string;
  coverage: number | null;
  null_rate: number | null;
  unit_inferred: string | null;
  row_count: number;
  probe_verdict: string;
  as_of: string;
  known_at: string;
  occurred_at: string;
  business_known_at: string | null;
  business_known_approval_ref: string | null;
  prefill_suggestion: PrefillSuggestion;
}

export interface ThreeAnswers {
  quantity_or_amount: string;
  terminal_or_distributor: string;
  actual_or_estimated: string;
}

export interface CaliberConfirmation {
  confirmation_id: string;
  tenant_id: string;
  report_ref: string;
  factor_set_group: string;
  three_answers: ThreeAnswers;
  known_at_strategy: string;
  business_known_approval_ref: string | null;
  coverage_sample_n: number;
  confirmation_ref: string;
  outlier_handling: Record<string, unknown>;
  status: string;
  as_of: string;
  known_at: string;
  occurred_at: string;
  business_known_at: string | null;
  differences: Array<Record<string, string>>;
  group_confirm_count: number;
  outlier_count: number;
  feature_id: string | null;
}

export interface ProbeRequestPayload {
  source_ref: string;
  rows: Array<Record<string, unknown>>;
  row_count?: number;
  declared_time_column?: string | null;
  as_of: string;
  known_at?: string | null;
  occurred_at?: string | null;
  business_known_at?: string | null;
  business_known_approval_ref?: string | null;
}

export interface CaliberConfirmPayload {
  report_ref: string;
  group_ref: string;
  three_answers: ThreeAnswers;
  as_of: string;
  coverage_sample_n: number;
  confirmation_ref: string;
  factor_set_group?: string | null;
  known_at_strategy?: string | null;
  business_known_approval_ref?: string | null;
  outlier_refs?: string[];
  sku_count?: number;
}

export const PIPELINE_PROBE_PATH = '/v1/pipeline/probe';
export const PIPELINE_CALIBER_CONFIRM_PATH = '/v1/pipeline/caliber/confirm';
export const PIPELINE_DATA_SAMPLE_PATH = '/v1/pipeline/data/sample';

// 演示数据接入：后端读 poC CSV 做确定性采样，只返回数据，不做业务判断。
export interface PipelineSampleData {
  columns: string[];
  rows: Array<Record<string, unknown>>;
  source_ref: string;
  row_count: number;
  sha256: string;
}

export interface PipelineSampleRequest {
  sample_size?: number;
  seed?: number;
}

export function probeReportPath(reportId: string): string {
  return `${PIPELINE_PROBE_PATH}/${encodeURIComponent(reportId)}`;
}

function headers(tenantId: string): Record<string, string> {
  return { 'Content-Type': 'application/json', 'X-Tenant-Id': tenantId };
}

async function parse<T>(response: Response): Promise<Envelope<T>> {
  return (await response.json()) as Envelope<T>;
}

/** 取 poC CSV 的确定性采样行（真实数据，非前端编造），供 probe 使用。 */
export async function postPipelineSample(
  payload: PipelineSampleRequest,
  tenantId: string,
): Promise<Envelope<PipelineSampleData>> {
  const response = await fetch(PIPELINE_DATA_SAMPLE_PATH, {
    method: 'POST',
    headers: headers(tenantId),
    body: JSON.stringify(payload),
  });
  return parse<PipelineSampleData>(response);
}

export async function postProbe(
  payload: ProbeRequestPayload,
  tenantId: string,
): Promise<Envelope<ProbeReport>> {
  const response = await fetch(PIPELINE_PROBE_PATH, {
    method: 'POST',
    headers: headers(tenantId),
    body: JSON.stringify(payload),
  });
  return parse<ProbeReport>(response);
}

export async function getProbeReport(
  reportId: string,
  asOf: string,
  tenantId: string,
): Promise<Envelope<ProbeReport>> {
  const query = new URLSearchParams({ as_of: asOf });
  const response = await fetch(`${probeReportPath(reportId)}?${query.toString()}`, {
    method: 'GET',
    headers: headers(tenantId),
  });
  return parse<ProbeReport>(response);
}

export async function confirmCaliber(
  payload: CaliberConfirmPayload,
  tenantId: string,
): Promise<Envelope<CaliberConfirmation>> {
  const response = await fetch(PIPELINE_CALIBER_CONFIRM_PATH, {
    method: 'POST',
    headers: headers(tenantId),
    body: JSON.stringify(payload),
  });
  return parse<CaliberConfirmation>(response);
}
