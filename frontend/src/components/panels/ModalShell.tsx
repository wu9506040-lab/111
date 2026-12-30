import { ReactNode, useCallback, useEffect, useId, useRef } from 'react';
import { createPortal } from 'react-dom';
import { isTopOverlay, lockBodyScroll, popOverlay, pushOverlay, unlockBodyScroll } from '../../utils/overlayStack';
import { useUnsavedGuard } from '../../hooks/useUnsavedGuard';

interface ModalShellProps {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  width?: number;
  headerActions?: ReactNode;
  isDirty?: boolean;
  dirtyMessage?: string;
  nested?: boolean;
  children: ReactNode;
}

const FOCUSABLE_SEL = 'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';

export function ModalShell({
  open,
  onClose,
  title,
  subtitle,
  width = 760,
  headerActions,
  isDirty = false,
  dirtyMessage,
  nested = false,
  children,
}: ModalShellProps) {
  const titleId = useId();
  const overlayId = useId();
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
    pushOverlay(overlayId);
    lockBodyScroll();
    prevFocusRef.current = document.activeElement as HTMLElement | null;
    const panel = panelRef.current;
    const focusables = panel ? Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SEL)) : [];
    if (focusables.length > 0) focusables[0].focus();
    const onKey = (e: KeyboardEvent) => {
      if (!isTopOverlay(overlayId)) return;
      if (e.key === 'Escape') {
        e.preventDefault();
        e.stopPropagation();
        requestClose();
        return;
      }
      if (e.key === 'Tab' && panel) {
        const items = Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SEL));
        if (!items.length) return;
        const first = items[0];
        const last = items[items.length - 1];
        if (e.shiftKey && document.activeElement === first) {
          e.preventDefault();
          last.focus();
        } else if (!e.shiftKey && document.activeElement === last) {
          e.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener('keydown', onKey);
    return () => {
      window.removeEventListener('keydown', onKey);
      popOverlay(overlayId);
      unlockBodyScroll();
      prevFocusRef.current?.focus?.();
    };
  }, [open, overlayId, requestClose]);

  if (!open) return null;

  return createPortal(
    <div
      className="modal-backdrop"
      style={{ zIndex: nested ? 'var(--z-modal-nested, 1200)' : 'var(--z-modal, 1100)' }}
      onClick={requestClose}
      role="dialog"
      aria-modal="true"
      aria-labelledby={titleId}
    >
      <div ref={panelRef} className="modal-panel" style={{ width }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div>
            <div id={titleId} className="card-title">{title}</div>
            {subtitle && <div className="card-sub" style={{ marginTop: 2 }}>{subtitle}</div>}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flex: 'none' }}>
            {headerActions}
            <button type="button" className="btn btn-sm btn-ghost" onClick={requestClose} title="按 ESC 关闭" aria-label={`关闭${title}`}>
              关闭
            </button>
          </div>
        </div>
        <div className="modal-body">{children}</div>
      </div>
    </div>,
    document.body,
  );
}
