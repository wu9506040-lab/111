// 五要素假设标注：折扣 / 活动周次 / 活动类型 / 证据等级 / 来源引用。
// 证据等级越低，可信度提示越明显；模拟数据带独立水印，不进实证结论。

import { Alert, Box, Chip, Stack, Typography } from '@mui/material';
import type { PromoAssumptionData } from '../../api/scenario';

interface GradeMeta {
  color: 'success' | 'warning' | 'error';
  severity: 'success' | 'warning' | 'error';
  hint: string;
  watermark: boolean;
}

function gradeMeta(grade: string): GradeMeta {
  if (grade === '实证') {
    return {
      color: 'success',
      severity: 'success',
      hint: '实证：来自可溯源的历史促销记录。',
      watermark: false,
    };
  }
  if (grade === '人工假设') {
    return {
      color: 'warning',
      severity: 'warning',
      hint: '人工假设：这是客户录入的情景设定，不是实证结论；活动未结束前只给方向与点差。',
      watermark: false,
    };
  }
  if (grade === '模拟') {
    return {
      color: 'warning',
      severity: 'warning',
      hint: '模拟水印：该字段来自演示数据，不作为真实证据，不进入实证结论。',
      watermark: true,
    };
  }
  return {
    color: 'error',
    severity: 'error',
    hint: `未知证据等级「${grade || '空'}」按最低可信度处理，不进入实证结论。`,
    watermark: true,
  };
}

interface Props {
  assumption: PromoAssumptionData;
}

export default function AssumptionChips({ assumption }: Props) {
  const meta = gradeMeta(assumption.evidence_grade);
  const weeks = assumption.activity_iso_weeks ?? [];
  const weekText =
    assumption.activity_weeks.length > 0
      ? assumption.activity_weeks
          .map((horizon, index) => `第 ${horizon} 期${weeks[index] ? ` · ${weeks[index]}` : ''}`)
          .join('；')
      : '未标注';

  return (
    <Box>
      <Typography variant="subtitle2" sx={{ mb: 1 }}>
        五要素假设（缺一不渲染）
      </Typography>
      <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap sx={{ mb: 1.5 }}>
        <Chip size="small" label={`折扣 ${assumption.discount}`} variant="outlined" />
        <Chip size="small" label={`活动周次：${weekText}`} variant="outlined" />
        <Chip size="small" label={`活动类型：${assumption.activity_type}`} variant="outlined" />
        <Chip
          size="small"
          label={`证据等级：${assumption.evidence_grade}`}
          color={meta.color}
        />
        <Chip
          size="small"
          label={`来源：${assumption.source_ref}`}
          variant="outlined"
          title={assumption.source_ref}
        />
        {meta.watermark && <Chip size="small" label="演示数据 · 模拟水印" color="warning" />}
      </Stack>
      <Alert severity={meta.severity} variant="outlined">
        {meta.hint}
      </Alert>
    </Box>
  );
}
