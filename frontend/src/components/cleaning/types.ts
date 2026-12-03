// T02 治理页组件契约：与后端 core/profiling/models.py 的 Pydantic 模型对齐。
// 承重墙字段禁止 any：三口径三栏、还原区间、lift 证据等级全部强类型。

export type Verdict = '通过' | '不通过' | '证据不足';
export type EvidenceGrade = '实证' | '品类默认' | '人工假设';
export type RestoreGrade = '品类默认' | '人工假设';
export type QualityFlag = '实测' | '派生' | '估算' | '填补';

export interface CleaningStepDef {
  index: number;
  key: string;
  name: string;
  description: string;
}

export interface BatchItem {
  batchId: string;
  sha256: string;
  rowCount: number;
  sourceType: string;
  status: string;
  ingestedAt: string;
  evidenceGrades: Record<string, string>;
}

export interface RestorationRow {
  productId: string;
  occurredAt: string;
  observedValue: number;
  intervalLow: number;
  intervalHigh: number;
  ruleVersion: string;
  evidenceGrade: RestoreGrade;
  evidenceNote: string;
  isScenario: boolean;
}

export interface PromoStripRow {
  productId: string;
  occurredAt: string;
  observedValue: number;
  baselineValue: number;
  lift: number;
  evidenceGrade: EvidenceGrade;
  evidenceNote: string;
  evidenceRef: string | null;
  hasControlGroup: boolean;
}

export interface CaliberColumn {
  label: string;
  value: number;
  verdict: Verdict;
  nPoints: number;
  note: string;
  coverageRate?: number;
  errorInterval?: [number, number];
  ruleVersion?: string;
  pollutionRate?: number;
  pollutionCodes?: string[];
}

export interface TriCaliberData {
  strict: CaliberColumn;
  restored: CaliberColumn;
  full: CaliberColumn;
  disclaimer: string;
}

export interface TagResultRow {
  productId: string;
  occurredAt: string;
  status: string;
  qualityFlag: QualityFlag;
  reason: string;
}
