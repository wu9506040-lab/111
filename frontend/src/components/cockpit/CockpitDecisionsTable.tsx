import { Fragment } from 'react';
import { apiPost, fmtNum } from '../../api/client';
import type { PlanBranchDiffRecord } from '../PlanBranchDiffModal';

export interface CockpitDecisionAlert {
  id: string;
  category: string;
  level: string;
  title: string;
  detail: string;
  impact_profit: number;
  impact_cash: number;
  impact_text: string;
  scenario: string;
  playbook_type?: string;
  focus_week?: string;
  target_route?: string;
  target_query?: string;
  sub_items?: { sku_id: string; sku_name: string; on_hand: number; life_usage_pct: number; status: string; capital: number }[];
  playbook_params?: Record<string, unknown>;
}

export interface CockpitStockoutTopItem {
  sku_id?: string;
  sku_name?: string;
  coverage_days?: number;
  weekly_demand?: number;
  suggested_replenish_qty?: number;
  status?: string;
  risk_sales_yuan?: number;
  reason?: string;
}

export interface CockpitOverstockTopItem {
  sku_id: string;
  sku_name: string;
  on_hand: number;
  status: string;
  capital: number;
}

export interface CockpitBalanceTrendSummaryPoint {
  phase: 'history' | 'forecast';
  prebuild_use_qty?: number | null;
  alt_line_resolved_qty?: number | null;
  gap: number | null;
  net_gap_after_balance?: number | null;
  net_gap_after_prebuild?: number | null;
}

export interface CockpitDecisionsTableProps {
  alerts: CockpitDecisionAlert[];
  stockoutTop: CockpitStockoutTopItem[];
  overstockTop: CockpitOverstockTopItem[];
  balanceTrend: CockpitBalanceTrendSummaryPoint[];
  avgPrice: number;
  avgCost: number;
  factory: string;
  hasShelfLife: boolean;
  slowStockLabel: string;
  uom: string;
  currentUserRole: string;
  currentUserDisplayName: string;
  branchBusyKey: string | null;
  setBranchBusyKey: (key: string | null) => void;
  expandedDecisionKey: string | null;
  setExpandedDecisionKey: (updater: (cur: string | null) => string | null) => void;
  setActiveBranch: (branch: PlanBranchDiffRecord) => void;
  onLocateAlert: (al: CockpitDecisionAlert) => void;
  onOpenScorecard: () => void;
  onNavigate: (path: string) => void;
  pushToast: (kind: 'ok' | 'err' | 'warn', msg: string) => void;
}

type SubItem = { sku_id: string; sku_name: string; on_hand: number; status: string; capital: number };
type MergedRow = {
  key: string;
  alertId?: string;
  title: string;
  typeLabel: string;
  tone: 'is-risk' | 'is-warn';
  amountKind: '涉险销售' | '资金占用';
  amountYuan: number;
  rootCause: string;
  suggestion: string;
  actionLabel: string;
  branchKind: string;
  branchPayload: Record<string, unknown>;
  subItems?: SubItem[];
  onAction: () => void;
};

function splitCauseAndAdvice(raw: string, fallbackAdvice: string): { cause: string; advice: string } {
  const clean = raw.trim();
  const m = clean.match(/^(.*?)[；;，,]?\s*(建议.+)$/);
  if (m && m[1].trim() && m[2].trim()) {
    return { cause: m[1].trim(), advice: m[2].trim() };
  }
  if (clean.startsWith('建议')) {
    return { cause: '产销供需失衡或库存周转异常', advice: clean };
  }
  return { cause: clean || '产销供需波动导致履约风险', advice: fallbackAdvice };
}

export function CockpitDecisionsTable({
  alerts,
  stockoutTop,
  overstockTop,
  balanceTrend,
  avgPrice,
  avgCost,
  factory,
  hasShelfLife,
  slowStockLabel,
  uom,
  currentUserRole,
  currentUserDisplayName,
  branchBusyKey,
  setBranchBusyKey,
  expandedDecisionKey,
  setExpandedDecisionKey,
  setActiveBranch,
  onLocateAlert,
  onOpenScorecard,
  onNavigate,
  pushToast,
}: CockpitDecisionsTableProps) {
  const hasInvSummaryAlert = alerts.some((al) => al.id === 'ALT-INV');
  const mergedRows: MergedRow[] = [];

  alerts.forEach((al, idx) => {
    const isInv = al.id === 'ALT-INV';
    const fallbackAdv =
      al.target_route === '/demand'
        ? '建议复核异常波动 SKU 预测并锁定促销增量'
        : al.target_route === '/inventory'
          ? '建议核查真缺料/隔离批次并执行调拨或去化'
          : '建议进入 APS 沙箱调整班次、替代料或委外分流';
    const { cause, advice } = splitCauseAndAdvice(al.detail || al.impact_text || '', fallbackAdv);
    mergedRows.push({
      key: `al-${al.id || idx}`,
      alertId: al.id,
      title: al.title,
      typeLabel: al.category || '经营警示',
      tone: al.level === '高' || al.level === 'high' || al.level === 'critical' ? 'is-risk' : 'is-warn',
      amountKind: isInv ? '资金占用' : '涉险销售',
      amountYuan: Math.abs(Number(al.impact_cash || 0)),
      rootCause: cause,
      suggestion: advice,
      actionLabel: al.target_route === '/demand' ? '调预测 →' : al.target_route === '/inventory' ? (isInv ? (hasShelfLife ? '查临期 →' : '查积压 →') : '查齐套 →') : '定位排产 →',
      branchKind: al.id === 'ALT-INV' ? 'near_expiry_scan' : al.id === 'ALT-CAP' ? 'peak_stress_preview' : 'safety_stock_change',
      branchPayload: { ...(al.playbook_params || {}), alert_id: al.id, title: al.title, factory },
      subItems: isInv ? (al.sub_items || overstockTop || []).slice(0, 3) : undefined,
      onAction: () => {
        if (al.target_route) onLocateAlert(al);
        else onNavigate('/aps');
      },
    });
  });

  stockoutTop.forEach((st, idx) => {
    const days = Number(st.coverage_days ?? 0);
    const wk = Number(st.weekly_demand ?? 0);
    const repQty = Number(st.suggested_replenish_qty ?? 0);
    const isSubWhOnly = st.status === '分仓缺货' && days >= 7.0;
    mergedRows.push({
      key: `st-${st.sku_id || idx}`,
      title: `${st.sku_id || ''} ${st.sku_name || '高风险缺货 SKU'}`.trim(),
      typeLabel: isSubWhOnly ? '分仓失衡' : '断货风险',
      tone: isSubWhOnly ? 'is-warn' : 'is-risk',
      amountKind: '涉险销售',
      amountYuan: Math.abs(Number(st.risk_sales_yuan ?? (wk * Number(avgPrice || 0)))),
      rootCause: st.reason || `可用库存仅够 ${days.toFixed(1)} 天（周均需求 ${fmtNum(wk, 0)} ${uom}）`,
      suggestion: isSubWhOnly
        ? `全网总量充足，建议优先从富余仓执行跨仓调拨平衡分仓${repQty > 0 ? `（如需补产约 ${fmtNum(repQty, 0)} ${uom}）` : ''}`
        : repQty > 0
          ? `按安全库存净需求测算建议优先补产 ${fmtNum(repQty, 0)} ${uom}，并核查分仓调拨`
          : '建议核查分仓调拨或优先排产补库',
      actionLabel: isSubWhOnly ? '去调拨 →' : '查库存 →',
      branchKind: 'safety_stock_change',
      branchPayload: { sku_id: st.sku_id, suggested_replenish_qty: repQty, factory },
      onAction: () => onNavigate(isSubWhOnly ? `/sop?tab=product&sku=${encodeURIComponent(st.sku_id || '')}` : `/inventory?tab=stock&sku=${encodeURIComponent(st.sku_id || '')}`),
    });
  });

  if (!hasInvSummaryAlert) {
    overstockTop.slice(0, 2).forEach((ov, idx) => {
      mergedRows.push({
        key: `ov-${ov.sku_id || idx}`,
        title: `${ov.sku_id || ''} ${ov.sku_name || (hasShelfLife ? '积压/临期 SKU' : '呆滞积压 SKU')}`.trim(),
        typeLabel: slowStockLabel,
        tone: 'is-warn',
        amountKind: '资金占用',
        amountYuan: Math.abs(Number(ov.capital || (Number(ov.on_hand || 0) * Number(avgCost || 0)) || 0)),
        rootCause: ov.status || (hasShelfLife ? '库存周转偏慢，存在渠道效期折损风险' : '库存周转偏慢，存在库龄积压资金占用风险'),
        suggestion: hasShelfLife ? '建议启动特通/商超定向促销去化，并立即暂停下周同款补产' : '建议启动定向折价去化，并立即暂停下周同款补产',
        actionLabel: hasShelfLife ? '查临期 →' : '查积压 →',
        branchKind: 'near_expiry_scan',
        branchPayload: { sku_id: ov.sku_id, factory },
        onAction: () => onNavigate(`/inventory?tab=expiry&sku=${encodeURIComponent(ov.sku_id || '')}`),
      });
    });
  }

  const openDecisionBranch = async (row: MergedRow) => {
    setBranchBusyKey(row.key);
    try {
      if (row.branchKind === 'near_expiry_scan') {
        const scanRes = await apiPost<{ branches?: PlanBranchDiffRecord[] }>('/inventory-truth/near-expiry/scan', { factory });
        const first = scanRes?.branches?.[0];
        if (first) {
          setActiveBranch(first);
          return;
        }
      }
      const res = await apiPost<{ branch?: PlanBranchDiffRecord }>('/plan-branches/compute', {
        kind: row.branchKind === 'near_expiry_scan' ? 'safety_stock_change' : row.branchKind,
        title: `处置建议分支：${row.title}`,
        payload: row.branchPayload,
        precision: 'fast',
        owner_role: currentUserRole || '管理层',
        actor: currentUserDisplayName,
      });
      if (res?.branch) {
        setActiveBranch(res.branch);
      } else {
        pushToast('ok', '已生成待确认处置分支，请前往异常决策中心查看');
      }
    } catch (err) {
      pushToast('err', err instanceof Error ? err.message : '生成处置分支失败');
    } finally {
      setBranchBusyKey(null);
    }
  };

  const fcPts = balanceTrend.filter((pt) => pt.phase === 'forecast');
  const resolvedPb = Math.round(fcPts.reduce((acc, pt) => acc + Number(pt.prebuild_use_qty || 0), 0));
  const resolvedAlt = Math.round(fcPts.reduce((acc, pt) => acc + Number(pt.alt_line_resolved_qty || 0), 0));
  const resolved = resolvedPb + resolvedAlt;
  const rawGap = Math.round(fcPts.reduce((acc, pt) => acc + Number(pt.gap || 0), 0));
  const netGap = Math.round(fcPts.reduce((acc, pt) => acc + Number(pt.net_gap_after_balance ?? pt.net_gap_after_prebuild ?? pt.gap ?? 0), 0));
  const topCapRow = mergedRows.find((r) => r.alertId === 'ALT-CAP') || mergedRows[0] || null;

  return (
    <section className="card v136-cockpit-bottom" data-testid="v136-cockpit-merged-decisions">
      <div className="v136-card-head">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <h3>高优待决策异常（问题 · 根因 · 决策建议）</h3>
          <span className="v136-pill" data-testid="cockpit-decision-count">{mergedRows.length}</span>
          {resolved > 0 && (
            <span
              className="v1412-auto-resolved-pill"
              title="系统已在弹性区内自动通过提前备库与同工艺跨线分流消化该部分高峰缺口；下表仅展示仍需人工拍板的剩余瓶颈事项"
            >
              ✓ 系统已自动化解 {fmtNum(resolved)} 箱（备库 {fmtNum(resolvedPb)}{resolvedAlt > 0 ? ` + 跨线 ${fmtNum(resolvedAlt)}` : ''}）{netGap > 0 ? ` · 原 ${fmtNum(rawGap)} → 净缺口 ${fmtNum(netGap)} 箱` : ' · 缺口已全化解'}
            </span>
          )}
        </div>
        <div style={{ display: 'flex', gap: 8 }}>
          <button type="button" className="btn btn-xs" onClick={onOpenScorecard}>
            📊 跨部门记分卡
          </button>
          <button type="button" className="btn btn-xs" onClick={() => onNavigate('/decisions')}>
            全部异常中心 →
          </button>
          <button
            type="button"
            className="btn btn-xs btn-primary"
            disabled={Boolean(branchBusyKey)}
            onClick={() => {
              if (topCapRow) void openDecisionBranch(topCapRow);
              else onNavigate('/decisions');
            }}
          >
            {branchBusyKey ? '分支生成中…' : '一键生成处置分支'}
          </button>
        </div>
      </div>
      <div className="v136-card-scroll" style={{ padding: '0 14px 8px' }}>
        <table className="v136-table v136-cockpit-decision-table">
          <thead>
            <tr>
              <th style={{ width: 42 }}>序号</th>
              <th style={{ width: '21%' }}>问题 / SKU 与异常事项</th>
              <th style={{ width: 102 }}>异常类型</th>
              <th className="num" style={{ width: 118 }}>涉险金额 / 资金占用</th>
              <th style={{ width: '21%' }}>根因定位</th>
              <th style={{ width: '23%' }}>可执行决策建议</th>
              <th style={{ width: 168, textAlign: 'right' }}>处置动作</th>
            </tr>
          </thead>
          <tbody>
            {mergedRows.length === 0 && (
              <tr>
                <td colSpan={7} style={{ textAlign: 'center', color: '#64748b', padding: 14 }}>当前全厂产销均衡，暂无高优待决策异常</td>
              </tr>
            )}
            {mergedRows.map((row, idx) => {
              const expanded = expandedDecisionKey === row.key;
              return (
                <Fragment key={row.key}>
                  <tr
                    style={{ cursor: 'pointer' }}
                    onClick={() => setExpandedDecisionKey((cur) => (cur === row.key ? null : row.key))}
                    title="点击展开完整根因、建议与明细"
                  >
                    <td className="tnum" style={{ color: '#64748b', fontWeight: 600 }}>
                      {String(idx + 1).padStart(2, '0')}
                    </td>
                    <td style={{ fontWeight: 600, color: '#0f172a', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={row.title}>
                      <span style={{ marginRight: 4, color: '#94a3b8', fontSize: 10 }}>{expanded ? '▼' : '▸'}</span>
                      {row.title}
                    </td>
                    <td><span className={`v136-status ${row.tone}`}>● {row.typeLabel}</span></td>
                    <td className="num tnum" style={{ fontWeight: 700, color: row.amountKind === '资金占用' ? '#b45309' : '#0f172a', whiteSpace: 'nowrap' }}>
                      {row.amountYuan > 0 ? (
                        <span>
                          <small style={{ fontSize: 10, fontWeight: 500, color: '#64748b', marginRight: 3 }}>{row.amountKind}</small>
                          ¥{fmtNum(row.amountYuan / 10000, 1)}万
                        </span>
                      ) : '—'}
                    </td>
                    <td style={{ color: '#475569', fontSize: 12, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={row.rootCause}>{row.rootCause}</td>
                    <td style={{ color: '#1d4ed8', fontSize: 12, fontWeight: 500, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={row.suggestion}>💡 {row.suggestion}</td>
                    <td style={{ textAlign: 'right', whiteSpace: 'nowrap' }} onClick={(e) => e.stopPropagation()}>
                      <div style={{ display: 'inline-flex', gap: 6 }}>
                        <button
                          type="button"
                          className="btn btn-xs btn-primary"
                          disabled={branchBusyKey === row.key}
                          onClick={() => void openDecisionBranch(row)}
                        >
                          {branchBusyKey === row.key ? '算中…' : '生成分支'}
                        </button>
                        <button
                          type="button"
                          className="btn btn-xs"
                          onClick={row.onAction}
                          style={{ borderColor: '#bfdbfe', color: '#1d4ed8', background: '#eff6ff', fontWeight: 600 }}
                        >
                          {row.actionLabel}
                        </button>
                      </div>
                    </td>
                  </tr>
                  {expanded && (
                    <tr style={{ background: '#f8fafc' }}>
                      <td />
                      <td colSpan={6} style={{ padding: '10px 12px', fontSize: 12, color: '#334155', lineHeight: 1.65 }}>
                        <div><strong>完整根因：</strong>{row.rootCause}</div>
                        <div style={{ color: '#1d4ed8', marginTop: 4 }}><strong>执行建议：</strong>{row.suggestion}</div>
                        {row.subItems && row.subItems.length > 0 && (
                          <div style={{ marginTop: 8, paddingTop: 8, borderTop: '1px dashed #cbd5e1' }}>
                            <div style={{ fontWeight: 600, marginBottom: 4, color: '#475569' }}>包含的重点{slowStockLabel}明细（已去重归并，不再重复计行）：</div>
                            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 8 }}>
                              {row.subItems.map((si) => (
                                <span key={si.sku_id} className="pill pill-warn" style={{ fontSize: 11 }}>
                                  {si.sku_id} {si.sku_name} · {fmtNum(si.on_hand, 0)} {uom} · ¥{fmtNum(si.capital / 10000, 1)}万（{si.status}）
                                </span>
                              ))}
                            </div>
                          </div>
                        )}
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}
