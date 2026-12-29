/**
 * Global LIFO Overlay Stack & Body Scroll Lock (Wave 65 / #109, #120).
 * Ensures pressing Escape closes ONLY the topmost active modal/drawer,
 * and nested overlays never unlock body scroll prematurely.
 */

const _overlayStack: string[] = [];
let _scrollLockCount = 0;
let _savedBodyOverflow = '';

export function pushOverlay(id: string): void {
  const idx = _overlayStack.indexOf(id);
  if (idx >= 0) _overlayStack.splice(idx, 1);
  _overlayStack.push(id);
}

export function popOverlay(id: string): void {
  const idx = _overlayStack.indexOf(id);
  if (idx >= 0) _overlayStack.splice(idx, 1);
}

export function isTopOverlay(id: string): boolean {
  return _overlayStack.length > 0 && _overlayStack[_overlayStack.length - 1] === id;
}

export function hasActiveOverlay(): boolean {
  return _overlayStack.length > 0;
}

export function lockBodyScroll(): void {
  if (_scrollLockCount === 0 && typeof document !== 'undefined') {
    _savedBodyOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
  }
  _scrollLockCount += 1;
}

export function unlockBodyScroll(): void {
  _scrollLockCount = Math.max(0, _scrollLockCount - 1);
  if (_scrollLockCount === 0 && typeof document !== 'undefined') {
    document.body.style.overflow = _savedBodyOverflow;
  }
}
