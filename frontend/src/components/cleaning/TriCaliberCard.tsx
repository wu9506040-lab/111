import { Alert, Box, Chip, Divider, Paper, Stack, Typography } from '@mui/material';
import type { CaliberColumn, TriCaliberData } from './types';

interface Props {
  data: TriCaliberData | null;
}

function ColumnCard({ column }: { column: CaliberColumn }) {
  return (
    <Paper variant="outlined" sx={{ p: 2, height: '100%' }}>
      <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 1 }}>
        <Typography variant="subtitle2" sx={{ fontWeight: 700 }}>
          {column.label}
        </Typography>
        <Chip
          size="small"
          label={column.verdict}
          color={column.verdict === '通过' ? 'success' : 'warning'}
        />
      </Stack>
      <Stack direction="row" alignItems="baseline" spacing={0.5}>
        <Typography variant="h6" sx={{ fontFamily: 'monospace' }}>
          {column.value.toFixed(2)}
        </Typography>
        <Typography variant="caption" color="text.secondary">归一化相对值（无量纲）</Typography>
      </Stack>
      <Divider sx={{ my: 1 }} />
      <Typography variant="caption" color="text.secondary">
        样本点 {column.nPoints.toLocaleString()} 条
      </Typography>
      {column.coverageRate !== undefined && (
        <Typography variant="body2">
          覆盖率 {(column.coverageRate * 100).toFixed(1)}%
          {column.coverageRate < 0.8 ? ' · 代表性不足' : ''}
        </Typography>
      )}
      {column.errorInterval && (
        <Typography variant="body2">
          误差区间 [{column.errorInterval[0].toFixed(2)}, {column.errorInterval[1].toFixed(2)}]（归一化相对值）
        </Typography>
      )}
      {column.ruleVersion && (
        <Typography variant="body2">规则版本 {column.ruleVersion}</Typography>
      )}
      {column.pollutionRate !== undefined && (
        <Typography variant="body2">
          污染率 {(column.pollutionRate * 100).toFixed(1)}%
          {column.pollutionCodes && column.pollutionCodes.length > 0
            ? ` · ${column.pollutionCodes.join(' / ')}`
            : ''}
        </Typography>
      )}
      <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1 }}>
        {column.note}
      </Typography>
    </Paper>
  );
}

export default function TriCaliberCard({ data }: Props) {
  // 承重墙 W9：三栏缺一，整卡拒绝渲染；不替用户挑口径、不合并成一个数。
  if (!data || !data.strict || !data.restored || !data.full) {
    return (
      <Alert severity="error">
        ACTUAL_BASIS_INCOMPLETE：严格 / 还原 / 全量三口径缺栏，整卡拒绝渲染，不显示单栏。
      </Alert>
    );
  }

  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 2 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
          三口径同屏（W9）
        </Typography>
        <Chip size="small" label="缺一栏不渲染" color="error" variant="outlined" />
      </Stack>
      <Box sx={{ display: 'grid', gridTemplateColumns: { xs: '1fr', md: 'repeat(3, 1fr)' }, gap: 2 }}>
        <ColumnCard column={data.strict} />
        <ColumnCard column={data.restored} />
        <ColumnCard column={data.full} />
      </Box>
      <Alert severity="info" sx={{ mt: 2 }}>
        {data.disclaimer}
      </Alert>
    </Paper>
  );
}
