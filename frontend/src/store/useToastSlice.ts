import { useCallback, useEffect, useRef, useState } from 'react';
import type { ToastItem } from './appTypes';

export function useToastSlice() {
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const timersRef = useRef<Map<string, number>>(new Map());

  const dismissToast = useCallback((id: string) => {
    const tid = timersRef.current.get(id);
    if (tid !== undefined) {
      window.clearTimeout(tid);
      timersRef.current.delete(id);
    }
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback((kind: ToastItem['kind'], text: string, action?: ToastItem['action']) => {
    const id = `t-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    setToasts((prev) => [...prev.slice(-3), { id, kind, text, action }]);
    const tid = window.setTimeout(() => {
      timersRef.current.delete(id);
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, action ? 7500 : 4500);
    timersRef.current.set(id, tid);
  }, []);

  useEffect(() => {
    const map = timersRef.current;
    return () => {
      map.forEach((tid) => window.clearTimeout(tid));
      map.clear();
    };
  }, []);

  return { toasts, setToasts, pushToast, dismissToast };
}
