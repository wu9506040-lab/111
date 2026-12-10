import { useEffect, useState } from 'react';
import { apiGet, apiPost, fmtNum } from '../../api/client';
import { useAppContext } from '../../store/AppContext';
import { InfoTip } from '../InfoTip';
import { ModalShell } from './ModalShell';

interface SandboxLineMeta {
  line_code: string;
  line_name: string;
  category: string;
  load_pct: number;
  scheduled_hours: number;
  available_hours: number;
}

interface SandboxMeta {
  enterprise_name: string;
  industry_tpl: string;
  focus_month: string;
  lines: SandboxLineMeta[];
  categories: string[];
  bottleneck_line_code: string;
  bottleneck_line_name: string;
  baseline_snapshot: {
    focus_month: string;
    focus_demand: number;
    focus_gap: number;
    otd_pct: number;
    load_pct: number;
    overflow_jobs: number;
    shortage_jobs: number;
    urgent_proc_count: number;
  };
  cost_params: {
    overtime_cost_per_hour: number;
    subcontract_cost_per_unit: number;
    extra_shift_hours_per_day: number;
    extra_shift_weekly_cost: number;
  };
}

interface SandboxResult {
  focus_month: string;
  sandbox_isolated: boolean;
  snapshot_id?: string;
  assumptions: {
    demand_growth_pct: number;
    target_category: string;
    extra_shift_lines: string[];
    drop_tail_skus: number;
    dropped_sku_names?: string[];
    outsource_ratio_pct: number;
  };
  comparison: {
    focus_demand_before: number;
    focus_demand_after: number;
    focus_gap_before: number;
    focus_gap_after: number;
    otd_before: number;
    otd_after: number;
    load_before: number;
    load_after: number;
    overflow_before: number;
    overflow_after: number;
    urgent_proc_before: number;
    urgent_proc_after: number;
    extra_cost_total: number;
    cost_breakdown: {
      overtime_delta: number;
      extra_shift_cost: number;
      outsource_cost: number;
    };
  };
  line_comparison: {
    line_code: string;
    line_name: string;
    load_before: number;
    load_after: number;
  }[];
  strategic_advice: string;
}

interface SavedSlot {
  id: string;
  name: string;
  params: {
    demandGrowth: number;
    targetCategory: string;
    outsourceRatio: number;
    dropTail: number;
    shiftLines: string[];
  };
  result: SandboxResult;
}

/**
 * 极简通用型双栏「经营推演分支」：
 * - 零预设剧本按钮、零行业/产线硬编码，100% 动态读取当前企业真实产线、品类与成本口径；
 * - 左侧自由调参，右侧实时展示现状 vs 推演指标及各产线负荷对比；
 * - 支持用户自建最多 3 套方案并排对比，满意后可一键应用回正式主线（自动留快照可撤销）。
 */
const cleanLineLabel = (name: string) => name.replace(/^L\d+\s+/i, '').trim() || name;

export function ExecutiveSandboxModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { factory, pushToast, refreshAll, canAct, currentUser } = useAppContext();
  const canApply = canAct(['管理层', '排程主管', '需求计划员']);

  const [meta, setMeta] = useState<SandboxMeta | null>(null);
  const [metaLoading, setMetaLoading] = useState(false);

  const [targetCategory, setTargetCategory] = useState('all');
  const [demandGrowth, setDemandGrowth] = useState(0);
  const [outsourceRatio, setOutsourceRatio] = useState(0);
  const [dropTail, setDropTail] = useState(0);
  const [shiftLines, setShiftLines] = useState<string[]>([]);

  const [busy, setBusy] = useState(false);
  const [applying, setApplying] = useState(false);
  const [rollingBack, setRollingBack] = useState(false);
  const [result, setResult] = useState<SandboxResult | null>(null);
  const [appliedSnapId, setAppliedSnapId] = useState<string | null>(null);
  const [savedSlots, setSavedSlots] = useState<SavedSlot[]>([]);

  useEffect(() => {
    if (!open) return;
    let alive = true;
    setMetaLoading(true);
    apiGet<SandboxMeta>('/cockpit/sandbox/meta', { factory })
      .then((res) => {
        if (alive) setMeta(res);
      })
      .catch((e) => {
        if (alive) pushToast('err', (e as Error).message);
      })
      .finally(() => {
        if (alive) setMetaLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [open, factory, pushToast]);

  const toggleShiftLine = (code: string) => {
    setShiftLines((prev) => (prev.includes(code) ? prev.filter((x) => x !== code) : [...prev, code]));
  };

  const resetParams = () => {
    setTargetCategory('all');
    setDemandGrowth(0);
    setOutsourceRatio(0);
    setDropTail(0);
    setShiftLines([]);
    setResult(null);
    setAppliedSnapId(null);
  };

  const runSim = async () => {
    setBusy(true);
    setAppliedSnapId(null);
    try {
      const res = await apiPost<SandboxResult>('/cockpit/sandbox/simulate', {
        demand_growth_pct: demandGrowth,
        target_category: targetCategory,
        extra_shift_lines: shiftLines,
        drop_tail_skus: dropTail,
        outsource_ratio_pct: outsourceRatio,
        factory,
      });
      setResult(res);
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const applyToMainline = async () => {
    if (!result) return;
    setApplying(true);
    try {
      const res = await apiPost<SandboxResult>('/cockpit/sandbox/apply', {
        demand_growth_pct: demandGrowth,
        target_category: targetCategory,
        extra_shift_lines: shiftLines,
        drop_tail_skus: dropTail,
        outsource_ratio_pct: outsourceRatio,
        factory,
        actor: currentUser.display_name || currentUser.role || '管理层',
      });
      setResult(res);
      setAppliedSnapId(res.snapshot_id || null);
      pushToast('ok', '推演方案已安全应用到正式主线（已留快照可撤销）');
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setApplying(false);
    }
  };

  const undoApply = async () => {
    if (!appliedSnapId) return;
    setRollingBack(true);
    try {
      await apiPost(`/ops/snapshots/${appliedSnapId}/rollback`, {
        actor: currentUser.display_name || '管理层',
      });
      pushToast('ok', '已撤销推演应用，正式主线已完整恢复');
      setAppliedSnapId(null);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setRollingBack(false);
    }
  };

  const saveCurrentSlot = () => {
    if (!result) return;
    const parts: string[] = [];
    if (demandGrowth !== 0) {
      parts.push(`${targetCategory === 'all' ? '全司' : targetCategory}需求${demandGrowth > 0 ? '+' : ''}${demandGrowth}%`);
    }
    if (shiftLines.length > 0) {
      const names = shiftLines.map((c) => cleanLineLabel(meta?.lines.find((l) => l.line_code === c)?.line_name || c));
      parts.push(`${names.join('/')}夜班`);
    }
    if (outsourceRatio > 0) parts.push(`外协${outsourceRatio}%`);
    if (dropTail > 0) parts.push(`精简${dropTail}款`);
    const label = parts.length > 0 ? parts.join(' · ') : `方案 ${savedSlots.length + 1}`;
    const slot: SavedSlot = {
      id: `${Date.now()}`,
      name: label,
      params: { demandGrowth, targetCategory, outsourceRatio, dropTail, shiftLines: [...shiftLines] },
      result,
    };
    setSavedSlots((prev) => [...prev.slice(-2), slot]);
    pushToast('ok', `已保存到对比槽：「${label}」`);
  };

  const loadSlot = (s: SavedSlot) => {
    setDemandGrowth(s.params.demandGrowth);
    setTargetCategory(s.params.targetCategory);
    setOutsourceRatio(s.params.outsourceRatio);
    setDropTail(s.params.dropTail);
    setShiftLines([...s.params.shiftLines]);
    setResult(s.result);
    setAppliedSnapId(null);
  };

  const base = meta?.baseline_snapshot;
  const cmp = result?.comparison;
  const otdDelta = cmp ? Math.round((cmp.otd_after - cmp.otd_before) * 10) / 10 : 0;
  const gapDelta = cmp ? Math.round(cmp.focus_gap_after - cmp.focus_gap_before) : 0;
  const procDelta = cmp ? cmp.urgent_proc_after - cmp.urgent_proc_before : 0;

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      width={980}
      title={
        (
          <span style={{ display: 'inline-flex', alignItems: 'center' }}>
            经营推演分支
            <InfoTip text="基于当前真实订单、产能与库存的独立试算分支，试算阶段不会改动线上任何计划；满意后可一键应用至正式主线并随时撤销。" />
          </span>
        ) as unknown as string
      }
      subtitle={
        meta
          ? `${meta.enterprise_name} · 聚焦月 ${meta.focus_month} · 自由调整变量，实时查看整厂连锁影响`
          : '正在加载当前工厂实时基线…'
      }
    >
      {metaLoading && !meta ? (
        <div className="empty-state">正在读取当前工厂产线与基线数据…</div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div style={{ display: 'grid', gridTemplateColumns: 'minmax(290px, 38%) minmax(0, 62%)', gap: 16, alignItems: 'start' }}>
            {/* 左栏：自由参数调节 */}
            <div
              style={{
                display: 'flex',
                flexDirection: 'column',
                gap: 14,
                padding: '14px 16px',
                background: '#f8fafc',
                border: '1px solid var(--line-soft)',
                borderRadius: 12,
              }}
            >
              {/* 1. 需求波动 */}
              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                  <span style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)' }}>需求增减假设</span>
                  <span
                    className="tnum"
                    style={{
                      fontSize: 12.5,
                      fontWeight: 700,
                      color: demandGrowth > 0 ? '#2563eb' : demandGrowth < 0 ? '#d97706' : 'var(--muted)',
                    }}
                  >
                    {demandGrowth > 0 ? `+${demandGrowth}%` : `${demandGrowth}%`}
                  </span>
                </div>
                <select
                  className="ctx-select"
                  style={{ width: '100%', marginBottom: 8 }}
                  value={targetCategory}
                  onChange={(e) => setTargetCategory(e.target.value)}
                >
                  <option value="all">作用范围：全公司全部品类</option>
                  {(meta?.categories || []).map((c) => (
                    <option key={c} value={c}>
                      仅调整品类：{c}
                    </option>
                  ))}
                </select>
                <input
                  type="range"
                  min={-40}
                  max={60}
                  step={5}
                  value={demandGrowth}
                  onChange={(e) => setDemandGrowth(Number(e.target.value))}
                  style={{ width: '100%', accentColor: '#2563eb' }}
                />
                <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: 'var(--faint)' }}>
                  <span>-40%</span>
                  <span>不变 (0%)</span>
                  <span>+60%</span>
                </div>
              </div>

              {/* 2. 产线增开夜班（100% 动态真实产线） */}
              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                  <span style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)' }}>
                    产线增开夜班
                    <InfoTip
                      text={`每勾选一条产线，按贵厂配置每日增加 ${meta?.cost_params.extra_shift_hours_per_day ?? 4}h 可用工时（班组增量约 ¥${fmtNum(meta?.cost_params.extra_shift_weekly_cost ?? 8500, 0)}/周）。`}
                    />
                  </span>
                  <span style={{ fontSize: 11.5, color: 'var(--muted)' }}>
                    {shiftLines.length > 0 ? `已选 ${shiftLines.length} 条` : '未启用'}
                  </span>
                </div>
                <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                  {(meta?.lines || []).map((ln) => {
                    const selected = shiftLines.includes(ln.line_code);
                    return (
                      <button
                        key={ln.line_code}
                        type="button"
                        onClick={() => toggleShiftLine(ln.line_code)}
                        style={{
                          display: 'flex',
                          flexDirection: 'column',
                          gap: 4,
                          padding: '8px 10px',
                          borderRadius: 9,
                          border: selected ? '1.5px solid #2563eb' : '1px solid var(--line-soft)',
                          background: selected ? '#eff6ff' : '#ffffff',
                          cursor: 'pointer',
                          textAlign: 'left',
                          transition: 'all 0.14s ease',
                        }}
                      >
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', width: '100%' }}>
                          <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ink)' }}>{cleanLineLabel(ln.line_name)}</span>
                          <span
                            className="tnum"
                            style={{
                              fontSize: 11.5,
                              fontWeight: 700,
                              color: ln.load_pct >= 100 ? '#dc2626' : ln.load_pct >= 85 ? '#d97706' : '#15803d',
                            }}
                          >
                            当前负荷 {ln.load_pct}%
                          </span>
                        </div>
                        <div style={{ height: 5, width: '100%', borderRadius: 99, background: '#e2e8f0', overflow: 'hidden' }}>
                          <div
                            style={{
                              width: `${Math.min(100, ln.load_pct)}%`,
                              height: '100%',
                              background: ln.load_pct >= 100 ? '#ef4444' : ln.load_pct >= 85 ? '#f59e0b' : '#22c55e',
                            }}
                          />
                        </div>
                      </button>
                    );
                  })}
                </div>
              </div>

              {/* 3. 瓶颈柔性外协 */}
              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                  <span style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)' }}>
                    瓶颈工序柔性外协
                    <InfoTip
                      text={`自动对当前负荷最高的产线（${meta?.bottleneck_line_name || '瓶颈线'}）按比例外协分流，单件外协成本按企业配置 ¥${meta?.cost_params.subcontract_cost_per_unit ?? 40}/件 核算。`}
                    />
                  </span>
                  <span className="tnum" style={{ fontSize: 12.5, fontWeight: 700, color: outsourceRatio > 0 ? '#2563eb' : 'var(--muted)' }}>
                    {outsourceRatio}%
                  </span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={50}
                  step={5}
                  value={outsourceRatio}
                  onChange={(e) => setOutsourceRatio(Number(e.target.value))}
                  style={{ width: '100%', accentColor: '#2563eb' }}
                />
              </div>

              {/* 4. 精简低周转品 */}
              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                  <span style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)' }}>
                    精简末尾低周转品
                    <InfoTip text="按预测销量从低到高模拟暂停排产末尾品项，释放产线与换线工时给核心畅销品。" />
                  </span>
                  <span className="tnum" style={{ fontSize: 12.5, fontWeight: 700, color: dropTail > 0 ? '#2563eb' : 'var(--muted)' }}>
                    {dropTail} 款
                  </span>
                </div>
                <input
                  type="range"
                  min={0}
                  max={5}
                  step={1}
                  value={dropTail}
                  onChange={(e) => setDropTail(Number(e.target.value))}
                  style={{ width: '100%', accentColor: '#2563eb' }}
                />
              </div>

              {/* 操作按钮 */}
              <div style={{ display: 'flex', gap: 8, paddingTop: 4 }}>
                <button
                  className="btn btn-primary"
                  style={{ flex: 1, justifyContent: 'center' }}
                  disabled={busy}
                  onClick={() => void runSim()}
                >
                  {busy ? '正在测算…' : '开始推演'}
                </button>
                <button className="btn" onClick={resetParams} disabled={busy}>
                  归零
                </button>
              </div>
            </div>

            {/* 右栏：基线快照 / 实时推演结果画布 */}
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              {!result && base && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                  <div
                    style={{
                      padding: '10px 14px',
                      borderRadius: 10,
                      background: '#f8fafc',
                      border: '1px solid var(--line-soft)',
                      fontSize: 12.5,
                      color: 'var(--muted)',
                    }}
                  >
                    当前展示的是企业<strong style={{ color: 'var(--ink)' }}>实时基线状态</strong>。调整左侧任意条件并点击「开始推演」，即可看到全厂指标与各条产线的实时对比。
                  </div>

                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 10 }}>
                    <div className="kpi-card" style={{ padding: '12px 12px' }}>
                      <div className="kpi-label">当前准时交付率</div>
                      <div className="kpi-value tnum" style={{ fontSize: 20 }}>
                        {base.otd_pct}%
                      </div>
                    </div>
                    <div className="kpi-card" style={{ padding: '12px 12px' }}>
                      <div className="kpi-label">{base.focus_month} 供需差额</div>
                      <div
                        className="kpi-value tnum"
                        style={{ fontSize: 20, color: base.focus_gap < 0 ? 'var(--risk)' : 'var(--ok)' }}
                      >
                        {base.focus_gap >= 0 ? `+${fmtNum(base.focus_gap, 0)}` : fmtNum(base.focus_gap, 0)}
                      </div>
                    </div>
                    <div className="kpi-card" style={{ padding: '12px 12px' }}>
                      <div className="kpi-label">全厂平均负荷</div>
                      <div className="kpi-value tnum" style={{ fontSize: 20 }}>
                        {base.load_pct}%
                      </div>
                    </div>
                    <div className="kpi-card" style={{ padding: '12px 12px' }}>
                      <div className="kpi-label">紧急催料项</div>
                      <div className="kpi-value tnum" style={{ fontSize: 20, color: base.urgent_proc_count > 0 ? 'var(--warn)' : 'var(--ok)' }}>
                        {base.urgent_proc_count} 项
                      </div>
                    </div>
                  </div>

                  <div
                    style={{
                      padding: '14px 16px',
                      borderRadius: 12,
                      border: '1px solid var(--line-soft)',
                      background: '#fff',
                    }}
                  >
                    <div style={{ fontSize: 13, fontWeight: 700, color: 'var(--ink)', marginBottom: 10 }}>各产线当前基线负荷</div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                      {(meta?.lines || []).map((ln) => (
                        <div key={ln.line_code} style={{ display: 'grid', gridTemplateColumns: '110px 1fr 56px', alignItems: 'center', gap: 10 }}>
                          <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ink)' }}>{cleanLineLabel(ln.line_name)}</span>
                          <div style={{ height: 10, borderRadius: 99, background: '#f1f5f9', overflow: 'hidden' }}>
                            <div
                              style={{
                                width: `${Math.min(100, ln.load_pct)}%`,
                                height: '100%',
                                background: ln.load_pct >= 100 ? '#ef4444' : ln.load_pct >= 85 ? '#f59e0b' : '#22c55e',
                              }}
                            />
                          </div>
                          <span className="tnum" style={{ fontSize: 12.5, fontWeight: 700, textAlign: 'right' }}>
                            {ln.load_pct}%
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                </div>
              )}

              {result && cmp && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                  {/* 4 张核心对比卡 */}
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 10 }}>
                    <div className="kpi-card" style={{ padding: '11px 12px' }}>
                      <div className="kpi-label">订单准时率</div>
                      <div className="tnum" style={{ fontSize: 18, fontWeight: 700, color: 'var(--ink)' }}>
                        {cmp.otd_after}%
                      </div>
                      <div className="tnum" style={{ fontSize: 11.5, color: otdDelta >= 0 ? '#15803d' : '#dc2626', fontWeight: 600 }}>
                        {cmp.otd_before}% → {otdDelta >= 0 ? `+${otdDelta}%` : `${otdDelta}%`}
                      </div>
                    </div>

                    <div className="kpi-card" style={{ padding: '11px 12px' }}>
                      <div className="kpi-label">供需差额 (件)</div>
                      <div className="tnum" style={{ fontSize: 18, fontWeight: 700, color: cmp.focus_gap_after < 0 ? 'var(--risk)' : 'var(--ok)' }}>
                        {cmp.focus_gap_after >= 0 ? `+${fmtNum(cmp.focus_gap_after, 0)}` : fmtNum(cmp.focus_gap_after, 0)}
                      </div>
                      <div className="tnum" style={{ fontSize: 11.5, color: gapDelta >= 0 ? '#15803d' : '#dc2626', fontWeight: 600 }}>
                        变动 {gapDelta >= 0 ? `+${fmtNum(gapDelta, 0)}` : fmtNum(gapDelta, 0)}
                      </div>
                    </div>

                    <div className="kpi-card" style={{ padding: '11px 12px' }}>
                      <div className="kpi-label">综合增量成本</div>
                      <div className="tnum" style={{ fontSize: 18, fontWeight: 700, color: cmp.extra_cost_total > 0 ? '#b45309' : '#15803d' }}>
                        ¥{fmtNum(cmp.extra_cost_total, 0)}
                      </div>
                      <div style={{ fontSize: 11, color: 'var(--faint)' }}>
                        加班/夜班/外协合计
                      </div>
                    </div>

                    <div className="kpi-card" style={{ padding: '11px 12px' }}>
                      <div className="kpi-label">紧急催料项</div>
                      <div className="tnum" style={{ fontSize: 18, fontWeight: 700, color: 'var(--ink)' }}>
                        {cmp.urgent_proc_after} 项
                      </div>
                      <div className="tnum" style={{ fontSize: 11.5, color: procDelta > 0 ? '#dc2626' : '#15803d', fontWeight: 600 }}>
                        {cmp.urgent_proc_before} → {procDelta > 0 ? `+${procDelta}` : `${procDelta}`}
                      </div>
                    </div>
                  </div>

                  {/* 各产线负荷前后对比条 */}
                  <div style={{ padding: '12px 14px', borderRadius: 12, border: '1px solid var(--line-soft)', background: '#fff' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                      <span style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)' }}>各产线负荷前后对比</span>
                      <span style={{ fontSize: 11, color: 'var(--faint)' }}>灰条：现状 · 彩条：推演后</span>
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                      {(result.line_comparison || []).map((lc) => {
                        const diff = Math.round((lc.load_after - lc.load_before) * 10) / 10;
                        return (
                          <div key={lc.line_code} style={{ display: 'grid', gridTemplateColumns: '105px 1fr 112px', alignItems: 'center', gap: 10 }}>
                            <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--ink)' }}>{cleanLineLabel(lc.line_name)}</span>
                            <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                              <div style={{ height: 6, borderRadius: 99, background: '#f1f5f9', overflow: 'hidden' }}>
                                <div style={{ width: `${Math.min(100, lc.load_before)}%`, height: '100%', background: '#94a3b8' }} />
                              </div>
                              <div style={{ height: 7, borderRadius: 99, background: '#f1f5f9', overflow: 'hidden' }}>
                                <div
                                  style={{
                                    width: `${Math.min(100, lc.load_after)}%`,
                                    height: '100%',
                                    background: lc.load_after >= 100 ? '#ef4444' : lc.load_after >= 85 ? '#f59e0b' : '#2563eb',
                                  }}
                                />
                              </div>
                            </div>
                            <span className="tnum" style={{ fontSize: 11.5, textAlign: 'right', color: 'var(--ink)', fontWeight: 600 }}>
                              {lc.load_before}% → {lc.load_after}%
                              <span style={{ marginLeft: 4, color: diff > 0 ? '#dc2626' : diff < 0 ? '#15803d' : 'var(--faint)' }}>
                                ({diff > 0 ? `+${diff}` : diff})
                              </span>
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  </div>

                  {/* 成本构成 + 结论 */}
                  <div
                    style={{
                      display: 'grid',
                      gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
                      gap: 8,
                      padding: '8px 12px',
                      borderRadius: 9,
                      background: '#f8fafc',
                      border: '1px solid var(--line-soft)',
                      fontSize: 12,
                    }}
                  >
                    <div>
                      <span style={{ color: 'var(--faint)' }}>加班费变动：</span>
                      <strong className="tnum">¥{fmtNum(cmp.cost_breakdown.overtime_delta, 0)}</strong>
                    </div>
                    <div>
                      <span style={{ color: 'var(--faint)' }}>夜班班组费：</span>
                      <strong className="tnum">¥{fmtNum(cmp.cost_breakdown.extra_shift_cost, 0)}</strong>
                    </div>
                    <div>
                      <span style={{ color: 'var(--faint)' }}>柔性外协费：</span>
                      <strong className="tnum">¥{fmtNum(cmp.cost_breakdown.outsource_cost, 0)}</strong>
                    </div>
                  </div>

                  <div
                    style={{
                      padding: '10px 12px',
                      borderRadius: 10,
                      background: '#eff6ff',
                      border: '1px solid #bfdbfe',
                      fontSize: 12.5,
                      color: '#1e3a8a',
                      lineHeight: 1.6,
                    }}
                  >
                    {result.strategic_advice}
                  </div>

                  {/* 底部操作条：存入对比 / 应用回主线 / 一键撤销 */}
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <button className="btn btn-sm" onClick={saveCurrentSlot}>
                      + 保存到下方对比槽（{savedSlots.length}/3）
                    </button>
                    <div style={{ display: 'flex', gap: 8 }}>
                      {appliedSnapId ? (
                        <button className="btn btn-sm" disabled={rollingBack} onClick={() => void undoApply()}>
                          {rollingBack ? '撤销中…' : '一键撤销刚才的应用'}
                        </button>
                      ) : (
                        <button
                          className="btn btn-sm btn-primary"
                          disabled={!canApply || applying}
                          onClick={() => void applyToMainline()}
                        >
                          {applying ? '正在应用…' : '满意此组合，应用回正式主线'}
                        </button>
                      )}
                    </div>
                  </div>
                </div>
              )}
            </div>
          </div>

          {/* 底部：用户自建方案并排对比槽 */}
          {savedSlots.length > 0 && (
            <div style={{ paddingTop: 10, borderTop: '1px solid var(--line-soft)' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                <span style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)' }}>我的推演方案对比（点击可快速切回）</span>
                <button className="btn btn-sm btn-ghost" onClick={() => setSavedSlots([])}>
                  清空对比
                </button>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: `repeat(${savedSlots.length}, minmax(0, 1fr))`, gap: 10 }}>
                {savedSlots.map((slot) => (
                  <div
                    key={slot.id}
                    onClick={() => loadSlot(slot)}
                    style={{
                      padding: '10px 12px',
                      borderRadius: 10,
                      border: '1px solid var(--line-soft)',
                      background: '#fafcff',
                      cursor: 'pointer',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                      <strong style={{ fontSize: 12.5, color: 'var(--ink)' }}>{slot.name}</strong>
                      <button
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setSavedSlots((prev) => prev.filter((x) => x.id !== slot.id));
                        }}
                        style={{ border: 'none', background: 'transparent', color: 'var(--faint)', cursor: 'pointer', fontSize: 13 }}
                      >
                        ×
                      </button>
                    </div>
                    <div className="tnum" style={{ display: 'flex', gap: 12, marginTop: 6, fontSize: 12, color: 'var(--muted)' }}>
                      <span>准时率 <strong>{slot.result.comparison.otd_after}%</strong></span>
                      <span>增本 <strong>¥{fmtNum(slot.result.comparison.extra_cost_total, 0)}</strong></span>
                      <span>负荷 <strong>{slot.result.comparison.load_after}%</strong></span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </ModalShell>
  );
}
