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
import type { RestorationRow } from './types';

interface Props {
  rows: RestorationRow[];
}

export default function RestorationCompare({ rows }: Props) {
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 2 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
          缺货需求还原（F03）
        </Typography>
        <Chip size="small" label="观测 0 → 敏感性区间" color="warning" variant="outlined" />
        <Chip size="small" label="不显示精确真值" variant="outlined" />
      </Stack>
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>SKU / 发生日</TableCell>
              <TableCell align="right">观测值（删失，归一化相对值）</TableCell>
              <TableCell align="right">还原区间（估算，归一化相对值）</TableCell>
              <TableCell>证据等级 / 规则版本</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={`${row.productId}-${row.occurredAt}`} hover>
                <TableCell>
                  <Typography variant="body2">SKU {row.productId}</Typography>
                  <Typography variant="caption" color="text.secondary">{row.occurredAt}</Typography>
                </TableCell>
                <TableCell align="right">
                  <Stack direction="column" alignItems="flex-end" spacing={0.5}>
                    <Chip size="small" label={row.observedValue.toFixed(1)} color="error" variant="outlined" />
                    <Typography variant="caption" color="text.secondary">归一化相对值</Typography>
                  </Stack>
                </TableCell>
                <TableCell align="right">
                  <Typography variant="body2" sx={{ fontFamily: 'monospace' }}>
                    [{row.intervalLow.toFixed(2)}, {row.intervalHigh.toFixed(2)}]
                  </Typography>
                  <Typography variant="caption" color="text.secondary">归一化相对值（无量纲）</Typography>
                </TableCell>
                <TableCell>
                  <Stack direction="row" spacing={0.5} alignItems="center">
                    <Chip size="small" label={row.evidenceGrade} color="info" />
                    <Typography variant="caption">{row.ruleVersion}</Typography>
                  </Stack>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
      <Box sx={{ mt: 2 }}>
        <Alert severity="warning">
          表中数值单位为归一化相对值（无量纲），不是件数或金额。还原口径只给区间与方向性影响，
          标「情景假设、不可证伪」；真实缺货日真值天然观测不到，不报「误差 X%」、不把区间中点当真值。
        </Alert>
      </Box>
    </Paper>
  );
}
