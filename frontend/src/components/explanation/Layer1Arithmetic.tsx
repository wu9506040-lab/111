import { Alert, Box, Paper, Stack, Table, TableBody, TableCell, TableRow, Typography } from '@mui/material';
import { asNumber, asString } from './types';

interface Props {
  content: Record<string, unknown>;
  evidenceLevel: string;
}

const ITEMS: { key: string; label: string }[] = [
  { key: 'baseline', label: '基线水平' },
  { key: 'trend', label: '趋势分量' },
  { key: 'seasonality', label: '季节分量' },
  { key: 'event_lift', label: '事件增量' },
  { key: 'residual', label: '残差' },
];

/** 第 1 层：硬恒等式分解；证据不足时完全不显示数字位。 */
export default function Layer1Arithmetic({ content, evidenceLevel }: Props) {
  const identityError = asNumber(content.identity_error);
  const insufficient = identityError === null || evidenceLevel === '证据不足';
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Typography variant="subtitle1" gutterBottom>
        第 1 层 · 算术分解（恒等式，100% 可信）
      </Typography>
      {insufficient ? (
        <Alert severity="info">
          证据不足 / 不可判定：分量未取到，不显示任何数字位（施工图纸 §6.8）
        </Alert>
      ) : (
        <Stack spacing={1}>
          <Table size="small">
            <TableBody>
              {ITEMS.map(({ key, label }) => (
                <TableRow key={key}>
                  <TableCell>{label}</TableCell>
                  <TableCell align="right">{asNumber(content[key]) ?? '—'}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
          <Box>
            <Typography variant="caption" color="text.secondary">
              恒等式误差 = {identityError}（纯加法，必须为 0）
            </Typography>
          </Box>
        </Stack>
      )}
      <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
        {asString(content.note) || '预测值 = 基线水平 + 趋势 + 季节 + 事件增量 + 残差'}
      </Typography>
    </Paper>
  );
}
