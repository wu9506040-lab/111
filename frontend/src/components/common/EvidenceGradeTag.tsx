// T05 通用证据等级标：复用 T04 解释区的唯一实现（单一事实源），避免两份组件逻辑漂移。
// 三个页面（数据治理 / 预测工作台 / 模型实验室）统一从 common 引入；W6 证据等级门禁。
export { default } from '../explanation/EvidenceGradeTag';
export { default as EvidenceGradeTag } from '../explanation/EvidenceGradeTag';
export type { EvidenceGrade } from '../explanation/types';
