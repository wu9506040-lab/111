import { useCallback, useEffect, useState } from 'react';
import { apiGet, apiPost } from '../api/client';
import type { LocalUser, ToastItem } from './appTypes';

// 路由权限完全由后端 /auth/me 与 /auth/login 权威下发，前端严禁硬注入 /governance（P0 #141）

export function useAuthSlice(
  refreshAll: () => void,
  setToasts: React.Dispatch<React.SetStateAction<ToastItem[]>>,
) {
  const [currentUser, setCurrentUser] = useState<LocalUser>({
    user_id: 'GUEST',
    username: 'guest',
    display_name: '未登录访客',
    role: '访客',
    allowed_routes: ['/'],
  });
  const [sessionChecked, setSessionChecked] = useState(false);
  const isAuthenticated = currentUser.user_id !== 'GUEST';

  useEffect(() => {
    let alive = true;
    const ensureSignedSession = async () => {
      try {
        const hasTok = typeof window !== 'undefined' && Boolean(window.localStorage.getItem('platform_auth_token'));
        if (!hasTok) return;
        const me = await apiGet<LocalUser & { authenticated?: boolean }>('/auth/me');
        if (!alive) return;
        if (me && me.authenticated) {
          setCurrentUser({
            ...me,
            allowed_routes: Array.isArray(me.allowed_routes) && me.allowed_routes.length ? me.allowed_routes : ['/'],
          });
        }
        // 未登录 / 401 / 异常：保持默认访客只读降级态，不自动登录、不调用免密切换。
      } catch {
        // 保持只读降级态
      } finally {
        if (alive) setSessionChecked(true);
      }
    };
    void ensureSignedSession();
    return () => {
      alive = false;
    };
  }, []);

  const loginUser = useCallback(async (username: string, password: string) => {
    const res = await apiPost<LocalUser & { token: string }>('/auth/login', { username, password });
    if (res.token) window.localStorage.setItem('platform_auth_token', res.token);
    setCurrentUser({
      user_id: res.user_id,
      username: res.username,
      display_name: res.display_name,
      role: res.role,
      allowed_routes: Array.isArray(res.allowed_routes) && res.allowed_routes.length ? res.allowed_routes : ['/'],
    });
    refreshAll();
    setToasts((prev) => [
      ...prev.slice(-3),
      { id: `l-${Date.now()}`, kind: 'ok', text: `登录成功：${res.display_name}（${res.role}）` },
    ]);
  }, [refreshAll, setToasts]);

  const canAct = useCallback(
    (allowedRoles: string[]) => {
      if (!allowedRoles.length) return true;
      const r = (currentUser?.role || '').trim();
      if (!r || r === '访客') return false;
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

  const logout = useCallback(() => {
    if (typeof window !== 'undefined') window.localStorage.removeItem('platform_auth_token');
    setCurrentUser({
      user_id: 'GUEST',
      username: 'guest',
      display_name: '未登录访客',
      role: '访客',
      allowed_routes: ['/'],
    });
  }, []);

  useEffect(() => {
    const onExpired = () => {
      if (typeof window !== 'undefined') window.localStorage.removeItem('platform_auth_token');
      setCurrentUser((prev) =>
        prev.user_id === 'GUEST'
          ? prev
          : { user_id: 'GUEST', username: 'guest', display_name: '未登录访客', role: '访客', allowed_routes: ['/'] },
      );
    };
    window.addEventListener('smfg:auth-expired', onExpired);
    return () => window.removeEventListener('smfg:auth-expired', onExpired);
  }, []);

  return { currentUser, isAuthenticated, sessionChecked, loginUser, logout, canAct, roleDenyReason };
}
