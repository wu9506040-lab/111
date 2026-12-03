import { Alert, Button, Paper, Stack, Typography } from '@mui/material';

interface Props {
  runId: string;
  expanded: boolean;
  onToggle: () => void;
}

/** 归因 → 实验入口：人确认后走同一 promote() 门禁，界面只出 A/B 引导，不出净损益排名。 */
export default function AttributionToExperiment({ runId, expanded, onToggle }: Props) {
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
        <Typography variant="subtitle1">归因 → 实验</Typography>
        <Button size="small" variant="outlined" onClick={onToggle}>
          {expanded ? '收起 A/B 引导' : '先做 A/B 把参数量出来'}
        </Button>
        <Typography variant="caption" color="text.secondary">
          绑定 forecast_run：{runId || '未选择'}
        </Typography>
      </Stack>
      {expanded && (
        <Alert severity="info" sx={{ mt: 2 }}>
          当前为观察性归因，没有对照组。建议按品类 × 期限设计 A/B：每组 n ≥ 400、
          预注册主指标与 n_comparisons；发布仍走唯一 promote() 门禁（fail-closed）。
          这里不渲染任何净损益金额或排名。
        </Alert>
      )}
    </Paper>
  );
}
