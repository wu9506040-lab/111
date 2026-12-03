import { useState } from 'react';
import {
  Alert,
  Box,
  Chip,
  Paper,
  Stack,
  TextField,
  Typography,
} from '@mui/material';
import {
  CATEGORY_READONLY_NOTE,
  NON_CAUSAL_NOTE,
  availabilityOf,
} from './types';
import type { Availability, EventRow } from './types';

interface Props {
  events: EventRow[];
  asOf: string;
  onAsOfChange: (value: string) => void;
  origin?: string | null;
}

const AVAILABILITY_COLOR: Record<Availability, 'success' | 'error' | 'warning'> = {
  可用: 'success',
  排除: 'error',
  证据不足: 'warning',
};

function formatTime(value: string | null): string {
  if (!value) return '—';
  const parsed = Date.parse(value);
  return Number.isNaN(parsed) ? value : new Date(parsed).toISOString().slice(0, 10);
}

/** 事件日历：类别为只读展示，无勾选/下拉/编辑；as_of 变化时可用性实时重算。 */
export default function EventCalendar({ events, asOf, onAsOfChange, origin }: Props) {
  const [expanded, setExpanded] = useState<string | null>(null);
  const reference = origin || asOf;

  return (
    <Stack spacing={2}>
      <Paper variant="outlined" sx={{ p: 2 }}>
        <Stack direction="row" spacing={2} alignItems="center" flexWrap="wrap">
          <TextField
            label="as_of / origin（必填，无默认值）"
            placeholder="2026-05-01T00:00:00Z"
            value={asOf}
            onChange={(event) => onAsOfChange(event.target.value)}
            size="small"
            sx={{ minWidth: 280 }}
          />
          <Typography variant="caption" color="text.secondary">
            事件带入只遵循可知时间 ≤ 原点；类别由系统判定。
          </Typography>
        </Stack>
      </Paper>

      <Alert severity="info">{CATEGORY_READONLY_NOTE}</Alert>
      <Alert severity="warning">{NON_CAUSAL_NOTE}</Alert>

      {events.length === 0 ? (
        <Alert severity="info">当前 as_of 下无可见事件。</Alert>
      ) : (
        events.map((row) => {
          const availability = availabilityOf(row, reference);
          const isOpen = expanded === row.event_id;
          return (
            <Paper
              key={row.event_id}
              variant="outlined"
              sx={{ p: 2, cursor: 'pointer' }}
              onClick={() => setExpanded(isOpen ? null : row.event_id)}
            >
              <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
                <Typography variant="subtitle1">
                  {row.event_type} · {formatTime(row.occurred_at)}
                </Typography>
                <Chip size="small" label={row.derived_category} variant="outlined" />
                <Chip
                  size="small"
                  label={availability}
                  color={AVAILABILITY_COLOR[availability]}
                />
                <Typography variant="caption" color="text.secondary">
                  判定依据：{row.category_reason || '保守首获知'}
                </Typography>
              </Stack>

              {isOpen && (
                <Box sx={{ mt: 2 }}>
                  <Typography variant="body2">
                    发生 / 生效 occurred_at：{formatTime(row.occurred_at)} ─────●
                  </Typography>
                  <Typography variant="body2">
                    首次知道 known_at：{formatTime(row.known_at)} ────●
                  </Typography>
                  <Typography variant="body2">
                    业务可知 business_known_at：{formatTime(row.business_known_at)}
                    {row.business_known_at ? ' ┄┄●' : '（未声明，可知时间取首次知道）'}
                  </Typography>
                  <Typography variant="body2">
                    可知时间：{row.known_time || row.known_at}（
                    {row.known_time_source === 'business_declared'
                      ? '审批放宽'
                      : '保守首获知'}
                    ）
                  </Typography>
                  {row.business_known_approval_ref && (
                    <Typography variant="body2">
                      审批引用：{row.business_known_approval_ref} · 来源：
                      {row.business_known_source || '—'}
                    </Typography>
                  )}
                  {availability === '排除' && (
                    <Typography variant="body2" color="error">
                      原因码：{row.exclusion_reason || 'EVENT_KNOWN_AFTER_ORIGIN'}
                    </Typography>
                  )}
                  <Typography variant="caption" color="text.secondary">
                    来源系统：{row.source_system || '—'} · 录入人：
                    {row.created_by || '—'}（角色化）
                  </Typography>
                </Box>
              )}
            </Paper>
          );
        })
      )}
    </Stack>
  );
}
