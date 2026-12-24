import { useCallback, useEffect, useState } from 'react';
import { apiGet, apiPost, apiPut, fmtNum } from '../api/client';
import { useAppContext, useCapabilities, useUnitConfig } from '../store/AppContext';

interface TransitOrder {
  transit_id: string;
  sku_id: string;
  sku_name: string;
  from_warehouse_code: string;
  to_warehouse_code: string;
  qty: number;
  transit_days: number;
  ship_date: string;
  eta_date: string;
  status: string;
  freight_yuan: number;
}

interface TransitResponse {
  items: TransitOrder[];
  summary: {
    total: number;
    in_transit_count: number;
    in_transit_qty: number;
    received_count: number;
    total_freight_yuan: number;
  };
}

interface LotItem {
  lot_id: string;
  lot_no: string;
  sku_id: string;
  sku_name: string;
  warehouse_code: string;
  qty: number;
  mfg_date: string;
  exp_date: string;
  remaining_days: number;
  remaining_ratio: number;
  qc_status: string;
  risk_level: string;
  eligible_channels?: string[];
}

interface EligibilityRule {
  rule_id: string;
  channel_name: string;
  min_remaining_ratio: number;
  hold_hours_default: number;
  description: string;
}

interface LotsResponse {
  lots: LotItem[];
  eligibility_rules: EligibilityRule[];
  summary: {
    total_lots?: number;
    total_qty?: number;
    qc_hold_lots?: number;
    qc_hold_qty?: number;
    qa_hold_lots?: number;
    qa_hold_qty?: number;
    near_expiry_lots?: number;
    near_expiry_qty?: number;
  };
}

export default function SopEnterprisePanels({ mode = 'all' }: { mode?: 'all' | 'lots' | 'transit' }) {
  const { refreshTick, refreshAll, pushToast, currentUser } = useAppContext();
  const { isEnabled } = useCapabilities();
  const { baseUom, currencySymbol } = useUnitConfig();

  const showTransit = (mode === 'all' || mode === 'transit') && isEnabled('cap_transit_drp', true);
  const showLots = (mode === 'all' || mode === 'lots') && (isEnabled('cap_lot_lifecycle', true) || isEnabled('cap_release_gate', true));

  const [transit, setTransit] = useState<TransitResponse | null>(null);
  const [lots, setLots] = useState<LotsResponse | null>(null);
  const [busyId, setBusyId] = useState<string>('');
  const [lotFilter, setLotFilter] = useState<'all' | 'qc_hold'>('all');

  const loadData = useCallback(() => {
    if (showTransit) {
      apiGet<TransitResponse>('/sop/drp/transit').then(setTransit).catch(() => {});
    }
    if (showLots) {
      apiGet<LotsResponse>(`/sop/lots?qc_status=${lotFilter}&limit=24`).then(setLots).catch(() => {});
    }
  }, [showTransit, showLots, lotFilter]);

  useEffect(() => {
    loadData();
  }, [loadData, refreshTick]);

  const handleReceive = async (transitId: string) => {
    setBusyId(transitId);
    try {
      await apiPost(`/sop/drp/transit/${encodeURIComponent(transitId)}/receive`, {
        actor: currentUser.display_name || '收货仓管员',
      });
      pushToast('ok', `调拨单 ${transitId} 已确认收货入库，目的仓现货库存已更新`);
      loadData();
      refreshAll();
    } catch (e) {
      pushToast('err', e instanceof Error ? e.message : '收货失败');
    } finally {
      setBusyId('');
    }
  };

  const handleReleaseLot = async (lotId: string, lotNo: string) => {
    setBusyId(lotId);
    try {
      await apiPost(`/sop/lots/${encodeURIComponent(lotId)}/release`, {
        actor: currentUser.display_name || '品控主管',
      });
      pushToast('ok', `批次 ${lotNo} 已放行解锁，进入可承诺库存 (ATP)`);
      loadData();
      refreshAll();
    } catch (e) {
      pushToast('err', e instanceof Error ? e.message : '放行失败');
    } finally {
      setBusyId('');
    }
  };

  const handleUpdateRule = async (rule: EligibilityRule, delta: number) => {
    const nextRatio = Math.max(0.1, Math.min(0.9, Number((rule.min_remaining_ratio + delta).toFixed(2))));
    setBusyId(rule.channel_name);
    try {
      await apiPut('/sop/eligibility-rules', {
        channel_name: rule.channel_name,
        min_remaining_ratio: nextRatio,
        hold_hours_default: rule.hold_hours_default,
        actor: currentUser.display_name || '品控主管',
      });
      pushToast('ok', `渠道「${rule.channel_name}」允收剩余效期门槛已更新为 ${(nextRatio * 100).toFixed(0)}%`);
      loadData();
    } catch (e) {
      pushToast('err', e instanceof Error ? e.message : '规则更新失败');
    } finally {
      setBusyId('');
    }
  };

  if (!showTransit && !showLots) return null;

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16, marginTop: 16 }}>
      {/* 1. 可插拔 DRP 实物在途调拨单台账 */}
      {showTransit && transit && (
        <section className="card" style={{ padding: 18 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 10 }}>
            <div>
              <h3 style={{ margin: 0, fontSize: 15, fontWeight: 700, color: '#0f172a' }}>
                DRP 在途调拨单与到货入库闭环
              </h3>
              <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                调拨下发后先计入目的仓「在途库存」，支持按运输在途天数追踪与一键到货转现货
              </div>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
              <span className="pill warn">在途 {transit.summary.in_transit_count} 单 / {fmtNum(transit.summary.in_transit_qty)} {baseUom}</span>
              <span className="pill ok">已收货 {transit.summary.received_count} 单</span>
            </div>
          </div>

          {transit.items.length === 0 ? (
            <div className="muted" style={{ fontSize: 12.5, padding: '12px 0' }}>
              当前暂无在途调拨单；在上方 DRP 建议清单中审批并下发调拨建议后，将自动生成在途台账。
            </div>
          ) : (
            <div style={{ overflowX: 'auto' }}>
              <table className="table" style={{ width: '100%', fontSize: 12.5 }}>
                <thead>
                  <tr>
                    <th>调拨单号</th>
                    <th>SKU</th>
                    <th>调拨路线</th>
                    <th>数量 ({baseUom})</th>
                    <th>在途天数</th>
                    <th>预计到货 (ETA)</th>
                    <th>运费 ({currencySymbol})</th>
                    <th>状态</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {transit.items.slice(0, 12).map((row) => (
                    <tr key={row.transit_id}>
                      <td className="mono">{row.transit_id}</td>
                      <td>{row.sku_name || row.sku_id}</td>
                      <td>{row.from_warehouse_code} → {row.to_warehouse_code}</td>
                      <td>{fmtNum(row.qty)}</td>
                      <td>{row.transit_days} 天</td>
                      <td>{row.eta_date}</td>
                      <td>{currencySymbol}{fmtNum(row.freight_yuan)}</td>
                      <td>
                        <span className={`pill ${row.status === 'received' ? 'ok' : 'warn'}`}>
                          {row.status === 'received' ? '已入库' : '运输在途'}
                        </span>
                      </td>
                      <td>
                        {row.status === 'in_transit' ? (
                          <button
                            type="button"
                            className="btn primary"
                            style={{ padding: '3px 10px', fontSize: 11.5 }}
                            disabled={busyId === row.transit_id}
                            onClick={() => void handleReceive(row.transit_id)}
                          >
                            {busyId === row.transit_id ? '处理中…' : '确认收货'}
                          </button>
                        ) : (
                          <span className="muted">—</span>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      {/* 2. 可插拔批次效期与质量放行门禁台账 */}
      {showLots && lots && (
        <section className="card" style={{ padding: 18 }}>
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: 10 }}>
            <div>
              <h3 style={{ margin: 0, fontSize: 14.5, fontWeight: 700, color: '#0f172a' }}>
                批次效期与质检放行门禁
              </h3>
              <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
                待检冻结批次不计入可承诺库存，品控一键放行后实时解锁；支持分渠道设置允收剩余效期门槛
              </div>
            </div>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
              <span className="pill warn">
                待放行冻结 {lots.summary.qa_hold_lots ?? lots.summary.qc_hold_lots ?? 0} 批 ({fmtNum(lots.summary.qa_hold_qty ?? lots.summary.qc_hold_qty ?? 0)} {baseUom})
              </span>
              <span className="pill risk">
                临期预警 {fmtNum(lots.summary.near_expiry_qty ?? lots.summary.near_expiry_lots ?? 0)} {lots.summary.near_expiry_qty != null ? baseUom : '批'}
              </span>
              <button
                type="button"
                className={`btn ${lotFilter === 'qc_hold' ? 'primary' : 'ghost'}`}
                style={{ fontSize: 11.5, padding: '4px 10px' }}
                onClick={() => setLotFilter((f) => (f === 'qc_hold' ? 'all' : 'qc_hold'))}
              >
                {lotFilter === 'qc_hold' ? '显示全部批次' : '仅看待放行冻结'}
              </button>
            </div>
          </div>

          {/* 渠道允收门槛条 */}
          {lots.eligibility_rules?.length > 0 && (
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 12 }}>
              {lots.eligibility_rules.map((rule) => (
                <div
                  key={rule.rule_id}
                  style={{
                    display: 'inline-flex',
                    alignItems: 'center',
                    gap: 6,
                    padding: '5px 10px',
                    borderRadius: 8,
                    border: '1px solid #cbd5e1',
                    background: '#f8fafc',
                    fontSize: 12,
                  }}
                >
                  <span style={{ fontWeight: 600 }}>{rule.channel_name}</span>
                  <span className="muted">≥ {(rule.min_remaining_ratio * 100).toFixed(0)}% 效期</span>
                  <button
                    type="button"
                    className="btn ghost"
                    style={{ padding: '1px 6px', fontSize: 11 }}
                    disabled={busyId === rule.channel_name}
                    onClick={() => void handleUpdateRule(rule, -0.05)}
                  >
                    -5%
                  </button>
                  <button
                    type="button"
                    className="btn ghost"
                    style={{ padding: '1px 6px', fontSize: 11 }}
                    disabled={busyId === rule.channel_name}
                    onClick={() => void handleUpdateRule(rule, 0.05)}
                  >
                    +5%
                  </button>
                </div>
              ))}
            </div>
          )}

          <div style={{ overflowX: 'auto' }}>
            <table className="table" style={{ width: '100%', fontSize: 12.5 }}>
              <thead>
                <tr>
                  <th>批次号</th>
                  <th>SKU</th>
                  <th>仓库</th>
                  <th>数量 ({baseUom})</th>
                  <th>剩余效期</th>
                  <th>放行状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {lots.lots.slice(0, 12).map((lot) => (
                  <tr key={lot.lot_id}>
                    <td className="mono">{lot.lot_no}</td>
                    <td>{lot.sku_name || lot.sku_id}</td>
                    <td>{lot.warehouse_code}</td>
                    <td>{fmtNum(lot.qty)}</td>
                    <td>
                      {lot.remaining_days} 天 ({(lot.remaining_ratio * 100).toFixed(0)}%)
                    </td>
                    <td>
                      <span className={`pill ${lot.qc_status === 'released' ? 'ok' : 'warn'}`}>
                        {lot.qc_status === 'released' ? '已放行可发' : '待检冻结'}
                      </span>
                    </td>
                    <td>
                      {lot.qc_status === 'qc_hold' ? (
                        <button
                          type="button"
                          className="btn primary"
                          style={{ padding: '3px 10px', fontSize: 11.5 }}
                          disabled={busyId === lot.lot_id}
                          onClick={() => void handleReleaseLot(lot.lot_id, lot.lot_no)}
                        >
                          {busyId === lot.lot_id ? '放行中…' : '一键放行'}
                        </button>
                      ) : (
                        <span className="muted">—</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
