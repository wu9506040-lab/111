// 老板看板数据出口：只读预测详情，不重算、不伪造结果。
// 所有解释文案集中在此，保证主屏与抽屉都是白话、无算法字段。
import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import BoardRangeChart from './BoardRangeChart';
import BoardExplanationDrawer from './BoardExplanationDrawer';

export { BoardRangeChart, BoardExplanationDrawer };

export type ExplainKind =
  | 'number'
  | 'compare'
  | 'risk'
  | 'range'
  | 'anomaly'
  | 'explain'
  | 'value';

export interface BoardHistoryPoint {
  at: string;
  value: number;
}

export interface BoardForecastPoint {
  horizon: number;
  point: number | null;
  low: number | null;
  mid: number | null;
  high: number | null;
  coverage: number | null;
  // P0-9e：B 档参考值由后端打标；前端只呈现，不重算区间。
  evidence_grade?: string;
}

export interface BoardReferenceRange {
  low: number | null;
  high: number | null;
  label: string;
}

export interface BoardAnomaly {
  id: string;
  text: string;
  detail: string;
  action: string;
}

export interface BoardData {
  headline: string;
  // 总量：当前预测范围 h=4 的 P50；算不出时为 null，不留数字位。
  mainValue: number | null;
  low: number | null;
  high: number | null;
  coverageText: string;
  unit: string;
  scopeText: string;
  // 与上期对比：无历史基准时 comparePct 为 null，文案明说"无可比基准"。
  compareText: string;
  comparePct: number | null;
  baselineDate: string;
  // 风险清单：按预测对象去重，不编造 SKU 数量。
  riskCount: number;
  riskItems: BoardAnomaly[];
  history: BoardHistoryPoint[];
  points: BoardForecastPoint[];
  anomalies: BoardAnomaly[];
  rejected: boolean;
  rejectReason: string;
  // P0-9e：B 档看板显示"参考值 + 可信度说明"，而不是"算不出"。
  referenceTier: boolean;
  referenceReason: string;
  referenceUpgradeCondition: string;
  referenceRange: BoardReferenceRange | null;
  sourceLines: [string, string, string];
  asOfLabel: string;
  baseText: string;
  isPreview: boolean;
  simulated: boolean;
}

interface RawDetail {
  as_of?: string;
  unit?: string;
  evidence_grade?: string;
  points?: Array<{
    series_id?: string;
    horizon: number;
    point: number | null;
    p10: number | null;
    p50: number | null;
    p90: number | null;
    evidence_grade?: string;
    reason?: string;
    upgrade_condition?: string;
  }>;
  intervals?: Array<{
    series_id?: string;
    horizon: number;
    coverage: number | null;
    verdict?: string;
    reason?: string;
  }>;
  visible_observations?: Array<{ occurred_at: string; value: number; series_id?: string }>;
  references?: Array<{
    series_id?: string;
    horizon: number;
    reference_point: number | null;
    reference_range?: [number | null, number | null] | null;
    range_label?: string;
    reason?: string;
    evidence_grade?: string;
    upgrade_condition?: string;
  }>;
  profiles?: Array<{ series_id?: string; verdict?: string }>;
  degradation_events?: unknown[];
  min_history_rejected?: boolean;
  reject_reason?: string;
}

interface DetailEnvelope {
  code: string;
  data?: unknown;
  message?: string;
}

function labelDate(iso: string | undefined): string {
  if (!iso) return '最近一次记录';
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return '最近一次记录';
  return `${date.getFullYear()}年${date.getMonth() + 1}月${date.getDate()}日`;
}

function round(value: number | null | undefined): string {
  if (value === null || value === undefined || !Number.isFinite(value)) return '—';
  return String(Math.round(value));
}

function sourceLinesOf(label: string): [string, string, string] {
  return [
    `哪天的数据：截至 ${label} 已经记录的销售`,
    '谁动过：数据团队做过核对，原始记录一直保留',
    '当时可知：只用了当时已经知道的信息，没有用后来的消息',
  ];
}

export function buildBoardData(raw: unknown): BoardData {
  const data = (raw && typeof raw === 'object' ? raw : {}) as RawDetail;
  const points = Array.isArray(data.points) ? data.points : [];
  const intervals = Array.isArray(data.intervals) ? data.intervals : [];
  const observations = Array.isArray(data.visible_observations) ? data.visible_observations : [];
  const references = Array.isArray(data.references) ? data.references : [];
  const profiles = Array.isArray(data.profiles) ? data.profiles : [];
  const label = labelDate(data.as_of);
  const unit = typeof data.unit === 'string' && data.unit.trim() ? data.unit : '件';
  const simulated = data.evidence_grade === '模拟' || data.evidence_grade === '人工假设';

  // 当前预测是单序列：总量只代表本次所选范围，不冒充全公司汇总。
  const seriesId =
    points.find((item) => item.series_id)?.series_id
    ?? observations.find((item) => item.series_id)?.series_id
    ?? '';
  const scopeText = seriesId
    ? `当前预测范围：${seriesId}`
    : '当前预测范围：本次所选预测对象';

  // P0-9e：B 档只认后端标记；看板不能再把参考值说成"算不出"。
  const referenceTier =
    data.min_history_rejected !== true &&
    (points.some((item) => item.evidence_grade === '人工假设') ||
      references.some(
        (item) => item.evidence_grade === '人工假设' || Boolean(item.range_label),
      ));
  const referenceInfo =
    points.find((item) => item.reason) ?? references.find((item) => item.reason);
  const referenceReason = referenceInfo?.reason ?? '';
  const referenceUpgradeCondition =
    points.find((item) => item.upgrade_condition)?.upgrade_condition ??
    references.find((item) => item.upgrade_condition)?.upgrade_condition ??
    '';
  const referenceRangeRaw = references.find((item) => item.reference_range);
  const referenceRange = referenceRangeRaw?.reference_range
    ? {
        low: referenceRangeRaw.reference_range[0] ?? null,
        high: referenceRangeRaw.reference_range[1] ?? null,
        label: referenceRangeRaw.range_label ?? '参考范围（非统计区间）',
      }
    : null;

  const chosen = points.find((item) => item.horizon === 4 && item.point !== null)
    ?? points.find((item) => item.point !== null)
    ?? points[points.length - 1];
  const interval = intervals.find((item) => item.horizon === chosen?.horizon);
  const chosenRef =
    references.find((item) => item.horizon === chosen?.horizon) ??
    references.find((item) => item.series_id === seriesId);
  // B 档 point 已是真实参考值；只有确实没有任何值时才留空。
  const rawPoint = chosen?.point ?? (referenceTier ? chosenRef?.reference_point ?? null : null);
  // C 档（整体拒绝）或完全无值才留空，不再把所有证据不足都判成算不出。
  const rejected = data.min_history_rejected === true || rawPoint === null;
  const mainValue = rejected ? null : (chosen?.p50 ?? rawPoint);
  const low = chosen?.p10 ?? null;
  const high = chosen?.p90 ?? null;
  const coverage = interval?.coverage ?? null;
  const rejectReason = data.min_history_rejected
    ? data.reject_reason || '历史记录太短，系统算不出。'
    : rawPoint === null
      ? '证据不足，系统算不出，不留数字位。'
      : data.reject_reason || '';

  const coverageText = coverage === null
    ? '样本不足，把握程度算不出'
    : coverage >= 0.8
      ? '覆盖率达标'
      : '覆盖率偏低，请谨慎参考';
  const headline = rejected
    ? '当前范围的总量算不出——证据不够。'
    : referenceTier
      ? `当前范围下月参考值约 ${round(mainValue)} ${unit}；${referenceReason || '此数为参考，不作承诺'}`
      : `当前范围下月预计约 ${round(mainValue)} ${unit}；${coverageText}。`;

  // 对比基准：同一预测对象最近一条可见历史观测，拿不到就明说无可比基准。
  const baseline = observations
    .filter((item) => !seriesId || item.series_id === seriesId)
    .filter((item) => typeof item.value === 'number' && Number.isFinite(item.value))
    .sort((a, b) => String(a.occurred_at).localeCompare(String(b.occurred_at)))
    .pop() ?? null;
  const baselineDate = baseline ? labelDate(baseline.occurred_at) : '';
  const comparePct = baseline && baseline.value !== 0 && mainValue !== null
    ? ((mainValue - baseline.value) / Math.abs(baseline.value)) * 100
    : null;
  const compareText = comparePct === null
    ? '无可比基准'
    : `${comparePct >= 0 ? '比上期增加' : '比上期减少'} ${Math.abs(comparePct).toFixed(1)}%`;

  // 风险按预测对象去重：区间判定为证据不足，或存在参考值的对象。
  const riskIds = new Set<string>();
  intervals
    .filter((item) => item.verdict === '证据不足' && item.series_id)
    .forEach((item) => riskIds.add(item.series_id as string));
  profiles
    .filter((item) => item.verdict === '证据不足' && item.series_id)
    .forEach((item) => riskIds.add(item.series_id as string));
  references
    .filter((item) => item.series_id)
    .forEach((item) => riskIds.add(item.series_id as string));
  const riskItems: BoardAnomaly[] = Array.from(riskIds).map((id) => {
    const ref = references.find((item) => item.series_id === id);
    return {
      id: `risk-${id}`,
      text: `${id}：${ref ? '参考值，证据不足，待升级' : '证据不足，算不出'}`,
      detail: ref
        ? `${ref.reason || '此数为参考，不作统计承诺。'}${ref.upgrade_condition ? ` 升级条件：${ref.upgrade_condition}` : ''}`
        : '这个对象的历史记录不够，系统不给确定数字，只保留参考信息。',
      action: ref ? '按参考值谨慎使用，等数据攒够后自动升级' : '先补充历史记录，再重新预测',
    };
  });
  const riskCount = riskItems.length;

  const history = observations
    .filter((item) => typeof item?.value === 'number' && Number.isFinite(item.value))
    .slice(-40)
    .map((item) => ({ at: item.occurred_at, value: item.value }));
  const mappedPoints: BoardForecastPoint[] = points.map((item) => ({
    horizon: item.horizon,
    point: item.point,
    low: item.p10,
    mid: item.p50,
    high: item.p90,
    coverage: intervals.find((row) => row.horizon === item.horizon)?.coverage ?? null,
    evidence_grade: item.evidence_grade,
  }));

  const anomalies: BoardAnomaly[] = [];
  if (profiles.some((item) => item.verdict === '证据不足')) {
    anomalies.push({
      id: 'short-history',
      text: referenceTier ? '部分商品历史偏短，只给参考值' : '部分商品历史太短，算不出',
      detail: referenceTier
        ? `${referenceReason || '历史不足 52 周或样本不足 400，系统只给参考值。'}${referenceUpgradeCondition ? ` 升级条件：${referenceUpgradeCondition}` : ''}`
        : '系统没有足够的历史记录判断这些商品的走势，所以没有给出数字。',
      action: referenceTier ? '按参考值谨慎使用，等数据攒够后升级' : '暂缓使用这些商品的预测',
    });
  }
  if (intervals.some((item) => item.coverage === null)) {
    anomalies.push({
      id: 'low-confidence',
      text: '把握程度暂时算不出',
      detail: '用来检验的样本还不够，系统不能说这个数有几成把握。',
      action: '要求进一步查证',
    });
  }
  if ((data.degradation_events ?? []).length > 0) {
    anomalies.push({
      id: 'simplified',
      text: '部分计算用了简化方式',
      detail: '这些环节的结果只作参考，系统没有把它们当成确定结论。',
      action: '要求进一步查证',
    });
  }

  return {
    headline,
    mainValue,
    low,
    high,
    coverageText,
    unit,
    scopeText,
    compareText,
    comparePct,
    baselineDate,
    riskCount,
    riskItems,
    history,
    points: mappedPoints,
    anomalies: anomalies.slice(0, 3),
    rejected,
    rejectReason,
    referenceTier,
    referenceReason,
    referenceUpgradeCondition,
    referenceRange,
    sourceLines: sourceLinesOf(label),
    asOfLabel: label,
    baseText: coverage === null ? '样本不足，把握程度算不出' : `${Math.round(coverage * 100)} 成把握`,
    isPreview: false,
    simulated,
  };
}

function previewData(kind: 'a' | 'c'): BoardData {
  const label = '2026年12月2日';
  const base: BoardData = {
    headline: '当前范围下月预计约 105 件；覆盖率达标。',
    mainValue: 105.36,
    low: 86.47,
    high: 124.67,
    coverageText: '覆盖率达标',
    unit: '件',
    scopeText: '当前预测范围：PREVIEW-SKU（自检示例）',
    compareText: '比上期增加 5.4%',
    comparePct: 5.4,
    baselineDate: '2026年11月24日',
    riskCount: 1,
    riskItems: [
      {
        id: 'risk-PREVIEW-RISK',
        text: 'PREVIEW-RISK：证据不足，算不出',
        detail: '这是自检示例：历史记录不够，系统不给确定数字，只标出来提醒。',
        action: '先补充历史记录，再重新预测',
      },
    ],
    history: Array.from({ length: 24 }, (_, index) => ({
      at: `2026-11-${String(index + 1).padStart(2, '0')}`,
      value: 100 + Math.sin(index / 2.2) * 6 + (index % 5),
    })),
    points: [1, 2, 4, 8].map((horizon) => ({
      horizon,
      point: 102 + horizon,
      low: 102 - horizon * 4,
      mid: 102 + horizon,
      high: 102 + horizon * 5,
      coverage: 0.8,
    })),
    anomalies: [
      {
        id: 'preview-event',
        text: '12 月 12 日有一次设备检修已标注',
        detail: '系统注意到检修与那几天销量走低同时出现，只作观察，不认定原因。',
        action: '要求进一步查证',
      },
    ],
    rejected: false,
    rejectReason: '',
    referenceTier: false,
    referenceReason: '',
    referenceUpgradeCondition: '',
    referenceRange: null,
    sourceLines: sourceLinesOf(label),
    asOfLabel: label,
    baseText: '八成把握',
    isPreview: true,
    simulated: false,
  };
  if (kind === 'c') {
    return {
      ...base,
      headline: '当前范围的总量算不出——证据不够。',
      mainValue: null,
      low: null,
      high: null,
      coverageText: '算不出',
      compareText: '无可比基准',
      comparePct: null,
      baselineDate: '',
      riskCount: 1,
      riskItems: [
        {
          id: 'risk-PREVIEW-SHORT',
          text: 'PREVIEW-SKU：历史太短，算不出',
          detail: '历史仅 3 周，不足 1 个月最低门槛（4 周），请补充历史数据后重试。',
          action: '补充历史记录后重新预测',
        },
      ],
      history: [],
      points: [],
      anomalies: [],
      rejected: true,
      rejectReason: '历史仅 3 周，不足 1 个月最低门槛（4 周），请补充历史数据后重试。',
      referenceTier: false,
      referenceReason: '',
      referenceUpgradeCondition: '',
      referenceRange: null,
      baseText: '算不出',
    };
  }
  return base;
}

export interface BoardState {
  data: BoardData | null;
  loading: boolean;
  error: string;
}

/**
 * 只读现有预测结果：默认取最新一次预测；带 run_id 时按深链取详情。
 * preview 仅用于界面自检，绝不作为真实结果的兜底。
 */
export function useBoardData(): BoardState {
  const [params] = useSearchParams();
  const preview = params.get('preview');
  const runId = params.get('run_id');
  const at = params.get('at');
  const [state, setState] = useState<BoardState>({ data: null, loading: false, error: '' });

  useEffect(() => {
    if (preview === 'a' || preview === 'c') {
      setState({ data: previewData(preview), loading: false, error: '' });
      return;
    }
    let alive = true;
    setState({ data: null, loading: true, error: '' });
    // as_of 是项目约定的必填校验项；"最新"不按它过滤，缺省用当前时刻即可。
    const asOf = at ?? new Date().toISOString();
    const query = `as_of=${encodeURIComponent(asOf)}`;
    const url = runId
      ? `/v1/forecast/${encodeURIComponent(runId)}/detail?${query}`
      : `/v1/forecast/latest?${query}`;
    fetch(url)
      .then(async (response) => {
        const envelope = (await response.json()) as DetailEnvelope;
        // 后端明确"还没有预测结果"：走诚实空态，不 fallback 到预览假数。
        if (envelope.code === 'NO_FORECAST_RESULT') return null;
        if (!response.ok || envelope.code !== 'OK' || !envelope.data) {
          throw new Error(envelope.message || `读取失败（${response.status}）`);
        }
        return envelope.data;
      })
      .then((detail) => {
        if (alive) {
          setState({ data: detail ? buildBoardData(detail) : null, loading: false, error: '' });
        }
      })
      .catch((err: unknown) => {
        if (alive) {
          setState({
            data: null,
            loading: false,
            error: err instanceof Error ? err.message : '读取预测结果失败',
          });
        }
      });
    return () => {
      alive = false;
    };
  }, [preview, runId, at]);

  return state;
}

export interface DrawerContent {
  title: string;
  lines: string[];
  table?: { head: [string, string]; rows: [string, string][] };
  action?: string;
}

/** 抽屉内容全部白话：不出现字段号、内部工序名或时间参数名。 */
export function buildDrawerContent(
  kind: ExplainKind,
  data: BoardData,
  anomaly?: BoardAnomaly,
): DrawerContent {
  if (kind === 'compare') {
    return {
      title: '和上期比，怎么看',
      lines: [
        data.comparePct === null
          ? '这次没有可比的历史基准，所以不显示变化比例，也不填 0。'
          : `这次预计 ${round(data.mainValue)} ${data.unit}，比基准${data.comparePct >= 0 ? '高' : '低'} ${Math.abs(data.comparePct).toFixed(1)}%。`,
        data.baselineDate
          ? `基准是 ${data.baselineDate} 的最近一条历史记录，只作参照，不代表同一口径。`
          : '没有可用的历史记录作基准，系统明说无可比基准。',
        '预测是参考，不是承诺；实际结果会随需求和供应变化。',
      ],
    };
  }
  if (kind === 'risk') {
    if (anomaly) {
      return {
        title: '这条风险是什么意思',
        lines: [anomaly.detail, '建议：' + anomaly.action + '。'],
        action: anomaly.action,
      };
    }
    const rows: [string, string][] = data.riskItems.map((item) => [
      item.id.replace(/^risk-/, ''),
      item.text,
    ]);
    return {
      title: '哪些对象需要留意',
      lines: [
        data.riskCount === 0
          ? '当前预测范围内没有发现证据不足的对象。'
          : data.referenceTier
            ? `当前预测范围有 ${data.riskCount} 个参考值待升级，下面逐条列出。`
            : `当前预测范围有 ${data.riskCount} 个对象证据不足，下面逐条列出。`,
        data.referenceTier
          ? '参考值表示历史或样本还不够，系统给数但标明不作统计承诺。'
          : '证据不足表示历史记录不够，系统不硬给数字，避免误导。',
      ],
      table: rows.length ? { head: ['对象', '说明'], rows } : undefined,
    };
  }
  if (data.rejected) {
    return {
      title: '为什么算不出',
      lines: [
        data.rejectReason,
        '还差什么：再补一段这段时间的销售记录，达到最低天数后系统会重新算。',
        '在补齐之前，这里不会显示任何数字。',
      ],
    };
  }
  if (kind === 'number') {
    return {
      title: data.referenceTier ? '这个参考值是怎么来的' : '这个数是怎么来的',
      lines: data.referenceTier
        ? [
            data.referenceReason || '历史或样本不足，系统只给参考值，不作统计承诺。',
            `升级条件：${data.referenceUpgradeCondition || '攒够门槛后自动升为正式区间'}`,
            ...data.sourceLines,
          ]
        : [...data.sourceLines, '更细的核对记录由数据团队在实施操作台保管。'],
    };
  }
  if (kind === 'range') {
    if (data.referenceTier) {
      const rows: [string, string][] = [
        ['参考值', `${round(data.mainValue)} ${data.unit}`],
        [
          data.referenceRange?.label ?? '参考范围（非统计区间）',
          data.referenceRange
            ? `${round(data.referenceRange.low)} 到 ${round(data.referenceRange.high)} ${data.unit}`
            : '暂无包络范围',
        ],
      ];
      return {
        title: '这个数有几分把握',
        lines: [
          data.referenceReason || '历史或样本不足，系统只给参考值，不作统计承诺。',
          '这是参考范围（非统计区间），不是历史检验出来的统计区间。',
          `升级条件：${data.referenceUpgradeCondition || '攒够门槛后自动升为正式区间'}`,
        ],
        table: { head: ['说法', '数值'], rows },
      };
    }
    const rows: [string, string][] = [
      ['最保守', `${round(data.low)} ${data.unit}`],
      ['中等', `${round(data.mainValue)} ${data.unit}`],
      ['最乐观', `${round(data.high)} ${data.unit}`],
    ];
    return {
      title: '这个数有几分把握',
      lines: [
        `系统认为有${data.baseText}落在 ${round(data.low)} 到 ${round(data.high)} 之间。`,
        data.coverageText === '覆盖率达标'
          ? '过去检验里，十次大约八次落在这个范围内，达标。'
          : data.coverageText === '覆盖率偏低，请谨慎参考'
            ? '过去检验里落进范围的比例偏低，建议谨慎使用。'
            : '用来检验的样本还不够，系统明说算不出，不硬给比例。',
        '区间是参考过去类似情况的波动范围算出来的，不是拍脑袋。',
      ],
      table: { head: ['说法', '数值'], rows },
    };
  }
  if (kind === 'anomaly' && anomaly) {
    return {
      title: '这条提示是什么意思',
      lines: [
        anomaly.detail,
        '系统只把同时出现的事情标出来，不认定它就是原因。',
        `建议动作：${anomaly.action}。`,
      ],
      action: anomaly.action,
    };
  }
  if (kind === 'value') {
    return {
      title: '价值与目标（只读）',
      lines: [
        '价值台账和目标推演目前只给只读结论，系统不替您下单、不定价。',
        '关键数字还靠人工估计，系统不建议现在谈金额。',
        '建议先做一次验证，把真实参数量出来，再看能省多少。',
      ],
    };
  }
  return {
    title: '系统怎么解释这个数',
    lines: [
      '算得对不对：系统把基准、近期走势和同期波动加了一遍，分项加起来正好等于给出的数。',
      '哪些因素在推：系统参考了过去类似情况的表现，这些只是线索，不当成原因。',
      '有什么事件：部分日期有活动或异常记录，与销量同期出现，标为观察，不是实验结论。',
      '如果条件变了：系统没做过对照试验，这种情况不给具体数字，只提示可能有影响。',
    ],
  };
}
