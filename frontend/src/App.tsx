import React, { Suspense, lazy, useEffect, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { apiGet } from './api/client';
import AiSidebar from './components/AiSidebar';
import { ModalShell } from './components/Phase9Panels';
import {
  ApsIcon,
  CockpitIcon,
  ConfigIcon,
  DemandIcon,
  ExecIcon,
  OpsIcon,
  SopIcon,
  SparklesIcon,
} from './components/Icons';
import { AppProvider, useAppContext } from './store/AppContext';

const ApsPage = lazy(() => import('./pages/ApsPage'));
const CockpitPage = lazy(() => import('./pages/CockpitPage'));
const ConfigPage = lazy(() => import('./pages/ConfigPage'));
const DemandPage = lazy(() => import('./pages/DemandPage'));
const ExecutionPage = lazy(() => import('./pages/ExecutionPage'));
const OpsPage = lazy(() => import('./pages/OpsPage'));
const SopPage = lazy(() => import('./pages/SopPage'));

interface NavGroup {
  group: string;
  items: {
    path: string;
    label: string;
    icon: React.ReactNode;
    badgeKey?: 'pending_reviews' | 'unseen_profiles';
  }[];
}

const NAV_GROUPS: NavGroup[] = [
  {
    group: '管理层决策',
    items: [{ path: '/', label: '经营总览驾驶舱', icon: <CockpitIcon /> }],
  },
  {
    group: '计划与排程',
    items: [
      { path: '/ops', label: '计划指挥与拍板台', icon: <OpsIcon />, badgeKey: 'pending_reviews' },
      { path: '/demand', label: '需求预测与事件', icon: <DemandIcon /> },
      { path: '/sop', label: '产销协同与采购', icon: <SopIcon /> },
      { path: '/aps', label: 'APS 智能排产', icon: <ApsIcon /> },
    ],
  },
  {
    group: '车间执行',
    items: [{ path: '/execution', label: '车间执行与报工', icon: <ExecIcon /> }],
  },
  {
    group: '数据与治理',
    items: [
      { path: '/config', label: '数据中台与配置', icon: <ConfigIcon /> },
    ],
  },
];

function ShellLayout() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const {
    meta,
    factory,
    setFactory,
    aiOpen,
    setAiOpen,
    toasts,
    dismissToast,
    users,
    currentUser,
    switchUser,
    loginUser,
    pushToast,
  } = useAppContext();

  const [loginOpen, setLoginOpen] = useState(false);
  const [loginName, setLoginName] = useState('admin');
  const [loginPwd, setLoginPwd] = useState('123456');
  const [activeJob, setActiveJob] = useState<{ job_id: string; title: string; progress_pct: number; stage_label: string; status: string } | null>(null);
  const allowedRoutes = currentUser.allowed_routes || ['/', '/ops', '/demand', '/sop', '/aps', '/execution', '/config'];

  // 路由直跳 RBAC 守卫：防止低权角色通过手打地址栏绕过菜单隐藏
  useEffect(() => {
    if (pathname !== '/' && !allowedRoutes.includes(pathname)) {
      pushToast('warn', `当前身份「${currentUser.role}」无权访问 ${pathname}，已返回总览页`);
      navigate('/', { replace: true });
    }
  }, [pathname, allowedRoutes, currentUser.role, navigate, pushToast]);

  // 轻量轮询后台异步重算任务（有 running/pending 任务才在顶栏显示进度胶囊）
  useEffect(() => {
    let alive = true;
    const poll = () => {
      apiGet<{ items: { job_id: string; title: string; progress_pct: number; stage_label: string; status: string }[] }>('/jobs', { limit: 3 })
        .then((res) => {
          if (!alive) return;
          const running = (res.items || []).find((j) => j.status === 'running' || j.status === 'pending') || null;
          setActiveJob((prev) => {
            if (prev && !running) {
              pushToast('ok', `后台任务「${prev.title}」已计算完成`);
            }
            return running;
          });
        })
        .catch(() => {});
    };
    poll();
    const timer = window.setInterval(poll, 8000);
    return () => {
      alive = false;
      window.clearInterval(timer);
    };
  }, [pushToast]);

  useEffect(() => {
    const onKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setAiOpen(!aiOpen);
      }
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [aiOpen, setAiOpen]);

  return (
    <div className="app-shell">
      <nav className="sidebar">
        <div className="brand-box">
          <div className="brand-logo">智</div>
          <div>
            <div className="brand-title">智造计划智能体</div>
            <div className="brand-sub">DEMAND · S&amp;OP · APS</div>
          </div>
        </div>

        {NAV_GROUPS.map((g) => (
          <div key={g.group}>
            <div className="nav-group-label">{g.group}</div>
            {g.items.map((item) => {
              const active = pathname === item.path;
              const allowed = allowedRoutes.includes(item.path);
              const badgeVal =
                item.badgeKey === 'pending_reviews'
                  ? meta?.badges.pending_reviews || 0
                  : item.badgeKey === 'unseen_profiles'
                    ? meta?.badges.unseen_profiles || 0
                    : 0;
              return (
                <button
                  key={item.path}
                  className={`nav-btn ${active ? 'active' : ''}`}
                  style={allowed ? undefined : { opacity: 0.42 }}
                  title={allowed ? item.label : `当前角色「${currentUser.role}」无权访问此页面`}
                  onClick={() => {
                    if (!allowed) {
                      pushToast('warn', `当前身份「${currentUser.role}」无权进入「${item.label}」，请切换对应岗位账号`);
                      return;
                    }
                    navigate(item.path);
                  }}
                >
                  {item.icon}
                  <span>{item.label}</span>
                  {badgeVal > 0 && (
                    <span className={`nav-badge ${item.badgeKey === 'unseen_profiles' ? 'muted' : ''}`}>
                      {badgeVal}
                    </span>
                  )}
                </button>
              );
            })}
          </div>
        ))}

        <div className="sidebar-foot">
          <div>{meta?.enterprise.enterprise_name || '本地企业工作台'}</div>
          <div>模板：{meta?.enterprise.industry_tpl || '制造计划'}</div>
          <div className="tnum">基准日：{meta?.enterprise.as_of_date || '—'}</div>
        </div>
      </nav>

      <div className="main-col">
        <header className="topbar">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <span style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)' }}>
              {meta?.enterprise.enterprise_name || '智造计划工作台'}
            </span>
            <select className="ctx-select" value={factory} onChange={(e) => setFactory(e.target.value)} title="工厂范围">
              <option value="all">全部工厂</option>
              {(meta?.factories || []).map((f) => (
                <option key={f.factory_code} value={f.factory_code}>
                  {f.factory_code} · {f.factory_name}
                </option>
              ))}
            </select>
            <span style={{ fontSize: 11.5, color: 'var(--faint)' }} className="tnum">
              基准日 {meta?.enterprise.as_of_date || '—'}
            </span>
          </div>

          <div style={{ marginLeft: 'auto', display: 'flex', alignItems: 'center', gap: 8, flex: 'none' }}>
            {activeJob && (
              <span className="pill pill-brand tnum" title={activeJob.stage_label} style={{ padding: '4px 10px' }}>
                后台计算 {activeJob.progress_pct}% · {activeJob.title}
              </span>
            )}
            {users.length > 0 && (
              <>
                <select
                  className="ctx-select"
                  value={currentUser.username}
                  onChange={(e) => {
                    switchUser(e.target.value).catch(() => {});
                  }}
                  title="切换当前角色身份（实时生效岗位权限并记录真实审计人）"
                  style={{ maxWidth: 180, whiteSpace: 'nowrap', height: 30, lineHeight: '20px' }}
                >
                  {users.map((u) => {
                    const shortName = u.display_name.replace(/（.*?）/g, '').trim();
                    return (
                      <option key={u.username} value={u.username}>
                        {shortName} · {u.role}
                      </option>
                    );
                  })}
                </select>
                <button className="btn btn-sm btn-ghost" onClick={() => setLoginOpen(true)} title="账号密码登录">
                  登录
                </button>
              </>
            )}
            <button
              className={`btn btn-sm ${aiOpen ? 'btn-soft' : 'btn-primary'}`}
              onClick={() => setAiOpen(!aiOpen)}
              title="快捷键 Ctrl+K 呼出/收起 AI 助手"
            >
              <SparklesIcon size={13} />
              {aiOpen ? '收起 AI' : 'AI 助手 (Ctrl+K)'}
            </button>
          </div>
        </header>

        <main className="page-scroll">
          <Suspense fallback={<div className="empty-state">页面模块加载中…</div>}>
            <Routes>
              <Route path="/" element={<CockpitPage />} />
              <Route path="/demand" element={<DemandPage />} />
              <Route path="/sop" element={<SopPage />} />
              <Route path="/aps" element={<ApsPage />} />
              <Route path="/execution" element={<ExecutionPage />} />
              <Route path="/config" element={<ConfigPage />} />
              <Route path="/ops" element={<OpsPage />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Suspense>
        </main>
      </div>

      <AiSidebar />

      <ModalShell
        open={loginOpen}
        onClose={() => setLoginOpen(false)}
        width={390}
        title="岗位账号密码登录（RBAC）"
        subtitle="切换真实签名 Token 会话（24小时有效期）"
      >
        <div style={{ fontSize: 12, color: 'var(--muted)' }}>
          演示账号：<code>admin</code> / <code>planner</code> / <code>scheduler</code> / <code>data_mgr</code>，默认密码 <code>123456</code>
        </div>
        <label className="field-label">
          用户名
          <input className="text-input" value={loginName} onChange={(e) => setLoginName(e.target.value)} placeholder="用户名" />
        </label>
        <label className="field-label">
          密码
          <input className="text-input" type="password" value={loginPwd} onChange={(e) => setLoginPwd(e.target.value)} placeholder="密码" />
        </label>
        <button
          className="btn btn-primary"
          onClick={async () => {
            try {
              await loginUser(loginName, loginPwd);
              setLoginOpen(false);
            } catch (err) {
              pushToast('err', err instanceof Error ? err.message : '登录失败');
            }
          }}
        >
          确认登录
        </button>
      </ModalShell>

      {toasts.length > 0 && (
        <div className="toast-stack">
          {toasts.map((t) => (
            <div key={t.id} className={`toast-item toast-${t.kind}`}>
              <span>{t.text}</span>
              <button
                style={{ border: 'none', background: 'transparent', cursor: 'pointer', color: 'inherit', fontWeight: 700 }}
                onClick={() => dismissToast(t.id)}
              >
                ×
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <AppProvider>
        <ShellLayout />
      </AppProvider>
    </BrowserRouter>
  );
}
