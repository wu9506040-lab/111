import { useState } from 'react';
import {
  Alert,
  Box,
  Button,
  MenuItem,
  Paper,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import { CATEGORY_READONLY_NOTE } from './types';
import type { Envelope, EventRow } from './types';

interface Props {
  apiBase: string;
  onCreated?: (row: EventRow) => void;
}

const EVENT_TYPES = ['促销', '检修', '竞品', '天气', '政策', '其他'] as const;

/** 事件录入：known_at 只读注入，类别无控件；业务可知声明须经审批才生效。 */
export default function EventCreateForm({ apiBase, onCreated }: Props) {
  const [eventType, setEventType] = useState<string>(EVENT_TYPES[0]);
  const [entityKeys, setEntityKeys] = useState('{"sku":"SKU-0182"}');
  const [startAt, setStartAt] = useState('');
  const [endAt, setEndAt] = useState('');
  const [strength, setStrength] = useState('0.70');
  const [sourceSystem, setSourceSystem] = useState('');
  const [businessKnownAt, setBusinessKnownAt] = useState('');
  const [businessSource, setBusinessSource] = useState('');
  const [approvalRef, setApprovalRef] = useState('');
  const [error, setError] = useState('');
  const [created, setCreated] = useState<EventRow | null>(null);

  const submit = async () => {
    setError('');
    let parsed: unknown;
    try {
      parsed = JSON.parse(entityKeys);
    } catch {
      setError('影响对象必须是非空 JSON 对象');
      return;
    }
    if (
      typeof parsed !== 'object' ||
      parsed === null ||
      Array.isArray(parsed) ||
      Object.keys(parsed as Record<string, unknown>).length === 0
    ) {
      setError('影响对象必须是非空 JSON 对象');
      return;
    }
    const body: Record<string, unknown> = {
      event_type: eventType,
      entity_keys: parsed,
      event_start_at: startAt,
      impact_strength: Number(strength),
      source_system: sourceSystem,
    };
    if (endAt) body.event_end_at = endAt;
    if (businessKnownAt) {
      body.business_known_at = businessKnownAt;
      body.business_known_source = businessSource;
      if (approvalRef) body.business_known_approval_ref = approvalRef;
    }
    try {
      const response = await fetch(`${apiBase}/v1/events`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(body),
      });
      const payload = (await response.json()) as Envelope<EventRow>;
      if (!response.ok || payload.code !== 'OK') {
        setError(`${payload.code}: ${payload.message}`);
        return;
      }
      setCreated(payload.data);
      onCreated?.(payload.data);
    } catch (cause) {
      setError(`提交失败：${String(cause)}`);
    }
  };

  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Typography variant="subtitle1">新增事件</Typography>
        <TextField
          select
          size="small"
          label="事件类型 *"
          value={eventType}
          onChange={(event) => setEventType(event.target.value)}
        >
          {EVENT_TYPES.map((type) => (
            <MenuItem key={type} value={type}>
              {type}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          size="small"
          label="影响对象 *（JSON 组合键）"
          value={entityKeys}
          onChange={(event) => setEntityKeys(event.target.value)}
        />
        <Stack direction="row" spacing={2}>
          <TextField
            size="small"
            label="生效日 occurred_at *"
            placeholder="2026-06-01T00:00:00Z"
            value={startAt}
            onChange={(event) => setStartAt(event.target.value)}
          />
          <TextField
            size="small"
            label="结束日 event_end_at"
            placeholder="2026-06-07T00:00:00Z"
            value={endAt}
            onChange={(event) => setEndAt(event.target.value)}
          />
        </Stack>
        <Stack direction="row" spacing={2}>
          <TextField
            size="small"
            label="影响强度 *（0~1）"
            value={strength}
            onChange={(event) => setStrength(event.target.value)}
          />
          <TextField
            size="small"
            label="来源系统 *"
            value={sourceSystem}
            onChange={(event) => setSourceSystem(event.target.value)}
          />
        </Stack>
        <Box sx={{ bgcolor: 'action.hover', p: 1.5, borderRadius: 1 }}>
          <Typography variant="body2">
            首次知道 known_at：系统注入（只读，不接受手工填写）
          </Typography>
        </Box>
        <Typography variant="subtitle2">业务更早知道声明（可选，须审批）</Typography>
        <TextField
          size="small"
          label="business_known_at"
          placeholder="2026-03-20T00:00:00Z"
          value={businessKnownAt}
          onChange={(event) => setBusinessKnownAt(event.target.value)}
        />
        <TextField
          size="small"
          label="来源说明 *"
          value={businessSource}
          onChange={(event) => setBusinessSource(event.target.value)}
        />
        <TextField
          size="small"
          label="审批引用（批准后自动回填）"
          value={approvalRef}
          onChange={(event) => setApprovalRef(event.target.value)}
        />
        <Alert severity="info">{CATEGORY_READONLY_NOTE}</Alert>
        {error && <Alert severity="error">{error}</Alert>}
        {created && (
          <Alert severity="success">
            已登记 {created.event_id} · 系统类别：{created.derived_category} · 可知时间：
            {created.known_time || '—'} · 来源：{created.known_time_source}
          </Alert>
        )}
        <Box>
          <Button variant="contained" onClick={() => void submit()}>
            提交
          </Button>
        </Box>
      </Stack>
    </Paper>
  );
}
