import { fmtNum } from '../../api/client';
import { useTerminology } from '../../store/AppContext';
import type { ApsPlan, SmartBatchingSummary } from './apsTypes';

export interface AutonomyZonesSummary {
  green: { today_count: number; headline: string };
  yellow: { pending_count: number };
  red: { alert_count: number };
}

export interface ApsCompactKpiRibbonProps {
  mode: 'compact' | 'smart_batch_strip';
  horizonDays: number;
  plan?: ApsPlan;
  bottleneckLine?: { line_code: string; line_name: string; load_pct: number; risk_jobs?: number } | null;
  totalSetupAndCip: number;
  riskTotal: number;
  smartBatchingSummary?: SmartBatchingSummary;
  autonomyZones: AutonomyZonesSummary | null;
  smartBatchBusy: boolean;
  smartBatchOpen: boolean;
  uom: string;
  onToggleSmartBatchOpen: () => void;
  onApplySmartBatching: () => void;
  onExpandSummary: () => void;
  onNavigateDecisions: () => void;
}

export function ApsCompactKpiRibbon({
  mode,
  horizonDays,
  plan,
  bottleneckLine,
  totalSetupAndCip,
  riskTotal,
  smartBatchingSummary,
  autonomyZones,
  smartBatchBusy,
  smartBatchOpen,
  uom,
  onToggleSmartBatchOpen,
  onApplySmartBatching,
  onExpandSummary,
  onNavigateDecisions,
}: ApsCompactKpiRibbonProps) {
  const sb = smartBatchingSummary;
  const sbCounts = sb?.counts;
  const hasSb = Boolean(sbCounts && (sbCounts.absorbed_count > 0 || sbCounts.split_count > 0 || sbCounts.campaign_count > 0));

  const _t = useTerminology();
  const changeoverShort = _t('changeover_short_label', '换线/换型');
  if (mode === 'compact') {
    const planRecord = plan as unknown as Record<string, unknown> | undefined;
    const sMeta = planRecord?.solver_meta as { solver_status?: string; solve_time_ms?: number } | undefined;
    const reroutedCnt = Number(planRecord?.rerouted_jobs ?? 0);
    const atpUnlockedCnt = Number(planRecord?.atp_unlocked_jobs ?? 0);

    return (
      <div className="v153-aps-compact-ribbon" data-aps-compact-ribbon="1">
        <div className="v153-cr-metrics">
          <span className="v153-cr-item">
            <span>{horizonDays}天准时率</span>
            <strong className={`tnum ${Number(plan?.otd_pct ?? 0) >= 95 ? 'is-ok' : Number(plan?.otd_pct ?? 0) >= 88 ? 'is-warn' : 'is-risk'}`}>
              {fmtNum(plan?.otd_pct ?? 0, 1)}%
            </strong>
          </span>
          <span className="v153-cr-item">
            <span>瓶颈线</span>
            <strong className={`tnum ${Number(bottleneckLine?.load_pct ?? 0) >= 90 ? 'is-risk' : ''}`}>
              {bottleneckLine?.line_code || '—'} {fmtNum(bottleneckLine?.load_pct ?? 0, 1)}%
            </strong>
          </span>
          <span className="v153-cr-item">
            <span>{changeoverShort}</span>
            <strong className="tnum">{fmtNum(totalSetupAndCip, 1)}h</strong>
          </span>
          <span className="v153-cr-item">
            <span>交付风险</span>
            <strong className={`tnum ${riskTotal > 0 ? 'is-warn' : 'is-ok'}`}>{riskTotal} 笔</strong>
          </span>
          {reroutedCnt > 0 && (
            <span className="pill pill-info tnum" style={{ fontSize: 11 }} data-aps-rerouted-pill="1">
              ↪ 跨线救火 {reroutedCnt} 单
            </span>
          )}
          {atpUnlockedCnt > 0 && (
            <span className="pill pill-ok tnum" style={{ fontSize: 11 }} data-aps-atp-unlocked-pill="1" title="在途物料 ETA 早于或等于交期的工单已自动按到料日解锁排程">
              📦 在途解锁 {atpUnlockedCnt} 单
            </span>
          )}
          {sMeta?.solve_time_ms != null && sMeta.solve_time_ms > 0 && (
            <span className="v153-cr-item" title={`求解引擎状态：${sMeta.solver_status || 'OPTIMAL'}`}>
              <span>求解</span>
              <strong className="tnum">{fmtNum(sMeta.solve_time_ms, 0)}ms</strong>
            </span>
          )}
          {sbCounts && sbCounts.saved_setup_hours > 0 && (
            <span className="pill pill-ok tnum" style={{ fontSize: 11 }}>
              智能合批可省 {fmtNum(sbCounts.saved_setup_hours, 1)}h
            </span>
          )}
          {autonomyZones && (
            <button
              type="button"
              className="btn btn-xs btn-soft"
              style={{ fontSize: 11 }}
              onClick={onNavigateDecisions}
            >
              自治：🟢{autonomyZones.green.today_count} 🟡{autonomyZones.yellow.pending_count} 🔴{autonomyZones.red.alert_count}
            </button>
          )}
        </div>
        <div style={{ display: 'flex', gap: 6, alignItems: 'center' }}>
          {hasSb && (
            <button
              type="button"
              className="btn btn-xs btn-primary"
              disabled={smartBatchBusy}
              onClick={onApplySmartBatching}
            >
              {smartBatchBusy ? '执行中…' : '⚡ 智能合批'}
            </button>
          )}
          <button
            type="button"
            className="btn btn-xs btn-soft"
            data-aps-expand-summary="1"
            onClick={onExpandSummary}
          >
            展开 KPI 与约束详情 ▾
          </button>
        </div>
      </div>
    );
  }

  if (!hasSb && !autonomyZones) return null;

  return (
    <div className="v152-smart-batch-strip" data-testid="v152-smart-batch-strip">
      <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
        {hasSb && sbCounts && (
          <>
            <strong>智能合批与拆批建议</strong>
            <span className="pill pill-ok tnum">🟢 绿区可吸收 {sbCounts.absorbed_count} 笔（{fmtNum(sbCounts.absorbed_qty_total, 0)} {uom}）</span>
            <span className="pill pill-info tnum">✂️ 产线上限拆批 {sbCounts.split_count} 单</span>
            <span className="pill pill-warn tnum">🔗 跨线同工艺拼单 {sbCounts.campaign_count} 组（省 {fmtNum(sbCounts.saved_setup_hours, 1)}h）</span>
          </>
        )}
        {autonomyZones && (
          <button
            type="button"
            className="btn btn-xs btn-soft"
            style={{ borderColor: '#cbd5e1', color: '#0f172a' }}
            onClick={onNavigateDecisions}
            title={autonomyZones.green.headline}
          >
            分级自治：🟢 静默 {autonomyZones.green.today_count} · 🟡 待批 {autonomyZones.yellow.pending_count} · 🔴 预警 {autonomyZones.red.alert_count} →
          </button>
        )}
      </div>
      {hasSb && sb && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <button type="button" className="btn btn-xs" onClick={onToggleSmartBatchOpen}>
            {smartBatchOpen ? '收起明细 ▲' : '查看明细 ▼'}
          </button>
          <button
            type="button"
            className="btn btn-xs btn-primary"
            disabled={smartBatchBusy}
            onClick={onApplySmartBatching}
          >
            {smartBatchBusy ? '执行中…' : '⚡ 执行智能拆批与同工艺拼单'}
          </button>
        </div>
      )}
      {smartBatchOpen && sb && (
        <div style={{ width: '100%', paddingTop: 6, borderTop: '1px dashed #bae6fd', display: 'flex', flexDirection: 'column', gap: 4, fontSize: 11.5 }}>
          {sb.buffer_absorptions.slice(0, 5).map((a) => (
            <div key={`ab-${a.mo_id}`}>🟢 <strong>{a.mo_id}</strong> {a.sku_name}：{a.original_qty} → {a.scheduled_qty} {uom}（吸收 {a.absorbed_qty} {uom}）· {a.reason}</div>
          ))}
          {sb.lot_splits.slice(0, 5).map((sp) => (
            <div key={`sp-${sp.mo_id}`}>✂️ <strong>{sp.mo_id}</strong> {sp.sku_name}：{sp.primary_qty} + {sp.split_qty} {uom} · {sp.reason}</div>
          ))}
          {sb.cross_line_campaigns.slice(0, 5).map((c) => (
            <div key={`cmp-${c.campaign_id}`}>🔗 {c.summary}</div>
          ))}
        </div>
      )}
    </div>
  );
}
