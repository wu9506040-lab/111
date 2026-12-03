import { Box, Chip, Paper, Stack, Tooltip, Typography } from '@mui/material';
import type { CleaningStepDef } from './types';

interface Props {
  steps: CleaningStepDef[];
  currentStep?: number;
}

const KEY_RULES: Record<number, string> = {
  5: '缺货日观测 0 不当真值',
  6: '必须在离群检测之前',
  8: 'STL 残差 ± k×MAD，k=3',
  9: '只输出敏感性区间',
  10: '无对照组标情景假设',
};

export default function CleaningStepper({ steps, currentStep = 0 }: Props) {
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 2 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
          清洗 DAG（F02 · 12 步，顺序固定）
        </Typography>
        <Chip size="small" label="促销标记→离群检测 不可颠倒" color="warning" variant="outlined" />
      </Stack>
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'repeat(3, 1fr)' }, gap: 1 }}>
        {steps.map((step) => {
          const active = currentStep > 0 && step.index <= currentStep;
          return (
            <Tooltip key={step.key} title={step.description} placement="top">
              <Box
                sx={{
                  border: '1px solid',
                  borderColor: active ? 'primary.main' : 'divider',
                  borderRadius: 1,
                  p: 1,
                  bgcolor: active ? 'action.selected' : 'background.paper',
                }}
              >
                <Stack direction="row" alignItems="center" spacing={1}>
                  <Chip size="small" label={step.index} color={active ? 'primary' : 'default'} />
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>{step.name}</Typography>
                </Stack>
                {KEY_RULES[step.index] && (
                  <Typography variant="caption" color="text.secondary">
                    {KEY_RULES[step.index]}
                  </Typography>
                )}
              </Box>
            </Tooltip>
          );
        })}
      </Box>
    </Paper>
  );
}
