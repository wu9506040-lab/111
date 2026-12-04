// F-T02 补货建议页：系统只出建议，人工确认后生效；确认只记录状态，
// 不写排产 / 下单 / 定价。所有数字来自后端接口，失败显示真实错误，不回退假数。

import { useState } from 'react';
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  Paper,
  Stack,
  Table,
  TableBody,
  TableCell,
  TableContainer,
  TableHead,
  TableRow,
  Typography,
} from '@mui/material';
import {
  confirmAdvice,
  fetchBatchAdvice,
  type AdviceItem,
  type BatchAdviceData,
} from '../api/replenishment';

const DEMO_TENANT_ID = 'tenant-e2e-demo';
const LOCATION_ID = 'LOC-274';

function toIso(local: string): string | null {
  if (!local) return null;
  const date = new Date(local);
  return Number.isNaN(date.getTime()) ? null : date.toISOString();
}

function rangeText(row: AdviceItem): string {
  if (row.suggested_qty_low === null || row.suggested_qty_high === null) return '不可计算';
  return `${row.suggested_qty_low.toFixed(3)} – ${row.suggested_qty_high.toFixed(3)}`;
}

function serviceText(value: number | null): string {
  return value === null ? '不可计算' : `${(value * 100).toFixed(2)}%`;
}

function onHandText(row: AdviceItem): string {
  return row.on_hand_qty === null ? '不可计算' : row.on_hand_qty.toFixed(2);
}

export default function Replenishment() {
  const [asOf, setAsOf] = useState('');
  const [rows, setRows] = useState<AdviceItem[]>([]);
  const [meta, setMeta] = useState<BatchAdviceData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [notes, setNotes] = useState<Record<string, string>>({});

  async function loadAdvice() {
    const iso = toIso(asOf);
    if (!iso) {
      setError('请先选一个统计日期。系统不预填默认日期，必须手动选择。');
      return;
    }
    setLoading(true);
    setError(null);
    setNotes({});
    try {
      const envelope = await fetchBatchAdvice(
        { as_of: iso, location_id: LOCATION_ID },
        DEMO_TENANT_ID,
      );
      setRows(envelope.data.items);
      setMeta(envelope.data);
    } catch (e) {
      setRows([]);
      setMeta(null);
      setError(`取建议失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setLoading(false);
    }
  }

  async function handleConfirm(row: AdviceItem) {
    const iso = toIso(asOf);
    if (!iso || !row.advice_id) return;
    const adviceId = row.advice_id;
    setBusyId(adviceId);
    try {
      const envelope = await confirmAdvice({
        advice_id: adviceId,
        decision: '确认',
        reason_code: '计划员人工确认',
        confirmation_ref: `人工确认-${adviceId.slice(0, 8)}`,
        as_of: iso,
      }, DEMO_TENANT_ID);
      setRows((prev) => prev.map((item) => (
        item.advice_id === adviceId ? { ...item, state: envelope.data.state } : item
      )));
      setNotes((prev) => ({
        ...prev,
        [adviceId]: '已确认 · 演示阶段仅记录状态，不实际下单',
      }));
    } catch (e) {
      setNotes((prev) => ({
        ...prev,
        [adviceId]: `确认失败：${e instanceof Error ? e.message : String(e)}`,
      }));
    } finally {
      setBusyId(null);
    }
  }

  return (
    <Box>
      <Typography variant="h5" sx={{ fontWeight: 700, mb: 1 }}>
        补货建议
      </Typography>
      <Typography variant="body2" color="text.secondary" sx={{ mb: 2 }}>
        按所选时点，为每个 SKU 算出建议备货区间与服务水平目标。系统只给建议，不自动下单。
      </Typography>

      <Alert severity="info" sx={{ mb: 2 }}>
        人工确认后生效：逐条确认只记录确认状态，演示阶段不实际下单、不写排产 / 下单 / 定价。
      </Alert>
      <Alert severity="warning" sx={{ mb: 2 }}>
        当前数字基于演示数据。服务水平与提前期来自人工假设，只用于跑通流程，不进净损益结论。
      </Alert>

      <Paper variant="outlined" sx={{ p: 2, mb: 2 }}>
        <Typography variant="subtitle2" sx={{ mb: 1 }}>
          先选一个历史时点，系统会只展示那时已经知道的数据；日期不预填默认值。
        </Typography>
        <Stack direction={{ xs: 'column', sm: 'row' }} spacing={2} alignItems={{ sm: 'flex-end' }}>
          <label>
            <Typography variant="caption" display="block" sx={{ mb: 0.5 }}>
              统计日期（必填）
            </Typography>
            <input
              type="datetime-local"
              value={asOf}
              onChange={(event) => setAsOf(event.target.value)}
              aria-label="统计日期"
              style={{ padding: '8px', fontSize: '0.95rem' }}
            />
          </label>
          <Button
            variant="contained"
            onClick={loadAdvice}
            disabled={loading || !asOf}
            sx={{ height: 38 }}
          >
            {loading ? '计算中…' : '查看建议'}
          </Button>
          {loading && <CircularProgress size={24} />}
        </Stack>
      </Paper>

      {error && (
        <Alert severity="error" sx={{ mb: 2 }}>
          {error}
        </Alert>
      )}

      {meta && (
        <Typography variant="body2" sx={{ mb: 1 }}>
          共 {meta.total} 个 SKU · 库位 {meta.location_id} · 统计时点 {meta.as_of}
        </Typography>
      )}

      {rows.length > 0 && (
        <TableContainer component={Paper} variant="outlined">
          <Table size="small">
            <TableHead>
              <TableRow>
                <TableCell>SKU 编码</TableCell>
                <TableCell>库位</TableCell>
                <TableCell>建议备货区间（箱）</TableCell>
                <TableCell>服务水平目标</TableCell>
                <TableCell>当前在手（箱）</TableCell>
                <TableCell>证据等级</TableCell>
                <TableCell>水印</TableCell>
                <TableCell>状态</TableCell>
                <TableCell>操作</TableCell>
              </TableRow>
            </TableHead>
            <TableBody>
              {rows.map((row) => {
                const adviceId = row.advice_id ?? '';
                const canConfirm = row.advice_id !== null
                  && row.verdict === '通过'
                  && row.state !== '已确认'
                  && busyId !== adviceId;
                return (
                  <TableRow key={adviceId || row.sku_id} hover>
                    <TableCell sx={{ fontFamily: 'monospace' }}>{row.sku_id}</TableCell>
                    <TableCell>{row.location_id}</TableCell>
                    <TableCell>
                      {rangeText(row)}
                      {row.verdict !== '通过' && row.reason && (
                        <Typography variant="caption" display="block" color="text.secondary">
                          {row.reason}
                        </Typography>
                      )}
                    </TableCell>
                    <TableCell>{serviceText(row.service_level)}</TableCell>
                    <TableCell>{onHandText(row)}</TableCell>
                    <TableCell>
                      {row.evidence_grade ? (
                        <Chip size="small" variant="outlined" label={row.evidence_grade} />
                      ) : '—'}
                    </TableCell>
                    <TableCell>
                      {row.simulation_flag === true ? (
                        <Chip size="small" color="warning" label="演示数据" />
                      ) : '—'}
                    </TableCell>
                    <TableCell>
                      <Chip
                        size="small"
                        color={row.state === '已确认' ? 'success' : 'default'}
                        label={row.state || '不可计算'}
                      />
                    </TableCell>
                    <TableCell>
                      {busyId === adviceId ? (
                        <CircularProgress size={18} />
                      ) : canConfirm ? (
                        <Button size="small" variant="outlined" onClick={() => handleConfirm(row)}>
                          确认
                        </Button>
                      ) : null}
                      {notes[adviceId] && (
                        <Typography variant="caption" display="block" color="text.secondary">
                          {notes[adviceId]}
                        </Typography>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </TableContainer>
      )}

      <Typography variant="caption" color="text.secondary" sx={{ display: 'block', mt: 2 }}>
        建议数字按所选时点的历史数据与补货策略计算；证据不足时显示「不可计算」，不编造数字。
      </Typography>
    </Box>
  );
}
