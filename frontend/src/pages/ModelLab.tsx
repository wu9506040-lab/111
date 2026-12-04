import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  MenuItem,
  Paper,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import {
  asArray,
  asNumber,
  asRecord,
  asString,
  AttributionToExperiment,
  EvidenceGradeTag,
  Layer1Arithmetic,
  Layer2Contribution,
  Layer3EventCard,
  Layer4Counterfactual,
} from '../components/explanation';
import type {
  Envelope,
  ExplanationBundle,
  ExplanationLayer,
  ForecastData,
} from '../components/explanation';
import { useForecastContext } from '../store/forecastContext';
import { useSearchParams } from 'react-router-dom';
import SourceDetails from '../components/forecast/SourceDetails';
import type { EnrichedReference, ReferenceTier } from '../components/forecast/referenceTypes';

/** R2-T04 界面验收契约 mock：非真实预测输出，仅用于逐条验界面；真对接留到 T99。 */
const R2T04_B_REFERENCE: EnrichedReference = {
  series_id: '新品-家用清洁液',
  reference_point: 1280,
  reason:
    '这个商品自身历史还短，借了同类成熟商品在同一个生命周期阶段的销售走势，再按相似度加权折算，得到一个参考数；不是统计区间，也不作承诺。',
  upgrade_condition: '攒够 52 周历史 + 400 个样本，升为正式区间。',
  evidence_grade: 'B档参考',
  own_credibility: '自身可信度偏低：历史尚未攒够，先按参考值谨慎使用。',
  source_note: {
    similar_items: ['成熟品-洗衣液（相似度 0.87）', '成熟品-洗洁精（相似度 0.81）'],
    similarity_basis: {
      生命周期阶段: '同处上市爬坡期',
      品类: '同属家庭清洁',
      价格带: '同一价格带',
      属性: '包装规格与渠道一致',
    },
    borrowed_interval: ['上市后第 1–4 周', '上市后第 5–8 周'],
    synthesis_method: '按相似度加权，取同生命周期阶段历史窗口合成缺失周期，取自真实模型输出。',
    source_grade: '来源等级：相似品借历史（相似度门槛为经验值，按品类可覆盖）',
  },
  convergence: {
    source_mark: '借历史',
    steps: [
      { step: 1, borrow_weight: 0.8, own_weight: 0.2 },
      {
        step: 2,
        borrow_weight: 0.6,
        own_weight: 0.4,
        threshold_note: '来源从借历史切为自身实证：自身样本达到门槛',
      },
      { step: 3, borrow_weight: 0.4, own_weight: 0.6 },
    ],
    threshold_note:
      '自身样本达到门槛，来源从借历史切为自身实证；切换前后两条点标为同一参考值水印，不是销量突变。',
  },
};

interface RecentRun {
  run_id: string;
  created_at: string;
  series_id: string;
  as_of: string;
  verdict: string;
}

function isEnvelope(value: unknown): value is Envelope<ForecastData> {
  const row = asRecord(value);
  return typeof row.code === 'string' && 'data' in row;
}

function recentRunOf(value: unknown): RecentRun | null {
  const row = asRecord(value);
  const runId = asString(row.run_id);
  if (!runId) return null;
  return {
    run_id: runId,
    created_at: asString(row.created_at),
    series_id: asString(row.series_id) || '未知范围',
    as_of: asString(row.as_of),
    verdict: asString(row.verdict),
  };
}

/** 下拉选项只显示时间与范围，不显示裸 run_id（run_id 只存 value）。 */
function recentLabel(run: RecentRun): string {
  const when = run.created_at.replace('T', ' ').slice(0, 19) || '时间未知';
  return `${when} · ${run.series_id}`;
}

/** 摘要只从 bundle 真实内容推导；没有明确结论就诚实标注，不编造。 */
function explanationSummary(bundle: ExplanationBundle): string {
  const layers: ExplanationLayer[] = bundle.explanation?.layers ?? [];
  const layer2 = layers.find((layer) => layer.layer === 2);
  const contributions = asArray(asRecord(layer2?.content).contributions);
  let top: { feature: string; value: number } | null = null;
  for (const item of contributions) {
    const row = asRecord(item);
    const feature = asString(row.feature);
    const value = asNumber(row.value);
    if (feature && value !== null && (top === null || Math.abs(value) > Math.abs(top.value))) {
      top = { feature, value };
    }
  }
  if (top) {
    return `本次解释的主要模型归因是「${top.feature}」（模型归因，观察性估计，非因果）。`;
  }
  const layer3 = layers.find((layer) => layer.layer === 3);
  const cards = asArray(asRecord(layer3?.content).cards);
  const primary = asString(asRecord(cards[0]).primary);
  if (primary) {
    return `本次解释的主要线索是「${primary}」（观察性归因，非因果）。`;
  }
  const layer1 = layers.find((layer) => layer.layer === 1);
  const identityError = asNumber(asRecord(layer1?.content).identity_error);
  if (identityError !== null) {
    return `算术分解恒等式误差为 ${identityError}；证据不足以给出单一主因。`;
  }
  return '证据不足以给出单一主因；下方四层明细仅展示本次可得的证据。';
}

const COUNTERFACTUAL_FALLBACK = {
  scenario: '如果关键事件未发生本来会是多少',
  answer: '证据不足 / 情景假设',
  evidence_level: '证据不足',
  evidence_grade: '证据不足',
  interval: null,
  has_numeric: false,
  note: '没有对照实验或明确识别假设，不给数字',
};

/** detail 未携带解释包时，按诚实口径构造占位层：不伪造贡献数字、不伪造冻结时间。 */
function fallbackExplanation(data: ForecastData): ExplanationBundle {
  const sampleCount = data.shap_inputs[0]?.sample_count ?? 0;
  const layers: ExplanationLayer[] = [
    {
      layer: 1,
      name: '算术分解',
      content: {
        identity_error: null,
        note: '证据不足 / 降级：detail 未返回同批次算术分解分量，不显示数字位',
      },
      evidence_level: '证据不足',
      disclaimer: '恒等式不适用',
    },
    {
      layer: 2,
      name: '模型归因',
      content: {
        engine: 'insufficient_evidence',
        is_shap: false,
        base_value: null,
        contributions: [],
        sample_count: sampleCount,
        top_features: data.shap_inputs[0]?.feature_names ?? [],
        note: 'detail 只含特征名与样本数，不含对齐矩阵，无法计算贡献份额；引擎未标注为 TreeSHAP',
      },
      evidence_level: '证据不足',
      disclaimer: '模型归因，非因果',
    },
    {
      layer: 3,
      name: '事件归因卡',
      content: {
        cards: [],
        count: 0,
        note: '本批次 detail 未携带事件时间线，不出归因卡',
      },
      evidence_level: '观察性（非实验）',
      disclaimer: '观察性（非实验），模型归因，非因果',
    },
    {
      layer: 4,
      name: '反事实',
      content: COUNTERFACTUAL_FALLBACK,
      evidence_level: '证据不足',
      disclaimer: '情景假设，不给点估计',
    },
  ];
  return {
    run_id: data.run_id,
    model_version: data.shap_inputs[0]?.plugin ?? '未标注',
    snapshot_id: '未随 detail 返回',
    as_of: data.as_of,
    explanation: {
      layers,
      evidence_level: '证据不足',
      frozen_at: '未随 detail 返回',
      engine: 'insufficient_evidence',
      causal_violations: 0,
    },
    evidence_level: '证据不足',
    engine: 'insufficient_evidence',
    frozen_at: '未随 detail 返回',
    evidence_grade: '证据不足',
  };
}

export default function ModelLab() {
  // 统一从 URL 上下文读取，刷新 / 分享可直接复现，不靠组件局部快照。
  const { runId: urlRunId, asOf: urlAsOf, syncContext } = useForecastContext();
  // 列表接口的必填查询参数：仅满足接口契约，不参与数据过滤、不预填到用户输入框。
  const [recentQueryAsOf] = useState(() => urlAsOf || new Date().toISOString());

  const [runId, setRunId] = useState(urlRunId);
  const [asOf, setAsOf] = useState(urlAsOf); // 高级手填入口必填，无默认值
  const [data, setData] = useState<ForecastData | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [showExperimentGuide, setShowExperimentGuide] = useState(false);
  const [recentRuns, setRecentRuns] = useState<RecentRun[]>([]);
  const [selectedRunId, setSelectedRunId] = useState('');
  const [recentLoading, setRecentLoading] = useState(false);
  const [recentError, setRecentError] = useState('');
  const autoLoaded = useRef(false);
  // URL 即状态：三档来源展示由 query 决定，刷新与分享可复现。
  const [r2tierParams, setR2tierParams] = useSearchParams();
  const rawTier = r2tierParams.get('r2tier');
  const r2tier: ReferenceTier = rawTier === 'A' || rawTier === 'C' ? rawTier : 'B';

  const loadRun = useCallback(async (targetRunId: string, targetAsOf: string) => {
    if (!targetRunId.trim() || !targetAsOf.trim()) {
      setError('run_id 与 as_of 必填；as_of 无默认值，请手动输入 ISO 8601 UTC 时间');
      return;
    }
    setLoading(true);
    setError('');
    try {
      const response = await fetch(
        `/v1/forecast/${encodeURIComponent(targetRunId)}/detail?as_of=${encodeURIComponent(targetAsOf)}`
      );
      const json: unknown = await response.json();
      if (!isEnvelope(json)) {
        throw new Error('响应不符合 {code,data,message} 统一格式');
      }
      if (json.code !== 'OK') {
        throw new Error(json.message || json.code);
      }
      setData(json.data);
      setShowExperimentGuide(false);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : '解释加载失败');
    } finally {
      setLoading(false);
    }
  }, []);

  // ① URL 深链：预测页「查看解释」带 run_id + as_of 过来，自动加载、不手填 ID。
  useEffect(() => {
    if (autoLoaded.current || !urlRunId || !urlAsOf) return;
    autoLoaded.current = true;
    void loadRun(urlRunId, urlAsOf);
  }, [loadRun, urlAsOf, urlRunId]);

  // ② 最近预测下拉：只读列表，选中后自动带出 as_of 并加载。
  useEffect(() => {
    let cancelled = false;
    async function loadRecent() {
      setRecentLoading(true);
      setRecentError('');
      try {
        const response = await fetch(
          `/v1/forecast/recent?as_of=${encodeURIComponent(recentQueryAsOf)}&limit=10`
        );
        const json: unknown = await response.json();
        if (!isEnvelope(json)) {
          throw new Error('响应不符合 {code,data,message} 统一格式');
        }
        if (json.code !== 'OK') {
          throw new Error(json.message || json.code);
        }
        const rows = asArray(asRecord(json.data).runs)
          .map(recentRunOf)
          .filter((row): row is RecentRun => row !== null);
        if (!cancelled) setRecentRuns(rows);
      } catch (caught) {
        if (!cancelled) {
          setRecentError(caught instanceof Error ? caught.message : '最近预测加载失败');
        }
      } finally {
        if (!cancelled) setRecentLoading(false);
      }
    }
    void loadRecent();
    return () => {
      cancelled = true;
    };
  }, [recentQueryAsOf]);

  const bundle = useMemo(
    () => (data === null ? null : (data.explanation ?? fallbackExplanation(data))),
    [data]
  );
  const layers = bundle?.explanation.layers ?? [];
  const summary = useMemo(() => (bundle === null ? '' : explanationSummary(bundle)), [bundle]);

  function selectRun(runIdFromList: string) {
    setSelectedRunId(runIdFromList);
    const row = recentRuns.find((item) => item.run_id === runIdFromList);
    if (!row) return;
    setRunId(row.run_id);
    setAsOf(row.as_of); // as_of 自动带出，不让用户再填
    syncContext({ run_id: row.run_id, as_of: row.as_of }); // 刷新后仍停在同一个 run
    void loadRun(row.run_id, row.as_of);
  }

  return (
    <Stack spacing={3}>
      <Paper variant="outlined" sx={{ p: 3 }}>
        <Typography variant="h5" gutterBottom>
          模型实验室 · 解释区
        </Typography>
        <Typography variant="body2" color="text.secondary">
          解释绑定同一个预测 run。选择一次预测即可查看四层解释，无需手填任何 ID。
        </Typography>

        <Box sx={{ mt: 2 }}>
          <TextField
            select
            fullWidth
            size="small"
            label="最近预测（时间 · 商品/范围）"
            value={selectedRunId}
            disabled={recentLoading || recentRuns.length === 0}
            onChange={(event) => selectRun(event.target.value)}
            helperText={
              recentLoading
                ? '正在读取最近预测…'
                : recentRuns.length === 0
                  ? '暂无可展示的预测记录，请先到预测工作台跑一次预测'
                  : '选择后自动带出知识时间并加载解释'
            }
          >
            {recentRuns.map((row) => (
              <MenuItem key={row.run_id} value={row.run_id}>
                {recentLabel(row)}
              </MenuItem>
            ))}
          </TextField>
          {recentError && (
            <Alert severity="warning" sx={{ mt: 1 }}>
              最近预测列表读取失败：{recentError}
            </Alert>
          )}
        </Box>

        {/* ③ 高级入口：手填 ID 保留，但默认折叠，不占首屏。 */}
        <Accordion
          disableGutters
          elevation={0}
          sx={{ mt: 2, border: '1px solid', borderColor: 'divider' }}
        >
          <AccordionSummary expandIcon={<span aria-hidden="true">▾</span>}>
            <Typography variant="body2">高级手动输入（run_id + as_of）</Typography>
          </AccordionSummary>
          <AccordionDetails>
            <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
              <TextField
                label="forecast_run ID"
                value={runId}
                onChange={(event) => setRunId(event.target.value)}
                placeholder="例如 8f14e45f..."
                fullWidth
              />
              <TextField
                label="as_of（必填，无默认值）"
                value={asOf}
                onChange={(event) => setAsOf(event.target.value)}
                placeholder="2026-12-01T00:00:00Z"
                fullWidth
              />
              <Button
                variant="contained"
                onClick={() => {
                  syncContext({ run_id: runId, as_of: asOf });
                  void loadRun(runId, asOf);
                }}
                disabled={loading}
              >
                {loading ? <CircularProgress size={20} /> : '加载解释'}
              </Button>
            </Stack>
          </AccordionDetails>
        </Accordion>
        {error && (
          <Alert severity="error" sx={{ mt: 2 }}>
            {error}
          </Alert>
        )}
      </Paper>

      {bundle !== null && (
        <Paper variant="outlined" sx={{ p: 3 }}>
          <Typography variant="h6" gutterBottom>
            解释摘要
          </Typography>
          <Alert
            severity={summary.startsWith('证据不足') ? 'warning' : 'info'}
            sx={{ mb: 2 }}
          >
            {summary}
          </Alert>
          <Stack direction="row" spacing={1} flexWrap="wrap" sx={{ mb: 2 }}>
            <Chip size="small" label={`run_id：${bundle.run_id}`} />
            <Chip size="small" label={`as_of：${bundle.as_of}`} />
            <Chip size="small" label={`引擎：${bundle.engine}`} color="warning" />
            <Chip size="small" label={`冻结：${bundle.frozen_at}`} />
            <Chip
              size="small"
              label={`因果违规：${bundle.explanation.causal_violations}`}
              color={bundle.explanation.causal_violations === 0 ? 'success' : 'error'}
            />
            <EvidenceGradeTag grade={data?.evidence_grade ?? bundle.evidence_grade} />
          </Stack>
          <Accordion
            defaultExpanded
            disableGutters
            elevation={0}
            sx={{ border: '1px solid', borderColor: 'divider' }}
          >
            <AccordionSummary expandIcon={<span aria-hidden="true">▾</span>}>
              <Typography variant="body2">
                四层明细（算术分解 / 模型归因 / 事件归因 / 反事实）
              </Typography>
            </AccordionSummary>
            <AccordionDetails>
              <Stack spacing={2}>
                {layers.map((layer) => {
                  if (layer.layer === 1) {
                    return (
                      <Layer1Arithmetic
                        key={layer.layer}
                        content={asRecord(layer.content)}
                        evidenceLevel={layer.evidence_level}
                      />
                    );
                  }
                  if (layer.layer === 2) {
                    return (
                      <Layer2Contribution key={layer.layer} content={asRecord(layer.content)} />
                    );
                  }
                  if (layer.layer === 3) {
                    return (
                      <Layer3EventCard key={layer.layer} content={asRecord(layer.content)} />
                    );
                  }
                  if (layer.layer === 4) {
                    return (
                      <Layer4Counterfactual key={layer.layer} content={asRecord(layer.content)} />
                    );
                  }
                  return null;
                })}
                <AttributionToExperiment
                  runId={bundle.run_id}
                  expanded={showExperimentGuide}
                  onToggle={() => setShowExperimentGuide((value) => !value)}
                />
              </Stack>
            </AccordionDetails>
          </Accordion>
          <Box sx={{ mt: 2 }}>
            <Typography variant="caption" color="text.secondary">
              四层解释随预测一次返回；快照 {bundle.snapshot_id} · 模型 {bundle.model_version} ·
              证据等级 {bundle.explanation.evidence_level}
            </Typography>
          </Box>
        </Paper>
      )}

      <Paper variant="outlined" sx={{ p: 3 }} data-testid="r2t04-mock-section">
        <Typography variant="h6" gutterBottom>
          来源标注与三档文案（界面验收 mock）
        </Typography>
        <Typography variant="caption" color="text.secondary">
          以下数据为界面验收契约 mock，非真实预测输出；后端对接留到集成验收。
        </Typography>
        <Stack direction="row" spacing={1} sx={{ my: 2 }}>
          {(['A', 'B', 'C'] as const).map((item) => (
            <Button
              key={item}
              size="small"
              variant={r2tier === item ? 'contained' : 'outlined'}
              onClick={() => {
                const next = new URLSearchParams(r2tierParams);
                next.set('r2tier', item);
                setR2tierParams(next);
              }}
              data-testid={`r2tier-switch-${item}`}
            >
              {item} 档
            </Button>
          ))}
        </Stack>
        <SourceDetails
          tier={r2tier}
          reference={r2tier === 'B' ? R2T04_B_REFERENCE : null}
          formal_interval={r2tier === 'A' ? '下月预计 1,180 ~ 1,420 箱（正式区间）' : undefined}
          min_history_rejected={r2tier === 'C'}
          import_stage={r2tier === 'B'}
        />
      </Paper>
    </Stack>
  );
}
