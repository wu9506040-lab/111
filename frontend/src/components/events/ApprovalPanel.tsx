import { useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Paper,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import type { Declaration, Envelope } from './types';

interface Props {
  apiBase: string;
}

interface AuditRecord {
  approval_ref: string;
  action: string;
  decision?: string;
  reason?: string | null;
  at: string;
}

/** 审批声明：发起→待审批→批准/驳回；驳回理由必填，审计可点开。 */
export default function ApprovalPanel({ apiBase }: Props) {
  const [eventId, setEventId] = useState('');
  const [businessKnownAt, setBusinessKnownAt] = useState('');
  const [source, setSource] = useState('');
  const [reviewRef, setReviewRef] = useState('');
  const [decision, setDecision] = useState<'APPROVED' | 'REJECTED'>('APPROVED');
  const [reason, setReason] = useState('');
  const [declaration, setDeclaration] = useState<Declaration | null>(null);
  const [audit, setAudit] = useState<AuditRecord[]>([]);
  const [error, setError] = useState('');

  const declare = async () => {
    setError('');
    try {
      const response = await fetch(
        `${apiBase}/v1/events/${encodeURIComponent(eventId)}/declare-business-known`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({
            business_known_at: businessKnownAt,
            business_known_source: source,
          }),
        },
      );
      const payload = (await response.json()) as Envelope<Declaration>;
      if (!response.ok || payload.code !== 'OK') {
        setError(`${payload.code}: ${payload.message}`);
        return;
      }
      setDeclaration(payload.data);
      setReviewRef(payload.data.approval_ref);
    } catch (cause) {
      setError(`发起审批失败：${String(cause)}`);
    }
  };

  const decide = async () => {
    setError('');
    try {
      const response = await fetch(
        `${apiBase}/v1/events/approvals/${encodeURIComponent(reviewRef)}/decide`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ decision, reason: reason || null }),
        },
      );
      const payload = (await response.json()) as Envelope<{ status: string }>;
      if (!response.ok || payload.code !== 'OK') {
        setError(`${payload.code}: ${payload.message}`);
        return;
      }
      await loadAudit();
    } catch (cause) {
      setError(`审批失败：${String(cause)}`);
    }
  };

  const loadAudit = async () => {
    setError('');
    try {
      const response = await fetch(
        `${apiBase}/v1/events/approvals/${encodeURIComponent(reviewRef)}/audit`,
      );
      const payload = (await response.json()) as Envelope<AuditRecord[]>;
      if (!response.ok || payload.code !== 'OK') {
        setError(`${payload.code}: ${payload.message}`);
        return;
      }
      setAudit(payload.data);
    } catch (cause) {
      setError(`读取审计失败：${String(cause)}`);
    }
  };

  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Typography variant="subtitle1">业务可知时间审批</Typography>
        <TextField
          size="small"
          label="事件 ID"
          value={eventId}
          onChange={(event) => setEventId(event.target.value)}
        />
        <TextField
          size="small"
          label="business_known_at（≤ known_at）"
          placeholder="2026-03-20T00:00:00Z"
          value={businessKnownAt}
          onChange={(event) => setBusinessKnownAt(event.target.value)}
        />
        <TextField
          size="small"
          label="来源说明 *"
          value={source}
          onChange={(event) => setSource(event.target.value)}
        />
        <Box>
          <Button variant="outlined" onClick={() => void declare()}>
            发起审批
          </Button>
        </Box>
        {declaration && (
          <Alert severity="info">
            审批引用 {declaration.approval_ref} · 状态 {declaration.status}（批准后回填事件三字段）
          </Alert>
        )}
        <TextField
          size="small"
          label="待审批引用"
          value={reviewRef}
          onChange={(event) => setReviewRef(event.target.value)}
        />
        <Stack direction="row" spacing={2}>
          <Button
            variant={decision === 'APPROVED' ? 'contained' : 'outlined'}
            onClick={() => setDecision('APPROVED')}
          >
            批准
          </Button>
          <Button
            variant={decision === 'REJECTED' ? 'contained' : 'outlined'}
            onClick={() => setDecision('REJECTED')}
          >
            驳回
          </Button>
          <Button onClick={() => void decide()}>提交决定</Button>
          <Button onClick={() => void loadAudit()}>查看审计</Button>
        </Stack>
        {decision === 'REJECTED' && (
          <TextField
            size="small"
            label="驳回理由（必填）"
            value={reason}
            onChange={(event) => setReason(event.target.value)}
          />
        )}
        {audit.length > 0 && (
          <Box component="ul" sx={{ mt: 0, pl: 2 }}>
            {audit.map((item, index) => (
              <li key={`${item.approval_ref}-${item.action}-${index}`}>
                <Typography variant="caption">
                  {item.action} · {item.decision || '—'} · {item.at}
                  {item.reason ? ` · ${item.reason}` : ''}
                </Typography>
              </li>
            ))}
          </Box>
        )}
        {error && <Alert severity="error">{error}</Alert>}
      </Stack>
    </Paper>
  );
}
