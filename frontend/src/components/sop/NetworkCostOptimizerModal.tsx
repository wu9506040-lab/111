import { createPortal } from 'react-dom';
import { useCallback, useEffect, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { apiGet, fmtNum } from '../../api/client';
import { useUnitConfig } from '../../store/AppContext';

interface FactoryLoadRow {
  factory_code: string;
  factory_name: string;
  region: string;
  regular_cap_hours: number;
  baseline_hours: number;
  optimized_hours: number;
  baseline_load_pct: number;
  optimized_load_pct: number;
  baseline_ot_hours: number;
  optimized_ot_hours: number;
}

interface ReassignProposal {
  sku_id: string;
  sku_name: string;
  from_factory: string;
  from_factory_name: string;
  to_factory: string;
  to_factory_name: string;
  target_warehouse: string;
  target_warehouse_name: string;
  qty: number;
  unit_saving_yuan: number;
  mold_transfer_yuan: number;
  net_saving_yuan: number;
  reason: string;
}

interface NetworkCtsPayload {
  is_blank: boolean;
  weeks: number;
  uom: string;
  allow_mold_transfer: boolean;
  summary: {
    baseline_total_cost_yuan: number;
    optimized_total_cost_yuan: number;
    net_cost_saving_yuan: number;
    saving_pct: number;
    freight_saving_yuan: number;
    overtime_saving_yuan: number;
    mold_transfer_cost_yuan: number;
    reassigned_qty: number;
    reassigned_sku_count: number;
  };
  factory_loads: FactoryLoadRow[];
  reassignment_proposals: ReassignProposal[];
}

export default function NetworkCostOptimizerModal({
  open,
  onClose,
}: {
  open: boolean;
  onClose: () => void;
}) {
  const { baseUom } = useUnitConfig();
  const [weeks, setWeeks] = useState(8);
  const [allowMold, setAllowMold] = useState(true);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [data, setData] = useState<NetworkCtsPayload | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError('');
    try {
      const res = await apiGet<NetworkCtsPayload>('/sop/network/cost-to-serve', {
        weeks,
        allow_mold_transfer: allowMold,
      });
      setData(res);
    } catch (e) {
      setError(e instanceof Error ? e.message : '跨厂总成本优化计算失败');
    } finally {
      setLoading(false);
    }
  }, [weeks, allowMold]);

  useEffect(() => {
    if (open) void load();
  }, [open, load]);

  if (!open) return null;
  const uom = data?.uom || baseUom;

  return createPortal(
    <div
      className="modal-backdrop"
      role="dialog"
      aria-modal="true"
      aria-label="跨工厂总成本优化"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="modal-card"
        data-testid="network-cts-modal"
        style={{
          width: 'min(1160px, 95vw)',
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
            <div style={{ fontSize: 16, fontWeight: 700, color: '#0f172a' }}>
              🌐 跨工厂总成本最小化（Cost-to-Serve 网络均衡）
            </div>
            <div style={{ fontSize: 12, color: '#64748b', marginTop: 2 }}>
              联合核算「生产效率差 + 干线调拨运费 + 瓶颈加班费 + 跨厂模具转移费」，仅输出净节省为正的跨厂方案
            </div>
          </div>
          <button type="button" className="btn btn-sm" onClick={onClose}>
            关闭
          </button>
        </div>

        <div style={{ padding: '14px 20px', overflowY: 'auto', display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: 12, alignItems: 'center', background: '#f1f5f9', padding: '8px 12px', borderRadius: 8, fontSize: 12 }}>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
              <span>优化视界</span>
              <select className="ctx-select ctx-select-sm" value={weeks} onChange={(e) => setWeeks(Number(e.target.value))}>
                <option value={4}>未来 4 周</option>
                <option value={8}>未来 8 周</option>
                <option value={12}>未来 12 周</option>
              </select>
            </label>
            <label style={{ display: 'flex', alignItems: 'center', gap: 6, cursor: 'pointer' }}>
              <input type="checkbox" checked={allowMold} onChange={(e) => setAllowMold(e.target.checked)} />
              <span>允许跨厂模具/工装转移（计入 ¥4,500/套一次性摊销）</span>
            </label>
            <button type="button" className="btn btn-sm btn-primary" disabled={loading} onClick={() => void load()}>
              {loading ? '求解中…' : '重新求解'}
            </button>
          </div>

          {error && <div className="banner banner-err">{error}</div>}

          {data && !data.is_blank && (
            <>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 10 }}>
                <div className="v136-kpi-card" style={{ padding: '10px 12px' }}>
                  <div className="v136-kpi-label">{data.weeks} 周净省综合总成本</div>
                  <div className="v136-kpi-val tnum" style={{ color: '#059669', fontSize: 20 }}>
                    ¥{fmtNum(data.summary.net_cost_saving_yuan / 10000, 1)} 万
                  </div>
                  <div className="v136-kpi-sub">较原厂锁定降幅 {data.summary.saving_pct.toFixed(2)}%</div>
                </div>
                <div className="v136-kpi-card" style={{ padding: '10px 12px' }}>
                  <div className="v136-kpi-label">干线运费节省</div>
                  <div className="v136-kpi-val tnum" style={{ color: '#2563eb', fontSize: 20 }}>
                    ¥{fmtNum(data.summary.freight_saving_yuan / 10000, 1)} 万
                  </div>
                  <div className="v136-kpi-sub">就近生产直发区域分仓</div>
                </div>
                <div className="v136-kpi-card" style={{ padding: '10px 12px' }}>
                  <div className="v136-kpi-label">模具转移投入 / 消除加班</div>
                  <div className="v136-kpi-val tnum" style={{ fontSize: 20, color: '#0f172a' }}>
                    ¥{fmtNum(data.summary.mold_transfer_cost_yuan / 10000, 1)} 万
                  </div>
                  <div className="v136-kpi-sub">省瓶颈加班 ¥{fmtNum(data.summary.overtime_saving_yuan / 10000, 1)} 万</div>
                </div>
                <div className="v136-kpi-card" style={{ padding: '10px 12px' }}>
                  <div className="v136-kpi-label">建议跨厂转产规模</div>
                  <div className="v136-kpi-val tnum" style={{ fontSize: 20, color: '#7c3aed' }}>
                    {fmtNum(data.summary.reassigned_qty, 0)} {uom}
                  </div>
                  <div className="v136-kpi-sub">涉及 {data.summary.reassigned_sku_count} 款核心 SKU</div>
                </div>
              </div>

              <div className="v136-card" style={{ padding: 12, flexShrink: 0 }}>
                <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: '#0f172a' }}>
                  各工厂常规产能负荷均衡对比（优化前 vs 优化后，%）
                </div>
                <div style={{ width: '100%', height: 210 }}>
                  <ResponsiveContainer width="100%" height="100%">
                    <BarChart data={data.factory_loads.map((f) => ({
                      name: `${f.factory_name} (${f.region})`,
                      原负荷: f.baseline_load_pct,
                      优化后: f.optimized_load_pct,
                    }))}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                      <XAxis dataKey="name" fontSize={11.5} />
                      <YAxis fontSize={11} unit="%" />
                      <Tooltip />
                      <Legend wrapperStyle={{ fontSize: 11 }} />
                      <Bar dataKey="原负荷" fill="#94a3b8" radius={[3, 3, 0, 0]} />
                      <Bar dataKey="优化后" fill="#2563eb" radius={[3, 3, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </div>
              </div>

              <div className="v136-card" style={{ padding: 12, flexShrink: 0 }}>
                <div style={{ fontSize: 13, fontWeight: 600, marginBottom: 8, color: '#0f172a' }}>
                  Top 跨厂转产与就近直发建议（{data.reassignment_proposals.length} 笔）
                </div>
                <table className="v136-table" style={{ fontSize: 12 }}>
                  <thead>
                    <tr>
                      <th>SKU</th>
                      <th>转产路径 → 目标分仓</th>
                      <th className="num">转产量 ({uom})</th>
                      <th className="num">模具费</th>
                      <th className="num">净节省额</th>
                      <th>经济性依据</th>
                    </tr>
                  </thead>
                  <tbody>
                    {data.reassignment_proposals.slice(0, 12).map((p, i) => (
                      <tr key={`${p.sku_id}-${p.to_factory}-${p.target_warehouse}-${i}`}>
                        <td>
                          <strong>{p.sku_name}</strong>
                          <div className="muted" style={{ fontSize: 10.5 }}>{p.sku_id}</div>
                        </td>
                        <td>
                          {p.from_factory_name} → <strong>{p.to_factory_name}</strong>
                          <div className="muted" style={{ fontSize: 10.5 }}>直发 {p.target_warehouse_name}</div>
                        </td>
                        <td className="num tnum">{fmtNum(p.qty, 0)}</td>
                        <td className="num tnum">{p.mold_transfer_yuan > 0 ? `¥${fmtNum(p.mold_transfer_yuan, 0)}` : '—'}</td>
                        <td className="num tnum" style={{ color: '#059669', fontWeight: 700 }}>
                          +¥{fmtNum(p.net_saving_yuan, 0)}
                        </td>
                        <td style={{ fontSize: 11.5, color: '#334155' }}>{p.reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
