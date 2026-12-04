import { Alert, Box, MenuItem, Paper, Stack, TextField, Typography } from '@mui/material';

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
          选择范围
        </Typography>
      </Stack>
      <Box sx={{ display: 'flex', flexWrap: 'wrap', gap: 2 }}>
        <TextField
          size="small"
          label="数据截止日期（as_of）"
          type="datetime-local"
          value={asOf}
          onChange={(event) => onAsOfChange(event.target.value)}
          sx={{ minWidth: 260 }}
          InputLabelProps={{ shrink: true }}
          helperText="选一个日期，系统只用它之前已知的数据"
        />
        <TextField
          size="small"
          select
          label="商品"
          value={selectedProduct}
          onChange={(event) => onProductChange(event.target.value)}
          sx={{ minWidth: 180 }}
        >
          <MenuItem value="">全部商品（101 个）</MenuItem>
          {products.map((product) => (
            <MenuItem key={product} value={product}>
              商品 {product}
            </MenuItem>
          ))}
        </TextField>
      </Box>
      {!asOf && (
        <Alert severity="info" sx={{ mt: 2 }}>
          还没选日期。不选系统不会取数；选一个日期，系统只用它之前已知的数据。
        </Alert>
      )}
    </Paper>
  );
}
