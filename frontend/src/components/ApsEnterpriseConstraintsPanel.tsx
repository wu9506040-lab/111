import { useCallback, useEffect, useState } from 'react';
import { apiGet, apiPost } from '../api/client';

interface Props {
  open: boolean;
  onClose: () => void;
  factory: string;
  onMutated?: () => void;
}

type TabKey = 'mttr' | 'wip' | 'stability' | 'secondary' | 'bom' | 'buffers';

export default function ApsEnterpriseConstraintsPanel({ open, onClose, factory, onMutated }: Props) {
  const [tab, setTab] = useState<TabKey>('mttr');
  const [loading, setLoading] = useState(false);
  const [busyKey, setBusyKey] = useState<string | null>(null);
  const [msg, setMsg] = useState<string>('');
  const [data, setData] = useState<any>(null);
  const [wipInputs, setWipInputs] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const resp = await apiGet<any>(`/aps/enterprise-constraints?factory=${encodeURIComponent(factory || 'all')}`);
      setData(resp);
    } catch (e: any) {
      setMsg(`加载失败：${e?.message || '未知错误'}`);
    } finally {
      setLoading(false);
    }
  }, [factory]);

  useEffect(() => {
    if (open) {
      setMsg('');
      void load();
    }
  }, [open, load]);

  if (!open) return null;

  const snap = data?.snapshot || {};
  const downtimes: any[] = data?.downtimes || [];
  const workOrders: any[] = data?.work_orders || [];
  const mttrProfiles: Record<string, any> = data?.mttr_profiles || {};
  const secRes = snap.secondary_resources || {};
  const bomPrec = snap.bom_stage_precedence || {};
  const buffers = snap.storage_buffers || {};
  const stabLock = snap.stability_lock || {};

  const handleStageAdvance = async (dtId: number, stage: string, extra: Record<string, any> = {}) => {
    setBusyKey(`dt-${dtId}-${stage}`);
    setMsg('');
    try {
      const res = await apiPost<any>(`/aps/downtimes/${dtId}/stage`, { stage, ...extra });
      setMsg(`停机 #${dtId} 已推进至 ${res.confirm_stage}${res.mttr_feedback_recorded ? '（已自动反哺单机 MTTR 档案）' : ''}`);
      await load();
      onMutated?.();
    } catch (e: any) {
      setMsg(`推进失败：${e?.message || '未知错误'}`);
    } finally {
      setBusyKey(null);
    }
  };

  const handleUpdateWip = async (moId: string, planQty: number) => {
    const raw = wipInputs[moId];
    const val = Number(raw);
    if (!Number.isFinite(val) || val < 0 || val > planQty) {
      setMsg(`请输入 0 ~ ${planQty} 之间的已完工箱数`);
      return;
    }
    setBusyKey(`wip-${moId}`);
    setMsg('');
    try {
      await apiPost<any>(`/aps/work-orders/${encodeURIComponent(moId)}/wip-progress`, {
        completed_qty: val,
        wip_status: val >= planQty ? 'COMPLETED' : val > 0 ? 'IN_PROGRESS' : 'PLANNED',
      });
      setMsg(`工单 ${moId} WIP 报工已更新为 ${val} 箱`);
      await load();
      onMutated?.();
    } catch (e: any) {
      setMsg(`报工失败：${e?.message || '未知错误'}`);
    } finally {
      setBusyKey(null);
    }
  };

  const handleSplitWip = async (moId: string) => {
    setBusyKey(`split-${moId}`);
    setMsg('');
    try {
      const res = await apiPost<any>(`/aps/work-orders/${encodeURIComponent(moId)}/split-wip`, {});
      setMsg(res.summary || `工单 ${moId} 拆单续做完成`);
      await load();
      onMutated?.();
    } catch (e: any) {
      setMsg(`拆单失败：${e?.message || '未知错误'}`);
    } finally {
      setBusyKey(null);
    }
  };

  const handleAcquireLock = async () => {
    setBusyKey('lock');
    setMsg('');
    try {
      const res = await apiPost<any>('/aps/stability-lock', {
        factory: factory || 'all',
        hours: 4.0,
        reason: '计划员手动启动 4 小时防抖冷却锁',
      });
      setMsg(`防抖冷却锁已生效，锁定至 ${res.locked_until}`);
      await load();
      onMutated?.();
    } catch (e: any) {
      setMsg(`加锁失败：${e?.message || '未知错误'}`);
    } finally {
      setBusyKey(null);
    }
  };

  const stageLabel = (s: string) => {
    switch (s) {
      case 'T0_REPORTED': return 'T0 刚报障';
      case 'T1_TRIAGED': return 'T1 维修初诊';
      case 'T2_PARTS_WAIT': return 'T2 待备件调拨';
      case 'T3_RESOLVED': return 'T3 完工反哺';
      default: return s || 'T0 刚报障';
    }
  };

  const tabs: Array<{ key: TabKey; label: string; badge?: string | number }> = [
    { key: 'mttr', label: 'T0-T3 故障与 MTTR', badge: downtimes.length },
    { key: 'wip', label: 'WIP 报工与拆单', badge: workOrders.filter((w) => Number(w.completed_qty || 0) > 0).length },
    { key: 'stability', label: '重排防抖锁 (4h)', badge: stabLock.active ? '锁定中' : '空闲' },
    { key: 'secondary', label: '模具/技能工池', badge: secRes.conflict_count ?? 0 },
    { key: 'bom', label: '多级 BOM 先序', badge: bomPrec.violation_count ?? 0 },
    { key: 'buffers', label: '冷库/暂存上限', badge: buffers.overflow_buffer_count ?? 0 },
  ];

  return (
    <div
      data-testid="v13-constraints-modal"
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 1200,
        background: 'rgba(15, 23, 42, 0.45)',
        display: 'flex',
        justifyContent: 'flex-end',
      }}
      onClick={onClose}
    >
      <div
        style={{
          width: 'min(1040px, 94vw)',
          height: '100vh',
          background: '#ffffff',
          boxShadow: '-12px 0 36px rgba(15, 23, 42, 0.18)',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div style={{ padding: '16px 20px', borderBottom: '1px solid #e2e8f0', display: 'flex', justifyContent: 'space-between', alignItems: 'center', background: '#f8fafc' }}>
          <div>
            <div style={{ fontSize: 16, fontWeight: 700, color: '#0f172a' }}>
              🛡️ 工业级硬约束与执行闭环控制台 (v13.0)
            </div>
            <div style={{ fontSize: 12, color: '#64748b', marginTop: 2 }}>
              对齐 Opcenter / PP-DS / Ortems / Asprova：历史 MTTR 分位、WIP 拆单续做、Match-Up 防抖锁、模具/技能工、BOM 先序间隔与冷库容积上限
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => void load()} disabled={loading}>
              {loading ? '刷新中…' : '🔄 刷新'}
            </button>
            <button type="button" className="btn btn-sm" onClick={onClose}>关闭</button>
          </div>
        </div>

        <div style={{ padding: '10px 20px', borderBottom: '1px solid #e2e8f0', display: 'flex', gap: 6, flexWrap: 'wrap', background: '#fff' }}>
          {tabs.map((t) => (
            <button
              key={t.key}
              type="button"
              data-v13-tab={t.key}
              className={`btn btn-sm ${tab === t.key ? 'btn-primary' : 'btn-ghost'}`}
              onClick={() => setTab(t.key)}
            >
              {t.label}
              {t.badge !== undefined && (
                <span style={{ marginLeft: 6, fontSize: 11, opacity: 0.85 }}>({t.badge})</span>
              )}
            </button>
          ))}
        </div>

        {msg && (
          <div style={{ margin: '10px 20px 0', padding: '8px 12px', borderRadius: 8, background: '#ecfdf5', border: '1px solid #a7f3d0', color: '#065f46', fontSize: 12 }}>
            {msg}
          </div>
        )}

        <div style={{ flex: 1, overflowY: 'auto', padding: '16px 20px' }}>
          {loading && !data ? (
            <div style={{ padding: 40, textAlign: 'center', color: '#64748b' }}>正在加载企业级 APS 硬约束实时快照…</div>
          ) : tab === 'mttr' ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <div>
                <div style={{ fontSize: 13, fontWeight: 700, color: '#0f172a', marginBottom: 8 }}>
                  1. 产线单机历史 MTTR / MWT 档案与备件库存联动（数据驱动三档推演）
                </div>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
                  <thead>
                    <tr style={{ background: '#f8fafc', borderBottom: '1px solid #e2e8f0', textAlign: 'left' }}>
                      <th style={{ padding: '6px 8px' }}>产线</th>
                      <th style={{ padding: '6px 8px' }}>历史样本</th>
                      <th style={{ padding: '6px 8px' }}>P50 中位</th>
                      <th style={{ padding: '6px 8px' }}>P80 保守</th>
                      <th style={{ padding: '6px 8px' }}>平均等待 MWT</th>
                      <th style={{ padding: '6px 8px' }}>关键备件状态</th>
                      <th style={{ padding: '6px 8px' }}>推荐默认时长</th>
                    </tr>
                  </thead>
                  <tbody>
                    {Object.entries(mttrProfiles).map(([lc, p]) => (
                      <tr key={lc} style={{ borderBottom: '1px solid #f1f5f9' }}>
                        <td style={{ padding: '6px 8px', fontWeight: 700 }}>{lc}</td>
                        <td style={{ padding: '6px 8px' }}>{p.sample_count} 次</td>
                        <td style={{ padding: '6px 8px' }}>{p.p50_hours}h</td>
                        <td style={{ padding: '6px 8px' }}>{p.p80_hours}h</td>
                        <td style={{ padding: '6px 8px' }}>{p.avg_mwt_hours}h</td>
                        <td style={{ padding: '6px 8px' }}>
                          {p.spare_in_stock ? (
                            <span style={{ color: '#059669', fontWeight: 600 }}>现货充足</span>
                          ) : (
                            <span style={{ color: '#dc2626', fontWeight: 600 }}>
                              缺件：{(p.out_of_stock_parts || []).map((x: any) => `${x.part_name}(+${x.lead_time_hours}h)`).join('、')}
                            </span>
                          )}
                        </td>
                        <td style={{ padding: '6px 8px', fontWeight: 700, color: '#1d4ed8' }}>{p.recommended_default_hours}h</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>

              <div>
                <div style={{ fontSize: 13, fontWeight: 700, color: '#0f172a', marginBottom: 8 }}>
                  2. T0 → T1 → T2 → T3 故障时间渐进确认工作流（T3 完工自动反哺 MTTR 档案）
                </div>
                {downtimes.length === 0 ? (
                  <div style={{ padding: 16, background: '#f8fafc', borderRadius: 8, fontSize: 12, color: '#64748b' }}>当前无停机事件记录。</div>
                ) : (
                  <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
                    <thead>
                      <tr style={{ background: '#f8fafc', borderBottom: '1px solid #e2e8f0', textAlign: 'left' }}>
                        <th style={{ padding: '6px 8px' }}>ID / 产线</th>
                        <th style={{ padding: '6px 8px' }}>日期与类型</th>
                        <th style={{ padding: '6px 8px' }}>当前阶段</th>
                        <th style={{ padding: '6px 8px' }}>影响时长</th>
                        <th style={{ padding: '6px 8px' }}>原因</th>
                        <th style={{ padding: '6px 8px' }}>阶段推进</th>
                      </tr>
                    </thead>
                    <tbody>
                      {downtimes.map((d) => (
                        <tr key={d.id} style={{ borderBottom: '1px solid #f1f5f9' }}>
                          <td style={{ padding: '6px 8px', fontWeight: 600 }}>#{d.id} · {d.line_code}</td>
                          <td style={{ padding: '6px 8px' }}>{d.start_date} · {d.down_type}</td>
                          <td style={{ padding: '6px 8px' }}>
                            <span style={{ padding: '2px 6px', borderRadius: 4, background: d.confirm_stage === 'T3_RESOLVED' ? '#dcfce7' : '#fef3c7', color: d.confirm_stage === 'T3_RESOLVED' ? '#166534' : '#92400e', fontWeight: 600 }}>
                              {stageLabel(d.confirm_stage)}
                            </span>
                          </td>
                          <td style={{ padding: '6px 8px', fontWeight: 600 }}>{d.impact_h}h</td>
                          <td style={{ padding: '6px 8px', color: '#475569' }}>{d.reason}</td>
                          <td style={{ padding: '6px 8px' }}>
                            <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                              {d.confirm_stage !== 'T1_TRIAGED' && d.confirm_stage !== 'T3_RESOLVED' && (
                                <button
                                  type="button"
                                  className="btn btn-xs btn-ghost"
                                  disabled={busyKey === `dt-${d.id}-T1_TRIAGED`}
                                  onClick={() => void handleStageAdvance(d.id, 'T1_TRIAGED', { confirmed_hours: Math.max(2, Number(d.impact_h || 4)) })}
                                >
                                  T1 签到初诊
                                </button>
                              )}
                              {d.confirm_stage !== 'T2_PARTS_WAIT' && d.confirm_stage !== 'T3_RESOLVED' && (
                                <button
                                  type="button"
                                  className="btn btn-xs btn-ghost"
                                  disabled={busyKey === `dt-${d.id}-T2_PARTS_WAIT`}
                                  onClick={() => void handleStageAdvance(d.id, 'T2_PARTS_WAIT', { spare_in_stock: false })}
                                >
                                  T2 待备件
                                </button>
                              )}
                              {d.confirm_stage !== 'T3_RESOLVED' && (
                                <button
                                  type="button"
                                  className="btn btn-xs btn-primary"
                                  disabled={busyKey === `dt-${d.id}-T3_RESOLVED`}
                                  onClick={() => void handleStageAdvance(d.id, 'T3_RESOLVED', { actual_hours: Number(d.impact_h || 4) })}
                                >
                                  T3 完工反哺
                                </button>
                              )}
                            </div>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
              </div>
            </div>
          ) : tab === 'wip' ? (
            <div>
              <div style={{ fontSize: 13, fontWeight: 700, color: '#0f172a', marginBottom: 8 }}>
                WIP 在制报工进度与故障自动拆单续做（仅重排未完工剩余量，已完工自动拆分 `-DONE` 结案）
              </div>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
                <thead>
                  <tr style={{ background: '#f8fafc', borderBottom: '1px solid #e2e8f0', textAlign: 'left' }}>
                    <th style={{ padding: '6px 8px' }}>工单号</th>
                    <th style={{ padding: '6px 8px' }}>产线 / SKU</th>
                    <th style={{ padding: '6px 8px' }}>计划 / 已完 (箱)</th>
                    <th style={{ padding: '6px 8px' }}>WIP 状态</th>
                    <th style={{ padding: '6px 8px' }}>更新报工</th>
                    <th style={{ padding: '6px 8px' }}>拆单续做</th>
                  </tr>
                </thead>
                <tbody>
                  {workOrders.slice(0, 18).map((w) => {
                    const planQty = Number(w.plan_qty || 0);
                    const compQty = Number(w.completed_qty || 0);
                    const pct = planQty > 0 ? Math.min(100, Math.round((compQty / planQty) * 100)) : 0;
                    const canSplit = compQty > 0 && compQty < planQty && !String(w.mo_id).endsWith('-DONE');
                    return (
                      <tr key={w.mo_id} style={{ borderBottom: '1px solid #f1f5f9' }}>
                        <td style={{ padding: '6px 8px', fontWeight: 600 }}>{w.mo_id}</td>
                        <td style={{ padding: '6px 8px' }}>{w.line_code} · {w.sku_name}</td>
                        <td style={{ padding: '6px 8px' }}>
                          <div>{compQty} / {planQty} ({pct}%)</div>
                          <div style={{ height: 5, background: '#e2e8f0', borderRadius: 3, marginTop: 3, overflow: 'hidden' }}>
                            <div style={{ width: `${pct}%`, height: '100%', background: pct >= 100 ? '#10b981' : '#3b82f6' }} />
                          </div>
                        </td>
                        <td style={{ padding: '6px 8px' }}>{w.wip_status || 'PLANNED'}</td>
                        <td style={{ padding: '6px 8px' }}>
                          <div style={{ display: 'flex', gap: 4, alignItems: 'center' }}>
                            <input
                              type="number"
                              min={0}
                              max={planQty}
                              placeholder={String(compQty)}
                              value={wipInputs[w.mo_id] ?? ''}
                              onChange={(e) => setWipInputs((prev) => ({ ...prev, [w.mo_id]: e.target.value }))}
                              style={{ width: 72, padding: '2px 6px', fontSize: 12, border: '1px solid #cbd5e1', borderRadius: 4 }}
                            />
                            <button
                              type="button"
                              className="btn btn-xs btn-ghost"
                              disabled={busyKey === `wip-${w.mo_id}`}
                              onClick={() => void handleUpdateWip(w.mo_id, planQty)}
                            >
                              报工
                            </button>
                          </div>
                        </td>
                        <td style={{ padding: '6px 8px' }}>
                          {canSplit ? (
                            <button
                              type="button"
                              className="btn btn-xs btn-primary"
                              disabled={busyKey === `split-${w.mo_id}`}
                              onClick={() => void handleSplitWip(w.mo_id)}
                            >
                              ✂️ 拆单续做
                            </button>
                          ) : (
                            <span style={{ color: '#94a3b8' }}>—</span>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          ) : tab === 'stability' ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
              <div style={{ padding: 14, borderRadius: 10, background: stabLock.active ? '#fffbeb' : '#f8fafc', border: `1px solid ${stabLock.active ? '#fde68a' : '#e2e8f0'}` }}>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <div>
                    <div style={{ fontSize: 14, fontWeight: 700, color: '#0f172a' }}>
                      {stabLock.active ? '🔒 4 小时防抖冷却锁生效中' : '🔓 当前未启用防抖冷却锁'}
                    </div>
                    <div style={{ fontSize: 12, color: '#475569', marginTop: 4 }}>
                      参考 SAP PP/DS Match-Up 重排策略：发布重排后建议锁定 {stabLock.recommended_cooldown_hours || 4} 小时，防止高频局部扰动引发全厂排程震荡（Schedule Nervousness）。
                    </div>
                  </div>
                  <button
                    type="button"
                    className="btn btn-sm btn-primary"
                    disabled={busyKey === 'lock'}
                    onClick={() => void handleAcquireLock()}
                  >
                    🔒 启动 4 小时防抖锁
                  </button>
                </div>
              </div>
              {(stabLock.active_locks || []).length > 0 && (
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
                  <thead>
                    <tr style={{ background: '#f8fafc', borderBottom: '1px solid #e2e8f0', textAlign: 'left' }}>
                      <th style={{ padding: '6px 8px' }}>工厂 / 产线</th>
                      <th style={{ padding: '6px 8px' }}>锁定截止时间</th>
                      <th style={{ padding: '6px 8px' }}>原因</th>
                      <th style={{ padding: '6px 8px' }}>操作人</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(stabLock.active_locks || []).map((lk: any, idx: number) => (
                      <tr key={idx} style={{ borderBottom: '1px solid #f1f5f9' }}>
                        <td style={{ padding: '6px 8px', fontWeight: 600 }}>{lk.factory_code} / {lk.line_code}</td>
                        <td style={{ padding: '6px 8px', color: '#b45309', fontWeight: 600 }}>{lk.locked_until}</td>
                        <td style={{ padding: '6px 8px' }}>{lk.reason}</td>
                        <td style={{ padding: '6px 8px' }}>{lk.actor}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </div>
          ) : tab === 'secondary' ? (
            <div>
              <div style={{ fontSize: 13, fontWeight: 700, color: '#0f172a', marginBottom: 8 }}>
                共享模具与关键技能工池有限能力约束（总资源 {secRes.total_resources || 0} 项 · 并发冲突 {secRes.conflict_count || 0} 处）
              </div>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
                <thead>
                  <tr style={{ background: '#f8fafc', borderBottom: '1px solid #e2e8f0', textAlign: 'left' }}>
                    <th style={{ padding: '6px 8px' }}>资源编码</th>
                    <th style={{ padding: '6px 8px' }}>资源名称</th>
                    <th style={{ padding: '6px 8px' }}>类型</th>
                    <th style={{ padding: '6px 8px' }}>总可用量</th>
                    <th style={{ padding: '6px 8px' }}>峰值并发需求</th>
                    <th style={{ padding: '6px 8px' }}>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {(secRes.resources || []).map((r: any) => (
                    <tr key={r.resource_id} style={{ borderBottom: '1px solid #f1f5f9' }}>
                      <td style={{ padding: '6px 8px', fontWeight: 600 }}>{r.resource_id}</td>
                      <td style={{ padding: '6px 8px' }}>{r.resource_name}</td>
                      <td style={{ padding: '6px 8px' }}>{r.resource_type === 'mold' ? '共享模具' : '技能工池'}</td>
                      <td style={{ padding: '6px 8px' }}>{r.capacity} {r.unit}</td>
                      <td style={{ padding: '6px 8px', fontWeight: 600 }}>{r.peak_demand ?? 0} {r.unit}</td>
                      <td style={{ padding: '6px 8px' }}>
                        {r.is_conflict ? (
                          <span style={{ color: '#dc2626', fontWeight: 700 }}>超限冲突</span>
                        ) : (
                          <span style={{ color: '#059669', fontWeight: 600 }}>满足约束</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : tab === 'bom' ? (
            <div>
              <div style={{ fontSize: 13, fontWeight: 700, color: '#0f172a', marginBottom: 8 }}>
                多级 BOM 半成品 → 成品先序与冷却/熟成工艺间隔硬约束（规则 {bomPrec.rule_count || 0} 条 · 违约 {bomPrec.violation_count || 0} 处）
              </div>
              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12 }}>
                <thead>
                  <tr style={{ background: '#f8fafc', borderBottom: '1px solid #e2e8f0', textAlign: 'left' }}>
                    <th style={{ padding: '6px 8px' }}>上游半成品</th>
                    <th style={{ padding: '6px 8px' }}>下游成品</th>
                    <th style={{ padding: '6px 8px' }}>工艺间隔要求</th>
                    <th style={{ padding: '6px 8px' }}>实排间隔</th>
                    <th style={{ padding: '6px 8px' }}>校验结果</th>
                  </tr>
                </thead>
                <tbody>
                  {(bomPrec.links || []).map((lk: any, idx: number) => (
                    <tr key={idx} style={{ borderBottom: '1px solid #f1f5f9' }}>
                      <td style={{ padding: '6px 8px', fontWeight: 600 }}>{lk.semi_sku_id} ({lk.semi_mo_id || '待排'})</td>
                      <td style={{ padding: '6px 8px', fontWeight: 600 }}>{lk.fg_sku_id} ({lk.fg_mo_id || '待排'})</td>
                      <td style={{ padding: '6px 8px' }}>{lk.min_lag_hours}h ~ {lk.max_lag_hours}h</td>
                      <td style={{ padding: '6px 8px' }}>{lk.actual_lag_hours !== undefined ? `${lk.actual_lag_hours}h` : '—'}</td>
                      <td style={{ padding: '6px 8px' }}>
                        {lk.violated ? (
                          <span style={{ color: '#dc2626', fontWeight: 700 }}>{lk.violation_reason || '违约'}</span>
                        ) : (
                          <span style={{ color: '#059669', fontWeight: 600 }}>合规</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <div>
              <div style={{ fontSize: 13, fontWeight: 700, color: '#0f172a', marginBottom: 8 }}>
                冷库与成品暂存区 14 天滚动容积上限校验（暂存区 {buffers.total_buffers || 0} 个 · 爆仓风险 {buffers.overflow_buffer_count || 0} 个）
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {(buffers.buffers || []).map((b: any) => {
                  const util = Number(b.peak_utilization_pct || 0);
                  return (
                    <div key={b.buffer_id} style={{ padding: 12, borderRadius: 8, border: `1px solid ${b.is_overflow ? '#fca5a5' : '#e2e8f0'}`, background: b.is_overflow ? '#fef2f2' : '#f8fafc' }}>
                      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                        <div style={{ fontWeight: 700, fontSize: 13, color: '#0f172a' }}>
                          {b.buffer_name} <span style={{ fontWeight: 400, color: '#64748b', fontSize: 12 }}>({b.buffer_id} · {(b.categories || []).join('/')})</span>
                        </div>
                        <div style={{ fontSize: 12, fontWeight: 700, color: b.is_overflow ? '#dc2626' : util >= 85 ? '#d97706' : '#059669' }}>
                          峰值 {b.peak_occupied_cases} / {b.max_capacity_cases} 箱 ({util}% · {b.peak_day})
                        </div>
                      </div>
                      <div style={{ height: 8, background: '#e2e8f0', borderRadius: 4, overflow: 'hidden' }}>
                        <div style={{ width: `${Math.min(100, util)}%`, height: '100%', background: b.is_overflow ? '#dc2626' : util >= 85 ? '#f59e0b' : '#10b981' }} />
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
