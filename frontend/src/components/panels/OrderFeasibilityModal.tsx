import { useState } from 'react';
import { apiPost, apiUpload, fmtNum } from '../../api/client';
import { useAppContext } from '../../store/AppContext';
import { ModalShell } from './ModalShell';

const COMMIT_ROLES = ['管理层', '计划主管', '排程主管'];

interface FeasibilityParsed {
  sku_id?: string;
  sku_name: string;
  qty: number;
  due_date: string;
}

interface FeasibilityResult {
  verdict: string;
  verdict_level: 'green' | 'yellow' | 'red' | string;
  parsed: FeasibilityParsed;
  inventory_check: { from_stock_qty: number; need_produce_qty: number };
  bom_check: { is_kitted: boolean; shortage_count: number };
  aps_simulation?: { affected_mos?: unknown[] };
  reply_script: string;
  commit_payload: Record<string, unknown>;
}

export function OrderFeasibilityModal({ open, onClose, onCommitted }: { open: boolean; onClose: () => void; onCommitted?: () => void }) {
  const { pushToast, refreshAll, canAct, roleDenyReason } = useAppContext();
  const [text, setText] = useState('山姆渠道加急采购 酥心糖礼盒 500g 800箱，要求 2026-12-12 交付');
  const [file, setFile] = useState<File | null>(null);
  const [busy, setBusy] = useState(false);
  const [res, setRes] = useState<FeasibilityResult | null>(null);

  const canCommit = canAct(COMMIT_ROLES);
  const denyTip = roleDenyReason(COMMIT_ROLES);

  const evaluate = async () => {
    setBusy(true);
    try {
      const data = file
        ? await apiUpload<FeasibilityResult>('/aps/urgent/feasibility-file', file, { hint_text: text })
        : await apiPost<FeasibilityResult>('/aps/urgent/feasibility-check', { raw_text: text });
      setRes(data);
    } catch (e) {
      pushToast('err', e instanceof Error ? e.message : '急单可行性评估失败');
    } finally {
      setBusy(false);
    }
  };

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      width={760}
      title="急单接单可行性 10 秒秒答（支持 PDF / 截图 / 微信文本）"
      subtitle="自动串联：现货库存 → 多级 BOM 拆料齐套 → APS 插单模拟 → 生成回复销售话术"
    >
      <textarea
        className="text-area"
        rows={3}
        value={text}
        onChange={(e) => setText(e.target.value)}
        placeholder="粘贴销售发来的微信加单文字，或下方直接上传订单 PDF/截图…"
      />
      <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
        <input type="file" accept=".pdf,.png,.jpg,.jpeg,.webp,.docx,.txt" onChange={(e) => setFile(e.target.files?.[0] || null)} style={{ fontSize: 12 }} />
        <button className="btn btn-primary" disabled={busy} onClick={() => void evaluate()}>
          {busy ? '全链路测算中…' : '10 秒秒测能否接单'}
        </button>
      </div>
      {res && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className={`banner ${res.verdict_level === 'green' ? 'banner-ok' : res.verdict_level === 'red' ? 'banner-err' : 'banner-info'}`} style={{ marginBottom: 0 }}>
            <strong>综合判定：{res.verdict}</strong> · {res.parsed.sku_name} × {fmtNum(res.parsed.qty)} 箱（交期 {res.parsed.due_date}）
          </div>
          <div className="kpi-grid-3">
            <div className="kpi-card">
              <div className="kpi-label">现货直供 / 需新产</div>
              <div className="kpi-value tnum" style={{ fontSize: 19 }}>
                {fmtNum(res.inventory_check.from_stock_qty)} / {fmtNum(res.inventory_check.need_produce_qty)}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">多级 BOM 齐套</div>
              <div className="kpi-value tnum" style={{ fontSize: 19, color: res.bom_check.is_kitted ? 'var(--ok)' : 'var(--risk)' }}>
                {res.bom_check.is_kitted ? '完全齐套' : `缺料 ${res.bom_check.shortage_count} 项`}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">受挤占老工单</div>
              <div className="kpi-value tnum" style={{ fontSize: 19 }}>
                {res.aps_simulation?.affected_mos?.length ?? 0} 张
              </div>
            </div>
          </div>
          <div style={{ padding: '11px 14px', borderRadius: 10, background: 'var(--surface-alt)', border: '1px solid var(--line)', fontSize: 12.5 }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
              <strong style={{ color: 'var(--ink)' }}>可直接复制回复销售的话术：</strong>
              <button
                className="btn btn-sm btn-soft"
                onClick={() => {
                  navigator.clipboard?.writeText(res.reply_script).catch(() => {});
                  pushToast('ok', '已复制回复话术到剪贴板');
                }}
              >
                复制话术
              </button>
            </div>
            <div style={{ color: 'var(--ink-2)', lineHeight: 1.65 }}>{res.reply_script}</div>
          </div>
          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, flexWrap: 'wrap' }}>
            <button
              type="button"
              className="btn btn-soft"
              title="为当前意向单临时预占 ATP 可用库存 24 小时，防止并发多销售超卖"
              onClick={async () => {
                try {
                  const peg = await apiPost<{ peg_id: string; expires_at?: string }>('/orders/soft-pegs', {
                    sku_id: res.parsed.sku_id || String(res.commit_payload?.sku_id || 'SKU-1001'),
                    qty: Number(res.parsed.qty || res.commit_payload?.qty || 100),
                    customer: String(res.commit_payload?.customer || '重点客户意向单'),
                    requested_due_date: res.parsed.due_date || '',
                    ttl_hours: 24,
                  });
                  pushToast('ok', `已创建 24h ATP 临时预占（${peg.peg_id}），到期自动释放`);
                  refreshAll();
                } catch (e) {
                  pushToast('err', e instanceof Error ? e.message : '临时预占失败');
                }
              }}
            >
              🔒 一键临时预占 (24h)
            </button>
            <button
              className="btn btn-primary"
              disabled={!canCommit}
              title={denyTip || '确认将急单写入 APS 工单队列'}
              onClick={async () => {
                try {
                  await apiPost('/aps/urgent/commit', res.commit_payload);
                  pushToast('ok', '已确认插入排产并重算生效甘特图');
                  refreshAll();
                  onCommitted?.();
                  onClose();
                } catch (e) {
                  pushToast('err', e instanceof Error ? e.message : '插入排产失败');
                }
              }}
            >
              确认接单并插入 APS 排产
            </button>
          </div>
        </div>
      )}
    </ModalShell>
  );
}
