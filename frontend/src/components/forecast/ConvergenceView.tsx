import { Alert, Box, Chip, LinearProgress, Stack, Typography } from '@mui/material';
import type { ConvergenceState } from './referenceTypes';

interface Props {
  convergence: ConvergenceState;
}

/** 收敛过程：随自身样本增长，借历史权重下降、自身实证权重上升；跳变处一次性说明。 */
export default function ConvergenceView({ convergence }: Props) {
  const steps = convergence?.steps ?? [];

  return (
    <Box data-testid="convergence-view">
      <Typography variant="subtitle2" sx={{ mb: 1 }}>
        收敛过程（随自身样本增长，来源从借历史切为自身实证）
      </Typography>

      {steps.length === 0 ? (
        <Typography variant="caption" color="text.secondary">
          本次未返回收敛序列，无法逐档展示权重变化。
        </Typography>
      ) : (
        <Stack spacing={1.25}>
          {steps.map((step) => (
            <Box key={step.step} data-testid={`convergence-step-${step.step}`}>
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                <Chip size="small" variant="outlined" label={`第 ${step.step} 档`} />
                <Typography variant="caption">
                  借历史 {Math.round(step.borrow_weight * 100)}% · 自身实证{' '}
                  {Math.round(step.own_weight * 100)}%
                </Typography>
              </Stack>
              <LinearProgress
                variant="determinate"
                value={Math.max(0, Math.min(100, step.own_weight * 100))}
                sx={{ mt: 0.75 }}
                aria-label={`第 ${step.step} 档自身实证权重`}
              />
              {step.threshold_note && (
                <Alert severity="info" sx={{ mt: 1 }} data-testid="threshold-note-inline">
                  {step.threshold_note}
                </Alert>
              )}
            </Box>
          ))}
        </Stack>
      )}

      {convergence?.threshold_note && (
        <Alert severity="info" sx={{ mt: 1.5 }} data-testid="threshold-note">
          来源切换说明（一次性）：{convergence.threshold_note}
        </Alert>
      )}

      <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
        切换前后各一条点标为同一参考值水印；这是来源切换，不是销量突变。
      </Typography>
    </Box>
  );
}
