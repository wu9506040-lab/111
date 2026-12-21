import { ReactNode, Suspense, lazy, useEffect, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { apiGet, apiPost } from './api/client';
import { BRAND } from './brand';
import AiSidebar from './components/AiSidebar';
import ErrorBoundary from './components/ErrorBoundary';
import GlobalSimBar from './components/GlobalSimBar';
import IntelRadarDrawer, { type IntelFeedResponse, type IntelSummary } from './components/IntelRadarDrawer';
import NotificationCenter from './components/NotificationCenter';
import WeatherCenterDrawer from './components/WeatherCenterDrawer';
import { ModalShell } from './components/Phase9Panels';
import { SlideDrawer } from './components/SlideDrawer';
import { SparklesIcon } from './components/Icons';
import { AppProvider, useAppContext } from './store/AppContext';

const ApsPage = lazy(() => import('./pages/ApsPage'));
const CockpitPage = lazy(() => import('./pages/CockpitPage'));
const DemandPage = lazy(() => import('./pages/DemandPage'));
const ConfigCenterPage = lazy(() => import('./pages/ConfigCenterPage'));
const SopPage = lazy(() => import('./pages/SopPage'));

interface FreshnessLine {
  key: string; label: string; status: string;
  last_sync: string; records: number; unit: string; source: string; note: string;
}

interface NavItem {
  path: string;
  label: string;
  shortLabel: string;
  icon: 'cockpit' | 'demand' | 'sop' | 'aps' | 'config';
}

const NAV_ITEMS: NavItem[] = [
  { path: '/', label: '经营总览', shortLabel: '总览', icon: 'cockpit' },
  { path: '/demand', label: '销售预测', shortLabel: '预测', icon: 'demand' },
  { path: '/sop', label: '库存健康', shortLabel: '库存', icon: 'sop' },
  { path: '/aps', label: '智能排产 (MPS/APS)', shortLabel: '排产', icon: 'aps' },
  { path: '/config', label: '系统设置', shortLabel: '设置', icon: 'config' },
];

function RailIcon({ name }: { name: NavItem['icon'] }) {
  const common = {
    width: 18,
    height: 18,
    viewBox: '0 0 24 24',
    fill: 'none',
    stroke: 'currentColor',
    strokeWidth: 1.85,
    strokeLinecap: 'round' as const,
    strokeLinejoin: 'round' as const,
    'aria-hidden': true as const,
  };
  switch (name) {
    case 'cockpit':
      return (
        <svg {...common}>
          <rect x="3" y="3" width="8" height="8" rx="2" />
          <rect x="13" y="3" width="8" height="5" rx="2" />
          <rect x="13" y="10" width="8" height="11" rx="2" />
          <rect x="3" y="13" width="8" height="8" rx="2" />
        </svg>
      );
    case 'demand':
      return (
        <svg {...common}>
          <path d="M3 19h18" />
          <path d="M4 15l5-5 4 3 7-8" />
          <path d="M16 5h4v4" />
        </svg>
      );
    case 'sop':
      return (
        <svg {...common}>
          <path d="M12 3l8 4.5v9L12 21l-8-4.5v-9L12 3z" />
          <path d="M12 12l8-4.5" />
          <path d="M12 12v9" />
          <path d="M12 12L4 7.5" />
        </svg>
      );
    case 'aps':
      return (
        <svg {...common}>
          <rect x="3" y="4" width="18" height="16" rx="2" />
          <path d="M3 9h18" />
          <path d="M7 13h6" />
          <path d="M10 17h7" />
        </svg>
      );
    case 'config':
      return (
        <svg {...common}>
          <circle cx="12" cy="12" r="3" />
          <path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 1 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 1 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33h.08a1.65 1.65 0 0 0 1-1.51V3a2 2 0 1 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82v.08a1.65 1.65 0 0 0 1.51 1H21a2 2 0 1 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z" />
        </svg>
      );
  }
}

function RequireRole({
  path,
  allowedRoutes,
  role,
  onDenied,
  children,
}: {
  path: string;
  allowedRoutes: string[];
  role: string;
  onDenied: (msg: string) => void;
  children: ReactNode;
}) {
  const allowed = path === '/' || allowedRoutes.includes(path);
  useEffect(() => {
    if (!allowed) {
      onDenied(`当前身份「${role}」无权访问 ${path}，已返回总览页`);
    }
  }, [allowed, path, role, onDenied]);
  if (!allowed) {
    return <Navigate to="/" replace />;
  }
  return <>{children}</>;
}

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
    sandbox,
    startSandbox,
    setSandboxComposerOpen,
    refreshAll,
  } = useAppContext();

  const [railExpanded, setRailExpanded] = useState(false);
  const [loginOpen, setLoginOpen] = useState(false);
  const [freshOpen, setFreshOpen] = useState(false);
  const [freshLines, setFreshLines] = useState<FreshnessLine[]>([]);
  const [freshLoading, setFreshLoading] = useState(false);
  const [recalcBusy, setRecalcBusy] = useState(false);
  const [loginName, setLoginName] = useState('admin');
  const [loginPwd, setLoginPwd] = useState('123456');
  const [loginBusy, setLoginBusy] = useState(false);
  const isLocalHost = typeof window !== 'undefined' && ['localhost', '127.0.0.1', '127.0.0.2', '::1'].includes(window.location.hostname);
  const [isOnline, setIsOnline] = useState(() => (isLocalHost ? true : typeof navigator !== 'undefined' ? navigator.onLine : true));
  const [weatherOpen, setWeatherOpen] = useState(false);
  const [intelOpen, setIntelOpen] = useState(false);
  const [intelSummary, setIntelSummary] = useState<IntelSummary | null>(null);
  const [activeJob, setActiveJob] = useState<{ job_id: string; title: string; progress_pct: number; stage_label: string; status: string } | null>(null);
  const allowedRoutes = currentUser.allowed_routes || ['/', '/ops', '/demand', '/sop', '/aps', '/execution', '/config', '/governance'];
  const inGovernance = pathname === '/config' || pathname === '/governance';
  const activeNav = NAV_ITEMS.find((n) => n.path === pathname);
  const crumbTail = inGovernance ? '系统设置' : activeNav?.label || '经营总览';

  const openFreshness = () => {
    setFreshOpen(true);
    setFreshLoading(true);
    apiGet<{ lines: FreshnessLine[] }>('/ingestion/state')
      .then((res) => setFreshLines(res.lines || []))
      .catch((e) => pushToast('err', `数据鲜度加载失败：${(e as Error).message}`))
      .finally(() => setFreshLoading(false));
  };

  useEffect(() => {
    const onOnline = () => setIsOnline(true);
    const onOffline = () => setIsOnline(false);
    window.addEventListener('online', onOnline);
    window.addEventListener('offline', onOffline);
    return () => {
      window.removeEventListener('online', onOnline);
      window.removeEventListener('offline', onOffline);
    };
  }, []);

  useEffect(() => {
    let alive = true;
    let timer: number | undefined;
    const poll = () => {
      if (document.hidden || !navigator.onLine) return;
      apiGet<{ items: { job_id: string; title: string; progress_pct: number; stage_label: string; status: string }[] }>('/jobs', { limit: 3 }, { retries: 0 })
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
    const startTimer = () => {
      if (timer !== undefined) window.clearInterval(timer);
      timer = window.setInterval(poll, 8000);
    };
    const onVisibility = () => {
      if (document.hidden) {
        if (timer !== undefined) {
          window.clearInterval(timer);
          timer = undefined;
        }
      } else {
        poll();
        startTimer();
      }
    };
    poll();
    startTimer();
    document.addEventListener('visibilitychange', onVisibility);
    return () => {
      alive = false;
      if (timer !== undefined) window.clearInterval(timer);
      document.removeEventListener('visibilitychange', onVisibility);
    };
  }, [pushToast]);

  useEffect(() => {
    const onEscapeClose = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      const masks = Array.from(document.querySelectorAll<HTMLElement>('.modal-backdrop, .modal-mask, .cc-drawer-mask'));
      const visible = masks
        .filter((el) => {
          const r = el.getBoundingClientRect();
          const st = getComputedStyle(el);
          return r.width > 0 && r.height > 0 && st.display !== 'none' && st.visibility !== 'hidden';
        })
        .sort((a, b) => {
          const za = Number.parseInt(getComputedStyle(a).zIndex || '0', 10) || 0;
          const zb = Number.parseInt(getComputedStyle(b).zIndex || '0', 10) || 0;
          return zb - za;
        });
      const topMask = visible[0];
      if (topMask) {
        e.preventDefault();
        topMask.click();
      }
    };
    window.addEventListener('keydown', onEscapeClose, true);
    return () => window.removeEventListener('keydown', onEscapeClose, true);
  }, []);

  useEffect(() => {
    let alive = true;
    const loadBadge = () => {
      apiGet<IntelFeedResponse>('/intel/feed', { limit: 1 })
        .then((res) => {
          if (alive && res?.summary) setIntelSummary(res.summary);
        })
        .catch(() => {});
    };
    const first = window.setTimeout(loadBadge, 2200);
    const timer = window.setInterval(loadBadge, 10 * 60 * 1000);
    return () => {
      alive = false;
      window.clearTimeout(first);
      window.clearInterval(timer);
    };
  }, [refreshAll]);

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
    <div className="app-shell v125-shell">
      <a href="#main-content" className="skip-link">跳转到主内容区</a>
      {/* 1 级全局左侧极简导航轨（64px 默认 / 196px 展开） */}
      <aside className={`v125-rail ${railExpanded ? 'is-expanded' : ''}`} aria-label="一级工作台导航">
        <button
          type="button"
          className="v125-rail-brand"
          onClick={() => navigate('/')}
          title={BRAND.name}
        >
          <span className="brand-mark">{BRAND.logoChar}</span>
          {railExpanded && <span className="v125-rail-brand-text">{BRAND.shortName}</span>}
        </button>

        <nav className="v125-rail-nav" aria-label="一级工作台">
          {NAV_ITEMS.map((item) => {
            const allowed = allowedRoutes.includes(item.path);
            const active = item.path === '/config' ? inGovernance : pathname === item.path;
            return (
              <button
                key={item.path}
                type="button"
                className={`v125-rail-item ${active ? 'active' : ''}`}
                style={allowed ? undefined : { opacity: 0.42 }}
                title={allowed ? item.label : `当前角色「${currentUser.role}」无权访问此页面`}
                aria-current={active ? 'page' : undefined}
                onClick={() => {
                  if (!allowed) {
                    pushToast('warn', `当前身份「${currentUser.role}」无权进入「${item.label}」，请切换对应岗位账号`);
                    return;
                  }
                  navigate(item.path);
                }}
              >
                <span className="v125-rail-icon"><RailIcon name={item.icon} /></span>
                <span className="v125-rail-label">{railExpanded ? item.label : item.shortLabel}</span>
              </button>
            );
          })}
        </nav>

        <div className="v125-rail-foot">
          <button
            type="button"
            className="v125-rail-toggle"
            data-rail-toggle="1"
            onClick={() => setRailExpanded((v) => !v)}
            title={railExpanded ? '收起导航栏' : '展开导航栏'}
            aria-label={railExpanded ? '收起导航栏' : '展开导航栏'}
          >
            <span aria-hidden="true">{railExpanded ? '⇤' : '⇥'}</span>
            {railExpanded && <span>收起侧栏</span>}
          </button>
        </div>
      </aside>

      {/* 右侧主工作区：单行 48px 上下文顶栏 + 沙盘条 + 页面内容 */}
      <div className="v125-stage">
        <header className="v125-hdr-single" data-v125-topbar="1">
          <div className="v125-hdr-left">
            <div className="v125-crumb" title={`${meta?.enterprise.enterprise_name || BRAND.workspaceFallback} / ${crumbTail}`}>
              <span className="v125-crumb-org">{meta?.enterprise.enterprise_name || BRAND.workspaceFallback}</span>
              <span className="crumb-sep">/</span>
              <strong className="v125-crumb-cur">{crumbTail}</strong>
            </div>

            <span className="v125-hdr-div" aria-hidden="true" />

            <div className="hdr-meta">
              <select className="ctx-select ctx-select-sm" aria-label="工厂范围选择" value={factory} onChange={(e) => setFactory(e.target.value)} title="工厂范围">
                <option value="all">全部工厂</option>
                {(meta?.factories || []).map((f) => (
                  <option key={f.factory_code} value={f.factory_code}>
                    {f.factory_code} · {f.factory_name}
                  </option>
                ))}
              </select>
              <span className="hdr-asof tnum" title="计划基准日">基准日 {meta?.enterprise.as_of_date || '—'}</span>
            </div>
          </div>

          <div className="v125-hdr-right">
            {activeJob && (
              <span className="pill pill-brand tnum" title={activeJob.stage_label}>
                后台计算 {activeJob.progress_pct}%
              </span>
            )}

            <button
              type="button"
              className="env-entry-btn"
              data-open-weather-btn="1"
              onClick={() => setWeatherOpen(true)}
              title="天气中心：查看实时天气与预测因子"
            >
              <span aria-hidden="true">☀</span> 天气
            </button>

            <button
              type="button"
              className={`env-entry-btn ${intelSummary && intelSummary.attention_count > 0 ? 'has-alert' : ''}`}
              data-open-intel-btn="1"
              onClick={() => setIntelOpen(true)}
              title="行业情报雷达：原料、冷链、政策与消费异动"
            >
              <span aria-hidden="true">◉</span> 雷达
              {intelSummary && intelSummary.attention_count > 0 && (
                <span
                  className={`env-badge ${intelSummary.red_count > 0 ? 'is-red' : 'is-orange'}`}
                  data-intel-badge="1"
                  title={`红色预警 ${intelSummary.red_count} 条 · 橙色关注 ${intelSummary.orange_count} 条`}
                >
                  {intelSummary.attention_count}
                </span>
              )}
            </button>

            <button type="button" className="v125-hdr-link" onClick={openFreshness} title="WMS 库存 / ERP 订单 / 预测数据鲜度">
              鲜度
            </button>

            <span className="v125-hdr-div" aria-hidden="true" />

            <button
              type="button"
              className={`btn btn-sim-entry ${sandbox.active ? 'is-active' : ''}`}
              data-open-sandbox-btn="1"
              data-sandbox-entry-btn="1"
              onClick={() => {
                const autoJump = meta?.policy_ui?.sandbox_auto_navigate_aps ?? true;
                if (sandbox.active) {
                  if (autoJump && pathname !== '/aps') {
                    navigate('/aps');
                    setSandboxComposerOpen(true);
                  } else {
                    setSandboxComposerOpen(!sandbox.composerOpen);
                  }
                } else {
                  void startSandbox(true);
                  if (autoJump && pathname !== '/aps') {
                    navigate('/aps');
                  }
                }
              }}
              title="多因子推演沙箱：组合推演并对比正式基线，确认后才落地"
            >
              {sandbox.active ? `沙箱中 (${(sandbox.data?.basket?.length ?? 0) > 0 ? sandbox.data?.basket?.length : (sandbox.data?.ops_count ?? 0)})` : '多因子沙箱'}
            </button>

            <button
              type="button"
              className={`btn-ai-pill ${aiOpen ? 'on' : ''}`}
              onClick={() => setAiOpen(!aiOpen)}
              title="快捷键 Ctrl+K 呼出 AI 决策助手"
            >
              <SparklesIcon size={13} />
              AI 助手
            </button>

            <NotificationCenter />

            {users.length > 0 ? (
              <select
                className="user-chip"
                aria-label="切换当前岗位身份"
                value={currentUser.username}
                onChange={(e) => {
                  switchUser(e.target.value).catch((err) => {
                    pushToast('err', `切换身份失败：${err instanceof Error ? err.message : '未知错误'}`);
                  });
                }}
                title="切换当前角色身份（实时生效岗位权限并记录真实审计人）"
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
            ) : (
              <span className="user-chip user-chip-static">{currentUser.display_name} · {currentUser.role}</span>
            )}

            <button type="button" className="v125-hdr-link" onClick={() => setLoginOpen(true)} title="账号密码登录">
              登录
            </button>
          </div>
        </header>

        {!isOnline && !isLocalHost && (
          <div className="offline-banner" role="alert">
            网络连接已断开，当前展示为本地缓存视图；恢复联网后将自动同步最新数据。
          </div>
        )}

        {(sandbox.active || Boolean(sandbox.lastCommitReceipt)) && <GlobalSimBar />}

        <div className="shell-body">
          <div className="main-col">
            <main id="main-content" className="page-scroll">
              <ErrorBoundary scope={pathname}>
                <Suspense fallback={<div className="empty-state">页面模块加载中…</div>}>
                  <Routes>
                    <Route path="/" element={<CockpitPage />} />
                    <Route
                      path="/demand"
                      element={
                        <RequireRole path="/demand" allowedRoutes={allowedRoutes} role={currentUser.role} onDenied={(m) => pushToast('warn', m)}>
                          <DemandPage />
                        </RequireRole>
                      }
                    />
                    <Route
                      path="/sop"
                      element={
                        <RequireRole path="/sop" allowedRoutes={allowedRoutes} role={currentUser.role} onDenied={(m) => pushToast('warn', m)}>
                          <SopPage />
                        </RequireRole>
                      }
                    />
                    <Route
                      path="/aps"
                      element={
                        <RequireRole path="/aps" allowedRoutes={allowedRoutes} role={currentUser.role} onDenied={(m) => pushToast('warn', m)}>
                          <ApsPage />
                        </RequireRole>
                      }
                    />
                    <Route path="/execution" element={<Navigate to="/aps" replace />} />
                    <Route
                      path="/config"
                      element={
                        <RequireRole path="/config" allowedRoutes={allowedRoutes} role={currentUser.role} onDenied={(m) => pushToast('warn', m)}>
                          <ConfigCenterPage />
                        </RequireRole>
                      }
                    />
                    <Route
                      path="/governance"
                      element={
                        <RequireRole path="/governance" allowedRoutes={allowedRoutes} role={currentUser.role} onDenied={(m) => pushToast('warn', m)}>
                          <ConfigCenterPage />
                        </RequireRole>
                      }
                    />
                    <Route path="/ops" element={<Navigate to="/config?tab=data" replace />} />
                    <Route path="*" element={<Navigate to="/" replace />} />
                  </Routes>
                </Suspense>
              </ErrorBoundary>
            </main>
          </div>

          <AiSidebar />
        </div>
      </div>

      <SlideDrawer
        open={freshOpen}
        onClose={() => setFreshOpen(false)}
        title="数据鲜度"
        subtitle="三条数据线各自多久更新一次、谁负责、能不能立刻重算"
        width={520}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          {freshLoading && <div className="empty-state">正在读取数据中台同步状态…</div>}
          {!freshLoading && freshLines.length === 0 && (
            <div className="empty-state">暂无接入记录：请先在「系统设置 · 数据导入与对账」上传 WMS / ERP 数据</div>
          )}
          {freshLines.map((row) => (
            <div key={row.key} className="card" style={{ padding: '12px 14px' }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <strong style={{ fontSize: 13 }}>{row.label}</strong>
                <span className={`pill ${row.status === '就绪' ? 'pill-ok' : 'pill-warn'}`}>{row.status}</span>
                <span className="sub-text">上次同步：{row.last_sync ? row.last_sync.replace('T', ' ').slice(0, 16) : '初始快照导入'}</span>
              </div>
              <div style={{ fontSize: 12, color: 'var(--ink-2)', marginTop: 6, lineHeight: 1.7 }}>
                <span className="tnum">{row.records.toLocaleString()}</span> {row.unit} · {row.source}
              </div>
              <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 4, lineHeight: 1.7 }}>{row.note}</div>
            </div>
          ))}

          <button
            className="btn btn-primary"
            disabled={recalcBusy}
            onClick={async () => {
              setRecalcBusy(true);
              try {
                const res = await apiPost<{ version_name?: string; computed_at?: string }>('/demand/pipeline/run', {
                  trigger_by: 'manual',
                  actor: currentUser.display_name,
                });
                pushToast('ok', `预测已重算：${res.version_name || '新版本'}（${res.computed_at || ''}）`);
                refreshAll();
              } catch (err) {
                pushToast('err', err instanceof Error ? err.message : '预测重算失败');
              } finally {
                setRecalcBusy(false);
              }
            }}
          >
            {recalcBusy ? '重算中…' : '立即一键重算预测'}
          </button>
        </div>
      </SlideDrawer>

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
        <form
          style={{ display: 'flex', flexDirection: 'column', gap: 10 }}
          onSubmit={async (e) => {
            e.preventDefault();
            if (loginBusy) return;
            setLoginBusy(true);
            try {
              await loginUser(loginName, loginPwd);
              setLoginOpen(false);
            } catch (err) {
              pushToast('err', err instanceof Error ? err.message : '登录失败');
            } finally {
              setLoginBusy(false);
            }
          }}
        >
          <label className="field-label">
            用户名
            <input
              className="text-input"
              autoComplete="username"
              value={loginName}
              onChange={(e) => setLoginName(e.target.value)}
              placeholder="用户名"
              disabled={loginBusy}
            />
          </label>
          <label className="field-label">
            密码
            <input
              className="text-input"
              type="password"
              autoComplete="current-password"
              value={loginPwd}
              onChange={(e) => setLoginPwd(e.target.value)}
              placeholder="密码"
              disabled={loginBusy}
            />
          </label>
          <button type="submit" className="btn btn-primary" disabled={loginBusy}>
            {loginBusy ? '登录中…' : '确认登录'}
          </button>
        </form>
      </ModalShell>

      <WeatherCenterDrawer open={weatherOpen} onClose={() => setWeatherOpen(false)} />
      <IntelRadarDrawer
        open={intelOpen}
        onClose={() => setIntelOpen(false)}
        onSummary={(s) => setIntelSummary(s)}
      />

      {toasts.length > 0 && (
        <div className="toast-stack" role="status" aria-live="polite">
          {toasts.map((t) => (
            <div key={t.id} className={`toast-item toast-${t.kind}`}>
              <span>{t.text}</span>
              <button
                type="button"
                aria-label="关闭通知"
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
    <ErrorBoundary scope="root">
      <BrowserRouter>
        <AppProvider>
          <ShellLayout />
        </AppProvider>
      </BrowserRouter>
    </ErrorBoundary>
  );
}