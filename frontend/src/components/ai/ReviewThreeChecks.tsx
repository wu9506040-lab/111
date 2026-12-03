import { Alert, Box, Button, Checkbox, FormControlLabel, MenuItem, Stack, TextField, Typography } from '@mui/material';
import { useMemo, useState } from 'react';
import type { ConfirmPayload, RejectPayload, RevokePayload, Suggestion } from './types';
import { REJECT_REASON_CODES } from './types';

interface Props {
  suggestion: Suggestion;
  canConfirm: boolean;
  onConfirm: (payload: ConfirmPayload) => void;
  onReject: (payload: RejectPayload) => void;
  onRevoke: (payload: RevokePayload) => void;
}

// §10.8.2 payload 禁用字段黑名单（R1–R4），前端做第一层可视校验，后端 Pydantic + DB CHECK 兜底。
const FORBIDDEN_PAYLOAD_KEYS = [
  'gate', 'gates', 'gate_result', 'verdict', 'published', 'published_at', 'frozen',
  'forecast_value', 'feature_value', 'impact_pct', 'known_at', 'business_known_at',
  'business_known_source', 'business_known_approval_ref', 'origin', 'approval_ref',
  'derived_category', 'evidence_grade',
] as const;

/** 递归收集对象所有键，检查 payload 是否命中禁用字段。 */
function collectKeys(value: unknown, out: Set<string>): void {
  if (Array.isArray(value)) {
    value.forEach((item) => collectKeys(item, out));
  } else if (value !== null && typeof value === 'object') {
    Object.entries(value as Record<string, unknown>).forEach(([key, nested]) => {
      out.add(key);
      collectKeys(nested, out);
    });
  }
}

const REVOCABLE = new Set(['CONFIRMED', 'MODIFIED_CONFIRMED']);

/** 审核三查：契约五必带 / 状态机合法性 / 四红线；三查全绿才允许提交。 */
export default function ReviewThreeChecks({
  suggestion,
  canConfirm,
  onConfirm,
  onReject,
  onRevoke,
}: Props) {
  const [reason, setReason] = useState('');
  const [evidenceRef, setEvidenceRef] = useState('');
  const [amendmentsText, setAmendmentsText] = useState('');
  const [rejectCode, setRejectCode] = useState<string>(REJECT_REASON_CODES[0]);
  const [rejectText, setRejectText] = useState('');
  const [revokeReason, setRevokeReason] = useState('');

  const forbiddenHit = useMemo(() => {
    const keys = new Set<string>();
    collectKeys(suggestion.payload, keys);
    return [...FORBIDDEN_PAYLOAD_KEYS].filter((key) => keys.has(key));
  }, [suggestion.payload]);

  const contractReady = reason.trim().length >= 8 && evidenceRef.trim().length > 0;
  const pending = suggestion.state === 'PENDING';
  const revocable = REVOCABLE.has(suggestion.state);
  const redLinesClean = forbiddenHit.length === 0;
  const canSubmitConfirm = canConfirm && pending && contractReady && redLinesClean;

  let parsedAmendments: Record<string, unknown> | null = null;
  if (amendmentsText.trim()) {
    try {
      const parsed: unknown = JSON.parse(amendmentsText);
      if (parsed !== null && typeof parsed === 'object' && !Array.isArray(parsed)) {
        parsedAmendments = parsed as Record<string, unknown>;
      }
    } catch {
      parsedAmendments = null;
    }
  }

  const submitConfirm = () => {
    if (!canSubmitConfirm) return;
    onConfirm({
      reason: reason.trim(),
      evidence_ref: evidenceRef.trim(),
      expected_state: 'PENDING',
      amendments: parsedAmendments,
    });
  };

  return (
    <Box data-testid="review-three-checks">
      <Typography variant="subtitle1" gutterBottom>
        审核三查 · {suggestion.suggestion_type}
      </Typography>
      <Stack spacing={1}>
        <FormControlLabel
          control={<Checkbox checked={contractReady} disabled readOnly />}
          label="查一：确认契约五必带（审核人/时间由网关注入，理由 ≥8 字、依据引用、业务引用由服务生成）"
        />
        <FormControlLabel
          control={<Checkbox checked={pending} disabled readOnly />}
          label={`查二：状态机合法性（当前 ${suggestion.state}，仅 PENDING 可确认；已确认只能撤销）`}
        />
        <FormControlLabel
          control={<Checkbox checked={redLinesClean} disabled readOnly />}
          label={
            forbiddenHit.length === 0
              ? '查三：四红线 R1–R4 未命中禁用字段'
              : `查三命中禁用字段：${forbiddenHit.join(', ')}`
          }
        />
        {!canConfirm && (
          <Alert severity="info">
            当前 token 无 ai:confirm scope：审核人只能提交驳回，确认须由审核服务执行（T2）。
          </Alert>
        )}

        <TextField
          label="审核理由（≥8 字符）"
          value={reason}
          onChange={(event) => setReason(event.target.value)}
          error={reason.length > 0 && reason.trim().length < 8}
          helperText="review_reason：非空白、最少 8 字符"
          fullWidth
        />
        <TextField
          label="依据引用 evidence_ref"
          value={evidenceRef}
          onChange={(event) => setEvidenceRef(event.target.value)}
          helperText="文档段落 / 事件 ID / 实验 ID，须可点开"
          fullWidth
        />
        <TextField
          label="amendments（可选，JSON 对象；修改确认走 MODIFY_CONFIRM）"
          value={amendmentsText}
          onChange={(event) => setAmendmentsText(event.target.value)}
          helperText="不得包含禁用字段或数值字面量"
          fullWidth
          multiline
          minRows={2}
        />
        <Stack direction="row" spacing={1}>
          <Button variant="contained" disabled={!canSubmitConfirm} onClick={submitConfirm}>
            确认（CONFIRM / MODIFY_CONFIRM）
          </Button>
        </Stack>

        <Typography variant="subtitle2" sx={{ mt: 2 }}>
          驳回回流（理由码 + 理由文本必填，写 ai_review_feedback）
        </Typography>
        <TextField
          select
          label="驳回理由码"
          value={rejectCode}
          onChange={(event) => setRejectCode(event.target.value)}
          fullWidth
        >
          {REJECT_REASON_CODES.map((code) => (
            <MenuItem key={code} value={code}>
              {code}
            </MenuItem>
          ))}
        </TextField>
        <TextField
          label="驳回理由文本"
          value={rejectText}
          onChange={(event) => setRejectText(event.target.value)}
          fullWidth
          multiline
          minRows={2}
        />
        <Button
          color="warning"
          variant="outlined"
          disabled={!pending || !rejectText.trim()}
          onClick={() =>
            onReject({ reject_reason_code: rejectCode, reject_reason_text: rejectText.trim() })
          }
        >
          驳回并回流
        </Button>

        <Typography variant="subtitle2" sx={{ mt: 2 }}>
          撤销（补偿写入，不物理删除业务行）
        </Typography>
        <TextField
          label="撤销理由"
          value={revokeReason}
          onChange={(event) => setRevokeReason(event.target.value)}
          fullWidth
        />
        <Button
          color="error"
          variant="outlined"
          disabled={!revocable || !revokeReason.trim() || !suggestion.business_ref}
          onClick={() =>
            onRevoke({
              revoke_reason: revokeReason.trim(),
              target_business_ref: suggestion.business_ref ?? '',
            })
          }
        >
          撤销并补偿
        </Button>
      </Stack>
    </Box>
  );
}
