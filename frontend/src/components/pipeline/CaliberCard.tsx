// S-PIPE-T02 口径确认卡（客户第 1 次点击）：探查预填 + 三问 + 知识边界硬约束 + 冲突提示。
// 纪律：as_of 由父级受控、无默认值；预填只是建议非真值；按群确认一次、异类单独确认；
// known_at_strategy 由系统按探查结果确定，客户不可自由填（ingest_at 不接受）。

import { useMemo, useRef, useState } from 'react';
import {
  Alert, Box, Button, Chip, MenuItem, Paper, Stack, Table, TableBody,
  TableCell, TableRow, TextField, Typography,
} from '@mui/material';
import {
  confirmCaliber,
  type CaliberConfirmPayload,
  type CaliberConfirmation,
  type Envelope,
  type ProbeReport,
} from '../../api/pipelineCaliber';

interface Props {
  report: ProbeReport;
  asOf: string;
  onAsOfChange: (value: string) => void;
  tenantId: string;
  asOfOptions?: string[];
  onConfirm?: (
    payload: CaliberConfirmPayload,
    tenantId: string,
  ) => Promise<Envelope<CaliberConfirmation>>;
}

const PROBE_ITEMS: Array<{ key: keyof ProbeReport; label: string }> = [
  { key: 'field_type', label: '字段类型' },
  { key: 'time_granularity', label: '时间粒度' },
  { key: 'timestamp_column', label: '时间戳列' },
  { key: 'coverage', label: '覆盖率' },
  { key: 'null_rate', label: '空值率' },
  { key: 'unit_inferred', label: '单位（探查推断）' },
  { key: 'row_count', label: '行数' },
];

function display(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—';
  if (typeof value === 'number') return String(value);
  return String(value);
}

export default function CaliberCard({
  report,
  asOf,
  onAsOfChange,
  tenantId,
  asOfOptions = [],
  onConfirm,
}: Props) {
  const prefill = report.prefill_suggestion;
  const [quantity, setQuantity] = useState(prefill.quantity_or_amount ?? '');
  const [channel, setChannel] = useState(prefill.terminal_or_distributor ?? '');
  const [measurement, setMeasurement] = useState(prefill.actual_or_estimated ?? '');
  const [approvalRef, setApprovalRef] = useState('');
  const [sampleN, setSampleN] = useState('');
  const [confirmationRef, setConfirmationRef] = useState('');
  const [groupRef, setGroupRef] = useState(report.source_ref);
  const [outlierText, setOutlierText] = useState('');
  const [message, setMessage] = useState<string | null>(null);
  const [conflict, setConflict] = useState<Array<Record<string, string>>>([]);
  const [submitting, setSubmitting] = useState(false);
  const startedAt = useRef<number>(Date.now());

  const strategy = useMemo(
    () => (report.known_at_basis === 'event_time' ? 'event_time' : 'first_ingest'),
    [report.known_at_basis],
  );

  const sampleCount = Number(sampleN);
  const localError = useMemo(() => {
    if (!asOf) return 'as_of 必填，无默认值';
    if (!quantity || !channel || !measurement) return '三问必须全部回答';
    if (!Number.isInteger(sampleCount) || sampleCount < 30) return 'coverage_sample_n 必须 ≥ 30';
    if (!confirmationRef.trim()) return 'confirmation_ref 必填，系统不代填';
    if (!groupRef.trim()) return 'group_ref 必填（按群确认）';
    return null;
  }, [asOf, quantity, channel, measurement, sampleCount, confirmationRef, groupRef]);

  const submit = async () => {
    if (localError || submitting) return;
    setSubmitting(true);
    setMessage(null);
    setConflict([]);
    try {
      const outliers = outlierText
        .split(/[,，;；\s]+/)
        .map((item) => item.trim())
        .filter((item) => item.length > 0);
      const payload: CaliberConfirmPayload = {
        report_ref: report.report_id,
        group_ref: groupRef,
        three_answers: {
          quantity_or_amount: quantity,
          terminal_or_distributor: channel,
          actual_or_estimated: measurement,
        },
        as_of: asOf,
        coverage_sample_n: sampleCount,
        confirmation_ref: confirmationRef,
        factor_set_group: groupRef,
        known_at_strategy: strategy,
        business_known_approval_ref: approvalRef.trim() || null,
        outlier_refs: outliers,
        sku_count: sampleCount,
      };
      const response = onConfirm
        ? await onConfirm(payload, tenantId)
        : await confirmCaliber(payload, tenantId);
      if (response.code === 'OK' && response.data.status === '已确认') {
        const elapsed = (Date.now() - startedAt.current) / 1000;
        setMessage(
          `已确认 ${response.data.confirmation_ref}；群内一次确认，异类 ${String(response.data.outlier_count)} 个单独确认。`
          + `耗时 ${elapsed.toFixed(1)} 秒（目标 ≤30 秒）；feature_id=${response.data.feature_id ?? '未产生'}`,
        );
      } else {
        setMessage(`${response.code}：${response.message}`);
        setConflict(response.data?.differences ?? []);
      }
    } catch (exc) {
      setMessage(exc instanceof Error ? exc.message : '口径确认失败');
    } finally {
      setSubmitting(false);
      startedAt.current = Date.now();
    }
  };

  return (
    <Paper variant="outlined" component="section" aria-label="口径确认卡" sx={{ p: 2 }}>
      <Stack spacing={2}>
        <Box>
          <Typography variant="h6" gutterBottom>口径确认卡（客户第 1 次点击）</Typography>
          <Typography variant="body2" color="text.secondary">
            系统已完成 7 项探查并预填建议；预填只是建议、不是真值。请回答三问确认口径，
            确认后系统才能继续。按群确认一次，群内自动继承，异类单独确认。
          </Typography>
        </Box>

        <Alert severity="info">
          <Typography variant="body2" sx={{ fontWeight: 600 }}>知识边界硬约束</Typography>
          <Typography variant="body2">
            known_at_strategy 由系统按探查结果确定为 <b>{strategy}</b>，客户不可自由填写；
            <code>ingest_at</code> 不作知识边界、提交即拒。选 business_declared 必带审批引用，
            系统不代填。答案与探查单位 / 粒度冲突时阻断前进。
          </Typography>
        </Alert>

        <Table size="small" aria-label="探查七项预填">
          <TableBody>
            {PROBE_ITEMS.map((item) => (
              <TableRow key={item.key}>
                <TableCell sx={{ width: '40%' }}>{item.label}</TableCell>
                <TableCell>{display(report[item.key])}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
        <Chip size="small" label="预填建议（非真值）" color="info" />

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

        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
          <TextField select fullWidth label="① 数量还是金额" value={quantity}
            onChange={(event) => setQuantity(event.target.value)}
            helperText={`探查建议：${prefill.quantity_or_amount ?? '无（请自行判断）'}`}>
            <MenuItem value="">请选择</MenuItem>
            <MenuItem value="数量">数量</MenuItem>
            <MenuItem value="金额">金额</MenuItem>
          </TextField>
          <TextField select fullWidth label="② 终端门店还是经销商" value={channel}
            onChange={(event) => setChannel(event.target.value)}>
            <MenuItem value="">请选择</MenuItem>
            <MenuItem value="门店">门店</MenuItem>
            <MenuItem value="经销商">经销商</MenuItem>
          </TextField>
          <TextField select fullWidth label="③ 实测还是估算" value={measurement}
            onChange={(event) => setMeasurement(event.target.value)}
            helperText={`探查建议：${prefill.actual_or_estimated ?? '无（请自行判断）'}`}>
            <MenuItem value="">请选择</MenuItem>
            <MenuItem value="实测">实测</MenuItem>
            <MenuItem value="估算">估算</MenuItem>
          </TextField>
        </Stack>

        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2}>
          <TextField label="群标识（按群确认一次）" value={groupRef}
            onChange={(event) => setGroupRef(event.target.value)} />
          <TextField label="覆盖样本数 n（≥30）" type="number" value={sampleN}
            onChange={(event) => setSampleN(event.target.value)} />
          <TextField label="confirmation_ref（必填，不代填）" value={confirmationRef}
            onChange={(event) => setConfirmationRef(event.target.value)} />
          <TextField label="business_known_approval_ref（仅 business_declared 时必填）"
            value={approvalRef} onChange={(event) => setApprovalRef(event.target.value)} />
        </Stack>
        <TextField label="异类 SKU 引用（逗号分隔，单独确认；群内其余继承）"
          value={outlierText} onChange={(event) => setOutlierText(event.target.value)} />

        {localError && <Alert severity="warning">{localError}</Alert>}
        {conflict.length > 0 && (
          <Alert severity="error">
            PIPE_CALIBER_CONFLICT：三问答案与探查冲突，已阻断。
            {conflict.map((item, index) => (
              <Box key={index} sx={{ ml: 2 }}>
                {item.field}：探查={item.probe}，答案={item.answer}（{item.reason}）
              </Box>
            ))}
          </Alert>
        )}
        {message && <Alert severity={conflict.length > 0 ? 'error' : 'success'}>{message}</Alert>}

        <Box>
          <Button variant="contained" onClick={submit} disabled={Boolean(localError) || submitting}>
            {submitting ? '确认中…' : '确认口径（第 1 次点击）'}
          </Button>
        </Box>
      </Stack>
    </Paper>
  );
}
