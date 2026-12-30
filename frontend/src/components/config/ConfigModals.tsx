import { useEffect, useState, type Dispatch, type SetStateAction } from 'react';
import { apiGet, apiPut } from '../../api/client';
import { pretty, txt, type Dict, type QuarantineFixState, type TraceEvidence } from './configTypes';

export interface ConfigModalsProps {
  factories: Dict[];
  sortedLines: Dict[];
  rateUom: string;
  busy: string;

  lineModal: Dict | null;
  setLineModal: Dispatch<SetStateAction<Dict | null>>;
  onSaveLineModal: () => void;

  shiftModal: Dict | null;
  setShiftModal: Dispatch<SetStateAction<Dict | null>>;
  onSaveShiftModal: () => void;

  downModal: Dict | null;
  setDownModal: Dispatch<SetStateAction<Dict | null>>;
  onSaveDowntimeModal: () => void;

  quarantineFix: QuarantineFixState | null;
  setQuarantineFix: Dispatch<SetStateAction<QuarantineFixState | null>>;
  onSubmitQuarantineFix: () => void;

  traceDetail: TraceEvidence | null;
  setTraceDetail: Dispatch<SetStateAction<TraceEvidence | null>>;
  fbRating: 'up' | 'down' | '';
  fbComment: string;
  setFbComment: (v: string) => void;
  fbSaving: boolean;
  onSaveTraceFeedback: (rating: 'up' | 'down') => void;
}

export function ConfigModals({
  factories,
  sortedLines,
  rateUom,
  busy,
  lineModal,
  setLineModal,
  onSaveLineModal,
  shiftModal,
  setShiftModal,
  onSaveShiftModal,
  downModal,
  setDownModal,
  onSaveDowntimeModal,
  quarantineFix,
  setQuarantineFix,
  onSubmitQuarantineFix,
  traceDetail,
  setTraceDetail,
  fbRating,
  fbComment,
  setFbComment,
  fbSaving,
  onSaveTraceFeedback,
}: ConfigModalsProps) {
  const [lineProcs, setLineProcs] = useState<Array<{ process_code: string; process_name: string }>>([]);
  const [lineProcChecks, setLineProcChecks] = useState<Record<string, { enabled: boolean; priority: number; eff_factor: number }>>({});
  const [parallelDraft, setParallelDraft] = useState<number>(1);
  const [procBusy, setProcBusy] = useState(false);

  const editLineCode = txt(lineModal?.line_code);
  useEffect(() => {
    if (!lineModal) return;
    setParallelDraft(Math.max(1, Number(lineModal.parallel_stations) || 1));
    if (!editLineCode) return;
    Promise.all([
      apiGet<{ items: Array<{ process_code: string; process_name: string }> }>('/master-data/processes'),
      apiGet<{ items: Array<{ process_code: string; line_code: string; priority: number; eff_factor: number; is_enabled: number }> }>('/master-data/process-line-compat'),
    ]).then(([pr, cr]) => {
      const pList = pr.items || [];
      setLineProcs(pList);
      const next: Record<string, { enabled: boolean; priority: number; eff_factor: number }> = {};
      for (const p of pList) {
        const hit = (cr.items || []).find((c) => c.process_code === p.process_code && c.line_code === editLineCode);
        next[p.process_code] = {
          enabled: Boolean(hit?.is_enabled),
          priority: Number(hit?.priority || 2),
          eff_factor: Number(hit?.eff_factor || 0.9),
        };
      }
      setLineProcChecks(next);
    }).catch(() => { setLineProcs([]); });
  }, [lineModal, editLineCode]);

  const handleSaveLineWithProcs = async () => {
    onSaveLineModal();
    if (!editLineCode || lineProcs.length === 0) return;
    setProcBusy(true);
    try {
      await apiPut(`/master-data/lines/${encodeURIComponent(editLineCode)}/processes`, {
        parallel_stations: parallelDraft,
        processes: lineProcs.map((p) => {
          const st = lineProcChecks[p.process_code];
          return {
            process_code: p.process_code,
            is_enabled: Boolean(st?.enabled),
            priority: st?.priority ?? 2,
            eff_factor: st?.eff_factor ?? 0.9,
          };
        }),
      });
    } catch {
      // base save toast already surfaces any error
    } finally {
      setProcBusy(false);
    }
  };

  return (
    <>
      {lineModal && (
        <div className="cc-drawer-mask" onClick={() => setLineModal(null)}>
          <div className="cc-drawer" onClick={(e) => e.stopPropagation()} data-cc-line-modal="1">
            <div className="cc-drawer-head">
              <h3>{txt(lineModal.line_code) ? `编辑产线 ${txt(lineModal.line_code)}` : '新增产线'}</h3>
              <button type="button" className="btn btn-xs btn-ghost" onClick={() => setLineModal(null)}>关闭</button>
            </div>
            <div className="cc-form-grid">
              <label>产线名称<input className="text-input" value={txt(lineModal.line_name)} onChange={(e) => setLineModal((m) => (m ? { ...m, line_name: e.target.value } : m))} /></label>
              <label>所属工厂
                <select className="text-input" value={txt(lineModal.factory_code)} onChange={(e) => setLineModal((m) => (m ? { ...m, factory_code: e.target.value } : m))}>
                  {factories.map((f) => <option key={txt(f.factory_code)} value={txt(f.factory_code)}>{txt(f.factory_code)} · {txt(f.factory_name)}</option>)}
                </select>
              </label>
              <label>品类<input className="text-input" value={txt(lineModal.category)} onChange={(e) => setLineModal((m) => (m ? { ...m, category: e.target.value } : m))} /></label>
              <label>班次说明<input className="text-input" value={txt(lineModal.shift_text)} onChange={(e) => setLineModal((m) => (m ? { ...m, shift_text: e.target.value } : m))} /></label>
              <label>每周工作日<input className="text-input tnum" type="number" min={1} max={7} value={txt(lineModal.workdays_per_wk)} onChange={(e) => setLineModal((m) => (m ? { ...m, workdays_per_wk: e.target.value } : m))} /></label>
              <label>每日工时(h)<input className="text-input tnum" type="number" step="0.5" value={txt(lineModal.hours_per_day)} onChange={(e) => setLineModal((m) => (m ? { ...m, hours_per_day: e.target.value } : m))} /></label>
              <label>标准节拍({rateUom})<input className="text-input tnum" type="number" step="0.1" value={txt(lineModal.net_rate)} onChange={(e) => setLineModal((m) => (m ? { ...m, net_rate: e.target.value } : m))} /></label>
              <label>换线时长(min)<input className="text-input tnum" type="number" value={txt(lineModal.changeover_min)} onChange={(e) => setLineModal((m) => (m ? { ...m, changeover_min: e.target.value } : m))} /></label>
              <label>状态
                <select className="text-input" value={txt(lineModal.status, '启用')} onChange={(e) => setLineModal((m) => (m ? { ...m, status: e.target.value } : m))}>
                  <option value="启用">启用</option><option value="停用">停用</option>
                </select>
              </label>
              <label>备注<input className="text-input" value={txt(lineModal.notes)} onChange={(e) => setLineModal((m) => (m ? { ...m, notes: e.target.value } : m))} /></label>
              <label>并行机台数<input className="text-input tnum" type="number" min={1} max={8} value={parallelDraft} onChange={(e) => setParallelDraft(Math.max(1, Number(e.target.value) || 1))} /></label>
            </div>
            {editLineCode && lineProcs.length > 0 && (
              <div style={{ marginTop: 12, padding: '10px 12px', borderRadius: 8, background: '#f8fafc', border: '1px solid #e2e8f0' }} data-cc-line-procs="1">
                <strong style={{ display: 'block', fontSize: 12.5, marginBottom: 6 }}>本产线支持的工艺工序（勾选即可参与该工序排产）</strong>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                  {lineProcs.map((p) => {
                    const st = lineProcChecks[p.process_code] || { enabled: false, priority: 2, eff_factor: 0.9 };
                    return (
                      <div key={p.process_code} style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12 }}>
                        <input
                          type="checkbox"
                          checked={st.enabled}
                          onChange={(e) => setLineProcChecks((prev) => ({ ...prev, [p.process_code]: { ...st, enabled: e.target.checked } }))}
                        />
                        <span style={{ flex: 1 }}><strong>{p.process_name}</strong> <small style={{ color: '#64748b' }}>({p.process_code})</small></span>
                        {st.enabled && (
                          <>
                            <select className="text-input" style={{ width: 78, padding: '2px 4px', fontSize: 11 }} value={st.priority} onChange={(e) => setLineProcChecks((prev) => ({ ...prev, [p.process_code]: { ...st, priority: Number(e.target.value) || 2 } }))}>
                              <option value={1}>主选线</option>
                              <option value={2}>备选线</option>
                            </select>
                            <input className="text-input tnum" type="number" step="0.05" min="0.2" max="1.5" style={{ width: 58, padding: '2px 4px', fontSize: 11 }} title="效率系数" value={st.eff_factor} onChange={(e) => setLineProcChecks((prev) => ({ ...prev, [p.process_code]: { ...st, eff_factor: Number(e.target.value) || 0.9 } }))} />
                          </>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>
            )}
            <div className="cc-actions">
              <button type="button" className="btn btn-sm btn-primary" disabled={busy === 'line' || procBusy} onClick={() => void handleSaveLineWithProcs()} data-cc-save-line="1">
                {busy === 'line' || procBusy ? '保存中…' : '保存产线与工艺'}
              </button>
            </div>
          </div>
        </div>
      )}

      {shiftModal && (
        <div className="cc-drawer-mask" onClick={() => setShiftModal(null)}>
          <div className="cc-drawer" onClick={(e) => e.stopPropagation()}>
            <div className="cc-drawer-head">
              <h3>{txt(shiftModal.id) ? '编辑班次/日历' : '新增班次/日历'}</h3>
              <button type="button" className="btn btn-xs btn-ghost" onClick={() => setShiftModal(null)}>关闭</button>
            </div>
            <div className="cc-form-grid">
              <label>类型
                <select className="text-input" value={txt(shiftModal.item_type, '班次')} onChange={(e) => setShiftModal((m) => (m ? { ...m, item_type: e.target.value } : m))}>
                  <option value="班次">班次</option><option value="日历例外">日历例外</option>
                </select>
              </label>
              <label>名称<input className="text-input" value={txt(shiftModal.name)} onChange={(e) => setShiftModal((m) => (m ? { ...m, name: e.target.value } : m))} /></label>
              <label>时间/时长<input className="text-input" value={txt(shiftModal.time_span)} onChange={(e) => setShiftModal((m) => (m ? { ...m, time_span: e.target.value } : m))} /></label>
              <label>适用范围<input className="text-input" value={txt(shiftModal.scope)} onChange={(e) => setShiftModal((m) => (m ? { ...m, scope: e.target.value } : m))} /></label>
              <label>是否可加班
                <select className="text-input" value={txt(shiftModal.overtime_ok, '否')} onChange={(e) => setShiftModal((m) => (m ? { ...m, overtime_ok: e.target.value } : m))}>
                  <option value="是">是</option><option value="否">否</option>
                </select>
              </label>
              <label>状态<input className="text-input" value={txt(shiftModal.status)} onChange={(e) => setShiftModal((m) => (m ? { ...m, status: e.target.value } : m))} /></label>
              <label>备注<input className="text-input" value={txt(shiftModal.notes)} onChange={(e) => setShiftModal((m) => (m ? { ...m, notes: e.target.value } : m))} /></label>
            </div>
            <div className="cc-actions"><button type="button" className="btn btn-sm btn-primary" disabled={busy === 'shift'} onClick={onSaveShiftModal}>保存</button></div>
          </div>
        </div>
      )}

      {downModal && (
        <div className="cc-drawer-mask" onClick={() => setDownModal(null)}>
          <div className="cc-drawer" onClick={(e) => e.stopPropagation()} data-cc-downtime-modal="1">
            <div className="cc-drawer-head">
              <h3>{txt(downModal.id) ? `编辑停机 #${txt(downModal.id)}` : '新增停机维护'}</h3>
              <button type="button" className="btn btn-xs btn-ghost" onClick={() => setDownModal(null)}>关闭</button>
            </div>
            <div className="cc-form-grid">
              <label>产线
                <select className="text-input" value={txt(downModal.line_code)} onChange={(e) => setDownModal((m) => (m ? { ...m, line_code: e.target.value } : m))}>
                  <option value="ALL">全部产线</option>
                  {sortedLines.map((l) => (
                    <option key={txt(l.line_code)} value={txt(l.line_code)}>
                      {txt(l.line_name).startsWith(txt(l.line_code)) ? txt(l.line_name) : `${txt(l.line_code)} ${txt(l.line_name)}`}
                    </option>
                  ))}
                </select>
              </label>
              <label>停机类型<input className="text-input" value={txt(downModal.down_type)} onChange={(e) => setDownModal((m) => (m ? { ...m, down_type: e.target.value } : m))} /></label>
              <label>开始日期<input className="text-input" type="date" value={txt(downModal.start_date)} onChange={(e) => setDownModal((m) => (m ? { ...m, start_date: e.target.value } : m))} /></label>
              <label>结束日期<input className="text-input" type="date" value={txt(downModal.end_date)} onChange={(e) => setDownModal((m) => (m ? { ...m, end_date: e.target.value } : m))} /></label>
              <label>影响工时(h)<input className="text-input tnum" type="number" step="0.5" value={txt(downModal.impact_h)} onChange={(e) => setDownModal((m) => (m ? { ...m, impact_h: e.target.value } : m))} /></label>
              <label>事件类别
                <select className="text-input" value={txt(downModal.event_category, 'PM')} onChange={(e) => setDownModal((m) => (m ? { ...m, event_category: e.target.value } : m))}>
                  <option value="PM">PM 计划检修</option><option value="BD">BD 突发故障</option><option value="PdM">PdM 预测预警</option>
                </select>
              </label>
              <label>原因<input className="text-input" value={txt(downModal.reason)} onChange={(e) => setDownModal((m) => (m ? { ...m, reason: e.target.value } : m))} /></label>
              <label>审批人<input className="text-input" value={txt(downModal.approver)} onChange={(e) => setDownModal((m) => (m ? { ...m, approver: e.target.value } : m))} /></label>
            </div>
            <div className="cc-actions">
              <button type="button" className="btn btn-sm btn-primary" disabled={busy === 'downtime'} onClick={onSaveDowntimeModal} data-cc-save-downtime="1">
                {busy === 'downtime' ? '保存中…' : '保存停机'}
              </button>
            </div>
          </div>
        </div>
      )}

      {quarantineFix && (
        <div className="cc-drawer-mask" onClick={() => setQuarantineFix(null)}>
          <div className="cc-drawer" onClick={(e) => e.stopPropagation()} data-cc-qfix-modal="1">
            <div className="cc-drawer-head">
              <h3>修正异常行 {txt(quarantineFix.item.item_id)}</h3>
              <button type="button" className="btn btn-xs btn-ghost" onClick={() => setQuarantineFix(null)}>关闭</button>
            </div>
            <p className="cc-drawer-desc">异常原因：{txt(quarantineFix.item.issue)}。修正后提交会重新校验并真实写入销量主表。</p>
            <div className="cc-form-grid">
              <label>SKU 编码<input className="text-input" value={quarantineFix.fields.sku_id} onChange={(e) => setQuarantineFix((m) => (m ? { ...m, fields: { ...m.fields, sku_id: e.target.value } } : m))} /></label>
              <label>周起始/日期<input className="text-input" value={quarantineFix.fields.week_start} onChange={(e) => setQuarantineFix((m) => (m ? { ...m, fields: { ...m.fields, week_start: e.target.value } } : m))} /></label>
              <label>销量<input className="text-input" value={quarantineFix.fields.actual_qty} onChange={(e) => setQuarantineFix((m) => (m ? { ...m, fields: { ...m.fields, actual_qty: e.target.value } } : m))} /></label>
              <label>单位<input className="text-input" value={quarantineFix.fields.unit} onChange={(e) => setQuarantineFix((m) => (m ? { ...m, fields: { ...m.fields, unit: e.target.value } } : m))} /></label>
              <label>渠道<input className="text-input" value={quarantineFix.fields.channel} onChange={(e) => setQuarantineFix((m) => (m ? { ...m, fields: { ...m.fields, channel: e.target.value } } : m))} /></label>
              <label>仓库编码<input className="text-input" value={quarantineFix.fields.warehouse_code} onChange={(e) => setQuarantineFix((m) => (m ? { ...m, fields: { ...m.fields, warehouse_code: e.target.value } } : m))} /></label>
            </div>
            <div className="cc-actions">
              <button type="button" className="btn btn-sm btn-primary" disabled={busy === 'qfix'} onClick={onSubmitQuarantineFix} data-cc-submit-qfix="1">
                {busy === 'qfix' ? '校验并写入中…' : '校验通过并写回主表'}
              </button>
              <button type="button" className="btn btn-sm btn-ghost" onClick={() => setQuarantineFix(null)}>取消</button>
            </div>
          </div>
        </div>
      )}

      {traceDetail && (
        <div className="cc-drawer-mask" onClick={() => setTraceDetail(null)}>
          <div className="cc-drawer cc-drawer-wide" onClick={(e) => e.stopPropagation()} data-cc-trace-detail="1">
            <div className="cc-drawer-head">
              <div>
                <h3>执行证据链 · {traceDetail.trace_id}</h3>
                <div className="cc-muted">
                  {traceDetail.module_label} · {traceDetail.started_at} · 状态 {traceDetail.status === 'error' ? '失败' : '成功'} · 总耗时 {traceDetail.total_ms}ms · Token {traceDetail.tokens.in}↑/{traceDetail.tokens.out}↓（共 {traceDetail.tokens.total ?? (traceDetail.tokens.in + traceDetail.tokens.out)}） · 估算成本 ¥{Number(traceDetail.estimated_cost_yuan ?? 0).toFixed(4)} · 模型 {traceDetail.model || traceDetail.mode || '—'}
                </div>
              </div>
              <button type="button" className="btn btn-xs btn-ghost" onClick={() => setTraceDetail(null)}>关闭</button>
            </div>
            <div className="cc-evidence-block">
              <h4>1. 输入上下文</h4>
              <div className="cc-evidence-q">{traceDetail.question || '（无用户提问，为系统任务触发）'}</div>
              {Boolean(traceDetail.context) && Object.keys(traceDetail.context as Dict).length > 0 && <pre className="cc-pre">{pretty(traceDetail.context, 1600)}</pre>}
            </div>
            <div className="cc-evidence-block">
              <h4>2. 执行步骤（{traceDetail.steps.length} 步）</h4>
              {traceDetail.steps.map((st) => (
                <div key={st.step_index} className={`cc-step ${st.status === 'error' ? 'err' : ''}`}>
                  <div className="cc-step-head">
                    <strong>#{st.step_index} [{st.span_kind}] {st.name}</strong>
                    <span className={`pill ${st.status === 'error' ? 'pill-risk' : 'pill-ok'}`}>{st.status === 'error' ? '失败' : '成功'}</span>
                    <span className="cc-muted tnum">
                      {st.elapsed_ms}ms ({st.duration_pct ?? (traceDetail.total_ms > 0 ? Math.round((st.elapsed_ms / traceDetail.total_ms) * 1000) / 10 : 0)}%) · {st.started_at}
                    </span>
                  </div>
                  <div style={{ height: 4, background: 'rgba(148,163,184,0.2)', borderRadius: 4, margin: '4px 0 8px', overflow: 'hidden' }}>
                    <div
                      style={{
                        height: '100%',
                        width: `${Math.min(100, Math.max(2, Number(st.duration_pct ?? (traceDetail.total_ms > 0 ? (st.elapsed_ms / traceDetail.total_ms) * 100 : 0))))}%`,
                        background: st.status === 'error' ? '#ef4444' : '#3b82f6',
                        borderRadius: 4,
                      }}
                    />
                  </div>
                  <div className="cc-step-grid">
                    <div><label>入参 / 输入</label><pre className="cc-pre">{pretty(st.input, 2600)}</pre></div>
                    <div><label>输出 / 召回数据</label><pre className="cc-pre">{pretty(st.output || st.data_recalled, 4200)}</pre></div>
                  </div>
                  {(st.citations.length > 0 || st.rules.length > 0) && (
                    <div className="cc-step-cites">
                      {st.citations.map((c, i) => <span key={i} className="pill pill-neutral">引用 {txt(c.label || c.route || c)}</span>)}
                      {st.rules.map((r, i) => <span key={`r${i}`} className="pill pill-brand">{txt(r.rule_id || r.label)}：{txt(r.detail || r.label)}</span>)}
                    </div>
                  )}
                  {st.error && <div className="cc-error-box"><strong>错误：</strong>{st.error}{st.error_stack && <pre className="cc-pre">{st.error_stack}</pre>}</div>}
                </div>
              ))}
            </div>
            <div className="cc-evidence-block">
              <h4>3. 最终输出 / 决策依据</h4>
              <pre className="cc-pre cc-final-answer" data-cc-final-answer="1">{(traceDetail.final_answer || '（该任务无自然语言输出，详见上方步骤输出）').replace(/^#{1,6}\s*/gm, '').replace(/\*\*/g, '')}</pre>
              {traceDetail.citations.length > 0 && (
                <div className="cc-step-cites">
                  {traceDetail.citations.map((c, i) => <span key={i} className="pill pill-neutral">{txt(c.label || c.route)}</span>)}
                </div>
              )}
              {traceDetail.error && <div className="cc-error-box"><strong>异常摘要：</strong>{traceDetail.error}{traceDetail.error_stack && <pre className="cc-pre">{traceDetail.error_stack}</pre>}</div>}
            </div>
            <div className="cc-evidence-block" data-cc-trace-feedback="1">
              <h4>4. 业务员反馈标注（持续优化 AI 决策质量）</h4>
              <div className="cc-inline-form" style={{ alignItems: 'center' }}>
                <button
                  type="button"
                  className={`btn btn-sm ${fbRating === 'up' ? 'btn-primary' : 'btn-soft'}`}
                  disabled={fbSaving}
                  onClick={() => onSaveTraceFeedback('up')}
                  data-cc-fb-up="1"
                >
                  👍 有帮助
                </button>
                <button
                  type="button"
                  className={`btn btn-sm ${fbRating === 'down' ? 'btn-danger' : 'btn-soft'}`}
                  disabled={fbSaving}
                  onClick={() => onSaveTraceFeedback('down')}
                  data-cc-fb-down="1"
                >
                  👎 有偏差
                </button>
                <input
                  className="text-input"
                  style={{ flex: 1, minWidth: 220 }}
                  placeholder="补充反馈备注（如：缺料替代推荐准确 / 换线耗时估算偏低）"
                  value={fbComment}
                  onChange={(e) => setFbComment(e.target.value)}
                  data-cc-fb-comment="1"
                />
                {traceDetail.feedback?.updated_at && (
                  <span className="cc-muted">已标注 · {traceDetail.feedback.updated_at}</span>
                )}
              </div>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
