import { Box, Typography } from '@mui/material';

export interface SparklineProps {
  /** 真实历史观测值；前端只画线，不补点、不造数。 */
  values: number[];
  color?: string;
  height?: number;
  label?: string;
}

/** Tableau VOTD 风格迷你趋势线：纯 SVG，自适应宽度，不加渐变和阴影。 */
export default function Sparkline({
  values,
  color = '#185FA5',
  height = 34,
  label = '迷你趋势线',
}: SparklineProps) {
  const usable = values.filter((value) => Number.isFinite(value)).slice(-48);
  if (usable.length < 2) {
    return (
      <Box sx={{ height, display: 'flex', alignItems: 'center' }}>
        <Typography variant="caption" color="text.disabled">—</Typography>
      </Box>
    );
  }
  const min = Math.min(...usable);
  const max = Math.max(...usable);
  const range = max - min || Math.max(1, Math.abs(max) * 0.1);
  const points = usable
    .map((value, index) => {
      const x = (index / (usable.length - 1)) * 100;
      const y = height - 2 - ((value - min) / range) * (height - 4);
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(' ');

  return (
    <Box
      component="svg"
      viewBox={`0 0 100 ${height}`}
      preserveAspectRatio="none"
      role="img"
      aria-label={label}
      sx={{ width: '100%', height, display: 'block' }}
    >
      <polyline
        points={points}
        fill="none"
        stroke={color}
        strokeWidth={1.8}
        vectorEffect="non-scaling-stroke"
        strokeLinejoin="round"
        strokeLinecap="round"
      />
    </Box>
  );
}
