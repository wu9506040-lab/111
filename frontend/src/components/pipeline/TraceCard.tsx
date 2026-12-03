// S-PIPE-T08 状态卡组件：五去向可视化 + stage 进度 + 人话原因 + next_action + 来源标记。
// 纪律：状态卡为客户主动查询源——只有点击「查询状态卡」才发请求；不自动弹窗、不轮询、
// 不占客户决策位（设计 §8.1）。降级主动通知属 T07 的另一类通知，不在此组件呈现。

import { useState } from 'react';
import {
  Alert, Box, Button, Chip, Divider, List, ListItem, MenuItem, Paper, Stack, Step,
  StepLabel, Stepper, TextField, Typography,
} from '@mui/material';
import type { ChipProps } from '@mui/material';
import {
  getTraceCard,
  listTraceCards,
  type Envelope,
  type TraceCardData,
  type TraceFilters,
} from '../../api/pipelineTrace';

interface Props {
  tenantId: string;
  asOf: string;
  onAsOfChange: (value: string) => void;
  asOfOptions?: string[];
  initialCards?: TraceCardData[];
  onQueryCard?: (
    sourceRef: string,
    tenantId: string,
    asOf: string,
  ) => Promise<Envelope<TraceCardData>>;
  onListCards?: (
    tenantId: string,
    asOf: string,
    filters: TraceFilters,
  ) => Promise<Envelope<{ cards: TraceCardData[] }>>;
}

const STAGES = [
  '接入', '探查', '口径确认', '影响面', '建因子', '回测', '稳健性', '推送', '生效', '监控',
] as const;

const DESTINATIONS: Array<{ code: string; label: string; color: ChipProps['color'] }> = [
  { code: 'PIPE_NO_TIMESTAMP', label: '拒绝接入 · 补时间戳', color: 'error' },
  { code: 'PIPE_CALIBER_PENDING', label: '待客户确认 · 确认口径', color: 'warning' },
  { code: 'PIPE_MANUAL_MODELING_REQUIRED', label: '需人工建模 · 补充说明后重提', color: 'warning' },
  { code: 'PIPE_EVIDENCE_INSUFFICIENT', label: '证据不足 · 补充说明后重提', color: 'info' },
  { code: 'PIPE_HISTORY_INSUFFICIENT', label: '挂观察 · 攒够 8–12 周', color: 'info' },
];

const ADMISSION_COLORS: Record<string, ChipProps['color']> = {
  启用: 'success',
  观察: 'info',
  限子群: 'warning',
  拒绝: 'error',
};

function activeStepOf(stage: string): number {
  const index = STAGES.indexOf(stage as (typeof STAGES)[number]);
  return index < 0 ? -1 : index;
}

function destinationOf(code: string | null) {
  return DESTINATIONS.find((item) => item.code === code);
}

export default function TraceCard({
  tenantId,
  asOf,
  onAsOfChange,
  asOfOptions = [],
  initialCards = [],
  onQueryCard,
  onListCards,
}: Props) {
  const [sourceRef, setSourceRef] = useState('');
  const [cards, setCards] = useState<TraceCardData[]>(initialCards);
  const [loading, setLoading] = useState(false);
  const [message, setMessage] = useState('');

  // 无 useEffect 自动取数：查询只由显式点击触发。
  async function queryOne(): Promise<void> {
    const clean = sourceRef.trim();
    if (!clean || !asOf) return;
    setLoading(true);
    setMessage('');
    try {
      const response = onQueryCard
        ? await onQueryCard(clean, tenantId, asOf)
        : await getTraceCard(clean, tenantId, asOf);
      if (response.code === 'OK') {
        setCards([response.data]);
        setMessage(response.message || '已按 source_ref 查得状态卡（客户主动查，系统未推送）');
      } else {
        setMessage(`${response.code}：${response.message}`);
      }
    } catch (exc) {
      setMessage(exc instanceof Error ? exc.message : '状态卡查询失败');
    } finally {
      setLoading(false);
    }
  }

  async function queryAll(): Promise<void> {
    if (!asOf) return;
    setLoading(true);
    setMessage('');
    try {
      const response = onListCards
        ? await onListCards(tenantId, asOf, {})
        : await listTraceCards(tenantId, asOf);
      if (response.code === 'OK') {
        setCards(response.data.cards);
        setMessage(`租户清单 ${response.data.cards.length} 张（含五去向，系统不主动推送）`);
      } else {
        setMessage(`${response.code}：${response.message}`);
      }
    } catch (exc) {
      setMessage(exc instanceof Error ? exc.message : '状态卡清单查询失败');
    } finally {
      setLoading(false);
    }
  }

  return (
    <Paper variant="outlined" component="section" aria-label="流水线状态卡" sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Box>
          <Typography variant="h6" gutterBottom>流水线状态卡（客户主动查询）</Typography>
          <Typography variant="body2" color="text.secondary">
            每张接入的表从接入起就有一行状态卡，记录停在哪一步、为什么停、还差什么、下一步怎么办。
            状态卡只被动可查：系统不推送、不弹窗、不替您决定是否查看。
          </Typography>
        </Box>

        <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap aria-label="五去向图例">
          {DESTINATIONS.map((item) => (
            <Chip key={item.code} size="small" color={item.color} variant="outlined"
              label={item.label} />
          ))}
        </Stack>

        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
          <TextField fullWidth label="source_ref（主动查询锚点）" value={sourceRef}
            onChange={(event) => setSourceRef(event.target.value)} />
          <TextField select label="as_of（评估时点，必填，无默认值）" value={asOf}
            onChange={(event) => onAsOfChange(event.target.value)}
            helperText="不提供默认 as_of，不代客户回填">
            <MenuItem value="">请选择（无默认值）</MenuItem>
            {asOfOptions.map((option) => (
              <MenuItem key={option} value={option}>{option}</MenuItem>
            ))}
          </TextField>
          <Button variant="contained" disabled={!sourceRef.trim() || !asOf || loading}
            onClick={() => void queryOne()}>查询状态卡</Button>
          <Button variant="outlined" disabled={!asOf || loading}
            onClick={() => void queryAll()}>查租户清单</Button>
        </Stack>

        {message && <Alert severity="info">{message}</Alert>}

        {cards.length === 0 && (
          <Alert severity="warning">当前没有已查询的状态卡；请按 source_ref 或租户清单主动查询。</Alert>
        )}

        {cards.map((card) => {
          const destination = destinationOf(card.stop_reason_code);
          const step = activeStepOf(card.stage);
          return (
            <Paper key={`${card.tenant_id}|${card.source_ref}`} variant="outlined"
              aria-label={`状态卡-${card.source_ref}`} sx={{ p: 2 }}>
              <Stack spacing={1.5}>
                <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap" useFlexGap>
                  <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
                    {card.source_ref}
                  </Typography>
                  <Chip size="small" label={`stage：${card.stage}`} />
                  <Chip size="small" label={`verdict：${card.verdict}`} />
                  <Chip size="small" color={ADMISSION_COLORS[card.admission_state] ?? 'default'}
                    label={`准入：${card.admission_state}`} />
                  {destination && (
                    <Chip size="small" color={destination.color}
                      label={destination.label} />
                  )}
                  {card.stage === '终止' && <Chip size="small" color="error" label="已终止" />}
                </Stack>

                <Stepper activeStep={step} alternativeLabel>
                  {STAGES.map((stage) => (
                    <Step key={stage} completed={step > STAGES.indexOf(stage)}>
                      <StepLabel>{stage}</StepLabel>
                    </Step>
                  ))}
                </Stepper>

                <Alert severity={destination?.color === 'error' ? 'warning' : 'info'}>
                  <Typography variant="body2" sx={{ fontWeight: 600 }}>为什么停在这里</Typography>
                  <Typography variant="body2">{card.stop_reason_human || '暂无停卡原因'}</Typography>
                  <Typography variant="body2" sx={{ mt: 1 }}>下一步：{card.next_action || '无需操作'}</Typography>
                </Alert>

                <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                  {card.source_label.map((label, index) => (
                    <Chip key={`${label.from_tier}-${label.to_tier}-${index}`} size="small"
                      variant="outlined"
                      label={`来源 ${label.from_tier}→${label.to_tier}（${label.reason}）`} />
                  ))}
                  {card.subgroup_scope && (
                    <Chip size="small" variant="outlined" label={`限子群范围：${card.subgroup_scope}`} />
                  )}
                  {card.evidence_ref && (
                    <Chip size="small" variant="outlined" label={`证据引用：${card.evidence_ref}`} />
                  )}
                </Stack>

                {card.missing_upgrade_conditions.length > 0 && (
                  <Typography variant="caption" color="text.secondary">
                    升级条件尚缺：{card.missing_upgrade_conditions.join('、')}（保持观察，达标自动重评）
                  </Typography>
                )}

                {card.events && card.events.length > 0 && (
                  <Box>
                    <Divider textAlign="left" sx={{ mb: 1 }}>跃迁事件链（append-only）</Divider>
                    <List dense aria-label="跃迁事件链">
                      {card.events.map((event) => (
                        <ListItem key={event.event_id} disableGutters>
                          <Typography variant="body2">
                            {event.from_stage ?? '（建卡）'} → {event.to_stage} ·{' '}
                            {event.to_verdict}
                            {event.stop_reason_code ? ` · ${event.stop_reason_code}` : ''} ·{' '}
                            {event.as_of}
                          </Typography>
                        </ListItem>
                      ))}
                    </List>
                  </Box>
                )}

                <Typography variant="caption" color="text.secondary">
                  {card.delivery_mode || '被动可查'}：状态卡不进入任何推送通道。
                </Typography>
              </Stack>
            </Paper>
          );
        })}
      </Stack>
    </Paper>
  );
}
