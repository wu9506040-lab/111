import {
  Alert,
  Box,
  Chip,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import type { PromoStripRow } from './types';

interface Props {
  rows: PromoStripRow[];
}

export default function PromoStripCompare({ rows }: Props) {
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 2 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
          促销增量剔除（F04）
        </Typography>
        <Chip size="small" label="含促销实际值 → 剥离后基线" color="warning" variant="outlined" />
        <Chip size="small" label="lift 带证据等级" variant="outlined" />
      </Stack>
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>SKU / 发生日</TableCell>
              <TableCell align="right">含促销实际值（归一化相对值）</TableCell>
              <TableCell align="right">剥离后基线（归一化相对值）</TableCell>
              <TableCell align="right">lift（提升率 %）</TableCell>
              <TableCell>证据等级 / 引用</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={`${row.productId}-${row.occurredAt}`} hover>
                <TableCell>
                  <Typography variant="body2">SKU {row.productId}</Typography>
                  <Typography variant="caption" color="text.secondary">{row.occurredAt}</Typography>
                </TableCell>
                <TableCell align="right">{row.observedValue.toFixed(2)}</TableCell>
                <TableCell align="right">
                  <strong>{row.baselineValue.toFixed(2)}</strong>
                </TableCell>
                <TableCell align="right">{(row.lift * 100).toFixed(1)}%</TableCell>
                <TableCell>
                  <Stack direction="row" spacing={0.5} alignItems="center">
                    <Chip
                      size="small"
                      label={row.evidenceGrade}
                      color={row.evidenceGrade === '实证' ? 'success' : 'default'}
                    />
                    <Typography variant="caption">
                      {row.evidenceRef ?? '无对照组引用'}
                    </Typography>
                  </Stack>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
      <Box sx={{ mt: 2 }}>
        <Alert severity="warning">
          实际值与基线单位为归一化相对值（无量纲），不是件数或金额；lift 为提升率（%）。
          无对照组时 lift 标「情景假设，不可证伪」，仅做敏感性分析，不进验收分母；
          标「实证」必须带 evidence_ref，促销标记在离群检测之前完成，真实峰值不被削平。
        </Alert>
      </Box>
    </Paper>
  );
}
