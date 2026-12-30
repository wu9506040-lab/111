import { useEffect } from 'react';
import { createPortal } from 'react-dom';
import { fmtNum } from '../../api/client';
import type { SandboxComparison } from '../../store/AppContext';

interface WhiteboxOrderRow {
  mo_id?: string;
  sku_id?: string;
  sku_name?: string;
  line_code?: string;
  plan_qty?: number;
  revenue_yuan?: number;
  gross_margin_yuan?: number;
  late_penalty_yuan?: number;
}

type FinancialWhitebox = Record<string, number | undefined> & {
  formula_text?: string;
  order_breakdown?: WhiteboxOrderRow[];
};

export interface GlobalSimModalsProps {
  financeWbOpen: boolean;
  onCloseFinanceWb: () => void;
  comparison?: SandboxComparison;

  commitOpen: boolean;
  onCloseCommit: () => void;
  sandboxRunning: boolean;
  opsCount: number;
  enabledItemsCount: number;
  mainDrivers: string[];
  commitNote: string;
  setCommitNote: (v: string) => void;
  onConfirmCommit: () => void;
}

export function GlobalSimModals({
  financeWbOpen,
  onCloseFinanceWb,
  comparison,
  commitOpen,
  onCloseCommit,
  sandboxRunning,
  opsCount,
  enabledItemsCount,
  mainDrivers,
  commitNote,
  setCommitNote,
  onConfirmCommit,
}: GlobalSimModalsProps) {
  useEffect(() => {
    if (!financeWbOpen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onCloseFinanceWb();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [financeWbOpen, onCloseFinanceWb]);

  return (
    <>
      {financeWbOpen && (() => {
        const fWb = ((comparison?.formal as unknown as { financial_whitebox?: FinancialWhitebox })?.financial_whitebox || null);
        const sWb = ((comparison?.sandbox as unknown as { financial_whitebox?: FinancialWhitebox })?.financial_whitebox || null);
        const setupRate = Number(sWb?.setup_cip_rate_per_hour ?? fWb?.setup_cip_rate_per_hour ?? 380);
        const bdRate = Number(sWb?.breakdown_rate_per_hour ?? fWb?.breakdown_rate_per_hour ?? 900);
        const rows = [
          { label: '排产营收（数量 × 单价）', f: fWb?.sales_revenue_yuan ?? fWb?.revenue_yuan, s: sWb?.sales_revenue_yuan ?? sWb?.revenue_yuan, sign: '+', bold: true },
          { label: '− 物料与制造变动成本', f: fWb?.variable_cost_yuan, s: sWb?.variable_cost_yuan, sign: '−' },
          { label: '= 预计贡献利润（排产营收 − 变动成本）', f: fWb?.gross_margin_yuan, s: sWb?.gross_margin_yuan, sign: '=', bold: true },
          { label: `− 换线 / CIP 清洗损耗（${fmtNum(sWb?.setup_cip_hours ?? 0, 1)}h × ¥${fmtNum(setupRate, 0)}/h）`, f: fWb?.setup_cip_loss_yuan, s: sWb?.setup_cip_loss_yuan, sign: '−' },
          { label: '− 班次 / 加班费', f: fWb?.overtime_cost_yuan, s: sWb?.overtime_cost_yuan, sign: '−' },
          { label: `− 突发停机直接损失（${fmtNum(sWb?.breakdown_hours ?? 0, 1)}h × ¥${fmtNum(bdRate, 0)}/h）`, f: fWb?.downtime_loss_yuan, s: sWb?.downtime_loss_yuan, sign: '−', highlight: Number(sWb?.downtime_loss_yuan || 0) > 0 },
          { label: '− 延期违约扣款（8%）', f: fWb?.late_penalty_yuan, s: sWb?.late_penalty_yuan, sign: '−' },
          { label: '= 14 天排程净贡献（元）', f: fWb?.net_profit_yuan, s: sWb?.net_profit_yuan, sign: '=', bold: true },
        ];
        const ordRows = sWb?.order_breakdown || fWb?.order_breakdown || [];
        return createPortal(
          <div
            className="modal-backdrop"
            role="dialog"
            aria-modal="true"
            aria-label="14 天排程销售金额与成本白盒对账明细"
            data-testid="v133-finance-whitebox-modal"
            style={{
              position: 'fixed',
              inset: 0,
              background: 'rgba(15, 23, 42, 0.45)',
              zIndex: 'var(--z-modal, 1100)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              padding: 16,
            }}
            onClick={onCloseFinanceWb}
          >
            <div
              style={{
                background: '#ffffff',
                borderRadius: 12,
                width: 'min(900px, 95vw)',
                maxHeight: '86vh',
                overflowY: 'auto',
                padding: '18px 20px',
                boxShadow: '0 20px 50px rgba(15, 23, 42, 0.25)',
              }}
              onClick={(e) => e.stopPropagation()}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
                <div>
                  <h3 style={{ margin: 0, fontSize: 16 }}>🔍 14 天排程销售金额与成本 · 白盒对账明细</h3>
                  <div style={{ fontSize: 12, color: '#64748b', marginTop: 2 }}>
                    口径区分：<b>经营总览「预计销售金额」</b>为未来 8 周全部预测销售金额；<b>本表「14 天白盒对账」</b>为 14 天已排产工单销售金额及换线/CIP、加班费、突发停机损失与延期违约明细。
                  </div>
                </div>
                <button type="button" className="btn btn-sm" onClick={onCloseFinanceWb}>关闭</button>
              </div>

              <div style={{ background: '#f8fafc', border: '1px solid #e2e8f0', borderRadius: 8, padding: '8px 12px', fontSize: 12, color: '#334155', marginBottom: 12 }}>
                <b>核对公式：</b>{sWb?.formula_text || fWb?.formula_text || '排产营收 − 变动成本 = 预计贡献利润；预计贡献利润 − 换线/CIP − 加班费 − 突发停机损失 − 延期违约 = 14 天排程净贡献'}
              </div>

              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 12.5, marginBottom: 14 }}>
                <thead>
                  <tr style={{ background: '#f1f5f9', textAlign: 'left' }}>
                    <th style={{ padding: '7px 8px' }}>核算科目</th>
                    <th style={{ padding: '7px 8px', textAlign: 'right' }}>正式基线（元）</th>
                    <th style={{ padding: '7px 8px', textAlign: 'right' }}>组合推演（元）</th>
                    <th style={{ padding: '7px 8px', textAlign: 'right' }}>差额（推演 − 基线）</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => {
                    const fv = Number(r.f || 0);
                    const sv = Number(r.s || 0);
                    const dv = sv - fv;
                    return (
                      <tr
                        key={r.label}
                        style={{
                          borderBottom: '1px solid #e2e8f0',
                          fontWeight: r.bold ? 700 : 400,
                          background: r.highlight ? '#fef2f2' : r.bold ? '#f8fafc' : 'transparent',
                        }}
                      >
                        <td style={{ padding: '6px 8px' }}>{r.label}</td>
                        <td style={{ padding: '6px 8px', textAlign: 'right' }}>¥{fmtNum(fv, 1)}</td>
                        <td style={{ padding: '6px 8px', textAlign: 'right' }}>¥{fmtNum(sv, 1)}</td>
                        <td style={{ padding: '6px 8px', textAlign: 'right', color: dv === 0 ? '#64748b' : (r.sign === '−' ? (dv > 0 ? '#dc2626' : '#059669') : (dv < 0 ? '#dc2626' : '#059669')), fontWeight: dv !== 0 ? 700 : 400 }}>
                          {dv > 0 ? '+' : ''}¥{fmtNum(dv, 1)}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>

              <div style={{ fontSize: 13, fontWeight: 700, marginBottom: 6 }}>
                已排产工单 / SKU 利润反查（共 {sWb?.scheduled_order_count || ordRows.length} 笔，展示前 {ordRows.length} 笔）
              </div>
              <div style={{ maxHeight: 220, overflowY: 'auto', border: '1px solid #e2e8f0', borderRadius: 8 }}>
                <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11.5 }}>
                  <thead>
                    <tr style={{ background: '#f8fafc', position: 'sticky', top: 0 }}>
                      <th style={{ padding: '6px 8px', textAlign: 'left' }}>工单号</th>
                      <th style={{ padding: '6px 8px', textAlign: 'left' }}>SKU</th>
                      <th style={{ padding: '6px 8px', textAlign: 'left' }}>产线</th>
                      <th style={{ padding: '6px 8px', textAlign: 'right' }}>排产箱数</th>
                      <th style={{ padding: '6px 8px', textAlign: 'right' }}>排产营收（元）</th>
                      <th style={{ padding: '6px 8px', textAlign: 'right' }}>预计贡献利润（元）</th>
                      <th style={{ padding: '6px 8px', textAlign: 'right' }}>延期扣款</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ordRows.map((o) => (
                      <tr key={o.mo_id} style={{ borderTop: '1px solid #f1f5f9' }}>
                        <td style={{ padding: '5px 8px', fontFamily: 'monospace' }}>{o.mo_id}</td>
                        <td style={{ padding: '5px 8px' }}>{o.sku_id} {o.sku_name}</td>
                        <td style={{ padding: '5px 8px' }}>{o.line_code}</td>
                        <td style={{ padding: '5px 8px', textAlign: 'right' }}>{fmtNum(o.plan_qty, 0)}</td>
                        <td style={{ padding: '5px 8px', textAlign: 'right' }}>¥{fmtNum(o.revenue_yuan, 0)}</td>
                        <td style={{ padding: '5px 8px', textAlign: 'right', color: '#0f766e', fontWeight: 600 }}>¥{fmtNum(o.gross_margin_yuan, 0)}</td>
                        <td style={{ padding: '5px 8px', textAlign: 'right', color: Number(o.late_penalty_yuan) > 0 ? '#dc2626' : '#94a3b8' }}>
                          {Number(o.late_penalty_yuan) > 0 ? `-¥${fmtNum(o.late_penalty_yuan, 0)}` : '¥0'}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>,
          document.body,
        );
      })()}

      {commitOpen && (
        <div className="v12-commit-mask" onClick={() => !sandboxRunning && onCloseCommit()}>
          <div className="v12-commit-modal" data-sandbox-commit-modal="1" onClick={(e) => e.stopPropagation()}>
            <div className="v12-commit-title">确认把组合推演结果落地到正式计划？</div>
            <div className="v12-commit-desc">
              本次将应用 <b>{opsCount}</b> 项沙箱调整（{enabledItemsCount} 条启用因子），并生成回滚快照。
              落地后正式预测版本与排产工单会同步更新，你可以随时在回执条上一键回滚。
            </div>
            {mainDrivers.length > 0 && (
              <ul className="v12-commit-drivers">
                {mainDrivers.slice(0, 4).map((d, idx) => (
                  <li key={idx}>{d}</li>
                ))}
              </ul>
            )}
            <label className="v12-commit-note-label">
              <span>落地备注（可选，会写入审计与变更记录）</span>
              <textarea
                className="v12-basket-textarea"
                rows={2}
                value={commitNote}
                onChange={(e) => setCommitNote(e.target.value)}
                placeholder="例如：经计划经理确认，按旺季订单增量与原料价格波动情景调整备货与排产"
              />
            </label>
            <div className="v12-commit-actions">
              <button type="button" className="btn" disabled={sandboxRunning} onClick={onCloseCommit}>
                取消
              </button>
              <button
                type="button"
                className="btn btn-primary"
                data-sandbox-commit-confirm="1"
                disabled={sandboxRunning}
                onClick={onConfirmCommit}
              >
                {sandboxRunning ? '正在落地…' : '确认落地并下发'}
              </button>
            </div>
          </div>
        </div>
      )}
    </>
  );
}
