// uplift 区：只出点差 + 方向，不出统计区间与资金类结论；无实证分布显示「不可计算」。
// 展示前自检：plain_text / disclaimer 命中措辞门禁即整卡拦截，不渲染任何点差文案。
// 渐进披露：第一层只有方向与点差；五要素假设与来源明细默认收起。

import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Chip,
  Paper,
  Stack,
  Typography,
} from '@mui/material';
import type { PromoCompareData } from '../../api/scenario';
import AssumptionChips from './AssumptionChips';
import ReferencesPanel from './ReferencesPanel';
import { findBannedWording } from './wordingGate';

interface Props {
  title: string;
  discount: number;
  data: PromoCompareData;
}

type Direction = '上升' | '下降' | '持平' | '不可判定';

function directionOf(uplift: number | null): Direction {
  if (uplift === null) return '不可判定';
  if (uplift > 0) return '上升';
  if (uplift < 0) return '下降';
  return '持平';
}

function directionColor(direction: Direction): 'success' | 'error' | 'default' | 'warning' {
  if (direction === '上升') return 'success';
  if (direction === '下降') return 'error';
  if (direction === '持平') return 'default';
  return 'warning';
}

function fmt(value: number | null): string {
  return value === null ? '不可计算' : `${value > 0 ? '+' : ''}${value.toFixed(2)}`;
}

export default function UpliftCard({ title, discount, data }: Props) {
  // 展示前自检：命中即拦截整卡，且拦截提示不回显命中词，避免违禁措辞进入 DOM。
  const hits = findBannedWording(`${data.plain_text} ${data.disclaimer}`);
  if (hits.length > 0) {
    return (
      <Alert severity="error">
        措辞门禁拦截：该方案文案命中 {hits.length} 处统计区间/概率措辞，未渲染。
      </Alert>
    );
  }

  const activeWeeks = new Set(data.assumptions.flatMap((item) => item.activity_weeks));
  const affected = data.uplift_points.filter(
    (point) => point.uplift !== null && activeWeeks.has(point.horizon),
  );
  const direction = directionOf(affected.length > 0 ? (affected[0].uplift ?? null) : null);

  return (
    <Paper variant="outlined" sx={{ p: 2, height: '100%' }}>
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap sx={{ mb: 1 }}>
        <Typography variant="subtitle1" sx={{ fontWeight: 700 }}>
          {title}
        </Typography>
        <Chip size="small" variant="outlined" label={`折扣 ${discount}`} />
        <Chip
          size="small"
          label={`影响方向：${direction}`}
          color={directionColor(direction)}
        />
      </Stack>

      <Typography variant="body2" sx={{ mb: 1.5 }}>
        {data.plain_text}
      </Typography>

      <Box sx={{ mb: 1.5 }}>
        <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mb: 0.5 }}>
          受影响期点差（无促销点 → 含促销点）
        </Typography>
        {affected.length === 0 ? (
          <Typography variant="body2">当前方案未产生促销点差。</Typography>
        ) : (
          <Stack spacing={0.5}>
            {affected.map((point) => (
              <Typography key={point.horizon} variant="body2" fontFamily="monospace">
                第 {point.horizon} 期：{fmt(point.baseline_point)} → {fmt(point.promo_point)}，
                点差 {fmt(point.uplift)}（需求单位）
              </Typography>
            ))}
          </Stack>
        )}
      </Box>

      <Alert severity="info" variant="outlined" sx={{ mb: 1.5 }}>
        统计区间：不可计算（无实证分布，只给方向与点差）。本区不出资金类结论。
      </Alert>

      <Accordion disableGutters elevation={0} sx={{ border: '1px solid', borderColor: 'divider' }}>
        <AccordionSummary expandIcon={<span aria-hidden="true">▾</span>}>
          <Typography variant="body2">
            展开五要素假设与来源明细（{data.assumptions.length} 项假设 / {data.references.length} 条来源）
          </Typography>
        </AccordionSummary>
        <AccordionDetails>
          <Stack spacing={2}>
            {data.assumptions.length === 0 ? (
              <Typography variant="body2">本次响应未附假设；无假设不出实证结论。</Typography>
            ) : (
              data.assumptions.map((assumption, index) => (
                <AssumptionChips key={`${assumption.source_ref}-${index}`} assumption={assumption} />
              ))
            )}
            <ReferencesPanel references={data.references} />
          </Stack>
        </AccordionDetails>
      </Accordion>

      <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 1.5 }}>
        {data.disclaimer}
      </Typography>
    </Paper>
  );
}
