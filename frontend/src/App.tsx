import React, { Suspense, lazy, useEffect, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom';
import { apiGet, apiPost } from './api/client';
import { BRAND } from './brand';
import AiSidebar from './components/AiSidebar';
import GlobalSimBar from './components/GlobalSimBar';
import NotificationCenter from './components/NotificationCenter';
import { ModalShell } from './components/Phase9Panels';
import { SlideDrawer } from './components/SlideDrawer';
import {
  ApsIcon,
  CockpitIcon,
  ConfigIcon,
  DemandIcon,
  SopIcon,
  SparklesIcon,
} from './components/Icons';
import { AppProvider, useAppContext } from './store/AppContext';

const ApsPage = lazy(() => import('./pages/ApsPage'));
const CockpitPage = lazy(() => import('./pages/CockpitPage'));
const ConfigPage = lazy(() => import('./pages/ConfigPage'));
const DemandPage = lazy(() => import('./pages/DemandPage'));
const OpsPage = lazy(() => import('./pages/OpsPage'));
const SopPage = lazy(() => import('./pages/SopPage'));

interface FreshnessLine {
  key: string; label: string; status: string;
  last_sync: string; records: number; unit: string; source: string; note: string;
}

interface NavGroup {
  group: string;
  items: {
    path: string;
    label: string;
    icon: React.ReactNode;
    badgeKey?: 'pending_reviews' | 'unseen_profiles';
  }[];
}

// 计划主线只留 4 个页面：总览 / 需求 / 库存齐套 / 排产。执行反馈交给客户 MES，不在这里重复汇报。
const NAV_GROUPS: NavGroup[] = [
  {
    group: '计划主线',
    items: [
      { path: '/', label: '经营总览', icon: <CockpitIcon /> },
      { path: '/demand', label: '需求预测', icon: <DemandIcon /> },
      { path: '/sop', label: '库存与齐套', icon: <SopIcon /> },
      { path: '/aps', label: '智能排产', icon: <ApsIcon /> },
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
    simState,
    openGlobalSim,
    refreshAll,
  } = useAppContext();

  const [loginOpen, setLoginOpen] = useState(false);
  const [configOpen, setConfigOpen] = useState(false);
  const [configTab, setConfigTab] = useState<'config' | 'ops'>('config');
  const [freshOpen, setFreshOpen] = useState(false);
  const [freshLines, setFreshLines] = useState<FreshnessLine[]>([]);
  const [freshLoading, setFreshLoading] = useState(false);
  const [recalcBusy, setRecalcBusy] = useState(false);
  const [loginName, setLoginName] = useState('admin');
  const [loginPwd, setLoginPwd] = useState('123456');
  const [activeJob, setActiveJob] = useState<{ job_id: string; title: string; progress_pct: number; stage_label: string; status: string } | null>(null);
  const allowedRoutes = currentUser.allowed_routes || ['/', '/ops', '/demand', '/sop', '/aps', '/execution', '/config'];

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
          <div className="brand-logo">{BRAND.logoChar}</div>
          <div style={{ minWidth: 0 }}>
            <div className="brand-title" style={{ fontSize: 14.5, whiteSpace: 'nowrap' }}>{BRAND.shortName}</div>
            <div
              className="brand-sub"
              title={BRAND.tagline}
              style={{ fontSize: 9.5, letterSpacing: 0, lineHeight: 1.35, whiteSpace: 'normal' }}
            >
              {BRAND.tagline}
            </div>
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
          <button
            className="btn btn-sm btn-ghost"
            style={{ marginTop: 8, width: '100%' }}
            onClick={() => setConfigOpen(true)}
            title="连接器、算法参数、词表与运维入口都收在这里"
          >
            <ConfigIcon size={12} /> 后台与算法配置
          </button>
        </div>
      </nav>

      <div className="main-col">
        <header className="topbar">
          <div className="topbar-left">
            <span className="ent-name" style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)' }}>
              {meta?.enterprise.enterprise_name || BRAND.workspaceFallback}
            </span>
            <select className="ctx-select" value={factory} onChange={(e) => setFactory(e.target.value)} title="工厂范围">
              <option value="all">全部工厂</option>
              {(meta?.factories || []).map((f) => (
                <option key={f.factory_code} value={f.factory_code}>
                  {f.factory_code} · {f.factory_name}
                </option>
              ))}
            </select>
            <span className="as-of tnum" style={{ fontSize: 11.5, color: 'var(--faint)' }}>
              基准日 {meta?.enterprise.as_of_date || '—'}
            </span>
          </div>

          <div className="topbar-right">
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
                  style={{ maxWidth: 'clamp(112px, 14vw, 180px)', whiteSpace: 'nowrap', height: 30, lineHeight: '20px' }}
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
            <NotificationCenter />
            <button className="btn btn-sm btn-ghost" onClick={openFreshness} title="WMS 库存 / ERP 订单 / 预测三条数据各自的鲜度">
              数据鲜度
            </button>
            <button
              className={`btn btn-sm ${simState.active ? 'btn-soft' : 'btn-ghost'}`}
              onClick={openGlobalSim}
              title="有情况就点这里：说一句，系统重排一版给你看，确认后覆盖生效"
            >
              模拟经营
            </button>
            <button
              className={`btn btn-sm ${aiOpen ? 'btn-soft' : 'btn-primary'}`}
              onClick={() => setAiOpen(!aiOpen)}
              title="快捷键 Ctrl+K 呼出/收起 AI 助手"
            >
              <SparklesIcon size={13} />
              {aiOpen ? '收起 AI' : <span className="ai-label">AI 助手<span className="ai-hotkey"> (Ctrl+K)</span></span>}
            </button>
          </div>
        </header>

        {simState.active && <GlobalSimBar />}

        <main className="page-scroll">
          <Suspense fallback={<div className="empty-state">页面模块加载中…</div>}>
            <Routes>
              <Route path="/" element={<CockpitPage />} />
              <Route path="/demand" element={<DemandPage />} />
              <Route path="/sop" element={<SopPage />} />
              <Route path="/aps" element={<ApsPage />} />
              {/* 执行反馈由客户 MES 承担；运维与回滚、后台配置统一收进侧边栏抽屉 */}
              <Route path="/execution" element={<Navigate to="/" replace />} />
              <Route path="/config" element={<Navigate to="/" replace />} />
              <Route path="/ops" element={<Navigate to="/" replace />} />
              <Route path="*" element={<Navigate to="/" replace />} />
            </Routes>
          </Suspense>
        </main>
      </div>

      <AiSidebar />

      <SlideDrawer
        open={configOpen}
        onClose={() => setConfigOpen(false)}
        title="后台与算法配置"
        subtitle="连接器 · 算法参数 · 词表规则 · 运维与回滚（日常排产不需要进来）"
        width={920}
        headerExtra={
          <div style={{ display: 'flex', gap: 6 }}>
            {([
              ['config', '算法与数据'],
              ['ops', '运维与回滚'],
            ] as const).map(([k, label]) => (
              <button
                key={k}
                className={`btn btn-sm ${configTab === k ? 'btn-primary' : 'btn-ghost'}`}
                onClick={() => setConfigTab(k)}
              >
                {label}
              </button>
            ))}
          </div>
        }
      >
        <Suspense fallback={<div className="empty-state">模块加载中…</div>}>
          {configTab === 'config' ? <ConfigPage /> : <OpsPage />}
        </Suspense>
      </SlideDrawer>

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
            <div className="empty-state">暂无接入记录：请先在「后台配置 · 数据接入」上传 WMS / ERP 数据</div>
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
