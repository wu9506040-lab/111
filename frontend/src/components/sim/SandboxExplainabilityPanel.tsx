import { useMemo, useState } from 'react';
import { fmtNum } from '../../api/client';
import type {
  BasketAttribution,
  BasketItem,
  SandboxConflictAlert,
  SandboxPayload,
  SandboxWoDiff,
  SandboxWoDiffItem,
} from '../../store/AppContext';
import { SOURCE_TAG, deltaTone, type MetricRow } from './globalSimHelpers';

export interface SandboxExplainabilityPanelProps {
  data: SandboxPayload | null;
  metrics: MetricRow[];
  enabledItems: BasketItem[];
  evaluated: boolean;
  dirty: boolean;
  opsCount: number;
  canCommit: boolean;
  evaluationSummary: string;
  mainDrivers: string[];
  attribution: BasketAttribution[];
  woDiff?: SandboxWoDiff;
  alerts: SandboxConflictAlert[];
  onOpenFinanceWb: () => void;
  onOpenCommit: () => void;
}

type LedgerTab = 'all' | 'modified' | 'added' | 'removed';

interface LedgerRow {
  kind: 'modified' | 'added' | 'removed';
  kindLabel: string;
  badgeCls: string;
  item: SandboxWoDiffItem;
}

export function SandboxExplainabilityPanel({
  data,
  metrics,
  enabledItems,
  evaluated,
  dirty,
  opsCount,
  canCommit,
  evaluationSummary,
  mainDrivers,
  attribution,
  woDiff,
  alerts,
  onOpenFinanceWb,
  onOpenCommit,
}: SandboxExplainabilityPanelProps) {
  const [ledgerTab, setLedgerTab] = useState<LedgerTab>('all');
  const [showFullKpiTable, setShowFullKpiTable] = useState(false);
  const [signoffKpi, setSignoffKpi] = useState(false);
  const [signoffLedger, setSignoffLedger] = useState(false);
  const [signoffRollback, setSignoffRollback] = useState(false);

  const dObj = (data?.comparison?.delta || {}) as Record<string, number>;
  const bdH = Number(dObj.breakdown_hours_delta || 0);
  const dtLoss = Number(dObj.downtime_loss_yuan_delta || 0);
  const movedCnt = Number(dObj.moved_orders_count || woDiff?.modified?.length || 0);
  const stabPct = Number(dObj.schedule_stability_pct ?? 100);
  const avgShiftH = Number(dObj.avg_shift_hours ?? 0);
  const sWbRef = (data?.comparison?.sandbox as unknown as { financial_whitebox?: Record<string, unknown> })
    ?.financial_whitebox;
  const bdRate = Number(sWbRef?.breakdown_rate_per_hour ?? 900);

  const ledgerRows = useMemo<LedgerRow[]>(() => {
    if (!woDiff) return [];
    const rows: LedgerRow[] = [];
    for (const item of woDiff.modified || []) {
      rows.push({ kind: 'modified', kindLabel: '调整', badgeCls: 'is-modified', item });
    }
    for (const item of woDiff.added || []) {
      rows.push({ kind: 'added', kindLabel: '新增', badgeCls: 'is-added', item });
    }
    for (const item of woDiff.removed || []) {
      rows.push({ kind: 'removed', kindLabel: '减少', badgeCls: 'is-removed', item });
    }
    return rows;
  }, [woDiff]);

  const visibleLedgerRows = useMemo(
    () => (ledgerTab === 'all' ? ledgerRows : ledgerRows.filter((r) => r.kind === ledgerTab)),
    [ledgerRows, ledgerTab],
  );

  const squeezedOrders = data?.last_op_summary?.squeezed_orders || [];
  const pushedOrders = data?.last_op_summary?.pushed_orders || [];

  const bindingConstraints = useMemo(() => {
    const items: string[] = [];
    items.push('有限产能与产线换型/CIP 约束：重排工单均遵守各产线班次日历与换线时长');
    items.push('冻结期保护机制：冻结期内已锁单工单默认防抖，穿透需显式触发或由停机传导');
    items.push('物料齐套与效期约束：BOM 齐套缺口与 QMS 质量冻结库存实时计入净可用量');
    if (bdH > 0) {
      items.push(`设备停机约束生效：累计扣除可用工时 ${fmtNum(bdH, 1)}h（按 ¥${fmtNum(bdRate, 0)}/h 计入停机损失）`);
    }
    if (alerts.length > 0) {
      items.push(`触发 ${alerts.length} 条排产冲突/风险告警，落地前请重点复核第 L3 层明细`);
    }
    return items;
  }, [bdH, bdRate, alerts.length]);

  const counterfactualHint = useMemo(() => {
    const otdMetric = metrics.find((m) => m.key === 'otd');
    const loadMetric = metrics.find((m) => m.key === 'max_load');
    if (bdH > 0) {
      return `若维持原计划不重排：停机产线后续 ${movedCnt} 笔工单将直接发生排程碰撞与欠交；按当前沙箱重排后计划稳定性为 ${fmtNum(stabPct, 1)}%。`;
    }
    if (loadMetric && loadMetric.delta > 5) {
      return `若不执行本次组合调整：高峰产线负荷将偏离基准 ${loadMetric.deltaText}，易引发局部瓶颈与紧急插单风险。`;
    }
    if (otdMetric && otdMetric.delta < 0) {
      return `反事实权衡提示：当前组合下 OTD 变化 ${otdMetric.deltaText}，建议结合加开班次或外协策略再存一套方案做横向 PK。`;
    }
    return `反事实权衡：当前推演已综合 ${enabledItems.length} 条启用因子，共产生 ${opsCount} 项可执行调整，未点击转正前正式计划零变动。`;
  }, [metrics, bdH, movedCnt, stabPct, enabledItems.length, opsCount]);

  const allSignedOff = signoffKpi && signoffLedger && signoffRollback;

  return (
    <div className="v12-result-content" data-sandbox-comparison="1" data-explainability-workbench="1">
      {evaluationSummary && evaluated && (
        <div className="v12-eval-summary">{evaluationSummary}</div>
      )}

      {/* ============ L1: 净影响摘要卡 (Net-Delta Scorecard) ============ */}
      <div className="v64-explain-section" data-explain-layer="L1">
        <div className="v64-explain-head">
          <div className="v12-sub-title" style={{ marginBottom: 0 }}>
            <span className="v64-layer-badge">L1</span>
            净影响摘要卡（基线 → 推演 → Δ）
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
            <button
              type="button"
              className="btn btn-xs btn-soft"
              data-testid="v133-finance-wb-btn"
              onClick={onOpenFinanceWb}
              title="点击展开 14 天预计销售金额与排程成本白盒对账明细"
            >
              🔍 财务白盒对账
            </button>
            <button
              type="button"
              className="btn btn-xs"
              onClick={() => setShowFullKpiTable((v) => !v)}
            >
              {showFullKpiTable ? '收起明细表' : '完整指标表'}
            </button>
          </div>
        </div>

        {(bdH > 0 || movedCnt > 0) && (
          <div
            data-v132-frontline-impact="1"
            style={{
              display: 'grid',
              gridTemplateColumns: 'repeat(auto-fit, minmax(126px, 1fr))',
              gap: 6,
              padding: '7px 9px',
              background: '#fff7ed',
              border: '1px solid #fed7aa',
              borderRadius: 7,
              fontSize: 11.5,
            }}
          >
            {bdH > 0 && (
              <div>
                <div style={{ color: '#9a3412', fontSize: 10.5 }}>突发停机产能损失</div>
                <strong style={{ color: '#c2410c', fontSize: 13.5 }}>-{fmtNum(bdH, 1)} h</strong>
              </div>
            )}
            {dtLoss > 0 && (
              <div title={`按策略中心标准停机费率 ¥${fmtNum(bdRate, 0)}/小时核算`}>
                <div style={{ color: '#9a3412', fontSize: 10.5 }}>停机直接损失</div>
                <strong style={{ color: '#dc2626', fontSize: 13.5 }}>+¥{fmtNum(dtLoss, 0)}</strong>
              </div>
            )}
            <div>
              <div style={{ color: '#9a3412', fontSize: 10.5 }}>波及挪单工单</div>
              <strong style={{ color: '#0f172a', fontSize: 13.5 }}>{movedCnt} 笔</strong>
            </div>
            <div>
              <div style={{ color: '#9a3412', fontSize: 10.5 }}>计划稳定性 / 均偏</div>
              <strong style={{ color: stabPct < 85 ? '#dc2626' : '#0f766e', fontSize: 13.5 }}>
                {fmtNum(stabPct, 1)}% · {fmtNum(avgShiftH, 1)}h
              </strong>
            </div>
          </div>
        )}

        <div className="v64-delta-grid" data-explain-l1-cards="1">
          {metrics.slice(0, 6).map((m) => {
            const digits = m.unit === '箱' || m.unit === '单' || m.unit === '元' ? 0 : 1;
            return (
              <div key={m.key} className="v64-delta-card" data-v12-kpi={m.key}>
                <div className="v64-delta-card-label">
                  <span>{m.label}</span>
                  <span>{m.unit}</span>
                </div>
                <div className="v64-delta-card-vals tnum">
                  {fmtNum(m.formalVal, digits)} → <b>{fmtNum(m.sandboxVal, digits)}</b>
                </div>
                <div className={`v64-delta-card-diff tnum v12-kpi-delta ${deltaTone(m)}`}>
                  Δ {m.deltaText}
                </div>
              </div>
            );
          })}
        </div>

        {showFullKpiTable && (
          <div className="v12-kpi-table-wrap">
            <table className="v12-kpi-table">
              <thead>
                <tr>
                  <th>核心指标</th>
                  <th>正式基线</th>
                  <th>组合推演</th>
                  <th>变化（推演 - 基线）</th>
                </tr>
              </thead>
              <tbody>
                {metrics.map((m) => {
                  const digits = m.unit === '箱' || m.unit === '单' || m.unit === '元' ? 0 : 1;
                  return (
                    <tr key={m.key}>
                      <td className="v12-kpi-name">
                        {m.label}
                        <span className="v12-kpi-unit">{m.unit}</span>
                      </td>
                      <td className="tnum">{fmtNum(m.formalVal, digits)}</td>
                      <td className="tnum v12-kpi-scenario">{fmtNum(m.sandboxVal, digits)}</td>
                      <td className={`tnum v12-kpi-delta ${deltaTone(m)}`}>{m.deltaText}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
      </div>

      {/* ============ L2: 对象级计划变更明细表 (Plan Change Ledger) ============ */}
      <div className="v64-explain-section" data-explain-layer="L2">
        <div className="v64-explain-head">
          <div className="v12-sub-title" style={{ marginBottom: 0 }}>
            <span className="v64-layer-badge">L2</span>
            对象级计划变更明细表（Before → After）
          </div>
          <div className="v64-ledger-tabs">
            {(
              [
                { id: 'all', label: `全部 (${ledgerRows.length})` },
                { id: 'modified', label: `调整 (${woDiff?.modified?.length ?? 0})` },
                { id: 'added', label: `新增 (${woDiff?.added?.length ?? 0})` },
                { id: 'removed', label: `减少 (${woDiff?.removed?.length ?? 0})` },
              ] as const
            ).map((t) => (
              <button
                key={t.id}
                type="button"
                className={`v12-example-chip ${ledgerTab === t.id ? 'is-picked' : ''}`}
                onClick={() => setLedgerTab(t.id)}
              >
                {t.label}
              </button>
            ))}
          </div>
        </div>

        <div className="v12-diff-pills">
          <span className="is-added">新增工单 <b>{woDiff?.added?.length ?? 0}</b></span>
          <span className="is-modified">调整工单 <b>{woDiff?.modified?.length ?? 0}</b></span>
          <span className="is-removed">减少工单 <b>{woDiff?.removed?.length ?? 0}</b></span>
          <span>可执行调整项 <b>{opsCount}</b> 项</span>
        </div>

        {visibleLedgerRows.length > 0 ? (
          <div className="v64-ledger-table-wrap" data-explain-l2-table="1">
            <table className="v64-ledger-table">
              <thead>
                <tr>
                  <th>类型</th>
                  <th>工单号</th>
                  <th>产品</th>
                  <th>产线</th>
                  <th>基线 → 推演变更详情</th>
                </tr>
              </thead>
              <tbody>
                {visibleLedgerRows.slice(0, 20).map((row) => {
                  const w = row.item;
                  const detail =
                    w.change_summary ||
                    [
                      w.plan_qty !== undefined ? `产量 ${fmtNum(Number(w.plan_qty), 0)}` : '',
                      w.start_date ? `开工 ${w.start_date}` : '',
                      w.due_date ? `交期 ${w.due_date}` : '',
                    ]
                      .filter(Boolean)
                      .join(' · ') ||
                    '排程参数更新';
                  return (
                    <tr key={`${row.kind}-${w.mo_id}`}>
                      <td>
                        <span className={`v12-param-chip ${row.badgeCls}`}>{row.kindLabel}</span>
                      </td>
                      <td className="tnum" style={{ fontWeight: 600 }}>{w.mo_id}</td>
                      <td>{w.sku_name || w.sku_id || '—'}</td>
                      <td>{w.line_code || '—'}</td>
                      <td>{detail}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        ) : (
          <div style={{ fontSize: 11, color: '#64748b' }}>
            当前筛选分类下暂无工单级变更记录（需求/成本类调整将直接反映在 L1 指标与正式预测版本中）。
          </div>
        )}
      </div>

      {/* ============ L3: 连锁传导影响与因子归因 (Cascading Ripple & Attribution) ============ */}
      <div className="v64-explain-section" data-explain-layer="L3">
        <div className="v12-sub-title" style={{ marginBottom: 0 }}>
          <span className="v64-layer-badge">L3</span>
          连锁传导影响与多因子归因
        </div>

        {(squeezedOrders.length > 0 || pushedOrders.length > 0) && (
          <div style={{ fontSize: 11, color: '#9a3412', background: '#fff7ed', border: '1px solid #fed7aa', borderRadius: 6, padding: '5px 8px' }}>
            传导受波及订单：挤压 {squeezedOrders.length} 笔 · 顺延 {pushedOrders.length} 笔
          </div>
        )}

        {alerts.length > 0 && (
          <div className="v12-alert-block" data-v12-alerts="1">
            {alerts.slice(0, 5).map((a, idx) => (
              <div key={idx} className={`v12-alert-item is-${a.level || 'warn'}`}>
                {a.message}
              </div>
            ))}
          </div>
        )}

        {mainDrivers.length > 0 && (
          <ol className="v12-driver-list" data-v12-drivers="1">
            {mainDrivers.map((d, idx) => (
              <li key={idx}>{d}</li>
            ))}
          </ol>
        )}

        {attribution.length > 0 && (
          <div className="v12-attribution-list" data-v12-attribution="1">
            {attribution.map((at) => (
              <div key={at.item_id} className="v12-attribution-item">
                <div className="v12-attribution-head">
                  <span className="v12-item-id">{at.item_id}</span>
                  <span className={`v12-source-tag ${SOURCE_TAG[at.source_type]?.cls || 'is-manual'}`}>
                    {at.source_label || SOURCE_TAG[at.source_type]?.label || at.source_type}
                  </span>
                  <b>{at.factor_label}</b>
                </div>
                {at.raw_input && <div className="v12-attribution-raw">{at.raw_input}</div>}
                <div className="v12-attribution-effect">{at.effect_summary}</div>
              </div>
            ))}
          </div>
        )}
      </div>

      {/* ============ L4: 决策依据、绑定约束与落地前影响签核单 ============ */}
      <div className="v64-explain-section" data-explain-layer="L4">
        <div className="v12-sub-title" style={{ marginBottom: 0 }}>
          <span className="v64-layer-badge">L4</span>
          决策依据、绑定约束与落地前影响签核单
        </div>

        <ul style={{ margin: 0, paddingLeft: 16, fontSize: 11, color: '#334155', lineHeight: 1.6 }}>
          {bindingConstraints.map((c, idx) => (
            <li key={idx}>{c}</li>
          ))}
        </ul>

        <div style={{ fontSize: 11, color: '#1e3a8a', background: '#eff6ff', borderRadius: 6, padding: '5px 8px', lineHeight: 1.55 }}>
          <b>反事实权衡：</b>
          {counterfactualHint}
        </div>

        <div className="v64-signoff-box" data-explain-signoff="1">
          <div style={{ fontWeight: 700, color: '#0f172a' }}>落地前影响签核确认</div>
          <label className="v64-signoff-item">
            <input type="checkbox" checked={signoffKpi} onChange={(e) => setSignoffKpi(e.target.checked)} />
            <span>已核对 L1 净影响摘要（交付、负荷、齐套与财务白盒对账）</span>
          </label>
          <label className="v64-signoff-item">
            <input type="checkbox" checked={signoffLedger} onChange={(e) => setSignoffLedger(e.target.checked)} />
            <span>已核对 L2/L3 工单挪单明细与连锁冲突告警（共 {opsCount} 项调整）</span>
          </label>
          <label className="v64-signoff-item">
            <input type="checkbox" checked={signoffRollback} onChange={(e) => setSignoffRollback(e.target.checked)} />
            <span>已知悉转正将自动生成版本快照，支持一键回滚正式计划</span>
          </label>
          <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginTop: 2 }}>
            <span style={{ fontSize: 10.5, color: '#64748b' }}>
              {allSignedOff ? '签核项已勾选，可安全落地正式计划' : '勾选以上签核项后即可一键发起转正'}
            </span>
            <button
              type="button"
              className="btn btn-xs btn-primary"
              data-explain-signoff-commit="1"
              disabled={!canCommit || !allSignedOff}
              onClick={onOpenCommit}
            >
              签核并落地正式计划
            </button>
          </div>
        </div>
      </div>

      <div className="v12-result-footnote">
        {evaluated && !dirty
          ? `推演已基于 ${enabledItems.length} 条启用因子完成。确认无误后，点击「确认落地正式计划」或 L4 签核按钮才会更新正式预测与排产，并生成可回滚快照。`
          : '当前展示参考预案对比；切换到多因子综合推演后，将以事件篮子内启用因子为准。'}
      </div>
    </div>
  );
}
