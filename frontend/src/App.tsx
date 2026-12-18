import { Suspense, lazy, useEffect, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { apiGet, apiPost } from './api/client';
import { BRAND } from './brand';
import AiSidebar from './components/AiSidebar';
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
}

// V3.0 一级工作台只保留 4 个 Tab（设置与运维收进顶栏双层治理中心）
const NAV_ITEMS: NavItem[] = [
  { path: '/', label: '经营总览' },
  { path: '/demand', label: '销售预测' },
  { path: '/sop', label: '库存健康' },
  { path: '/aps', label: '智能排产 (MPS/APS)' },
  { path: '/config', label: '系统设置' },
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
    sandbox,
    startSandbox,
    setSandboxComposerOpen,
    refreshAll,
  } = useAppContext();

  const [loginOpen, setLoginOpen] = useState(false);
  const [freshOpen, setFreshOpen] = useState(false);
  const [freshLines, setFreshLines] = useState<FreshnessLine[]>([]);
  const [freshLoading, setFreshLoading] = useState(false);
  const [recalcBusy, setRecalcBusy] = useState(false);
  const [loginName, setLoginName] = useState('admin');
  const [loginPwd, setLoginPwd] = useState('123456');
  const [weatherOpen, setWeatherOpen] = useState(false);
  const [intelOpen, setIntelOpen] = useState(false);
  const [intelSummary, setIntelSummary] = useState<IntelSummary | null>(null);
  const [activeJob, setActiveJob] = useState<{ job_id: string; title: string; progress_pct: number; stage_label: string; status: string } | null>(null);
  const allowedRoutes = currentUser.allowed_routes || ['/', '/ops', '/demand', '/sop', '/aps', '/execution', '/config', '/governance'];
  const inGovernance = pathname === '/config' || pathname === '/governance';
  const activeNav = NAV_ITEMS.find((n) => n.path === pathname);
  const crumbTail = inGovernance ? '系统设置' : activeNav?.label || '经营总览';

  /** 打开数据鲜度抽屉时实时拉取三条数据线的同步时间与记录数。 */
  const openFreshness = () => {
    setFreshOpen(true);
    setFreshLoading(true);
    apiGet<{ lines: FreshnessLine[] }>('/ingestion/state')
      .then((res) => setFreshLines(res.lines || []))
      .catch((e) => pushToast('err', `数据鲜度加载失败：${(e as Error).message}`))
      .finally(() => setFreshLoading(false));
  };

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

  // 全局 Esc 关闭任意遮罩弹窗/抽屉，避免用户被弹窗挡住无法返回（任何页面一致）
  useEffect(() => {
    const onEscapeClose = (e: KeyboardEvent) => {
      if (e.key !== 'Escape') return;
      const masks = Array.from(document.querySelectorAll<HTMLElement>('.modal-backdrop, .modal-mask, .cc-drawer-mask'));
      const visible = masks.find((el) => {
        const r = el.getBoundingClientRect();
        const st = getComputedStyle(el);
        return r.width > 0 && r.height > 0 && st.display !== 'none' && st.visibility !== 'hidden';
      });
      if (visible) {
        e.preventDefault();
        visible.click();
      }
    };
    window.addEventListener('keydown', onEscapeClose, true);
    return () => window.removeEventListener('keydown', onEscapeClose, true);
  }, []);

  // 行业雷达轻量角标：仅拉取摘要计数，不在主界面堆叠新闻列表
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
    <div className="app-shell">
      <div className="top-shell">
        <header className="hdr-tier1">
          <div className="hdr-brand">
            <div className="brand-mark">{BRAND.logoChar}</div>
            <div className="brand-block">
              <div className="brand-name">MTS 智能产销决策平台</div>
              <div className="brand-crumb" title={`${meta?.enterprise.enterprise_name || BRAND.workspaceFallback} / ${crumbTail}`}>
                {meta?.enterprise.enterprise_name || BRAND.workspaceFallback}
                <span className="crumb-sep">/</span>
                {crumbTail}
              </div>
            </div>
          </div>

          <div className="hdr-right">
            <div className="hdr-meta">
              <select className="ctx-select ctx-select-sm" value={factory} onChange={(e) => setFactory(e.target.value)} title="工厂范围">
                <option value="all">全部工厂</option>
                {(meta?.factories || []).map((f) => (
                  <option key={f.factory_code} value={f.factory_code}>
                    {f.factory_code} · {f.factory_name}
                  </option>
                ))}
              </select>
              <span className="hdr-asof tnum" title="计划基准日">基准日 {meta?.enterprise.as_of_date || '—'}</span>
            </div>

            <button
              type="button"
              className={`btn btn-sim-entry ${sandbox.active ? 'is-active' : ''}`}
              data-open-sandbox-btn="1"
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
              title="多因子推演沙箱：把行业情报、天气信号与手输消息装入事件篮子，组合推演并对比正式基线，确认后才落地"
              data-sandbox-entry-btn="1"
            >
              {sandbox.active ? `多因子沙箱中 (${(sandbox.data?.basket?.length ?? 0) > 0 ? sandbox.data?.basket?.length : (sandbox.data?.ops_count ?? 0)})` : '多因子沙箱'}
            </button>

            <button
              type="button"
              className={`btn-ai-pill ${aiOpen ? 'on' : ''}`}
              onClick={() => setAiOpen(!aiOpen)}
              title="快捷键 Ctrl+K 呼出 AI 决策助手"
            >
              <SparklesIcon size={13} />
              AI 决策助手
            </button>

            <NotificationCenter />

            <button
              type="button"
              className={`icon-btn ${inGovernance ? 'on' : ''}`}
              onClick={() => navigate('/config')}
              title="系统设置（产线与主数据 / 计划规则 / 数据与系统）"
              aria-label="系统设置与运维"
            >
              <span aria-hidden="true">⚙</span>
            </button>

            {users.length > 0 ? (
              <select
                className="user-chip"
                value={currentUser.username}
                onChange={(e) => {
                  switchUser(e.target.value).catch(() => {});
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
          </div>
        </header>

        <div className="hdr-tier2">
          <nav className="nav-tabs" aria-label="一级工作台">
            {NAV_ITEMS.map((item) => {
              const allowed = allowedRoutes.includes(item.path);
              const active = pathname === item.path;
              return (
                <button
                  key={item.path}
                  type="button"
                  className={`nav-tab ${active ? 'active' : ''}`}
                  style={allowed ? undefined : { opacity: 0.45 }}
                  title={allowed ? item.label : `当前角色「${currentUser.role}」无权访问此页面`}
                  onClick={() => {
                    if (!allowed) {
                      pushToast('warn', `当前身份「${currentUser.role}」无权进入「${item.label}」，请切换对应岗位账号`);
                      return;
                    }
                    navigate(item.path);
                  }}
                >
                  {item.label}
                </button>
              );
            })}
          </nav>

          <div className="hdr-tier2-right">
            {activeJob && (
              <span className="pill pill-brand tnum" title={activeJob.stage_label}>
                后台计算 {activeJob.progress_pct}% · {activeJob.title}
              </span>
            )}
            <button
              type="button"
              className="env-entry-btn"
              data-open-weather-btn="1"
              onClick={() => setWeatherOpen(true)}
              title="天气中心：查看实时天气，查询任意地点与任意时间点天气；自动天气因子已接入预测与排产"
            >
              <span aria-hidden="true">☀</span> 天气
            </button>
            <button
              type="button"
              className={`env-entry-btn ${intelSummary && intelSummary.attention_count > 0 ? 'has-alert' : ''}`}
              data-open-intel-btn="1"
              onClick={() => setIntelOpen(true)}
              title="行业情报雷达：食品快消原料、冷链、政策与消费异动；仅供研判，不会自动改写正式计划"
            >
              <span aria-hidden="true">◉</span> 行业雷达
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
            <button type="button" className="link-btn" onClick={openFreshness} title="WMS 库存 / ERP 订单 / 预测三条数据各自的鲜度">
              数据鲜度
            </button>
            <button type="button" className="link-btn" onClick={() => setLoginOpen(true)} title="账号密码登录">
              登录
            </button>
          </div>
        </div>
      </div>

      {(sandbox.active || Boolean(sandbox.lastCommitReceipt)) && <GlobalSimBar />}

      <div className="shell-body">
        <div className="main-col">
          <main className="page-scroll">
            <Suspense fallback={<div className="empty-state">页面模块加载中…</div>}>
              <Routes>
                <Route path="/" element={<CockpitPage />} />
                <Route path="/demand" element={<DemandPage />} />
                <Route path="/sop" element={<SopPage />} />
                <Route path="/aps" element={<ApsPage />} />
                <Route path="/execution" element={<Navigate to="/aps" replace />} />
                <Route path="/config" element={<ConfigCenterPage />} />
                <Route path="/governance" element={<ConfigCenterPage />} />
                {/* 兼容旧入口与通知深链 */}
                <Route path="/ops" element={<Navigate to="/config?tab=data" replace />} />
                <Route path="*" element={<Navigate to="/" replace />} />
              </Routes>
            </Suspense>
          </main>
        </div>

        <AiSidebar />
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

      <WeatherCenterDrawer open={weatherOpen} onClose={() => setWeatherOpen(false)} />
      <IntelRadarDrawer
        open={intelOpen}
        onClose={() => setIntelOpen(false)}
        onSummary={(s) => setIntelSummary(s)}
      />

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