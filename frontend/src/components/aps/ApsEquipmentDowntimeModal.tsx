import { createPortal } from 'react-dom';
import React from 'react';
import type { TimelineBlock } from '../ApsInterventionModals';
import { TermTip } from '../TermTip';

interface ApsEquipmentDowntimeModalProps {
  editingMaint: TimelineBlock | null;
  onClose: () => void;
  maintDate: string;
  setMaintDate: (v: string) => void;
  maintHours: number;
  setMaintHours: (v: number) => void;
  savingMaint: boolean;
  bdStageBusy: boolean;
  bdStageEta: number;
  setBdStageEta: (v: number) => void;
  bdStageNote: string;
  setBdStageNote: (v: string) => void;
  extendDeltaH: number;
  setExtendDeltaH: (v: number) => void;
  degradeSpeedPct: number;
  setDegradeSpeedPct: (v: number) => void;
  onDeleteMaint: () => void;
  onSaveMaint: () => void;
  onAdvanceBdStage: (dtId: number, stage: string, eta: number, note: string) => void;
  onDowntimeLifecycle: (
    action: 'early_recovery' | 'extend_ettr' | 'degrade_speed' | 'convert_pdm_to_pm',
    extra?: Record<string, unknown>,
  ) => void;
}

export const ApsEquipmentDowntimeModal = React.memo(function ApsEquipmentDowntimeModal({
  editingMaint,
  onClose,
  maintDate,
  setMaintDate,
  maintHours,
  setMaintHours,
  savingMaint,
  bdStageBusy,
  bdStageEta,
  setBdStageEta,
  bdStageNote,
  setBdStageNote,
  extendDeltaH,
  setExtendDeltaH,
  degradeSpeedPct,
  setDegradeSpeedPct,
  onDeleteMaint,
  onSaveMaint,
  onAdvanceBdStage,
  onDowntimeLifecycle,
}: ApsEquipmentDowntimeModalProps) {
  if (!editingMaint) return null;
  const evCat = editingMaint.event_category || (editingMaint.down_type?.includes('预警') ? 'PdM' : editingMaint.down_type?.includes('故障') ? 'BD' : 'PM');
  const evStatus = editingMaint.status || 'active';

  return createPortal(
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 490 }} onClick={(e) => e.stopPropagation()} data-modal="edit-maint" data-edit-maint-cat={evCat}>
        <div className="modal-head">
          <div>
            <strong>
              {evCat === 'BD'
                ? `🚨 实时突发故障处置台 · ${editingMaint.line_code}`
                : evCat === 'PdM'
                  ? `📡 设备预测隐患预警处置 · ${editingMaint.line_code}`
                  : `📅 管控计划检修窗口 · ${editingMaint.line_code}`}
            </strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              来源：{editingMaint.source || (evCat === 'BD' ? 'MES/Andon 实时报修' : evCat === 'PdM' ? 'IoT 传感器预警' : 'CMMS 维保计划')} · 日期 {editingMaint.start_date}
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          <p className="sub-text" style={{ marginBottom: 10 }}>{editingMaint.label}</p>

          {evCat === 'PM' && (
            <>
              <div className="v3-wo-form">
                <label>
                  <span>推迟 / 平移计划检修日期</span>
                  <input type="date" className="text-input" value={maintDate} onChange={(e) => setMaintDate(e.target.value)} />
                </label>
                <label>
                  <span>缩短 / 调整检修时长（小时）</span>
                  <input
                    type="number"
                    className="text-input"
                    min={0.5}
                    max={16}
                    step={0.5}
                    value={maintHours}
                    onChange={(e) => setMaintHours(Number(e.target.value) || 1)}
                  />
                </label>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginTop: 14 }}>
                <button
                  type="button"
                  className="btn btn-sm btn-danger"
                  disabled={savingMaint}
                  data-maint-delete-btn="1"
                  onClick={onDeleteMaint}
                >
                  取消检修（为急单让路）
                </button>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button type="button" className="btn btn-sm" onClick={onClose}>关闭</button>
                  <button type="button" className="btn btn-sm btn-primary" disabled={savingMaint} data-maint-save-btn="1" onClick={onSaveMaint}>
                    {savingMaint ? '保存中…' : '保存检修调整'}
                  </button>
                </div>
              </div>
            </>
          )}

          {evCat === 'BD' && (
            <>
              <div className="v3-modal-hint" style={{ background: '#fef2f2', borderColor: '#fecaca' }}>
                当前状态：<strong>{evStatus === 'degraded' ? `带病降速运行 (${editingMaint.degraded_speed_pct ?? 70}%)` : `抢修停机中（预计 ETTR ${editingMaint.impact_h ?? editingMaint.hours}h）`}</strong>。真实突发故障不可「改期到下周」，请按现场抢修进展执行以下处置：
                <div
                  data-testid="v135-bd-stage-stepper"
                  style={{
                    marginTop: 10,
                    padding: '10px 12px',
                    background: '#f8fafc',
                    border: '1px solid #cbd5e1',
                    borderRadius: 8,
                  }}
                >
                  <div style={{ fontSize: 12, fontWeight: 700, color: '#0f172a', marginBottom: 6 }}>
                    🛠️ 渐进确认状态机（T0 报修 → T1 初诊 → T2 备件 → T3 完工回写 <TermTip term="MTTR" label="MTTR" />）
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 8 }}>
                    {[
                      { code: 'T0_REPORTED', label: 'T0 已报修' },
                      { code: 'T1_TRIAGED', label: 'T1 现场初诊' },
                      { code: 'T2_PARTS_WAIT', label: 'T2 备件确认' },
                      { code: 'T3_RESOLVED', label: 'T3 修复完工' },
                    ].map((st) => {
                      const curStage = String((editingMaint as unknown as Record<string, unknown>).confirm_stage || 'T0_REPORTED');
                      const active = curStage === st.code;
                      return (
                        <button
                          key={st.code}
                          type="button"
                          className="btn btn-sm"
                          data-testid={`v135-stage-${st.code}`}
                          disabled={bdStageBusy}
                          onClick={() => editingMaint.id && onAdvanceBdStage(Number(editingMaint.id), st.code, bdStageEta, bdStageNote)}
                          style={{
                            fontSize: 11,
                            padding: '3px 8px',
                            background: active ? '#2563eb' : '#ffffff',
                            color: active ? '#ffffff' : '#334155',
                            borderColor: active ? '#2563eb' : '#cbd5e1',
                            fontWeight: active ? 700 : 500,
                          }}
                        >
                          {st.label}
                        </button>
                      );
                    })}
                  </div>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', fontSize: 12 }}>
                    <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                      预计/实际耗时(h):
                      <input
                        type="number"
                        min={0.5}
                        max={72}
                        step={0.5}
                        value={bdStageEta}
                        onChange={(e) => setBdStageEta(Number(e.target.value) || 1)}
                        style={{ width: 64, padding: '2px 6px', border: '1px solid #cbd5e1', borderRadius: 4 }}
                      />
                    </label>
                    <input
                      type="text"
                      placeholder="现场初诊/换件备注（可选）"
                      value={bdStageNote}
                      onChange={(e) => setBdStageNote(e.target.value)}
                      style={{ flex: 1, minWidth: 140, padding: '2px 8px', border: '1px solid #cbd5e1', borderRadius: 4 }}
                    />
                  </div>
                </div>
              </div>
              <div className="v3-bd-action-grid">
                <div className="v3-bd-action-card">
                  <div>
                    <strong>✅ 提前修好，立即恢复开机（Early Recovery）</strong>
                    <small>释放剩余停机产能，自动把被顺延的工单拉回原窗口</small>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    disabled={savingMaint}
                    data-bd-action="early_recovery"
                    onClick={() => onDowntimeLifecycle('early_recovery', { actual_hours: 0 })}
                  >
                    提前恢复
                  </button>
                </div>
                <div className="v3-bd-action-card">
                  <div>
                    <strong>⏱ 备件未到，延长预计修复时长（ETTR）</strong>
                    <small>
                      延长
                      <input
                        type="number"
                        min={0.5}
                        max={12}
                        step={0.5}
                        value={extendDeltaH}
                        onChange={(e) => setExtendDeltaH(Math.max(0.5, Number(e.target.value) || 2))}
                        style={{ width: 52, margin: '0 4px', padding: '1px 4px' }}
                      />
                      小时，联动顺延后续工单并重算交付风险
                    </small>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-warn-outline"
                    disabled={savingMaint}
                    data-bd-action="extend_ettr"
                    onClick={() => onDowntimeLifecycle('extend_ettr', { delta_hours: extendDeltaH })}
                  >
                    延长 +{extendDeltaH}h
                  </button>
                </div>
                <div className="v3-bd-action-card">
                  <div>
                    <strong>🐢 转为带病降速运行保急单（Degraded Speed）</strong>
                    <small>
                      以
                      <input
                        type="number"
                        min={40}
                        max={95}
                        step={5}
                        value={degradeSpeedPct}
                        onChange={(e) => setDegradeSpeedPct(Math.max(40, Math.min(95, Number(e.target.value) || 70)))}
                        style={{ width: 54, margin: '0 4px', padding: '1px 4px' }}
                      />
                      % 节拍恢复连续生产（适合高销售额急单临时顶产）
                    </small>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-soft"
                    disabled={savingMaint}
                    data-bd-action="degrade_speed"
                    onClick={() => onDowntimeLifecycle('degrade_speed', { degraded_speed_pct: degradeSpeedPct })}
                  >
                    降速 {degradeSpeedPct}%
                  </button>
                </div>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 12 }}>
                <button
                  type="button"
                  className="link-btn"
                  style={{ color: '#dc2626', fontSize: 12 }}
                  disabled={savingMaint}
                  data-maint-delete-btn="1"
                  onClick={onDeleteMaint}
                >
                  误报记录 · 撤销此故障单
                </button>
                <button type="button" className="btn btn-sm" onClick={onClose}>关闭</button>
              </div>
            </>
          )}

          {evCat === 'PdM' && (
            <>
              <div className="v3-modal-hint" style={{ background: '#fffbeb', borderColor: '#fde68a' }}>
                当前为 IoT 预测预警态（<strong>0h 停机</strong>，尚未阻断排产）。建议趁低峰期转为计划检修防突发趴窝，或降速扛过急单高峰。
              </div>
              <div className="v3-wo-form" style={{ marginTop: 10 }}>
                <label>
                  <span>转计划检修的目标日期</span>
                  <input type="date" className="text-input" value={maintDate} onChange={(e) => setMaintDate(e.target.value)} />
                </label>
                <label>
                  <span>预计检修耗时（h）</span>
                  <input
                    type="number"
                    className="text-input"
                    min={1}
                    max={12}
                    step={0.5}
                    value={maintHours}
                    onChange={(e) => setMaintHours(Number(e.target.value) || 3)}
                  />
                </label>
              </div>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginTop: 14 }}>
                <button
                  type="button"
                  className="btn btn-sm btn-danger"
                  disabled={savingMaint}
                  data-maint-delete-btn="1"
                  onClick={onDeleteMaint}
                >
                  忽略/解除预警
                </button>
                <div style={{ display: 'flex', gap: 8 }}>
                  <button
                    type="button"
                    className="btn btn-sm btn-soft"
                    disabled={savingMaint}
                    data-pdm-action="degrade_speed"
                    onClick={() => onDowntimeLifecycle('degrade_speed', { degraded_speed_pct: 75 })}
                  >
                    降速 75% 扛急单
                  </button>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    disabled={savingMaint}
                    data-pdm-action="convert_pdm_to_pm"
                    onClick={() => onDowntimeLifecycle('convert_pdm_to_pm', { target_date: maintDate, impact_h: maintHours })}
                  >
                    转为计划检修 (PM)
                  </button>
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
});
