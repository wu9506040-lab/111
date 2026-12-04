// 来源引用：逐条可展开，只存引用与证据标注，不复制折扣 / 销量等业务数值。
// 渐进披露：默认全部收起，展开才看明细。

import { Accordion, AccordionDetails, AccordionSummary, Box, Chip, Stack, Typography } from '@mui/material';
import type { AssumptionRefData } from '../../api/scenario';

interface Props {
  references: AssumptionRefData[];
}

export default function ReferencesPanel({ references }: Props) {
  if (references.length === 0) {
    return (
      <Typography variant="caption" color="text.secondary">
        本次响应未附来源引用；无实证分布时区间显示「不可计算」。
      </Typography>
    );
  }

  return (
    <Box>
      <Typography variant="subtitle2" sx={{ mb: 1 }}>
        来源引用（逐条展开，默认收起）
      </Typography>
      <Stack spacing={0.5}>
        {references.map((ref) => (
          <Accordion
            key={ref.ref_id}
            disableGutters
            elevation={0}
            sx={{ border: '1px solid', borderColor: 'divider' }}
          >
            <AccordionSummary expandIcon={<span aria-hidden="true">▾</span>}>
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                <Typography variant="body2">{ref.ref_id}</Typography>
                <Chip size="small" variant="outlined" label={ref.origin_type} />
                <Chip
                  size="small"
                  label={ref.evidence_grade}
                  color={ref.evidence_grade === '实证' ? 'success' : 'warning'}
                />
              </Stack>
            </AccordionSummary>
            <AccordionDetails>
              <Typography variant="body2" color="text.secondary">
                {ref.note}
              </Typography>
            </AccordionDetails>
          </Accordion>
        ))}
      </Stack>
    </Box>
  );
}
