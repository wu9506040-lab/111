import { Chip, Stack, Typography } from '@mui/material';
import type { SourceMarkValue } from './referenceTypes';

interface Props {
  mark: SourceMarkValue;
}

/** 来源标记：严格二值——借历史 / 仅自身，不产生第三种来源状态。 */
export default function SourceMark({ mark }: Props) {
  const borrowed = mark === '借历史';
  const hint = borrowed
    ? '来源：借历史（有相似品，借同生命周期阶段历史合成）'
    : '来源：仅自身（无可借相似品，只用自身短历史）';

  return (
    <Stack
      direction="row"
      spacing={1}
      alignItems="center"
      flexWrap="wrap"
      useFlexGap
      data-testid="source-mark"
    >
      <Chip
        size="small"
        variant="outlined"
        color={borrowed ? 'primary' : 'default'}
        label={`来源标记：${borrowed ? '借历史' : '仅自身'}`}
        data-testid="source-mark-chip"
      />
      <Typography variant="caption" color="text.secondary" data-testid="source-mark-hint">
        {hint}
      </Typography>
    </Stack>
  );
}
