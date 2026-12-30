import { fmtNum } from '../../api/client';

export interface RecomputeKpiSnap {
  otd_pct: number;
  load_pct: number;
  setup_cip_hours: number;
  bottleneck_line: string;
  bottleneck_load_pct: number;
  late_jobs: number;
  risk_jobs: number;
}

export interface RecomputeReceiptData {
  mode: string;
  mode_label: string;
  cleared_manual_pins: number;
  synced_new_orders: number;
  otd_before: number;
  otd_after: number;
  load_before: number;
  load_after: number;
  before_kpi?: RecomputeKpiSnap;
  after_kpi?: RecomputeKpiSnap;
  changed_count?: number;
  no_change?: boolean;
  moved_mo_ids?: string[];
  frozen_preserved_count?: number;
  manual_preserved_mos?: string[];
  manual_adjusted_mos?: string[];
  snapshot_id?: string;
  version_tag?: string;
  headline?: string;
}

export interface ApsRecomputeReceiptBannerProps {
  receipt: RecomputeReceiptData | null;
  onlyChangedActive: boolean;
  onToggleOnlyChanged: () => void;
  onUndo: () => void;
  onDismiss: () => void;
}

export function ApsRecomputeReceiptBanner({
  receipt,
  onlyChangedActive,
  onToggleOnlyChanged,
  onUndo,
  onDismiss,
}: ApsRecomputeReceiptBannerProps) {
  if (!receipt) return null;
  const changed = Number(receipt.changed_count ?? receipt.moved_mo_ids?.length ?? 0);
  const noChange = Boolean(receipt.no_change ?? (changed === 0 && receipt.cleared_manual_pins === 0 && receipt.synced_new_orders === 0));
  const bk = receipt.before_kpi;
  const ak = receipt.after_kpi;
  const deltaStr = (a: number, b: number, unit: string, lowerBetter = false) => {
    const d = Number((b - a).toFixed(1));
    if (Math.abs(d) < 0.05) return '无变化';
    const good = lowerBetter ? d < 0 : d > 0;
    return <span style={{ color: good ? '#059669' : '#dc2626', fontWeight: 700 }}>{d > 0 ? `+${d}` : d}{unit}</span>;
  };

  return (
    <div
      data-testid="aps-recompute-receipt"
      style={{
        display: 'flex',
        flexDirection: 'column',
        gap: 6,
        padding: '9px 14px',
        marginBottom: 8,
        borderRadius: 10,
        background: noChange ? '#f0fdf4' : '#eff6ff',
        border: `1px solid ${noChange ? '#86efac' : '#93c5fd'}`,
        fontSize: 12,
        color: '#0f172a',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        <strong style={{ color: noChange ? '#166534' : '#1d4ed8' }}>
          {noChange ? '✓ 重算完成（无变化）' : '⚡ 重排结果回执'}
        </strong>
        <span>
          {receipt.headline || (noChange
            ? `已按最新实况重算完成：当前计划仍为最优解，0 张工单发生移动（冻结区 ${receipt.frozen_preserved_count ?? 0} 张零扰动）`
            : `重排完成：共调整 ${changed} 张工单 · 冻结区 ${receipt.frozen_preserved_count ?? 0} 张零扰动`)}
        </span>
        {receipt.version_tag && (
          <span className="pill pill-info tnum" style={{ fontSize: 11 }}>
            已记入版本 {receipt.version_tag}
          </span>
        )}
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, alignItems: 'center' }}>
          {changed > 0 && (
            <button
              type="button"
              className={`btn btn-xs ${onlyChangedActive ? 'btn-primary' : 'btn-soft'}`}
              data-testid="aps-recompute-filter-changed"
              onClick={onToggleOnlyChanged}
            >
              {onlyChangedActive ? '显示全部工单' : `只看本次变化 (${changed})`}
            </button>
          )}
          {!noChange && (
            <button type="button" className="btn btn-xs btn-soft" onClick={onUndo}>
              ↩ 撤销本次重排
            </button>
          )}
          <button type="button" className="btn btn-xs btn-ghost" onClick={onDismiss}>
            关闭
          </button>
        </div>
      </div>

      {bk && ak && !noChange && (
        <div style={{ display: 'flex', gap: 16, flexWrap: 'wrap', fontSize: 11.5, color: '#334155' }} className="tnum">
          <span>14天准时率：<b>{fmtNum(bk.otd_pct, 1)}%</b> → <b>{fmtNum(ak.otd_pct, 1)}%</b>（{deltaStr(bk.otd_pct, ak.otd_pct, 'pp')}）</span>
          <span>换线/换型：<b>{fmtNum(bk.setup_cip_hours, 1)}h</b> → <b>{fmtNum(ak.setup_cip_hours, 1)}h</b>（{deltaStr(bk.setup_cip_hours, ak.setup_cip_hours, 'h', true)}）</span>
          <span>交付风险：<b>{bk.risk_jobs}笔</b> → <b>{ak.risk_jobs}笔</b>（{deltaStr(bk.risk_jobs, ak.risk_jobs, '笔', true)}）</span>
          <span>瓶颈负荷：<b>{bk.bottleneck_line} {fmtNum(bk.bottleneck_load_pct, 1)}%</b> → <b>{ak.bottleneck_line} {fmtNum(ak.bottleneck_load_pct, 1)}%</b></span>
          {(receipt.manual_preserved_mos?.length || 0) > 0 && (
            <span>保留人工干预：<b>{receipt.manual_preserved_mos?.length} 单</b></span>
          )}
          {(receipt.manual_adjusted_mos?.length || 0) > 0 && (
            <span style={{ color: '#b45309' }}>人工干预被调整：<b>{receipt.manual_adjusted_mos?.length} 单</b></span>
          )}
        </div>
      )}
    </div>
  );
}
