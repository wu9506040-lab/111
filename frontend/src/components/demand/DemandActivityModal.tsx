import { createPortal } from 'react-dom';
import React from 'react';
import { weekLabel } from './demandHelpers';
import type { Activity, ActivityFormState, DemandSkuRow } from './demandTypes';

interface DemandActivityModalProps {
  open: boolean;
  onClose: () => void;
  actForm: ActivityFormState;
  setActForm: React.Dispatch<React.SetStateAction<ActivityFormState>>;
  actEditing: Activity | null;
  setActEditing: React.Dispatch<React.SetStateAction<Activity | null>>;
  actBusy: boolean;
  skus: DemandSkuRow[];
  weeks: string[];
  allActivities: Activity[];
  uom: string;
  fmtSignedQty: (n: number) => string;
  onSubmit: () => void;
  onEditActivity: (a: Activity) => void;
  onCancelActivity: (a: Activity) => void;
}

export const DemandActivityModal = React.memo(function DemandActivityModal({
  open,
  onClose,
  actForm,
  setActForm,
  actEditing,
  setActEditing,
  actBusy,
  skus,
  weeks,
  allActivities,
  uom,
  fmtSignedQty,
  onSubmit,
  onEditActivity,
  onCancelActivity,
}: DemandActivityModalProps) {
  if (!open) return null;
  return createPortal(
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 980 }} onClick={(e) => e.stopPropagation()} data-modal="activity-manager">
        <div className="modal-head">
          <div>
            <strong>商业活动与事件管理（全生命周期）</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>支持自由新建/编辑任意跨周活动（促销、节庆备货、渠道铺货、新品上市等），原因必填，保存后自动重算共识预测</small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          <div className="v3-act-form" data-activity-form="1">
            <div className="v3-gov-form">
              <label className="v3-gov-field">
                <span>活动类型</span>
                <select className="ctx-select" value={actForm.event_type} onChange={(e) => setActForm((f) => ({ ...f, event_type: e.target.value }))} data-act-type="1">
                  {['促销', '节庆备货', '渠道铺货', '新品上市', '团购大单', '其他'].map((t) => <option key={t} value={t}>{t}</option>)}
                </select>
              </label>
              <label className="v3-gov-field">
                <span>商品 SKU</span>
                <select className="ctx-select" value={actForm.sku_id} onChange={(e) => setActForm((f) => ({ ...f, sku_id: e.target.value }))} data-act-sku="1" disabled={Boolean(actEditing)}>
                  <option value="">请选择 SKU</option>
                  {skus.filter((x) => x.status !== '停产').map((x) => <option key={x.sku_id} value={x.sku_id}>{x.sku_id} · {x.sku_name}</option>)}
                </select>
              </label>
              <label className="v3-gov-field">
                <span>开始周</span>
                <select className="ctx-select" value={actForm.start_week} onChange={(e) => setActForm((f) => ({ ...f, start_week: e.target.value, end_week: f.end_week && f.end_week >= e.target.value ? f.end_week : e.target.value }))} data-act-start="1">
                  {weeks.map((w) => <option key={w} value={w}>{w}（{weekLabel(w)}）</option>)}
                </select>
              </label>
              <label className="v3-gov-field">
                <span>结束周</span>
                <select className="ctx-select" value={actForm.end_week} onChange={(e) => setActForm((f) => ({ ...f, end_week: e.target.value }))} data-act-end="1">
                  {weeks.filter((w) => w >= actForm.start_week).map((w) => <option key={w} value={w}>{w}（{weekLabel(w)}）</option>)}
                </select>
              </label>
              <label className="v3-gov-field">
                <span>周影响幅度（%，可负）</span>
                <input type="number" className="text-input tnum" step={1} min={-80} max={200} value={actForm.pct} onChange={(e) => setActForm((f) => ({ ...f, pct: Number(e.target.value) || 0 }))} data-act-pct="1" />
              </label>
              <label className="v3-gov-field is-grow">
                <span>活动原因（必填）</span>
                <input type="text" className="text-input" placeholder="例：春节年货节礼盒团购提前铺货" value={actForm.reason} onChange={(e) => setActForm((f) => ({ ...f, reason: e.target.value }))} data-act-reason="1" />
              </label>
              <label className="v3-gov-check">
                <input type="checkbox" checked={actForm.auto_adopt} onChange={(e) => setActForm((f) => ({ ...f, auto_adopt: e.target.checked }))} />
                <span>保存后直接纳入预测（超 ±50% 阈值自动转待审核）</span>
              </label>
              <div className="v3-gov-actions">
                <button type="button" className="btn btn-sm btn-primary" disabled={actBusy} onClick={onSubmit} data-act-submit="1">
                  {actBusy ? '保存中…' : actEditing ? '保存修改' : '新建活动并纳入预测'}
                </button>
                {actEditing && (
                  <button type="button" className="btn btn-sm" onClick={() => { setActEditing(null); setActForm((f) => ({ ...f, reason: '', pct: 10 })); }}>取消编辑</button>
                )}
              </div>
            </div>
            <div className="sub-text">周影响量按「(统计基线 + 季节 + 活动 − 透支) × 幅度%」逐周生成；跨多周活动将逐周写入 event_weekly_impacts 并自动重算共识预测。</div>
          </div>
          <div className="tbl-wrap" style={{ marginTop: 12 }}>
            <table className="tbl v3-act-table">
              <colgroup>
                <col style={{ width: '8%' }} />
                <col style={{ width: '9%' }} />
                <col style={{ width: '17%' }} />
                <col style={{ width: '17%' }} />
                <col style={{ width: '9%' }} />
                <col style={{ width: '9%' }} />
                <col style={{ width: '21%' }} />
                <col style={{ width: '10%' }} />
              </colgroup>
              <thead>
                <tr><th>活动ID</th><th>类型</th><th>商品</th><th>周次范围</th><th className="num">总影响({uom})</th><th>状态</th><th>原因</th><th>操作</th></tr>
              </thead>
              <tbody>
                {allActivities.length === 0 && <tr><td colSpan={8}><div className="empty-state">暂无商业活动，请在左侧/上方新建</div></td></tr>}
                {allActivities.slice(0, 40).map((a) => (
                  <tr key={a.event_id}>
                    <td>{a.event_id}</td>
                    <td>{a.event_type}</td>
                    <td>{a.sku_id} {a.sku_name}</td>
                    <td className="tnum">{a.start_week} ~ {a.end_week}</td>
                    <td className="tnum">{fmtSignedQty(a.total_impact)}</td>
                    <td><span className={`pill ${a.status === '已采纳' ? 'pill-ok' : a.status === '待审核' ? 'pill-warn' : 'pill-neutral'}`}>{a.status}</span></td>
                    <td>{a.reason}</td>
                    <td>
                      {a.status !== '已取消' && a.status !== '已驳回' && a.status !== '已拦截' && (
                        <span style={{ display: 'inline-flex', gap: 4 }}>
                          <button type="button" className="btn btn-xs btn-soft" onClick={() => onEditActivity(a)} data-act-edit={a.event_id}>编辑</button>
                          <button type="button" className="btn btn-xs" disabled={actBusy} onClick={() => onCancelActivity(a)} data-act-cancel={a.event_id}>取消</button>
                        </span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
});
