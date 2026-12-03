// 八步自动流水线入口页（G21 / G22 / G23）：客户只点两次（口径确认 / 推送确认），状态卡主动查询。
// 纪律：as_of 无默认值；不渲染伪造业务数字；数据来源为公开数据 + 模拟补丁，非真实客户数据。

import { useState } from 'react';
import {
  Alert,
  Paper,
  Stack,
  Step,
  StepLabel,
  Stepper,
  TextField,
  Typography,
} from '@mui/material';
import {
  CaliberCard,
  PushConfirmCard,
  TraceCard,
} from '../components/pipeline';
import type {
  CaliberConfirmPayload,
  CaliberConfirmation,
  Envelope as CaliberEnvelope,
  ProbeReport,
} from '../api/pipelineCaliber';

// 演示占位：真实租户编号由网关注入，前端不自造租户身份。
const TENANT_ID = '';

// 探查报告占位：未知字段留空 / null，不编造覆盖率、行数、单位等探查结论。
const PLACEHOLDER_REPORT: ProbeReport = {
  report_id: '待接入真实探查报告',
  tenant_id: TENANT_ID,
  source_ref: '待接入真实数据源',
  field_type: '待探查',
  time_granularity: '待探查',
  timestamp_column: null,
  known_at_derivable: false,
  known_at_basis: '',
  coverage: null,
  null_rate: null,
  unit_inferred: null,
  row_count: 0,
  probe_verdict: '证据不足',
  as_of: '',
  known_at: '',
  occurred_at: '',
  business_known_at: null,
  business_known_approval_ref: null,
  prefill_suggestion: {
    quantity_or_amount: null,
    terminal_or_distributor: null,
    actual_or_estimated: null,
    time_granularity: '',
    note: '演示占位：待接入真实探查预填建议，当前无建议',
  },
};

// 口径确认回调占位：不向后端提交基于占位报告的确认，不伪造「已确认」结果。
async function placeholderCaliberConfirm(
  _payload: CaliberConfirmPayload,
  _tenantId: string,
): Promise<CaliberEnvelope<CaliberConfirmation>> {
  return {
    code: 'NOT_CONNECTED',
    data: {
      confirmation_id: '',
      tenant_id: _tenantId,
      report_ref: _payload.report_ref,
      factor_set_group: '',
      three_answers: _payload.three_answers,
      known_at_strategy: 'first_ingest',
      business_known_approval_ref: null,
      coverage_sample_n: _payload.coverage_sample_n,
      confirmation_ref: _payload.confirmation_ref,
      outlier_handling: {},
      status: '',
      as_of: _payload.as_of,
      known_at: '',
      occurred_at: '',
      business_known_at: null,
      differences: [],
      group_confirm_count: 0,
      outlier_count: 0,
      feature_id: null,
    },
    message: '演示占位：口径确认待接入真实接口，未提交任何业务数据',
  };
}

const PIPELINE_STEPS = [
  '探查', '认领', '影响面', '建因子', '回测', '稳健性', '推送', '监控',
];

export default function PipelineWorkbench() {
  // as_of 必填、无默认值，不预填日期；三个组件共用同一知识边界。
  const [asOf, setAsOf] = useState('');

  return (
    <Stack spacing={2}>
      <Paper variant="outlined" sx={{ p: 3 }}>
        <Typography variant="h5" gutterBottom sx={{ fontWeight: 700 }}>
          八步自动流水线（G21 / G22 / G23）
        </Typography>
        <Alert severity="info" sx={{ mt: 2 }}>
          数据来源：公开数据 + 模拟补丁，非真实客户数据。
        </Alert>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
          新表接入后按八步推进：探查 → 认领 → 影响面 → 建因子 → 回测 → 稳健性 → 推送 → 监控。
          客户只点两次（口径确认 / 推送确认）；状态卡由客户主动查询，不自动弹窗、不轮询。
        </Typography>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 1 }}>
          当前为前端接入演示：探查报告、推送卡、状态卡均为空占位，待接入真实后端数据，
          不渲染伪造业务数字。as_of 必填、无默认值，不代客户回填。
        </Typography>
        <TextField
          label="as_of（知识边界，必填，无默认值）"
          type="date"
          value={asOf}
          onChange={(event) => setAsOf(event.target.value)}
          size="small"
          helperText="不预填日期；口径确认 / 推送确认 / 状态卡共用此边界"
          InputLabelProps={{ shrink: true }}
          sx={{ minWidth: 300, mt: 2 }}
        />
      </Paper>

      <Paper variant="outlined" sx={{ p: 2 }}>
        <Typography variant="subtitle1" gutterBottom sx={{ fontWeight: 700 }}>
          八步流程（下方为步骤示意，非真实流水线进度）
        </Typography>
        <Stepper activeStep={0} alternativeLabel>
          {PIPELINE_STEPS.map((label) => (
            <Step key={label}>
              <StepLabel>{label}</StepLabel>
            </Step>
          ))}
        </Stepper>
      </Paper>

      <CaliberCard
        report={PLACEHOLDER_REPORT}
        asOf={asOf}
        onAsOfChange={setAsOf}
        tenantId={TENANT_ID}
        onConfirm={placeholderCaliberConfirm}
      />
      <PushConfirmCard
        cards={[]}
        asOf={asOf}
        onAsOfChange={setAsOf}
        tenantId={TENANT_ID}
      />
      <TraceCard
        tenantId={TENANT_ID}
        asOf={asOf}
        onAsOfChange={setAsOf}
        initialCards={[]}
      />
    </Stack>
  );
}
