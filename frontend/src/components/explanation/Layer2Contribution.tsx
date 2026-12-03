import {
  Alert,
  Box,
  Chip,
  LinearProgress,
  Paper,
  Stack,
  Typography,
} from '@mui/material';
import { asArray, asRecord, asString } from './types';
import type { Contribution } from './types';

interface Props {
  content: Record<string, unknown>;
}

function toContributions(value: unknown[]): Contribution[] {
  return value.flatMap((item) => {
    const row = asRecord(item);
    const feature = asString(row.feature);
    const share = row.value;
    if (!feature || typeof share !== 'number' || !Number.isFinite(share)) return [];
    return [
      {
        feature,
        value: share,
        direction: asString(row.direction) || '未定（无符号贡献）',
        method: asString(row.method),
      },
    ];
  });
}

/** 第 2 层：贡献条；engine 原样展示，降级实现绝不伪装成 TreeSHAP。 */
export default function Layer2Contribution({ content }: Props) {
  const engine = asString(content.engine) || '未标注';
  const isShap = content.is_shap === true;
  const contributions = toContributions(asArray(content.contributions));
  const note = asString(content.note);
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
        <Typography variant="subtitle1">第 2 层 · 模型归因</Typography>
        <Chip
          size="small"
          label={`引擎：${engine}`}
          color={isShap ? 'success' : 'warning'}
          variant="outlined"
        />
        <Chip size="small" label="模型归因，非因果" color="default" />
      </Stack>
      {!isShap && (
        <Alert severity="warning" sx={{ mb: 1 }}>
          当前不是 TreeSHAP：使用等价特征贡献实现，仅作模型归因，不作因果结论。
        </Alert>
      )}
      {contributions.length === 0 ? (
        <Alert severity="info">证据不足：未取到对齐特征矩阵，不渲染贡献条。</Alert>
      ) : (
        <Stack spacing={1}>
          {contributions.map((item) => (
            <Box key={item.feature}>
              <Stack direction="row" justifyContent="space-between">
                <Typography variant="body2">{item.feature}</Typography>
                <Typography variant="caption">
                  {(item.value * 100).toFixed(1)}% · {item.direction}
                </Typography>
              </Stack>
              <LinearProgress
                variant="determinate"
                value={Math.min(100, Math.max(0, item.value * 100))}
                aria-label={`${item.feature} 贡献份额`}
              />
            </Box>
          ))}
        </Stack>
      )}
      {note && (
        <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
          {note}
        </Typography>
      )}
    </Paper>
  );
}
