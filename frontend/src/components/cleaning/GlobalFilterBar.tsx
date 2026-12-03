import { Alert, Box, Chip, MenuItem, Paper, Stack, TextField, Typography } from '@mui/material';

interface Props {
  asOf: string;
  onAsOfChange: (value: string) => void;
  products: string[];
  selectedProduct: string;
  onProductChange: (value: string) => void;
}

export default function GlobalFilterBar({
  asOf,
  onAsOfChange,
  products,
  selectedProduct,
  onProductChange,
}: Props) {
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" alignItems="center" spacing={1} sx={{ mb: 2 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
          全局筛选条
        </Typography>
        <Chip size="small" label="as_of 无默认值" color="warning" variant="outlined" />
      </Stack>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 2 }}>
        <TextField
          size="small"
          label="知识边界 as_of（必填）"
          type="datetime-local"
          value={asOf}
          onChange={(event) => onAsOfChange(event.target.value)}
          sx={{ minWidth: 260 }}
          InputLabelProps={{ shrink: true }}
          helperText="无默认值，不预填；缺失视为防泄漏违规"
        />
        <TextField
          size="small"
          select
          label="product_id"
          value={selectedProduct}
          onChange={(event) => onProductChange(event.target.value)}
          sx={{ minWidth: 180 }}
        >
          <MenuItem value="">全部 SKU（101 个）</MenuItem>
          {products.map((product) => (
            <MenuItem key={product} value={product}>
              SKU {product}
            </MenuItem>
          ))}
        </TextField>
      </Box>
      {!asOf && (
        <Alert severity="info" sx={{ mt: 2 }}>
          尚未选择 as_of：按 T01 约定选择器无默认值，未选时不发起任何取数请求。
        </Alert>
      )}
    </Paper>
  );
}
