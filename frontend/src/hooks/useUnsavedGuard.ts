import { useCallback, useEffect } from 'react';

const DEFAULT_GUARD_MSG = '当前有未保存的编辑草稿，离开后改动将丢失，确定继续吗？';

/**
 * Global Dirty-Data Guard Hook (Wave 65 / #110, #119).
 * - Hooks `window.beforeunload` whenever `isDirty` is true.
 * - Provides `confirmDiscard()` for SPA menu/tab/modal/drawer close interception.
 */
export function useUnsavedGuard(isDirty: boolean, message: string = DEFAULT_GUARD_MSG) {
  useEffect(() => {
    if (!isDirty) return;
    const onBeforeUnload = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = message;
      return message;
    };
    window.addEventListener('beforeunload', onBeforeUnload);
    return () => window.removeEventListener('beforeunload', onBeforeUnload);
  }, [isDirty, message]);

  const confirmDiscard = useCallback((): boolean => {
    if (!isDirty) return true;
    return window.confirm(message);
  }, [isDirty, message]);

  return { confirmDiscard };
}
