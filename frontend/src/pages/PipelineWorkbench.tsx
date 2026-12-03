// 八步自动流水线入口页（G21 / G22 / G23）：客户只点两次（口径确认 / 推送确认），状态卡主动查询。
// 纪律：as_of 无默认值；不渲染伪造业务数字；数据来源为公开数据 + 模拟补丁，非真实客户数据。
// 本页已接通真实后端 API：data/sample → probe → caliber/confirm → trace，失败如实显示错误。

import { useState } from 'react';
import {
  Alert, Box, Button, Chip, CircularProgress, Paper, Stack, Step, StepLabel, Stepper,
  TextField, Typography,
} from '@mui/material';
import {
  CaliberCard,
  PushConfirmCard,
  TraceCard,
} from '../components/pipeline';
import {
  postPipelineSample,
  postProbe,
  confirmCaliber,
  type CaliberConfirmPayload,
  type CaliberConfirmation,
  type Envelope as CaliberEnvelope,
  type PipelineSampleData,
  type ProbeReport,
} from '../api/pipelineCaliber';
import { getTraceCard, type TraceCardData } from '../api/pipelineTrace';

// 演示租户：与 backend/scripts/demo_pipeline_e2e.py 的 TENANT 一致，非真实客户身份；
// 生产环境应由网关注入 X-Tenant-Id，前端不自造租户身份。
const DEMO_TENANT_ID = 'tenant-e2e-demo';
const DEMO_SAMPLE_SIZE = 480;
const DEMO_SEED = 20261202;
// 自动化演练模拟客户第 1 次点击：用固定演示引用，非系统代填；客户可另填真实引用再确认。
const DEMO_CONFIRMATION_REF = 'cfm-demo-20261202';
const DEMO_GROUP_REF = 'group-demo-e2e';
// 演练脚本固定边界，仅作为可选项提示，不预填、不代客户回填。
const DEMO_AS_OF_HINT = '2026-12-02';

const PIPELINE_STEPS = [
  '探查', '认领', '影响面', '建因子', '回测', '稳健性', '推送', '监控',
];

interface StepResult {
  label: string;
  status: 'ok' | 'error';
  detail: string;
}

function toIso(date: string): string {
  return `${date}T00:00:00Z`;
}

function errorMessage(exc: unknown): string {
  return exc instanceof Error ? exc.message : '请求失败';
}

export default function PipelineWorkbench() {
  // as_of 必填、无默认值，不预填日期；三个组件共用同一知识边界。
  const [asOf, setAsOf] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [results, setResults] = useState<StepResult[]>([]);
  const [sample, setSample] = useState<PipelineSampleData | null>(null);
  const [report, setReport] = useState<ProbeReport | null>(null);
  const [confirmation, setConfirmation] = useState<CaliberConfirmation | null>(null);
  const [traceCards, setTraceCards] = useState<TraceCardData[]>([]);
  const [traceMessage, setTraceMessage] = useState('');

  async function runDemo(): Promise<void> {
    if (!asOf) {
      setError('as_of 必填，无默认值；请先选择知识边界再开始演练');
      return;
    }
    const boundary = toIso(asOf);
    setLoading(true);
    setError('');
    setResults([]);
    setSample(null);
    setReport(null);
    setConfirmation(null);
    setTraceCards([]);
    setTraceMessage('');
    const log: StepResult[] = [];

    try {
      // ① 数据加载：真实 CSV 确定性采样（后端读文件，不做业务判断）。
      const sampleEnvelope = await postPipelineSample(
        { sample_size: DEMO_SAMPLE_SIZE, seed: DEMO_SEED },
        DEMO_TENANT_ID,
      );
      if (sampleEnvelope.code !== 'OK' || !sampleEnvelope.data) {
        throw new Error(`数据加载失败 ${sampleEnvelope.code}：${sampleEnvelope.message}`);
      }
      const sampleData = sampleEnvelope.data;
      setSample(sampleData);
      log.push({
        label: '① 数据加载',
        status: 'ok',
        detail: `${sampleData.row_count} 行 / ${sampleData.columns.length} 列 / sha256 ${sampleData.sha256.slice(0, 12)}… / ${sampleData.source_ref}`,
      });
      setResults([...log]);

      // ② 探查：映射为探查所需字段（与演练脚本 step_one 同口径），再走真实 probe API。
      const probeRows: Array<Record<string, unknown>> = sampleData.rows.map((row) => ({
        occurred_at: row.occurred_at,
        known_at: row.known_at,
        sale_amount: row.sale_amount,
      }));
      const probeEnvelope = await postProbe(
        {
          source_ref: sampleData.source_ref,
          rows: probeRows,
          row_count: sampleData.row_count,
          declared_time_column: 'occurred_at',
          as_of: boundary,
        },
        DEMO_TENANT_ID,
      );
      if (probeEnvelope.code !== 'OK' || !probeEnvelope.data) {
        throw new Error(`探查失败 ${probeEnvelope.code}：${probeEnvelope.message}`);
      }
      const probeReport = probeEnvelope.data;
      setReport(probeReport);
      log.push({
        label: '② 探查',
        status: 'ok',
        detail: `报告 ${probeReport.report_id} / 结论 ${probeReport.probe_verdict} / 行数 ${probeReport.row_count} / 时间戳列 ${probeReport.timestamp_column ?? '—'}`,
      });
      setResults([...log]);

      if (probeReport.probe_verdict !== '通过') {
        throw new Error(`探查结论为「${probeReport.probe_verdict}」，不进口径确认`);
      }

      // ③ 口径确认：模拟客户第 1 次点击，答案取探查预填（非真值由客户复核）。
      const prefill = probeReport.prefill_suggestion;
      const confirmEnvelope = await confirmCaliber(
        {
          report_ref: probeReport.report_id,
          group_ref: DEMO_GROUP_REF,
          three_answers: {
            quantity_or_amount: prefill.quantity_or_amount ?? '金额',
            terminal_or_distributor: '门店',
            actual_or_estimated: prefill.actual_or_estimated ?? '实测',
          },
          as_of: boundary,
          coverage_sample_n: sampleData.row_count,
          confirmation_ref: DEMO_CONFIRMATION_REF,
          factor_set_group: DEMO_GROUP_REF,
          known_at_strategy: probeReport.known_at_basis === 'event_time'
            ? 'event_time' : 'first_ingest',
          sku_count: 5,
        },
        DEMO_TENANT_ID,
      );
      if (confirmEnvelope.code !== 'OK' || !confirmEnvelope.data) {
        throw new Error(`口径确认失败 ${confirmEnvelope.code}：${confirmEnvelope.message}`);
      }
      const confirmData = confirmEnvelope.data;
      setConfirmation(confirmData);
      log.push({
        label: '③ 口径确认',
        status: 'ok',
        detail: `状态 ${confirmData.status} / confirmation_ref ${confirmData.confirmation_ref} / 策略 ${confirmData.known_at_strategy}`,
      });
      setResults([...log]);

      // ④ 状态卡：客户主动查询；未建卡时如实展示真实错误码，不伪造状态卡。
      const traceEnvelope = await getTraceCard(
        sampleData.source_ref, DEMO_TENANT_ID, boundary,
      );
      if (traceEnvelope.code === 'OK' && traceEnvelope.data) {
        setTraceCards([traceEnvelope.data]);
        setTraceMessage('已按 source_ref 查得真实状态卡（客户主动查询，系统未推送）');
        log.push({
          label: '④ 状态卡',
          status: 'ok',
          detail: `${traceEnvelope.data.stage} / ${traceEnvelope.data.verdict} / ${traceEnvelope.data.stop_reason_code ?? '无停卡原因'}`,
        });
      } else {
        setTraceMessage(
          `${traceEnvelope.code}：${traceEnvelope.message}（真实 API 返回，未建卡时不伪造状态卡）`,
        );
        log.push({
          label: '④ 状态卡',
          status: 'error',
          detail: `${traceEnvelope.code}：${traceEnvelope.message}`,
        });
      }
      setResults([...log]);
    } catch (exc) {
      const message = errorMessage(exc);
      setError(message);
      log.push({ label: '执行中断', status: 'error', detail: message });
      setResults([...log]);
    } finally {
      setLoading(false);
    }
  }

  // CaliberCard 的确认回调显式走真实 API，杜绝任何 NOT_CONNECTED 占位路径。
  async function handleCaliberConfirm(
    payload: CaliberConfirmPayload,
    tenantId: string,
  ): Promise<CaliberEnvelope<CaliberConfirmation>> {
    return confirmCaliber(payload, tenantId || DEMO_TENANT_ID);
  }

  return (
    <Stack spacing={2}>
      <Paper variant="outlined" sx={{ p: 3 }}>
        <Typography variant="h5" gutterBottom sx={{ fontWeight: 700 }}>
          八步自动流水线（G21 / G22 / G23）
        </Typography>
        <Alert severity="info" sx={{ mt: 2 }}>
          数据来源：公开数据 + 模拟补丁，非真实客户数据。点击下方「开始演练」后，
          数据 / 探查 / 口径确认 / 状态卡均直接调用后端真实 API，失败如实显示。
        </Alert>
        <Typography variant="body2" color="text.secondary" sx={{ mt: 2 }}>
          新表接入后按八步推进：探查 → 认领 → 影响面 → 建因子 → 回测 → 稳健性 → 推送 → 监控。
          客户只点两次（口径确认 / 推送确认）；状态卡由客户主动查询，不自动弹窗、不轮询。
        </Typography>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} sx={{ mt: 2, alignItems: 'center' }}>
          <TextField
            label="as_of（知识边界，必填，无默认值）"
            type="date"
            value={asOf}
            onChange={(event) => setAsOf(event.target.value)}
            size="small"
            helperText={`不预填日期；演练数据边界为 ${DEMO_AS_OF_HINT}（仅提示，不代填）`}
            InputLabelProps={{ shrink: true }}
            sx={{ minWidth: 300 }}
          />
          <Button
            variant="contained"
            onClick={() => void runDemo()}
            disabled={loading || !asOf}
          >
            {loading ? <CircularProgress size={20} /> : '开始演练'}
          </Button>
        </Stack>
        {!asOf && (
          <Alert severity="warning" sx={{ mt: 2 }}>
            as_of 必填无默认值：未选择知识边界时不允许提交（防泄漏承重墙）。
          </Alert>
        )}
        {error && <Alert severity="error" sx={{ mt: 2 }}>{error}</Alert>}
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

      {results.length > 0 && (
        <Paper variant="outlined" sx={{ p: 2 }}>
          <Typography variant="subtitle1" gutterBottom sx={{ fontWeight: 700 }}>
            真实 API 调用结果
          </Typography>
          <Stack spacing={1}>
            {results.map((item) => (
              <Stack key={item.label} direction="row" spacing={1} alignItems="center">
                <Chip
                  size="small"
                  color={item.status === 'ok' ? 'success' : 'error'}
                  label={item.label}
                />
                <Typography variant="body2">{item.detail}</Typography>
              </Stack>
            ))}
          </Stack>
          {sample && confirmation && (
            <Alert severity="success" sx={{ mt: 2 }}>
              已完成：真实采样 {sample.row_count} 行 → 真实探查报告 → 客户第 1 次口径确认
              （{confirmation.confirmation_ref}）。状态卡为真实查询结果，未建卡时显示真实错误码。
            </Alert>
          )}
        </Paper>
      )}

      {report ? (
        <CaliberCard
          key={report.report_id}
          report={report}
          asOf={asOf}
          onAsOfChange={setAsOf}
          asOfOptions={[DEMO_AS_OF_HINT]}
          tenantId={DEMO_TENANT_ID}
          onConfirm={handleCaliberConfirm}
        />
      ) : (
        <Alert severity="info">
          尚未探查：点击「开始演练」后，此处将显示后端真实探查报告与预填建议（非伪造数据）。
        </Alert>
      )}

      <Paper variant="outlined" sx={{ p: 2 }}>
        <Alert severity="info">
          推送确认卡（客户第 2 次点击）仍为空占位：本轮接入范围为数据加载 / 探查 / 口径确认 /
          状态卡，推送接口未在本页触发，不展示伪造推送结果。
        </Alert>
        <Box sx={{ mt: 1 }}>
          <PushConfirmCard
            cards={[]}
            asOf={asOf}
            onAsOfChange={setAsOf}
            tenantId={DEMO_TENANT_ID}
          />
        </Box>
      </Paper>

      <TraceCard
        key={traceCards.map((card) => `${card.source_ref}-${card.stage}`).join('|') || 'empty'}
        tenantId={DEMO_TENANT_ID}
        asOf={asOf}
        onAsOfChange={setAsOf}
        asOfOptions={[DEMO_AS_OF_HINT]}
        initialCards={traceCards}
      />
      {traceMessage && <Alert severity="info">{traceMessage}</Alert>}
    </Stack>
  );
}
