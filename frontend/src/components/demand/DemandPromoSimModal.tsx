import { createPortal } from 'react-dom';
import { fmtNum } from '../../api/client';
import { TermTip } from '../TermTip';
import type { DemandSkuRow, PromoSimResult } from './demandTypes';

export interface DemandPromoSimModalProps {
  open: boolean;
  onClose: () => void;
  skus: DemandSkuRow[];
  promoSkus: string[];
  setPromoSkus: (skus: string[]) => void;
  promoSkuSearch: string;
  setPromoSkuSearch: (q: string) => void;
  promoName: string;
  setPromoName: (v: string) => void;
  promoLiftPct: number;
  setPromoLiftPct: (v: number) => void;
  promoDiscount: number;
  setPromoDiscount: (v: number) => void;
  promoCost: number;
  setPromoCost: (v: number) => void;
  promoSim: PromoSimResult | null;
  promoBusy: boolean;
  sandboxActive: boolean;
  uom: string;
  fmtSignedQty: (v: number, unit?: string) => string;
  onPreview: (skus: string[], liftPct: number, discount: number, cost: number) => void;
  onApply: () => void;
}

export function DemandPromoSimModal({
  open,
  onClose,
  skus,
  promoSkus,
  setPromoSkus,
  promoSkuSearch,
  setPromoSkuSearch,
  promoName,
  setPromoName,
  promoLiftPct,
  setPromoLiftPct,
  promoDiscount,
  setPromoDiscount,
  promoCost,
  setPromoCost,
  promoSim,
  promoBusy,
  sandboxActive,
  uom,
  fmtSignedQty,
  onPreview,
  onApply,
}: DemandPromoSimModalProps) {
  if (!open) return null;

  return createPortal(
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card v3-promo-modal" style={{ maxWidth: 780 }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div>
            <strong>多 SKU 批量临时促销测算（实时联动销售金额与库存水位）</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              勾选参与大促的商品并调节拉升幅度与折扣，实时查看销售金额增减、促销 ROI 与安全库存预警
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          <div className="v3-promo-grid">
            <div className="v3-promo-skus">
              <div className="v3-promo-sec-title">1. 勾选参与促销 SKU（已选 {promoSkus.length} 个）</div>
              <input
                type="text"
                className="text-input"
                style={{ width: '100%', marginBottom: 6, height: 28, fontSize: 12 }}
                placeholder="搜索全部在售 SKU 名称 / 编码 / 品类…"
                value={promoSkuSearch}
                onChange={(e) => setPromoSkuSearch(e.target.value)}
              />
              <div className="v3-promo-sku-list" style={{ maxHeight: 280, overflowY: 'auto' }}>
                {skus
                  .filter((s) => s.status !== '停产')
                  .filter((s) => {
                    const kw = promoSkuSearch.trim().toLowerCase();
                    if (!kw) return true;
                    return `${s.sku_id} ${s.sku_name} ${s.category}`.toLowerCase().includes(kw);
                  })
                  .map((s) => {
                    const checked = promoSkus.includes(s.sku_id);
                    return (
                      <label key={s.sku_id} className={`v3-promo-sku-item ${checked ? 'is-on' : ''}`}>
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={(e) => {
                            const next = e.target.checked
                              ? [...promoSkus, s.sku_id]
                              : promoSkus.filter((id) => id !== s.sku_id);
                            setPromoSkus(next);
                            onPreview(next, promoLiftPct, promoDiscount, promoCost);
                          }}
                        />
                        <span><strong>{s.sku_name}</strong> <small>{s.sku_id} · {s.category}</small></span>
                      </label>
                    );
                  })}
              </div>
            </div>
            <div className="v3-promo-params">
              <div className="v3-promo-sec-title">2. 促销参数与实时财务/库存联动</div>
              <div className="sim-form-grid">
                <label className="sim-field">
                  <span>活动名称</span>
                  <input type="text" value={promoName} onChange={(e) => setPromoName(e.target.value)} />
                </label>
                <label className="sim-field">
                  <span>销量拉升幅度（%）</span>
                  <input
                    type="number"
                    min={-30}
                    max={200}
                    step={5}
                    value={promoLiftPct}
                    onChange={(e) => {
                      const v = Number(e.target.value) || 0;
                      setPromoLiftPct(v);
                      onPreview(promoSkus, v, promoDiscount, promoCost);
                    }}
                  />
                </label>
                <label className="sim-field">
                  <span>促销折扣（如 0.92 = 92折）</span>
                  <input
                    type="number"
                    min={0.5}
                    max={1}
                    step={0.02}
                    value={promoDiscount}
                    onChange={(e) => {
                      const v = Number(e.target.value) || 0.92;
                      setPromoDiscount(v);
                      onPreview(promoSkus, promoLiftPct, v, promoCost);
                    }}
                  />
                </label>
                <label className="sim-field">
                  <span>活动费用预算（元）</span>
                  <input
                    type="number"
                    min={0}
                    step={1000}
                    value={promoCost}
                    onChange={(e) => {
                      const v = Number(e.target.value) || 0;
                      setPromoCost(v);
                      onPreview(promoSkus, promoLiftPct, promoDiscount, v);
                    }}
                  />
                </label>
              </div>

              {promoSim && (
                <>
                  <div className="v3-promo-kpis">
                    <div>
                      <span>预计增量销量</span>
                      <strong className="tnum">+{fmtNum(promoSim.summary.incremental_qty, 0)} {uom}</strong>
                    </div>
                    <div>
                      <span>预计增量销售金额</span>
                      {(() => {
                        const incRev = promoSim.summary.incremental_sales_revenue_yuan ?? promoSim.summary.revenue_delta_yuan;
                        return (
                          <strong className={`tnum ${incRev >= 0 ? 'is-gap-ok' : 'is-gap-neg'}`}>
                            {fmtSignedQty(incRev, '元')}
                          </strong>
                        );
                      })()}
                    </div>
                    <div>
                      <span>促销 ROI</span>
                      <strong className="tnum">{promoSim.summary.promo_roi}x</strong>
                    </div>
                    <div>
                      <span>安全库存预警</span>
                      <strong className={`tnum ${promoSim.summary.safety_stock_breach_count > 0 ? 'is-gap-neg' : 'is-gap-ok'}`}>
                        {promoSim.summary.safety_stock_breach_count} SKU
                      </strong>
                    </div>
                  </div>
                  <div className="tbl-wrap" style={{ maxHeight: 190, overflowY: 'auto' }}>
                    <table className="tbl v3-compact-tbl">
                      <thead>
                        <tr>
                          <th>SKU</th>
                          <th className="num">增量({uom})</th>
                          <th className="num">增量销售金额(元)</th>
                          <th className="num"><TermTip term="DOS" label="DOS" /> 变化</th>
                          <th>库存水位</th>
                        </tr>
                      </thead>
                      <tbody>
                        {promoSim.sku_impacts.map((imp) => {
                          const skuIncRev = imp.sales_revenue_delta_yuan ?? (imp.unit_price ? Math.round(imp.delta_qty * imp.unit_price) : imp.revenue_delta_yuan ?? 0);
                          return (
                            <tr key={imp.sku_id}>
                              <td><strong>{imp.sku_name}</strong></td>
                              <td className="num tnum">+{fmtNum(imp.delta_qty, 0)}</td>
                              <td className="num tnum">{fmtSignedQty(skuIncRev, '元')}</td>
                              <td className="num tnum">{imp.dos_before}d → {imp.dos_after}d</td>
                              <td>
                                <span className={`pill ${imp.breaches_safety_stock ? 'pill-risk' : 'pill-ok'}`}>
                                  {imp.breaches_safety_stock ? '跌破安全库存' : '水位安全'}
                                </span>
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </div>
          </div>
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={promoBusy || promoSkus.length === 0}
            onClick={onApply}
            data-promo-apply-btn="1"
          >
            {promoBusy ? '测算/应用中…' : sandboxActive ? '应用促销至模拟沙箱' : '确认应用促销至预测'}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}
