import { Box, Typography } from '@mui/material';
import type { BoardData } from './index';

interface Props {
  data: BoardData;
  onExplain: () => void;
}

const W = 620;
const H = 200;
const LEFT = 44;
const RIGHT = 16;
const TOP = 16;
const BOTTOM = 34;

/** 全公司合计口径：一条历史实线 + 一条预测带，不画任何单品曲线。 */
export default function BoardRangeChart({ data, onExplain }: Props) {
  if (data.rejected || (data.history.length === 0 && data.forecast.length === 0)) {
    return (
      <Box onClick={onExplain} sx={{ cursor: 'pointer', py: 2 }}>
        <Typography variant="body2" sx={{ fontWeight: 700 }}>
          这张图先不画——系统算不出。
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
          为什么算不出：{data.rejectReason}
        </Typography>
        <Typography variant="caption" color="primary" sx={{ mt: 0.5, display: 'block' }}>
          点这里看完整说明
        </Typography>
      </Box>
    );
  }

  const history = data.history;
  const future = data.forecast;
  const values = [
    ...history.map((item) => item.value),
    ...future.flatMap((item) => [item.low, item.high]),
  ];
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const yOf = (value: number) => TOP + (1 - (value - min) / span) * (H - TOP - BOTTOM);
  const historyX = (index: number) =>
    LEFT + (history.length <= 1 ? 0 : (index / (history.length - 1)) * 300);
  const futureStart = history.length > 0 ? 360 : LEFT;
  const futureX = (index: number) =>
    futureStart + (future.length <= 1 ? 0 : (index / (future.length - 1)) * (W - futureStart - RIGHT));

  const historyLine = history
    .map((item, index) => `${historyX(index)},${yOf(item.value)}`)
    .join(' ');
  const band = future.length
    ? [
        ...future.map((item, index) => `${futureX(index)},${yOf(item.low)}`),
        ...future
          .slice()
          .reverse()
          .map((item, index) => `${futureX(future.length - 1 - index)},${yOf(item.high)}`),
      ].join(' ')
    : '';

  return (
    <Box onClick={onExplain} sx={{ cursor: 'pointer' }}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="全公司合计的历史走势与接下来可能落到的范围">
        {[0, 0.5, 1].map((ratio) => (
          <g key={ratio}>
            <line
              x1={LEFT}
              x2={W - RIGHT}
              y1={TOP + ratio * (H - TOP - BOTTOM)}
              y2={TOP + ratio * (H - TOP - BOTTOM)}
              stroke="#e0e0e0"
              strokeWidth={1}
            />
            <text x={4} y={TOP + ratio * (H - TOP - BOTTOM) + 4} fontSize={11} fill="#757575">
              {Math.round(max - ratio * span)}
            </text>
          </g>
        ))}
        {band && <polygon points={band} fill="#90caf9" fillOpacity={0.35} stroke="none" />}
        <polyline points={historyLine} fill="none" stroke="#1565c0" strokeWidth={2} />
        <text x={LEFT} y={H - 10} fontSize={11} fill="#757575">过去</text>
        <text x={futureStart} y={H - 10} fontSize={11} fill="#757575">接下来</text>
      </svg>
      <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }}>
        {future.length
          ? '蓝线是全公司过去，淡蓝带是接下来可能落到的范围（全公司合计口径）。点开看说明。'
          : '蓝线是全公司过去；接下来还没有可画的范围。点开看说明。'}
      </Typography>
    </Box>
  );
}
