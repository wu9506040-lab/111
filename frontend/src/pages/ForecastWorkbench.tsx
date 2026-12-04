import { useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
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
  Typography,
} from '@mui/material';
import {
  ApprovalPanel,
  EventCalendar,
  EventCreateForm,
  type EventRow,
} from '../components/events';
import {
  SuggestionInbox,
  type FeedbackItem,
  type NegativeExample,
  type StateEvent,
  type Suggestion,
} from '../components/ai';
import {
  ForecastFanChart,
  type FanObservation,
  type FanReference,
} from '../components/forecast';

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

const DAY_MS = 86_400_000;

/**
 * M1 临时演示输入：全部为模拟字段，将来整体替换真实企业数据。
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

function toIso(date: string): string {
  return `${date}T00:00:00Z`;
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
  // as_of 选择器无默认值、不预填日期（《架构与编码约定》§3.3 承重墙）。
  const [asOf, setAsOf] = useState('');
  const [backtestOrigin, setBacktestOrigin] = useState('');
  const [seriesId, setSeriesId] = useState('SKU-DEMO-01');
  const [demoDays, setDemoDays] = useState('400');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [result, setResult] = useState<ForecastData | null>(null);
  const [backtestResult, setBacktestResult] = useState<BacktestData | null>(null);

  const [tab, setTab] = useState(0);
  // M2 事件日历：as_of 无默认值；事件清单待接入真实后端，当前为空占位。
  const [eventAsOf, setEventAsOf] = useState('');
  const [events] = useState<EventRow[]>([]);
  // M2 AI 建议箱：建议 / 轨迹 / 反馈均待接入真实数据，当前为空占位。
  const [suggestions] = useState<Suggestion[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [history] = useState<StateEvent[]>([]);
  const [feedback] = useState<FeedbackItem[]>([]);
  const [negativeExamples] = useState<NegativeExample[]>([]);

  // 审核动作演示占位：不伪造确认 / 驳回 / 撤销结果，不调用任何写接口。
  function notConnected(): void {
    // 待接入真实 AI 建议审核后端。
  }

  const asOfIso = asOf ? toIso(asOf) : '';
  const canSubmit = asOfIso.length > 0 && !loading;
  const days = Math.max(1, Number(demoDays) || 400);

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

  async function fetchDetail<T>(path: string, boundary: string): Promise<T> {
    const response = await fetch(`${path}?as_of=${encodeURIComponent(boundary)}`);
    const envelope = (await response.json()) as Envelope<T>;
    if (envelope.code !== 'OK') {
      throw new Error(envelope.message || '查询结果失败');
    }
    return envelope.data;
  }

  async function generate() {
    setLoading(true);
    setError('');
    try {
      const runId = await postRun('/v1/forecast/runs', asOfIso);
      let data = await fetchDetail<ForecastData>(`/v1/forecast/${runId}/detail`, asOfIso);
      if (!data.points) {
        await new Promise((resolve) => setTimeout(resolve, 300));
        data = await fetchDetail<ForecastData>(`/v1/forecast/${runId}/detail`, asOfIso);
      }
      setResult(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : '请求失败');
    } finally {
      setLoading(false);
    }
  }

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

  return (
    <Stack spacing={2}>
      <Tabs
        value={tab}
        onChange={(_event, value) => setTab(Number(value))}
        sx={{ borderBottom: 1, borderColor: 'divider' }}
      >
        <Tab label="预测（M1）" />
        <Tab label="事件日历（M2）" />
        <Tab label="AI 建议箱（M2）" />
      </Tabs>

      {tab === 0 && (
        <>
      <Paper variant="outlined" sx={{ p: 3 }}>
        <Typography variant="h5" gutterBottom>
          预测工作台
        </Typography>
        <Typography variant="body2" color="text.secondary" gutterBottom>
          画像 → 分群 → 四道闸路由 → 组合 / 区间 → 回测。当前数据为临时模拟输入，将来整体替换真实企业数据。
        </Typography>

        {!asOfIso && (
          <Alert severity="warning" sx={{ mt: 2 }}>
            as_of 必填无默认值：未选择知识边界时不允许提交（防泄漏承重墙）。
          </Alert>
        )}
        {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}

        <Box sx={{ display: 'flex', gap: 2, flexWrap: 'wrap', mt: 2 }}>
          <TextField
            label="as_of（知识时间，必填）"
            type="date"
            value={asOf}
            onChange={(event) => setAsOf(event.target.value)}
            size="small"
            helperText="无默认值、不预填日期"
            InputLabelProps={{ shrink: true }}
            sx={{ minWidth: 260 }}
          />
          <TextField
            label="回测起点 as_of（无默认值）"
            type="date"
            value={backtestOrigin}
            onChange={(event) => setBacktestOrigin(event.target.value)}
            size="small"
            helperText="留空则使用上面的 as_of"
            InputLabelProps={{ shrink: true }}
            sx={{ minWidth: 260 }}
          />
          <TextField
            label="演示序列天数"
            type="number"
            value={demoDays}
            onChange={(event) => setDemoDays(event.target.value)}
            size="small"
            helperText="n<400 触发证据不足（临时输入）"
            sx={{ width: 180 }}
          />
          <TextField
            label="SKU"
            value={seriesId}
            onChange={(event) => setSeriesId(event.target.value)}
            size="small"
            sx={{ width: 180 }}
          />
        </Box>

        <Stack direction="row" spacing={1} sx={{ mt: 2 }}>
          <Button variant="contained" onClick={generate} disabled={!canSubmit}>
            {loading ? <CircularProgress size={20} /> : '生成预测'}
          </Button>
          <Button variant="outlined" onClick={runBacktest} disabled={!canSubmit}>
            滚动回测（12 原点）
          </Button>
        </Stack>
      </Paper>

      {result && (
        <>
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

          <Section title="④ 点预测与概率区间（P10 / P50 / P90 / 覆盖率）">
            <ForecastFanChart
              asOf={result.as_of}
              horizons={result.horizons}
              points={result.points}
              intervals={result.intervals}
              visibleObservations={result.visible_observations ?? []}
              references={result.references ?? []}
              minHistoryRejected={result.min_history_rejected ?? false}
              rejectReason={result.reject_reason ?? ''}
            />
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 1 }}>
              下方表格是这张图的文字出口，字段一一对应。
            </Typography>
            <TableContainer>
              <Table size="small">
                <TableHead>
                  <TableRow>
                    <TableCell>期限</TableCell>
                    <TableCell>点预测</TableCell>
                    <TableCell>P10</TableCell>
                    <TableCell>P50</TableCell>
                    <TableCell>P90</TableCell>
                    <TableCell>覆盖率</TableCell>
                    <TableCell>判定</TableCell>
                  </TableRow>
                </TableHead>
                <TableBody>
                  {result.points.map((point) => {
                    const interval = intervalByHorizon.get(point.horizon);
                    const insufficient = interval?.verdict === '证据不足';
                    return (
                      <TableRow key={point.horizon}>
                        <TableCell>h={point.horizon}</TableCell>
                        <TableCell>{fmt(point.point)}</TableCell>
                        <TableCell>{insufficient ? '证据不足' : fmt(interval?.p10)}</TableCell>
                        <TableCell>{insufficient ? '证据不足' : fmt(interval?.p50)}</TableCell>
                        <TableCell>{insufficient ? '证据不足' : fmt(interval?.p90)}</TableCell>
                        <TableCell>{insufficient ? '不可判定' : fmt(interval?.coverage)}</TableCell>
                        <TableCell>{interval ? verdictChip(interval.verdict) : '—'}</TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </TableContainer>
            {result.intervals.some((item) => item.verdict === '证据不足') && (
              <Alert severity="warning" sx={{ mt: 1 }}>
                覆盖率样本不足 n&lt;400：证据不足 / 不可判定，不留数字位。
              </Alert>
            )}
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
                  SHAP 输入（由 T04 做解释）：{input.plugin} / engine={input.engine} /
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
        </>
      )}

      {tab === 1 && (
        <Stack spacing={2}>
          <Alert severity="info">
            M2 事件日历组件已接入；事件清单待接入真实数据（当前为空占位），
            事件 as_of 无默认值、不预填。录入 / 审批面板走同源相对路径 /v1（apiBase 留空）。
          </Alert>
          <EventCalendar
            events={events}
            asOf={eventAsOf}
            onAsOfChange={setEventAsOf}
          />
          <EventCreateForm apiBase="" />
          <ApprovalPanel apiBase="" />
        </Stack>
      )}

      {tab === 2 && (
        <Stack spacing={2}>
          <Alert severity="info">
            M2 AI 建议箱已接入：SuggestionInbox 统一编排 SuggestionBadge / ReviewThreeChecks /
            FeedbackLoopPanel 三个内部子组件（组件实现未改）。建议、状态轨迹、驳回反馈均待接入真实数据，
            审核动作当前为演示占位，不执行任何写操作。
          </Alert>
          <SuggestionInbox
            suggestions={suggestions}
            selectedId={selectedId}
            history={history}
            feedback={feedback}
            negativeExamples={negativeExamples}
            canConfirm={false}
            onSelect={setSelectedId}
            onConfirm={notConnected}
            onReject={notConnected}
            onRevoke={notConnected}
          />
        </Stack>
      )}
    </Stack>
  );
}
