import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import {
  Bar,
  BarChart,
  CartesianGrid,
  LabelList,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { apiGet, apiPost, exportDownloadUrl, fmtNum } from '../api/client';
import { ChartLegendBar, ChartTooltipCard, formatCompactQty, formatQtyAxis, niceAxisUpper } from '../components/ChartUtils';
import { InfoTip } from '../components/InfoTip';
import { SopBriefingModal } from '../components/Phase9Panels';
import { useAppContext } from '../store/AppContext';
import { stripLinePrefix } from '../utils/terminology';

interface SopOverview {
  focus_month: string;
  available_months?: string[];
  selected_scene: string;
  kpis: {
    focus_demand: number;
    focus_capacity: number;
    focus_gap: number;
    bottleneck_line: string;
    bottleneck_load_pct: number;
  };
  monthly_balance: {
    month: string;
    demand_qty: number;
    capacity_qty: number;
    gap_qty: number;
    gap_rate_pct: number;
    status: string;
    note: string;
  }[];
  rccp_focus: {
    category: string;
    line_code: string;
    line_name: string;
    demand_qty: number;
    capacity_qty: number;
    gap_qty: number;
    load_pct: number;
    status: string;
    advice: string;
  }[];
  scenarios: {
    scenario_name: string;
    description: string;
    demand_qty: number;
    capacity_qty: number;
    gap_qty: number;
    gap_rate_pct: number;
    key_change: string;
    conclusion: string;
    extra_cost_wan: number;
    est_otd_pct: number;
    is_recommended: boolean;
    is_selected: boolean;
  }[];
  advices: {
    advice_id: string;
    title: string;
    detail: string;
    gain_text: string;
    cost_text: string;
    status: string;
  }[];
  cost_params?: {
    overtime_cost_per_hour: number;
    subcontract_cost_per_unit: number;
    delay_cost_per_unit: number;
    daily_ot_cap_h: number;
    weekend_ot_cap_h: number;
    allow_weekend_ot: boolean;
  };
  sandbox_params?: {
    bn_net_rate: number;
    monthly_ot_cap_h: number;
    hist_otd_anchor: number;
    next_month: string;
    next_month_gap: number;
  };
}

interface MaterialsData {
  materials: {
    material_id: string;
    material_name: string;
    material_type: string;
    unit: string;
    supplier: string;
    on_hand: number;
    safety_stock: number;
    in_transit: number;
    eta_date: string;
    plan_week_demand: number;
    plan_week_gap: number;
    jan_demand: number;
    jan_gap: number;
    status: string;
  }[];
  work_order_kitting: {
    mo_id: string;
    sku_id: string;
    sku_name: string;
    line_code: string;
    due_date: string;
    plan_qty: number;
    kitting_status: string;
    max_gap_ratio_pct: number;
    shortage_detail: string;
  }[];
  finished_goods: {
    sku_id: string;
    sku_name: string;
    category: string;
    on_hand: number;
    in_transit: number;
    safety_stock: number;
    avg_wk_demand: number;
    coverage_weeks: number;
    coverage_days: number;
    shelf_life_days?: number;
    life_usage_pct?: number;
    fefo_status?: string;
    status: string;
  }[];
  fefo_warning_count?: number;
}

interface ProcurementData {
  as_of_date: string;
  total_requisitions: number;
  urgent_count: number;
  this_week_count: number;
  items: {
    req_id: string;
    material_id: string;
    material_name: string;
    supplier: string;
    lead_time_days: number;
    moq: number;
    net_shortage: number;
    suggested_order_qty: number;
    unit: string;
    need_by_date: string;
    latest_order_date: string;
    urgency: string;
    advice: string;
  }[];
}

interface MpsItem {
  sku_id: string;
  sku_name: string;
  category: string;
  line_code: string;
  line_name: string;
  unit: string;
  forecast_qty: number;
  on_hand: number;
  in_transit: number;
  safety_stock: number;
  existing_mo_qty: number;
  net_gap: number;
  suggested_qty: number;
  est_hours: number;
  due_date: string;
  priority: string;
  kitting_status: string;
  shortage_detail: string;
}

interface MpsPreviewData {
  version: string;
  selected_scene: string;
  target_weeks: string[];
  due_date: string;
  total_suggested_orders: number;
  total_suggested_qty: number;
  total_est_hours: number;
  kitting_ready_count: number;
  shortage_count: number;
  items: MpsItem[];
}

export default function SopPage() {
  const navigate = useNavigate();
  const { meta, version, setVersion, factory, refreshTick, refreshAll, askAiWith, pushToast } = useAppContext();
  const [tab, setTab] = useState<'balance' | 'mps' | 'materials'>('balance');
  const [balanceView, setBalanceView] = useState<'chart' | 'table'>('chart');
  const [focusMonth, setFocusMonth] = useState('');
  const [sbOtHours, setSbOtHours] = useState(0);
  const [sbSubQty, setSbSubQty] = useState(0);
  const [showSandboxSliders, setShowSandboxSliders] = useState(false);
  const [matSearch, setMatSearch] = useState('');
  const [onlyRiskMat, setOnlyRiskMat] = useState(false);
  const [briefingOpen, setBriefingOpen] = useState(false);
  const [mpsWeeks, setMpsWeeks] = useState(1);
  const [selectedMpsSkus, setSelectedMpsSkus] = useState<string[]>([]);
  const [committingMps, setCommittingMps] = useState(false);
  const [data, setData] = useState<SopOverview | null>(null);
  const [mat, setMat] = useState<MaterialsData | null>(null);
  const [proc, setProc] = useState<ProcurementData | null>(null);
  const [mps, setMps] = useState<MpsPreviewData | null>(null);
  const [msg, setMsg] = useState('');

  const syncSlidersToScenario = (s: SopOverview['scenarios'][number] | undefined) => {
    if (!s) return;
    const text = `${s.scenario_name} ${s.description} ${s.key_change}`;
    const hMatch = text.match(/(\d+(?:\.\d+)?)\s*h/i);
    const qMatch = text.match(/外协[^\d]*([\d,]+)\s*件/);
    if (s.scenario_name.includes('加班')) {
      setSbOtHours(hMatch ? Math.round(Number(hMatch[1])) : 48);
      setSbSubQty(0);
    } else if (s.scenario_name.includes('外协')) {
      setSbOtHours(0);
      setSbSubQty(qMatch ? Number(qMatch[1].replace(/,/g, '')) : 0);
    } else {
      setSbOtHours(0);
      setSbSubQty(0);
    }
  };

  useEffect(() => {
    let alive = true;
    apiGet<SopOverview>('/sop/overview', { version: version || undefined, factory, focus_month: focusMonth || undefined })
      .then((res) => {
        if (alive) {
          setData(res);
          if (!focusMonth && res.focus_month) setFocusMonth(res.focus_month);
          const activeSc = res.scenarios.find((x) => x.is_selected);
          syncSlidersToScenario(activeSc);
        }
      })
      .catch(() => {});
    apiGet<MaterialsData>('/sop/materials', { version: version || undefined, factory })
      .then((res) => { if (alive) setMat(res); })
      .catch(() => {});
    apiGet<ProcurementData>('/sop/procurement', { version: version || undefined, factory })
      .then((res) => { if (alive) setProc(res); })
      .catch(() => {});
    apiGet<MpsPreviewData>('/sop/mps/preview', { version: version || undefined, factory, horizon_weeks: mpsWeeks })
      .then((res) => {
        if (alive) {
          setMps(res);
          setSelectedMpsSkus(res.items.map((x) => x.sku_id));
        }
      })
      .catch(() => {});
    return () => { alive = false; };
  }, [version, factory, focusMonth, mpsWeeks, refreshTick]);

  const toggleMpsSku = (skuId: string) => {
    setSelectedMpsSkus((prev) => (prev.includes(skuId) ? prev.filter((x) => x !== skuId) : [...prev, skuId]));
  };

  const commitMpsOrders = async () => {
    if (!selectedMpsSkus.length) return;
    setCommittingMps(true);
    try {
      const res = await apiPost<{
        created_count: number;
        total_qty: number;
        aps_after: { selected_plan_id: string; otd_pct: number; load_pct: number; overflow_jobs: number; shortage_jobs: number };
      }>('/sop/mps/commit', {
        selected_skus: selectedMpsSkus,
        version: version || undefined,
        factory,
        horizon_weeks: mpsWeeks,
      });
      setMsg(
        `已下发 ${res.created_count} 张补产工单（合计 ${fmtNum(res.total_qty)} 件）至智能排产：当前准时交付率 ${res.aps_after.otd_pct}%、产线负荷 ${res.aps_after.load_pct}%（缺料待排 ${res.aps_after.shortage_jobs} 单）。`
      );
      refreshAll();
    } catch (e) {
      setMsg(`下发失败：${(e as Error).message}`);
    } finally {
      setCommittingMps(false);
    }
  };

  const selectScenario = async (name: string) => {
    await apiPost<{ selected_scene: string; linked_aps_plan?: string }>('/sop/scenarios/select', { scenario_name: name });
    const picked = data?.scenarios.find((x) => x.scenario_name === name);
    syncSlidersToScenario(picked);
    const cleanName = name.replace(/^S\d+\s*/i, '');
    const text = `已采用「${cleanName}」方案，并自动同步联动智能排产策略`;
    setMsg(text);
    pushToast('ok', text);
    refreshAll();
  };

  const adoptAdvice = async (id: string) => {
    await apiPost(`/sop/advices/${id}/adopt`, {});
    setMsg('已采纳该产销处置建议。');
    refreshAll();
  };

  if (!data) return <div className="banner banner-info">正在加载产销协同引擎...</div>;

  // 实时产销沙盘计算（100% 沿用后端实时校准的费率、产线净节拍与历史 OTD 锚点）
  const baseDem = data.kpis.focus_demand || 0;
  const baseCap = data.kpis.focus_capacity || 0;
  const rawShortage = Math.max(0, baseDem - baseCap);
  const bnRate = Math.max(1, data.sandbox_params?.bn_net_rate || 85);
  const maxOtH = Math.max(80, Math.round((data.sandbox_params?.monthly_ot_cap_h || 96) * 1.5));
  const maxSubQty = Math.max(6000, Math.ceil((rawShortage * 1.2) / 500) * 500);
  const otRate = data.cost_params?.overtime_cost_per_hour ?? 1240;
  const subRate = data.cost_params?.subcontract_cost_per_unit ?? 40;
  const otdAnchor = data.sandbox_params?.hist_otd_anchor ?? 95;

  const sbOtGain = Math.round(sbOtHours * bnRate);
  const sbTotalCap = baseCap + sbOtGain + sbSubQty;
  const sbGap = Math.round(sbTotalCap - baseDem);
  const sbOtCostWan = Math.round(((sbOtHours * otRate) / 10000) * 100) / 100;
  const sbSubCostWan = Math.round(((sbSubQty * subRate) / 10000) * 100) / 100;
  const sbTotalCostWan = Math.round((sbOtCostWan + sbSubCostWan) * 10) / 10;
  const sbCovPct = baseDem > 0 ? Math.min(100, Math.round((sbTotalCap / baseDem) * 1000) / 10) : 100;
  const sbOtd = baseDem > 0 ? Math.round(Math.max(40, Math.min(99, otdAnchor * Math.min(1, sbTotalCap / baseDem))) * 10) / 10 : otdAnchor;

  const cleanLineText = (t: string) =>
    (t || '').replace(/\bL\d+\s*/g, '').replace(/\bOTD\b/gi, '准时率');

  const matQ = matSearch.trim().toLowerCase();
  const filteredProcItems = (proc?.items || []).filter((p) => {
    if (onlyRiskMat && p.urgency !== '紧急催料' && p.urgency !== '本周必下') return false;
    if (!matQ) return true;
    return p.material_name.toLowerCase().includes(matQ) || p.supplier.toLowerCase().includes(matQ);
  });
  const filteredMatItems = (mat?.materials || []).filter((m) => {
    if (onlyRiskMat && m.plan_week_gap <= 0 && m.jan_gap <= 0) return false;
    if (!matQ) return true;
    return m.material_name.toLowerCase().includes(matQ) || m.supplier.toLowerCase().includes(matQ);
  });
  const filteredFgItems = (mat?.finished_goods || []).filter((fg) => {
    if (onlyRiskMat && fg.fefo_status !== '临期风险' && fg.status !== '不足1周') return false;
    if (!matQ) return true;
    return fg.sku_name.toLowerCase().includes(matQ) || fg.category.toLowerCase().includes(matQ);
  });

  return (
    <div>
      <div className="page-head">
        <div>
          <h1 style={{ display: 'flex', alignItems: 'center' }}>
            产销协同与采购齐套
            <InfoTip
              title="产销协同工作台"
              text="对比月度需求与有效产能，评估加班、外协等平衡方案，核对物料齐套并下发生产补产工单。"
            />
          </h1>
        </div>
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
          <select
            className="ctx-select tnum"
            value={version || meta?.enterprise.active_version || 'v1.0'}
            onChange={(e) => setVersion(e.target.value)}
            title="选择预测版本"
          >
            {(meta?.versions?.length ? meta.versions : [{ version: 'v1.0', status: '已发布' }]).map((v) => (
              <option key={v.version} value={v.version}>
                版本 {v.version}
              </option>
            ))}
          </select>
          <select className="ctx-select" value={focusMonth || data.focus_month} onChange={(e) => setFocusMonth(e.target.value)}>
            {(data.available_months?.length ? data.available_months : data.monthly_balance.map((m) => m.month)).map((m) => (
              <option key={m} value={m}>
                聚焦月份：{m}
              </option>
            ))}
          </select>
          <a href={exportDownloadUrl('sop', factory, version)} className="btn btn-sm" style={{ textDecoration: 'none' }}>
            导出产销平衡 Excel
          </a>
          <button className="btn btn-sm btn-primary" onClick={() => setBriefingOpen(true)}>
            生成产销会简报 (Word)
          </button>
          <button className="btn btn-sm btn-soft" onClick={() => askAiWith('1月产销缺口有多大？哪个方案最好？')}>
            方案对比解读
          </button>
        </div>
      </div>
      <SopBriefingModal open={briefingOpen} onClose={() => setBriefingOpen(false)} focusMonth={focusMonth || data.focus_month} />

      {msg && <div className="banner banner-ok">{msg}</div>}

      <div className="tabs">
        <button className={`tab-btn ${tab === 'balance' ? 'active' : ''}`} onClick={() => setTab('balance')}>
          产销平衡与沙盘
        </button>
        <button className={`tab-btn ${tab === 'materials' ? 'active' : ''}`} onClick={() => setTab('materials')}>
          采购催料与齐套
          {(proc?.urgent_count || 0) > 0 && (
            <span className="pill pill-risk" style={{ marginLeft: 6 }}>
              {proc?.urgent_count} 紧急催料
            </span>
          )}
        </button>
        <button className={`tab-btn ${tab === 'mps' ? 'active' : ''}`} onClick={() => setTab('mps')}>
          补产工单下发 ({mps?.total_suggested_orders || 0})
        </button>
      </div>

      {tab === 'balance' ? (
        <>
          <div className="kpi-grid-4">
            <div className="kpi-card">
              <div className="kpi-label">
                <span style={{ display: 'inline-flex', alignItems: 'center' }}>
                  {focusMonth} 需求合计
                  <InfoTip text="与需求预测页面当前生效版本的周度预测实时同源汇总。" />
                </span>
              </div>
              <div className="kpi-value">{fmtNum(data.kpis.focus_demand)} 件</div>
              <div className="kpi-meta">生效版本实时联动</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">
                <span style={{ display: 'inline-flex', alignItems: 'center' }}>
                  {focusMonth} 有效产能
                  <InfoTip text="按各产线当月可用工时、标准产出节拍与综合有效产出率折算得出。" />
                </span>
              </div>
              <div className="kpi-value">{fmtNum(Math.round(data.kpis.focus_capacity), 0)} 件</div>
              <div className="kpi-meta">全厂月度可产出上限</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">
                <span style={{ display: 'inline-flex', alignItems: 'center' }}>
                  {focusMonth} 供需差额
                  <InfoTip text="负数表示产能不足（供不应求），正数表示产能富余。" />
                </span>
              </div>
              <div className="kpi-value" style={{ color: data.kpis.focus_gap < 0 ? 'var(--risk)' : 'var(--ok)' }}>
                {data.kpis.focus_gap >= 0 ? `+${fmtNum(Math.round(data.kpis.focus_gap), 0)}` : fmtNum(Math.round(data.kpis.focus_gap), 0)} 件
              </div>
              <div className="kpi-meta">当前策略：{data.selected_scene.replace(/^S\d+\s*/i, '')}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">
                <span style={{ display: 'inline-flex', alignItems: 'center' }}>
                  核心瓶颈产线
                  <InfoTip text="当月粗能力负荷最高、最先触达产能上限的产线。" />
                </span>
              </div>
              <div className="kpi-value">{stripLinePrefix(data.kpis.bottleneck_line)}</div>
              <div className="kpi-meta">负荷率 {data.kpis.bottleneck_load_pct}%</div>
            </div>
          </div>

          <div className="grid-12">
            <div className="card col-7">
              <div className="card-head">
                <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                  月度供需平衡
                  <InfoTip text={`对比各月预测需求总量与有效产能上限，点击任意月份柱子可切换右侧产线负荷聚焦（当前聚焦 ${focusMonth || data.focus_month}）。`} />
                </h3>
                <div className="seg-group" title="切换月度供需展示视图">
                  <button className={`seg-btn ${balanceView === 'chart' ? 'active' : ''}`} onClick={() => setBalanceView('chart')}>
                    对比柱图
                  </button>
                  <button className={`seg-btn ${balanceView === 'table' ? 'active' : ''}`} onClick={() => setBalanceView('table')}>
                    数据明细表
                  </button>
                </div>
              </div>
              {balanceView === 'chart' ? (
                <>
                  <ChartLegendBar
                    unitNote="件 / 月"
                    items={[
                      { label: '月度预测需求', color: '#6d28d9', kind: 'bar' },
                      { label: '月度有效产能', color: '#10b981', kind: 'bar' },
                    ]}
                  />
                  <div style={{ height: 248 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart
                        data={data.monthly_balance}
                        margin={{ top: 22, right: 16, left: 6, bottom: 4 }}
                        barGap={6}
                        onClick={(state) => {
                          if (state?.activeLabel) setFocusMonth(String(state.activeLabel));
                        }}
                      >
                        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                        <XAxis dataKey="month" tick={{ fontSize: 12, fill: '#334155', fontWeight: 600 }} tickLine={false} axisLine={{ stroke: '#cbd5e1' }} />
                        <YAxis
                          domain={[0, (m: number) => niceAxisUpper(m)]}
                          tick={{ fontSize: 11, fill: '#475569' }}
                          tickFormatter={(v: number) => formatQtyAxis(v)}
                          tickLine={false}
                          axisLine={false}
                          width={52}
                          label={{ value: '件/月', position: 'top', offset: 10, fontSize: 11, fill: '#64748b' }}
                        />
                        <Tooltip
                          content={({ active, payload }) => {
                            if (!active || !payload || !payload.length) return null;
                            const m = payload[0]?.payload as SopOverview['monthly_balance'][number] | undefined;
                            if (!m) return null;
                            const isShort = m.gap_qty < 0;
                            return (
                              <ChartTooltipCard
                                title={`${m.month} 月度供需`}
                                badge={m.status}
                                badgeTone={m.status === '产能充足' ? 'ok' : 'risk'}
                                rows={[
                                  { label: '月预测需求总量', value: `${fmtNum(m.demand_qty, 0)} 件`, color: '#6d28d9', bold: true },
                                  { label: '月有效产能上限', value: `${fmtNum(m.capacity_qty, 0)} 件`, color: '#10b981' },
                                ]}
                                footer={
                                  isShort
                                    ? `供需缺口 ${fmtNum(m.gap_qty, 0)} 件（缺口率 ${Math.abs(m.gap_rate_pct)}%）`
                                    : `产能富余 +${fmtNum(m.gap_qty, 0)} 件`
                                }
                                footerTone={isShort ? 'risk' : 'ok'}
                              />
                            );
                          }}
                        />
                        <Bar isAnimationActive={false} dataKey="demand_qty" name="月预测需求" fill="#6d28d9" radius={[5, 5, 0, 0]} maxBarSize={36} style={{ cursor: 'pointer' }}>
                          <LabelList
                            dataKey="demand_qty"
                            position="top"
                            formatter={(v: number) => (v != null ? formatCompactQty(v) : '')}
                            style={{ fontSize: 10.5, fontWeight: 600, fill: '#4c1d95' }}
                          />
                        </Bar>
                        <Bar isAnimationActive={false} dataKey="capacity_qty" name="月有效产能" fill="#10b981" radius={[5, 5, 0, 0]} maxBarSize={36} style={{ cursor: 'pointer' }}>
                          <LabelList
                            dataKey="capacity_qty"
                            position="top"
                            formatter={(v: number) => (v != null ? formatCompactQty(v) : '')}
                            style={{ fontSize: 10.5, fontWeight: 600, fill: '#047857' }}
                          />
                        </Bar>
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </>
              ) : (
                <div className="tbl-wrap">
                  <table className="tbl">
                    <thead>
                      <tr>
                        <th>月份</th>
                        <th className="num">需求合计（件）</th>
                        <th className="num">有效产能（件）</th>
                        <th className="num">供需差额（件）</th>
                        <th>状态</th>
                      </tr>
                    </thead>
                    <tbody>
                      {data.monthly_balance.map((m) => (
                        <tr
                          key={m.month}
                          className={m.month === (focusMonth || data.focus_month) ? 'selected' : ''}
                          title={m.note}
                          style={{ cursor: 'pointer' }}
                          onClick={() => setFocusMonth(m.month)}
                        >
                          <td style={{ fontWeight: 700 }}>{m.month}</td>
                          <td className="num tnum">{fmtNum(m.demand_qty)}</td>
                          <td className="num tnum">{fmtNum(m.capacity_qty, 1)}</td>
                          <td className="num tnum" style={{ fontWeight: 700, color: m.gap_qty < 0 ? 'var(--risk)' : 'var(--ok)' }}>
                            {m.gap_qty >= 0 ? `+${fmtNum(m.gap_qty, 1)}` : fmtNum(m.gap_qty, 1)}
                          </td>
                          <td>
                            <span className={`pill ${m.status === '产能充足' ? 'pill-ok' : m.status === '轻微缺口' ? 'pill-warn' : 'pill-risk'}`}>
                              {m.status}
                            </span>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>

            <div className="card col-5">
              <div className="card-head">
                <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                  {focusMonth || data.focus_month} 分品类产线负荷
                  <InfoTip
                    title="负荷率说明"
                    text="按当月品类需求件数占对应产线有效产能的比例计算：≤95% 充裕（绿），95%~105% 紧平衡（黄），>105% 明显超载（红）。悬停各条进度可查看具体件数。"
                  />
                </h3>
              </div>
              <div style={{ marginBottom: 4 }}>
                {data.rccp_focus.map((r) => (
                  <div
                    key={r.category}
                    className="bar-row"
                    title={`${stripLinePrefix(r.line_name, r.line_code)}（${r.category}）：需求 ${fmtNum(r.demand_qty, 0)} 件 / 有效产能 ${fmtNum(r.capacity_qty, 0)} 件，差额 ${r.gap_qty >= 0 ? '+' : ''}${fmtNum(r.gap_qty, 0)} 件`}
                  >
                    <span className="bar-label">{stripLinePrefix(r.line_name, r.line_code)} · {r.category}</span>
                    <div className="bar-track">
                      <div
                        className="bar-fill"
                        style={{
                          width: `${Math.min(100, r.load_pct)}%`,
                          background: r.load_pct > 105 ? 'var(--risk)' : r.load_pct > 95 ? 'var(--warn)' : 'var(--ok)',
                        }}
                      />
                    </div>
                    <span className="bar-val" style={{ color: r.load_pct > 100 ? 'var(--risk)' : undefined }}>
                      {r.load_pct}%
                    </span>
                  </div>
                ))}
              </div>
            </div>

            {/* 产销平衡方案对比与微调 */}
            <div className="card col-12">
              <div className="card-head">
                <div>
                  <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                    产销缺口应对方案（{focusMonth || data.focus_month}）
                    <InfoTip text="直接对比维持现状、安排加班、外协分流、延后交付四种办法的缺口与额外成本；点右上角「微调加班与外协」可自由拖动试算。" />
                  </h3>
                  <div className="card-sub">
                    选中最合适的一套办法后，系统会自动同步到下游智能排产；需要精细算账时可展开滑块微调
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                  <button
                    className={`btn btn-sm ${showSandboxSliders ? 'btn-primary' : 'btn-soft'}`}
                    onClick={() => setShowSandboxSliders((v) => !v)}
                  >
                    {showSandboxSliders ? '收起数字微调' : '微调加班与外协'}
                  </button>
                </div>
              </div>

              {/* 按需展开的同步微调滑块 */}
              {showSandboxSliders && (
              <div
                style={{
                  display: 'grid',
                  gridTemplateColumns: 'minmax(0, 1.35fr) minmax(0, 1fr)',
                  gap: 16,
                  padding: 14,
                  marginBottom: 14,
                  borderRadius: 10,
                  background: '#f8fafc',
                  border: '1px solid #cbd5e1',
                  alignItems: 'center',
                }}
              >
                <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                  <div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5, marginBottom: 4 }}>
                      <span style={{ fontWeight: 600, color: '#0f172a' }}>
                        {stripLinePrefix(data.kpis.bottleneck_line)} 加班扩能
                      </span>
                      <span className="tnum" style={{ color: '#2563eb', fontWeight: 700 }}>
                        {sbOtHours} 小时（+{fmtNum(sbOtGain)} 件 · ¥{sbOtCostWan.toFixed(1)} 万）
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={maxOtH}
                      step={4}
                      value={sbOtHours}
                      onChange={(e) => setSbOtHours(Number(e.target.value))}
                      style={{ width: '100%', accentColor: '#2563eb', cursor: 'pointer' }}
                    />
                  </div>
                  <div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12.5, marginBottom: 4 }}>
                      <span style={{ fontWeight: 600, color: '#0f172a' }}>瓶颈工序外协分流</span>
                      <span className="tnum" style={{ color: '#6d28d9', fontWeight: 700 }}>
                        {fmtNum(sbSubQty)} 件（¥{sbSubCostWan.toFixed(1)} 万）
                      </span>
                    </div>
                    <input
                      type="range"
                      min={0}
                      max={maxSubQty}
                      step={200}
                      value={sbSubQty}
                      onChange={(e) => setSbSubQty(Number(e.target.value))}
                      style={{ width: '100%', accentColor: '#6d28d9', cursor: 'pointer' }}
                    />
                  </div>
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 8 }}>
                    <div style={{ background: '#ffffff', border: '1px solid #e2e8f0', borderRadius: 8, padding: '8px 10px' }}>
                      <div style={{ fontSize: 11, color: '#64748b' }}>试算后缺口</div>
                      <div className="tnum" style={{ fontSize: 15, fontWeight: 700, color: sbGap < 0 ? 'var(--risk)' : 'var(--ok)', marginTop: 2, whiteSpace: 'nowrap' }}>
                        {sbGap >= 0 ? `+${fmtNum(sbGap)}` : fmtNum(sbGap)} 件
                      </div>
                    </div>
                    <div style={{ background: '#ffffff', border: '1px solid #e2e8f0', borderRadius: 8, padding: '8px 10px' }}>
                      <div style={{ fontSize: 11, color: '#64748b' }}>预计多花成本</div>
                      <div className="tnum" style={{ fontSize: 15, fontWeight: 700, color: '#0f172a', marginTop: 2 }}>
                        ¥{sbTotalCostWan.toFixed(1)} 万
                      </div>
                    </div>
                    <div style={{ background: '#ffffff', border: '1px solid #e2e8f0', borderRadius: 8, padding: '8px 10px' }}>
                      <div style={{ fontSize: 11, color: '#64748b' }}>预计交付准时率</div>
                      <div className="tnum" style={{ fontSize: 15, fontWeight: 700, color: sbOtd >= 92 ? 'var(--ok)' : 'var(--warn)', marginTop: 2 }}>
                        {sbOtd}%
                      </div>
                    </div>
                  </div>
                  <div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', fontSize: 11, color: '#64748b', marginBottom: 3 }}>
                      <span>需求覆盖进度</span>
                      <span className="tnum" style={{ fontWeight: 600, color: sbCovPct >= 100 ? '#047857' : '#0f172a' }}>
                        {sbCovPct}%（{fmtNum(sbTotalCap, 0)} / {fmtNum(baseDem, 0)} 件）
                      </span>
                    </div>
                    <div style={{ height: 7, background: '#e2e8f0', borderRadius: 999, overflow: 'hidden' }}>
                      <div
                        style={{
                          width: `${Math.min(100, sbCovPct)}%`,
                          height: '100%',
                          background: sbCovPct >= 100 ? '#10b981' : '#2563eb',
                          transition: 'width 0.12s ease',
                        }}
                      />
                    </div>
                  </div>
                </div>
              </div>
              )}

              <div className="kpi-grid-4" style={{ marginBottom: 0 }}>
                {data.scenarios.map((s) => {
                  const cleanTitle = s.scenario_name.replace(/^S\d+\s*/i, '');
                  const cleanDesc = cleanLineText(s.description);
                  const cleanConclusion = cleanLineText(s.conclusion);
                  const roundedGap = Math.round(s.gap_qty);
                  return (
                  <div
                    key={s.scenario_name}
                    className="card"
                    style={{
                      borderColor: s.is_selected ? 'var(--brand)' : undefined,
                      boxShadow: s.is_selected ? '0 0 0 2px #bfdbfe' : undefined,
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                      <strong style={{ color: 'var(--ink)' }}>{cleanTitle}</strong>
                      {s.is_recommended && <span className="pill pill-brand">推荐</span>}
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--muted)', marginBottom: 10 }}>{cleanDesc}</div>
                    <div style={{ display: 'grid', gridTemplateColumns: '1fr auto', gap: 5, fontSize: 12, marginBottom: 10 }}>
                      <span style={{ color: 'var(--muted)' }}>产销缺口</span>
                      <strong className="tnum" style={{ color: roundedGap < 0 ? 'var(--risk)' : 'var(--ok)' }}>
                        {roundedGap >= 0 ? `+${fmtNum(roundedGap, 0)}` : fmtNum(roundedGap, 0)} 件
                      </strong>
                      <span style={{ color: 'var(--muted)' }}>预计多花成本</span>
                      <strong className="tnum">¥{s.extra_cost_wan} 万</strong>
                      <span style={{ color: 'var(--muted)' }}>预计准时率</span>
                      <strong className="tnum">{s.est_otd_pct}%</strong>
                    </div>
                    <div style={{ fontSize: 11.5, color: 'var(--muted)', marginBottom: 10 }}>{cleanConclusion}</div>
                    <button
                      className={`btn btn-sm ${s.is_selected ? 'btn-primary' : ''}`}
                      style={{ width: '100%', justifyContent: 'center' }}
                      onClick={() => void selectScenario(s.scenario_name)}
                    >
                      {s.is_selected ? '✓ 当前正在执行' : '采用这个方案'}
                    </button>
                  </div>
                  );
                })}
              </div>
            </div>

            {/* AI 处置建议 */}
            <div className="card col-12">
              <div className="card-head">
                <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                  产销与锁料处置建议
                  <InfoTip text="点击采纳后将自动记录进审计台账并同步生效。" />
                </h3>
              </div>
              <div className="list-stack">
                {data.advices.map((a) => (
                  <div key={a.advice_id} className="list-item">
                    <div>
                      <div style={{ fontWeight: 700, color: 'var(--ink)' }}>{cleanLineText(a.title)}</div>
                      <div style={{ fontSize: 12, color: 'var(--muted)' }}>
                        {cleanLineText(a.detail)} · 收益：<strong>{a.gain_text}</strong> · 成本：{a.cost_text}
                      </div>
                    </div>
                    {a.status === '已采纳' ? (
                      <span className="pill pill-ok">✓ 已采纳</span>
                    ) : (
                      <button className="btn btn-sm btn-primary" onClick={() => void adoptAdvice(a.advice_id)}>
                        采纳建议
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </div>
          </div>
        </>
      ) : tab === 'mps' ? (
        <div className="grid-12">
          <div className="card col-12">
            <div className="card-head">
              <div>
                <h3 className="card-title">
                  产销缺口转生产计划
                  <InfoTip text="净补产量 = 未来周预测 + 安全库存 − 现有库存 − 在途库存 − 已有工单（按 50 件标准批量向上取整），下发后直接进入智能排产。" />
                </h3>
                <div className="card-sub">
                  根据未来需求、现有库存与在制工单自动算出需要补产的工单，一键下发到智能排产
                </div>
              </div>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <select className="ctx-select" value={mpsWeeks} onChange={(e) => setMpsWeeks(Number(e.target.value))}>
                  <option value={1}>补产视野：未来 1 周</option>
                  <option value={2}>补产视野：未来 2 周</option>
                </select>
                <button
                  className="btn btn-primary"
                  disabled={committingMps || !selectedMpsSkus.length}
                  onClick={() => void commitMpsOrders()}
                >
                  {committingMps ? '下发重排中...' : `确认下发所选 ${selectedMpsSkus.length} 张工单去排产`}
                </button>
                <button className="btn btn-soft" onClick={() => navigate('/aps')}>
                  前往智能排产 →
                </button>
              </div>
            </div>

            {mps && (
              <>
                <div className="kpi-grid-4" style={{ marginBottom: 14 }}>
                  <div className="kpi-card">
                    <div className="kpi-label"><span>建议补产工单</span></div>
                    <div className="kpi-value">{mps.total_suggested_orders} 张</div>
                    <div className="kpi-meta">覆盖周次：{mps.target_weeks.join(', ')}</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label"><span>建议补产总量</span></div>
                    <div className="kpi-value">{fmtNum(mps.total_suggested_qty)} 件</div>
                    <div className="kpi-meta">预测版本 {mps.version}</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label"><span>预计产线耗时</span></div>
                    <div className="kpi-value">{mps.total_est_hours} h</div>
                    <div className="kpi-meta">建议交期：{mps.due_date}</div>
                  </div>
                  <div className="kpi-card">
                    <div className="kpi-label"><span>物料齐套预检</span></div>
                    <div className="kpi-value">
                      {mps.kitting_ready_count} 可排 / <span style={{ color: 'var(--risk)' }}>{mps.shortage_count} 缺料</span>
                    </div>
                    <div className="kpi-meta">缺料工单进入排产后将自动安全拦截保护</div>
                  </div>
                </div>

                {mps.items.length === 0 ? (
                  <div className="banner banner-ok">
                    当前预测版本与视野下，现有成品库存与在制工单已完全覆盖净需求，暂无须新增的补产工单。
                  </div>
                ) : (
                  <div className="tbl-wrap">
                    <table className="tbl">
                      <thead>
                        <tr>
                          <th>选择</th>
                          <th>商品</th>
                          <th>产线</th>
                          <th className="num">周预测</th>
                          <th className="num">在库+在途</th>
                          <th className="num">安全库存</th>
                          <th className="num">已有工单</th>
                          <th className="num">净缺口</th>
                          <th className="num">建议工单量</th>
                          <th className="num">工时(h)</th>
                          <th>物料齐套</th>
                        </tr>
                      </thead>
                      <tbody>
                        {mps.items.map((it) => (
                          <tr key={it.sku_id}>
                            <td>
                              <input
                                type="checkbox"
                                checked={selectedMpsSkus.includes(it.sku_id)}
                                onChange={() => toggleMpsSku(it.sku_id)}
                              />
                            </td>
                            <td style={{ fontWeight: 700 }} title={`商品编号：${it.sku_id}`}>
                              {it.sku_name}
                            </td>
                            <td title={`产线编码：${it.line_code}`}>{stripLinePrefix(it.line_name || it.line_code)}</td>
                            <td className="num">{fmtNum(it.forecast_qty)}</td>
                            <td className="num">{fmtNum(it.on_hand + it.in_transit)}</td>
                            <td className="num">{fmtNum(it.safety_stock)}</td>
                            <td className="num">{fmtNum(it.existing_mo_qty)}</td>
                            <td className="num" style={{ color: 'var(--warn)', fontWeight: 700 }}>{fmtNum(it.net_gap)}</td>
                            <td className="num" style={{ color: 'var(--brand)', fontWeight: 700 }}>
                              {fmtNum(it.suggested_qty)} {it.unit}
                            </td>
                            <td className="num">{it.est_hours}</td>
                            <td>
                              <span
                                className={`pill ${
                                  it.kitting_status === '齐套'
                                    ? 'pill-ok'
                                    : it.kitting_status === '缺料'
                                      ? 'pill-risk'
                                      : 'pill-warn'
                                }`}
                                title={it.shortage_detail || '齐套'}
                              >
                                {it.kitting_status}
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </>
            )}
          </div>
        </div>
      ) : (
        <div className="grid-12">
          <div className="card col-12" style={{ padding: '10px 14px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <input
                type="text"
                className="text-input"
                style={{ width: 220, padding: '5px 10px', fontSize: 12.5 }}
                placeholder="搜物料、商品或供应商…"
                value={matSearch}
                onChange={(e) => setMatSearch(e.target.value)}
              />
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, fontSize: 12.5, cursor: 'pointer', color: 'var(--ink)' }}>
                <input type="checkbox" checked={onlyRiskMat} onChange={(e) => setOnlyRiskMat(e.target.checked)} />
                只看缺料 / 临期风险
              </label>
            </div>
            <span style={{ fontSize: 12, color: 'var(--muted)' }}>
              催料单 {filteredProcItems.length} 项 · 原料台账 {filteredMatItems.length} 种
            </span>
          </div>

          {/* 红标紧急采购催料单置顶 */}
          <div className="card col-12" style={{ borderColor: '#fecaca', background: '#fffafa' }}>
            <div className="card-head">
              <div>
                <h3 className="card-title">
                  采购紧急请购与催料单（{filteredProcItems.length} 项 · 紧急催料 {proc?.urgent_count ?? 0} 项）
                </h3>
                <div className="card-sub">
                  按物料净缺口、安全库存、供应商交货周期与最低起订量自动倒推最晚下单日，红标项建议今日立即联系供应商
                </div>
              </div>
              <a
                href={exportDownloadUrl('procurement', factory, version)}
                className="btn btn-primary btn-sm"
                style={{ textDecoration: 'none' }}
              >
                导出采购请购单 Excel
              </a>
            </div>
            <div className="tbl-wrap" style={{ maxHeight: 300, overflowY: 'auto' }}>
              <table className="tbl">
                <thead>
                  <tr>
                    <th>紧急程度</th>
                    <th>物料名称</th>
                    <th>供应商</th>
                    <th className="num">净缺口</th>
                    <th className="num">最低起订量</th>
                    <th className="num">建议采购量</th>
                    <th>最晚下单日</th>
                    <th>采购建议</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredProcItems.map((p) => (
                    <tr key={p.req_id} title={`单号：${p.req_id} · 物料编码：${p.material_id}`}>
                      <td>
                        <span className={`pill ${p.urgency === '紧急催料' ? 'pill-risk' : p.urgency === '本周必下' ? 'pill-warn' : 'pill-brand'}`}>
                          {p.urgency}
                        </span>
                      </td>
                      <td style={{ fontWeight: 600 }}>{p.material_name}</td>
                      <td>{p.supplier} ({p.lead_time_days}天)</td>
                      <td className="num">{fmtNum(p.net_shortage, 1)} {p.unit}</td>
                      <td className="num">{fmtNum(p.moq)}</td>
                      <td className="num" style={{ fontWeight: 700, color: 'var(--brand)' }}>
                        {fmtNum(p.suggested_order_qty)} {p.unit}
                      </td>
                      <td className="tnum" style={{ fontWeight: 700, color: p.urgency === '紧急催料' ? 'var(--risk)' : undefined }}>
                        {p.latest_order_date}
                      </td>
                      <td style={{ fontSize: 11.5, color: 'var(--muted)' }}>{p.advice}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card col-12">
            <div className="card-head">
              <h3 className="card-title">
                本周工单齐套判定（按交期顺序分配）
                <InfoTip text="单种原料/包材最大缺口超过 20% 时判为缺料，系统将自动拦截不进排产，避免产线停工待料。" />
              </h3>
              <span className="card-sub">缺料工单将自动拦在待排区，待采购到料后解锁</span>
            </div>
            <div className="tbl-wrap" style={{ maxHeight: 300, overflowY: 'auto' }}>
              <table className="tbl">
                <thead>
                  <tr>
                    <th>商品</th>
                    <th>产线</th>
                    <th>交期</th>
                    <th className="num">计划量</th>
                    <th>齐套状态</th>
                    <th>缺料说明</th>
                  </tr>
                </thead>
                <tbody>
                  {(mat?.work_order_kitting || []).map((w) => {
                    const matchedLine = data.rccp_focus.find((r) => r.line_code === w.line_code);
                    const lineLabel = stripLinePrefix(matchedLine?.line_name, w.line_code);
                    return (
                    <tr key={w.mo_id} title={`工单号：${w.mo_id}`}>
                      <td style={{ fontWeight: 700, color: 'var(--ink)' }}>{w.sku_name}</td>
                      <td>{lineLabel}</td>
                      <td>{w.due_date}</td>
                      <td className="num">{fmtNum(w.plan_qty)}</td>
                      <td>
                        <span className={`pill ${w.kitting_status === '齐套' ? 'pill-ok' : w.kitting_status === '缺料' ? 'pill-risk' : 'pill-warn'}`}>
                          {w.kitting_status}
                        </span>
                      </td>
                      <td style={{ fontSize: 11.5, color: 'var(--muted)' }}>{w.shortage_detail}</td>
                    </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card col-12">
            <div className="card-head">
              <div>
                <h3 className="card-title">成品库存周转与保质期预警（{mat?.finished_goods.length ?? 0} 款商品）</h3>
                <div className="card-sub">
                  库存可售天数超过保质期 60% 自动标记为「临期风险」，补产批量自动按保质期上限防呆
                </div>
              </div>
              {(mat?.fefo_warning_count || 0) > 0 && (
                <span className="pill pill-risk">临期风险 {mat?.fefo_warning_count} 款</span>
              )}
            </div>
            <div className="tbl-wrap" style={{ maxHeight: 300, overflowY: 'auto' }}>
              <table className="tbl">
                <thead>
                  <tr>
                    <th>商品</th>
                    <th className="num">现有库存</th>
                    <th className="num">周均需求</th>
                    <th className="num">可售天数</th>
                    <th className="num">保质期(天)</th>
                    <th className="num">效期占用%</th>
                    <th>保质期状态</th>
                    <th>库存状态</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredFgItems.map((fg) => (
                    <tr key={fg.sku_id}>
                      <td style={{ fontWeight: 600 }}>{fg.sku_name}</td>
                      <td className="num">{fmtNum(fg.on_hand)}</td>
                      <td className="num">{fmtNum(fg.avg_wk_demand)}</td>
                      <td className="num" style={{ fontWeight: 700 }}>{fg.coverage_days} 天</td>
                      <td className="num">{fg.shelf_life_days ?? 180} 天</td>
                      <td className="num" style={{ color: (fg.life_usage_pct ?? 0) >= 60 ? 'var(--risk)' : undefined, fontWeight: 600 }}>
                        {fg.life_usage_pct ?? 0}%
                      </td>
                      <td>
                        <span className={`pill ${fg.fefo_status === '临期风险' ? 'pill-risk' : fg.fefo_status === '效期关注' ? 'pill-warn' : 'pill-ok'}`}>
                          {fg.fefo_status || '效期安全'}
                        </span>
                      </td>
                      <td>
                        <span className={`pill ${fg.status === '充足' ? 'pill-ok' : fg.status === '不足1周' ? 'pill-risk' : 'pill-warn'}`}>
                          {fg.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card col-12">
            <div className="card-head">
              <h3 className="card-title">全量原料/包材库存台账（{mat?.materials.length ?? 0} 种物料）</h3>
              <span className="card-sub">按产品配方自动展开需求，对比现有与在途余量</span>
            </div>
            <div className="tbl-wrap" style={{ maxHeight: 320, overflowY: 'auto' }}>
              <table className="tbl">
                <thead>
                  <tr>
                    <th>物料名称</th>
                    <th>供应商</th>
                    <th className="num">现有库存</th>
                    <th className="num">在途</th>
                    <th>到货日</th>
                    <th className="num">本周需求</th>
                    <th className="num">本周缺口</th>
                    <th className="num">峰值月需求</th>
                    <th className="num">峰值月缺口</th>
                    <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredMatItems.map((m) => (
                    <tr key={m.material_id} title={`物料编号：${m.material_id}`}>
                      <td style={{ fontWeight: 700, color: 'var(--ink)' }}>{m.material_name}</td>
                      <td>{m.supplier}</td>
                      <td className="num">{fmtNum(m.on_hand)} {m.unit}</td>
                      <td className="num">{fmtNum(m.in_transit)}</td>
                      <td>{m.eta_date}</td>
                      <td className="num">{fmtNum(m.plan_week_demand, 1)}</td>
                      <td className="num" style={{ color: m.plan_week_gap > 0 ? 'var(--risk)' : undefined, fontWeight: 700 }}>
                        {fmtNum(m.plan_week_gap, 1)}
                      </td>
                      <td className="num">{fmtNum(m.jan_demand, 1)}</td>
                      <td className="num">{fmtNum(m.jan_gap, 1)}</td>
                      <td>
                        <span className={`pill ${m.status === '充足' ? 'pill-ok' : m.status === '缺料' ? 'pill-risk' : 'pill-warn'}`}>
                          {m.status}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
