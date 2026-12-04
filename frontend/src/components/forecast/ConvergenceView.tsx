import { Alert, Box, Chip, LinearProgress, Stack, Typography } from '@mui/material';
import type { ConvergenceState } from './referenceTypes';

interface Props {
  convergence: ConvergenceState;
}

/** 收敛过程：后端只返回当前档位（扁平结构），前端原样呈现，不编造完整阶梯表。 */
export default function ConvergenceView({ convergence }: Props) {
  const step = convergence?.step ?? 0;
  const borrow = convergence?.borrow_weight ?? 0;
  const own = convergence?.own_weight ?? 0;
  const sampleSize = convergence?.own_sample_size ?? 0;
  const sourceMark = convergence?.source_mark ?? '仅自身';
  const watermark = convergence?.watermark ?? '';

  return (
    <Box data-testid="convergence-view">
      <Typography variant="subtitle2" sx={{ mb: 1 }}>
        收敛过程（当前档位，随自身样本增长在借历史与自身实证之间切换）
      </Typography>

      <Stack spacing={1.25}>
        <Box data-testid={`convergence-step-${step}`}>
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
            <Chip size="small" variant="outlined" label={`第 ${step} 档`} />
            <Chip size="small" variant="outlined" label={`来源：${sourceMark}`} />
            <Typography variant="caption">
              借历史 {Math.round(borrow * 100)}% · 自身实证 {Math.round(own * 100)}%
            </Typography>
          </Stack>
          <LinearProgress
            variant="determinate"
            value={Math.max(0, Math.min(100, own * 100))}
            sx={{ mt: 0.75 }}
            aria-label={`第 ${step} 档自身实证权重`}
          />
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 0.5 }}>
            自身可见样本 {sampleSize} 条（本档权重取自后端真实收敛状态）
          </Typography>
        </Box>
      </Stack>

      {convergence?.threshold_note && (
        <Alert severity="info" sx={{ mt: 1.5 }} data-testid="threshold-note">
          来源切换说明（一次性）：{convergence.threshold_note}
        </Alert>
      )}

      {watermark && (
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
          水印：{watermark}（切换前后同一参考值水印，这是来源切换，不是销量突变。）
        </Typography>
      )}
    </Box>
  );
}
