import { Alert, Box, Chip, Divider, Paper, Stack, Typography } from '@mui/material';

interface Props {
  batchId: string;
  sha256: string;
  rowCount: number;
  columnCount: number;
  skuCount: number;
  sourceRef: string;
}

export default function IngestCard({
  batchId,
  sha256,
  rowCount,
  columnCount,
  skuCount,
  sourceRef,
}: Props) {
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 2 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
          数据接入（F01）
        </Typography>
        <Chip size="small" label="临时输入 · 演示数据" color="warning" variant="outlined" />
      </Stack>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 3 }}>
        <Box>
          <Typography variant="caption" color="text.secondary">批次号 batch_id</Typography>
          <Typography variant="body2" sx={{ fontFamily: 'monospace' }}>{batchId}</Typography>
        </Box>
        <Box>
          <Typography variant="caption" color="text.secondary">文件指纹 sha256</Typography>
          <Typography variant="body2" sx={{ fontFamily: 'monospace', wordBreak: 'break-all' }}>
            {sha256}
          </Typography>
        </Box>
      </Box>
      <Divider sx={{ my: 2 }} />
      <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 3 }}>
        <Typography variant="body2">行数 <strong>{rowCount.toLocaleString()}</strong> 条</Typography>
        <Typography variant="body2">列数 <strong>{columnCount}</strong> 列</Typography>
        <Typography variant="body2">商品（SKU） <strong>{skuCount}</strong> 个</Typography>
        <Typography variant="body2">来源 <strong>{sourceRef}</strong></Typography>
      </Box>
      <Alert severity="info" sx={{ mt: 2 }}>
        34 列原样留底；known_at / 价格成本 / 渠道为模拟字段，界面统一标「模拟」，
        将来整体替换真实企业数据时接口与目录不变。
      </Alert>
    </Paper>
  );
}
