import { Alert, Chip, Stack, Tooltip, Typography } from '@mui/material';
import type { SlaAlert, Suggestion, Urgency } from './types';
import { STATE_LABEL, URGENCY_LABEL } from './types';

interface Props {
  suggestion: Suggestion;
}

const ALERT_COLOR: Record<SlaAlert, 'default' | 'warning' | 'error' | 'info'> = {
  NONE: 'default',
  YELLOW: 'warning',
  REMIND: 'warning',
  OVERDUE: 'error',
  ESCALATE: 'error',
};

/** 常驻标注：confidence 只是排序参考，永远不是证据等级（§6.11 / 决策 84）。 */
export default function SuggestionBadge({ suggestion }: Props) {
  const alert: SlaAlert = suggestion.sla_alert ?? 'NONE';
  const remaining = suggestion.sla_remaining;
  const urgency: Urgency = suggestion.urgency;
  return (
    <Stack spacing={0.75}>
      <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
        <Chip size="small" label={STATE_LABEL[suggestion.state]} />
        <Chip size="small" color={ALERT_COLOR[alert]} label={URGENCY_LABEL[urgency]} />
        <Chip
          size="small"
          variant="outlined"
          color="info"
          label="仅为排序参考，非证据等级"
        />
        <Tooltip title={`confidence=${suggestion.confidence.toFixed(2)}（排序参考）`}>
          <Typography variant="caption" color="text.secondary">
            排序分 {suggestion.confidence.toFixed(2)}
          </Typography>
        </Tooltip>
      </Stack>
      {remaining !== undefined && (
        <Alert severity={alert === 'NONE' ? 'success' : alert === 'OVERDUE' || alert === 'ESCALATE' ? 'error' : 'warning'}>
          {remaining < 0
            ? `已超时 ${Math.abs(remaining).toFixed(1)} 工作小时`
            : `SLA 剩余 ${remaining.toFixed(1)} 工作小时`}
        </Alert>
      )}
      {suggestion.insufficient_evidence && (
        <Alert severity="info">证据不足：不返回数值、不给确定因果（§10.8.3）</Alert>
      )}
    </Stack>
  );
}
