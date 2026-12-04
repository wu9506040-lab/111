// F-T05 What-if 场景并排：基线实线 + 假设虚线 + 影响方向 + 版本选择。
// 数字全部来自 /v1/whatif/evaluate；无数值参数只给定性方向，无实证分布区间写「不可计算」。
// 假设曲线带「假设」水印与标签，不进实证结论；页面不展示任何资金类字段。

import { useMemo, useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Checkbox,
  Chip,
  CircularProgress,
  FormControlLabel,
  Grid,
  MenuItem,
  Paper,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import {
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import {
  evaluateWhatif,
  getWhatifScenario,
  listWhatifScenarios,
  type Direction,
  type ScenarioData,
  type ScenarioType,
  type ScenarioVersion,
} from '../api/scenario';

const DEMO_TENANT_ID = 'tenant-e2e-demo';
const SKU = 'ALL-PRODUCTS';
const CRITICAL_PARAMS = ['lift', 'baseline_uplift', 'carryover', 'cannibalization'];

function toIso(local: string): string | null {
  if (!local) return null;
  const date = new Date(local);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

function fmt(value: number): string {
  return `${value > 0 ? '+' : ''}${value.toFixed(2)}`;
}

function rangeText(data: ScenarioData): string {
  if (
    data.range_basis !== '实证分布'
    || data.impact_range_low === null
    || data.impact_range_high === null
  ) {
    return '不可计算';
  }
  return `${fmt(data.impact_range_low)}% ~ ${fmt(data.impact_range_high)}%`;
}

function directionColor(direction: Direction): 'success' | 'error' | 'default' | 'warning' {
  if (direction === '上升') return 'success';
  if (direction === '下降') return 'error';
  if (direction === '持平') return 'default';
  return 'warning';
}

function parseDistribution(raw: string): number[] | undefined {
  const text = raw.trim();
  if (!text) return undefined;
  const values = text.split(/[,，\s]+/).filter(Boolean).map(Number);
  if (values.some((value) => !Number.isFinite(value) || value <= 0)) {
    throw new Error('实证比率样本必须都是正数，例如：0.94, 1.01, 1.06, 1.12');
  }
  return values;
}

export default function Scenario() {
  const [asOf, setAsOf] = useState('');
  const [scenarioType, setScenarioType] = useState<ScenarioType>('促销');
  const [useParams, setUseParams] = useState(true);
  const [discount, setDiscount] = useState('0.8');
  const [delayDays, setDelayDays] = useState('3');
  const [tempDrop, setTempDrop] = useState('5');
  const [distribution, setDistribution] = useState('');
  const [grade, setGrade] = useState<'人工假设' | '品类默认'>('人工假设');
  const [evidenceRef, setEvidenceRef] = useState('');
  const [directionHint, setDirectionHint] = useState<Direction | ''>('');
  const [version, setVersion] = useState('');
  const [versions, setVersions] = useState<ScenarioVersion[]>([]);
  const [selectedId, setSelectedId] = useState('');
  const [data, setData] = useState<ScenarioData | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const chartData = useMemo(() => {
    if (!data) return [];
    const base = new Map<number, number | null>();
    data.baseline_curve.forEach((point) => base.set(point.horizon, point.point));
    const alt = new Map<number, number | null>();
    data.scenario_curve?.forEach((point) => alt.set(point.horizon, point.point));
    const horizons = Array.from(new Set([...base.keys(), ...alt.keys()])).sort((a, b) => a - b);
    return horizons.map((horizon) => ({
      horizon,
      基线: base.get(horizon) ?? null,
      假设: alt.get(horizon) ?? null,
    }));
  }, [data]);

  async function refreshVersions(iso: string) {
    try {
      const envelope = await listWhatifScenarios(iso, DEMO_TENANT_ID, SKU);
      setVersions(envelope.data.versions);
    } catch (e) {
      // 版本列表失败不影响当前评估，但要如实显示错误，不喂假数据。
      setError(`版本列表读取失败：${e instanceof Error ? e.message : String(e)}`);
    }
  }

  async function load() {
    const iso = toIso(asOf);
    if (!iso) {
      setError('请先选统计时点。系统不预填默认日期，必须手动选择。');
      return;
    }
    setLoading(true);
    setError(null);
    setNotice(null);
    setData(null);
    try {
      const params: Record<string, number> = {};
      if (useParams) {
        if (scenarioType === '促销') {
          const value = Number(discount);
          if (!Number.isFinite(value) || value <= 0 || value >= 1) {
            throw new Error('促销折扣必须在 0 与 1 之间，例如 0.8');
          }
          params.discount = value;
        } else if (scenarioType === '延迟') {
          const value = Number(delayDays);
          if (!Number.isInteger(value) || value < 1) {
            throw new Error('到货延迟必须是大于等于 1 的整数天');
          }
          params.delay_days = value;
        } else {
          const value = Number(tempDrop);
          if (!Number.isFinite(value) || Math.abs(value) > 20) {
            throw new Error('降温幅度绝对值不能超过 20 摄氏度');
          }
          params.temp_drop_c = value;
        }
      }
      const grades = Object.fromEntries(
        CRITICAL_PARAMS.map((name) => [name, grade]),
      );
      const refs = grade === '品类默认'
        ? Object.fromEntries(
            CRITICAL_PARAMS.map((name) => [name, evidenceRef.trim() || `category-default:${name}`]),
          )
        : {};
      const envelope = await evaluateWhatif(
        {
          as_of: iso,
          scenario_type: scenarioType,
          sku: SKU,
          version: version.trim(),
          params,
          param_grades: grades,
          param_refs: refs,
          distribution: parseDistribution(distribution),
          direction_hint: directionHint,
        },
        DEMO_TENANT_ID,
      );
      setData(envelope.data);
      setSelectedId('');
      setNotice(
        envelope.code === 'SCEN_NO_DISTRIBUTION'
          ? '无实证分布：区间不可计算，只给影响方向。'
          : '已按实证分布给出相对影响区间。',
      );
      await refreshVersions(iso);
    } catch (e) {
      setError(`场景评估失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setLoading(false);
    }
  }

  async function selectVersion(id: string) {
    setSelectedId(id);
    if (!id) return;
    const iso = toIso(asOf);
    if (!iso) {
      setError('请先选统计时点，再切换历史版本。');
      return;
    }
    setError(null);
    setNotice(null);
    try {
      const envelope = await getWhatifScenario(id, iso, DEMO_TENANT_ID);
      setData(envelope.data);
    } catch (e) {
      setError(`版本读取失败：${e instanceof Error ? e.message : String(e)}`);
    }
  }

  return (
    <Box>
      <Typography variant="h5" sx={{ fontWeight: 700, mb: 1 }}>
        What-if 场景并排
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        同一基线下比较促销 / 延迟 / 天气假设：实线是模型基线，虚线是情景假设。
        只展示需求方向与相对区间，不展示资金类结论。
      </Typography>

      <Alert severity="warning" sx={{ mb: 2 }}>
        情景假设 · 不是预测 · 不是因果。假设曲线带「假设」标识，不进入实证结论。
      </Alert>

      <Paper variant="outlined" sx={{ p: 2, mb: 2 }}>
        <Typography variant="subtitle2" sx={{ mb: 1.5 }}>
          先选统计时点（不预填），再给假设参数；数值参数留空时只给定性方向。
        </Typography>
        <Grid container spacing={2}>
          <Grid item xs={12} sm={6} md={3}>
            <label>
              <Typography variant="caption" display="block" sx={{ mb: 0.5 }}>
                统计时点（必填）
              </Typography>
              <input
                type="datetime-local"
                value={asOf}
                onChange={(event) => setAsOf(event.target.value)}
                aria-label="统计时点"
                style={{ padding: '8px', fontSize: '0.95rem', width: '100%' }}
              />
            </label>
          </Grid>
          <Grid item xs={12} sm={6} md={3}>
            <TextField
              select
              fullWidth
              size="small"
              label="场景类型"
              value={scenarioType}
              onChange={(event) => setScenarioType(event.target.value as ScenarioType)}
            >
              <MenuItem value="促销">促销</MenuItem>
              <MenuItem value="延迟">延迟</MenuItem>
              <MenuItem value="天气">天气</MenuItem>
            </TextField>
          </Grid>
          <Grid item xs={12} sm={6} md={3}>
            <TextField
              fullWidth
              size="small"
              label="版本名（留空自动生成）"
              value={version}
              onChange={(event) => setVersion(event.target.value)}
            />
          </Grid>
          <Grid item xs={12} sm={6} md={3}>
            <TextField
              select
              fullWidth
              size="small"
              label="切换历史版本"
              value={selectedId}
              onChange={(event) => void selectVersion(event.target.value)}
            >
              <MenuItem value="">新建（不加载历史）</MenuItem>
              {versions.map((item) => (
                <MenuItem key={item.scenario_id} value={item.scenario_id}>
                  {item.version} · {item.scenario_type}
                </MenuItem>
              ))}
            </TextField>
          </Grid>

          <Grid item xs={12}>
            <FormControlLabel
              control={
                <Checkbox
                  checked={useParams}
                  onChange={(event) => setUseParams(event.target.checked)}
                />
              }
              label="提供数值参数（取消勾选＝无参数场景，只给影响方向）"
            />
          </Grid>

          {useParams && scenarioType === '促销' && (
            <Grid item xs={12} sm={6} md={3}>
              <TextField
                fullWidth
                size="small"
                label="促销折扣（0-1）"
                value={discount}
                onChange={(event) => setDiscount(event.target.value)}
              />
            </Grid>
          )}
          {useParams && scenarioType === '延迟' && (
            <Grid item xs={12} sm={6} md={3}>
              <TextField
                fullWidth
                size="small"
                label="到货延迟（天）"
                value={delayDays}
                onChange={(event) => setDelayDays(event.target.value)}
              />
            </Grid>
          )}
          {useParams && scenarioType === '天气' && (
            <Grid item xs={12} sm={6} md={3}>
              <TextField
                fullWidth
                size="small"
                label="降温幅度（摄氏度，可为负）"
                value={tempDrop}
                onChange={(event) => setTempDrop(event.target.value)}
              />
            </Grid>
          )}
          {!useParams && (
            <Grid item xs={12} sm={6} md={3}>
              <TextField
                select
                fullWidth
                size="small"
                label="影响方向提示（定性）"
                value={directionHint}
                onChange={(event) => setDirectionHint(event.target.value as Direction | '')}
              >
                <MenuItem value="">按场景语义</MenuItem>
                <MenuItem value="上升">上升</MenuItem>
                <MenuItem value="下降">下降</MenuItem>
                <MenuItem value="持平">持平</MenuItem>
              </TextField>
            </Grid>
          )}

          <Grid item xs={12} sm={6}>
            <TextField
              fullWidth
              size="small"
              label="实证比率样本（逗号分隔，≥4 个才给区间）"
              value={distribution}
              onChange={(event) => setDistribution(event.target.value)}
              placeholder="0.94, 1.01, 1.06, 1.12"
            />
          </Grid>
          <Grid item xs={12} sm={3}>
            <TextField
              select
              fullWidth
              size="small"
              label="参数证据等级"
              value={grade}
              onChange={(event) => setGrade(event.target.value as '人工假设' | '品类默认')}
            >
              <MenuItem value="人工假设">人工假设</MenuItem>
              <MenuItem value="品类默认">品类默认</MenuItem>
            </TextField>
          </Grid>
          {grade === '品类默认' && (
            <Grid item xs={12} sm={3}>
              <TextField
                fullWidth
                size="small"
                label="证据引用"
                value={evidenceRef}
                onChange={(event) => setEvidenceRef(event.target.value)}
              />
            </Grid>
          )}
        </Grid>

        <Stack direction="row" spacing={2} alignItems="center" sx={{ mt: 2 }}>
          <Button variant="contained" onClick={() => void load()} disabled={loading || !asOf}>
            {loading ? '计算中…' : '评估场景'}
          </Button>
          <Button
            variant="outlined"
            onClick={() => void refreshVersions(toIso(asOf) || '')}
            disabled={!asOf}
          >
            刷新版本列表
          </Button>
          {loading && <CircularProgress size={24} />}
        </Stack>
      </Paper>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}
      {notice && (
        <Alert severity="info" sx={{ mb: 2 }}>
          {notice}
        </Alert>
      )}

      {data && (
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Stack direction="row" spacing={1} sx={{ mb: 2, flexWrap: 'wrap', gap: 1 }}>
            <Chip size="small" color="primary" label={`场景 ${data.scenario_type}`} />
            <Chip size="small" label={`版本 ${data.version}`} />
            <Chip size="small" variant="outlined" label={`渲染模式 ${data.render_mode}`} />
            <Chip
              size="small"
              variant="outlined"
              label={`影响方向：${data.impact_direction}`}
              color={directionColor(data.impact_direction)}
            />
            <Chip size="small" variant="outlined" label={`影响区间：${rangeText(data)}`} />
            {data.simulation_flag && <Chip size="small" color="warning" label="演示数据" />}
          </Stack>

          <Box sx={{ position: 'relative', height: 340 }}>
            <Box
              sx={{
                position: 'absolute',
                inset: 0,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
                pointerEvents: 'none',
                zIndex: 0,
              }}
            >
              <Typography
                sx={{
                  fontSize: '5.5rem',
                  fontWeight: 800,
                  letterSpacing: '0.35em',
                  color: 'rgba(230, 81, 0, 0.14)',
                  transform: 'rotate(-18deg)',
                  userSelect: 'none',
                }}
              >
                假设
              </Typography>
            </Box>
            <Box sx={{ position: 'relative', zIndex: 1, height: '100%' }}>
              <ResponsiveContainer width="100%" height="100%">
                <LineChart data={chartData} margin={{ top: 14, right: 20, left: 8, bottom: 6 }}>
                  <CartesianGrid strokeDasharray="3 3" />
                  <XAxis dataKey="horizon" label={{ value: '期限', position: 'insideBottomRight', offset: -4 }} />
                  <YAxis width={54} label={{ value: '需求量（件）', angle: -90, position: 'insideLeft' }} />
                  <Tooltip />
                  <Legend />
                  <Line
                    type="monotone"
                    dataKey="基线"
                    name="基线（模型预测）"
                    stroke="#1565c0"
                    strokeWidth={2}
                    dot={{ r: 3 }}
                    connectNulls={false}
                  />
                  {data.scenario_curve && (
                    <Line
                      type="monotone"
                      dataKey="假设"
                      name="假设曲线"
                      stroke="#ef6c00"
                      strokeWidth={2}
                      strokeDasharray="6 4"
                      dot={{ r: 3 }}
                      connectNulls={false}
                    />
                  )}
                </LineChart>
              </ResponsiveContainer>
            </Box>
          </Box>

          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 2 }}>
            {data.note || data.mechanism}
          </Typography>
          <Typography variant="caption" sx={{ display: 'block', mt: 1, fontWeight: 600 }}>
            {data.disclaimer}
          </Typography>
        </Paper>
      )}
    </Box>
  );
}
