import { createPortal } from 'react-dom';
import { useCallback, useEffect, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { apiGet, fmtNum } from '../api/client';
import { useAppContext, useTerminology, useUnitConfig } from '../store/AppContext';

interface RollingPkSide {
  overtime_cost_yuan: number;
  changeover_cost_yuan: number;
  subcontract_cost_yuan: number;
  holding_cost_yuan: number;
  scrap_expiry_cost_yuan: number;
  stockout_penalty_yuan: number;
  total_cost_yuan: number;
  otif_pct: number;
  stockout_qty: number;
  changeover_hours: number;
  overtime_hours: number;
  churn_rate_pct: number;
  freeze_violations: number;
  alt_line_offload_qty: number;
  prebuild_qty: number;
  expired_qty: number;
  scrap_qty: number;
  shipped_qty: number;
  demand_qty: number;
}

interface RollingPkWeek {
  week_label: string;
  week_start: string;
  demand_qty: number;
  legacy_cost_yuan: number;
  smart_cost_yuan: number;
  legacy_end_inv: number;
  smart_end_inv: number;
  legacy_otif_pct: number;
  smart_otif_pct: number;
  legacy_stockout_qty: number;
  smart_stockout_qty: number;
  alt_offload_qty: number;
  prebuild_qty: number;
}

interface ShockEvent {
  week: string;
  type: string;
  type_label: string;
  target: string;
  detail: string;
  impact_value: number;
}

interface RollingPkResponse {
  is_blank: boolean;
  factory: string;
  weeks: number;
  seed: number;
  industry_pack_id: string;
  industry_label: string;
  uom: string;
  cap_lot_lifecycle: boolean;
  changeover_label: string;
  params: {
    demand_noise_pct: number;
    scrap_rate_pct: number;
    breakdown_prob: number;
    late_material_prob: number;
    urgent_order_prob: number;
  };
  conservation_verified: boolean;
  max_conservation_drift: number;
  legacy: RollingPkSide;
  smart: RollingPkSide;
  delta: {
    net_cash_saved_yuan: number;
    cost_reduction_pct: number;
    otif_gain_pp: number;
    churn_reduction_pp: number;
    changeover_hours_saved: number;
    stockout_qty_reduced: number;
  };
  weekly_series: RollingPkWeek[];
  shock_log: ShockEvent[];
  verdict: string;
}

export default function RollingShadowPkModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { factory } = useAppContext();
  const { baseUom } = useUnitConfig();
  const _t = useTerminology();
  const [noisePct, setNoisePct] = useState(15);
  const [scrapPct, setScrapPct] = useState(2);
  const [bdProb, setBdProb] = useState(0.12);
  const [seed, setSeed] = useState(42);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [data, setData] = useState<RollingPkResponse | null>(null);

  const runSim = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await apiGet<RollingPkResponse>('/simulation/rolling-pk', {
        factory,
        weeks: 8,
        seed,
        demand_noise_pct: noisePct,
        scrap_rate_pct: scrapPct,
        breakdown_prob: bdProb,
        late_material_prob: 0.1,
        urgent_order_prob: 0.25,
      });
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : '滚动仿真执行失败');
    } finally {
      setLoading(false);
    }
  }, [factory, seed, noisePct, scrapPct, bdProb]);

  useEffect(() => {
    if (open) {
      void runSim();
    }
  }, [open, runSim]);

  if (!open) return null;

  const uom = data?.uom || baseUom;
  const changeoverLbl = data?.changeover_label || _t('changeover_short_label', '换线/CIP');
  const hasShelfLife = data?.cap_lot_lifecycle ?? true;

  const costRows: Array<{ label: string; leg: number; smt: number }> = data
    ? [
        { label: '加班人工费', leg: data.legacy.overtime_cost_yuan, smt: data.smart.overtime_cost_yuan },
        { label: `${changeoverLbl} 停机损耗`, leg: data.legacy.changeover_cost_yuan, smt: data.smart.changeover_cost_yuan },
        { label: '应急委外溢价', leg: data.legacy.subcontract_cost_yuan, smt: data.smart.subcontract_cost_yuan },
        { label: '库存持有成本', leg: data.legacy.holding_cost_yuan, smt: data.smart.holding_cost_yuan },
        { label: hasShelfLife ? '废品与临期损耗' : '工艺废品损耗', leg: data.legacy.scrap_expiry_cost_yuan, smt: data.smart.scrap_expiry_cost_yuan },
        { label: '缺货违约与折损', leg: data.legacy.stockout_penalty_yuan, smt: data.smart.stockout_penalty_yuan },
      ]
    : [];

  return createPortal(
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="8周滚动仿真与影子模式PK"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="modal-card"
        style={{
          width: 'min(1180px, 95vw)',
          maxHeight: '90vh',
          display: 'flex',
          flexDirection: 'column',
          padding: 0,
          overflow: 'hidden',
        }}
      >
        <div
          style={{
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'space-between',
            padding: '14px 20px',
            borderBottom: '1px solid #e2e8f0',
            background: '#f8fafc',
          }}
        >
          <div>
            <div style={{ fontSize: 16, fontWeight: 700, color: '#0f172a', display: 'flex', alignItems: 'center', gap: 8 }}>
              <span>8 周滚动时域虚拟工厂 · 影子模式 PK</span>
              {data && (
                <span
                  className={`pill ${data.conservation_verified ? 'pill-ok' : 'pill-risk'}`}
                  style={{ fontSize: 11 }}
                >
                  {data.conservation_verified
                    ? `物理守恒校验通过（误差 ${data.max_conservation_drift.toFixed(4)}）`
                    : `守恒偏差 ${data.max_conservation_drift.toFixed(4)}`}
                </span>
              )}
              {data?.industry_label && (
                <span className="pill pill-info" style={{ fontSize: 11 }}>
                  {data.industry_label} · {uom}
                </span>
              )}
            </div>
            <div style={{ fontSize: 12, color: '#64748b', marginTop: 2 }}>
              同一组随机扰动（需求波动 / 突发急单 / 设备故障 / 来料延迟 / 废品率）下，并排验证「传统主线排程」vs「本系统」真金白银差距
            </div>
          </div>
          <button type="button" className="btn btn-sm" onClick={onClose}>
            关闭
          </button>
        </div>

        <div style={{ padding: '14px 20px', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div
            style={{
              display: 'flex',
              flexWrap: 'wrap',
              gap: 12,
              alignItems: 'center',
              padding: '10px 12px',
              background: '#f1f5f9',
              borderRadius: 8,
              fontSize: 12,
            }}
          >
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span>需求波动</span>
              <select className="ctx-select ctx-select-sm" value={noisePct} onChange={(e) => setNoisePct(Number(e.target.value))}>
                <option value={10}>±10%</option>
                <option value={15}>±15%</option>
                <option value={25}>±25%</option>
              </select>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span>工艺废品率</span>
              <select className="ctx-select ctx-select-sm" value={scrapPct} onChange={(e) => setScrapPct(Number(e.target.value))}>
                <option value={1}>1%</option>
                <option value={2}>2%</option>
                <option value={5}>5%</option>
              </select>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span>设备故障概率</span>
              <select className="ctx-select ctx-select-sm" value={bdProb} onChange={(e) => setBdProb(Number(e.target.value))}>
                <option value={0.08}>8%（平稳）</option>
                <option value={0.12}>12%（常规）</option>
                <option value={0.2}>20%（高压）</option>
              </select>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span>随机种子</span>
              <select className="ctx-select ctx-select-sm" value={seed} onChange={(e) => setSeed(Number(e.target.value))}>
                <option value={42}>#42 标准场景</option>
                <option value={108}>#108 峰值脉冲</option>
                <option value={2026}>#2026 压力测试</option>
              </select>
            </label>
            <button type="button" className="btn btn-sm btn-primary" disabled={loading} onClick={() => void runSim()}>
              {loading ? '推演计算中…' : '重新滚动推演'}
            </button>
          </div>

          {error && <div className="banner banner-err">{error}</div>}

          {data && (
            <>
              <div
                style={{
                  padding: '9px 14px',
                  background: '#ecfdf5',
                  border: '1px solid #a7f3d0',
                  borderRadius: 8,
                  color: '#065f46',
                  fontSize: 12.5,
                  fontWeight: 500,
                }}
              >
                {data.verdict}
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(5, minmax(0, 1fr))', gap: 10 }}>
                <div className="v136-kpi-card" style={{ padding: '10px 12px' }}>
                  <div className="v136-kpi-label">8 周净省变动成本</div>
                  <div className="v136-kpi-val tnum" style={{ color: data.delta.net_cash_saved_yuan >= 0 ? '#059669' : '#dc2626', fontSize: 20 }}>
                    ¥{fmtNum(data.delta.net_cash_saved_yuan / 10000, 1)} 万
                  </div>
                  <div className="v136-kpi-sub">较传统主线 {data.delta.cost_reduction_pct >= 0 ? `下降 ${data.delta.cost_reduction_pct}%` : `上升 ${Math.abs(data.delta.cost_reduction_pct)}%`}</div>
                </div>
                <div className="v136-kpi-card" style={{ padding: '10px 12px' }}>
                  <div className="v136-kpi-label">准时交付率 OTIF</div>
                  <div className="v136-kpi-val tnum" style={{ fontSize: 20, color: '#0f172a' }}>
                    {data.smart.otif_pct.toFixed(1)}%
                  </div>
                  <div className="v136-kpi-sub">传统 {data.legacy.otif_pct.toFixed(1)}%（{data.delta.otif_gain_pp >= 0 ? `+${data.delta.otif_gain_pp.toFixed(2)}` : data.delta.otif_gain_pp.toFixed(2)} pp）</div>
                </div>
                <div className="v136-kpi-card" style={{ padding: '10px 12px' }}>
                  <div className="v136-kpi-label">排程抖动率 (Churn)</div>
                  <div className="v136-kpi-val tnum" style={{ fontSize: 20, color: data.smart.churn_rate_pct <= 15 ? '#059669' : '#d97706' }}>
                    {data.smart.churn_rate_pct.toFixed(1)}%
                  </div>
                  <div className="v136-kpi-sub">传统 {data.legacy.churn_rate_pct.toFixed(1)}%（降 {data.delta.churn_reduction_pp.toFixed(1)} pp）</div>
                </div>
                <div className="v136-kpi-card" style={{ padding: '10px 12px' }}>
                  <div className="v136-kpi-label">跨线均衡 + 提前备库</div>
                  <div className="v136-kpi-val tnum" style={{ fontSize: 20, color: '#2563eb' }}>
                    {fmtNum(data.smart.alt_line_offload_qty + data.smart.prebuild_qty, 0)} {uom}
                  </div>
                  <div className="v136-kpi-sub">分流 {fmtNum(data.smart.alt_line_offload_qty, 0)} · 备库 {fmtNum(data.smart.prebuild_qty, 0)}</div>
                </div>
                <div className="v136-kpi-card" style={{ padding: '10px 12px' }}>
                  <div className="v136-kpi-label">冻结护栏 & 换型节省</div>
                  <div className="v136-kpi-val tnum" style={{ fontSize: 20, color: '#059669' }}>
                    {data.smart.freeze_violations} 违规
                  </div>
                  <div className="v136-kpi-sub">省 {changeoverLbl} {data.delta.changeover_hours_saved.toFixed(1)}h · 缺货 -{fmtNum(data.delta.stockout_qty_reduced, 0)} {uom}</div>
                </div>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 12 }}>
                <div className="v136-card" style={{ padding: 12 }}>
                  <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: '#0f172a' }}>
                    逐周总变动成本对比（万元）
                  </div>
                  <div style={{ width: '100%', height: 220 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={data.weekly_series.map((w) => ({
                        ...w,
                        legacyWan: Number((w.legacy_cost_yuan / 10000).toFixed(2)),
                        smartWan: Number((w.smart_cost_yuan / 10000).toFixed(2)),
                      }))}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="week_label" fontSize={11} />
                        <YAxis fontSize={11} />
                        <Tooltip />
                        <Legend wrapperStyle={{ fontSize: 11 }} />
                        <Bar dataKey="legacyWan" name="传统主线排程 (万)" fill="#94a3b8" radius={[3, 3, 0, 0]} />
                        <Bar dataKey="smartWan" name="本系统 (万)" fill="#2563eb" radius={[3, 3, 0, 0]} />
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </div>

                <div className="v136-card" style={{ padding: 12 }}>
                  <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: '#0f172a' }}>
                    逐周准时交付率 OTIF 走势（%）
                  </div>
                  <div style={{ width: '100%', height: 220 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <LineChart data={data.weekly_series}>
                        <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                        <XAxis dataKey="week_label" fontSize={11} />
                        <YAxis domain={['auto', 100]} fontSize={11} />
                        <Tooltip />
                        <Legend wrapperStyle={{ fontSize: 11 }} />
                        <Line type="monotone" dataKey="legacy_otif_pct" name="传统主线 OTIF (%)" stroke="#94a3b8" strokeWidth={2} strokeDasharray="4 3" dot={{ r: 3 }} />
                        <Line type="monotone" dataKey="smart_otif_pct" name="本系统 OTIF (%)" stroke="#059669" strokeWidth={2.5} dot={{ r: 3 }} />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                </div>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: '1.15fr 0.85fr', gap: 12 }}>
                <div className="v136-card" style={{ padding: 12 }}>
                  <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: '#0f172a' }}>
                    现金流变动成本分解对账表（8 周累计）
                  </div>
                  <table className="data-table" style={{ fontSize: 12 }}>
                    <thead>
                      <tr>
                        <th>成本科目</th>
                        <th className="num">传统主线</th>
                        <th className="num">本系统</th>
                        <th className="num">节省额</th>
                      </tr>
                    </thead>
                    <tbody>
                      {costRows.map((row) => {
                        const saved = row.leg - row.smt;
                        return (
                          <tr key={row.label}>
                            <td>{row.label}</td>
                            <td className="num tnum">¥{fmtNum(row.leg, 0)}</td>
                            <td className="num tnum">¥{fmtNum(row.smt, 0)}</td>
                            <td className="num tnum" style={{ color: saved >= 0 ? '#059669' : '#dc2626', fontWeight: 600 }}>
                              {saved >= 0 ? `−¥${fmtNum(saved, 0)}` : `+¥${fmtNum(Math.abs(saved), 0)}`}
                            </td>
                          </tr>
                        );
                      })}
                      <tr style={{ fontWeight: 700, background: '#f8fafc' }}>
                        <td>合计总变动成本</td>
                        <td className="num tnum">¥{fmtNum(data.legacy.total_cost_yuan, 0)}</td>
                        <td className="num tnum">¥{fmtNum(data.smart.total_cost_yuan, 0)}</td>
                        <td className="num tnum" style={{ color: data.delta.net_cash_saved_yuan >= 0 ? '#059669' : '#dc2626' }}>
                          {data.delta.net_cash_saved_yuan >= 0
                            ? `−¥${fmtNum(data.delta.net_cash_saved_yuan, 0)}`
                            : `+¥${fmtNum(Math.abs(data.delta.net_cash_saved_yuan), 0)}`}
                        </td>
                      </tr>
                    </tbody>
                  </table>
                </div>

                <div className="v136-card" style={{ padding: 12, maxHeight: 270, overflowY: 'auto' }}>
                  <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: '#0f172a' }}>
                    共同随机扰动日志（{data.shock_log.length} 起）
                  </div>
                  {data.shock_log.length === 0 ? (
                    <div className="sub-text">当前扰动参数下未触发额外突发事件。</div>
                  ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                      {data.shock_log.map((ev, idx) => (
                        <div
                          key={`${ev.week}-${ev.target}-${idx}`}
                          style={{
                            fontSize: 11.5,
                            padding: '6px 8px',
                            background: '#f8fafc',
                            borderLeft: `3px solid ${ev.type === 'breakdown' ? '#dc2626' : ev.type === 'late_material' ? '#d97706' : '#2563eb'}`,
                            borderRadius: 4,
                          }}
                        >
                          <span style={{ fontWeight: 600, marginRight: 6 }}>{ev.week}</span>
                          <span className="pill" style={{ fontSize: 10, padding: '1px 5px', marginRight: 6 }}>
                            {ev.type_label}
                          </span>
                          <span style={{ color: '#334155' }}>{ev.detail}</span>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </div>
            </>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
