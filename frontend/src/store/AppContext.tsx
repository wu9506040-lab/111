import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { apiGet, apiPost } from '../api/client';

export interface LocalUser {
  user_id: string;
  username: string;
  display_name: string;
  role: string;
  allowed_routes?: string[];
}

export interface MetaContextData {
  enterprise: {
    enterprise_name: string;
    industry_tpl: string;
    planning_mode: string;
    as_of_date: string;
    active_batch_id: string;
    active_version: string;
    active_sop_scene: string;
    active_aps_plan: string;
  };
  factories: { factory_code: string; factory_name: string }[];
  versions: { version: string; batch_id: string; status: string; published_at: string }[];
  badges: { pending_reviews: number; pending_events: number; unseen_profiles: number };
  llm_configured: boolean;
  llm_model: string;
}

export interface ToastItem {
  id: string;
  kind: 'ok' | 'err' | 'info' | 'warn';
  text: string;
}

interface AppContextValue {
  meta: MetaContextData | null;
  factory: string;
  setFactory: (f: string) => void;
  mode: 'base' | 'adj';
  setMode: (m: 'base' | 'adj') => void;
  version: string;
  setVersion: (v: string) => void;
  selectedSku: string;
  setSelectedSku: (sku: string) => void;
  aiOpen: boolean;
  setAiOpen: (open: boolean) => void;
  pendingPrompt: string | null;
  askAiWith: (prompt: string) => void;
  consumePendingPrompt: () => void;
  toasts: ToastItem[];
  pushToast: (kind: ToastItem['kind'], text: string) => void;
  dismissToast: (id: string) => void;
  refreshTick: number;
  refreshAll: () => void;
  users: LocalUser[];
  currentUser: LocalUser;
  switchUser: (username: string) => Promise<void>;
  loginUser: (username: string, password: string) => Promise<void>;
  canAct: (allowedRoles: string[]) => boolean;
  roleDenyReason: (allowedRoles: string[]) => string;
}

const AppContext = createContext<AppContextValue | null>(null);

export function AppProvider({ children }: { children: React.ReactNode }) {
  const [meta, setMeta] = useState<MetaContextData | null>(null);
  const [factory, setFactory] = useState('all');
  const [mode, setMode] = useState<'base' | 'adj'>('adj');
  const [version, setVersion] = useState('');
  const [selectedSku, setSelectedSku] = useState('SKU-1002');
  const [aiOpen, setAiOpen] = useState(false);
  const [pendingPrompt, setPendingPrompt] = useState<string | null>(null);
  const [toasts, setToasts] = useState<ToastItem[]>([]);
  const [refreshTick, setRefreshTick] = useState(0);
  const [users, setUsers] = useState<LocalUser[]>([]);
  const [currentUser, setCurrentUser] = useState<LocalUser>({
    user_id: 'U-ADMIN',
    username: 'admin',
    display_name: '张厂长',
    role: '管理层',
    allowed_routes: ['/', '/ops', '/demand', '/sop', '/aps', '/execution', '/config'],
  });

  const loadMeta = useCallback(() => {
    apiGet<MetaContextData>('/meta/context')
      .then((data) => {
        setMeta(data);
        setVersion((prev) => prev || data.enterprise?.active_version || 'v1.0');
      })
      .catch(() => {});
  }, []);

  useEffect(() => {
    loadMeta();
  }, [loadMeta, refreshTick]);

  useEffect(() => {
    apiGet<{ users: LocalUser[] }>('/auth/users')
      .then((res) => {
        if (res.users?.length) {
          setUsers(res.users);
          setCurrentUser((prev) => res.users.find((u) => u.username === prev.username) || res.users[0]);
        }
      })
      .catch(() => {});
  }, []);

  const switchUser = useCallback(async (username: string) => {
    const res = await apiPost<LocalUser & { token: string }>('/auth/switch', { username });
    if (res.token) window.localStorage.setItem('platform_auth_token', res.token);
    setCurrentUser({
      user_id: res.user_id,
      username: res.username,
      display_name: res.display_name,
      role: res.role,
      allowed_routes: res.allowed_routes,
    });
    setToasts((prev) => [
      ...prev.slice(-3),
      { id: `u-${Date.now()}`, kind: 'info', text: `已切换身份：${res.display_name}（${res.role} · RBAC 权限已生效）` },
    ]);
  }, []);

  const loginUser = useCallback(async (username: string, password: string) => {
    const res = await apiPost<LocalUser & { token: string }>('/auth/login', { username, password });
    if (res.token) window.localStorage.setItem('platform_auth_token', res.token);
    setCurrentUser({
      user_id: res.user_id,
      username: res.username,
      display_name: res.display_name,
      role: res.role,
      allowed_routes: res.allowed_routes,
    });
    setToasts((prev) => [
      ...prev.slice(-3),
      { id: `l-${Date.now()}`, kind: 'ok', text: `登录成功：${res.display_name}（${res.role}）` },
    ]);
  }, []);

  const refreshAll = useCallback(() => {
    setRefreshTick((t) => t + 1);
  }, []);

  const askAiWith = useCallback((prompt: string) => {
    setAiOpen(true);
    setPendingPrompt(prompt);
  }, []);

  const consumePendingPrompt = useCallback(() => {
    setPendingPrompt(null);
  }, []);

  const dismissToast = useCallback((id: string) => {
    setToasts((prev) => prev.filter((t) => t.id !== id));
  }, []);

  const pushToast = useCallback((kind: ToastItem['kind'], text: string) => {
    const id = `t-${Date.now()}-${Math.random().toString(36).slice(2, 6)}`;
    setToasts((prev) => [...prev.slice(-3), { id, kind, text }]);
    window.setTimeout(() => {
      setToasts((prev) => prev.filter((t) => t.id !== id));
    }, 4500);
  }, []);

  const canAct = useCallback(
    (allowedRoles: string[]) => {
      if (!allowedRoles.length) return true;
      const r = currentUser?.role || '管理层';
      return r === '管理层' || allowedRoles.includes(r);
    },
    [currentUser],
  );

  const roleDenyReason = useCallback(
    (allowedRoles: string[]) => {
      if (canAct(allowedRoles)) return '';
      return `当前身份「${currentUser?.role || '访客'}」无此操作权限（需：${allowedRoles.join(' / ')}）`;
    },
    [canAct, currentUser],
  );

  return (
    <AppContext.Provider
      value={{
        meta,
        factory,
        setFactory,
        mode,
        setMode,
        version,
        setVersion,
        selectedSku,
        setSelectedSku,
        aiOpen,
        setAiOpen,
        pendingPrompt,
        askAiWith,
        consumePendingPrompt,
        toasts,
        pushToast,
        dismissToast,
        refreshTick,
        refreshAll,
        users,
        currentUser,
        switchUser,
        loginUser,
        canAct,
        roleDenyReason,
      }}
    >
      {children}
    </AppContext.Provider>
  );
}

export function useAppContext(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error('useAppContext 必须在 AppProvider 内使用');
  return ctx;
}
