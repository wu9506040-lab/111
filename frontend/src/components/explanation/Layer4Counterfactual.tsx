import { Alert, Box, Paper, Stack, Typography } from '@mui/material';
import EvidenceGradeTag from './EvidenceGradeTag';
import { asString } from './types';
import type { CounterfactualData } from './types';

interface Props {
  content: Record<string, unknown>;
}

function toCounterfactual(content: Record<string, unknown>): CounterfactualData {
  const rawInterval = content.interval;
  const interval =
    Array.isArray(rawInterval) && rawInterval.length === 2
      ? rawInterval.filter((v): v is number => typeof v === 'number' && Number.isFinite(v))
      : [];
  return {
    scenario: asString(content.scenario),
    answer: asString(content.answer),
    evidence_level: asString(content.evidence_level),
    evidence_grade: asString(content.evidence_grade),
    interval: interval.length === 2 ? interval : null,
    has_numeric: content.has_numeric === true,
    note: asString(content.note),
  };
}

/** 第 4 层：反事实卡。无识别条件时界面不留任何数字位。 */
export default function Layer4Counterfactual({ content }: Props) {
  const data = toCounterfactual(content);
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Typography variant="subtitle1" gutterBottom>
        第 4 层 · 反事实（情景假设）
      </Typography>
      <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
        <EvidenceGradeTag grade={data.evidence_grade || '证据不足'} />
        <Typography variant="body2">{data.scenario || '如果关键事件未发生'}</Typography>
      </Stack>
      {!data.has_numeric || data.interval === null ? (
        <Alert severity="info">
          {data.answer || '证据不足 / 情景假设'}：无对照实验或明确识别假设，不给数字、不画区间。
        </Alert>
      ) : (
        <Box sx={{ mt: 1 }}>
          <Alert severity="warning">
            情景区间 [{data.interval[0]}, {data.interval[1]}]：不是点估计、不是预测、不是因果。
          </Alert>
          <Typography variant="caption" color="text.secondary">
            {data.note}
          </Typography>
        </Box>
      )}
      <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
        红线：不进入净损益排名或 ROI 结论（施工图纸 §6.8）。
      </Typography>
    </Paper>
  );
}
