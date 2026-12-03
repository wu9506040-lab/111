// 群模板批量确认：一次确认覆盖群内全部非异类 SKU（决策 116）。
// 三凭据（审核人 / 审计引用 / 审核时间）由网关注入，不进请求体（决策 88/119）。

import { useMemo, useState } from 'react';
import {
  Alert, Box, Button, Chip, MenuItem, Stack, TextField, Typography,
} from '@mui/material';
import EvidenceGradeTag from '../common/EvidenceGradeTag';
import type { ConfirmPayload, Envelope, GroupFactorTemplate } from './types';

interface Props {
  templates: GroupFactorTemplate[];
  onConfirm: (
    templateId: string,
    payload: ConfirmPayload,
    credentials: { reviewer: string; audit_ref: string; reviewed_at: string },
  ) => Promise<Envelope<{ affected_sku_count: number; outlier_sku_count: number }>>;
}

export default function GroupTemplateBatchConfirm({ templates, onConfirm }: Props) {
  const [selected, setSelected] = useState<string>('');
  const [reason, setReason] = useState('');
  const [evidenceRef, setEvidenceRef] = useState('');
  const [reviewer, setReviewer] = useState('');
  const [auditRef, setAuditRef] = useState('');
  const [reviewedAt, setReviewedAt] = useState('');
  const [message, setMessage] = useState<string | null>(null);

  const template = useMemo(
    () => templates.find((item) => item.template_id === selected) ?? null,
    [templates, selected],
  );
  const contractError = useMemo(() => {
    if (reason.trim().length < 8) return 'CONFIRM_CONTRACT_INCOMPLETE：理由至少 8 字';
    if (!evidenceRef.trim()) return 'CONFIRM_CONTRACT_INCOMPLETE：缺少依据引用';
    if (!reviewer.trim() || !auditRef.trim() || !reviewedAt.trim()) {
      return 'CONFIRM_CONTRACT_INCOMPLETE：审核人 / 审计引用 / 审核时间由网关注入';
    }
    return null;
  }, [reason, evidenceRef, reviewer, auditRef, reviewedAt]);

  const submit = async () => {
    setMessage(null);
    if (!template || contractError) return;
    try {
      const response = await onConfirm(
        template.template_id,
        { reason, evidence_ref: evidenceRef, expected_state: 'PENDING' },
        { reviewer, audit_ref: auditRef, reviewed_at: reviewedAt },
      );
      setMessage(response.code === 'OK'
        ? `已覆盖 ${String(response.data.affected_sku_count)} 个非异类 SKU，`
          + `${String(response.data.outlier_sku_count)} 个异类 SKU 需单独确认`
        : `${response.code}：${response.message}`);
    } catch (exc) {
      setMessage(exc instanceof Error ? exc.message : '确认失败');
    }
  };

  const outlierCount = template
    ? template.factor_members.filter((m) => m.evidence_grade === '人工假设').length
    : 0;

  return (
    <Box component="section" aria-label="群模板批量确认">
      <Typography variant="h6" gutterBottom>群模板批量确认</Typography>
      <Typography variant="body2" color="text.secondary">
        确认对象是群模板，不是 SKU。群内非异类 SKU 自动继承；异类走单独确认。
      </Typography>
      {contractError && <Alert severity="warning" sx={{ mt: 2 }}>{contractError}</Alert>}
      {message && <Alert severity="info" sx={{ mt: 1 }}>{message}</Alert>}
      <Stack spacing={2} sx={{ mt: 2 }}>
        <TextField select label="待确认群模板" value={selected}
          onChange={(event) => setSelected(event.target.value)}>
          {templates.map((item) => (
            <MenuItem key={item.template_id} value={item.template_id}>
              {item.group_id} · v{item.version} · {item.status}
            </MenuItem>
          ))}
        </TextField>
        {template && (
          <Stack direction="row" spacing={1} alignItems="center" flexWrap="wrap">
            <EvidenceGradeTag grade={template.evidence_grade} />
            <Chip size="small" label={`成员 ${template.factor_members.length} 个`} />
            {outlierCount > 0 && (
              <Chip size="small" color="error"
                label={`${outlierCount} 个人工假设成员被隔离`} />
            )}
          </Stack>
        )}
        <TextField label="确认理由（≥8 字）" multiline minRows={2} value={reason}
          onChange={(event) => setReason(event.target.value)} />
        <TextField label="依据引用" value={evidenceRef}
          onChange={(event) => setEvidenceRef(event.target.value)} />
        <TextField label="审核人（网关注入）" value={reviewer}
          onChange={(event) => setReviewer(event.target.value)} />
        <TextField label="审计引用（审核服务生成）" value={auditRef}
          onChange={(event) => setAuditRef(event.target.value)} />
        <TextField label="审核时间" value={reviewedAt}
          placeholder="2026-06-02T00:00:00Z"
          onChange={(event) => setReviewedAt(event.target.value)} />
        <Button variant="contained" disabled={!template || Boolean(contractError)}
          onClick={submit}>
          按群确认并批量生效
        </Button>
      </Stack>
    </Box>
  );
}
