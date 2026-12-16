import { type ReactNode, useCallback, useEffect, useRef, useState } from 'react';
import { createPortal } from 'react-dom';

export interface HoverTimelineSegment {
  label: string;
  startClock: string;
  endClock: string;
  hours: number;
  qty?: number;
  color: string;
  sub?: string;
}

export interface HoverRow {
  label: string;
  value: string;
  tone?: 'ok' | 'warn' | 'risk' | 'brand';
  bold?: boolean;
  sub?: string;
}

export interface RichHoverContent {
  title: string;
  badge?: string;
  badgeTone?: 'brand' | 'ok' | 'warn' | 'risk' | 'neutral';
  subtitle?: string;
  formula?: string;
  timelineHeader?: string;
  timelineTotalHours?: number;
  timelineSegments?: HoverTimelineSegment[];
  rows?: HoverRow[];
  bullets?: string[];
  footer?: string;
}

interface Props {
  content?: RichHoverContent | null;
  title?: string;
  badge?: string;
  badgeTone?: 'brand' | 'ok' | 'warn' | 'risk' | 'neutral';
  subtitle?: string;
  formula?: string;
  timelineHeader?: string;
  timelineTotalHours?: number;
  timelineSegments?: HoverTimelineSegment[];
  rows?: HoverRow[];
  bullets?: string[];
  footer?: string;
  children: ReactNode;
  className?: string;
  as?: 'div' | 'span';
  width?: number;
  disabled?: boolean;
}

/**
 * 全站统一富悬浮解释窗（HUD Popover）：
 * - 通过 Portal 挂载到 document.body，彻底避免父容器 overflow 裁切；
 * - V6.1 全局互斥单例总线：任意时刻全屏严格最多只允许 1 张悬浮窗打开，彻底消灭双悬浮窗叠压；
 * - 拖拽、点击、滚动或按 Escape 时自动即时收起，1440×900 零溢出。
 */
let _hoverSeq = 0;
let _activeHoverId: string | null = null;
const _hoverListeners = new Set<(activeId: string | null) => void>();
let _globalEventsBound = false;

function _broadcastHover(id: string | null) {
  _activeHoverId = id;
  _hoverListeners.forEach((fn) => fn(id));
}

function _ensureGlobalHoverGuards() {
  if (_globalEventsBound || typeof window === 'undefined') return;
  _globalEventsBound = true;
  const dismiss = () => {
    if (_activeHoverId !== null) _broadcastHover(null);
  };
  window.addEventListener('pointerdown', dismiss, true);
  window.addEventListener('dragstart', dismiss, true);
  window.addEventListener('scroll', dismiss, true);
  window.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') dismiss();
  });
}

export function RichHoverCard({
  content: contentProp,
  title,
  badge,
  badgeTone,
  subtitle,
  formula,
  timelineHeader,
  timelineTotalHours,
  timelineSegments,
  rows,
  bullets,
  footer,
  children,
  className = '',
  as = 'div',
  width = 330,
  disabled = false,
}: Props) {
  const content: RichHoverContent | null = contentProp !== undefined
    ? contentProp
    : title
      ? { title, badge, badgeTone, subtitle, formula, timelineHeader, timelineTotalHours, timelineSegments, rows, bullets, footer }
      : null;
  const idRef = useRef<string>('');
  if (!idRef.current) {
    _hoverSeq += 1;
    idRef.current = `rhc-${_hoverSeq}`;
  }
  const triggerRef = useRef<HTMLElement | null>(null);
  const timerRef = useRef<number | null>(null);
  const [open, setOpen] = useState(false);
  const [pos, setPos] = useState<{ top: number; left: number; placeAbove: boolean }>({
    top: 0,
    left: 0,
    placeAbove: false,
  });

  useEffect(() => {
    _ensureGlobalHoverGuards();
    const myId = idRef.current;
    const onActiveChange = (activeId: string | null) => {
      if (activeId !== myId) {
        if (timerRef.current !== null) {
          window.clearTimeout(timerRef.current);
          timerRef.current = null;
        }
        setOpen(false);
      }
    };
    _hoverListeners.add(onActiveChange);
    return () => {
      _hoverListeners.delete(onActiveChange);
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
      if (_activeHoverId === myId) _broadcastHover(null);
    };
  }, []);

  const computePos = useCallback(() => {
    const el = triggerRef.current;
    if (!el) return;
    let rect = el.getBoundingClientRect();
    if (rect.width === 0 && rect.height === 0 && el.firstElementChild) {
      rect = el.firstElementChild.getBoundingClientRect();
    }
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const estH = 260;
    const placeAbove = rect.bottom + estH + 14 > vh && rect.top > estH + 16;
    const top = placeAbove ? Math.max(10, rect.top - 10) : Math.min(vh - 20, rect.bottom + 8);
    let left = rect.left + rect.width / 2 - width / 2;
    if (left < 10) left = 10;
    if (left + width > vw - 10) left = Math.max(10, vw - width - 10);
    setPos({ top, left, placeAbove });
  }, [width]);

  const handleEnter = useCallback(() => {
    if (disabled || !content) return;
    if (triggerRef.current) {
      const inOverlay = Boolean(triggerRef.current.closest('[role="dialog"], .modal-card'));
      const overlayOpen = Boolean(document.querySelector('[role="dialog"], .modal-card'));
      if (overlayOpen && !inOverlay) return;
    }
    if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    const myId = idRef.current;
    timerRef.current = window.setTimeout(() => {
      computePos();
      _broadcastHover(myId);
      setOpen(true);
    }, 90);
  }, [disabled, content, computePos]);

  const handleLeave = useCallback(() => {
    if (timerRef.current !== null) {
      window.clearTimeout(timerRef.current);
      timerRef.current = null;
    }
    if (_activeHoverId === idRef.current) {
      _broadcastHover(null);
    }
    setOpen(false);
  }, []);

  const Tag = as;
  const totalSpan = Math.max(
    1,
    content?.timelineTotalHours ||
      (content?.timelineSegments?.reduce((s, seg) => s + Math.max(0.2, seg.hours), 0) ?? 1),
  );

  return (
    <>
      <Tag
        ref={(node: HTMLElement | null) => {
          triggerRef.current = node;
        }}
        className={className}
        onMouseEnter={handleEnter}
        onMouseLeave={handleLeave}
        onClick={handleLeave}
      >
        {children}
      </Tag>
      {open &&
        content &&
        createPortal(
          <div
            className={`v3-rich-hover-card ${pos.placeAbove ? 'is-above' : 'is-below'}`}
            data-rich-hover-card="1"
            role="tooltip"
            style={{
              position: 'fixed',
              top: `${pos.top}px`,
              left: `${pos.left}px`,
              width: `${width}px`,
              transform: pos.placeAbove ? 'translateY(-100%)' : 'none',
            }}
          >
            <div className="v3-rhc-head">
              <strong>{content.title}</strong>
              {content.badge && (
                <span className={`pill pill-${content.badgeTone || 'brand'}`}>{content.badge}</span>
              )}
            </div>
            {content.subtitle && <div className="v3-rhc-sub">{content.subtitle}</div>}
            {content.formula && <div className="v3-rhc-formula">{content.formula}</div>}

            {content.timelineSegments && content.timelineSegments.length > 0 && (
              <div className="v3-rhc-timeline">
                {content.timelineHeader && (
                  <div className="v3-rhc-tl-head">{content.timelineHeader}</div>
                )}
                <div className="v3-rhc-tl-bar">
                  {content.timelineSegments.map((seg, idx) => (
                    <span
                      key={`${seg.label}-${idx}`}
                      className="v3-rhc-tl-seg"
                      style={{
                        width: `${Math.max(4, (seg.hours / totalSpan) * 100)}%`,
                        background: seg.color,
                      }}
                    />
                  ))}
                </div>
                <div className="v3-rhc-tl-list">
                  {content.timelineSegments.map((seg, idx) => (
                    <div key={`${seg.label}-row-${idx}`} className="v3-rhc-tl-row">
                      <span className="v3-rhc-tl-dot" style={{ background: seg.color }} />
                      <span className="v3-rhc-tl-clock tnum">
                        {seg.startClock}–{seg.endClock}
                      </span>
                      <span className="v3-rhc-tl-name" title={seg.label}>
                        {seg.label}
                      </span>
                      <strong className="v3-rhc-tl-hrs tnum">
                        {seg.hours.toFixed(1)}h{seg.qty && seg.qty > 0 ? ` · ${Math.round(seg.qty)}箱` : ''}
                      </strong>
                    </div>
                  ))}
                </div>
              </div>
            )}

            {content.rows && content.rows.length > 0 && (
              <div className="v3-rhc-rows">
                {content.rows.map((r, idx) => (
                  <div key={`${r.label}-${idx}`} className="v3-rhc-row">
                    <span>{r.label}</span>
                    <strong className={`tnum ${r.tone ? `is-rhc-${r.tone}` : ''}`}>{r.value}</strong>
                  </div>
                ))}
              </div>
            )}

            {content.bullets && content.bullets.length > 0 && (
              <ul className="v3-rhc-bullets">
                {content.bullets.map((b, idx) => (
                  <li key={idx}>{b}</li>
                ))}
              </ul>
            )}

            {content.footer && <div className="v3-rhc-foot">{content.footer}</div>}
          </div>,
          document.body,
        )}
    </>
  );
}
