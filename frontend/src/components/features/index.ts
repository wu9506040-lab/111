// M2 因子体系组件出口：供数据治理页按群认领/确认入口调用。
export { default as FactorClaimForm } from './FactorClaimForm';
export { default as FeatureSetPreview } from './FeatureSetPreview';
export { default as GroupTemplateBatchConfirm } from './GroupTemplateBatchConfirm';
export { default as OutlierSkuPanel } from './OutlierSkuPanel';
export { ADMISSION_FIELDS } from './types';
export type {
  AdmissionTicket,
  ConfirmPayload,
  Envelope,
  EvidenceGrade,
  ExcludedMember,
  FeatureSetData,
  FeatureSetMember,
  FeatureStatus,
  GroupFactorTemplate,
  GroupSkuBinding,
  KnownAtStrategy,
  LineageExpansion,
  LineageNode,
  PointLineage,
} from './types';
