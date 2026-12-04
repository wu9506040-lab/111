import { Alert, Box, Chip, Stack, Typography } from '@mui/material';
import {
  Area,
  CartesianGrid,
  ComposedChart,
  LabelList,
  Line,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
  type TooltipProps,
} from 'recharts';

/** 后端 T1 契约：只声明主图用到的字段，其余字段由 ForecastData 原样透传。 */
export interface FanObservation {
  series_id: string;
  occurred_at: string;
  value: number;
  known_at: string | null;
}

export interface FanPoint {
  series_id: string;
  horizon: number;
  point: number | null;
  p10: number | null;
  p50: number | null;
  p90: number | null;
  // P0-9a：B 档由后端打标，前端只读不反推历史周数。
  evidence_grade?: string;
  reason?: string;
  upgrade_condition?: string;
}

export interface FanInterval {
  series_id: string;
  horizon: number;
  coverage: number | null;
  verdict: '通过' | '不通过' | '证据不足';
}

export interface FanReference {
  series_id: string;
  horizon: number;
  reference_point: number | null;
  reference_range?: [number | null, number | null] | null;
  range_label?: string;
  reason?: string;
  evidence_grade?: string;
  upgrade_condition?: string;
}

export interface ForecastFanChartProps {
  asOf: string;
  horizons: number[];
  points: FanPoint[];
  intervals: FanInterval[];
  visibleObservations: FanObservation[];
  references?: FanReference[];
  minHistoryRejected?: boolean;
  rejectReason?: string;
  /** 主图高度；默认 300，工作台主区传更大值。 */
  height?: number;
}

interface ChartRow {
  x: number;
  label: string;
  history: number | null;
  point: number | null;
  bandLow: number | null;
  bandSpan: number | null;
  reference: number | null;
  refTag: string | null;
}

function FanTooltip({ active, payload, label }: TooltipProps<number, string>) {
  if (!active || !payload?.length) return null;
  const rows = payload.filter((item) => item.dataKey !== 'bandLow' && item.dataKey !== 'bandSpan');
  if (rows.length === 0) return null;
  const caption = (rows[0].payload as ChartRow | undefined)?.label ?? String(label ?? '');
  return (
    <Box sx={{ bgcolor: '#fff', border: '1px solid #e0e0e0', p: 1, fontSize: 12 }}>
      <Typography variant="caption" sx={{ display: 'block', fontWeight: 700 }}>{caption}</Typography>
      {rows.map((item) => (
        <Typography key={String(item.dataKey)} variant="caption" sx={{ display: 'block' }}>
          {item.name}：{typeof item.value === 'number' ? item.value.toFixed(2) : '—'}
        </Typography>
      ))}
    </Box>
  );
}

/**
 * 预测扇形图（主图干净）：一条 P10–P90 带 + 历史实线 + 预测虚线 + as_of 分界线 + 图例。
 * 三档由后端判定，前端只读标记不反推：A 画统计带；B 只画情景假设参考点不画带；C 不渲染整图。
 */
export default function ForecastFanChart({
  asOf,
  horizons,
  points,
  intervals,
  visibleObservations,
  references = [],
  minHistoryRejected = false,
  rejectReason = '',
  height = 300,
}: ForecastFanChartProps) {
  if (minHistoryRejected) {
    return (
      <Alert severity="warning">
        <Typography variant="body2" sx={{ fontWeight: 700 }}>不出图不出参考值</Typography>
        <Typography variant="body2" sx={{ mt: 0.5 }}>
          这张图不画：{rejectReason || '历史不足 1 个月最低门槛，不出图不出参考值。'}
        </Typography>
      </Alert>
    );
  }

  const seriesId = points[0]?.series_id ?? visibleObservations[0]?.series_id ?? '';
  const observations = visibleObservations.filter((item) => item.series_id === seriesId)
    .slice().sort((a, b) => a.occurred_at.localeCompare(b.occurred_at));
  const orderedPoints = points.filter((item) => item.series_id === seriesId)
    .slice().sort((a, b) => a.horizon - b.horizon);
  const orderedIntervals = intervals.filter((item) => item.series_id === seriesId)
    .slice().sort((a, b) => a.horizon - b.horizon);
  const refByHorizon = new Map(
    references.filter((item) => item.series_id === seriesId).map((item) => [item.horizon, item]),
  );

  const hasStats = orderedPoints.some(
    (item) => item.point !== null && item.p10 !== null && item.p90 !== null,
  );
  // P0-9a 后 B 档 point 不再置空：判档只认后端标记，不能用 point===null 反推。
  const isReferenceTier =
    orderedPoints.some((item) => item.evidence_grade === '人工假设') ||
    references.some((item) => item.evidence_grade === '人工假设');
  const reasonText =
    orderedPoints.find((item) => item.reason)?.reason ||
    references.find((item) => item.reason)?.reason ||
    '';
  const upgradeText =
    orderedPoints.find((item) => item.upgrade_condition)?.upgrade_condition ||
    references.find((item) => item.upgrade_condition)?.upgrade_condition ||
    '';
  const rangeLabel =
    references.find((item) => item.range_label)?.range_label ?? '参考范围（非统计区间）';

  // 数值 X 轴：历史占 0–70，预测占 76–98，分界线固定在 70。避免长历史把预测点挤成一团。
  const rows: ChartRow[] = observations.map((item, index) => ({
    x: observations.length > 1 ? (index / (observations.length - 1)) * 70 : 70,
    label: item.occurred_at.slice(0, 10),
    history: item.value,
    point: null,
    bandLow: null,
    bandSpan: null,
    reference: null,
    refTag: null,
  }));
  // 预测虚线从最后一条可见观测连出，锚点即知识边界；不是伪造的预测点。
  if (rows.length > 0) {
    rows[rows.length - 1] = {
      ...rows[rows.length - 1],
      x: 70,
      point: observations[observations.length - 1].value,
    };
  }
  orderedPoints.forEach((item, index) => {
    const low = item.point !== null && item.p10 !== null && item.p90 !== null ? item.p10 : null;
    const high = item.point !== null && item.p10 !== null && item.p90 !== null ? item.p90 : null;
    const ref = refByHorizon.get(item.horizon);
    rows.push({
      x: orderedPoints.length > 1 ? 76 + (index / (orderedPoints.length - 1)) * 22 : 88,
      label: `第${item.horizon}周`,
      history: null,
      point: item.point,
      bandLow: low,
      bandSpan: low !== null && high !== null ? high - low : null,
      reference: ref?.reference_point ?? null,
      // B 档图例文字写"参考值"，不冒充统计区间；A 档不标。
      refTag: !hasStats && index === 0 ? '参考值' : null,
    });
  });

  if (rows.length === 0) {
    return <Alert severity="info">本次结果没有可绘制的历史观测或预测点。</Alert>;
  }

  const tickLabels = new Map<number, string>();
  [0, 0.33, 0.66, 1].forEach((ratio) => {
    const index = Math.round(ratio * (observations.length - 1));
    const row = rows[index];
    if (row) tickLabels.set(Math.round(row.x), observations[index].occurred_at.slice(5, 10));
  });
  orderedPoints.forEach((_, index) => {
    const row = rows[observations.length + index];
    if (row) tickLabels.set(Math.round(row.x), row.label);
  });
  const tickValues = [...tickLabels.keys()].sort((a, b) => a - b);
  const widthRows = horizons
    .map((h) => {
      const item = orderedPoints.find((point) => point.horizon === h);
      const width = item && item.point !== null && item.p10 !== null && item.p90 !== null ? item.p90 - item.p10 : null;
      return { h, width };
    })
    .filter((row): row is { h: number; width: number } => row.width !== null && row.width > 0);
  // 按展示精度判断递增，避免浮点微差把"基本等宽"误写成"随期限递增"。
  const shownWidths = widthRows.map((row) => Number(row.width.toFixed(1)));
  const increasing =
    shownWidths.length >= 2 && shownWidths.every((width, i) => i === 0 || width > shownWidths[i - 1]);
  const coverageKnown =
    orderedIntervals.length > 0 &&
    orderedIntervals.every((item) => item.coverage !== null && item.verdict === '通过');
  // A 档才叫"80% 预测区间"；B 档用后端 range_label，绝不冒充统计区间。
  const legendMain = hasStats && coverageKnown
    ? '80% 预测区间（基于历史残差共形校准）'
    : rangeLabel;

  return (
    <Box>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 1 }}>实线是已经发生的，虚线是算出来的；浅蓝带是预测可能落到的范围；竖线是知识边界 as_of={asOf.slice(0, 10)}。</Typography>
      {isReferenceTier && !hasStats && (
        <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 0.5 }}>
          <Chip size="small" color="warning" label="证据不足" />
          <Typography variant="caption" color="warning.main">
            此数为参考值，不作统计承诺；攒够门槛后自动升级。
          </Typography>
        </Stack>
      )}
      <Box sx={{ height }}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart data={rows} margin={{ top: 26, right: 16, bottom: 8, left: 0 }}>
            <CartesianGrid stroke="#eef0f2" vertical={false} />
            <XAxis
              type="number"
              dataKey="x"
              domain={[0, 100]}
              allowDataOverflow
              ticks={tickValues}
              tickFormatter={(value: number) => tickLabels.get(Math.round(value)) ?? ''}
              tick={{ fontSize: 11 }}
            />
            <YAxis domain={['auto', 'auto']} width={44} tick={{ fontSize: 11 }} tickFormatter={(v: number) => v.toFixed(0)} />
            <Tooltip content={<FanTooltip />} />
            {hasStats && [
              <Area key="bandLow" type="linear" dataKey="bandLow" stackId="band" stroke="none" fill="transparent" isAnimationActive={false} connectNulls={false} legendType="none" />,
              <Area key="bandSpan" type="linear" dataKey="bandSpan" stackId="band" stroke="none" fill="#90caf9" fillOpacity={0.4} isAnimationActive={false} connectNulls={false} legendType="none" />,
            ]}
            <Line type="linear" dataKey="history" stroke="#37474f" strokeWidth={2} dot={observations.length <= 52 ? { r: 2.5, fill: '#37474f' } : false} isAnimationActive={false} name="历史" />
            {hasStats && (
              <Line type="linear" dataKey="point" stroke="#185FA5" strokeWidth={2} strokeDasharray="5 4" dot={{ r: 3, fill: '#185FA5' }} isAnimationActive={false} name="预测" />
            )}
            {isReferenceTier && !hasStats && (
              <Line
                type="linear"
                dataKey="point"
                stroke="#b0bec5"
                strokeWidth={2}
                strokeDasharray="2 4"
                dot={{ r: 4, fill: '#eceff1', stroke: '#90a4ae', strokeWidth: 1.5 }}
                isAnimationActive={false}
                connectNulls={false}
                name="参考值"
              >
                <LabelList dataKey="refTag" position="top" fill="#607d8b" fontSize={11} />
              </Line>
            )}
            <ReferenceLine x={70} stroke="#9e9e9e" strokeDasharray="3 3"
              label={{ value: `预测从这里开始（as_of=${asOf.slice(0, 10)}）`, position: 'insideTopRight', fill: '#616161', fontSize: 11 }} />
          </ComposedChart>
        </ResponsiveContainer>
      </Box>
      <Box sx={{ mt: 0.5 }}>
        <Typography variant="caption" sx={{ display: 'block', fontWeight: 700 }}>{legendMain}</Typography>
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }}>
          {hasStats
            ? '实线=历史　虚线=预测　浅蓝带=P10–P90 区间　灰色竖线=预测起点'
            : isReferenceTier
              ? '实线=历史　浅色虚线+圆点=参考值（非统计区间）　橙色标=证据不足　灰色竖线=预测起点'
              : '实线=历史　点划线+圆点=情景假设（人为设定，非统计区间）　灰色竖线=预测起点'}
        </Typography>
        {!hasStats && !isReferenceTier && (
          <Typography variant="caption" color="warning.main" sx={{ display: 'block' }}>
            统计区间与参考值均不可用，本图只展示历史观测。
          </Typography>
        )}
        {isReferenceTier && !hasStats && (
          <Box sx={{ mt: 1, p: 1, border: '1px solid', borderColor: 'warning.light', borderRadius: 1 }}>
            <Typography variant="body2" sx={{ fontWeight: 700, color: 'warning.dark' }}>
              证据不足 · 参考值说明
            </Typography>
            {reasonText && (
              <Typography variant="body2" color="text.primary" sx={{ mt: 0.5 }}>{reasonText}</Typography>
            )}
            {upgradeText && (
              <Typography variant="body2" color="warning.dark" sx={{ mt: 0.5, fontWeight: 600 }}>
                升级条件：{upgradeText}
              </Typography>
            )}
          </Box>
        )}
        {observations.length > 0 && observations.length < 52 && (
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }}>
            历史仅 {observations.length} 条观测，圆点即全部观测，曲线为参考外推。
          </Typography>
        )}
        {widthRows.length >= 2 && (
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }}>
            {increasing ? '实测区间宽度随期限递增：' : '实测区间宽度未随期限严格递增，按实测呈现，未做人为放大：'}
            {widthRows.map((row) => `h=${row.h}周 ${row.width.toFixed(1)}`).join(' / ')}
          </Typography>
        )}
      </Box>
    </Box>
  );
}
