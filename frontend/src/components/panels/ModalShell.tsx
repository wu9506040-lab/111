import { ReactNode, useEffect, useId, useRef } from 'react';

interface ModalShellProps {
  open: boolean;
  onClose: () => void;
  title: string;
  subtitle?: string;
  width?: number;
  headerActions?: ReactNode;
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
  children,
}: ModalShellProps) {
  const titleId = useId();
  const panelRef = useRef<HTMLDivElement | null>(null);
  const prevFocusRef = useRef<HTMLElement | null>(null);
  const onCloseRef = useRef(onClose);
  onCloseRef.current = onClose;

  useEffect(() => {
    if (!open) return;
    prevFocusRef.current = document.activeElement as HTMLElement | null;
    const panel = panelRef.current;
    const focusables = panel ? Array.from(panel.querySelectorAll<HTMLElement>(FOCUSABLE_SEL)) : [];
    if (focusables.length > 0) focusables[0].focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') {
        e.preventDefault();
        onCloseRef.current();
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
      prevFocusRef.current?.focus?.();
    };
  }, [open]);

  if (!open) return null;

  return (
    <div className="modal-backdrop" onClick={() => onCloseRef.current()} role="dialog" aria-modal="true" aria-labelledby={titleId}>
      <div ref={panelRef} className="modal-panel" style={{ width }} onClick={(e) => e.stopPropagation()}>
        <div className="modal-header">
          <div>
            <div id={titleId} className="card-title">{title}</div>
            {subtitle && <div className="card-sub" style={{ marginTop: 2 }}>{subtitle}</div>}
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flex: 'none' }}>
            {headerActions}
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => onCloseRef.current()} title="按 ESC 关闭" aria-label={`关闭${title}`}>
              关闭
            </button>
          </div>
        </div>
        <div className="modal-body">{children}</div>
      </div>
    </div>
  );
}
