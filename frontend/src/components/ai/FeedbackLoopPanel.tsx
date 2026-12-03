import { Alert, Box, Chip, List, ListItem, ListItemText, Stack, Typography } from '@mui/material';
import type { FeedbackItem, NegativeExample } from './types';

interface Props {
  feedback: FeedbackItem[];
  negativeExamples: NegativeExample[];
}

/** 驳回回流：展示理由码 / 文本 / 指纹与生成前的负向样例（纯文本，非数据源）。 */
export default function FeedbackLoopPanel({ feedback, negativeExamples }: Props) {
  return (
    <Box data-testid="feedback-loop-panel">
      <Typography variant="subtitle1" gutterBottom>
        驳回回流闭环
      </Typography>
      <Alert severity="info" sx={{ mb: 1 }}>
        反馈仅提供文本理由，不进入任何数值字段与 evidence_refs；指纹相同且未撤销 → IDEMPOTENT_HIT。
      </Alert>
      <Typography variant="subtitle2">最近驳回（append-only）</Typography>
      <List dense>
        {feedback.length === 0 && <ListItem><ListItemText primary="暂无驳回反馈" /></ListItem>}
        {feedback.map((item) => (
          <ListItem key={item.feedback_id} divider>
            <ListItemText
              primary={`${item.reject_reason_code} · ${item.reject_reason_text}`}
              secondary={`指纹 ${item.payload_digest.slice(0, 16)}… · ${item.review_by} · ${item.created_at}`}
            />
          </ListItem>
        ))}
      </List>
      <Typography variant="subtitle2" sx={{ mt: 2 }}>
        下次生成上下文（≤50 条 / ≤90 天）
      </Typography>
      <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
        {negativeExamples.map((example, index) => (
          <Chip
            key={`${example.reject_reason_code}-${index}`}
            size="small"
            label={`${example.reject_reason_code}: ${example.reason_text}`}
          />
        ))}
        {negativeExamples.length === 0 && (
          <Typography variant="body2" color="text.secondary">无负向样例</Typography>
        )}
      </Stack>
    </Box>
  );
}
