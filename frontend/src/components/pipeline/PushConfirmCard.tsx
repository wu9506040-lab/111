// S-PIPE-T06 推送确认卡（客户第 2 次点击）：逐条确认、默认「暂不启用」。
// 纪律：只推 T05 四态准入「启用」的因子；话术由服务端生成（系统认为 / 样本外 WAPE /
// 证据等级 / 三道摘要）；只问业务语义，不让客户为统计结论背书；as_of 由父级受控、
// 无默认值；单条决策，不设跨条目决策控件。

import { useState } from 'react';
import {
  Alert, Box, Button, Chip, MenuItem, Paper, Stack, TextField, Typography,
} from '@mui/material';
import {
  confirmPush,
  DEFAULT_DECISION,
  type ConfirmationResult,
  type Decision,
  type Envelope,
  type EvidenceGrade,
  type PushCard,
  type PushConfirmPayload,
} from '../../api/pipelinePush';

interface Props {
  cards: PushCard[];
  asOf: string;
  onAsOfChange: (value: string) => void;
  tenantId: string;
  asOfOptions?: string[];
  onConfirm?: (
    payload: PushConfirmPayload,
    tenantId: string,
  ) => Promise<Envelope<ConfirmationResult>>;
}

interface Draft {
  decision: Decision;
  businessSemanticRef: string;
  reasonCode: string;
  confirmationRef: string;
}

function keyOf(card: PushCard): string {
  return `${card.tenant_id}|${card.feature_id}|${card.version}`;
}

function draftFor(card: PushCard, drafts: Record<string, Draft>): Draft {
  return drafts[keyOf(card)] ?? {
    decision: DEFAULT_DECISION,
    businessSemanticRef: '',
    reasonCode: '',
    confirmationRef: '',
  };
}

function gradeColor(grade: EvidenceGrade): 'success' | 'info' | 'warning' {
  if (grade === '实证') return 'success';
  if (grade === '人工假设') return 'warning';
  return 'info';
}

export default function PushConfirmCard({
  cards,
  asOf,
  onAsOfChange,
  tenantId,
  asOfOptions = [],
  onConfirm,
}: Props) {
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [messages, setMessages] = useState<Record<string, string>>({});
  const [submitting, setSubmitting] = useState<Record<string, boolean>>({});

  const pushable = cards.filter((card) => card.admission_state === '启用');

  function patch(card: PushCard, change: Partial<Draft>): void {
    const key = keyOf(card);
    setDrafts((prev) => ({ ...prev, [key]: { ...draftFor(card, prev), ...change } }));
  }

  async function submit(card: PushCard, decision: Decision): Promise<void> {
    const draft = draftFor(card, drafts);
    const key = keyOf(card);
    if (!asOf || !draft.businessSemanticRef.trim() || !draft.reasonCode.trim()) return;
    if (decision === '同意' && !card.can_directly_agree) return;
    patch(card, { decision });
    setSubmitting((prev) => ({ ...prev, [key]: true }));
    setMessages((prev) => ({ ...prev, [key]: '' }));
    try {
      const payload: PushConfirmPayload = {
        feature_id: card.feature_id,
        version: card.version,
        decision,
        business_semantic_ref: draft.businessSemanticRef.trim(),
        reason_code: draft.reasonCode.trim(),
        as_of: asOf,
        confirmation_ref: draft.confirmationRef.trim() || null,
      };
      const response = onConfirm
        ? await onConfirm(payload, tenantId)
        : await confirmPush(payload, tenantId);
      const text = response.code === 'OK'
        ? `${response.data.decision} 已留痕：${response.data.confirmation_ref}；${response.data.responsibility_boundary}`
        : `${response.code}：${response.message}`;
      setMessages((prev) => ({ ...prev, [key]: text }));
    } catch (exc) {
      setMessages((prev) => ({
        ...prev,
        [key]: exc instanceof Error ? exc.message : '推送确认失败',
      }));
    } finally {
      setSubmitting((prev) => ({ ...prev, [key]: false }));
    }
  }

  return (
    <Paper variant="outlined" component="section" aria-label="推送确认卡" sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Box>
          <Typography variant="h6" gutterBottom>推送确认（客户第 2 次点击）</Typography>
          <Typography variant="body2" color="text.secondary">
            系统只把通过四态准入「启用」的因子放到这里。每条单独确认，默认「暂不启用」。
            请补充业务语义，不为统计结论背书。
          </Typography>
        </Box>

        <Alert severity="info">
          <Typography variant="body2" sx={{ fontWeight: 600 }}>责任边界</Typography>
          <Typography variant="body2">
            入场券 12 项、12 原点回测与三道稳健性检验已由系统完成；同意仅作启用决策，
            不为统计正确性背书。-X.X% 是样本外 WAPE 改善，不是金额、不承诺省钱。
          </Typography>
        </Alert>

        <TextField
          select
          label="as_of（评估时点，必填，无默认值）"
          value={asOf}
          onChange={(event) => onAsOfChange(event.target.value)}
          helperText="项目约定：不提供默认 as_of，不代客户回填"
        >
          <MenuItem value="">请选择（无默认值）</MenuItem>
          {asOfOptions.map((option) => (
            <MenuItem key={option} value={option}>{option}</MenuItem>
          ))}
        </TextField>

        {pushable.length === 0 && (
          <Alert severity="warning">当前没有通过四态准入「启用」的因子进入推送区。</Alert>
        )}

        {pushable.map((card) => {
          const key = keyOf(card);
          const draft = draftFor(card, drafts);
          const canAgree = card.can_directly_agree && Boolean(asOf)
            && Boolean(draft.businessSemanticRef.trim())
            && Boolean(draft.reasonCode.trim());
          const canHold = Boolean(asOf) && Boolean(draft.businessSemanticRef.trim())
            && Boolean(draft.reasonCode.trim());
          return (
            <Paper key={key} variant="outlined" sx={{ p: 2 }} aria-label={`因子卡-${card.feature_id}`}>
              <Stack spacing={1.5}>
                <Box>
                  <Typography variant="subtitle1" sx={{ fontWeight: 600 }}>
                    {card.factor_name} · {card.group_name}
                  </Typography>
                  <Typography variant="body2">{card.narrative}</Typography>
                </Box>

                <Stack direction="row" spacing={1} flexWrap="wrap" useFlexGap>
                  <Chip size="small" label={`证据等级：${card.evidence_grade}`}
                    color={gradeColor(card.evidence_grade)} />
                  <Chip size="small" label={`样本外 WAPE ${card.wape_text}`} color="info" />
                  {Object.entries(card.robustness).map(([gate, verdict]) => (
                    <Chip key={gate} size="small" label={`${gate}${verdict}`} variant="outlined" />
                  ))}
                  {!card.recommended && (
                    <Chip size="small" label="不建议启用（人工假设 / 模拟）" color="warning" />
                  )}
                </Stack>

                <Alert severity="info">
                  {card.business_semantic_question}
                </Alert>

                <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
                  <TextField fullWidth label="业务语义判断引用（系统看不到的信息）"
                    value={draft.businessSemanticRef}
                    onChange={(event) => patch(card, { businessSemanticRef: event.target.value })} />
                  <TextField fullWidth label="理由码（同意与暂不启用都必填）"
                    value={draft.reasonCode}
                    onChange={(event) => patch(card, { reasonCode: event.target.value })} />
                  <TextField fullWidth label="confirmation_ref（可留空由服务端生成）"
                    value={draft.confirmationRef}
                    onChange={(event) => patch(card, { confirmationRef: event.target.value })} />
                </Stack>

                <Stack direction="row" spacing={1}>
                  <Button variant="outlined" color="inherit"
                    disabled={!canHold || Boolean(submitting[key])}
                    onClick={() => void submit(card, '暂不启用')}>
                    暂不启用（默认）
                  </Button>
                  <Button variant="contained" color="primary"
                    disabled={!canAgree || Boolean(submitting[key])}
                    onClick={() => void submit(card, '同意')}>
                    同意
                  </Button>
                </Stack>

                {messages[key] && <Alert severity="info">{messages[key]}</Alert>}
              </Stack>
            </Paper>
          );
        })}
      </Stack>
    </Paper>
  );
}
