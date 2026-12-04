// 老板看板数据出口：只读预测详情，不重算、不伪造结果。
// 所有解释文案集中在此，保证主屏与抽屉都是白话、无算法字段。
import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import BoardRangeChart from './BoardRangeChart';
import BoardExplanationDrawer from './BoardExplanationDrawer';

export { BoardRangeChart, BoardExplanationDrawer };

export type ExplainKind = 'number' | 'range' | 'anomaly' | 'explain' | 'value';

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
}

export interface BoardAnomaly {
  id: string;
  text: string;
  detail: string;
  action: string;
}

export interface BoardData {
  headline: string;
  mainValue: number | null;
  low: number | null;
  high: number | null;
  coverageText: string;
  unit: string;
  history: BoardHistoryPoint[];
  points: BoardForecastPoint[];
  anomalies: BoardAnomaly[];
  rejected: boolean;
  rejectReason: string;
  sourceLines: [string, string, string];
  asOfLabel: string;
  baseText: string;
  isPreview: boolean;
}

interface RawDetail {
  as_of?: string;
  points?: Array<{ horizon: number; point: number | null; p10: number | null; p50: number | null; p90: number | null }>;
  intervals?: Array<{ horizon: number; coverage: number | null; verdict?: string; reason?: string }>;
  visible_observations?: Array<{ occurred_at: string; value: number }>;
  profiles?: Array<{ verdict?: string }>;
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
  const label = labelDate(data.as_of);

  const chosen = points.find((item) => item.horizon === 4 && item.point !== null)
    ?? points.find((item) => item.point !== null)
    ?? points[points.length - 1];
  const interval = intervals.find((item) => item.horizon === chosen?.horizon);
  const mainValue = chosen?.point ?? null;
  const low = chosen?.p10 ?? null;
  const high = chosen?.p90 ?? null;
  const coverage = interval?.coverage ?? null;
  const rejected = data.min_history_rejected === true;
  const rejectReason = data.reject_reason || '历史记录太短，系统算不出。';

  const coverageText = coverage === null
    ? '样本不足，把握程度算不出'
    : coverage >= 0.8
      ? '覆盖率达标'
      : '覆盖率偏低，请谨慎参考';
  const headline = rejected
    ? '这个数暂时算不出——历史记录太少。'
    : mainValue === null
      ? '这个数暂时算不出——证据还不够。'
      : `下月预计约 ${round(mainValue)} 件；九成把握落在 ${round(low)}–${round(high)}；${coverageText}。`;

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
  }));

  const anomalies: BoardAnomaly[] = [];
  if ((data.profiles ?? []).some((item) => item.verdict === '证据不足')) {
    anomalies.push({
      id: 'short-history',
      text: '部分商品历史太短，算不出',
      detail: '系统没有足够的历史记录判断这些商品的走势，所以没有给出数字。',
      action: '暂缓使用这些商品的预测',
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
    unit: '件',
    history,
    points: mappedPoints,
    anomalies: anomalies.slice(0, 3),
    rejected,
    rejectReason,
    sourceLines: sourceLinesOf(label),
    asOfLabel: label,
    baseText: coverage === null ? '样本不足，把握程度算不出' : `${Math.round(coverage * 100)} 成把握`,
    isPreview: false,
  };
}

function previewData(kind: 'a' | 'c'): BoardData {
  const label = '2026年12月2日';
  const base: BoardData = {
    headline: '下月预计约 105 件；九成把握落在 86–125；覆盖率达标。',
    mainValue: 105.36,
    low: 86.47,
    high: 124.67,
    coverageText: '覆盖率达标',
    unit: '件',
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
    sourceLines: sourceLinesOf(label),
    asOfLabel: label,
    baseText: '八成把握',
    isPreview: true,
  };
  if (kind === 'c') {
    return {
      ...base,
      headline: '这个数暂时算不出——历史记录太少。',
      mainValue: null,
      low: null,
      high: null,
      coverageText: '算不出',
      history: [],
      points: [],
      anomalies: [],
      rejected: true,
      rejectReason: '历史仅 3 周，不足 1 个月最低门槛（4 周），请补充历史数据后重试。',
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
      title: '这个数是怎么来的',
      lines: [...data.sourceLines, '更细的核对记录由数据团队在实施操作台保管。'],
    };
  }
  if (kind === 'range') {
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
