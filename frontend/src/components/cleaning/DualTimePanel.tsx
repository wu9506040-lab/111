import { Alert, Box, Chip, Paper, Stack, Typography } from '@mui/material';

interface Props {
  occurredAt: string;
  knownAt: string;
  businessKnownAt: string | null;
  approvalRef: string | null;
  asOf: string;
}

export default function DualTimePanel({
  occurredAt,
  knownAt,
  businessKnownAt,
  approvalRef,
  asOf,
}: Props) {
  const knowledgeBoundary = businessKnownAt ?? knownAt;
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 2 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
          双时间面板（F05）
        </Typography>
        <Chip size="small" label="模拟字段" variant="outlined" />
      </Stack>
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'repeat(4, 1fr)' }, gap: 2 }}>
        <Box>
          <Typography variant="caption" color="text.secondary">occurred_at 业务发生日</Typography>
          <Typography variant="body2">{occurredAt}</Typography>
        </Box>
        <Box>
          <Typography variant="caption" color="text.secondary">known_at 首获知日（模拟）</Typography>
          <Typography variant="body2">{knownAt}</Typography>
        </Box>
        <Box>
          <Typography variant="caption" color="text.secondary">business_known_at（审批放宽）</Typography>
          <Typography variant="body2">{businessKnownAt ?? '未声明'}</Typography>
        </Box>
        <Box>
          <Typography variant="caption" color="text.secondary">as_of 知识边界</Typography>
          <Typography variant="body2">{asOf || '未选择（无默认值）'}</Typography>
        </Box>
      </Box>
      <Alert severity="info" sx={{ mt: 2 }}>
        knowledge_time = COALESCE(business_known_at, known_at) = {knowledgeBoundary}；
        审批引用：{approvalRef ?? '无'}。ingest_at 是物理落库时刻，任何情况下不作知识边界。
      </Alert>
    </Paper>
  );
}
