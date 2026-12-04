import { Box, Typography } from '@mui/material';
import type { BoardData } from './index';

interface Props {
  data: BoardData;
  onExplain: () => void;
}

const W = 620;
const H = 190;
const LEFT = 44;
const RIGHT = 16;
const TOP = 16;
const BOTTOM = 34;

export default function BoardRangeChart({ data, onExplain }: Props) {
  if (data.rejected || data.points.length === 0) {
    return (
      <Box onClick={onExplain} sx={{ cursor: 'pointer', py: 2 }}>
        <Typography variant="body2" sx={{ fontWeight: 700 }}>
          这张图先不画——系统算不出。
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 0.5 }}>
          为什么算不出：{data.rejectReason}
        </Typography>
        <Typography variant="body2" color="text.secondary">
          还差什么：补上这段时间的销售记录，达到最低天数后系统会重新算。
        </Typography>
        <Typography variant="caption" color="primary" sx={{ mt: 0.5, display: 'block' }}>
          点这里看完整说明
        </Typography>
      </Box>
    );
  }

  const history = data.history;
  const future = data.points.filter(
    (item) => item.low !== null && item.high !== null && item.mid !== null,
  );
  const values = [
    ...history.map((item) => item.value),
    ...future.flatMap((item) => [item.low as number, item.high as number]),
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
  const lastX = history.length > 0 ? historyX(history.length - 1) : futureStart;
  const lastY = history.length > 0 ? yOf(history[history.length - 1].value) : yOf(future[0].mid as number);
  const midLine = [ `${lastX},${lastY}` ]
    .concat(future.map((item, index) => `${futureX(index)},${yOf(item.mid as number)}`))
    .join(' ');
  const band = [
    ...future.map((item, index) => `${futureX(index)},${yOf(item.low as number)}`),
    ...future
      .slice()
      .reverse()
      .map((item, index) => `${futureX(future.length - 1 - index)},${yOf(item.high as number)}`),
  ].join(' ');

  return (
    <Box onClick={onExplain} sx={{ cursor: 'pointer' }}>
      <svg viewBox={`0 0 ${W} ${H}`} width="100%" role="img" aria-label="历史走势与接下来可能落到的范围">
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
        <polygon points={band} fill="#90caf9" fillOpacity={0.35} stroke="none" />
        <polyline points={historyLine} fill="none" stroke="#1565c0" strokeWidth={2} />
        <polyline points={midLine} fill="none" stroke="#0d47a1" strokeWidth={2} strokeDasharray="4 3" />
        <text x={LEFT} y={H - 10} fontSize={11} fill="#757575">过去</text>
        <text x={futureStart} y={H - 10} fontSize={11} fill="#757575">接下来</text>
      </svg>
      <Typography variant="caption" color="text.secondary">
        蓝线是过去，淡蓝带是接下来可能落到的范围。点开看有几分把握。
      </Typography>
    </Box>
  );
}
