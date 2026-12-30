import { createPortal } from 'react-dom';
import React from 'react';
import { fmtNum } from '../../api/client';
import type { DispatchSheetData, LineLoad } from '../ApsInterventionModals';
import { useAppContext, useTerminology } from '../../store/AppContext';
import { TermTip } from '../TermTip';

interface ApsDispatchModalProps {
  open: boolean;
  onClose: () => void;
  dispatchTab: 'daily' | 'dispatch' | 'picking' | 'expedite';
  setDispatchTab: (t: 'daily' | 'dispatch' | 'picking' | 'expedite') => void;
  dispatchData: DispatchSheetData | null;
  dispatchLoading: boolean;
  dispatchDate: string;
  setDispatchDate: (d: string) => void;
  dispatchLine: string;
  setDispatchLine: (l: string) => void;
  lines: LineLoad[];
  uom: string;
  rateUom: string;
  opBusy: boolean;
  onReloadSheet: (dateVal: string, lineVal: string) => void;
  onExportCsv: () => void;
  onExportXlsx: () => void;
  onLocateAbnormal: (moId: string, lineCode: string) => void;
  onEnableAlt: (materialId: string) => void;
}

export const ApsDispatchModal = React.memo(function ApsDispatchModal({
  open,
  onClose,
  dispatchTab,
  setDispatchTab,
  dispatchData,
  dispatchLoading,
  dispatchDate,
  setDispatchDate,
  dispatchLine,
  setDispatchLine,
  lines,
  uom,
  rateUom,
  opBusy,
  onReloadSheet,
  onExportCsv,
  onExportXlsx,
  onLocateAbnormal,
  onEnableAlt,
}: ApsDispatchModalProps) {
  const { platformCaps } = useAppContext();
  const _t = useTerminology();
  const isFoodPack = (platformCaps?.active_pack_id || 'fmcg_food') === 'fmcg_food';
  const changeoverShort = _t('changeover_short_label', '换线/CIP');
  if (!open) return null;
  return createPortal(
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card v3-dispatch-modal" onClick={(e) => e.stopPropagation()} data-modal="dispatch-sheet">
        <div className="modal-head">
          <div>
            <strong>车间生产计划指令单（按日 × 产线 × SKU）&amp; 仓库领料清单</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              将最终确认的排产结果转化为车间班组可直接拿去执行的日计划单，支持按日期与产线筛选并导出 CSV
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          <div className="v3-dispatch-bar">
            <div className="seg-group">
              <button
                type="button"
                className={`seg-btn ${dispatchTab === 'daily' ? 'active' : ''}`}
                onClick={() => setDispatchTab('daily')}
              >
                按日×产线×SKU 生产计划单 ({dispatchData?.daily_plan_rows?.length ?? 0})
              </button>
              <button
                type="button"
                className={`seg-btn ${dispatchTab === 'dispatch' ? 'active' : ''}`}
                onClick={() => setDispatchTab('dispatch')}
              >
                工单派工汇总 ({dispatchData?.dispatch_rows.length ?? 0})
              </button>
              <button
                type="button"
                className={`seg-btn ${dispatchTab === 'picking' ? 'active' : ''}`}
                onClick={() => setDispatchTab('picking')}
              >
                仓库领料清单 ({dispatchData?.picking_rows.length ?? 0})
              </button>
              <button
                type="button"
                className={`seg-btn ${dispatchTab === 'expedite' ? 'active' : ''}`}
                data-dispatch-tab="expedite"
                onClick={() => setDispatchTab('expedite')}
              >
                缺料催料/替代料 ({dispatchData?.expedite_and_alternate_rows?.length ?? 0})
              </button>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <select
                className="v3-select"
                value={dispatchDate}
                onChange={(e) => {
                  setDispatchDate(e.target.value);
                  onReloadSheet(e.target.value, dispatchLine);
                }}
              >
                <option value="all">全部 14 天</option>
                {(dispatchData?.available_dates ?? []).map((dt) => (
                  <option key={dt} value={dt}>{dt}</option>
                ))}
              </select>
              <select
                className="v3-select"
                value={dispatchLine}
                onChange={(e) => {
                  setDispatchLine(e.target.value);
                  onReloadSheet(dispatchDate, e.target.value);
                }}
              >
                <option value="all">全部产线</option>
                {(dispatchData?.available_lines ?? lines.map((l) => ({ line_code: l.line_code, line_name: l.line_name }))).map((ln) => (
                  <option key={ln.line_code} value={ln.line_code}>{ln.line_name}</option>
                ))}
              </select>
              <button type="button" className="btn btn-sm" data-export-dispatch-csv="1" onClick={onExportCsv}>
                导出 CSV
              </button>
              <button type="button" className="btn btn-sm btn-primary" data-export-dispatch-xlsx="1" onClick={onExportXlsx}>
                导出 Excel (.xlsx)
              </button>
            </div>
          </div>

          {dispatchData?.abnormal_items && dispatchData.abnormal_items.length > 0 && (
            <div className="v3-dispatch-abnormal-bar" data-dispatch-abnormals="1">
              <strong style={{ color: '#b91c1c' }}>异常工单快速定位 ({dispatchData.abnormal_items.length})：</strong>
              {dispatchData.abnormal_items.slice(0, 5).map((ab) => (
                <button
                  key={ab.mo_id}
                  type="button"
                  className="btn btn-xs"
                  title={`${ab.root_cause_type}：${ab.root_cause_detail}`}
                  onClick={() => onLocateAbnormal(ab.mo_id, ab.line_code)}
                >
                  {ab.mo_id} · {ab.sku_name} ({ab.root_cause_type.slice(0, 4)}) →
                </button>
              ))}
            </div>
          )}

          {dispatchLoading ? (
            <div className="empty-state">正在汇总车间按日生产计划指令单…</div>
          ) : dispatchTab === 'daily' ? (
            <div className="tbl-wrap" style={{ maxHeight: 430, overflow: 'auto' }}>
              <table className="tbl v3-compact-tbl v3-dispatch-table" data-daily-plan-table="1">
                <thead>
                  <tr>
                    <th>日期 / 日序</th>
                    <th>车间 / 产线</th>
                    <th>班次</th>
                    <th>工单号</th>
                    <th>SKU / 商品</th>
                    <th className="num">当日计划({uom})</th>
                    <th className="num">工时(h)</th>
                    <th className="num">节拍({rateUom})</th>
                    <th>{isFoodPack ? <>换线 / <TermTip term="CIP" label="CIP" /></> : changeoverShort}</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {(dispatchData?.daily_plan_rows ?? []).map((r, idx) => (
                    <tr key={`${r.plan_date}-${r.line_code}-${r.mo_id}-${idx}`}>
                      <td className="tnum"><strong>{r.plan_date}</strong> <small>{r.day_label}</small></td>
                      <td>{r.line_name}</td>
                      <td><span className="pill pill-info">{r.shift_label}</span></td>
                      <td className="tnum">{r.mo_id}</td>
                      <td><strong>{r.sku_id}</strong> {r.sku_name}</td>
                      <td className="num tnum"><strong>{fmtNum(r.daily_qty, 0)}</strong></td>
                      <td className="num tnum">{fmtNum(r.daily_hours, 1)}</td>
                      <td className="num tnum">{fmtNum(r.net_rate, 0)}</td>
                      <td>{r.setup_note}</td>
                      <td>
                        <span className={`pill ${r.is_frozen ? 'pill-lock' : 'pill-ok'}`}>
                          {r.is_frozen ? '冻结执行' : '弹性计划'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : dispatchTab === 'dispatch' ? (
            <div className="tbl-wrap" style={{ maxHeight: 430, overflow: 'auto' }}>
              <table className="tbl v3-compact-tbl">
                <thead>
                  <tr>
                    <th>车间</th>
                    <th>产线</th>
                    <th>排产日期</th>
                    <th>工单号</th>
                    <th>SKU / 商品</th>
                    <th className="num">计划量</th>
                    <th className="num">工时</th>
                    <th>校验灯</th>
                  </tr>
                </thead>
                <tbody>
                  {(dispatchData?.dispatch_rows ?? []).map((r) => (
                    <tr key={r.mo_id}>
                      <td>{r.workshop_name}</td>
                      <td>{r.line_name}</td>
                      <td className="tnum">{r.start_date}</td>
                      <td className="tnum">{r.mo_id}</td>
                      <td><strong>{r.sku_id}</strong> {r.sku_name}</td>
                      <td className="num tnum">{fmtNum(r.plan_qty, 0)} {uom}</td>
                      <td className="num tnum">{fmtNum(r.plan_hours, 1)} h</td>
                      <td><span className={`v3-tl-pill is-${r.check_status}`}>{r.check_status === 'green' ? '绿灯' : r.check_status === 'yellow_override' ? '黄灯特批' : '红灯'}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : dispatchTab === 'picking' ? (
            <div className="tbl-wrap" style={{ maxHeight: 430, overflow: 'auto' }}>
              <table className="tbl v3-compact-tbl">
                <thead>
                  <tr>
                    <th>排产日期</th>
                    <th>产线 / 工单</th>
                    <th>工序</th>
                    <th>产品 SKU</th>
                    <th>物料编码 / 品名</th>
                    <th className="num">需领用量</th>
                    <th className="num">当前在库</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {(dispatchData?.picking_rows ?? []).map((r, idx) => (
                    <tr key={`${r.mo_id}-${r.material_id}-${idx}`}>
                      <td className="tnum">{r.start_date}</td>
                      <td>{r.line_name} · {r.mo_id}</td>
                      <td><span className="pill pill-neutral">{r.stage_name || '主工序'}</span></td>
                      <td>{r.sku_id} {r.sku_name}</td>
                      <td><strong>{r.material_id}</strong> {r.material_name}</td>
                      <td className="num tnum"><strong>{fmtNum(r.required_qty, 1)} {r.unit}</strong></td>
                      <td className="num tnum">{fmtNum(r.on_hand, 1)} {r.unit}</td>
                      <td><span className={`pill ${r.status === '库存充足' ? 'pill-ok' : 'pill-warn'}`}>{r.status}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="tbl-wrap" style={{ maxHeight: 430, overflow: 'auto' }}>
              <table className="tbl v3-compact-tbl" data-expedite-table="1">
                <thead>
                  <tr>
                    <th>拦截工单</th>
                    <th>SKU / 产线</th>
                    <th>缺口物料</th>
                    <th className="num">缺口量</th>
                    <th>在途 ETA</th>
                    <th>替代料方案与处置建议</th>
                    <th>执行动作</th>
                  </tr>
                </thead>
                <tbody>
                  {(dispatchData?.expedite_and_alternate_rows ?? []).length === 0 ? (
                    <tr>
                      <td colSpan={7} style={{ textAlign: 'center', color: '#64748b', padding: 20 }}>
                        当前全部排产工单物料齐套，无缺料催料或待替代项。
                      </td>
                    </tr>
                  ) : (
                    (dispatchData?.expedite_and_alternate_rows ?? []).map((r, idx) => (
                      <tr key={`${r.material_id}-${r.mo_id || idx}`}>
                        <td className="tnum">
                          <strong>{(r.impacted_mos?.length ? r.impacted_mos.join(', ') : r.mo_id) || '多笔关联工单'}</strong>
                          <br /><small>{r.supplier || r.due_date || '14天齐套扫描'}</small>
                        </td>
                        <td>{r.sku_name ? `${r.sku_id} ${r.sku_name}` : `需用 ${fmtNum(r.required_qty ?? 0, 0)} / 在库 ${fmtNum(r.on_hand ?? 0, 0)}`}<br /><small>{r.line_name || `在途 ${fmtNum(r.in_transit ?? 0, 0)} ${r.unit}`}</small></td>
                        <td><strong>{r.material_id}</strong> {r.material_name}</td>
                        <td className="num tnum" style={{ color: '#b91c1c' }}><strong>{fmtNum(r.shortage_gap ?? r.shortage_qty ?? 0, 1)} {r.unit}</strong></td>
                        <td className="tnum">{r.current_eta || r.eta_date || '待确认'}</td>
                        <td>
                          <div>{r.recommended_action || r.action_suggestion}</div>
                          {r.alt_material_id && (
                            <small style={{ color: '#1d4ed8' }}>
                              已审批替代料：{r.alt_material_id} {r.alt_material_name}
                            </small>
                          )}
                        </td>
                        <td>
                          {r.alt_material_id && !r.alt_enabled ? (
                            <button
                              type="button"
                              className="btn btn-xs btn-primary"
                              disabled={opBusy}
                              data-enable-alt-btn={r.material_id}
                              onClick={() => onEnableAlt(r.material_id)}
                            >
                              一键启用替代料
                            </button>
                          ) : (
                            <span className={`pill ${r.alt_enabled ? 'pill-ok' : 'pill-warn'}`}>
                              {r.alt_enabled ? '替代料已启用' : '待采购催料'}
                            </span>
                          )}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
});
