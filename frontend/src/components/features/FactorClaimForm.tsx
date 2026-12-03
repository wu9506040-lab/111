// M2 因子认领表单：12 项入场券缺一不许提交，ingest_at 不接受（§8.3 / §8.6.1）。
// 前端 fail-closed 与后端 Pydantic + DB CHECK 双层同规则，不靠用户自觉。

import { useMemo, useState } from 'react';
import {
  Alert, Box, Button, MenuItem, Stack, TextField, Typography,
} from '@mui/material';
import EvidenceGradeTag from '../common/EvidenceGradeTag';
import { ADMISSION_FIELDS, type AdmissionTicket, type Envelope } from './types';

interface Props {
  onSubmit: (ticket: AdmissionTicket) => Promise<Envelope<unknown>>;
}

const EMPTY: AdmissionTicket = {
  semantic_name: '',
  display_name: '',
  definition: '',
  source_system: '',
  source_ref: '',
  grain: '',
  unit: '',
  known_at_strategy: 'first_ingest',
  coverage: 0,
  coverage_sample_n: 0,
  evidence_grade: '品类默认',
  evidence_ref: null,
  version: '',
  plugin_ref: '',
  owner_role: '',
  business_known_approval_ref: null,
  confirmation_ref: '',
};

function isFilled(value: unknown): boolean {
  if (typeof value === 'string') return value.trim().length > 0;
  if (typeof value === 'number') return Number.isFinite(value);
  return false;
}

/** 入场券表单：缺项高亮，实证无引用 / 人工假设带引用 / 无确认引用一律禁提交。 */
export default function FactorClaimForm({ onSubmit }: Props) {
  const [ticket, setTicket] = useState<AdmissionTicket>(EMPTY);
  const [error, setError] = useState<string | null>(null);

  const missing = useMemo(
    () => ADMISSION_FIELDS.filter((key) => !isFilled(ticket[key])),
    [ticket],
  );
  const ruleError = useMemo(() => {
    if (ticket.evidence_grade === '实证' && !ticket.evidence_ref) {
      return 'EVIDENCE_REF_MISSING：实证必须填写证据引用';
    }
    if (ticket.evidence_grade === '人工假设' && ticket.evidence_ref) {
      return 'HYPOTHESIS_REF_FORBIDDEN：人工假设不得填实证引用';
    }
    if (ticket.coverage_sample_n > 0 && ticket.coverage_sample_n < 30) {
      return '覆盖率样本量不得低于 30';
    }
    if (ticket.coverage < 0 || ticket.coverage > 1) {
      return '覆盖率必须在 0~1 之间';
    }
    if (ticket.known_at_strategy === 'business_declared'
        && !ticket.business_known_approval_ref) {
      return 'KNOWN_AT_APPROVAL_MISSING：业务声明策略需审批引用';
    }
    if (!ticket.confirmation_ref) return 'CONFIRMATION_MISSING：无人工确认不注册';
    return null;
  }, [ticket]);

  const canSubmit = missing.length === 0 && ruleError === null;
  const set = <K extends keyof AdmissionTicket>(key: K, value: AdmissionTicket[K]) => {
    setTicket((prev) => ({ ...prev, [key]: value }));
  };

  const submit = async () => {
    setError(null);
    try {
      const response = await onSubmit(ticket);
      if (response.code !== 'OK') setError(`${response.code}：${response.message}`);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : '提交失败');
    }
  };

  return (
    <Box component="section" aria-label="因子认领表单">
      <Typography variant="h6" gutterBottom>因子认领 · 入场券</Typography>
      <Typography variant="body2" color="text.secondary" gutterBottom>
        12 项元数据缺一不许注册；摄取时间（ingest_at）不得充当业务可知时间。
      </Typography>
      {missing.length > 0 && (
        <Alert severity="warning">
          待补齐 {missing.length} 项：{missing.join('、')}
        </Alert>
      )}
      {ruleError && <Alert severity="error">{ruleError}</Alert>}
      {error && <Alert severity="error">{error}</Alert>}
      <Stack spacing={2} sx={{ mt: 2 }}>
        <TextField label="语义名 *" value={ticket.semantic_name}
          error={missing.includes('semantic_name')}
          onChange={(event) => set('semantic_name', event.target.value)} />
        <TextField label="显示名" value={ticket.display_name}
          onChange={(event) => set('display_name', event.target.value)} />
        <TextField label="业务定义 *" multiline minRows={2} value={ticket.definition}
          error={missing.includes('definition')}
          onChange={(event) => set('definition', event.target.value)} />
        <TextField label="来源系统 *" value={ticket.source_system}
          error={missing.includes('source_system')}
          onChange={(event) => set('source_system', event.target.value)} />
        <TextField label="原始区定位 *" value={ticket.source_ref}
          error={missing.includes('source_ref')}
          onChange={(event) => set('source_ref', event.target.value)} />
        <Stack direction="row" spacing={2}>
          <TextField select label="粒度 *" value={ticket.grain}
            error={missing.includes('grain')}
            onChange={(event) => set('grain', event.target.value)} sx={{ minWidth: 160 }}>
            {['SKU', 'SKU×仓', '品类', '仓', '日', '周', 'SKU×周', '仓×周'].map((grain) => (
              <MenuItem key={grain} value={grain}>{grain}</MenuItem>
            ))}
          </TextField>
          <TextField label="单位 *" value={ticket.unit}
            error={missing.includes('unit')}
            onChange={(event) => set('unit', event.target.value)} />
        </Stack>
        <Stack direction="row" spacing={2}>
          <TextField label="覆盖率 *" type="number" value={ticket.coverage}
            error={missing.includes('coverage') || ticket.coverage > 1}
            onChange={(event) => set('coverage', Number(event.target.value))} />
          <TextField label="样本量 *" type="number" value={ticket.coverage_sample_n}
            error={missing.includes('coverage_sample_n') || ticket.coverage_sample_n < 30}
            onChange={(event) => set('coverage_sample_n', Number(event.target.value))} />
        </Stack>
        <Stack direction="row" spacing={2} alignItems="center">
          <TextField select label="证据等级 *" value={ticket.evidence_grade}
            onChange={(event) => set('evidence_grade', event.target.value as AdmissionTicket['evidence_grade'])}
            sx={{ minWidth: 160 }}>
            {(['实证', '品类默认', '人工假设'] as const).map((grade) => (
              <MenuItem key={grade} value={grade}>{grade}</MenuItem>
            ))}
          </TextField>
          <EvidenceGradeTag grade={ticket.evidence_grade} />
        </Stack>
        <TextField label="证据引用（实证必填）" value={ticket.evidence_ref ?? ''}
          onChange={(event) => set('evidence_ref', event.target.value || null)} />
        <TextField select label="known_at 策略 *" value={ticket.known_at_strategy}
          onChange={(event) => set('known_at_strategy', event.target.value as AdmissionTicket['known_at_strategy'])}>
          <MenuItem value="event_time">event_time（发生即可观测）</MenuItem>
          <MenuItem value="first_ingest">first_ingest（首次获取，默认保守）</MenuItem>
          <MenuItem value="business_declared">business_declared（需审批引用）</MenuItem>
        </TextField>
        <TextField label="业务声明审批引用" value={ticket.business_known_approval_ref ?? ''}
          onChange={(event) => set('business_known_approval_ref', event.target.value || null)} />
        <Stack direction="row" spacing={2}>
          <TextField label="插件引用 *" value={ticket.plugin_ref}
            error={missing.includes('plugin_ref')}
            onChange={(event) => set('plugin_ref', event.target.value)} />
          <TextField label="版本 *" value={ticket.version}
            error={missing.includes('version')}
            onChange={(event) => set('version', event.target.value)} />
        </Stack>
        <TextField label="人工确认引用 *" value={ticket.confirmation_ref}
          onChange={(event) => set('confirmation_ref', event.target.value)} />
        <Button variant="contained" disabled={!canSubmit} onClick={submit}>
          提交确认并注册
        </Button>
      </Stack>
    </Box>
  );
}
