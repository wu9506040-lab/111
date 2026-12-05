// 老板总览数据出口：只读全公司汇总接口 /v1/board/overview，前端不重算、不伪造结果。
// 所有解释文案集中在此，保证主屏与抽屉都是白话、无算法字段、无单品指标。
import { useEffect, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import BoardRangeChart from './BoardRangeChart';
import BoardExplanationDrawer from './BoardExplanationDrawer';

export { BoardRangeChart, BoardExplanationDrawer };

// 主屏四块对应的四个解释入口；解释默认收起，点开才出现。
export type ExplainKind = 'total' | 'trend' | 'risk' | 'deviation';

export interface BoardRisk {
  skuId: string;
  reason: string;
  severity: string;
  link: string;
}

export interface BoardTrendPoint {
  at: string;
  value: number;
}

export interface BoardForecastBand {
  horizon: number;
  mid: number;
  low: number;
  high: number;
}

export interface BoardDeviation {
  direction: string;
  magnitude: number | null;
  reason: string;
}

export interface BoardData {
  value: number | null;
  unit: string;
  band: [number, number] | null;
  bandNote: string;
  asOfLabel: string;
  caliberText: string;
  sparkline: number[];
  history: BoardTrendPoint[];
  forecast: BoardForecastBand[];
  risks: BoardRisk[];
  vsLast: BoardDeviation;
  vsPlan: BoardDeviation;
  skuCount: number;
  coverage: number;
  gradeCounts: { A: number; B: number; C: number };
  referenceCount: number;
  isPreview: boolean;
  simulated: boolean;
  rejected: boolean;
  rejectReason: string;
}

function asRecord(value: unknown): Record<string, unknown> {
  return value !== null && typeof value === 'object' && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function num(value: unknown): number | null {
  return typeof value === 'number' && Number.isFinite(value) ? value : null;
}

function str(value: unknown, fallback = ''): string {
  return typeof value === 'string' ? value : fallback;
}

function arr(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function formatAsOf(label: string): string {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(label);
  return match ? `${match[1]}年${Number(match[2])}月${Number(match[3])}日` : label;
}

function round(value: number | null): string {
  if (value === null || !Number.isFinite(value)) return '算不出';
  return String(Math.round(value * 100) / 100);
}

/** 把纯日期补成 aware 时间，避免后端 as_of 强校验返回 422；不改调用方意图。 */
function awareAsOf(value: string): string {
  const trimmed = value.trim();
  return /^\d{4}-\d{2}-\d{2}$/.test(trimmed) ? `${trimmed}T00:00:00Z` : trimmed;
}

/** 全公司总览响应 → 主屏数据；只做解析与白话映射，不重算任何数字。 */
export function buildBoardData(raw: unknown): BoardData {
  const root = asRecord(raw);
  const total = asRecord(root.total);
  const value = num(total.value);
  const rawBand = arr(total.band);
  const low = num(rawBand[0]);
  const high = num(rawBand[1]);
  const band: [number, number] | null = low !== null && high !== null ? [low, high] : null;

  const trend = asRecord(root.trend);
  const history = arr(trend.history)
    .map((row) => {
      const item = asRecord(row);
      return { at: str(item.at), value: num(item.value) };
    })
    .filter((row): row is BoardTrendPoint => row.value !== null);

  const forecast = arr(trend.forecast)
    .map((row) => {
      const item = asRecord(row);
      return {
        horizon: num(item.horizon) ?? 0,
        mid: num(item.mid),
        low: num(item.low),
        high: num(item.high),
      };
    })
    .filter((row) => row.mid !== null && row.low !== null && row.high !== null) as BoardForecastBand[];

  const sparkline = arr(root.sparkline)
    .map((row) => num(asRecord(row).value))
    .filter((item): item is number => item !== null);

  const risks = arr(root.risks)
    .map((row) => {
      const item = asRecord(row);
      return {
        skuId: str(item.sku_id),
        reason: str(item.reason),
        severity: str(item.severity, '中'),
        link: str(item.link),
      };
    })
    .filter((row) => row.skuId.length > 0);

  const deviation = asRecord(root.deviation);
  const toDeviation = (item: unknown): BoardDeviation => {
    const row = asRecord(item);
    return {
      direction: str(row.direction, '无可比基准'),
      magnitude: num(row.magnitude),
      reason: str(row.reason),
    };
  };

  const meta = asRecord(root.meta);
  const grades = asRecord(meta.grade_counts);
  const rejected = value === null;
  return {
    value,
    unit: str(total.unit, '件'),
    band,
    bandNote: str(total.band_note),
    asOfLabel: formatAsOf(str(total.as_of_label)),
    caliberText: str(total.caliber_text),
    sparkline,
    history,
    forecast,
    risks,
    vsLast: toDeviation(deviation.vs_last),
    vsPlan: toDeviation(deviation.vs_plan),
    skuCount: num(meta.sku_count) ?? 0,
    coverage: num(meta.coverage) ?? 0,
    gradeCounts: {
      A: num(grades.A) ?? 0,
      B: num(grades.B) ?? 0,
      C: num(grades.C) ?? 0,
    },
    referenceCount: num(meta.reference_count) ?? 0,
    isPreview: false,
    simulated: str(root.evidence_grade) === '模拟' || str(root.evidence_grade) === '人工假设',
    rejected,
    rejectReason: rejected ? '全公司没有可汇总的有效预测点，系统不填假数字。' : '',
  };
}

/** ?preview=a/c 仅用于界面自检，永远标"界面预览·非真实结果"，不作真实结果兜底。 */
function previewData(kind: 'a' | 'c'): BoardData {
  const base: BoardData = {
    value: 105.36,
    unit: '件',
    band: [86.47, 124.67],
    bandNote: '区间由各商品的历史波动合成，非各商品区间直接相加',
    asOfLabel: '2026年12月2日',
    caliberText: '以销售记录为代理的需求量，单位：件',
    sparkline: [98.2, 100.4, 103.1, 105.36],
    history: Array.from({ length: 24 }, (_, index) => ({
      at: `2026-11-${String(index + 1).padStart(2, '0')}`,
      value: 100 + Math.sin(index / 2.2) * 6 + (index % 5),
    })),
    forecast: [
      { horizon: 1, mid: 106.1, low: 100.2, high: 112.0 },
      { horizon: 2, mid: 107.4, low: 99.1, high: 115.7 },
      { horizon: 4, mid: 109.2, low: 96.8, high: 121.6 },
      { horizon: 8, mid: 112.8, low: 94.3, high: 131.3 },
    ],
    risks: [
      {
        skuId: 'PREVIEW-RISK',
        reason: '断货风险：预计需求高于现有库存（自检示例）',
        severity: '高',
        link: '/forecast?sku=PREVIEW-RISK&as_of=2026-12-02',
      },
    ],
    vsLast: { direction: '无可比基准', magnitude: null, reason: '暂无可比的上一期全公司预测基准' },
    vsPlan: { direction: '无可比基准', magnitude: null, reason: '暂无可比的计划基准' },
    skuCount: 101,
    coverage: 1,
    gradeCounts: { A: 34, B: 67, C: 0 },
    referenceCount: 67,
    isPreview: true,
    simulated: false,
    rejected: false,
    rejectReason: '',
  };
  if (kind === 'c') {
    return {
      ...base,
      value: null,
      band: null,
      sparkline: [],
      history: [],
      forecast: [],
      risks: [],
      rejected: true,
      rejectReason: '（自检示例）全公司没有可汇总的有效预测点，系统不填假数字。',
    };
  }
  return base;
}

// 生产环境应由网关注入租户；此处沿用项目既有演示惯例，不自造业务身份。
const DEMO_TENANT_ID = 'tenant-e2e-demo';

export interface BoardState {
  data: BoardData | null;
  loading: boolean;
  error: string;
}

/** 只读全公司总览接口；带 run_id 的详情深链只在部门工作台使用，老板页不接详情。 */
export function useBoardData(): BoardState {
  const [params] = useSearchParams();
  const preview = params.get('preview');
  const asOf = params.get('as_of') ?? params.get('at') ?? '';
  const [state, setState] = useState<BoardState>({ data: null, loading: false, error: '' });

  useEffect(() => {
    if (preview === 'a' || preview === 'c') {
      setState({ data: previewData(preview), loading: false, error: '' });
      return;
    }
    let alive = true;
    setState({ data: null, loading: true, error: '' });
    const query = `as_of=${encodeURIComponent(awareAsOf(asOf || new Date().toISOString()))}`;
    fetch(`/v1/board/overview?${query}`, {
      headers: { 'X-Tenant-Id': DEMO_TENANT_ID },
    })
      .then(async (response) => {
        const envelope = (await response.json()) as { code: string; data?: unknown; message?: string };
        // 后端明确"没有可汇总的结果"：走诚实空态，不 fallback 到预览假数。
        if (envelope.code === 'NO_FORECAST_RESULT') return null;
        if (!response.ok || envelope.code !== 'OK' || !envelope.data) {
          throw new Error(envelope.message || `读取失败（${response.status}）`);
        }
        return envelope.data;
      })
      .then((overview) => {
        if (alive) {
          setState({ data: overview ? buildBoardData(overview) : null, loading: false, error: '' });
        }
      })
      .catch((err: unknown) => {
        if (alive) {
          setState({
            data: null,
            loading: false,
            error: err instanceof Error ? err.message : '读取全公司总览失败',
          });
        }
      });
    return () => {
      alive = false;
    };
  }, [preview, asOf]);

  return state;
}

export interface DrawerContent {
  title: string;
  lines: string[];
  table?: { head: [string, string]; rows: [string, string][] };
  action?: string;
  actionHref?: string;
}

/** 抽屉内容全部白话：不出现字段号、模型名、算法字段或路由理由。 */
export function buildDrawerContent(
  kind: ExplainKind,
  data: BoardData,
  risk?: BoardRisk,
): DrawerContent {
  if (kind === 'total') {
    const lines = [
      `截至 ${data.asOfLabel}，全公司 ${data.skuCount} 个商品合计预计 ${round(data.value)} ${data.unit}。`,
      '这个数是把每个商品的预测量加在一起得到的，不是某一条曲线上的一个点。',
      `口径：${data.caliberText}。`,
    ];
    if (data.band) {
      lines.push(`可能落到 ${round(data.band[0])} 到 ${round(data.band[1])} ${data.unit}；${data.bandNote}。`);
    }
    if (data.simulated) lines.push('当前是模拟数据，用来演示界面，不作为真实企业结论。');
    return {
      title: '全公司总量是怎么来的',
      lines,
      table: {
        head: ['把握程度', '商品数'],
        rows: [
          ['A 档（有统计区间）', `${data.gradeCounts.A} 个`],
          ['B 档（参考值）', `${data.gradeCounts.B} 个，其中 ${data.referenceCount} 个计入总量`],
          ['C 档（暂不出数）', `${data.gradeCounts.C} 个，只列为风险`],
        ],
      },
    };
  }
  if (kind === 'trend') {
    const lines = [
      '蓝线是全公司过去已经发生的合计销量，淡蓝带是接下来可能落到的范围。',
      '图上只有全公司合计这一条，不画任何单个商品的曲线。',
      data.bandNote ? `${data.bandNote}。` : '区间是参考过去波动合成的，不是拍脑袋。',
      `${data.skuCount} 个商品里，有 ${Math.round(data.coverage * 100)}% 贡献了合计数字；缺证据的只在风险清单里列出。`,
    ];
    return { title: '这张走势图怎么看', lines };
  }
  if (kind === 'risk') {
    if (risk) {
      return {
        title: '这条风险是什么意思',
        lines: [
          `${risk.skuId}：${risk.reason}`,
          `严重度：${risk.severity}。`,
          '系统只把需要留意的商品标出来，不替您决定怎么处理；点下面链接到部门页看这个商品的详情。',
        ],
        action: '到部门看详情',
        actionHref: risk.link,
      };
    }
    const rows: [string, string][] = data.risks.slice(0, 10).map((item) => [
      item.skuId,
      `${item.reason}（${item.severity}）`,
    ]);
    return {
      title: '哪些商品需要留意',
      lines: [
        `当前共有 ${data.risks.length} 条风险提示，下面逐条列出。`,
        '每条只给一句白话原因；点某一条看它为什么被标出来，商品详情请到部门页看。',
      ],
      table: rows.length ? { head: ['商品', '原因'], rows } : undefined,
    };
  }
  if (kind === 'deviation') {
    const line = (label: string, item: BoardDeviation) =>
      item.magnitude === null
        ? `${label}：${item.direction}。${item.reason}。`
        : `${label}：${item.direction} ${Math.abs(item.magnitude).toFixed(1)}%。`;
    return {
      title: '偏差是怎么比的',
      lines: [
        line('与上一期预测比', data.vsLast),
        line('与计划比', data.vsPlan),
        '没有可比基准时系统明说无可比基准，不填 0、不编造百分比。',
      ],
    };
  }
  return { title: '全公司总览', lines: ['点总量、走势、风险或偏差，这里会显示对应的白话说明。'] };
}
