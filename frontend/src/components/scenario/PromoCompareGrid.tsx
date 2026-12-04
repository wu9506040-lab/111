// 促销方案并排：基线 / 方案一 / 方案二 三套同屏，差异可解释。
// 共用基线在页面注明：三方案共用同一 as_of / 序列 / horizons 下的无促销基线，
// 点差 = 各方案含促销点 − 同一无促销基线，横向可比。

import { Alert, Box, Chip, Grid, Paper, Stack, Typography } from '@mui/material';
import type { PromoCompareData } from '../../api/scenario';
import UpliftCard from './UpliftCard';

export interface PromoPlan {
  label: string;
  discount: number;
  data: PromoCompareData;
}

interface Props {
  asOf: string;
  plans: PromoPlan[];
}

export default function PromoCompareGrid({ asOf, plans }: Props) {
  if (plans.length === 0) {
    return null;
  }

  const baselinePoints = plans[0].data.uplift_points.map((point) => point.baseline_point);
  const sharedBaseline = plans.every(
    (plan) =>
      plan.data.uplift_points.length === baselinePoints.length &&
      plan.data.uplift_points.every(
        (point, index) => point.baseline_point === baselinePoints[index],
      ),
  );
  const refs = plans.map((plan) => plan.data.base_run_ref);

  return (
    <Box>
      <Alert
        severity={sharedBaseline ? 'info' : 'warning'}
        variant="outlined"
        sx={{ mb: 2 }}
      >
        {sharedBaseline
          ? '三方案共用同一份无促销基线：同一统计时点、序列与期限下逐点一致；各方案点差均为「含促销点 − 同一基线点」，横向可比。'
          : '注意：各方案的无促销基线未逐点一致，无法横向比较；请检查 as_of、序列与期限是否同源。'}
        <Box component="span" sx={{ display: 'block', mt: 0.5 }}>
          基线引用（各次调用）：{refs.join(' / ')}
        </Box>
      </Alert>

      <Grid container spacing={2}>
        <Grid item xs={12} md={4}>
          <Paper variant="outlined" sx={{ p: 2, height: '100%' }}>
            <Stack direction="row" spacing={1} sx={{ mb: 1 }} flexWrap="wrap" useFlexGap>
              <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
                基线（无促销）
              </Typography>
              <Chip size="small" variant="outlined" label="三方案共用" />
            </Stack>
            <Typography variant="body2" color="text.secondary" sx={{ mb: 1.5 }}>
              统计时点 {asOf}。该曲线为各方案的共同起点，不随促销计划变化。
            </Typography>
            <Stack spacing={0.5} sx={{ mb: 1.5 }}>
              {baselinePoints.map((point, index) => (
                <Typography
                  key={plans[0].data.uplift_points[index]?.horizon ?? index}
                  variant="body2"
                  fontFamily="monospace"
                >
                  第 {plans[0].data.uplift_points[index]?.horizon ?? index + 1} 期：
                  {point === null ? '不可计算' : point.toFixed(2)}（需求单位）
                </Typography>
              ))}
            </Stack>
            <Typography variant="caption" color="text.secondary">
              演示序列 · 模拟水印；不作为真实证据。
            </Typography>
          </Paper>
        </Grid>

        {plans.map((plan) => (
          <Grid item xs={12} md={4} key={`${plan.label}-${plan.discount}`}>
            <UpliftCard title={plan.label} discount={plan.discount} data={plan.data} />
          </Grid>
        ))}
      </Grid>
    </Box>
  );
}
