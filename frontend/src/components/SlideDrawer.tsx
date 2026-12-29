import { ReactNode, useCallback, useEffect, useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import { isTopOverlay, lockBodyScroll, popOverlay, pushOverlay, unlockBodyScroll } from '../utils/overlayStack';
import { useUnsavedGuard } from '../hooks/useUnsavedGuard';

const _activeNonBlockingStack: Array<{ id: string; width: number }> = [];
function _syncNonBlockingBody() {
  if (_activeNonBlockingStack.length > 0) {
    const top = _activeNonBlockingStack[_activeNonBlockingStack.length - 1];
    document.body.classList.add('nonblocking-drawer-open');
    document.body.style.setProperty('--nb-drawer-w', `${top.width}px`);
  } else {
    document.body.classList.remove('nonblocking-drawer-open');
    document.body.style.removeProperty('--nb-drawer-w');
  }
}

/**
 * 现代桌面工作台风格的右侧滑出抽屉：
 * 点击甘特图工单、表格行或商品档案时从右侧优雅滑出，不打断主画布视线，支持 ESC（按浮层栈仅关最顶层）或点击外部关闭。
 * 当 nonBlocking=true 时不渲染全屏遮罩，允许用户直接点击主画布上的其他工单无缝切换。
 */
export function SlideDrawer({
  open,
  onClose,
  title,
  subtitle,
  width = 440,
  headerExtra,
  nonBlocking = false,
  isDirty = false,
  dirtyMessage,
  children,
}: {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  width?: number;
  headerExtra?: ReactNode;
  nonBlocking?: boolean;
  isDirty?: boolean;
  dirtyMessage?: string;
  children: ReactNode;
}) {
  const drawerId = useId();
  const panelRef = useRef<HTMLDivElement | null>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  const { confirmDiscard } = useUnsavedGuard(open && isDirty, dirtyMessage);
  const confirmDiscardRef = useRef(confirmDiscard);
  confirmDiscardRef.current = confirmDiscard;

  const requestClose = useCallback(() => {
    if (!confirmDiscardRef.current()) return;
    onCloseRef.current();
  }, []);

  useEffect(() => {
    if (!open) return;
    pushOverlay(drawerId);
    if (!nonBlocking) lockBodyScroll();
    prevFocusRef.current = document.activeElement as HTMLElement | null;
    const onKey = (e: KeyboardEvent) => {
      if (!isTopOverlay(drawerId)) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        requestClose();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      popOverlay(drawerId);
      if (!nonBlocking) unlockBodyScroll();
      prevFocusRef.current?.focus?.();
    };
  }, [open, drawerId, nonBlocking, requestClose]);

  useEffect(() => {
    if (!open || !nonBlocking) return;
    const onDocMouseDown = (e: MouseEvent) => {
      if (!isTopOverlay(drawerId)) return;
      const target = e.target as HTMLElement | null;
      if (!target) return;
      if (panelRef.current && panelRef.current.contains(target)) return;
      if (target.closest('.v3-gantt-job, [data-drawer-keep-open="1"]')) return;
      requestClose();
    };
    document.addEventListener('mousedown', onDocMouseDown);
    return () => document.removeEventListener('mousedown', onDocMouseDown);
  }, [open, nonBlocking, drawerId, requestClose]);

  useEffect(() => {
    if (!open || !nonBlocking) return;
    const entry = { id: drawerId, width };
    _activeNonBlockingStack.push(entry);
    _syncNonBlockingBody();
    return () => {
      const idx = _activeNonBlockingStack.indexOf(entry);
      if (idx >= 0) _activeNonBlockingStack.splice(idx, 1);
      _syncNonBlockingBody();
    };
  }, [open, nonBlocking, width, drawerId]);

  if (!open) return null;

  const panel = (
    <div
      ref={panelRef}
      role="dialog"
      aria-modal={!nonBlocking}
      aria-label={title}
      onClick={(e) => e.stopPropagation()}
      style={{
        width: `min(${width}px, 94vw)`,
        height: '100vh',
        background: '#ffffff',
        boxShadow: '-12px 0 36px rgba(15, 23, 42, 0.16)',
        display: 'flex',
        flexDirection: 'column',
        borderLeft: '1px solid #e2e8f0',
        ...(nonBlocking
          ? { position: 'fixed', top: 0, right: 0, bottom: 0, zIndex: 'var(--z-drawer, 1000)' }
          : {}),
      }}
    >
      <div
        style={{
          padding: '16px 20px',
          borderBottom: '1px solid #e2e8f0',
          display: 'flex',
          alignItems: 'flex-start',
          justifyContent: 'space-between',
          gap: 12,
          background: '#fafcff',
        }}
      >
        <div style={{ minWidth: 0 }}>
          <div style={{ fontSize: 15.5, fontWeight: 700, color: '#0f172a', lineHeight: 1.35 }}>{title}</div>
          {subtitle && (
            <div style={{ fontSize: 12, color: '#64748b', marginTop: 3 }}>{subtitle}</div>
          )}
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexShrink: 0 }}>
          {headerExtra}
          <button
            type="button"
            onClick={requestClose}
            aria-label="关闭抽屉"
            style={{
              width: 28,
              height: 28,
              borderRadius: 7,
              border: '1px solid #e2e8f0',
              background: '#ffffff',
              color: '#475569',
              fontSize: 16,
              lineHeight: 1,
              cursor: 'pointer',
              display: 'inline-flex',
              alignItems: 'center',
              justifyContent: 'center',
            }}
          >
            ×
          </button>
        </div>
      </div>
      <div style={{ flex: 1, overflowY: 'auto', padding: '16px 20px' }}>{children}</div>
    </div>
  );

  if (nonBlocking) {
    return createPortal(panel, document.body);
  }

  return createPortal(
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 'var(--z-drawer, 1000)',
        display: 'flex',
        justifyContent: 'flex-end',
        background: 'rgba(15, 23, 42, 0.24)',
        backdropFilter: 'blur(1px)',
      }}
      onClick={requestClose}
    >
      {panel}
    </div>,
    document.body,
  );
}
