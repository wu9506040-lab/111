import { Alert, Box, Chip, Paper, Stack, Typography } from '@mui/material';
import EvidenceGradeTag from './EvidenceGradeTag';
import { asArray, asRecord, asString } from './types';
import type { EventCardData, EventTimelineItem } from './types';

interface Props {
  content: Record<string, unknown>;
}

function toCards(value: unknown[]): EventCardData[] {
  return value.flatMap((item) => {
    const row = asRecord(item);
    const eventType = asString(row.event_type);
    if (!eventType) return [];
    const timeline: EventTimelineItem[] = asArray(row.timeline).flatMap((entry) => {
      const node = asRecord(entry);
      return [
        {
          occurred_at: asString(node.occurred_at) || null,
          known_time: asString(node.known_time),
          narrative: asString(node.narrative),
        },
      ];
    });
    return [
      {
        event_type: eventType,
        timeline,
        primary: asString(row.primary),
        secondary: asArray(row.secondary).map((v) => asString(v)),
        evidence_level: asString(row.evidence_level),
        evidence_grade: asString(row.evidence_grade),
        disclaimer: asString(row.disclaimer),
        known_times: asArray(row.known_times).map((v) => asString(v)),
        is_observational: row.is_observational === true,
      },
    ];
  });
}

const EVENT_COLORS: Record<string, 'primary' | 'secondary' | 'info' | 'warning'> = {
  促销: 'primary',
  节假日: 'secondary',
  活动: 'info',
  缺货: 'warning',
};

/** 第 3 层：事件归因卡；固定观察性标注，不带对照组不说因果。 */
export default function Layer3EventCard({ content }: Props) {
  const cards = toCards(asArray(content.cards));
  return (
    <Paper variant="outlined" sx={{ p: 2 }}>
      <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
        <Typography variant="subtitle1">第 3 层 · 事件归因卡</Typography>
        <Chip size="small" label="观察性（非实验）" color="warning" variant="outlined" />
      </Stack>
      <Alert severity="warning" sx={{ mb: 2 }}>
        观察性（非实验），模型归因，非因果：事件与销量共变不等于事件导致销量变化。
      </Alert>
      {cards.length === 0 ? (
        <Alert severity="info">本批次无满足可知性条件的事件，不出归因卡。</Alert>
      ) : (
        <Stack spacing={2}>
          {cards.map((card) => (
            <Box key={card.event_type} sx={{ border: 1, borderColor: 'divider', p: 1.5 }}>
              <Stack direction="row" spacing={1} alignItems="center" sx={{ mb: 1 }}>
                <Chip
                  size="small"
                  label={card.event_type}
                  color={EVENT_COLORS[card.event_type] ?? 'default'}
                />
                <EvidenceGradeTag grade={card.evidence_grade} />
              </Stack>
              <Typography variant="body2">主因：{card.primary || '—'}</Typography>
              <Typography variant="body2">
                次因：{card.secondary.length ? card.secondary.join('；') : '—'}
              </Typography>
              <Box component="ul" sx={{ mt: 1, pl: 2, mb: 0 }}>
                {card.timeline.map((item, index) => (
                  <li key={`${item.known_time}-${index}`}>
                    <Typography variant="caption">
                      可知时间 {item.known_time || '—'}：{item.narrative || '—'}
                    </Typography>
                  </li>
                ))}
              </Box>
              <Typography variant="caption" color="text.secondary">
                {card.disclaimer}
              </Typography>
            </Box>
          ))}
        </Stack>
      )}
    </Paper>
  );
}
