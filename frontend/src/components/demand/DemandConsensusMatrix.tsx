import { useUnsavedGuard } from '../../hooks/useUnsavedGuard';
import type { Dispatch, SetStateAction } from 'react';
import { fmtNum } from '../../api/client';
import { extractYear, zeroSafe } from '../../utils/timeSeries';
import { formatWeekRange } from '../../utils/weekFormat';
import { skuOfNode } from './demandHelpers';
import type {
  Board,
  ChartPoint,
  ConsensusPreview,
  MatrixRow,
  Metric,
  ScopeData,
  ScopeNode,
} from './demandTypes';

export interface DemandConsensusMatrixProps {
  effectiveBoard: Board;
  scope: ScopeData;
  isSkuScope: boolean;
  selectedSkuId: string;
  selectedNode: ScopeNode | null;
  scopedLabel: string;
  nodeRatio: number;
  nodeFilter: (row: { sku_id: string; category: string }) => boolean;
  baseUom: string;
  fmtSignedQty: (v: number, unit?: string) => string;
  bulkPct: number;
  setBulkPct: (v: number) => void;
  busy: string;
  branchBusy: boolean;
  archived: boolean;
  matrixAggMode: 'auto' | 'month' | 'week';
  setMatrixAggMode: (m: 'auto' | 'month' | 'week') => void;
  selectedWeek: string;
  setSelectedWeek: (ws: string) => void;
  draftCell: Record<string, string>;
  setDraftCell: Dispatch<SetStateAction<Record<string, string>>>;
  draftPreview: ConsensusPreview | null;
  setDraftPreview: Dispatch<SetStateAction<ConsensusPreview | null>>;
  chartData: ChartPoint[];
  metric: Metric;
  anchorYear: number;
  reasonCode: string;
  setReasonCode: (v: string) => void;
  reasonText: string;
  setReasonText: (v: string) => void;
  confirmFreeze: boolean;
  setConfirmFreeze: (v: boolean) => void;
  confirmThreshold: boolean;
  setConfirmThreshold: (v: boolean) => void;
  sampleEventHint: string;
  activeDraftWeek: () => string;
  handleBulkAdjust: () => Promise<void>;
  openForecastBranchPreview: (title: string, payload: Record<string, unknown>) => Promise<void>;
  setBlocksDrawerOpen: (open: boolean) => void;
  handleSplit: () => Promise<void>;
  runConsensusPreview: () => Promise<void>;
  saveConsensusDraft: (weekArg?: string) => Promise<void>;
  discardDraft: (weekArg?: string) => void;
  navigate: (path: string) => void;
}

export function DemandConsensusMatrix({
  effectiveBoard,
  scope,
  isSkuScope,
  selectedSkuId,
  selectedNode,
  scopedLabel,
  nodeRatio,
  nodeFilter,
  baseUom,
  fmtSignedQty,
  bulkPct,
  setBulkPct,
  busy,
  branchBusy,
  archived,
  matrixAggMode,
  setMatrixAggMode,
  selectedWeek,
  setSelectedWeek,
  draftCell,
  setDraftCell,
  draftPreview,
  setDraftPreview,
  chartData,
  metric,
  anchorYear,
  reasonCode,
  setReasonCode,
  reasonText,
  setReasonText,
  confirmFreeze,
  setConfirmFreeze,
  confirmThreshold,
  setConfirmThreshold,
  sampleEventHint,
  activeDraftWeek,
  handleBulkAdjust,
  openForecastBranchPreview,
  setBlocksDrawerOpen,
  handleSplit,
  runConsensusPreview,
  saveConsensusDraft,
  discardDraft,
  navigate,
}: DemandConsensusMatrixProps) {
    useUnsavedGuard(Object.keys(draftCell).length > 0, '需求共识矩阵有未提交的草稿调整，离开后将丢失，确定继续吗？');

return (
    <section className="card v3-consensus-card">
      {/* 四项产销对账总览条（共识预测 / 实际排产 APS 回传 / 产销缺口 / 预测满足率）+ 批量按比例调参 */}
      {(() => {
        const rec = effectiveBoard.reconciliation_summary;
        const isScopedNode = Boolean(selectedNode && selectedNode.level !== 'root');
        const scopeCons = effectiveBoard.matrix.reduce((a, r) => {
          if (!isScopedNode) return a + r.consensus_qty;
          const raw = (scope?.flat_forecast ?? [])
            .filter((x) => x.week_start === r.week_start && nodeFilter(x))
            .reduce((acc, x) => acc + Number(x.current_qty || 0), 0);
          return a + Math.round(raw * nodeRatio);
        }, 0);
        const scopeAps = effectiveBoard.matrix.reduce((a, r) => {
          if (!isScopedNode) return a + Number(r.aps_scheduled_qty ?? 0);
          if (selectedNode?.level === 'category') {
            return a + Number(effectiveBoard.aps_feedback_by_cat?.[selectedNode.label]?.[r.week_start] ?? 0);
          }
          const sid = selectedSkuId;
          return a + Number(effectiveBoard.aps_feedback_by_sku?.[sid]?.[r.week_start] ?? 0) * nodeRatio;
        }, 0);
        const scopeManual = (scope?.flat_forecast ?? [])
          .filter((x) => nodeFilter(x))
          .reduce((acc, x) => {
            const evt = Number(x.event_qty || 0);
            const auto = Number(x.baseline_qty || 0) + Number(x.factor_qty || 0) + Math.max(0, evt) - Math.max(0, -evt);
            return acc + Math.round((Number(x.current_qty || 0) - auto) * nodeRatio);
          }, 0);
        const totalCons = isScopedNode
          ? scopeCons
          : (rec?.total_consensus_qty ?? effectiveBoard.matrix.reduce((a, r) => a + r.consensus_qty, 0));
        const totalAps = isScopedNode
          ? scopeAps
          : (rec?.total_aps_scheduled_qty ?? effectiveBoard.matrix.reduce((a, r) => a + Number(r.aps_scheduled_qty ?? 0), 0));
        const totalGap = rec?.total_supply_gap !== undefined && !isScopedNode ? Number(rec.total_supply_gap) : Math.round(totalAps - totalCons);
        const fulfillPct = rec?.fulfillment_rate_pct && !isScopedNode
          ? Number(rec.fulfillment_rate_pct)
          : (totalCons > 0 ? Math.min(100, Number(((totalAps / totalCons) * 100).toFixed(1))) : 100);
        const totalManual = isScopedNode ? scopeManual : (rec?.total_manual_adj_qty ?? 0);
        return (
          <div className="v3-recon-strip" data-demand-reconciliation="1">
            <div className="v3-recon-cards">
              <div className="v3-recon-card">
                <span>共识预测（未来 {effectiveBoard.matrix.length} 周）</span>
                <strong className="tnum" data-recon="consensus">{fmtNum(totalCons, 0)} {baseUom}</strong>
              </div>
              <div className="v3-recon-card">
                <span>可排产出（前2周APS实排 / 3–8周产能估算）</span>
                <strong className="tnum" data-recon="aps">{fmtNum(totalAps, 0)} {baseUom}</strong>
              </div>
              <div className={`v3-recon-card ${(!isSkuScope && rec?.net_gap_after_prebuild != null ? rec.net_gap_after_prebuild > 0 : totalGap < 0) ? 'is-neg' : 'is-ok'}`}>
                <span>
                  {!isSkuScope && rec?.net_gap_after_prebuild != null ? '备库后净缺口（与总览同源）' : '产销缺口（实排 − 共识）'}
                </span>
                <strong className="tnum" data-recon="gap">
                  {!isSkuScope && rec?.net_gap_after_prebuild != null
                    ? `${fmtNum(rec.net_gap_after_prebuild, 0)} ${baseUom}`
                    : `${totalGap > 0 ? `+${fmtNum(totalGap, 0)}` : fmtNum(totalGap, 0)} ${baseUom}`}
                </strong>
                <small className="sub-text">
                  {!isSkuScope && rec?.net_gap_after_prebuild != null
                    ? `实排差 ${fmtNum(totalGap, 0)} · 已提前备库化解 ${fmtNum(rec.prebuild_resolved_units ?? 0, 0)} ${baseUom}`
                    : `= ${fmtNum(totalAps, 0)} − ${fmtNum(totalCons, 0)}；人工调整合计 ${fmtSignedQty(totalManual)}`}
                </small>
              </div>
              <div className={`v3-recon-card ${fulfillPct < 90 ? 'is-neg' : 'is-ok'}`}>
                <span>预测满足率</span>
                <strong className="tnum" data-recon="fulfillment">{fmtNum(fulfillPct, 1)}%</strong>
              </div>
            </div>
            <div className="v3-bulk-adjust-bar">
              <span>范围：<strong>{scopedLabel}</strong></span>
              <label className="v3-netreq-field">
                <span>整体比例调整</span>
                <input
                  type="number"
                  min={-50}
                  max={100}
                  step={5}
                  value={bulkPct}
                  onChange={(e) => setBulkPct(Number(e.target.value) || 0)}
                  data-bulk-pct-input="1"
                />
                <em>%</em>
              </label>
              <button
                type="button"
                className="btn btn-sm btn-soft"
                disabled={busy === 'bulk' || archived}
                onClick={() => void handleBulkAdjust()}
                data-bulk-apply-btn="1"
              >
                {busy === 'bulk' ? '调参中…' : '应用比例调整'}
              </button>
              <button
                type="button"
                className="btn btn-sm btn-primary"
                disabled={branchBusy || archived}
                onClick={() => void openForecastBranchPreview(`批量预测调整试算（${scopedLabel} ${bulkPct >= 0 ? '+' : ''}${bulkPct}%）`, { scope_type: selectedNode?.level === 'category' ? 'category' : (isSkuScope ? 'sku' : 'all'), scope_value: isSkuScope ? selectedSkuId : (selectedNode?.level === 'category' ? selectedNode.label : ''), delta_pct: bulkPct })}
              >
                {branchBusy ? '试算中…' : '生成分支试算影响'}
              </button>
            </div>
          </div>
        );
      })()}

      <div className="card-head" data-consensus-matrix-card="1">
        <div>
          <h3 className="card-title">产销共识调整矩阵（S&amp;OP 需求协同表 · {isSkuScope ? `单 SKU 编辑：${scopedLabel}` : '集团共识编辑'}）</h3>
          <p className="v3-chart-subtitle">点击任意周次切换下方需求构成拆解 · 底部三行实时并列对账「实际排产 / 产销缺口 / 预测满足率」</p>
        </div>
        <div className="v3-consensus-actions">
          <span className="v3-count" data-matrix-version={effectiveBoard.version}>当前版本 {effectiveBoard.version}</span>
          {effectiveBoard.previous_version && <span className="v3-count" data-matrix-compare-version={effectiveBoard.previous_version}>对比基线 {effectiveBoard.previous_version}</span>}
          <button type="button" className="btn btn-xs v3-insight-trigger is-neutral" onClick={() => setBlocksDrawerOpen(true)}>
            📊 选中周拆解
          </button>
          {effectiveBoard.matrix.length > 13 && (
            <div className="seg-group" data-matrix-agg-toggle="1" title="长区间支持按月汇总一屏总览，切按周明细可逐格编辑">
              <button
                type="button"
                className={`seg-btn ${(matrixAggMode === 'month' || (matrixAggMode === 'auto' && effectiveBoard.matrix.length >= 26)) ? 'active' : ''}`}
                onClick={() => setMatrixAggMode('month')}
              >
                按月汇总
              </button>
              <button
                type="button"
                className={`seg-btn ${(matrixAggMode === 'week' || (matrixAggMode === 'auto' && effectiveBoard.matrix.length < 26)) ? 'active' : ''}`}
                onClick={() => setMatrixAggMode('week')}
              >
                按周编辑 ({effectiveBoard.matrix.length}周)
              </button>
            </div>
          )}
          <button className="btn btn-sm btn-soft" disabled={busy === 'split'} onClick={() => void handleSplit()}>
            {busy === 'split' ? '拆分中…' : '确认并自动拆分至下级 SKU'}
          </button>
        </div>
      </div>

      {(() => {
        const scopedRowOf = (row: MatrixRow) => {
          if (!selectedNode || selectedNode.level === 'root') {
            return {
              yoy: row.yoy_qty,
              baseline: row.baseline_qty,
              seasonal: row.seasonal_qty ?? 0,
              activity: row.activity_qty,
              manual: row.manual_adj_qty ?? 0,
              salesTarget: row.sales_target_qty,
              cons: row.consensus_qty,
              diff: row.diff_qty,
            };
          }
          const fr = (scope?.flat_forecast ?? []).filter((r) => r.week_start === row.week_start && nodeFilter(r));
          const baseline = Math.round(fr.reduce((a, r) => a + Number(r.baseline_qty || 0), 0) * nodeRatio);
          const seasonal = Math.round(fr.reduce((a, r) => a + Number(r.factor_qty || 0), 0) * nodeRatio);
          const activity = Math.round(fr.reduce((a, r) => a + Number(r.event_qty || 0), 0) * nodeRatio);
          const cons = Math.round(fr.reduce((a, r) => a + Number(r.current_qty || 0), 0) * nodeRatio);
          const manual = cons - (baseline + seasonal + activity);
          const salesTarget = Math.round(cons * 1.02);
          return {
            yoy: null as number | null,
            baseline,
            seasonal,
            activity,
            manual,
            salesTarget,
            cons,
            diff: manual,
          };
        };
        const showMonthlySummary = effectiveBoard.matrix.length > 13 && (matrixAggMode === 'month' || (matrixAggMode === 'auto' && effectiveBoard.matrix.length >= 26));
        if (showMonthlySummary) {
          const monthGroups = new Map<string, MatrixRow[]>();
          effectiveBoard.matrix.forEach((r) => {
            const mk = r.week_start.slice(0, 7);
            monthGroups.set(mk, [...(monthGroups.get(mk) || []), r]);
          });
          const mEntries = Array.from(monthGroups.entries()).map(([mk, rows]) => {
            const scopedRows = rows.map(scopedRowOf);
            const sumScoped = (fn: (s: ReturnType<typeof scopedRowOf>) => number) => scopedRows.reduce((a, s) => a + fn(s), 0);
            const cons = sumScoped((s) => s.cons);
            const apsQ = rows.reduce((a, r) => {
              if (!selectedNode || selectedNode.level === 'root') return a + Number(r.aps_scheduled_qty ?? 0);
              if (selectedNode.level === 'category') return a + Number(effectiveBoard.aps_feedback_by_cat?.[selectedNode.label]?.[r.week_start] ?? 0);
              const sid = skuOfNode(selectedNode.id);
              return a + Number(effectiveBoard.aps_feedback_by_sku?.[sid]?.[r.week_start] ?? 0) * nodeRatio;
            }, 0);
            const gap = zeroSafe(Math.round(apsQ - cons));
            const pct = cons > 0 ? Math.min(100, Number(((apsQ / cons) * 100).toFixed(1))) : 100;
            return {
              mk,
              year: mk.slice(0, 4),
              label: `${Number(mk.slice(5, 7))}月`,
              weeks: rows.length,
              firstWeek: rows[0].week_start,
              yoy: scopedRows.every((s) => s.yoy == null) ? null : sumScoped((s) => s.yoy ?? 0),
              baseline: sumScoped((s) => s.baseline),
              seasonal: sumScoped((s) => s.seasonal),
              activity: sumScoped((s) => s.activity),
              manual: sumScoped((s) => s.manual),
              salesTarget: sumScoped((s) => s.salesTarget),
              cons,
              diff: sumScoped((s) => s.diff),
              apsQ,
              gap,
              pct,
            };
          });
          const yrSpans: Array<{ yr: string; span: number }> = [];
          mEntries.forEach((m) => {
            const last = yrSpans[yrSpans.length - 1];
            if (last && last.yr === m.year) last.span += 1;
            else yrSpans.push({ yr: m.year, span: 1 });
          });
          return (
            <div className="tbl-wrap v3-matrix-wrap" data-matrix-monthly-summary="1">
              <div className="v3-dense-hint" style={{ marginBottom: 8 }}>
                当前为未来 {effectiveBoard.matrix.length} 周「按月汇总」总览视图（一屏免横滚）；点击右上角「按周编辑」可切换逐周单元格微调。
              </div>
              <table className="tbl v3-matrix">
                <thead>
                  <tr className="v3-matrix-year-row">
                    <th className="v3-matrix-label" rowSpan={2}>指标 / 月份</th>
                    {yrSpans.map((ys) => (
                      <th key={ys.yr} colSpan={ys.span} style={{ textAlign: 'center', fontWeight: 700, color: '#0f172a', background: '#f1f5f9', borderBottom: '1px solid #cbd5e1' }}>
                        {ys.yr}年
                      </th>
                    ))}
                  </tr>
                  <tr>
                    {mEntries.map((m) => (
                      <th key={m.mk} onClick={() => { setSelectedWeek(m.firstWeek); setMatrixAggMode('week'); }} title="点击切换至该月按周编辑">
                        {m.label}<small style={{ display: 'block', fontWeight: 400, color: '#94a3b8' }}>{m.weeks}周</small>
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  <tr><td className="v3-matrix-label">去年同期实绩（YoY）</td>{mEntries.map((m) => <td key={m.mk} className="tnum">{m.yoy == null ? '—' : fmtNum(m.yoy, 0)}</td>)}</tr>
                  <tr><td className="v3-matrix-label">系统统计基线预测</td>{mEntries.map((m) => <td key={m.mk} className="tnum">{fmtNum(m.baseline, 0)}</td>)}</tr>
                  <tr><td className="v3-matrix-label">季节 / 因子修正</td>{mEntries.map((m) => <td key={m.mk} className={`tnum ${m.seasonal !== 0 ? 'is-up' : ''}`}>{fmtSignedQty(m.seasonal)}</td>)}</tr>
                  <tr><td className="v3-matrix-label">已确认活动净增量</td>{mEntries.map((m) => <td key={m.mk} className={`tnum ${m.activity !== 0 ? 'is-up' : ''}`}>{fmtSignedQty(m.activity)}</td>)}</tr>
                  <tr className="is-manual-adj"><td className="v3-matrix-label">人工调整（独立行）</td>{mEntries.map((m) => <td key={m.mk} className={`tnum ${m.manual !== 0 ? 'is-up' : ''}`}>{fmtSignedQty(m.manual)}</td>)}</tr>
                  <tr><td className="v3-matrix-label">销售申报目标</td>{mEntries.map((m) => <td key={m.mk} className="tnum">{fmtNum(m.salesTarget, 0)}</td>)}</tr>
                  <tr className="is-consensus"><td className="v3-matrix-label">最终共识预测（月合计）</td>{mEntries.map((m) => <td key={m.mk} className="tnum"><strong>{fmtNum(m.cons, 0)}</strong></td>)}</tr>
                  <tr><td className="v3-matrix-label">较上周发布版变动</td>{mEntries.map((m) => <td key={m.mk} className={`tnum ${m.diff > 0 ? 'is-up' : m.diff < 0 ? 'is-down' : ''}`}>{fmtSignedQty(m.diff)}</td>)}</tr>
                  <tr className="is-aps-feedback"><td className="v3-matrix-label">实际排产（APS 回传）</td>{mEntries.map((m) => <td key={m.mk} className="tnum"><strong>{fmtNum(m.apsQ, 0)}</strong></td>)}</tr>
                  <tr className="is-supply-gap"><td className="v3-matrix-label">产销缺口（实际排产 − 共识）</td>{mEntries.map((m) => <td key={m.mk} className={`tnum ${m.gap < 0 ? 'is-gap-neg' : 'is-gap-ok'}`}>{m.gap > 0 ? `+${fmtNum(m.gap, 0)}` : fmtNum(m.gap, 0)}</td>)}</tr>
                  <tr className="is-fulfill-rate"><td className="v3-matrix-label">预测满足率（实排 ÷ 共识）</td>{mEntries.map((m) => <td key={m.mk} className={`tnum ${m.pct < 85 ? 'is-gap-neg' : m.pct < 96 ? 'is-warn' : 'is-gap-ok'}`}><strong>{fmtNum(m.pct, 1)}%</strong></td>)}</tr>
                </tbody>
              </table>
            </div>
          );
        }
        const weekYrSpans: Array<{ yr: string; span: number }> = [];
        effectiveBoard.matrix.forEach((row) => {
          const yr = extractYear(row.week_start) || '2026';
          const last = weekYrSpans[weekYrSpans.length - 1];
          if (last && last.yr === yr) last.span += 1;
          else weekYrSpans.push({ yr, span: 1 });
        });
        return (
          <div className="tbl-wrap v3-matrix-wrap">
            <table className="tbl v3-matrix">
              <thead>
                <tr className="v3-matrix-year-row">
                  <th className="v3-matrix-label" rowSpan={2}>指标 / 周次</th>
                  {weekYrSpans.map((ys) => (
                    <th key={ys.yr} colSpan={ys.span} style={{ textAlign: 'center', fontWeight: 700, color: '#0f172a', background: '#f1f5f9', borderBottom: '1px solid #cbd5e1' }}>
                      {ys.yr}年
                    </th>
                  ))}
                </tr>
                <tr>
                  {effectiveBoard.matrix.map((row) => (
                    <th key={row.week_start} className={row.week_start === selectedWeek ? 'is-selected' : ''} onClick={() => setSelectedWeek(row.week_start)}>
                      {row.week_label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td className="v3-matrix-label">去年同期实绩（YoY）</td>
                  {effectiveBoard.matrix.map((row) => {
                    const sc = scopedRowOf(row);
                    return <td key={row.week_start}>{sc.yoy == null ? '—' : fmtNum(sc.yoy, 0)}</td>;
                  })}
                </tr>
                <tr>
                  <td className="v3-matrix-label">系统统计基线预测</td>
                  {effectiveBoard.matrix.map((row) => <td key={row.week_start}>{fmtNum(scopedRowOf(row).baseline, 0)}</td>)}
                </tr>
                <tr>
                  <td className="v3-matrix-label" title="含白名单天气/季节因子、同类促销蚕食与促后回落（已自动剔除与已采纳活动重叠的促销因子防重算，边际叠加 ±35% 护栏）">季节 / 因子修正</td>
                  {effectiveBoard.matrix.map((row) => {
                    const sv = scopedRowOf(row).seasonal;
                    return <td key={row.week_start} className={sv !== 0 ? 'is-up' : ''} title="已自动去重重叠促销因子，含加权天气、同类蚕食与促后囤货回落（±35% 护栏）">{fmtSignedQty(sv)}</td>;
                  })}
                </tr>
                <tr>
                  <td className="v3-matrix-label">已确认活动净增量</td>
                  {effectiveBoard.matrix.map((row) => {
                    const av = scopedRowOf(row).activity;
                    return <td key={row.week_start} className={av !== 0 ? 'is-up' : ''}>{fmtSignedQty(av)}</td>;
                  })}
                </tr>
                <tr className="is-manual-adj" data-manual-adj-row="1">
                  <td className="v3-matrix-label">人工调整（独立行）</td>
                  {effectiveBoard.matrix.map((row) => {
                    const mv = scopedRowOf(row).manual;
                    return (
                      <td key={row.week_start} className={mv !== 0 ? 'is-up' : ''} title="人工调整 = 最终共识 − (统计基线 + 季节/因子 + 活动 − 促后透支)">
                        {fmtSignedQty(mv)}
                      </td>
                    );
                  })}
                </tr>
                <tr>
                  <td className="v3-matrix-label">销售申报目标</td>
                  {effectiveBoard.matrix.map((row) => <td key={row.week_start}>{fmtNum(scopedRowOf(row).salesTarget, 0)}</td>)}
                </tr>
                <tr className="is-consensus">
                  <td className="v3-matrix-label">
                    {isSkuScope ? `${scopedLabel} 共识预测` : '最终共识预测'} <span className="v3-edit-hint">可编辑</span>
                  </td>
                  {effectiveBoard.matrix.map((row, colIdx) => {
                    const fr = (scope?.flat_forecast ?? []).filter((r) => r.week_start === row.week_start && nodeFilter(r));
                    const skuWeekVal = isSkuScope
                      ? Math.round(fr.reduce((acc, r) => acc + r.current_qty, 0) * nodeRatio)
                      : Math.round(row.consensus_qty);
                    const skuManual = isSkuScope
                      ? Math.round(fr.reduce((acc, r) => {
                          const evt = Number(r.event_qty || 0);
                          return acc + Number(r.current_qty || 0) - (Number(r.baseline_qty || 0) + Number(r.factor_qty || 0) + Math.max(0, evt) - Math.max(0, -evt));
                        }, 0) * nodeRatio)
                      : (row.manual_adj_qty ?? 0);
                    return (
                      <td key={row.week_start} className={`${row.week_start === selectedWeek ? 'is-selected' : ''} ${draftCell[row.week_start] != null ? 'is-draft-cell' : ''}`}>
                        <input
                          type="number"
                          className={`v3-cell-input tnum ${draftCell[row.week_start] != null ? 'is-draft' : ''} ${skuManual !== 0 ? 'is-edited' : ''}`}
                          data-consensus-week={row.week_start}
                          value={draftCell[row.week_start] ?? skuWeekVal}
                          onChange={(e) => {
                            const v = e.target.value;
                            setDraftCell((prev) => ({ ...prev, [row.week_start]: v }));
                            setDraftPreview((prev) => (prev && prev.week_start === row.week_start ? null : prev));
                          }}
                          onBlur={() => { if (draftCell[row.week_start] != null) setSelectedWeek(row.week_start); }}
                          onPaste={(e) => {
                            const raw = e.clipboardData?.getData('text') || '';
                            const parts = raw.trim().split(/[\t,\n]+/).map((s) => s.trim()).filter(Boolean);
                            if (parts.length > 1) {
                              e.preventDefault();
                              setDraftCell((prev) => {
                                const next = { ...prev };
                                parts.forEach((val, offset) => {
                                  const targetRow = effectiveBoard.matrix[colIdx + offset];
                                  if (targetRow && !Number.isNaN(Number(val))) next[targetRow.week_start] = val;
                                });
                                return next;
                              });
                            }
                          }}
                          onKeyDown={(e) => {
                            if (e.key === 'Enter') { setSelectedWeek(row.week_start); (e.target as HTMLInputElement).blur(); }
                            else if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
                              const nextIdx = e.key === 'ArrowRight' ? colIdx + 1 : colIdx - 1;
                              const targetRow = effectiveBoard.matrix[nextIdx];
                              if (targetRow) {
                                e.preventDefault();
                                const el = document.querySelector<HTMLInputElement>(`input[data-consensus-week="${targetRow.week_start}"]`);
                                el?.focus();
                                el?.select();
                              }
                            }
                          }}
                          disabled={archived || busy === `cell-${row.week_start}`}
                          title="草稿编辑不会失焦直写；请在矩阵下方填写原因码 → 试算 → 保存生效"
                        />
                        {draftCell[row.week_start] != null && <span className="v3-draft-badge">草稿</span>}
                        {skuManual !== 0 && draftCell[row.week_start] == null && <span className="v3-edit-badge" title={`已生效人工调整 ${fmtSignedQty(skuManual)}`}>已调</span>}
                      </td>
                    );
                  })}
                </tr>
                <tr>
                  <td className="v3-matrix-label">较上周发布版变动（Diff vs {effectiveBoard.previous_version || 'v0.9'}）</td>
                  {effectiveBoard.matrix.map((row) => {
                    if (!isSkuScope) {
                      return <td key={row.week_start} className={row.diff_qty > 0 ? 'is-up' : row.diff_qty < 0 ? 'is-down' : ''}>{fmtSignedQty(row.diff_qty)}</td>;
                    }
                    const fr = (scope?.flat_forecast ?? []).filter((r) => r.week_start === row.week_start && nodeFilter(r));
                    const curSku = Math.round(fr.reduce((a, r) => a + Number(r.current_qty || 0), 0) * nodeRatio);
                    const autoSku = Math.round(fr.reduce((a, r) => {
                      const evt = Number(r.event_qty || 0);
                      return a + Number(r.baseline_qty || 0) + Number(r.factor_qty || 0) + Math.max(0, evt) - Math.max(0, -evt);
                    }, 0) * nodeRatio);
                    const skuDiff = curSku - autoSku;
                    return <td key={row.week_start} className={skuDiff > 0 ? 'is-up' : skuDiff < 0 ? 'is-down' : ''}>{fmtSignedQty(skuDiff)}</td>;
                  })}
                </tr>
                {(() => {
                  const scopeApsByWk = (ws: string, row: MatrixRow): number => {
                    if (!selectedNode || selectedNode.level === 'root') {
                      return Number(row.aps_scheduled_qty ?? 0);
                    }
                    if (selectedNode.level === 'category') {
                      return Number(effectiveBoard.aps_feedback_by_cat?.[selectedNode.label]?.[ws] ?? 0);
                    }
                    const sid = skuOfNode(selectedNode.id);
                    return Number(effectiveBoard.aps_feedback_by_sku?.[sid]?.[ws] ?? 0) * nodeRatio;
                  };
                  const scopeDemByWk = (ws: string, row: MatrixRow): number => {
                    if (!selectedNode || selectedNode.level === 'root') return row.consensus_qty;
                    const pt = chartData.find((c) => c.key === ws && c.phase === 'forecast');
                    if (pt && pt.consensus != null && metric === 'qty') return pt.consensus;
                    const rawSum = scope.flat_forecast
                      .filter((r) => r.week_start === ws && nodeFilter(r))
                      .reduce((acc, r) => acc + r.current_qty, 0);
                    return Math.round(rawSum * nodeRatio);
                  };
                  return (
                    <>
                      <tr className="is-aps-feedback">
                        <td className="v3-matrix-label">
                          实际排产（APS 回传）
                          <button type="button" className="v3-inline-jump" onClick={() => navigate('/aps')}>去排产 →</button>
                        </td>
                        {effectiveBoard.matrix.map((row) => (
                          <td key={row.week_start} className="tnum">
                            <strong>{fmtNum(scopeApsByWk(row.week_start, row), 0)}</strong>
                          </td>
                        ))}
                      </tr>
                      <tr className="is-supply-gap">
                        <td className="v3-matrix-label">
                          产销缺口（实际排产 − 共识预测）
                          <button type="button" className="v3-inline-jump" onClick={() => navigate('/sop')}>去调拨 →</button>
                        </td>
                        {effectiveBoard.matrix.map((row) => {
                          const gap = zeroSafe(Math.round(scopeApsByWk(row.week_start, row) - scopeDemByWk(row.week_start, row)));
                          return (
                            <td
                              key={row.week_start}
                              className={`tnum ${gap < 0 ? 'is-gap-neg' : 'is-gap-ok'}`}
                              title={gap < 0 ? `供给缺口 ${fmtNum(gap, 0)}，建议前往库存调拨或 APS 加班/提速` : '产能满足共识需求'}
                            >
                              {gap > 0 ? `+${fmtNum(gap, 0)}` : fmtNum(gap, 0)}
                            </td>
                          );
                        })}
                      </tr>
                      <tr className="is-fulfill-rate">
                        <td className="v3-matrix-label">预测满足率（实排 ÷ 共识）</td>
                        {effectiveBoard.matrix.map((row) => {
                          const dem = scopeDemByWk(row.week_start, row);
                          const apsQ = scopeApsByWk(row.week_start, row);
                          const pct = dem > 0 ? Math.min(100, Number(((apsQ / dem) * 100).toFixed(1))) : 100;
                          return (
                            <td key={row.week_start} className={`tnum ${pct < 85 ? 'is-gap-neg' : pct < 96 ? 'is-warn' : 'is-gap-ok'}`}>
                              <strong>{fmtNum(pct, 1)}%</strong>
                            </td>
                          );
                        })}
                      </tr>
                    </>
                  );
                })()}
              </tbody>
            </table>
          </div>
        );
      })()}

      {(() => {
        const ws = activeDraftWeek();
        const pv = draftPreview && draftPreview.week_start === ws ? draftPreview : null;
        const row = ws ? effectiveBoard.matrix.find((r) => r.week_start === ws) : undefined;
        const currentQty = ws && isSkuScope
          ? Math.round((scope?.flat_forecast ?? [])
              .filter((r) => r.week_start === ws && nodeFilter(r))
              .reduce((a, r) => a + Number(r.current_qty || 0), 0) * nodeRatio)
          : (row?.consensus_qty ?? 0);
        const draftVal = ws && draftCell[ws] != null ? Number(draftCell[ws]) : null;
        const hasDraft = Boolean(ws);
        return (
          <div className={`v3-consensus-gov ${hasDraft ? 'is-active' : ''}`} data-consensus-gov="1">
            <div className="v3-gov-head">
              <strong>共识编辑治理台</strong>
              {hasDraft ? (
                <span className="v3-gov-draft-pill">草稿周：{row ? formatWeekRange(ws, anchorYear) : ws} · 当前生效 {fmtNum(currentQty, 0)} {baseUom} → 草稿 {draftVal != null && Number.isFinite(draftVal) ? fmtNum(draftVal, 0) : '—'} {baseUom}（失焦不直写）</span>
              ) : (
                <span className="sub-text">在此手工修正预测（必须填原因码 → 试算草稿 → 保存生效）；保存后自动传导至「产销平衡 /sop」重算库存水位与补产缺口（不强改已冻结车间工单；突发急单请走顶部「多因子沙箱」）。</span>
              )}
            </div>
            {hasDraft && (
              <>
                <div className="v3-gov-form">
                  <label className="v3-gov-field">
                    <span>原因码（必填）</span>
                    <select className="ctx-select" value={reasonCode} onChange={(e) => { setReasonCode(e.target.value); setDraftPreview(null); }}>
                      <option value="PROMO">PROMO · 促销/大促活动</option>
                      <option value="CHANNEL">CHANNEL · 渠道铺货/压货</option>
                      <option value="SUPPLY">SUPPLY · 供给/缺料约束</option>
                      <option value="SEASON">SEASON · 季节/节庆判断修正</option>
                      <option value="NEW_PRODUCT">NEW_PRODUCT · 新品导入/冷启动</option>
                      <option value="OTHER">OTHER · 其他业务判断</option>
                    </select>
                  </label>
                  <label className="v3-gov-field is-grow">
                    <span>原因说明（必填）</span>
                    <input
                      type="text"
                      className="text-input"
                      placeholder={sampleEventHint}
                      value={reasonText}
                      onChange={(e) => setReasonText(e.target.value)}
                      data-gov-reason-text="1"
                    />
                  </label>
                  <div className="v3-gov-actions">
                    <button type="button" className="btn btn-sm btn-soft" disabled={busy === `preview-${ws}`} onClick={() => void runConsensusPreview()} data-gov-preview-btn="1">
                      {busy === `preview-${ws}` ? '试算中…' : '① 试算草稿'}
                    </button>
                    <button type="button" className="btn btn-sm btn-soft" disabled={branchBusy} onClick={() => void openForecastBranchPreview(`共识预测调整试算（${isSkuScope ? selectedSkuId : '集团'} · ${ws}）`, { sku_id: isSkuScope && selectedSkuId ? selectedSkuId : 'ALL', week_start: ws, consensus_qty: draftVal ?? currentQty, reason_code: reasonCode, reason_text: reasonText })}>
                      生成分支试算影响
                    </button>
                    <button type="button" className="btn btn-sm btn-primary" disabled={!pv || busy === `cell-${ws}`} onClick={() => void saveConsensusDraft(ws)} data-gov-save-btn="1">
                      {busy === `cell-${ws}` ? '保存中…' : '② 保存生效'}
                    </button>
                    <button type="button" className="btn btn-sm" onClick={() => discardDraft(ws)} data-gov-discard-btn="1">放弃草稿</button>
                  </div>
                </div>
                {pv && (
                  <div className="v3-gov-preview" data-consensus-preview="1">
                    <div className="v3-gov-calc-row">
                      <span>系统建议 = 基线 <strong>{fmtNum(pv.baseline_qty, 0)}</strong></span>
                      <span>+ 季节/因子 <strong>{fmtSignedQty(pv.seasonal_qty)}</strong></span>
                      <span>+ 活动 <strong>{fmtSignedQty(pv.activity_qty)}</strong></span>
                      <span>− 促后透支 <strong>{fmtNum(pv.pullforward_qty, 0)}</strong></span>
                      <span>= 系统建议 <strong>{fmtNum(pv.auto_qty, 0)}</strong></span>
                      <span className="is-manual">+ 人工调整 <strong>{fmtSignedQty(pv.manual_adj_qty)}</strong></span>
                      <span>= 草稿共识 <strong>{fmtNum(pv.proposed_consensus_qty, 0)}</strong> {baseUom}</span>
                      <span className={Math.abs(pv.delta_pct_vs_auto) > 30 ? 'is-warn' : ''}>较系统建议 {pv.delta_pct_vs_auto >= 0 ? '+' : ''}{pv.delta_pct_vs_auto}%</span>
                    </div>
                    {(pv.frozen || pv.threshold_exceeded) && (
                      <div className="v3-gov-warnings">
                        {pv.warnings.map((w, i) => <div key={i}>⚠ {w}</div>)}
                        <div className="v3-gov-confirm-row">
                          {pv.frozen && (
                            <label><input type="checkbox" checked={confirmFreeze} onChange={(e) => setConfirmFreeze(e.target.checked)} data-confirm-freeze="1" /> 确认在冻结期（{pv.freeze_weeks.join('、')}）内修改并留痕</label>
                          )}
                          {pv.threshold_exceeded && (
                            <label><input type="checkbox" checked={confirmThreshold} onChange={(e) => setConfirmThreshold(e.target.checked)} data-confirm-threshold="1" /> 确认本次大幅越界（±30% 以上）的业务依据</label>
                          )}
                        </div>
                      </div>
                    )}
                    <div className="sub-text">试算不落库；点击「保存生效」后写入生效版本、记录原因码与操作人，刷新后仍持久化，可在「变更历史」一键还原。</div>
                  </div>
                )}
              </>
            )}
          </div>
        );
      })()}
    </section>
  );
}
