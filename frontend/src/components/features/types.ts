// M2 因子体系前端契约：与后端 core/features 领域模型一一对应，承重墙字段禁用 any。

export type EvidenceGrade = '实证' | '品类默认' | '人工假设';
export type KnownAtStrategy = 'event_time' | 'first_ingest' | 'business_declared';
export type FeatureStatus = '草稿' | '待确认' | '启用' | '停用' | '驳回';

export interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

export interface AdmissionTicket {
  semantic_name: string;
  display_name: string;
  definition: string;
  source_system: string;
  source_ref: string;
  grain: string;
  unit: string;
  known_at_strategy: KnownAtStrategy;
  coverage: number;
  coverage_sample_n: number;
  evidence_grade: EvidenceGrade;
  evidence_ref: string | null;
  version: string;
  plugin_ref: string;
  owner_role: string;
  business_known_approval_ref: string | null;
  confirmation_ref: string;
}

// §8.3.1 的 12 项入场券字段全集：缺一不许提交（fail-closed）。
export const ADMISSION_FIELDS: (keyof AdmissionTicket)[] = [
  'semantic_name', 'definition', 'source_system', 'source_ref', 'grain', 'unit',
  'known_at_strategy', 'coverage', 'coverage_sample_n', 'evidence_grade',
  'version', 'plugin_ref',
];

export interface FeatureSetMember {
  feature_id: string;
  feature_version: string;
  evidence_grade: EvidenceGrade;
  known_at_strategy: KnownAtStrategy;
  claim_id: string | null;
  inherit_ref: string | null;
}

export interface ExcludedMember {
  feature_id: string;
  feature_version: string;
  reason: '人工假设' | '未启用';
}

export interface FeatureSetData {
  feature_set_id: string;
  tenant_id: string;
  version: string;
  snapshot_id: string;
  members: FeatureSetMember[];
  excluded_members: ExcludedMember[];
  hypothesis_prediction_member_count?: number;
}

export interface LineageNode {
  level: '特征集版本' | '因子' | '认领单' | '原始批次';
  ref: string;
  detail: Record<string, unknown>;
}

export interface PointLineage {
  point_id: string;
  snapshot_id: string;
  feature_set_id: string | null;
  chain: LineageNode[];
  complete: boolean;
  missing: string[];
}

export interface LineageExpansion {
  total: number;
  expanded: number;
  rate: number;
  is_complete: boolean;
  points: PointLineage[];
}

export interface GroupSkuBinding {
  sku_key: string;
  group_id: string;
  template_id: string;
  profile_version: string;
  deviation_score: number | null;
  outlier_flag: boolean;
  outlier_reason: string | null;
  review_state: '继承' | '标红待单独确认' | '已单独确认';
}

export interface GroupFactorTemplate {
  template_id: string;
  group_id: string;
  version: string;
  status: '草稿' | '待审' | '生效' | '失效';
  evidence_grade: EvidenceGrade;
  factor_members: {
    feature_id: string;
    feature_version: string;
    evidence_grade: EvidenceGrade;
    known_at_strategy: KnownAtStrategy;
  }[];
  feature_set_id: string | null;
  reviewer: string | null;
  audit_ref: string | null;
  supersedes_id: string | null;
}

export interface ConfirmPayload {
  reason: string;
  evidence_ref: string;
  expected_state: 'PENDING';
  amendments?: Record<string, unknown>[];
}
