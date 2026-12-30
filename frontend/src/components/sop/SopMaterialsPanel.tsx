import { createPortal } from 'react-dom';
import { fmtNum } from '../../api/client';
import { TermTip } from '../TermTip';
import TraceNumber from '../TraceNumber';
import type { MaterialItemV3 } from './sopTypes';

export interface SopMaterialsPanelProps {
  filteredMaterials: MaterialItemV3[];
  matOnlyRisk: boolean;
  setMatOnlyRisk: (v: boolean) => void;
  search: string;
  setSearch: (v: string) => void;
  highlightAlert: string;
  togglingMid: string;
  overridingMid: string;
  onToggleAlternate: (m: MaterialItemV3) => void;
  onOpenOverride: (m: MaterialItemV3) => void;

  // Override modal
  matOverrideTarget: MaterialItemV3 | null;
  onCloseOverride: () => void;
  matRelaxPct: number;
  setMatRelaxPct: (v: number) => void;
  matEtaDate: string;
  setMatEtaDate: (v: string) => void;
  matOverrideReason: string;
  setMatOverrideReason: (v: string) => void;
  onSubmitOverride: () => void;
}

export function SopMaterialsPanel({
  filteredMaterials,
  matOnlyRisk,
  setMatOnlyRisk,
  search,
  setSearch,
  highlightAlert,
  togglingMid,
  overridingMid,
  onToggleAlternate,
  onOpenOverride,
  matOverrideTarget,
  onCloseOverride,
  matRelaxPct,
  setMatRelaxPct,
  matEtaDate,
  setMatEtaDate,
  matOverrideReason,
  setMatOverrideReason,
  onSubmitOverride,
}: SopMaterialsPanelProps) {
  return (
    <>
      <div className="card v3-sop-mat-card">
        <div className="v3-panel-head">
          <div>
            <h3>原材料与包材 BOM 齐套明细（未来 14 天排产需求 · 联动 <TermTip term="QMS" label="QMS" /> / <TermTip term="ATP" label="ATP" />）</h3>
            <small>支持在途 PO ETA 跟踪，以及已审批替代料一键启用/撤销（实时重算齐套率与释放工单数）</small>
          </div>
          <div className="v3-mat-toolbar">
            <label className="sop-risk-check">
              <input type="checkbox" checked={matOnlyRisk} onChange={(e) => setMatOnlyRisk(e.target.checked)} />
              仅看缺料 / 预警物料
            </label>
            <input
              className="text-input v3-queue-search"
              placeholder="搜原料名称 / 编码 / 供应商"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
        </div>

        <div className="tbl-wrap">
          <table className="tbl v3-mat-table">
            <colgroup>
              <col style={{ width: '17%' }} />
              <col style={{ width: '11%' }} />
              <col style={{ width: '8%' }} />
              <col style={{ width: '8%' }} />
              <col style={{ width: '11%' }} />
              <col style={{ width: '10%' }} />
              <col style={{ width: '14%' }} />
              <col style={{ width: '21%' }} />
            </colgroup>
            <thead>
              <tr>
                <th>物料 / 供应商</th>
                <th className="num">现货 / 安全线</th>
                <th className="num">14天需求</th>
                <th className="num">有效缺口</th>
                <th>在途 PO / ETA</th>
                <th>齐套状态</th>
                <th>受影响工单</th>
                <th>已审批替代料操作</th>
              </tr>
            </thead>
            <tbody>
              {filteredMaterials.map((m) => {
                const alt = m.alternate;
                const truthSt = m.truth_status || m.status;
                const trueGap = m.true_effective_gap ?? m.effective_gap;
                const qmsQty = m.qms_quarantined_qty ?? 0;
                const qmsMos = m.qms_blocked_mos ?? [];
                const mergedMos = Array.from(new Set([...qmsMos, ...m.affected_mo]));
                const statusCls = truthSt === '质检隔离拦截' || truthSt === '真缺料' || truthSt === '缺料'
                  ? 'pill pill-risk'
                  : truthSt === '在途已覆盖'
                    ? 'pill pill-info'
                    : truthSt === '低于安全库存'
                      ? 'pill pill-warn'
                      : 'pill pill-ok';
                return (
                  <tr
                    key={m.material_id}
                    className={highlightAlert === 'ALT-MAT' && search && (m.material_id.includes(search) || m.material_name.includes(search)) ? 'is-highlight-row' : ''}
                    data-material-row={m.material_id}
                  >
                    <td>
                      <strong>{m.material_name}</strong>
                      <div className="v3-cell-sub tnum">
                        <TraceNumber traceRef={`kitting:${m.material_id}:main`} title="点击查看 FEFO 批次分配与齐套扣减链">
                          <span>{m.material_id}</span>
                        </TraceNumber>
                        {' '}· {m.material_type} · {m.supplier}
                      </div>
                    </td>
                    <td className="num tnum">
                      <strong className={m.on_hand < m.safety_stock ? 'is-risk-txt' : ''}>{fmtNum(m.on_hand, 0)}</strong>
                      <span className="v3-cell-sub"> / {fmtNum(m.safety_stock, 0)} {m.unit}</span>
                    </td>
                    <td className="num tnum">{fmtNum(m.plan_week_demand, 0)} {m.unit}</td>
                    <td className="num tnum">
                      <TraceNumber traceRef={`kitting:${m.material_id}:main`} title="点击查看扣减在途与 QMS 隔离后的 FEFO 批次明细">
                        {trueGap > 0 ? (
                          <strong className="is-risk-txt">-{fmtNum(trueGap, 0)} {m.unit}</strong>
                        ) : m.in_transit_covered ? (
                          <span style={{ color: '#1d4ed8', fontWeight: 600 }}>0（在途覆盖）</span>
                        ) : (
                          <span className="is-ok-txt">0</span>
                        )}
                      </TraceNumber>
                    </td>
                    <td className="tnum">
                      {m.in_transit > 0 ? (
                        <div>
                          <strong>{fmtNum(m.in_transit, 0)} {m.unit}</strong>
                          <div className="v3-cell-sub">ETA {m.eta_date || '待确认'}</div>
                        </div>
                      ) : (
                        <span className="v3-cell-sub">无在途 PO</span>
                      )}
                    </td>
                    <td>
                      <span className={statusCls}>
                        {truthSt} ({m.kitting_pct}%)
                      </span>
                      {qmsQty > 0 && (
                        <div className="v3-cell-sub" style={{ color: '#7c3aed', fontWeight: 600 }}>
                          QMS 隔离 {fmtNum(qmsQty, 0)} {m.unit}
                        </div>
                      )}
                    </td>
                    <td className="tnum v3-wrap-cell v3-mo-wrap" title={mergedMos.join(' / ')}>
                      {mergedMos.length ? mergedMos.slice(0, 3).map((mo) => (
                        qmsMos.includes(mo) ? `${mo}(QMS)` : mo
                      )).join(' / ') : '—'}
                    </td>
                    <td>
                      {alt ? (
                        <div className="v3-alt-cell">
                          <div className="v3-alt-info">
                            <strong title={alt.alt_material_name}>{alt.alt_material_name}</strong>
                            <small>
                              可用 {fmtNum(alt.available_qty, 0)}{alt.unit} · {alt.cost_delta_pct >= 0 ? '+' : ''}{alt.cost_delta_pct}%
                            </small>
                          </div>
                          <button
                            className={`btn btn-xs ${alt.is_enabled ? 'btn-warn-outline' : 'btn-primary'}`}
                            disabled={togglingMid === m.material_id}
                            onClick={() => onToggleAlternate(m)}
                          >
                            {togglingMid === m.material_id
                              ? '重算中…'
                              : alt.is_enabled ? '撤销替代' : '启用替代料'}
                          </button>
                        </div>
                      ) : truthSt === '真缺料' || truthSt === '质检隔离拦截' || truthSt === '低于安全库存' || m.status === '缺料' ? (
                        <button
                          type="button"
                          className="btn btn-xs btn-warn-outline"
                          disabled={overridingMid === m.material_id}
                          data-material-override-btn={m.material_id}
                          onClick={() => onOpenOverride(m)}
                        >
                          {overridingMid === m.material_id ? '处置中…' : '放宽安全垫 / 催料改 ETA'}
                        </button>
                      ) : (
                        <span className="v3-cell-sub">{truthSt === '在途已覆盖' ? '等待在途到货' : '无需替代'}</span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {matOverrideTarget && createPortal(
        <div className="modal-backdrop" style={{ zIndex: 'var(--z-modal, 1100)' }} onClick={onCloseOverride}>
          <div className="modal-card" style={{ maxWidth: 520 }} onClick={(e) => e.stopPropagation()} data-modal="material-override">
            <div className="modal-head">
              <div>
                <strong>物控缺料处置 · {matOverrideTarget.material_name}</strong>
                <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>{matOverrideTarget.material_id} · 供应商 {matOverrideTarget.supplier} · 当前安全线 {fmtNum(matOverrideTarget.safety_stock, 0)} {matOverrideTarget.unit}</small>
              </div>
              <button type="button" className="link-btn" onClick={onCloseOverride}>关闭</button>
            </div>
            <div className="modal-body">
              <div className="v3-gov-form">
                <label className="v3-gov-field">
                  <span>临时放宽安全垫比例（%）</span>
                  <input type="number" className="text-input tnum" min={0} max={80} step={5} value={matRelaxPct} onChange={(e) => setMatRelaxPct(Number(e.target.value))} data-mat-relax-pct="1" />
                </label>
                <label className="v3-gov-field">
                  <span>催料后预计到货日 ETA（可选）</span>
                  <input type="date" className="text-input" value={matEtaDate} onChange={(e) => setMatEtaDate(e.target.value)} data-mat-new-eta="1" />
                </label>
                <label className="v3-gov-field is-grow">
                  <span>处置说明（原因）</span>
                  <input type="text" className="text-input" placeholder="例：供应商已确认提前 2 天到货，同步放宽安全垫释放受阻工单" value={matOverrideReason} onChange={(e) => setMatOverrideReason(e.target.value)} data-mat-reason="1" />
                </label>
              </div>
              <div className="sub-text" style={{ marginTop: 8 }}>提交后将按最新库存余额与 ETA 重新校核 BOM 齐套并重排 APS；前端不再写死固定 30%，也不再用“一刀切清缺口”的假动作。</div>
              <div className="v3-gov-actions" style={{ marginTop: 12 }}>
                <button type="button" className="btn btn-primary" disabled={overridingMid === matOverrideTarget.material_id} onClick={onSubmitOverride} data-mat-override-submit="1">
                  {overridingMid === matOverrideTarget.material_id ? '重算中…' : '确认处置并重算齐套 / APS'}
                </button>
                <button type="button" className="btn btn-soft" onClick={onCloseOverride}>取消</button>
              </div>
            </div>
          </div>
        </div>,
        document.body,
      )}
    </>
  );
}
