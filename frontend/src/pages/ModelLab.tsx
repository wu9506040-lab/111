import { useCallback, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Paper,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import {
  asRecord,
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

function isEnvelope(value: unknown): value is Envelope<ForecastData> {
  const row = asRecord(value);
  return typeof row.code === 'string' && 'data' in row;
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
  const [runId, setRunId] = useState('');
  const [asOf, setAsOf] = useState(''); // 必填且无默认值（W1）
  const [data, setData] = useState<ForecastData | null>(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [showExperimentGuide, setShowExperimentGuide] = useState(false);

  const load = useCallback(async () => {
    if (!runId.trim() || !asOf.trim()) {
      setError('run_id 与 as_of 必填；as_of 无默认值，请手动输入 ISO 8601 UTC 时间');
      return;
    }
    setLoading(true);
    setError('');
    try {
      const response = await fetch(
        `/v1/forecast/${encodeURIComponent(runId)}/detail?as_of=${encodeURIComponent(asOf)}`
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
  }, [runId, asOf]);

  const bundle = data === null ? null : (data.explanation ?? fallbackExplanation(data));
  const layers = bundle?.explanation.layers ?? [];

  return (
    <Stack spacing={3}>
      <Paper variant="outlined" sx={{ p: 3 }}>
        <Typography variant="h5" gutterBottom>
          模型实验室 · 解释区
        </Typography>
        <Typography variant="body2" color="text.secondary" gutterBottom>
          解释绑定同一个 forecast_run，随预测结果展示；不独立导航、不算 ROI、不出净损益排名。
        </Typography>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} sx={{ mt: 2 }}>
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
          <Button variant="contained" onClick={() => void load()} disabled={loading}>
            {loading ? <CircularProgress size={20} /> : '加载解释'}
          </Button>
        </Stack>
        {error && (
          <Alert severity="error" sx={{ mt: 2 }}>
            {error}
          </Alert>
        )}
      </Paper>

      {bundle !== null && (
        <Paper variant="outlined" sx={{ p: 3 }}>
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
                return <Layer2Contribution key={layer.layer} content={asRecord(layer.content)} />;
              }
              if (layer.layer === 3) {
                return <Layer3EventCard key={layer.layer} content={asRecord(layer.content)} />;
              }
              if (layer.layer === 4) {
                return <Layer4Counterfactual key={layer.layer} content={asRecord(layer.content)} />;
              }
              return null;
            })}
            <AttributionToExperiment
              runId={bundle.run_id}
              expanded={showExperimentGuide}
              onToggle={() => setShowExperimentGuide((value) => !value)}
            />
          </Stack>
          <Box sx={{ mt: 2 }}>
            <Typography variant="caption" color="text.secondary">
              四层解释随预测一次返回；快照 {bundle.snapshot_id} · 模型 {bundle.model_version} ·
              证据等级 {bundle.explanation.evidence_level}
            </Typography>
          </Box>
        </Paper>
      )}
    </Stack>
  );
}
