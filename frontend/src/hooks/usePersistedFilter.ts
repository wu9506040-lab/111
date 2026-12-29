import { useCallback, useEffect, useState } from 'react';

/**
 * Session-scoped persisted filter/tab hook (Wave 65 / #118).
 * Preserves active tab, search query, and filter selections across route transitions.
 */
export function usePersistedFilter<T>(
  storageKey: string,
  defaultValue: T,
  validator?: (v: unknown) => v is T,
): [T, (next: T | ((prev: T) => T)) => void, () => void] {
  const fullKey = `smf_filter_v1:${storageKey}`;

  const [value, setValue] = useState<T>(() => {
    try {
      const raw = window.sessionStorage.getItem(fullKey);
      if (raw === null) return defaultValue;
      const parsed: unknown = JSON.parse(raw);
      if (validator && !validator(parsed)) return defaultValue;
      return parsed as T;
    } catch {
      return defaultValue;
    }
  });

  useEffect(() => {
    try {
      window.sessionStorage.setItem(fullKey, JSON.stringify(value));
    } catch {
      // Ignore storage quota or private-mode errors
    }
  }, [fullKey, value]);

  const reset = useCallback(() => {
    setValue(defaultValue);
    try {
      window.sessionStorage.removeItem(fullKey);
    } catch {
      // Ignore
    }
  }, [defaultValue, fullKey]);

  return [value, setValue, reset];
}
