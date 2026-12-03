// T04 解释区类型：与后端 Pydantic / 解释内核输出一一对应，承重墙字段禁用 any。

export type Verdict = '通过' | '不通过' | '证据不足';
export type EvidenceGrade = '实证' | '品类默认' | '人工假设' | '模拟' | '证据不足';

export interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

export interface Contribution {
  feature: string;
  value: number;
  direction: string;
  method: string;
}

export interface AttributionContent {
  engine: string;
  is_shap: boolean;
  base_value: number | null;
  contributions: Contribution[];
  note: string;
  sample_count: number;
  top_features: string[];
}

export interface EventTimelineItem {
  occurred_at: string | null;
  known_time: string;
  narrative: string;
}

export interface EventCardData {
  event_type: string;
  timeline: EventTimelineItem[];
  primary: string;
  secondary: string[];
  evidence_level: string;
  evidence_grade: string;
  disclaimer: string;
  known_times: string[];
  is_observational: boolean;
}

export interface CounterfactualData {
  scenario: string;
  answer: string;
  evidence_level: string;
  evidence_grade: string;
  interval: number[] | null;
  has_numeric: boolean;
  note: string;
}

export interface ExplanationLayer {
  layer: number;
  name: string;
  content: Record<string, unknown>;
  evidence_level: string;
  disclaimer: string;
}

export interface ExplanationPayload {
  layers: ExplanationLayer[];
  evidence_level: string;
  frozen_at: string;
  engine: string;
  causal_violations: number;
}

export interface ExplanationBundle {
  run_id: string;
  model_version: string;
  snapshot_id: string;
  as_of: string;
  explanation: ExplanationPayload;
  evidence_level: string;
  engine: string;
  frozen_at: string;
  evidence_grade: string;
}

export interface ForecastData {
  run_id: string;
  as_of: string;
  verdict: Verdict;
  evidence_grade: string;
  points: { horizon: number; point: number | null }[];
  shap_inputs: {
    series_id: string;
    plugin: string;
    engine: string;
    feature_names: string[];
    sample_count: number;
  }[];
  explanation?: ExplanationBundle;
}

export function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

export function asNumber(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

export function asString(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

export function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}
