import { fmtNum } from '../../api/client';

export interface ApsFocusFloatingBarProps {
  sandboxActive: boolean;
  canEditGantt: boolean;
  horizonDays: number;
  otdPct: number;
  bottleneckCode: string;
  bottleneckLoadPct: number;
  setupCipHours: number;
  riskTotal: number;
  sandboxOpsCount: number;
  canUndoFormal: boolean;
  lastUndoLabel: string;
  opBusy: boolean;
  onUndo: () => void;
  onExitFocus: () => void;
}

export function ApsFocusFloatingBar({
  sandboxActive,
  canEditGantt,
  horizonDays,
  otdPct,
  bottleneckCode,
  bottleneckLoadPct,
  setupCipHours,
  riskTotal,
  sandboxOpsCount,
  canUndoFormal,
  lastUndoLabel,
  opBusy,
  onUndo,
  onExitFocus,
}: ApsFocusFloatingBarProps) {
  const canUndoNow = sandboxActive ? sandboxOpsCount > 0 : canUndoFormal;
  const undoLabel = sandboxActive
    ? `↩ 撤销沙箱 (${sandboxOpsCount})`
    : `↩ 撤销${lastUndoLabel ? ` · ${lastUndoLabel.slice(0, 14)}` : ''}`;

  return (
    <div
      data-testid="aps-focus-floating-bar"
      style={{
        display: 'flex',
        alignItems: 'center',
        gap: 10,
        padding: '6px 12px',
        marginBottom: 6,
        borderRadius: 8,
        background: '#0f172a',
        color: '#f8fafc',
        fontSize: 12,
        flexWrap: 'wrap',
      }}
    >
      <span
        style={{
          padding: '2px 8px',
          borderRadius: 999,
          fontSize: 11,
          fontWeight: 700,
          background: sandboxActive ? '#1d4ed8' : canEditGantt ? '#059669' : '#475569',
        }}
      >
        {sandboxActive ? '🧪 沙箱调产中' : canEditGantt ? '🔓 正式直改' : '🔒 正式只读'}
      </span>
      <span className="tnum">
        {horizonDays}天准时率 <strong style={{ color: otdPct >= 95 ? '#4ade80' : '#fbbf24' }}>{fmtNum(otdPct, 1)}%</strong>
      </span>
      <span className="tnum">
        瓶颈 <strong style={{ color: bottleneckLoadPct >= 90 ? '#f87171' : '#e2e8f0' }}>{bottleneckCode || '—'} {fmtNum(bottleneckLoadPct, 1)}%</strong>
      </span>
      <span className="tnum">
        换线 <strong>{fmtNum(setupCipHours, 1)}h</strong>
      </span>
      <span className="tnum">
        风险 <strong style={{ color: riskTotal > 0 ? '#fbbf24' : '#4ade80' }}>{riskTotal} 笔</strong>
      </span>

      <div style={{ marginLeft: 'auto', display: 'flex', gap: 6, alignItems: 'center' }}>
        <button
          type="button"
          className="btn btn-xs"
          data-focus-undo-btn="1"
          disabled={!canUndoNow || opBusy}
          style={{
            background: canUndoNow ? '#f59e0b' : 'rgba(148,163,184,0.2)',
            color: canUndoNow ? '#0f172a' : '#94a3b8',
            border: 'none',
            fontWeight: 700,
          }}
          title={sandboxActive ? '撤销沙箱内上一步调产（Ctrl+Z）' : '撤销主线计划至上一快照（Ctrl+Z，需确认）'}
          onClick={onUndo}
        >
          {undoLabel}
        </button>
        <button
          type="button"
          className="btn btn-xs btn-primary"
          data-focus-exit-btn="1"
          onClick={onExitFocus}
        >
          ✕ 退出专注
        </button>
      </div>
    </div>
  );
}
