import { createPortal } from 'react-dom';
import { useCallback, useEffect, useState } from 'react';
import { apiGet, fmtNum } from '../api/client';
import { useTerminology, useUnitConfig } from '../store/AppContext';

interface PickingItem {
  material_id: string;
  material_name: string;
  unit: string;
  required_qty: number;
  on_hand: number | null;
  in_transit: number | null;
  adequate: boolean;
  eta_date: string;
}

interface PlanRow {
  plan_date: string;
  day_label: string;
  factory_code: string;
  line_code: string;
  line_name: string;
  shift: string;
  shift_hours: string;
  start_clock: string;
  end_clock: string;
  mo_id: string;
  sku_id: string;
  sku_name: string;
  op_seq: number;
  op_name: string;
  std_rate: number;
  plan_qty: number;
  plan_hours: number;
  cip_window: string;
  setup_hours: number;
  due_date: string;
  priority: string;
  picking_list: PickingItem[];
  notes: string;
}

interface ExecutablePlan {
  factory: string;
  plan_id: string;
  start_date: string;
  horizon_days: number;
  generated_at: string;
  columns: string[];
  rows: PlanRow[];
  totals: { row_count: number; mo_count: number; plan_qty: number; plan_hours: number; setup_hours: number };
}

interface Props {
  open: boolean;
  onClose: () => void;
  factory: string;
}

export default function ExecutablePlanModal({ open, onClose, factory }: Props) {
  const { baseUom, rateUom } = useUnitConfig();
  const _t = useTerminology();
  const changeoverShort = _t('changeover_short_label', '换线/CIP');
  const [data, setData] = useState<ExecutablePlan | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [expanded, setExpanded] = useState<string>('');

  const load = useCallback(() => {
    setLoading(true);
    setError('');
    apiGet<ExecutablePlan>('/aps/executable-plan', { factory, horizon_days: 14 })
      .then((res) => setData(res))
      .catch((e: Error) => setError(e.message || '可执行生产计划表加载失败'))
      .finally(() => setLoading(false));
  }, [factory]);

  useEffect(() => {
    if (open) load();
  }, [open, load]);

  if (!open) return null;
  const exportUrl = `/api/v1/aps/executable-plan/export?factory=${encodeURIComponent(factory)}&horizon_days=14`;

  return createPortal(
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card v3-exec-plan-modal" style={{ maxWidth: 1380, width: '96vw', maxHeight: '92vh', display: 'flex', flexDirection: 'column' }} onClick={(e) => e.stopPropagation()} data-executable-plan-modal="1">
        <div className="modal-head">
          <div>
            <h3>可执行生产计划表（产线 × 日期 × 班次，可直接下发车间）</h3>
            <small>
              {data ? `${data.start_date} 起 ${data.horizon_days} 天 · 计划 ${data.plan_id || ''} · ${data.totals.mo_count} 张工单 / ${data.totals.row_count} 个产线日班次段 · 合计 ${fmtNum(data.totals.plan_qty, 0)} ${baseUom} / ${fmtNum(data.totals.plan_hours, 1)}h` : '加载中…'}
            </small>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <a className="btn btn-sm btn-primary" href={exportUrl} download data-export-exec-plan="1">⬇ 导出 Excel 计划表</a>
            <button type="button" className="btn btn-sm" onClick={() => window.print()}>🖨 打印</button>
            <button type="button" className="btn btn-sm btn-soft" onClick={onClose}>关闭</button>
          </div>
        </div>
        <div className="modal-body" style={{ overflow: 'auto', maxHeight: 'calc(92vh - 92px)' }}>
          {loading && <div className="empty-state">正在按最新工艺节拍、{changeoverShort} 与领料清单编制可执行计划表…</div>}
          {error && <div className="empty-state">⚠ {error}</div>}
          {!loading && data && (
            <>
              <div className="v3-exec-plan-strip">
                <span>计划区间 <strong>{data.start_date} ~ {data.rows.length ? data.rows[data.rows.length - 1].plan_date : data.start_date}</strong></span>
                <span>班次段 <strong>{data.totals.row_count}</strong></span>
                <span>计划产量 <strong>{fmtNum(data.totals.plan_qty, 0)} {baseUom}</strong></span>
                <span>占用工时 <strong>{fmtNum(data.totals.plan_hours, 1)} h</strong></span>
                <span>{changeoverShort} <strong>{fmtNum(data.totals.setup_hours, 1)} h</strong></span>
                <span>生成时间 <strong>{data.generated_at.slice(0, 16)}</strong></span>
              </div>
              <table className="v3-exec-plan-table" data-exec-plan-table="1">
                <thead>
                  <tr>
                    <th>产线</th><th>日期</th><th>班次</th><th>开机-收工</th><th>工单号</th><th>SKU / 品名</th><th>工序</th>
                    <th>节拍({rateUom})</th><th>计划产量({baseUom})</th><th>{changeoverShort}窗口</th><th>交期</th><th>领料齐套</th><th>注意事项</th>
                  </tr>
                </thead>
                <tbody>
                  {data.rows.map((r, idx) => {
                    const key = `${r.line_code}-${r.plan_date}-${r.mo_id}-${idx}`;
                    const badPick = r.picking_list.filter((p) => !p.adequate).length;
                    const isOpen = expanded === key;
                    return (
                      <tr key={key} data-exec-row={`${r.line_code}-${r.plan_date}`}>
                        <td>{r.line_code} {r.line_name}</td>
                        <td className="tnum">{r.plan_date}</td>
                        <td>{r.shift}</td>
                        <td className="tnum">{r.start_clock}-{r.end_clock}</td>
                        <td>{r.mo_id}</td>
                        <td>{r.sku_id} {r.sku_name}</td>
                        <td>{r.op_name}</td>
                        <td className="tnum">{r.std_rate}</td>
                        <td className="tnum"><strong>{fmtNum(r.plan_qty, 0)}</strong></td>
                        <td>{r.cip_window || '—'}</td>
                        <td className="tnum">{r.due_date}</td>
                        <td>
                          <button
                            type="button"
                            className={`btn btn-xs ${badPick ? 'btn-soft' : ''}`}
                            onClick={() => setExpanded(isOpen ? '' : key)}
                            title="点击查看该班次逐项领料清单"
                          >
                            {r.picking_list.length ? `${r.picking_list.length} 项${badPick ? ` · 缺 ${badPick}` : ' · 齐套'}` : '无领料'}
                          </button>
                          {isOpen && (
                            <div className="v3-exec-pick-list">
                              {r.picking_list.map((p) => (
                                <div key={p.material_id} className={p.adequate ? '' : 'is-short'}>
                                  {p.material_id} {p.material_name} · 需 {fmtNum(p.required_qty, 2)}{p.unit}
                                  {p.on_hand != null ? ` / 现货 ${fmtNum(p.on_hand, 1)}${p.unit}` : ''}
                                  {p.in_transit ? ` / 在途 ${fmtNum(p.in_transit, 1)}` : ''}
                                  {p.eta_date ? ` / ETA ${p.eta_date}` : ''}
                                  {!p.adequate ? '（缺料）' : ''}
                                </div>
                              ))}
                            </div>
                          )}
                        </td>
                        <td>{r.notes || '—'}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              {!data.rows.length && <div className="empty-state">当前范围暂无已排产工单</div>}
            </>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
