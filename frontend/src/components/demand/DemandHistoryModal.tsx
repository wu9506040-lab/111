import { createPortal } from 'react-dom';
import React from 'react';
import { fmtNum } from '../../api/client';
import type { ConsensusLog } from './demandTypes';

interface DemandHistoryModalProps {
  open: boolean;
  onClose: () => void;
  version: string;
  loading: boolean;
  editLogs: ConsensusLog[];
  busy: string | null;
  onRevertLog: (logId: string) => void;
}

export const DemandHistoryModal = React.memo(function DemandHistoryModal({
  open,
  onClose,
  version,
  loading,
  editLogs,
  busy,
  onRevertLog,
}: DemandHistoryModalProps) {
  if (!open) return null;
  return createPortal(
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 880 }} onClick={(e) => e.stopPropagation()} data-modal="consensus-history">
        <div className="modal-head">
          <div>
            <strong>共识变更历史 · {version}</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>每次保存均记录原因码、原因说明、改前/改后与操作人；支持一键还原到调整前状态</small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          {loading && <div className="empty-state">加载中…</div>}
          {!loading && editLogs.length === 0 && <div className="empty-state">暂无人工共识调整记录</div>}
          {!loading && editLogs.length > 0 && (
            <div className="tbl-wrap">
              <table className="tbl v3-compact-tbl">
                <thead>
                  <tr><th>时间</th><th>周次 / SKU</th><th className="num">改前</th><th className="num">改后</th><th>原因码 / 说明</th><th>操作人</th><th>操作</th></tr>
                </thead>
                <tbody>
                  {editLogs.map((log) => (
                    <tr key={log.log_id} data-log-id={log.log_id}>
                      <td className="tnum">{log.created_at?.replace('T', ' ').slice(0, 16)}</td>
                      <td>{log.week_start}{log.sku_id !== 'ALL' ? ` · ${log.sku_id}` : ' · 集团'}</td>
                      <td className="tnum">{log.before_qty != null ? fmtNum(log.before_qty, 0) : '系统建议'}</td>
                      <td className="tnum"><strong>{fmtNum(log.after_qty, 0)}</strong></td>
                      <td><span className="pill pill-info">{log.reason_code}</span> {log.reason_text}</td>
                      <td>{log.actor}</td>
                      <td>
                        {log.reverted ? (
                          <span className="pill pill-ok">已还原</span>
                        ) : (
                          <button type="button" className="btn btn-sm btn-soft" disabled={busy === `revert-${log.log_id}`} onClick={() => onRevertLog(log.log_id)} data-revert-log={log.log_id}>
                            {busy === `revert-${log.log_id}` ? '还原中…' : '一键还原'}
                          </button>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
});
