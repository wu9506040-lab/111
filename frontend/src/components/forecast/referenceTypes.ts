// R2-T04 来源标注契约类型：镜像后端 ConvergenceState.as_dict() / SourceNote.as_dict()
// / EnrichedReference.as_dict()（《促销与新品-技术方案》§2.2 类图为扁平结构）。
// 真实字段以 detail/latest 的 references[] 为准；前端不编造阶梯或来源数据。

/** 来源标记严格二值，没有第三种模糊状态。 */
export type SourceMarkValue = '借历史' | '仅自身';

/** 三档：A 正式区间 / B 参考值 / C 不出数。 */
export type ReferenceTier = 'A' | 'B' | 'C';

/** 相似度依据的值可为标量，也可为嵌套字典 / 数组；展示时递归序列化，禁止 [object Object]。 */
export type BasisValue =
  | string
  | number
  | boolean
  | null
  | BasisValue[]
  | { [key: string]: BasisValue };

/** 相似品候选：对应后端 SimilarCandidate 的界面所需字段。 */
export interface SimilarCandidate {
  series_id: string;
  similarity: number;
  similarity_basis: Record<string, BasisValue>;
  borrowed_interval: string[];
  evidence_grade?: string;
}

/** 来源四项：相似品清单 / 相似度依据 / 借用历史区间 / 合成方法，缺一不出数。 */
export interface SourceNote {
  similar_items: string[];
  similarity_basis: Record<string, BasisValue>;
  borrowed_interval: string[];
  synthesis_method: string;
  /** 来源等级：与商品自身可信度分栏呈现，不合并为笼统结论。 */
  source_grade: string;
}

/**
 * 历史阶梯档位类型（保留导出以兼容组件索引）。
 * 注意：后端收敛状态是扁平的当前档位，不再以 steps[] 形式返回；本类型不代表真实响应结构。
 */
export interface ConvergenceStep {
  step: number;
  borrow_weight: number;
  own_weight: number;
  threshold_note?: string;
}

/**
 * 收敛状态：与后端 ConvergenceState.as_dict() 逐键对齐的扁平结构。
 * step 是档位号，不是数组下标；后端不返回完整阶梯表，前端不得编造逐档数据。
 */
export interface ConvergenceState {
  source_mark: SourceMarkValue;
  borrow_weight: number;
  own_weight: number;
  step: number;
  own_sample_size: number;
  threshold_note: string;
  watermark: string;
}

/** B 档来源增强参考值：对应后端 EnrichedReference（references[] 的一段）。 */
export interface EnrichedReference {
  series_id: string;
  /** 档位由后端判定，前端只读；真实响应额外带 source_grade 顶层字段。 */
  tier: ReferenceTier;
  source_mark: SourceMarkValue;
  /** 参考值点，取自真实模型输出；C 档为 null，禁止在 C 档渲染数字位。 */
  reference_point: number | null;
  /** 人话原因，不含统计区间措辞。 */
  reason: string;
  /** 升级条件原文，原样呈现，缺失即判不通过。 */
  upgrade_condition: string;
  evidence_grade: string;
  /** 参考值水印，恒定；跳变前后同水印。 */
  watermark: string;
  source_note: SourceNote;
  convergence: ConvergenceState;
  /** 接口扩展：来源等级，与自身可信度分栏；与 source_note.source_grade 同值。 */
  source_grade?: string;
  /** references[] 逐条对应一个期限；来源四项在同一 reference 内共享。 */
  horizon?: number;
}

/** 来源区视图入参：三档按后端标记渲染，默认收起来源明细。 */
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

/** 递归序列化相似度依据的嵌套值，逐层展开为可读文本。 */
export function formatBasisValue(value: BasisValue): string {
  if (value === null || value === undefined) return '空';
  if (Array.isArray(value)) {
    return value.length > 0 ? value.map(formatBasisValue).join('、') : '（空）';
  }
  if (typeof value === 'object') {
    const entries = Object.entries(value);
    return entries.length > 0
      ? entries.map(([key, item]) => `${key}：${formatBasisValue(item)}`).join('；')
      : '（空）';
  }
  return String(value);
}

/** 来源四项逐项文案；只做字段到文字的映射，不合成新数。 */
export function sourceItemText(note: SourceNote, key: SourceItemKey): string {
  switch (key) {
    case 'similar_items':
      return note.similar_items.join('；');
    case 'similarity_basis':
      return Object.entries(note.similarity_basis)
        .map(([name, value]) => `${name}：${formatBasisValue(value)}`)
        .join('；');
    case 'borrowed_interval':
      return note.borrowed_interval.join('；');
    case 'synthesis_method':
      return note.synthesis_method;
  }
}

/** 自身可信度取自 source_note.similarity_basis（后端权威位置），不存在时诚实留空。 */
export function ownCredibilityText(note: SourceNote | undefined): string {
  const value = note?.similarity_basis?.['own_credibility'];
  if (value === undefined || value === null || value === '') {
    return '本次未返回自身可信度依据。';
  }
  return formatBasisValue(value);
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
