import {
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
import type { QualityFlag, TagResultRow } from './types';

interface Props {
  rows: TagResultRow[];
}

const FLAG_COLORS: Record<QualityFlag, 'success' | 'info' | 'warning' | 'default'> = {
  实测: 'success',
  派生: 'info',
  估算: 'warning',
  填补: 'default',
};

export default function QualityTagPanel({ rows }: Props) {
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 2 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
          打标签结果（F02 第 12 步）
        </Typography>
        <Chip size="small" label="实测 / 派生 / 估算 / 填补" variant="outlined" />
      </Stack>
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>SKU</TableCell>
              <TableCell>发生日</TableCell>
              <TableCell>status</TableCell>
              <TableCell>quality_flag</TableCell>
              <TableCell>更正原因</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {rows.map((row) => (
              <TableRow key={`${row.productId}-${row.occurredAt}`} hover>
                <TableCell>{row.productId}</TableCell>
                <TableCell>{row.occurredAt}</TableCell>
                <TableCell>{row.status}</TableCell>
                <TableCell>
                  <Chip size="small" color={FLAG_COLORS[row.qualityFlag]} label={row.qualityFlag} />
                </TableCell>
                <TableCell>
                  <Typography variant="caption">{row.reason}</Typography>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
  );
}
