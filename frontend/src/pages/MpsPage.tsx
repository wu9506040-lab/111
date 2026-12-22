import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiGet, apiPost } from '../api/client';
import { PlanVersionBar } from '../components/PlanVersionBar';
import { TermTip } from '../components/TermTip';
import { useAppContext, useUnitConfig } from '../store/AppContext';

interface MpsLineLoad {
  line_code: string;
  line_name: string;
  load_pct: number;
  scheduled_hours: number;
  available_hours: number;
  job_count?: number;
  jobs?: number;
  overflow_count?: number;
  late_jobs?: number;
}

interface MpsJob {
  on_time?: boolean;
  mo_id: string;
  sku_id: string;
  sku_name: string;
  line_code: string;
  plan_qty: number;
  plan_hours: number;
  start_date: string;
  end_date: string;
  due_date: string;
  status: string;
  kitting_status: string;
  zone?: string;
  is_frozen?: boolean;
  wip_pct?: number;
  completed_qty?: number;
  revenue_yuan?: number;
  unit_price?: number;
}

interface MpsOverviewRes {
  active_plan: {
    otd_pct: number;
    load_pct: number;
    total_jobs: number;
    late_jobs: number;
    overflow_jobs?: number;
    shortage_jobs?: number;
    line_summary: MpsLineLoad[];
    items: MpsJob[];
    enterprise_constraints?: {
      load_profile?: { mode?: string };
    };
  };
}

function fmtNum(v: number | null | undefined, digits = 0): string {
  const n = Number(v ?? 0);
  if (!Number.isFinite(n)) return '0';
  return n.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export default function MpsPage() {
  const navigate = useNavigate();
  const { baseUom: _uom } = useUnitConfig();
  const { factory, refreshTick, pushToast, refreshAll } = useAppContext();
  const [data, setData] = useState<MpsOverviewRes | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [lineFilter, setLineFilter] = useState('all');
  const [zoneFilter, setZoneFilter] = useState<'all' | 'frozen' | 'flex' | 'risk'>('all');
  const [search, setSearch] = useState('');
  const [replanBusy, setReplanBusy] = useState(false);
  const [peakBusy, setPeakBusy] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await apiGet<MpsOverviewRes>('/aps/overview', { factory, horizon_days: 14 });
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : '加载主生产计划失败');
    } finally {
      setLoading(false);
    }
  }, [factory]);

  useEffect(() => {
    void loadData();
  }, [loadData, refreshTick]);

  const plan = data?.active_plan;
  const items = useMemo(() => plan?.items || [], [plan]);
  const lines = useMemo(() => {
    const raw = [...(plan?.line_summary || [])];
    return raw.sort((a, b) => {
      const na = parseInt(String(a.line_code || '').replace(/\D+/g, ''), 10) || 999;
      const nb = parseInt(String(b.line_code || '').replace(/\D+/g, ''), 10) || 999;
      return na !== nb ? na - nb : String(a.line_code).localeCompare(String(b.line_code));
    });
  }, [plan]);
  const isPeak = plan?.enterprise_constraints?.load_profile?.mode === 'peak_stress';

  const filteredItems = useMemo(() => {
    const q = search.trim().toLowerCase();
    return items.filter((it) => {
      if (lineFilter !== 'all' && it.line_code !== lineFilter) return false;
      const isRisk = it.on_time === false || it.status.includes('排不下') || it.status.includes('延') || it.status.includes('溢') || it.status.includes('缺') || String(it.kitting_status || '').includes('缺');
      const isFrozen = Boolean(it.is_frozen) || it.zone === 'frozen';
      if (zoneFilter === 'frozen' && !isFrozen) return false;
      if (zoneFilter === 'flex' && isFrozen) return false;
      if (zoneFilter === 'risk' && !isRisk) return false;
      if (q && !`${it.mo_id} ${it.sku_id} ${it.sku_name} ${it.line_code}`.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [items, lineFilter, zoneFilter, search]);

  const totalQty = useMemo(() => items.reduce((acc, it) => acc + Number(it.plan_qty || 0), 0), [items]);
  const riskJobs = useMemo(
    () => items.filter((it) => it.on_time === false || it.status.includes('排不下') || it.status.includes('延') || it.status.includes('溢') || it.status.includes('缺')),
    [items],
  );
  const riskSalesWan = useMemo(
    () =>
      riskJobs.reduce((acc, it) => {
        const rev = Number(it.revenue_yuan || 0) || Number(it.plan_qty || 0) * Number(it.unit_price || 68);
        return acc + rev;
      }, 0) / 10000,
    [riskJobs],
  );
  const bottleneck = useMemo(() => {
    if (!lines.length) return null;
    return [...lines].sort((a, b) => Number(b.load_pct || 0) - Number(a.load_pct || 0))[0];
  }, [lines]);

  async function handleReplan() {
    setReplanBusy(true);
    try {
      await apiPost('/aps/recompute', { factory, horizon_days: 14, mode: 'keep_locked' });
      pushToast('ok', '主生产计划（MPS）已按最新供需与产能重算完成');
      refreshAll();
      await loadData();
    } catch (e) {
      pushToast('err', `重算失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setReplanBusy(false);
    }
  }

  async function handleTogglePeak() {
    setPeakBusy(true);
    try {
      await apiPost('/aps/load-profile/toggle', { enable: !isPeak });
      pushToast('ok', !isPeak ? '已切至旺季满载压测模式（85%–95% 负荷）' : '已无损还原常规基线负荷');
      refreshAll();
      await loadData();
    } catch (e) {
      pushToast('err', `切换负荷失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setPeakBusy(false);
    }
  }

  if (error) return <div className="banner banner-err">主生产计划加载失败：{error}</div>;
  if (loading && !data) return <div className="banner banner-info">正在加载主生产计划 (MPS) 与粗能力负荷...</div>;

  return (
    <div className="v136-page" data-page-id="mps">
      <div className="v136-toolbar">
        <div className="v136-toolbar-left">
          <span className="v136-page-badge">MPS 主生产计划 · 14天滚动窗口</span>
          <span className="v136-toolbar-sub">冻结区 D1–D3 稳态锁单 · 弹性区 D4–D14 滚动优化</span>
        </div>
        <div className="v136-toolbar-right">
          <PlanVersionBar domain="mps" onChanged={() => void loadData()} />
            <button type="button" className="btn btn-sm" onClick={() => void handleReplan()} disabled={replanBusy}>
            {replanBusy ? '重算中…' : '↻ 刷新 MPS 计划'}
          </button>
          <button
            type="button"
            className="btn btn-sm"
            onClick={() => void handleTogglePeak()}
            disabled={peakBusy}
            style={isPeak ? { background: '#fef2f2', color: '#b91c1c', borderColor: '#fca5a5' } : undefined}
          >
            {isPeak ? '🔥 旺季满载中（还原）' : '🔥 旺季满载压测'}
          </button>
          <button type="button" className="btn btn-sm btn-primary" onClick={() => navigate('/aps')}>
            进入高级排程甘特图 →
          </button>
        </div>
      </div>

      <section className="v136-kpi-grid-4">
        <div className="v136-kpi-card">
          <div className="v136-kpi-label">14 天计划总工单 / 总{_uom}数</div>
          <div className="v136-kpi-val tnum">{fmtNum(plan?.total_jobs)} 单 · {fmtNum(totalQty)} {_uom}</div>
          <div className="v136-kpi-sub">覆盖 {lines.length} 条主产线可执行计划</div>
        </div>
        <div className="v136-kpi-card">
          <div className="v136-kpi-label">14 天承诺交期 OTD 达成率</div>
          <div className="v136-kpi-val tnum" style={{ color: (plan?.otd_pct ?? 0) >= 92 ? '#15803d' : '#b45309' }}>
            {fmtNum(plan?.otd_pct, 1)}%
          </div>
          <div className="v136-kpi-sub">目标 ≥ 96.0% · 延期 {plan?.late_jobs ?? 0} 单 / 溢出 {plan?.overflow_jobs ?? 0} 单</div>
        </div>
        <div className="v136-kpi-card">
          <div className="v136-kpi-label">全厂均载 / 瓶颈产线负荷</div>
          <div className="v136-kpi-val tnum" style={{ color: (bottleneck?.load_pct ?? 0) >= 85 ? '#dc2626' : '#0f172a' }}>
            {fmtNum(plan?.load_pct, 1)}% / {fmtNum(bottleneck?.load_pct, 1)}%
          </div>
          <div className="v136-kpi-sub">最高负荷：{bottleneck ? (bottleneck.line_name?.startsWith(bottleneck.line_code) ? bottleneck.line_name : `${bottleneck.line_code} ${bottleneck.line_name}`) : '均衡'}</div>
        </div>
        <div className="v136-kpi-card">
          <div className="v136-kpi-label">交付风险工单 / 涉险销售金额</div>
          <div className="v136-kpi-val tnum" style={{ color: riskJobs.length > 0 ? '#dc2626' : '#15803d' }}>
            {riskJobs.length} 笔 · ¥{fmtNum(riskSalesWan, 1)} 万
          </div>
          <div className="v136-kpi-sub">含延期、产能溢出与缺料阻塞工单</div>
        </div>
      </section>

      <section className="v136-split-grid" style={{ gridTemplateColumns: '34% 1fr' }}>
        <div className="v136-card">
          <div className="v136-card-head">
            <h3>粗能力产能负荷校验 (<TermTip term="RCCP" label="RCCP" />)</h3>
            <span className="v136-pill">{lines.length} 条产线</span>
          </div>
          <div className="v136-card-scroll">
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {lines.map((ln) => {
                const pct = Math.min(130, Number(ln.load_pct || 0));
                const tone = pct >= 90 ? '#ef4444' : pct >= 75 ? '#f59e0b' : '#2563eb';
                const selected = lineFilter === ln.line_code;
                return (
                  <button
                    key={ln.line_code}
                    type="button"
                    onClick={() => setLineFilter(selected ? 'all' : ln.line_code)}
                    style={{
                      textAlign: 'left',
                      padding: '8px 10px',
                      borderRadius: 8,
                      border: selected ? '1.5px solid #2563eb' : '1px solid #e5e7eb',
                      background: selected ? '#eff6ff' : '#ffffff',
                      cursor: 'pointer',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 5 }}>
                      <strong style={{ fontSize: 12.5, color: '#0f172a' }}>{ln.line_name.startsWith(ln.line_code) ? ln.line_name : `${ln.line_code} · ${ln.line_name}`}</strong>
                      <span className="tnum" style={{ fontSize: 12.5, fontWeight: 700, color: tone }}>{fmtNum(ln.load_pct, 1)}%</span>
                    </div>
                    <div style={{ height: 6, background: '#f1f5f9', borderRadius: 99, overflow: 'hidden', marginBottom: 5 }}>
                      <div style={{ width: `${Math.min(100, pct)}%`, height: '100%', background: tone, borderRadius: 99 }} />
                    </div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: '#64748b' }}>
                      <span className="tnum">已排 {fmtNum(ln.scheduled_hours, 1)}h / 可用 {fmtNum(ln.available_hours, 1)}h</span>
                      <span className="tnum">{ln.job_count ?? ln.jobs ?? 0} 单{(ln.overflow_count ?? ln.late_jobs ?? 0) > 0 ? ` · 风险 ${ln.overflow_count ?? ln.late_jobs}` : ''}</span>
                    </div>
                  </button>
                );
              })}
            </div>
          </div>
        </div>

        <div className="v136-card">
          <div className="v136-card-head">
            <h3>可执行主生产计划明细（{filteredItems.length} 单）</h3>
            <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
              <div className="seg-group">
                {(['all', 'frozen', 'flex', 'risk'] as const).map((z) => (
                  <button key={z} type="button" className={`seg-btn ${zoneFilter === z ? 'active' : ''}`} onClick={() => setZoneFilter(z)}>
                    {z === 'all' ? '全部' : z === 'frozen' ? '冻结区' : z === 'flex' ? '弹性区' : `风险(${riskJobs.length})`}
                  </button>
                ))}
              </div>
              <input
                type="text"
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                placeholder="搜工单 / SKU / 产线…"
                style={{ height: 26, padding: '0 8px', fontSize: 12, borderRadius: 6, border: '1px solid #d1d5db', width: 150 }}
              />
            </div>
          </div>
          <div className="v136-card-scroll">
            <table className="v136-table">
              <thead>
                <tr>
                  <th>工单号</th>
                  <th>商品 / SKU</th>
                  <th>产线</th>
                  <th className="num">计划量({_uom})</th>
                  <th>排程窗 → 交期</th>
                  <th>齐套 / <TermTip term="WIP" label="WIP" /></th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {filteredItems.map((it) => {
                  const isRisk = it.on_time === false || it.status.includes('排不下') || it.status.includes('延') || it.status.includes('溢') || it.status.includes('缺');
                  return (
                    <tr key={it.mo_id}>
                      <td className="tnum" style={{ fontWeight: 600 }}>{it.mo_id}</td>
                      <td>
                        <div style={{ fontWeight: 500, color: '#0f172a' }}>{it.sku_name}</div>
                        <div style={{ fontSize: 11, color: '#64748b' }}>{it.sku_id}</div>
                      </td>
                      <td><span className="v136-pill">{it.line_code}</span></td>
                      <td className="num tnum">{fmtNum(it.plan_qty)}</td>
                      <td className="tnum" style={{ fontSize: 11.5 }}>{String(it.start_date || '').slice(5)} → {String(it.due_date || '').slice(5)}</td>
                      <td style={{ fontSize: 11.5 }}>
                        <span>{it.kitting_status || '齐套'}</span>
                        {Number(it.wip_pct || 0) > 0 && (
                          <span style={{ marginLeft: 4, color: '#15803d', fontWeight: 600 }}>WIP {fmtNum(it.wip_pct, 0)}%</span>
                        )}
                      </td>
                      <td>
                        <span className={`v136-status ${isRisk ? 'is-risk' : 'is-ok'}`}>{it.status === '排不下' ? '产能溢出' : it.on_time === false ? '预计延期' : (it.status || '正常')}</span>
                      </td>
                      <td>
                        <button type="button" className="btn btn-xs btn-ghost" onClick={() => navigate('/aps')}>
                          去排程
                        </button>
                      </td>
                    </tr>
                  );
                })}
                {filteredItems.length === 0 && (
                  <tr>
                    <td colSpan={8} style={{ textAlign: 'center', color: '#64748b', padding: 20 }}>当前筛选条件下无匹配工单</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </section>
    </div>
  );
}
