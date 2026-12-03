import { Box, Chip, Tooltip } from '@mui/material';
import type { EvidenceGrade } from './types';

interface Props {
  grade: string;
  suffix?: string;
}

const COLORS: Record<string, 'success' | 'warning' | 'error' | 'default' | 'info'> = {
  实证: 'success',
  品类默认: 'warning',
  人工假设: 'error',
  证据不足: 'error',
  模拟: 'info',
};

/** 证据等级标：三档统一标签；模拟字段强制带"模拟 / 情景假设"水印（W6）。 */
export default function EvidenceGradeTag({ grade, suffix }: Props) {
  const color = COLORS[grade] ?? 'default';
  const isSimulated = grade === '模拟' || grade === '人工假设';
  return (
    <Box component="span" sx={{ display: 'inline-flex', alignItems: 'center', gap: 0.5 }}>
      <Chip size="small" label={grade || '未知等级'} color={color} variant="outlined" />
      {isSimulated && (
        <Tooltip title="模拟 / 情景假设，不是证据，不进入净损益或 ROI 结论">
          <Chip size="small" label="模拟 / 情景假设" color="info" variant="filled" />
        </Tooltip>
      )}
      {suffix && <Chip size="small" label={suffix} variant="outlined" />}
    </Box>
  );
}

export type { EvidenceGrade };
