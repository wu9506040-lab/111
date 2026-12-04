// R2-T04 来源标注契约类型：镜像《促销与新品-技术方案》§2.2 的 SourceNote / ConvergenceState / EnrichedReference。
// 只定义界面契约，不依赖 T02/T03 的后端实现细节；真实字段对接留到 T99。

/** 来源标记严格二值，没有第三种模糊状态。 */
export type SourceMarkValue = '借历史' | '仅自身';

/** 三档：A 正式区间 / B 参考值 / C 不出数。 */
export type ReferenceTier = 'A' | 'B' | 'C';

/** 相似品候选：对应后端 SimilarCandidate 的界面所需字段。 */
export interface SimilarCandidate {
  series_id: string;
  similarity: number;
  similarity_basis: Record<string, string | number>;
  borrowed_interval: string[];
  evidence_grade?: string;
}

/** 来源四项：相似品清单 / 相似度依据 / 借用历史区间 / 合成方法，缺一不出数。 */
export interface SourceNote {
  similar_items: string[];
  similarity_basis: Record<string, string | number>;
  borrowed_interval: string[];
  synthesis_method: string;
  /** 来源等级：与商品自身可信度分栏呈现，不合并为笼统结论。 */
  source_grade: string;
}

/** 收敛阶梯：每档的借历史 / 自身权重；threshold_note 只在跳变档出现。 */
export interface ConvergenceStep {
  step: number;
  borrow_weight: number;
  own_weight: number;
  threshold_note?: string;
}

export interface ConvergenceState {
  source_mark: SourceMarkValue;
  steps: ConvergenceStep[];
  /** 阈值跳变的一次性说明；跳变前后两条点标为同一水印。 */
  threshold_note: string;
}

/** B 档来源增强参考值：对应后端 EnrichedReference。 */
export interface EnrichedReference {
  series_id: string;
  /** 参考值点，取自真实模型输出；C 档为 null，禁止在 C 档渲染数字位。 */
  reference_point: number | null;
  /** 人话原因，不含统计区间措辞。 */
  reason: string;
  /** 升级条件原文，原样呈现，缺失即判不通过。 */
  upgrade_condition: string;
  evidence_grade: string;
  /** 商品自身可信度：与 source_grade 分栏，不合并。 */
  own_credibility: string;
  source_note: SourceNote;
  convergence: ConvergenceState;
}

/** 来源区视图入参：URL 即状态，默认收起来源明细。 */
export interface SourceDetailsProps {
  tier: ReferenceTier;
  reference: EnrichedReference | null;
  /** A 档正式区间原文；B/C 不传。 */
  formal_interval?: string;
  /** C 档最低历史门槛拒绝出数标记。 */
  min_history_rejected?: boolean;
  /** 导入期：强人工确认，参考值不自动发布。 */
  import_stage?: boolean;
  /** 来源展开层级可由外部受控，默认收起。 */
  default_expanded?: boolean;
}

export type SourceItemKey =
  | 'similar_items'
  | 'similarity_basis'
  | 'borrowed_interval'
  | 'synthesis_method';

/** 来源四项逐项文案；只做字段到文字的映射，不合成新数。 */
export function sourceItemText(note: SourceNote, key: SourceItemKey): string {
  switch (key) {
    case 'similar_items':
      return note.similar_items.join('；');
    case 'similarity_basis':
      return Object.entries(note.similarity_basis)
        .map(([name, value]) => `${name}：${value}`)
        .join('；');
    case 'borrowed_interval':
      return note.borrowed_interval.join('；');
    case 'synthesis_method':
      return note.synthesis_method;
  }
}

/** 缺一即不出数：返回缺失项名称，空数组表示来源四项齐全。 */
export function missingSourceItems(note: SourceNote | undefined): string[] {
  if (!note) return ['相似品清单', '相似度依据', '借用历史区间', '合成方法'];
  const missing: string[] = [];
  if (!note.similar_items || note.similar_items.length === 0) missing.push('相似品清单');
  if (!note.similarity_basis || Object.keys(note.similarity_basis).length === 0) {
    missing.push('相似度依据');
  }
  if (!note.borrowed_interval || note.borrowed_interval.length === 0) missing.push('借用历史区间');
  if (!note.synthesis_method) missing.push('合成方法');
  return missing;
}
