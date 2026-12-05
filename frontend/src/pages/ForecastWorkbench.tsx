import { useEffect, useRef, useState } from 'react';
import { useForecastContext } from '../store/forecastContext';
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Autocomplete,
  Box,
  Button,
  Chip,
  CircularProgress,
  Divider,
  Paper,
  Stack,
  Tab,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Tabs,
  TextField,
  Tooltip as MuiTooltip,
  Typography,
} from '@mui/material';
import {
  ApprovalPanel,
  EventCalendar,
  EventCreateForm,
  type EventRow,
} from '../components/events';
import {
  ForecastFanChart,
  SourceDetails,
  type EnrichedReference,
  type FanObservation,
  type FanReference,
  type ReferenceTier,
} from '../components/forecast';
import KpiCard from '../components/common/KpiCard';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  adjustDemandSensing,
  type DemandSenseData,
  type SenseSignalInput,
} from '../api/forecast';

// 与后端 Pydantic 响应模型一一对应；承重墙字段禁用 any。
type Verdict = '通过' | '不通过' | '证据不足';

interface Envelope<T> {
  code: string;
  data: T;
  message: string;
}

interface Metric {
  name: string;
  value: string | number | boolean;
  evidence_grade: string;
}

interface Profile {
  series_id: string;
  metrics: Metric[];
  quality_grade: string;
  verdict: Verdict;
  reason: string;
}

interface Cluster {
  series_id: string;
  cluster_id: string;
  reason: string;
  shared_factor_set: string;
  evidence_grade: string;
}

interface RejectedCandidate {
  model: string;
  gate: string;
  reason: string;
}

interface Route {
  series_id: string;
  cluster_id: string;
  selected_model: string;
  selected_reason: string;
  baseline_model: string;
  rejected: RejectedCandidate[];
  rule_version: string;
  verdict: Verdict;
  evidence_grade: string;
}

interface ForecastPoint {
  series_id: string;
  horizon: number;
  point: number | null;
  p10: number | null;
  p50: number | null;
  p90: number | null;
  // P0-9a：B 档由后端打标并带人话原因/升级条件，前端原样呈现，不写死文案。
  evidence_grade?: string;
  reason?: string;
  upgrade_condition?: string;
}

interface Interval {
  series_id: string;
  horizon: number;
  p10: number | null;
  p50: number | null;
  p90: number | null;
  coverage: number | null;
  sample_size: number;
  verdict: Verdict;
  reason: string;
  evidence_grade: string;
}

interface Reconciliation {
  agg_wape_before: number;
  agg_wape_after: number;
  base_wape_before: number;
  base_wape_after: number;
  method: string;
  verdict: Verdict;
  evidence_grade: string;
}

interface Backtests {
  origins: string[];
  execution_semantics: string;
  wape_by_plugin: Record<string, number>;
  origin_count: number;
}

interface ShapInput {
  series_id: string;
  plugin: string;
  engine: string;
  feature_names: string[];
  sample_count: number;
}

interface ForecastData {
  run_id: string;
  as_of: string;
  horizons: number[];
  profiles: Profile[];
  clusters: Cluster[];
  routes: Route[];
  points: ForecastPoint[];
  intervals: Interval[];
  reconciliation: Reconciliation;
  backtests: Backtests;
  shap_inputs: ShapInput[];
  degradation_events: { plugin: string; error: string; fallback: string }[];
  verdict: Verdict;
  evidence_grade: string;
  // 预测图同批字段（后端 T1 契约）；可选以兼容旧 detail 响应。
  visible_observations?: FanObservation[];
  references?: FanReference[];
  min_history_rejected?: boolean;
  reject_reason?: string;
}

/** detail 真实来源引用：在 EnrichedReference 上补出 references[] 的逐条期限。 */
interface R2Reference extends EnrichedReference {
  horizon: number;
}

/** detail 同批数据：来源字段由后端 B 档透传，前端只读。 */
interface R2ForecastData extends ForecastData {
  references?: R2Reference[];
}

interface BacktestData {
  as_of: string;
  results: Record<string, { origin_count: number; execution_semantics: string }>;
  leak_check_passed: boolean;
  verdict: Verdict;
  evidence_grade: string;
}

interface DemoObservation {
  occurred_at: string;
  value: number;
  known_at: string;
  exogenous: Record<string, number>;
}

// 演示 SKU 清单来自 PoC 演示数据 CSV（product_id 与品类编码）。
// 数据未提供中文品名与品类名称，按红线不编造，统一标注"待接入"。
interface SkuOption {
  code: string;
  category: string;
}

const DEMO_SKUS: SkuOption[] = [
  { code: '4', category: '7/24/70' },
  { code: '6', category: '18/42/134' },
  { code: '7', category: '2/13/22' },
  { code: '8', category: '11/48/127' },
  { code: '12', category: '11/50/133' },
  { code: '15', category: '25/62/9' },
  { code: '20', category: '2/14/27' },
  { code: '26', category: '25/62/31' },
  { code: '34', category: '2/14/26' },
  { code: '41', category: '18/42/169' },
  { code: '42', category: '3/23/131' },
  { code: '50', category: '3/23/0' },
  { code: '54', category: '25/62/31' },
  { code: '55', category: '25/62/31' },
  { code: '59', category: '3/23/49' },
  { code: '65', category: '26/65/42' },
  { code: '75', category: '18/42/1' },
  { code: '91', category: '18/55/153' },
  { code: '99', category: '3/23/49' },
  { code: '101', category: '18/45/119' },
  { code: '102', category: '3/23/163' },
  { code: '104', category: '25/64/114' },
  { code: '106', category: '15/20/55' },
  { code: '108', category: '7/24/70' },
  { code: '109', category: '7/24/70' },
  { code: '114', category: '7/24/72' },
  { code: '119', category: '3/44/45' },
  { code: '128', category: '7/24/70' },
  { code: '132', category: '3/23/131' },
  { code: '134', category: '3/23/104' },
  { code: '142', category: '3/23/3' },
  { code: '143', category: '3/44/41' },
  { code: '148', category: '3/23/120' },
  { code: '150', category: '3/23/116' },
  { code: '151', category: '3/23/126' },
  { code: '152', category: '3/23/3' },
  { code: '159', category: '7/24/70' },
  { code: '160', category: '7/28/78' },
  { code: '166', category: '18/47/124' },
  { code: '167', category: '19/52/135' },
  { code: '184', category: '3/23/99' },
  { code: '189', category: '25/64/50' },
  { code: '190', category: '7/24/70' },
  { code: '192', category: '3/23/130' },
  { code: '199', category: '18/55/34' },
  { code: '202', category: '7/27/71' },
  { code: '204', category: '7/25/74' },
  { code: '209', category: '7/24/72' },
  { code: '214', category: '7/27/76' },
  { code: '222', category: '4/1/35' },
  { code: '226', category: '3/44/29' },
  { code: '227', category: '3/44/29' },
  { code: '232', category: '3/23/0' },
  { code: '244', category: '15/22/63' },
  { code: '266', category: '17/67/66' },
  { code: '269', category: '3/44/29' },
  { code: '277', category: '3/23/104' },
  { code: '291', category: '26/65/42' },
  { code: '292', category: '3/23/99' },
  { code: '295', category: '28/66/96' },
  { code: '312', category: '15/22/63' },
  { code: '324', category: '3/23/3' },
  { code: '367', category: '18/42/1' },
  { code: '372', category: '18/42/1' },
  { code: '374', category: '3/23/118' },
  { code: '377', category: '3/23/109' },
  { code: '379', category: '3/23/121' },
  { code: '380', category: '15/20/55' },
  { code: '392', category: '3/23/163' },
  { code: '394', category: '25/62/31' },
  { code: '399', category: '9/32/132' },
  { code: '401', category: '3/23/120' },
  { code: '402', category: '18/55/153' },
  { code: '404', category: '18/42/169' },
  { code: '406', category: '3/23/120' },
  { code: '410', category: '25/62/31' },
  { code: '415', category: '25/64/114' },
  { code: '417', category: '25/64/95' },
  { code: '421', category: '15/20/61' },
  { code: '422', category: '15/20/62' },
  { code: '434', category: '15/22/63' },
  { code: '453', category: '14/39/52' },
  { code: '463', category: '18/55/93' },
  { code: '464', category: '9/34/140' },
  { code: '467', category: '18/40/103' },
  { code: '469', category: '3/23/121' },
  { code: '470', category: '3/23/104' },
  { code: '474', category: '3/44/29' },
  { code: '476', category: '3/23/131' },
  { code: '480', category: '28/66/96' },
  { code: '481', category: '28/66/96' },
  { code: '485', category: '18/42/30' },
  { code: '492', category: '25/62/31' },
  { code: '496', category: '3/44/41' },
  { code: '501', category: '18/42/134' },
  { code: '503', category: '9/46/152' },
  { code: '506', category: '17/67/67' },
  { code: '509', category: '4/1/35' },
  { code: '510', category: '18/55/128' },
  { code: '518', category: '9/32/110' },
  { code: '554', category: '3/23/0' },
];

function skuLabel(option: SkuOption): string {
  const category = option.category
    ? `品类编码 ${option.category}（品类名称待接入）`
    : '品类待接入';
  return `编码 ${option.code}（品名待接入） · ${category}`;
}

const DAY_MS = 86_400_000;
// 演示节奏：每 3 天释放一批早期销售信号供滚动修正（真实接入后由每日定时任务驱动）。
const SENSE_WINDOW_DAYS = 3;
// P0-9d：演示数据的实际覆盖末日，取自 poC数据/PoC演示数据-业务闭环扩展版.csv。
// 快捷日期不得用系统当前时间，否则会落到数据范围之外，跑不出结果。
const DEMO_DATA_LAST_DATE = '2025-07-13';

/**
 * 临时演示输入：全部为模拟字段，将来整体替换真实企业数据。
 * 代码只依赖 Series 结构，换真实数据不改组件。
 */
function demoSeries(days: number, asOfIso: string, seriesId: string) {
  const end = Date.parse(asOfIso);
  const observations: DemoObservation[] = [];
  for (let i = 0; i < days; i += 1) {
    const occurred = new Date(end - (days - i) * DAY_MS);
    const known = new Date(occurred.getTime() + 2 * DAY_MS);
    observations.push({
      occurred_at: occurred.toISOString(),
      value: 10 + (i % 7) + 2 * (Math.floor(i / 7) % 4),
      known_at: known.toISOString(),
      exogenous: { price: 1, is_stockout: 0 },
    });
  }
  return {
    series_id: seriesId,
    observations,
    group_id: 'G1',
    level: 'base',
  };
}

/**
 * F-T03 演示早期销售信号：延续 demoSeries 的确定性公式，生成 as_of 之后
 * SENSE_WINDOW_DAYS 天的销售观测，这些值在修正时点才可知。
 * 真实接入后改由 POS / 早期销售数据源提供，接口不变；不硬编码修正结果。
 */
function earlySignalsForSensing(asOfIso: string, days: number): {
  signals: SenseSignalInput[];
  senseAsOf: string;
  originDate: string;
} {
  const end = Date.parse(asOfIso);
  const senseAsOf = new Date(end + SENSE_WINDOW_DAYS * DAY_MS).toISOString();
  const signals: SenseSignalInput[] = [];
  for (let offset = 1; offset <= SENSE_WINDOW_DAYS; offset += 1) {
    const index = days - 1 + offset;
    signals.push({
      occurred_at: new Date(end + offset * DAY_MS).toISOString(),
      value: 10 + (index % 7) + 2 * (Math.floor(index / 7) % 4),
      known_at: senseAsOf,
    });
  }
  return { signals, senseAsOf, originDate: asOfIso.slice(0, 10) };
}

function toIso(date: string): string {
  return `${date}T00:00:00Z`;
}

/** URL 里的 as_of 可能是 ISO 8601 或 yyyy-mm-dd；日期输入框只取日期部分。 */
function toDateInput(value: string): string {
  const match = value.match(/^(\d{4}-\d{2}-\d{2})/);
  return match ? match[1] : '';
}

async function fetchDetail<T>(path: string, boundary: string): Promise<T> {
  const response = await fetch(`${path}?as_of=${encodeURIComponent(boundary)}`);
  const envelope = (await response.json()) as Envelope<T>;
  if (envelope.code !== 'OK') {
    throw new Error(envelope.message || '查询结果失败');
  }
  return envelope.data;
}

function fmt(value: number | null | undefined): string {
  return value === null || value === undefined ? '—' : value.toFixed(3);
}

function verdictChip(verdict: Verdict) {
  const color = verdict === '通过' ? 'success' : verdict === '不通过' ? 'error' : 'warning';
  return <Chip size="small" color={color} label={verdict} />;
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Typography variant="subtitle1" gutterBottom sx={{ fontWeight: 700 }}>
        {title}
      </Typography>
      {children}
    </Paper>
  );
}

export default function ForecastWorkbench() {
  const { runId: ctxRunId, asOf: ctxAsOf, sku: ctxSku, navigateWithContext, syncContext } =
    useForecastContext();
  // as_of 选择器无默认值、不预填日期；只有 URL 带了才恢复（《架构与编码约定》承重墙）。
  const [asOf, setAsOf] = useState(() => toDateInput(ctxAsOf));
  const [backtestOrigin, setBacktestOrigin] = useState('');
  // 从老板总览深链进来时，URL 的 sku 就是定位目标；即使不在演示清单里也如实选中，不偷换成默认商品。
  const [seriesId, setSeriesId] = useState(() => ctxSku || '222');
  const [demoDays, setDemoDays] = useState('400');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<R2ForecastData | null>(null);
  // 任务 ID（POST /runs 返回）与结果里的业务 run_id 不同；详情/解释接口只认任务 ID。
  const [taskRunId, setTaskRunId] = useState(ctxRunId);
  const [backtestResult, setBacktestResult] = useState<BacktestData | null>(null);
  // F-T03 滚动需求感知：预测生成后自动修正，不手填参数；无新观测时如实标注。
  const [senseData, setSenseData] = useState<DemandSenseData | null>(null);
  const [senseError, setSenseError] = useState('');

  const [tab, setTab] = useState(0);
  const [eventAsOf, setEventAsOf] = useState('');
  const [events] = useState<EventRow[]>([]);

  // P0-9d：按钮落在演示数据覆盖范围内的可用日期（数据最后一天），不是系统昨天。
  function fillYesterday(): void {
    setAsOf(DEMO_DATA_LAST_DATE);
  }

  const asOfIso = asOf ? toIso(asOf) : '';
  const canSubmit = asOfIso.length > 0 && !loading;
  const days = Math.max(1, Number(demoDays) || 400);
  // 让深链带来的 SKU 成为下拉里的一个真实选项，保证定位到对应商品而不是空白值。
  const skuOptions: SkuOption[] =
    DEMO_SKUS.some((item) => item.code === seriesId)
      ? DEMO_SKUS
      : [{ code: seriesId, category: '' }, ...DEMO_SKUS];
  const selectedSku: SkuOption =
    skuOptions.find((item) => item.code === seriesId) ?? { code: seriesId, category: '' };

  async function postRun(path: string, boundary: string): Promise<string> {
    const payload = {
      as_of: boundary,
      horizons: [1, 2, 4, 8],
      series: [demoSeries(days, boundary, seriesId)],
      idempotency_key: `${seriesId}-${boundary}-${path}`,
    };
    const response = await fetch(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
    });
    const envelope = (await response.json()) as Envelope<{ run_id: string }>;
    if (envelope.code !== 'OK' || !envelope.data?.run_id) {
      throw new Error(envelope.message || '生成预测任务失败');
    }
    return envelope.data.run_id;
  }

  // 预测生成后自动用早期销售信号修正；无新观测时后端返回证据不足，如实呈现。
  async function runSensing(
    data: ForecastData,
    boundaryIso: string,
    sku: string,
    runId: string,
  ): Promise<void> {
    setSenseData(null);
    setSenseError('');
    try {
      const { signals, senseAsOf, originDate } = earlySignalsForSensing(boundaryIso, days);
      const envelope = await adjustDemandSensing({
        forecast_run_ref: runId,
        origin_date: originDate,
        as_of: senseAsOf,
        sku_id: sku,
        signal_source: '模拟信号',
        // A 档取正式点预测；B 档取后端同批真实参考值（point=null 时不造数）。
        before_curve: data.points
          .filter((point) => point.series_id === sku)
          .map((point) => ({
            horizon: point.horizon,
            point:
              point.point ??
              data.references?.find(
                (ref) => ref.series_id === sku && ref.horizon === point.horizon,
              )?.reference_point ??
              null,
          })),
        signals,
      });
      setSenseData(envelope.data);
    } catch (err) {
      setSenseError(err instanceof Error ? err.message : '需求感知请求失败');
    }
  }

  // 深链 / 刷新复现：URL 带 run_id + as_of 时自动恢复本次结果，不手填、不重跑。
  useEffect(() => {
    if (!ctxRunId || !ctxAsOf) return;
    let alive = true;
    fetchDetail<R2ForecastData>(`/v1/forecast/${encodeURIComponent(ctxRunId)}/detail`, ctxAsOf)
      .then((data) => {
        if (alive) {
          setTaskRunId(ctxRunId);
          setResult(data);
          void runSensing(data, ctxAsOf, ctxSku || seriesId, ctxRunId);
        }
      })
      .catch(() => {
        // 失效或旧格式 run_id 不阻断新预测，静默忽略。
      });
    return () => {
      alive = false;
    };
  }, [ctxRunId, ctxAsOf]);

  async function generate() {
    setLoading(true);
    setError('');
    try {
      const runId = await postRun('/v1/forecast/runs', asOfIso);
      let data = await fetchDetail<R2ForecastData>(`/v1/forecast/${runId}/detail`, asOfIso);
      if (!data.points) {
        await new Promise((resolve) => setTimeout(resolve, 300));
        data = await fetchDetail<R2ForecastData>(`/v1/forecast/${runId}/detail`, asOfIso);
      }
      setTaskRunId(runId);
      setResult(data);
      void runSensing(data, asOfIso, seriesId, runId);
      // 刷新 / 分享可复现：新 run_id 立刻写回 URL，不靠人肉搬 ID。
      syncContext({ run_id: runId, as_of: asOfIso, sku: seriesId });
    } catch (err) {
      setError(err instanceof Error ? err.message : '请求失败');
    } finally {
      setLoading(false);
    }
  }

  // 深链落地标记：初次进入时 URL 带 sku+as_of 且无 run_id，即来自老板总览的风险条目。
  const [drillLanding] = useState(() => Boolean(ctxSku && ctxAsOf && !ctxRunId));
  const drillHandledRef = useRef('');
  // 只做接收参数与定位：沿用既有 generate() 生成一次该商品的预测，不碰预测算法、参数与门槛。
  useEffect(() => {
    if (!drillLanding) return;
    const key = `${ctxSku}|${ctxAsOf}`;
    if (drillHandledRef.current === key) return;
    drillHandledRef.current = key;
    void generate();
  }, [drillLanding, ctxSku, ctxAsOf]);

  async function runBacktest() {
    setLoading(true);
    setError('');
    try {
      const boundary = backtestOrigin ? toIso(backtestOrigin) : asOfIso;
      const runId = await postRun('/v1/forecast/backtests', boundary);
      setBacktestResult(
        await fetchDetail<BacktestData>(`/v1/forecast/backtests/${runId}`, boundary),
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : '回测请求失败');
    } finally {
      setLoading(false);
    }
  }

  const intervalByHorizon = new Map<number, Interval>();
  result?.intervals.forEach((item) => intervalByHorizon.set(item.horizon, item));

  // P0-9b/9c：B 档判据只读后端 evidence_grade；原因与升级条件原样取自后端字段。
  const referenceByHorizon = new Map(
    (result?.references ?? []).map((ref) => [ref.horizon, ref]),
  );
  const bTierPoints = (result?.points ?? []).filter(
    (point) => point.evidence_grade === '人工假设',
  );
  const isBTier = bTierPoints.length > 0 || (result?.references?.length ?? 0) > 0;
  const bTierInfo =
    bTierPoints.find((point) => point.reason) ??
    (result?.references ?? []).find((ref) => ref.reason);
  const bTierReason = bTierInfo?.reason ?? '';
  const bTierUpgrade =
    bTierPoints.find((point) => point.upgrade_condition)?.upgrade_condition ??
    (result?.references ?? []).find((ref) => ref.upgrade_condition)?.upgrade_condition ??
    '';

  // F-T03 修正前后小图数据：两条线都直接来自后端契约，前端不补算、不造数。
  const senseRows = (senseData?.after_curve ?? []).map((after) => {
    const before = senseData?.before_curve.find((point) => point.horizon === after.horizon);
    return {
      label: `第${after.horizon}周`,
      before: before?.point ?? null,
      after: after.point,
    };
  });

  // ---- Tableau 风格概览派生指标：只从上面 API 结果取数，不补点、不造数 ----
  const skuPoints = (result?.points ?? [])
    .filter((point) => point.series_id === seriesId)
    .slice()
    .sort((a, b) => a.horizon - b.horizon);
  const skuIntervals = (result?.intervals ?? [])
    .filter((item) => item.series_id === seriesId)
    .slice()
    .sort((a, b) => a.horizon - b.horizon);
  const primaryPoint = skuPoints.find((point) => point.horizon === 1) ?? skuPoints[0];
  const primaryInterval = skuIntervals.find((item) => item.horizon === 1) ?? skuIntervals[0];
  const p50Value = primaryPoint?.p50 ?? primaryPoint?.point ?? null;
  const coverageValue = primaryInterval?.coverage ?? null;
  const isRejected = result?.min_history_rejected ?? false;
  // 来源四项 / 收敛 / 来源等级 / 自身可信度全部来自后端 references[]，前端不预填。
  const sourceReference = (result?.references ?? []).find((ref) => ref.source_note) ?? null;
  const sourceTier: ReferenceTier = isRejected
    ? 'C'
    : sourceReference !== null || (result?.references?.length ?? 0) > 0
      ? 'B'
      : 'A';
  const gradeText = isRejected
    ? '不出图'
    : isBTier
      ? '参考值'
      : result?.verdict === '通过'
        ? '正式区间'
        : (result?.evidence_grade ?? '—');
  const historyValues = (result?.visible_observations ?? [])
    .filter((item) => item.series_id === seriesId)
    .slice()
    .sort((a, b) => a.occurred_at.localeCompare(b.occurred_at))
    .map((item) => item.value);
  const lastTwo = historyValues.slice(-2);
  const changePct =
    lastTwo.length === 2 && lastTwo[0] !== 0
      ? ((lastTwo[1] - lastTwo[0]) / Math.abs(lastTwo[0])) * 100
      : null;
  const historyDelta =
    changePct === null
      ? ''
      : `${changePct >= 0 ? '+' : ''}${changePct.toFixed(1)}%`;
  const wapeRows = Object.entries(result?.backtests.wape_by_plugin ?? {})
    .map(([name, value]) => ({ name, value }))
    .sort((a, b) => b.value - a.value);
  const bestWape = wapeRows.length > 0 ? wapeRows[wapeRows.length - 1].value.toFixed(3) : null;
  const senseChip = !senseData
    ? { label: '每日更新 · 待运行', bg: '#ECEFF1', fg: '#607D8B' }
    : senseData.verdict === '通过'
      ? { label: '每日更新 · 已修正', bg: '#E3F2FD', fg: '#185FA5' }
      : { label: '每日更新 · 今日无新观测', bg: '#FFF3E0', fg: '#E65100' };

  return (
    <Box sx={{ display: 'flex', gap: 2, alignItems: 'flex-start', px: 1, pb: 2 }}>
      {/* 左侧窄筛选栏：视图切换 / 日期 / SKU / 高级设置，不侵占主区 */}
      <Paper
        variant="outlined"
        sx={{
          width: 180,
          flex: '0 0 180px',
          p: 1.5,
          borderRadius: 1,
          bgcolor: '#fff',
          position: 'sticky',
          top: 8,
        }}
      >
        <Typography sx={{ fontSize: 11, fontWeight: 700, color: '#607D8B', letterSpacing: '0.06em' }}>
          视图
        </Typography>
        <Tabs
          orientation="vertical"
          value={tab}
          onChange={(_event, value) => setTab(Number(value))}
          sx={{
            mt: 0.5,
            minHeight: 0,
            '& .MuiTabs-indicator': { bgcolor: '#185FA5' },
            '& .MuiTab-root': {
              minHeight: 36,
              alignItems: 'flex-start',
              fontSize: 13,
              color: '#607D8B',
              '&.Mui-selected': { color: '#185FA5', fontWeight: 700 },
            },
          }}
        >
          <Tab label="预测" />
          <Tab label="事件日历" />
          <Tab label="AI 建议" />
        </Tabs>
        <Divider sx={{ my: 1.5 }} />
        <Typography sx={{ fontSize: 11, fontWeight: 700, color: '#607D8B', letterSpacing: '0.06em' }}>
          筛选条件
        </Typography>
        <TextField
          label="知识时间 as_of"
          type="date"
          value={asOf}
          onChange={(event) => setAsOf(event.target.value)}
          size="small"
          fullWidth
          helperText="无默认值、不预填"
          InputLabelProps={{ shrink: true }}
          sx={{ mt: 0.5, '& .MuiFormHelperText-root': { fontSize: 10 } }}
        />
        <MuiTooltip title={`演示数据截至 ${DEMO_DATA_LAST_DATE}，此按钮取数据范围内可用日期`}>
          <Button size="small" onClick={fillYesterday} sx={{ mt: 0.5 }}>
            用昨天的日期
          </Button>
        </MuiTooltip>
        <Autocomplete
          options={skuOptions}
          value={selectedSku}
          getOptionLabel={skuLabel}
          isOptionEqualToValue={(option, value) => option.code === value.code}
          onChange={(_event, value) => {
            if (value) setSeriesId(value.code);
          }}
          renderInput={(params) => (
            <TextField {...params} label="SKU（下拉搜索）" size="small" />
          )}
          sx={{ mt: 1 }}
        />
        <Button
          fullWidth
          variant="contained"
          onClick={generate}
          disabled={!canSubmit}
          sx={{ mt: 1.5, bgcolor: '#185FA5', '&:hover': { bgcolor: '#144A80' } }}
        >
          {loading ? <CircularProgress size={18} color="inherit" /> : '生成预测'}
        </Button>
        <Button fullWidth variant="outlined" onClick={runBacktest} disabled={!canSubmit} sx={{ mt: 1 }}>
          滚动回测
        </Button>
        <Accordion
          disableGutters
          elevation={0}
          sx={{ mt: 1.5, border: '1px solid', borderColor: 'divider' }}
        >
          <AccordionSummary
            expandIcon={<Typography variant="caption">展</Typography>}
            sx={{ minHeight: 32, '& .MuiAccordionSummary-content': { my: 0 } }}
          >
            <Typography variant="caption" sx={{ fontWeight: 700 }}>高级设置</Typography>
          </AccordionSummary>
          <AccordionDetails sx={{ p: 1 }}>
            <TextField
              label="回测起点"
              type="date"
              value={backtestOrigin}
              onChange={(event) => setBacktestOrigin(event.target.value)}
              size="small"
              fullWidth
              helperText="留空则同 as_of"
              InputLabelProps={{ shrink: true }}
            />
            <TextField
              label="演示序列天数"
              type="number"
              value={demoDays}
              onChange={(event) => setDemoDays(event.target.value)}
              size="small"
              fullWidth
              helperText="n<400 触发证据不足"
              sx={{ mt: 1 }}
            />
          </AccordionDetails>
        </Accordion>
      </Paper>

      {/* 主区：标题 + 4 KPI + 主图 + 辅助图 + 下钻表格 / 技术详情 */}
      <Box sx={{ flex: 1, minWidth: 0 }}>
        {tab === 0 && (
          <Stack spacing={1.5}>
            <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
              <Box>
                <Typography sx={{ fontSize: 19, fontWeight: 700, color: '#263238' }}>
                  预测概览
                  <Box component="span" sx={{ color: '#607D8B', fontWeight: 400, fontSize: 15 }}>
                    {' | '}{asOf || '请选择知识时间'}
                  </Box>
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  快消 / 稳定需求制造 · 连续需求 · SKU × 周 planning view · 字段等级：模拟
                </Typography>
              </Box>
              <Stack direction="row" spacing={1} alignItems="center">
                {result && (
                  <Chip
                    size="small"
                    sx={{ bgcolor: '#E3F2FD', color: '#185FA5', fontWeight: 700 }}
                    label="预测已生成"
                  />
                )}
                {result && (
                  <>
                    <Button
                      size="small"
                      variant="contained"
                      sx={{ bgcolor: '#185FA5', '&:hover': { bgcolor: '#144A80' } }}
                      onClick={() =>
                        navigateWithContext('/model-lab', {
                          run_id: taskRunId,
                          as_of: result.as_of,
                          sku: seriesId,
                        })
                      }
                    >
                      查看解释
                    </Button>
                    <Button
                      size="small"
                      variant="outlined"
                      onClick={() =>
                        navigateWithContext('/board', {
                          run_id: taskRunId,
                          as_of: result.as_of,
                          sku: seriesId,
                        })
                      }
                    >
                      在看板查看
                    </Button>
                  </>
                )}
              </Stack>
            </Box>

            {drillLanding && (
              <Alert severity="info" data-testid="board-drill-landing">
                已从老板总览的风险条目定位到商品编码 {ctxSku}（知识时间 {toDateInput(ctxAsOf)}），
                下面只显示这个商品的历史、预测与解释。
              </Alert>
            )}
            {!asOfIso && (
              <Alert severity="warning">
                请先选择知识时间 as_of：系统只使用所选日期之前可知的数据。
              </Alert>
            )}
            {error && <Alert severity="error">{error}</Alert>}

            {/* 三档判据首屏可见：C 拒绝、B 参考值+人话原因+升级条件；A 档在 KPI4 标"正式区间" */}
            {result && isRejected && (
              <Alert severity="warning" sx={{ bgcolor: '#FFF8E1' }}>
                <Typography variant="body2" sx={{ fontWeight: 700 }}>不出图不出参考值</Typography>
                <Typography variant="body2" sx={{ mt: 0.5 }}>
                  {result.reject_reason || '历史不足 1 个月最低门槛，不出图不出参考值。'}
                </Typography>
              </Alert>
            )}
            {result && !isRejected && isBTier && (
              <Alert severity="warning" sx={{ bgcolor: '#FFF8E1' }}>
                <Typography variant="body2" sx={{ fontWeight: 700 }}>
                  证据不足：以上为参考值，不作统计承诺
                </Typography>
                {bTierReason && <Typography variant="body2" sx={{ mt: 0.5 }}>{bTierReason}</Typography>}
                {bTierUpgrade && (
                  <Typography variant="body2" sx={{ mt: 0.5, fontWeight: 600 }}>
                    升级条件：{bTierUpgrade}
                  </Typography>
                )}
              </Alert>
            )}

            {/* R2 来源区：字段全部来自本次预测详情，A/C 档由后端档位标记决定表现 */}
            {result && (
              <Paper variant="outlined" sx={{ p: 2 }} data-testid="forecast-source-section">
                <Typography variant="subtitle1" gutterBottom sx={{ fontWeight: 700 }}>
                  来源标注（本次预测真实字段）
                </Typography>
                <SourceDetails
                  tier={sourceTier}
                  reference={sourceReference}
                  min_history_rejected={sourceTier === 'C'}
                  import_stage={sourceTier === 'B'}
                />
              </Paper>
            )}

            {/* 顶部 4 个 KPI 卡：按快消计划员关心的事排列；数字全部来自真实 API，没有的诚实标"待接入" */}
            <Box sx={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 1.5 }}>
              {/* 快消关心① 需求预测总量（跨期需货量的基准） */}
              <KpiCard
                label="需求预测总量 P50"
                value={result ? fmt(p50Value) : '—'}
                hint={`h=${primaryPoint?.horizon ?? 1}周 · 单位/周${isBTier ? ' · 参考值' : ''}`}
                delta={historyDelta}
                deltaTone="primary"
                sparkValues={historyValues}
                emphasized={isBTier || isRejected}
                sparkColor={isBTier || isRejected ? '#EF9A9A' : '#185FA5'}
              />
              {/* 快消关心② 预测准确率 / FORECAST BIAS：覆盖率 + 最优模型 WAPE，两项均来自 API */}
              <KpiCard
                label="预测准确率"
                value={result && coverageValue !== null ? `${(coverageValue * 100).toFixed(1)}%` : '—'}
                hint={`区间覆盖率 · 最优WAPE ${bestWape ?? '—'}`}
                delta={primaryInterval?.verdict === '证据不足' ? '不可判定' : (primaryInterval?.verdict ?? '')}
                deltaTone={primaryInterval?.verdict === '证据不足' ? 'warning' : 'primary'}
                emphasized={primaryInterval?.verdict === '证据不足'}
                sparkValues={historyValues}
                sparkColor={primaryInterval?.verdict === '证据不足' ? '#EF9A9A' : '#185FA5'}
              />
              {/* 快消关心③ 缺货风险：现货满足率本演示未提供，诚实标"待接入"；以证据等级作风险代理 */}
              <KpiCard
                label="缺货风险 · 证据等级"
                value={result ? gradeText : '—'}
                hint="现货满足率待接入 · 以证据等级代理"
                delta={result?.evidence_grade ?? ''}
                deltaTone={isBTier || isRejected ? 'warning' : 'primary'}
                emphasized={isRejected || isBTier}
                sparkValues={historyValues}
                sparkColor={isBTier || isRejected ? '#EF9A9A' : '#185FA5'}
              />
              {/* 快消关心④ 促销/事件影响：需求感知早期销售信号修正幅度，来自 /demand-sensing/adjust */}
              <KpiCard
                label="促销/事件影响"
                value={
                  senseData?.adjustment_magnitude == null
                    ? '待接入'
                    : senseData.adjustment_magnitude.toFixed(3)
                }
                hint="需求感知 · 早期销售信号修正幅度"
                delta={senseData ? `n=${senseData.used_observation_count} 条` : ''}
                deltaTone={senseData?.verdict === '证据不足' ? 'warning' : 'primary'}
                emphasized={senseData?.verdict === '证据不足'}
                sparkValues={historyValues}
                sparkColor={senseData?.verdict === '证据不足' ? '#EF9A9A' : '#607D8B'}
              />
            </Box>

            {/* 中部主图：扇形图加大，图例只做说明，不改数据 */}
            <Paper variant="outlined" sx={{ p: 2, borderRadius: 1, bgcolor: '#fff' }}>
              <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 1, mb: 1, flexWrap: 'wrap' }}>
                <Typography sx={{ fontSize: 14, fontWeight: 700, color: '#263238' }}>
                  预测区间 | SKU × 周 planning view
                </Typography>
                <Stack direction="row" spacing={0.5} useFlexGap flexWrap="wrap">
                  <Chip size="small" variant="outlined" label="历史实线" sx={{ fontSize: 11 }} />
                  <Chip size="small" variant="outlined" label="P10–P90 区间" sx={{ fontSize: 11 }} />
                  <Chip size="small" variant="outlined" label="P50 预测" sx={{ fontSize: 11 }} />
                </Stack>
              </Box>
              {result ? (
                <ForecastFanChart
                  asOf={result.as_of}
                  horizons={result.horizons}
                  points={result.points}
                  intervals={result.intervals}
                  visibleObservations={result.visible_observations ?? []}
                  references={result.references ?? []}
                  minHistoryRejected={result.min_history_rejected ?? false}
                  rejectReason={result.reject_reason ?? ''}
                  height={380}
                />
              ) : (
                <Box sx={{ height: 380, display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <Typography variant="body2" color="text.secondary">
                    选择知识时间与 SKU 后，点击左侧「生成预测」查看预测区间。
                  </Typography>
                </Box>
              )}
            </Paper>

            {/* 下部辅助图：左=按模型回测误差（淡红），右=需求感知修正前后（状态灯） */}
            <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: '1fr 1fr' }, gap: 1.5 }}>
              <Paper variant="outlined" sx={{ p: 2, borderRadius: 1, bgcolor: '#fff' }}>
                <Typography sx={{ fontSize: 13, fontWeight: 700, color: '#263238' }}>
                  预测偏差 WAPE | 按模型（FORECAST BIAS）
                </Typography>
                <Typography variant="caption" color="text.secondary">
                  淡红条越长误差越大 · 全部来自回测接口
                </Typography>
                {wapeRows.length > 0 ? (
                  <Box sx={{ height: 210, mt: 1 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={wapeRows} layout="vertical" margin={{ top: 4, right: 26, bottom: 4, left: 8 }}>
                        <CartesianGrid stroke="#EEF0F2" horizontal={false} />
                        <XAxis type="number" tick={{ fontSize: 10 }} />
                        <YAxis type="category" dataKey="name" width={96} tick={{ fontSize: 10 }} />
                        <Tooltip
                          formatter={(value) =>
                            typeof value === 'number' ? value.toFixed(3) : String(value)
                          }
                        />
                        <Bar dataKey="value" name="WAPE" fill="#EF9A9A" radius={[0, 2, 2, 0]} isAnimationActive={false} />
                      </BarChart>
                    </ResponsiveContainer>
                  </Box>
                ) : (
                  <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 2 }}>
                    本次结果没有可绘制的回测误差数据。
                  </Typography>
                )}
              </Paper>

              <Paper variant="outlined" sx={{ p: 2, borderRadius: 1, bgcolor: '#fff' }}>
                <Box sx={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 1, flexWrap: 'wrap' }}>
                  <Typography sx={{ fontSize: 13, fontWeight: 700, color: '#263238' }}>
                    促销/事件影响 | 修正前后
                  </Typography>
                  <Chip
                    size="small"
                    sx={{ bgcolor: senseChip.bg, color: senseChip.fg, fontWeight: 700 }}
                    label={senseChip.label}
                  />
                </Box>
                <Typography variant="caption" color="text.secondary">
                  {senseData
                    ? `最近修正 ${senseData.as_of.slice(0, 10)} ｜ 依据 ${senseData.used_observation_count} 条新观测 ｜ 过滤未来观测 ${senseData.filtered_future_count} 条`
                    : '预测生成后自动用早期销售数据修正，无需手填参数'}
                </Typography>
                {senseError && <Alert severity="error" sx={{ mt: 1 }}>{senseError}</Alert>}
                {!result ? (
                  <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 2 }}>
                    生成预测后显示修正前后曲线。
                  </Typography>
                ) : senseData?.verdict === '证据不足' ? (
                  <Alert severity="info" sx={{ mt: 1 }}>
                    {senseData.reason || '今日无新观测，不生成修正后曲线。'}
                  </Alert>
                ) : senseRows.length > 0 ? (
                  <>
                    <Box sx={{ height: 170, mt: 1 }}>
                      <ResponsiveContainer width="100%" height="100%">
                        <LineChart data={senseRows} margin={{ top: 8, right: 12, bottom: 4, left: 0 }}>
                          <CartesianGrid stroke="#EEF0F2" vertical={false} />
                          <XAxis dataKey="label" tick={{ fontSize: 11 }} />
                          <YAxis domain={['auto', 'auto']} width={44} tick={{ fontSize: 11 }} />
                          <Tooltip />
                          <Line
                            type="linear"
                            dataKey="before"
                            name="修正前"
                            stroke="#90A4AE"
                            strokeWidth={2}
                            strokeDasharray="5 4"
                            dot={{ r: 3 }}
                            isAnimationActive={false}
                          />
                          <Line
                            type="linear"
                            dataKey="after"
                            name="修正后"
                            stroke="#185FA5"
                            strokeWidth={2}
                            dot={{ r: 3 }}
                            isAnimationActive={false}
                          />
                        </LineChart>
                      </ResponsiveContainer>
                    </Box>
                    <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }}>
                      灰虚线=修正前（基批次）　深蓝实线=修正后（早期销售信号）　平均修正幅度：
                      {senseData?.adjustment_magnitude == null
                        ? '—'
                        : senseData.adjustment_magnitude.toFixed(3)}
                      。演示数据：修正时点=预测 as_of+{SENSE_WINDOW_DAYS} 天。
                    </Typography>
                  </>
                ) : (
                  <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 2 }}>
                    修正后曲线尚未生成。
                  </Typography>
                )}
              </Paper>
            </Box>

            {/* 表格作为下钻，不铺首屏 */}
            <Accordion disableGutters elevation={0} sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 1 }}>
              <AccordionSummary
                expandIcon={<Typography variant="body2" color="text.secondary">展开</Typography>}
              >
                <Typography variant="body2" sx={{ fontWeight: 700 }}>
                  明细表 · 点预测 / P10 / P50 / P90 / 覆盖率（点击展开）
                </Typography>
              </AccordionSummary>
              <AccordionDetails>
                <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 1 }}>
                  下方表格是上方主图的文字出口，字段一一对应。期限单位：周。
                </Typography>
                <TableContainer>
                  <Table size="small">
                    <TableHead>
                      <TableRow>
                        <TableCell>期限（周）</TableCell>
                        <TableCell>点预测</TableCell>
                        <TableCell>P10</TableCell>
                        <TableCell>P50</TableCell>
                        <TableCell>P90</TableCell>
                        <TableCell>覆盖率</TableCell>
                        <TableCell>判定</TableCell>
                      </TableRow>
                    </TableHead>
                    <TableBody>
                      {(result?.points ?? []).map((point) => {
                        const interval = intervalByHorizon.get(point.horizon);
                        const insufficient = interval?.verdict === '证据不足';
                        const isReferencePoint = point.evidence_grade === '人工假设';
                        const refValue = referenceByHorizon.get(point.horizon)?.reference_point;
                        return (
                          <TableRow key={point.horizon}>
                            <TableCell>h={point.horizon}周</TableCell>
                            <TableCell>
                              {isReferencePoint
                                ? `参考值 ${fmt(point.point ?? refValue)}`
                                : fmt(point.point)}
                            </TableCell>
                            <TableCell>{insufficient ? '证据不足' : fmt(interval?.p10)}</TableCell>
                            <TableCell>{insufficient ? '证据不足' : fmt(interval?.p50)}</TableCell>
                            <TableCell>{insufficient ? '证据不足' : fmt(interval?.p90)}</TableCell>
                            <TableCell>{insufficient ? '不可判定' : fmt(interval?.coverage)}</TableCell>
                            <TableCell>
                              {isReferencePoint ? (
                                <Chip size="small" color="warning" label="证据不足" />
                              ) : interval ? (
                                verdictChip(interval.verdict)
                              ) : (
                                '—'
                              )}
                            </TableCell>
                          </TableRow>
                        );
                      })}
                    </TableBody>
                  </Table>
                </TableContainer>
                {result?.min_history_rejected ? (
                  <Alert severity="warning" sx={{ mt: 1 }}>
                    <Typography variant="body2" sx={{ fontWeight: 700 }}>不出图不出参考值</Typography>
                    <Typography variant="body2" sx={{ mt: 0.5 }}>
                      {result.reject_reason || '历史不足 1 个月最低门槛，不出图不出参考值。'}
                    </Typography>
                  </Alert>
                ) : isBTier ? (
                  <Alert severity="warning" sx={{ mt: 1 }}>
                    <Typography variant="body2" sx={{ fontWeight: 700 }}>
                      证据不足：以上为参考值，不作统计承诺
                    </Typography>
                    {bTierReason && (
                      <Typography variant="body2" sx={{ mt: 0.5 }}>{bTierReason}</Typography>
                    )}
                    {bTierUpgrade && (
                      <Typography variant="body2" sx={{ mt: 0.5, fontWeight: 600 }}>
                        升级条件：{bTierUpgrade}
                      </Typography>
                    )}
                  </Alert>
                ) : (result?.intervals ?? []).some((item) => item.verdict === '证据不足') ? (
                  <Alert severity="warning" sx={{ mt: 1 }}>
                    覆盖率样本不足 n&lt;400：证据不足 / 不可判定，不留数字位。
                  </Alert>
                ) : null}
              </AccordionDetails>
            </Accordion>

            {/* 技术详情折叠区：把原来铺首屏的需求分群表也收进来 */}
            {(result || backtestResult) && (
              <Accordion disableGutters elevation={0} sx={{ border: '1px solid', borderColor: 'divider', borderRadius: 1 }}>
                <AccordionSummary
                  expandIcon={<Typography variant="body2" color="text.secondary">展开</Typography>}
                >
                  <Typography variant="body2" sx={{ fontWeight: 700 }}>
                    技术详情（需求分群 / 画像指标 / 路由决策 / 层级协调 / 回测与解释输入 / 滚动回测）
                  </Typography>
                </AccordionSummary>
                <AccordionDetails>
                  <Stack spacing={2}>
                    {result && (
                      <>
                        <Section title="② 需求分群与池化">
                          <TableContainer>
                            <Table size="small">
                              <TableHead>
                                <TableRow>
                                  <TableCell>SKU</TableCell>
                                  <TableCell>群</TableCell>
                                  <TableCell>依据</TableCell>
                                  <TableCell>群因子模板</TableCell>
                                </TableRow>
                              </TableHead>
                              <TableBody>
                                {result.clusters.map((cluster) => (
                                  <TableRow key={cluster.series_id}>
                                    <TableCell>{cluster.series_id}</TableCell>
                                    <TableCell>{cluster.cluster_id}</TableCell>
                                    <TableCell>{cluster.reason}</TableCell>
                                    <TableCell>{cluster.shared_factor_set}</TableCell>
                                  </TableRow>
                                ))}
                              </TableBody>
                            </Table>
                          </TableContainer>
                        </Section>

                        <Section title="① 需求画像（16 指标）">
                          <Stack direction="row" spacing={1} sx={{ mb: 1 }}>
                            {verdictChip(result.verdict)}
                            <Chip size="small" label={`质量等级：${result.profiles[0]?.quality_grade ?? '—'}`} />
                            <Chip size="small" label="字段等级：模拟" />
                          </Stack>
                          {result.profiles[0]?.verdict === '证据不足' && (
                            <Alert severity="warning" sx={{ mb: 1 }}>
                              {result.profiles[0].reason}
                            </Alert>
                          )}
                          <TableContainer>
                            <Table size="small">
                              <TableHead>
                                <TableRow>
                                  <TableCell>指标</TableCell>
                                  <TableCell>取值</TableCell>
                                  <TableCell>证据等级</TableCell>
                                </TableRow>
                              </TableHead>
                              <TableBody>
                                {(result.profiles[0]?.metrics ?? []).map((metric) => (
                                  <TableRow key={metric.name}>
                                    <TableCell>{metric.name}</TableCell>
                                    <TableCell>{String(metric.value)}</TableCell>
                                    <TableCell>{metric.evidence_grade}</TableCell>
                                  </TableRow>
                                ))}
                              </TableBody>
                            </Table>
                          </TableContainer>
                        </Section>

                        <Section title="③ 四道闸路由决策（为什么选它 / 另外几个为什么没选）">
                          {result.routes.map((route) => (
                            <Box key={route.series_id} sx={{ mb: 2 }}>
                              <Typography variant="body2" sx={{ fontWeight: 700 }}>
                                {route.series_id} → 选中 {route.selected_model}（规则 {route.rule_version}）
                              </Typography>
                              <Typography variant="body2">{route.selected_reason}</Typography>
                              <Typography variant="caption" color="text.secondary">
                                陪练基线：{route.baseline_model}（永远参跑）
                              </Typography>
                              <TableContainer>
                                <Table size="small">
                                  <TableHead>
                                    <TableRow>
                                      <TableCell>未选模型</TableCell>
                                      <TableCell>淘汰闸位</TableCell>
                                      <TableCell>理由</TableCell>
                                    </TableRow>
                                  </TableHead>
                                  <TableBody>
                                    {route.rejected.map((item) => (
                                      <TableRow key={`${item.model}-${item.gate}`}>
                                        <TableCell>{item.model}</TableCell>
                                        <TableCell>{item.gate}</TableCell>
                                        <TableCell>{item.reason}</TableCell>
                                      </TableRow>
                                    ))}
                                  </TableBody>
                                </Table>
                              </TableContainer>
                            </Box>
                          ))}
                        </Section>

                        <Section title="⑤ 层级协调（协调前后四字段）">
                          <TableContainer>
                            <Table size="small">
                              <TableHead>
                                <TableRow>
                                  <TableCell>聚合层 before</TableCell>
                                  <TableCell>聚合层 after</TableCell>
                                  <TableCell>底层 before</TableCell>
                                  <TableCell>底层 after</TableCell>
                                  <TableCell>方法</TableCell>
                                  <TableCell>判定</TableCell>
                                </TableRow>
                              </TableHead>
                              <TableBody>
                                <TableRow>
                                  <TableCell>{fmt(result.reconciliation.agg_wape_before)}</TableCell>
                                  <TableCell>{fmt(result.reconciliation.agg_wape_after)}</TableCell>
                                  <TableCell>{fmt(result.reconciliation.base_wape_before)}</TableCell>
                                  <TableCell>{fmt(result.reconciliation.base_wape_after)}</TableCell>
                                  <TableCell>{result.reconciliation.method}</TableCell>
                                  <TableCell>{verdictChip(result.reconciliation.verdict)}</TableCell>
                                </TableRow>
                              </TableBody>
                            </Table>
                          </TableContainer>
                        </Section>

                        <Section title="⑥ 回测与 SHAP 输入准备">
                          <Typography variant="body2">
                            滚动原点：{result.backtests.origin_count} 个；执行语义：
                            {result.backtests.execution_semantics}（每个原点重训，禁止偷看未来）。
                          </Typography>
                          <Typography variant="caption" color="text.secondary">
                            插件 WAPE：
                            {Object.entries(result.backtests.wape_by_plugin)
                              .map(([name, value]) => `${name}=${fmt(value)}`)
                              .join(' ｜ ')}
                          </Typography>
                          <Box sx={{ mt: 1 }}>
                            {result.shap_inputs.map((input) => (
                              <Typography key={input.series_id} variant="caption" display="block">
                                SHAP 输入（由解释模块处理）：{input.plugin} / engine={input.engine} /
                                特征 {input.feature_names.join(', ')} / 样本 {input.sample_count}
                              </Typography>
                            ))}
                          </Box>
                          {result.degradation_events.length > 0 && (
                            <Alert severity="warning" sx={{ mt: 1 }}>
                              插件降级告警：
                              {result.degradation_events
                                .map((event) => `${event.plugin} → ${event.fallback}`)
                                .join('；')}
                            </Alert>
                          )}
                        </Section>
                      </>
                    )}

                    {backtestResult && (
                      <Section title="⑦ 滚动回测结果">
                        <Stack direction="row" spacing={1} sx={{ mb: 1 }}>
                          {verdictChip(backtestResult.verdict)}
                          <Chip
                            size="small"
                            label={`防泄漏断言：${backtestResult.leak_check_passed ? '通过' : '不通过'}`}
                          />
                        </Stack>
                        <Typography variant="body2">
                          回测边界 as_of：{backtestResult.as_of}；字段等级：{backtestResult.evidence_grade}
                        </Typography>
                        <TableContainer>
                          <Table size="small">
                            <TableHead>
                              <TableRow>
                                <TableCell>模型</TableCell>
                                <TableCell>原点数</TableCell>
                                <TableCell>执行语义</TableCell>
                              </TableRow>
                            </TableHead>
                            <TableBody>
                              {Object.entries(backtestResult.results).map(([name, value]) => (
                                <TableRow key={name}>
                                  <TableCell>{name}</TableCell>
                                  <TableCell>{value.origin_count}</TableCell>
                                  <TableCell>{value.execution_semantics}</TableCell>
                                </TableRow>
                              ))}
                            </TableBody>
                          </Table>
                        </TableContainer>
                      </Section>
                    )}
                  </Stack>
                </AccordionDetails>
              </Accordion>
            )}
          </Stack>
        )}

        {tab === 1 && (
          <Stack spacing={2}>
            <Alert severity="info">
              事件日历可录入与审批事件；当前演示数据为空，知识时间可随时指定。
            </Alert>
            <EventCalendar events={events} asOf={eventAsOf} onAsOfChange={setEventAsOf} />
            <EventCreateForm apiBase="" />
            <ApprovalPanel apiBase="" />
          </Stack>
        )}

        {tab === 2 && (
          <Stack spacing={2}>
            <Alert severity="info">
              AI 建议正在建设中，即将上线。上线后你可以在这里查看系统给出的建议、记录反馈，
              并对建议做确认或驳回（驳回需填写理由）。当前暂无可用的操作入口。
            </Alert>
            <MuiTooltip title="即将上线，暂不可用" placement="top">
              <span>
                <Button variant="outlined" disabled>查看 AI 建议</Button>
              </span>
            </MuiTooltip>
          </Stack>
        )}
      </Box>
    </Box>
  );
}
