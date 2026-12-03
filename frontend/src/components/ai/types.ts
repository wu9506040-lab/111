// M2 AI 建议箱类型：与后端 ai_suggestions.py 的 Pydantic 模型一一对应。
// 承重墙字段（state / urgency / confidence / 契约字段）禁用 any。

export type SuggestionState =
  | 'PENDING'
  | 'CONFIRMED'
  | 'MODIFIED_CONFIRMED'
  | 'REJECTED'
  | 'REVOKED';

export type SuggestionType =
  | 'EVENT_EXTRACT'
  | 'FACTOR_CANDIDATE'
  | 'ATTRIBUTION_DRAFT'
  | 'DIAGNOSIS_CANDIDATE';

export type Urgency = 'P0' | 'P1' | 'P2' | 'P3';
export type SlaAlert = 'NONE' | 'YELLOW' | 'REMIND' | 'OVERDUE' | 'ESCALATE';
export type ActorRole = 'generator' | 'reviewer' | 'confirmer';

export interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

export interface SourceRef {
  kind: 'mail' | 'ticket' | 'document' | 'metric' | 'explain';
  ref: string;
  locator: string;
}

export interface StateEvent {
  suggestion_id: string;
  action: 'GENERATE' | 'CONFIRM' | 'MODIFY_CONFIRM' | 'REJECT' | 'REVOKE';
  from_state: SuggestionState | null;
  to_state: SuggestionState;
  actor: string;
  actor_role: ActorRole;
  reason: string | null;
  evidence_ref: string | null;
  business_ref: string | null;
  created_at: string;
}

export interface Suggestion {
  suggestion_id: string;
  tenant_id: string;
  suggestion_type: SuggestionType;
  payload: Record<string, unknown>;
  source_refs: SourceRef[];
  evidence_refs: string[];
  model_version: string;
  model_provider: string;
  prompt_template_version: string;
  confidence: number;
  urgency: Urgency;
  idempotency_key: string;
  generated_by: string;
  state: SuggestionState;
  review_by: string | null;
  review_at: string | null;
  review_reason: string | null;
  review_evidence_ref: string | null;
  reject_reason_code: string | null;
  reject_reason_text: string | null;
  revoke_reason: string | null;
  business_ref: string | null;
  business_table: string | null;
  audit_ref: string;
  insufficient_evidence: boolean;
  created_at: string;
  updated_at: string;
  sla_remaining?: number;
  sla_alert?: SlaAlert;
}

export interface ConfirmPayload {
  reason: string;
  evidence_ref: string;
  expected_state: 'PENDING';
  amendments?: Record<string, unknown> | null;
}

export interface RejectPayload {
  reject_reason_code: string;
  reject_reason_text: string;
}

export interface RevokePayload {
  revoke_reason: string;
  target_business_ref: string;
}

export interface FeedbackItem {
  feedback_id: string;
  suggestion_id: string;
  suggestion_type: SuggestionType;
  reject_reason_code: string;
  reject_reason_text: string;
  payload_digest: string;
  review_by: string;
  created_at: string;
}

export interface NegativeExample {
  reject_reason_code: string;
  reason_text: string;
}

export const REJECT_REASON_CODES = [
  'SOURCE_UNRELIABLE',
  'SEMANTIC_MISMATCH',
  'SUSPECT_POST_HOC',
  'GRAIN_MISMATCH',
  'INSUFFICIENT_EVIDENCE',
  'DUPLICATE',
  'OTHER',
] as const;

export const URGENCY_LABEL: Record<Urgency, string> = {
  P0: 'P0 · 4 工作小时',
  P1: 'P1 · 8 工作小时',
  P2: 'P2 · 1 工作日',
  P3: 'P3 · 2 工作日',
};

export const STATE_LABEL: Record<SuggestionState, string> = {
  PENDING: '待审',
  CONFIRMED: '已确认',
  MODIFIED_CONFIRMED: '已修改确认',
  REJECTED: '已驳回',
  REVOKED: '已撤销',
};
