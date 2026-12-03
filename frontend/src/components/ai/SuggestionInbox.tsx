import { Alert, Grid, List, ListItemButton, ListItemText, Paper, Stack, Typography } from '@mui/material';
import FeedbackLoopPanel from './FeedbackLoopPanel';
import ReviewThreeChecks from './ReviewThreeChecks';
import SuggestionBadge from './SuggestionBadge';
import type {
  ConfirmPayload,
  FeedbackItem,
  NegativeExample,
  RejectPayload,
  RevokePayload,
  StateEvent,
  Suggestion,
} from './types';

interface Props {
  suggestions: Suggestion[];
  selectedId: string | null;
  history: StateEvent[];
  feedback: FeedbackItem[];
  negativeExamples: NegativeExample[];
  canConfirm: boolean;
  onSelect: (suggestionId: string) => void;
  onConfirm: (suggestionId: string, payload: ConfirmPayload) => void;
  onReject: (suggestionId: string, payload: RejectPayload) => void;
  onRevoke: (suggestionId: string, payload: RevokePayload) => void;
}

/** 建议箱工作台：SLA 排序由后端保证，待审优先；已确认/驳回/撤销沉底。 */
export default function SuggestionInbox({
  suggestions,
  selectedId,
  history,
  feedback,
  negativeExamples,
  canConfirm,
  onSelect,
  onConfirm,
  onReject,
  onRevoke,
}: Props) {
  const selected = suggestions.find((item) => item.suggestion_id === selectedId) ?? null;
  return (
    <Grid container spacing={2} data-testid="suggestion-inbox">
      <Grid item xs={12} md={5}>
        <Paper variant="outlined" sx={{ p: 1 }}>
          <Typography variant="subtitle1" gutterBottom>
            AI 建议箱（按 SLA 排序，待审优先）
          </Typography>
          <List dense>
            {suggestions.length === 0 && (
              <Alert severity="info">暂无建议</Alert>
            )}
            {suggestions.map((item) => (
              <ListItemButton
                key={item.suggestion_id}
                selected={item.suggestion_id === selectedId}
                onClick={() => onSelect(item.suggestion_id)}
              >
                <ListItemText
                  primary={`${item.suggestion_type} · ${item.state}`}
                  secondary={`${item.urgency} · 剩余 ${item.sla_remaining?.toFixed(1) ?? '—'} 工作小时 · audit_ref=${item.audit_ref.slice(0, 8)}…`}
                />
              </ListItemButton>
            ))}
          </List>
        </Paper>
      </Grid>
      <Grid item xs={12} md={7}>
        {selected === null ? (
          <Alert severity="info">请选择一条建议查看审核三查与状态轨迹</Alert>
        ) : (
          <Stack spacing={2}>
            <Paper variant="outlined" sx={{ p: 2 }}>
              <SuggestionBadge suggestion={selected} />
              <Typography variant="caption" color="text.secondary" display="block" sx={{ mt: 1 }}>
                source_refs {selected.source_refs.length} 条 · evidence_refs {selected.evidence_refs.length} 条
                · model_version {selected.model_version} · prompt {selected.prompt_template_version}
              </Typography>
            </Paper>
            <Paper variant="outlined" sx={{ p: 2 }}>
              <ReviewThreeChecks
                suggestion={selected}
                canConfirm={canConfirm}
                onConfirm={(payload) => onConfirm(selected.suggestion_id, payload)}
                onReject={(payload) => onReject(selected.suggestion_id, payload)}
                onRevoke={(payload) => onRevoke(selected.suggestion_id, payload)}
              />
            </Paper>
            <Paper variant="outlined" sx={{ p: 2 }}>
              <Typography variant="subtitle2" gutterBottom>
                状态轨迹（append-only）
              </Typography>
              <Stack spacing={0.5}>
                {history.map((event, index) => (
                  <Typography key={`${event.action}-${index}`} variant="caption" fontFamily="monospace">
                    {event.action}: {event.from_state ?? '∅'} → {event.to_state} · {event.actor_role}
                  </Typography>
                ))}
                {history.length === 0 && (
                  <Typography variant="caption" color="text.secondary">暂无轨迹</Typography>
                )}
              </Stack>
            </Paper>
            <Paper variant="outlined" sx={{ p: 2 }}>
              <FeedbackLoopPanel feedback={feedback} negativeExamples={negativeExamples} />
            </Paper>
          </Stack>
        )}
      </Grid>
    </Grid>
  );
}
