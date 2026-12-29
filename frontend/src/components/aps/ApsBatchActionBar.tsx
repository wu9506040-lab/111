import { useState } from 'react';
import { apiPut } from '../../api/client';

interface Props {
  selectedMoIds: string[];
  onClear: () => void;
  onApplied: () => void;
  pushToast: (kind: 'ok' | 'err' | 'warn' | 'info', msg: string) => void;
}

/**
 * Floating multi-select batch action bar for APS Gantt (Wave 65 / #114).
 * Triggered via Shift/Ctrl+Click on work-order bars; supports batch lock/unlock via verified qty-lock API.
 */
export function ApsBatchActionBar({ selectedMoIds, onClear, onApplied, pushToast }: Props) {
  const [busy, setBusy] = useState(false);

  if (selectedMoIds.length === 0) return null;

  const runBatchLock = async (locked: boolean) => {
    setBusy(true);
    let ok = 0;
    let fail = 0;
    for (const moId of selectedMoIds) {
      try {
        await apiPut(`/aps/work-orders/${encodeURIComponent(moId)}/qty-lock`, { locked });
        ok += 1;
      } catch {
        fail += 1;
      }
    }
    setBusy(false);
    if (ok > 0) {
      pushToast('ok', `已批量${locked ? '锁单' : '解锁'} ${ok} 张工单${fail > 0 ? `（${fail} 张失败）` : ''}`);
      onClear();
      onApplied();
    } else {
      pushToast('err', `批量${locked ? '锁单' : '解锁'}失败`);
    }
  };

  return (
    <div className="aps-batch-bar" role="region" aria-label="工单批量操作栏" data-aps-batch-bar="1">
      <span>已多选 <b>{selectedMoIds.length}</b> 张工单（Shift/Ctrl+点击增减）</span>
      <button type="button" className="btn btn-xs btn-primary" disabled={busy} onClick={() => void runBatchLock(true)}>
        🔒 批量锁单
      </button>
      <button type="button" className="btn btn-xs btn-soft" disabled={busy} onClick={() => void runBatchLock(false)}>
        🔓 批量解锁
      </button>
      <button type="button" className="btn btn-xs btn-ghost" style={{ color: '#e2e8f0' }} disabled={busy} onClick={onClear}>
        取消选择
      </button>
    </div>
  );
}
