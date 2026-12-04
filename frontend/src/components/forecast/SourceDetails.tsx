import {
  Accordion,
  AccordionDetails,
  AccordionSummary,
  Alert,
  Box,
  Chip,
  Divider,
  Paper,
  Stack,
  Typography,
} from '@mui/material';
import ConvergenceView from './ConvergenceView';
import ImportStageNotice from './ImportStageNotice';
import SourceMark from './SourceMark';
import {
  missingSourceItems,
  ownCredibilityText,
  sourceItemText,
  type SourceDetailsProps,
  type SourceItemKey,
  type SourceNote,
} from './referenceTypes';

const SOURCE_ITEMS: { key: SourceItemKey; label: string }[] = [
  { key: 'similar_items', label: '相似品清单' },
  { key: 'similarity_basis', label: '相似度依据' },
  { key: 'borrowed_interval', label: '借用历史区间' },
  { key: 'synthesis_method', label: '合成方法' },
];

/** 来源区：按三档分流，默认收起来源明细，展开才看四项与收敛过程。 */
export default function SourceDetails({
  tier,
  reference,
  formal_interval,
  min_history_rejected,
  import_stage,
  default_expanded = false,
}: SourceDetailsProps) {
  // A 档：只出正式区间，不出现任何参考标注。
  if (tier === 'A') {
    return (
      <Paper variant="outlined" sx={{ p: 2 }} data-testid="tier-a-panel">
        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          <Chip size="small" variant="outlined" color="success" label="A 档 · 历史与样本充足" />
          <Chip size="small" label="正式区间" data-testid="formal-interval-tag" />
        </Stack>
        <Typography variant="h6" sx={{ mt: 1.5 }} data-testid="formal-interval-text">
          {formal_interval ?? '按正式区间呈现（本期未返回区间原文）'}
        </Typography>
        <Typography variant="caption" color="text.secondary">
          该商品历史与样本已达门槛，按正式区间呈现。
        </Typography>
      </Paper>
    );
  }

  // C 档：历史不足最低门槛，整档不渲染任何数字位。
  if (tier === 'C') {
    return (
      <Paper variant="outlined" sx={{ p: 2 }} data-testid="tier-c-panel">
        <Stack spacing={1.5}>
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
            <Chip size="small" variant="outlined" color="error" label="C 档 · 历史不足最低门槛" />
          </Stack>
          <Alert severity="error" data-testid="c-reject-notice">
            {min_history_rejected
              ? '历史不足最低门槛，拒绝出数。本档不给出任何数字位。'
              : '历史不足最低门槛，暂不出数。'}
          </Alert>
          <Typography variant="body2" data-testid="c-upgrade-hint">
            攒够历史后，可借相似品建基线，再给出结果。
          </Typography>
        </Stack>
      </Paper>
    );
  }

  // B 档：来源四项 + 收敛过程 + 参考值水印 + 升级条件 + 导入期确认。
  if (reference === null) {
    return (
      <Paper variant="outlined" sx={{ p: 2 }} data-testid="tier-b-panel">
        <Alert severity="warning">未返回来源明细，证据不足，不出数。</Alert>
      </Paper>
    );
  }

  const missing = missingSourceItems(reference.source_note);
  const note: SourceNote = reference.source_note;

  return (
    <Stack spacing={2} data-testid="tier-b-panel">
      <Paper variant="outlined" sx={{ p: 2 }}>
        <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
          <Chip size="small" variant="outlined" color="warning" label="B 档 · 历史偏短" />
          <Chip
            size="small"
            color="warning"
            label="参考值"
            data-testid="reference-watermark"
          />
          <Chip size="small" variant="outlined" label={`范围：${reference.series_id}`} />
        </Stack>

        {missing.length > 0 ? (
          <Alert severity="error" sx={{ mt: 1.5 }} data-testid="source-incomplete-notice">
            来源四项不齐：{missing.join('、')}；按约定缺一不出数。
          </Alert>
        ) : (
          <Typography variant="h6" sx={{ mt: 1.5 }} data-testid="reference-point-text">
            参考值 {reference.reference_point} （非统计区间，不作承诺）
          </Typography>
        )}

        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }} data-testid="reference-reason">
          为什么给这个数：{reference.reason}
        </Typography>
      </Paper>

      <SourceMark mark={reference.convergence.source_mark} />

      {/* 来源等级与商品自身可信度分栏呈现，不合并为笼统结论。 */}
      <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
        <Box flex={1} sx={{ p: 1.5, border: '1px solid', borderColor: 'divider', borderRadius: 1 }} data-testid="source-grade">
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }}>
            来源等级
          </Typography>
          <Typography variant="body2">{note.source_grade}</Typography>
        </Box>
        <Box flex={1} sx={{ p: 1.5, border: '1px solid', borderColor: 'divider', borderRadius: 1 }} data-testid="own-credibility">
          <Typography variant="caption" color="text.secondary" sx={{ display: 'block' }}>
            商品自身可信度
          </Typography>
          <Typography variant="body2">{ownCredibilityText(note)}</Typography>
        </Box>
      </Stack>

      <Alert severity="info" data-testid="upgrade-condition">
        升级条件：{reference.upgrade_condition}
      </Alert>

      <Accordion
        disableGutters
        elevation={0}
        defaultExpanded={default_expanded}
        TransitionProps={{ unmountOnExit: true }}
        sx={{ border: '1px solid', borderColor: 'divider' }}
        data-testid="source-details-accordion"
      >
        <AccordionSummary expandIcon={<span aria-hidden="true">▾</span>}>
          <Typography variant="body2">
            来源四项与收敛过程（默认收起，展开看明细）
          </Typography>
        </AccordionSummary>
        <AccordionDetails>
          <Stack spacing={1}>
            {SOURCE_ITEMS.map((item) => (
              <Accordion
                key={item.key}
                disableGutters
                elevation={0}
                TransitionProps={{ unmountOnExit: true }}
                sx={{ border: '1px solid', borderColor: 'divider' }}
                data-testid={`source-item-${item.key}`}
              >
                <AccordionSummary expandIcon={<span aria-hidden="true">▾</span>}>
                  <Typography variant="body2">{item.label}（逐条展开）</Typography>
                </AccordionSummary>
                <AccordionDetails>
                  <Typography variant="body2" color="text.secondary" data-testid={`source-item-text-${item.key}`}>
                    {sourceItemText(note, item.key)}
                  </Typography>
                </AccordionDetails>
              </Accordion>
            ))}
            <Divider sx={{ my: 1 }} />
            <ConvergenceView convergence={reference.convergence} />
          </Stack>
        </AccordionDetails>
      </Accordion>

      <ImportStageNotice importStage={Boolean(import_stage)} />
    </Stack>
  );
}
