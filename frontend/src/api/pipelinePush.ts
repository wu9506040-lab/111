// S-PIPE-T06 推送确认 / 生效前端 API：路径与 backend push/api.py 一致，不自造路径。
// as_of 由调用方显式传入（必填、无默认值）；默认决策恒为「暂不启用」，无批量入参。

export interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

export type EvidenceGrade = '实证' | '品类默认' | '人工假设';

export interface RobustnessSummary {
  分时段: string;
  分群: string;
  留出集: string;
}

export interface PushCard {
  tenant_id: string;
  feature_id: string;
  version: string;
  factor_name: string;
  group_name: string;
  as_of: string;
  narrative: string;
  wape_improvement_pct: number;
  wape_text: string;
  evidence_grade: EvidenceGrade;
  evidence_ref: string | null;
  robustness: RobustnessSummary;
  admission_state: string;
  lifecycle_state: string;
  recommended: boolean;
  can_directly_agree: boolean;
  business_semantic_question: string;
  responsibility_boundary: string;
  wape_disclaimer: string;
  prerequisites: Record<string, boolean>;
}

export type Decision = '同意' | '暂不启用';

export const DEFAULT_DECISION: Decision = '暂不启用';

export interface PushConfirmPayload {
  feature_id: string;
  version: string;
  decision: Decision;
  business_semantic_ref: string;
  reason_code: string;
  as_of: string;
  confirmation_ref?: string | null;
}

export interface ConfirmationResult {
  feature_id: string;
  version: string;
  decision: Decision;
  business_semantic_ref: string;
  reason_code: string;
  confirmation_ref: string;
  from_state: string;
  state: string;
  as_of: string;
  evidence_grade: EvidenceGrade;
  prediction_eligible: boolean;
  responsibility_boundary: string;
  business_semantic_question: string;
  narrative: string;
}

export interface LeakAssertions {
  sales: boolean;
  feature: boolean;
  event: boolean;
  actual: boolean;
}

export interface PromotePayload {
  feature_id: string;
  version: string;
  experiment_id: string;
  model_version: string;
  snapshot_id: string;
  as_of: string;
  evidence_grade: EvidenceGrade;
  protocol_frozen: boolean;
  primary_metric: string;
  n_comparisons: number;
  sample_n: number;
  verdict: string;
  actual_basis_complete: boolean;
  leak_assertions: LeakAssertions;
  effect_size_pp: number | null;
  ci_lower: number | null;
  ci_upper: number | null;
  bias_not_worse: boolean;
  segments_no_regression: boolean;
  window_stability: boolean;
  cost_acceptable: boolean;
  model_card_complete: boolean;
  rollback_plan_complete: boolean;
  approval_ref: string | null;
}

export interface PromoteResult {
  state: string;
  promote_ref: string;
  experiment_id: string;
  status: string;
  gate_results: Array<{ gate: string; passed: boolean; detail: string }>;
  from_state: string;
  confirmation_ref: string;
  tracking_start_ref: string;
  effective_from: string;
  prediction_change_traceable: boolean;
  as_of: string;
}

export const PUSH_CONFIRM_PATH = '/v1/pipeline/push/confirm';
export const PROMOTE_PATH = '/v1/pipeline/promote';

function headers(tenantId: string): Record<string, string> {
  return { 'Content-Type': 'application/json', 'X-Tenant-Id': tenantId };
}

async function parse<T>(response: Response): Promise<Envelope<T>> {
  return (await response.json()) as Envelope<T>;
}

export async function confirmPush(
  payload: PushConfirmPayload,
  tenantId: string,
): Promise<Envelope<ConfirmationResult>> {
  const response = await fetch(PUSH_CONFIRM_PATH, {
    method: 'POST',
    headers: headers(tenantId),
    body: JSON.stringify(payload),
  });
  return parse<ConfirmationResult>(response);
}

export async function promoteFactor(
  payload: PromotePayload,
  tenantId: string,
): Promise<Envelope<PromoteResult>> {
  const response = await fetch(PROMOTE_PATH, {
    method: 'POST',
    headers: headers(tenantId),
    body: JSON.stringify(payload),
  });
  return parse<PromoteResult>(response);
}
