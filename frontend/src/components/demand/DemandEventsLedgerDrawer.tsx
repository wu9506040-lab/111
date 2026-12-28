import { fmtNum } from '../../api/client';
import { SlideDrawer } from '../SlideDrawer';
import { TermTip } from '../TermTip';
import { weekLabel } from './demandHelpers';
import type { Activity, AnomalyFilterEntry, DemandSkuRow, ScopeNode, SkuDetail } from './demandTypes';

export interface DemandEventsLedgerDrawerProps {
  eventsOpen: boolean;
  onCloseEvents: () => void;
  eventLoading: boolean;
  eventRows: Activity[];
  onEventDecision: (activity: Activity, decision: 'adopt' | 'reject') => void;

  ledgerOpen: boolean;
  onCloseLedger: () => void;
  scopedRow: DemandSkuRow | null;
  scopedLabel: string;
  futureN: number;
  activeFutureN: number;
  ledgerRows: DemandSkuRow[];
  ledgerBase: number;
  ledgerFactor: number;
  ledgerEvent: number;
  ledgerPull: number;
  ledgerTotal: number;
  ledgerFormulaPlain: string;
  scopeWape: number;
  summaryFva?: number | null;
  overviewVersion: string;
  firstWeek?: string;
  detail: SkuDetail | null;
  ledgerTop: DemandSkuRow[];
  ledgerAnomalies: DemandSkuRow[];
  horizonBySku: Map<string, number>;
  anomalyFilters: AnomalyFilterEntry[];
  selectedNode: ScopeNode | null;
  uom: string;
  fmtSignedQty: (v: number, unit?: string) => string;
  onOpenLedgerSku: (skuId: string) => void;
}

export function DemandEventsLedgerDrawer({
  eventsOpen,
  onCloseEvents,
  eventLoading,
  eventRows,
  onEventDecision,
  ledgerOpen,
  onCloseLedger,
  scopedRow,
  scopedLabel,
  futureN,
  activeFutureN,
  ledgerRows,
  ledgerBase,
  ledgerFactor,
  ledgerEvent,
  ledgerPull,
  ledgerTotal,
  ledgerFormulaPlain,
  scopeWape,
  summaryFva,
  overviewVersion,
  firstWeek,
  detail,
  ledgerTop,
  ledgerAnomalies,
  horizonBySku,
  anomalyFilters,
  selectedNode,
  uom,
  fmtSignedQty,
  onOpenLedgerSku,
}: DemandEventsLedgerDrawerProps) {
  return (
    <>
      <SlideDrawer
        open={eventsOpen}
        onClose={onCloseEvents}
        title="待确认商业活动"
        subtitle={`需求侧待审 ${eventRows.length} 条 · 产线超载/缺料等供给侧异常不在本清单`}
        width={520}
      >
        <div className="v3-event-drawer">
          {eventLoading ? (
            <div className="empty-state">加载中…</div>
          ) : eventRows.length === 0 ? (
            <div className="empty-state">暂无待确认需求侧活动</div>
          ) : eventRows.map((a) => (
            <div className="v3-event-drawer-item" key={a.event_id}>
              <div className="v3-event-drawer-head">
                <span className="pill pill-warn">{a.event_type}</span>
                <strong>{a.event_id}</strong>
                <span>{fmtSignedQty(a.total_impact)}</span>
              </div>
              <div className="v3-event-drawer-sku">{a.sku_name} · {a.sku_id} · {a.owner || '—'}</div>
              <p>{a.reason}</p>
              <div className="v3-event-drawer-actions">
                <button className="btn btn-sm btn-primary" onClick={() => onEventDecision(a, 'adopt')}>纳入预测</button>
                <button className="btn btn-sm" onClick={() => onEventDecision(a, 'reject')}>忽略</button>
              </div>
            </div>
          ))}
        </div>
      </SlideDrawer>

      <SlideDrawer
        open={ledgerOpen}
        onClose={onCloseLedger}
        title={scopedRow ? `${scopedRow.sku_name} · 为什么是这个数` : `${scopedLabel} · 为什么是这个数`}
        subtitle={scopedRow ? `${scopedRow.sku_id} · ${scopedRow.category} · 未来 ${futureN} 周` : `${ledgerRows.length} 个 SKU 聚合 · 未来 ${futureN} 周 · 分层级汇总`}
        width={500}
      >
        {scopedRow ? (
          <div className="v3-ledger">
            <div className="v3-ledger-head">
              <div><span>历史统计基线</span><strong>{fmtNum(ledgerBase, 0)}</strong></div>
              <div><span>季节与因子贡献</span><strong>{fmtSignedQty(ledgerFactor)}</strong></div>
              <div><span>已采纳商业活动</span><strong>{fmtSignedQty(ledgerEvent)}</strong></div>
              <div className="is-pull"><span>促后透支（回落）</span><strong>{ledgerPull > 0 ? `−${fmtNum(ledgerPull, 0)}` : '0'}</strong></div>
              <div className="is-total"><span>最终预测</span><strong>{fmtNum(ledgerTotal, 0)} {uom}</strong></div>
            </div>
            <div className="v3-ledger-formula">{ledgerFormulaPlain}（未来 {activeFutureN} 周 · 与顶部 KPI、共识矩阵合计一致）</div>
            <div className="v3-ledger-meta">
              <span>优选模型 <strong>{scopedRow.selected_model || 'LightGBM'}</strong></span>
              <span><TermTip term="WAPE" label="预测误差率" /> <strong>{scopedRow.wape_with_events ?? scopedRow.wape_baseline ?? '—'}%</strong></span>
              <span><TermTip term="FVA" label="调优增益" /> <strong>{scopedRow.fva != null ? `${scopedRow.fva >= 0 ? '+' : ''}${scopedRow.fva} pt` : '待核验'}</strong></span>
            </div>
            <div className="v3-ledger-section">
              <h4>历史异常峰值过滤与缺货还原记录（白盒清洗审计）</h4>
              {(detail?.anomaly_filter_log ?? []).length ? (
                <div className="v3-anom-list">
                  {(detail?.anomaly_filter_log ?? []).filter((a) => a.is_duplicate || Math.abs(Number(a.raw_qty) - Number(a.actual_qty)) > 0.5).slice(0, 6).map((a, idx) => (
                    <div key={`${a.week_start}-${idx}`} className="v3-anom-row">
                      <span className="tnum">{a.week_start}</span>
                      <span className="pill pill-warn">{a.is_duplicate ? '重复去重' : a.stockout_days > 0 ? `缺货${a.stockout_days}天还原` : a.quality_flag}</span>
                      <small>{a.anomaly_note}{a.is_duplicate ? '（聚合时已剔除重复记录）' : `（原 ${fmtNum(a.raw_qty, 0)} → 实 ${fmtNum(a.actual_qty, 0)} ${uom}）`}</small>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="v3-ledger-note">该商品近期无异常峰值或重复脏单，建模直接使用全量净销量。</div>
              )}
            </div>
            <div className="v3-ledger-note">历史区间与标题分栏展示：数据版本 {overviewVersion} · 影响周 {firstWeek ? `${weekLabel(firstWeek)} 起` : '—'}；工厂停机、设备检修与原料缺料属于供应侧问题，不会写入需求预测。</div>
          </div>
        ) : (
          <div className="v3-ledger">
            <div className="v3-ledger-head">
              <div><span>历史统计基线</span><strong>{fmtNum(ledgerBase, 0)}</strong></div>
              <div><span>季节与因子贡献</span><strong>{fmtSignedQty(ledgerFactor)}</strong></div>
              <div><span>已采纳商业活动</span><strong>{fmtSignedQty(ledgerEvent)}</strong></div>
              <div className="is-pull"><span>促后透支（回落）</span><strong>{ledgerPull > 0 ? `−${fmtNum(ledgerPull, 0)}` : '0'}</strong></div>
              <div className="is-total"><span>聚合最终预测</span><strong>{fmtNum(ledgerTotal, 0)}</strong></div>
            </div>
            <div className="v3-ledger-formula">{ledgerFormulaPlain}（未来 {activeFutureN} 周）</div>
            <div className="v3-ledger-meta">
              <span>审阅范围 <strong>{scopedLabel}</strong></span>
              <span>SKU <strong>{ledgerRows.length}</strong></span>
              <span><TermTip term="WAPE" label="预测误差率" /> <strong>{scopeWape}%</strong></span>
              <span><TermTip term="FVA" label="调优增益" /> <strong>{summaryFva != null ? `${summaryFva >= 0 ? '+' : ''}${summaryFva} pt` : '待核验'}</strong></span>
            </div>
            <div className="v3-ledger-section">
              <h4>Top 3 贡献 SKU</h4>
              <div className="v3-ledger-list">
                {ledgerTop.map((s) => (
                  <button type="button" className="v3-ledger-row" key={`top-${s.sku_id}`} onClick={() => onOpenLedgerSku(s.sku_id)}>
                    <span className="v3-ledger-sku"><strong>{s.sku_name}</strong><small>{s.sku_id} · {s.category}</small></span>
                    <span className="v3-ledger-value">{fmtNum(horizonBySku.get(s.sku_id) ?? s.current_12w, 0)}<em>{s.demand_class}</em></span>
                    <i>查看 →</i>
                  </button>
                ))}
              </div>
            </div>
            <div className="v3-ledger-section">
              <h4>Top 3 异常 SKU</h4>
              <div className="v3-ledger-list">
                {ledgerAnomalies.length ? ledgerAnomalies.map((s) => (
                  <button type="button" className="v3-ledger-row is-warn" key={`risk-${s.sku_id}`} onClick={() => onOpenLedgerSku(s.sku_id)}>
                    <span className="v3-ledger-sku"><strong>{s.sku_name}</strong><small>{s.risk_reason}</small></span>
                    <span className="v3-ledger-value">{s.wape_with_events ?? s.wape_baseline ?? 0}%<em>误差</em></span>
                    <i>查看 →</i>
                  </button>
                )) : <div className="empty-state">当前范围无高偏差异常 SKU</div>}
              </div>
            </div>
            <div className="v3-ledger-section">
              <h4>历史异常峰值过滤与清洗明细（全盘）</h4>
              {anomalyFilters.length ? (
                <div className="v3-anom-list">
                  {anomalyFilters.slice(0, 6).map((a, idx) => (
                    <div key={`${a.week_start}-${a.sku_id}-${idx}`} className="v3-anom-row">
                      <span className="tnum">{a.week_start}</span>
                      <strong>{a.sku_name || a.sku_id}</strong>
                      <small>{a.anomaly_note}（原 {fmtNum(a.raw_qty, 0)} → {fmtNum(a.actual_qty, 0)} {uom}）</small>
                    </div>
                  ))}
                </div>
              ) : (
                <div className="v3-ledger-note">历史数据清洗通过，无未过滤的异常尖峰。</div>
              )}
            </div>
            <div className="v3-ledger-note">聚合口径：先由 SPU 共识预测汇总到{selectedNode?.level === 'category' ? '品类' : '集团'}，贡献排名按未来 {activeFutureN} 周预测总量；异常按待审活动数与预测误差降序。点击任意 SKU 可下钻查看白盒账单。</div>
          </div>
        )}
      </SlideDrawer>
    </>
  );
}
