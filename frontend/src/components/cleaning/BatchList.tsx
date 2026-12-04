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
import type { BatchItem } from './types';

interface Props {
  batches: BatchItem[];
}

export default function BatchList({ batches }: Props) {
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 2 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
          批次列表（F01 / F07）
        </Typography>
        <Chip size="small" label="批次号为追溯根" variant="outlined" />
      </Stack>
      <TableContainer>
        <Table size="small">
          <TableHead>
            <TableRow>
              <TableCell>批次号</TableCell>
              <TableCell>来源</TableCell>
              <TableCell align="right">行数</TableCell>
              <TableCell>sha256（前 16 位）</TableCell>
              <TableCell>状态</TableCell>
              <TableCell>接入时间</TableCell>
            </TableRow>
          </TableHead>
          <TableBody>
            {batches.map((batch) => (
              <TableRow key={batch.batchId} hover>
                <TableCell sx={{ fontFamily: 'monospace' }}>{batch.batchId}</TableCell>
                <TableCell>{batch.sourceType}</TableCell>
                <TableCell align="right">{batch.rowCount.toLocaleString()} 条</TableCell>
                <TableCell sx={{ fontFamily: 'monospace' }}>{batch.sha256.slice(0, 16)}…</TableCell>
                <TableCell>
                  <Chip size="small" color="success" label={batch.status} />
                </TableCell>
                <TableCell>{batch.ingestedAt}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </TableContainer>
    </Paper>
  );
}
