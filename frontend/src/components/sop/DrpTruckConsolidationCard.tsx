import { useCallback, useEffect, useState } from 'react';
import { apiGet, apiPost, fmtNum } from '../../api/client';
import { useAppContext, useUnitConfig } from '../../store/AppContext';

interface TruckItem {
  sku_id: string;
  sku_name: string;
  from_warehouse: string;
  to_warehouse: string;
  qty: number;
  transit_days: number;
}

interface TruckCorridor {
  corridor_id: string;
  from_warehouse: string;
  to_warehouse: string;
  from_name: string;
  to_name: string;
  sku_count: number;
  total_qty: number;
  truck_count: number;
  truck_capacity: number;
  fill_rate_pct: number;
  transit_days: number;
  freight_per_truck_yuan: number;
  total_freight_yuan: number;
  unit_freight_yuan: number;
  overtime_hours_avoided: number;
  local_overtime_cost_yuan: number;
  net_savings_yuan: number;
  financial_verdict: string;
  verdict_tone: 'ok' | 'warn' | 'risk';
  items: TruckItem[];
}

interface ConsolidatedDrpPayload {
  is_blank: boolean;
  uom: string;
  truck_capacity: number;
  summary: {
    corridor_count: number;
    total_qty: number;
    avg_fill_rate_pct: number;
    total_freight_yuan: number;
    total_ot_avoided_yuan: number;
    net_logistics_saving_yuan: number;
  };
  trucks: TruckCorridor[];
}

export default function DrpTruckConsolidationCard({
  factory,
  refreshTick,
}: {
  factory: string;
  refreshTick: number;
}) {
  const { baseUom } = useUnitConfig();
  const { pushToast, refreshAll, currentUser } = useAppContext();
  const [data, setData] = useState<ConsolidatedDrpPayload | null>(null);
  const [busyId, setBusyId] = useState('');
  const [expanded, setExpanded] = useState(false);

  const load = useCallback(async () => {
    try {
      const res = await apiGet<ConsolidatedDrpPayload>('/sop/drp/consolidated-trucks', { factory });
      setData(res);
    } catch {
      // non-blocking
    }
  }, [factory]);

  useEffect(() => {
    void load();
  }, [load, refreshTick]);

  const handleDispatch = async (tr: TruckCorridor) => {
    setBusyId(tr.corridor_id);
    try {
      const res = await apiPost<{ truck_id: string; total_qty: number; eta_date: string }>('/sop/drp/dispatch-truck', {
        from_warehouse: tr.from_warehouse,
        to_warehouse: tr.to_warehouse,
        items: tr.items.map((it) => ({ sku_id: it.sku_id, qty: it.qty })),
        transit_days: tr.transit_days,
        actor: currentUser?.display_name || '库存计划员',
      });
      pushToast('ok', `已发车 ${res.truck_id}：${tr.from_name} → ${tr.to_name}（${fmtNum(res.total_qty, 0)} ${data?.uom || baseUom}，预计 ${res.eta_date} 到达）`);
      refreshAll();
      void load();
    } catch (e) {
      pushToast('err', e instanceof Error ? e.message : '整车发运失败');
    } finally {
      setBusyId('');
    }
  };

  if (!data || data.is_blank || data.trucks.length === 0) return null;
  const uom = data.uom || baseUom;

  return (
    <section
      data-testid="drp-truck-consolidation-card"
      style={{
        flexShrink: 0,
        margin: '6px 0 8px',
        padding: '8px 12px',
        background: '#ffffff',
        border: '1px solid #cbd5e1',
        borderRadius: 10,
        boxShadow: '0 1px 2px rgba(15,23,42,0.04)',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <strong style={{ fontSize: 12.5, color: '#0f172a' }}>🚛 跨仓整车拼载与「运费 vs 本地加班」裁决</strong>
          <span className="pill pill-info" style={{ fontSize: 11 }}>
            {data.summary.corridor_count} 条走廊 · 均满载率 {data.summary.avg_fill_rate_pct.toFixed(1)}%
          </span>
          <span style={{ fontSize: 11.5, color: '#475569' }}>
            干线运费 <strong>¥{fmtNum(data.summary.total_freight_yuan, 0)}</strong> vs 省加班费{' '}
            <strong>¥{fmtNum(data.summary.total_ot_avoided_yuan, 0)}</strong> · 净差额{' '}
            <strong style={{ color: data.summary.net_logistics_saving_yuan >= 0 ? '#059669' : '#dc2626' }}>
              {data.summary.net_logistics_saving_yuan >= 0 ? '+' : ''}¥{fmtNum(data.summary.net_logistics_saving_yuan, 0)}
            </strong>
          </span>
        </div>
        <button
          type="button"
          className="btn btn-xs btn-soft"
          data-testid="drp-truck-toggle-btn"
          onClick={() => setExpanded((v) => !v)}
        >
          {expanded ? '收起拼载明细 ▲' : `展开拼载明细 (${data.trucks.length} 条) ▼`}
        </button>
      </div>

      {expanded && (
      <div style={{ overflowX: 'auto', marginTop: 8, maxHeight: 260, overflowY: 'auto' }}>
        <table className="v136-table" style={{ fontSize: 12 }}>
          <thead>
            <tr>
              <th>调拨走廊</th>
              <th className="num">SKU 数 / 总量</th>
              <th style={{ minWidth: 120 }}>整车满载率 ({fmtNum(data.truck_capacity, 0)} {uom}/车)</th>
              <th className="num">干线运费</th>
              <th className="num">替本地加班费</th>
              <th>经济性裁决</th>
              <th style={{ textAlign: 'right' }}>操作</th>
            </tr>
          </thead>
          <tbody>
            {data.trucks.map((tr) => (
              <tr key={tr.corridor_id}>
                <td>
                  <strong>{tr.from_name}</strong> → <strong>{tr.to_name}</strong>
                  <div className="muted" style={{ fontSize: 10.5 }}>{tr.truck_count} 车 · 在途 {tr.transit_days} 天</div>
                </td>
                <td className="num tnum">
                  {tr.sku_count} 品 / <strong>{fmtNum(tr.total_qty, 0)}</strong> {uom}
                </td>
                <td>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <div style={{ flex: 1, height: 7, background: '#e2e8f0', borderRadius: 4, overflow: 'hidden' }}>
                      <div
                        style={{
                          width: `${Math.min(100, tr.fill_rate_pct)}%`,
                          height: '100%',
                          background: tr.fill_rate_pct >= 70 ? '#10b981' : tr.fill_rate_pct >= 40 ? '#f59e0b' : '#ef4444',
                        }}
                      />
                    </div>
                    <span className="tnum" style={{ fontSize: 11, fontWeight: 600 }}>{tr.fill_rate_pct.toFixed(1)}%</span>
                  </div>
                </td>
                <td className="num tnum">¥{fmtNum(tr.total_freight_yuan, 0)}</td>
                <td className="num tnum">¥{fmtNum(tr.local_overtime_cost_yuan, 0)}</td>
                <td>
                  <span className={`pill ${tr.verdict_tone === 'ok' ? 'pill-ok' : tr.verdict_tone === 'warn' ? 'pill-warn' : 'pill-err'}`} style={{ fontSize: 10.5 }}>
                    {tr.financial_verdict}
                  </span>
                </td>
                <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }}>
                  <button
                    type="button"
                    className="btn btn-xs btn-primary"
                    disabled={busyId === tr.corridor_id}
                    onClick={() => void handleDispatch(tr)}
                  >
                    {busyId === tr.corridor_id ? '发车中…' : '一键发车'}
                  </button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      )}
    </section>
  );
}
