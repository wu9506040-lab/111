import { Box, Paper, Typography } from '@mui/material';
import Sparkline from './Sparkline';

export interface KpiCardProps {
  label: string;
  value: string;
  hint?: string;
  delta?: string;
  deltaTone?: 'primary' | 'muted' | 'warning';
  /** 迷你趋势线数据，必须来自 API 返回的真实历史观测。 */
  sparkValues: number[];
  sparkColor?: string;
  /** B/C 档用淡红强调，普通档位用深蓝。 */
  emphasized?: boolean;
}

const PRIMARY = '#185FA5';
const WARNING = '#C62828';

/** 白底 KPI 数字卡：大数字 + 一行小标题 + 迷你趋势线 + 一行说明。 */
export default function KpiCard({
  label,
  value,
  hint,
  delta,
  deltaTone = 'muted',
  sparkValues,
  sparkColor = PRIMARY,
  emphasized = false,
}: KpiCardProps) {
  const deltaColor =
    deltaTone === 'warning' ? WARNING : deltaTone === 'primary' ? PRIMARY : '#607D8B';
  return (
    <Paper
      variant="outlined"
      sx={{
        p: 1.5,
        minWidth: 0,
        borderRadius: 1,
        borderTop: 2,
        borderColor: emphasized ? '#EF9A9A' : PRIMARY,
        bgcolor: '#fff',
      }}
    >
      <Typography
        noWrap
        sx={{
          fontSize: 11,
          letterSpacing: '0.06em',
          textTransform: 'uppercase',
          color: '#607D8B',
          fontWeight: 700,
        }}
      >
        {label}
      </Typography>
      <Typography
        noWrap
        sx={{
          fontSize: 26,
          fontWeight: 700,
          lineHeight: 1.2,
          mt: 0.5,
          fontVariantNumeric: 'tabular-nums',
          color: emphasized ? WARNING : PRIMARY,
        }}
      >
        {value}
      </Typography>
      <Box sx={{ mt: 0.25 }}>
        <Sparkline values={sparkValues} color={sparkColor} label={`${label} 趋势`} />
      </Box>
      <Box sx={{ display: 'flex', justifyContent: 'space-between', gap: 0.5, mt: 0.25 }}>
        <Typography variant="caption" color="text.secondary" noWrap sx={{ minWidth: 0 }}>
          {hint ?? ''}
        </Typography>
        {delta && (
          <Typography
            variant="caption"
            noWrap
            sx={{ color: deltaColor, fontWeight: 700, flexShrink: 0 }}
          >
            {delta}
          </Typography>
        )}
      </Box>
    </Paper>
  );
}
