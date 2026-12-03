// M2 事件时间治理类型：与后端 Pydantic / core.events 输出一一对应，承重墙字段禁用 any。

export type EventCategory = '已知计划事件' | '事后确认事件';
export type Availability = '可用' | '排除' | '证据不足';
export type KnownTimeSource = 'business_declared' | 'first_ingest';
export type ApprovalStatus = 'PENDING' | 'APPROVED' | 'REJECTED';

export interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

export interface EventRow {
  event_id: string;
  event_type: string;
  entity_keys: Record<string, unknown>;
  occurred_at: string;
  event_end_at: string | null;
  impact_strength: number;
  known_at: string;
  business_known_at: string | null;
  business_known_source: string | null;
  business_known_approval_ref: string | null;
  known_time: string | null;
  known_time_source: KnownTimeSource;
  derived_category: EventCategory;
  category_reason: string;
  availability?: Availability;
  exclusion_reason?: string | null;
  source_system: string;
  created_by: string;
}

export interface Declaration {
  declaration_id: string;
  approval_ref: string;
  event_id: string;
  business_known_at: string;
  business_known_source: string;
  status: ApprovalStatus;
}

export const CATEGORY_READONLY_NOTE =
  '事件类别由时间字段与审批状态自动判定，不接受人工指定。';
export const NON_CAUSAL_NOTE =
  '模型归因，非因果：事件与销量共变不等于事件导致销量变化。';

/** 前端实时重算可用性：boundary = COALESCE(business_known_at, known_at) <= as_of。 */
export function availabilityOf(row: EventRow, asOf: string): Availability {
  const boundary = row.business_known_at ?? row.known_at ?? row.known_time;
  if (!boundary || !asOf) return '证据不足';
  const boundaryMs = Date.parse(boundary);
  const asOfMs = Date.parse(asOf);
  if (Number.isNaN(boundaryMs) || Number.isNaN(asOfMs)) return '证据不足';
  return boundaryMs <= asOfMs ? '可用' : '排除';
}
