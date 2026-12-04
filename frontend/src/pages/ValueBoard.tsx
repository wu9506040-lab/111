// F-T04 价值看板：三组 Before-After 图表，数字全部来自后端接口。
// 演示数据带水印；成对的 Before/After 缺一则不渲染该指标；只展示指标变化。

import { useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Grid,
  Paper,
  Stack,
  Typography,
} from '@mui/material';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  LabelList,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  fetchValueMetrics,
  type ActualBasisTriple,
  type ValueMetric,
  type ValueMetricsData,
} from '../api/valueProof';

const DEMO_TENANT_ID = 'tenant-e2e-demo';
const LOCATION_ID = 'LOC-274';

function toIso(local: string): string | null {
  if (!local) return null;
  const date = new Date(local);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

function num(value: number | null, unit: string): string {
  if (value === null || !Number.isFinite(value)) return '不可计算';
  return `${value.toFixed(2)}${unit}`;
}

function basisText(basis: ActualBasisTriple): string {
  const strict = basis.strict.coverage_rate;
  const pollution = basis.full.pollution_rate;
  return [
    `严格 覆盖率 ${strict === null ? '不可计算' : `${(strict * 100).toFixed(1)}%`}`,
    `还原 区间 ${basis.restored.error_interval ? basis.restored.error_interval.map((v) => v.toFixed(1)).join(' – ') : '不可计算'}`,
    `全量 污染率 ${pollution === null ? '不可计算' : `${(pollution * 100).toFixed(1)}%`}`,
  ].join(' · ');
}

function MetricCard({ metric }: { metric: ValueMetric }) {
  const missing = metric.verdict !== '通过'
    || metric.before_value === null
    || metric.after_value === null;

  return (
    <Grid item xs={12} md={4}>
      <Paper variant="outlined" sx={{ p: 2, height: '100%' }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
          {metric.metric_type}
        </Typography>

        {missing ? (
          <Box sx={{ mt: 2 }}>
            <Alert severity="info">
              证据不足：不渲染该指标
            </Alert>
            <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
              {metric.reason || 'Before/After 缺一或口径不齐全，不造差值'}
            </Typography>
          </Box>
        ) : (
          <>
            <Box sx={{ height: 220, mt: 1 }}>
              <ResponsiveContainer width="100%" height="100%">
                <BarChart
                  data={[
                    { name: 'Before', value: metric.before_value },
                    { name: 'After', value: metric.after_value },
                  ]}
                  margin={{ top: 18, right: 12, left: 4, bottom: 4 }}
                >
                  <CartesianGrid strokeDasharray="3 3" vertical={false} />
                  <XAxis dataKey="name" />
                  <YAxis domain={['auto', 'auto']} width={46} />
                  <Tooltip formatter={(value: number) => num(value, metric.unit)} />
                  <Bar dataKey="value" name={metric.unit} radius={[4, 4, 0, 0]}>
                    <Cell fill="#90a4ae" />
                    <Cell fill="#1565c0" />
                    <LabelList
                      dataKey="value"
                      position="top"
                      formatter={(value: number) => value.toFixed(2)}
                    />
                  </Bar>
                </BarChart>
              </ResponsiveContainer>
            </Box>

            <Stack direction="row" spacing={1} sx={{ mt: 1, flexWrap: 'wrap', gap: 1 }}>
              <Chip size="small" variant="outlined" label={`Before ${num(metric.before_value, metric.unit)}`} />
              <Chip size="small" color="primary" label={`After ${num(metric.after_value, metric.unit)}`} />
              <Chip
                size="small"
                variant="outlined"
                label={`变化 ${metric.change_pct === null ? '不可计算' : `${metric.change_pct > 0 ? '+' : ''}${metric.change_pct.toFixed(2)}%`}`}
              />
            </Stack>

            {metric.actual_basis && (
              <Box sx={{ mt: 2 }}>
                <Typography variant="caption" color="text.secondary" display="block">
                  三口径同屏 · Before 值
                </Typography>
                <Typography variant="caption" display="block" sx={{ mt: 0.5 }}>
                  {basisText(metric.actual_basis)}
                </Typography>
                <Typography variant="caption" color="text.secondary" display="block">
                  {metric.actual_basis.disclaimer}
                </Typography>
              </Box>
            )}
          </>
        )}
      </Paper>
    </Grid>
  );
}

export default function ValueBoard() {
  const [asOf, setAsOf] = useState('');
  const [data, setData] = useState<ValueMetricsData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function load() {
    const iso = toIso(asOf);
    if (!iso) {
      setError('请先选一个统计时点。系统不预填默认日期，必须手动选择。');
      return;
    }
    setLoading(true);
    setError(null);
    setData(null);
    try {
      const envelope = await fetchValueMetrics(iso, DEMO_TENANT_ID, LOCATION_ID);
      setData(envelope.data);
    } catch (e) {
      setError(`取指标失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setLoading(false);
    }
  }

  return (
    <Box>
      <Typography variant="h5" sx={{ fontWeight: 700, mb: 1 }}>
        价值看板
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        库存周转天数、现货满足率与缺货率的 Before-After 对照。只展示指标变化，不给收益类结论。
      </Typography>

      <Alert severity="warning" sx={{ mb: 2 }}>
        演示数据 · 非真实客户结果。After 为按补货建议模拟的水位，不冒充实测。
      </Alert>

      <Paper variant="outlined" sx={{ p: 2, mb: 2 }}>
        <Typography variant="subtitle2" sx={{ mb: 1 }}>
          先选一个统计时点，系统只展示那时已经知道的数据；日期不预填默认值。
        </Typography>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} alignItems={{ sm: 'flex-end' }}>
          <label>
            <Typography variant="caption" display="block" sx={{ mb: 0.5 }}>
              统计时点（必填）
            </Typography>
            <input
              type="datetime-local"
              value={asOf}
              onChange={(event) => setAsOf(event.target.value)}
              aria-label="统计时点"
              style={{ padding: '8px', fontSize: '0.95rem' }}
            />
          </label>
          <Button
            variant="contained"
            onClick={load}
            disabled={loading || !asOf}
            sx={{ height: 38 }}
          >
            {loading ? '计算中…' : '查看指标'}
          </Button>
          {loading && <CircularProgress size={24} />}
        </Stack>
      </Paper>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      {data && (
        <>
          <Stack direction="row" spacing={1} sx={{ mb: 2, flexWrap: 'wrap', gap: 1 }}>
            <Chip size="small" label={`时点 ${data.as_of}`} />
            <Chip size="small" label={`范围 ${data.scope}`} />
            <Chip size="small" label={`${data.sku_count} 个 SKU · ${data.observed_days} 天`} />
            <Chip size="small" variant="outlined" label={`证据等级 ${data.evidence_grade}`} />
            {data.simulation_flag && <Chip size="small" color="warning" label="演示数据" />}
          </Stack>

          <Grid container spacing={2}>
            {data.metrics.map((metric) => (
              <MetricCard key={metric.metric_type} metric={metric} />
            ))}
          </Grid>

          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 2 }}>
            {data.disclaimer}
          </Typography>
        </>
      )}
    </Box>
  );
}
