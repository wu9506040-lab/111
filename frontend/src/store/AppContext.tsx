import React, { createContext, useCallback, useContext, useEffect, useState } from 'react';
import { apiDelete, apiGet, apiPost, apiPostForm } from '../api/client';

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

export interface SimParams {
  event_type: 'insert' | 'factory' | 'market' | 'material';
  sku_id: string;
  sku_name: string;
  line_code: string;
  line_name: string;
  material_code: string;
  material_name: string;
  qty: number;
  pct: number;
  hours: number;
  delay_days: number;
  target_date: string;
  note: string;
}

export interface SimStrategies {
  enable_transfer: boolean;
  transfer_qty: number;
  use_alternate_material: boolean;
  overtime_hours: 0 | 4 | 8;
}

export interface SimApsOverride {
  mo_id: string;
  line_code: string;
  start_date: string;
  due_date: string;
}

export interface SimCompareRow {
  metric: string;
  unit: string;
  before: number;
  after: number;
  delta: number;
  good: boolean;
}

export interface SimStep {
  step_no: number;
  key: 'parse' | 'inventory' | 'schedule' | 'finance';
  title: string;
  status: 'ok' | 'warn';
  summary: string;
  details?: string[];
  comparison?: SimCompareRow[];
}

export interface SimChangeItem {
  id: string;
  domain: 'demand' | 'inventory' | 'aps';
  title: string;
  detail: string;
  selected: boolean;
}

export interface SimOptionsMeta {
  skus: { sku_id: string; sku_name: string; main_line: string }[];
  lines: { line_code: string; line_name: string }[];
  materials: { material_code: string; material_name: string }[];
}

/** 一次模拟推演的后端返回：事件类型、4步白盒流水、可编辑参数、策略组合与改前改后差值。 */
export interface SimResult {
  event_type: 'factory' | 'insert' | 'market' | 'material' | 'mixed' | 'clarify';
  needs_clarification?: boolean;
  clarification_message?: string;
  examples?: { id: string; label: string; text: string }[];
  scope_rule: string;
  summary: string;
  parsed_params?: SimParams | null;
  strategies?: SimStrategies;
  steps?: SimStep[];
  change_items?: SimChangeItem[];
  options_meta?: SimOptionsMeta;
  diff: {
    old_forecast_sum: number;
    new_forecast_sum: number;
    old_late_count: number;
    new_late_count: number;
    old_otd: number;
    new_otd: number;
    old_inventory_qty?: number;
    new_inventory_qty?: number;
    old_kitting_pct?: number;
    new_kitting_pct?: number;
    net_profit_delta_wan?: number;
    line_code?: string;
    old_line_load?: number;
    new_line_load?: number;
    transfer_trucks?: number;
    freight_cost_yuan?: number;
    src_remain_dos?: number;
    overtime_cost_yuan?: number;
  };
  demand_draft: Record<string, unknown> | null;
  inventory_draft: Record<string, unknown> | null;
  aps_draft: Record<string, unknown> | null;
  maint_blocks: Record<string, unknown>[];
  computed_at: string;
  parsed_by: string;
  actor: string;
}

export interface SimState {
  active: boolean;
  composerOpen: boolean;
  running: boolean;
  events: string[];
  result: SimResult | null;
  /** 三侧影响范围：由后端 event_type 自动点亮，也允许人工改只看某几侧。 */
  affected: { demand: boolean; inventory: boolean; aps: boolean };
  /** 计划员在甘特草稿上手工挪过的工单，发布时一并落库。 */
  apsDraftEdited: Record<string, unknown> | null;
  /** 计划员在甘特图沙箱中的手调覆盖清单（供 recompute 回算与 publish 落库）。 */
  apsOverrides: SimApsOverride[];
  publishedVersion: string;
  /** 发布后由治理中心统一签发的变更单号（CR-YYYYMMDD-NN）。 */
  publishedCr: string;
}

export interface SandboxKpis {
  otd_pct: number;
  late_jobs: number;
  overflow_jobs: number;
  total_jobs: number;
  avg_load_pct: number;
  max_line_load_pct: number;
  bottleneck_line: string;
  overloaded_days_count: number;
  overtime_cost_yuan: number;
  demand_total_qty: number;
  scheduled_total_qty: number;
  gap_cases: number;
  fulfillment_rate_pct: number;
}

export interface SandboxComparison {
  formal: SandboxKpis;
  sandbox: SandboxKpis;
  delta: {
    otd_pct: number;
    gap_cases: number;
    max_line_load_pct: number;
    avg_load_pct: number;
    extra_cost_yuan: number;
    fulfillment_rate_pct: number;
    late_jobs: number;
  };
}

export interface SandboxOpRecord {
  id: string;
  op_type: string;
  label: string;
  at: string;
}

export interface SandboxPayload {
  session_id: string;
  factory: string;
  actor: string;
  created_at: string;
  ops_count: number;
  ops: SandboxOpRecord[];
  comparison: SandboxComparison;
  aps_overview: Record<string, unknown>;
  demand_board: Record<string, unknown>;
  last_op_summary?: {
    squeezed_orders?: Record<string, unknown>[];
    pushed_orders?: Record<string, unknown>[];
  };
}

export interface SandboxState {
  active: boolean;
  sessionId: string;
  running: boolean;
  data: SandboxPayload | null;
}

const EMPTY_SANDBOX: SandboxState = {
  active: false,
  sessionId: '',
  running: false,
  data: null,
};

const EMPTY_SIM: SimState = {
  active: false,
  composerOpen: false,
  running: false,
  events: [],
  result: null,
  affected: { demand: false, inventory: false, aps: false },
  apsDraftEdited: null,
  apsOverrides: [],
  publishedVersion: '',
  publishedCr: '',
};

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
  simState: SimState;
  openGlobalSim: () => void;
  exitGlobalSim: () => void;
  resetGlobalSim: () => void;
  runGlobalSimEvent: (text: string, files?: File[]) => Promise<SimResult | null>;
  recomputeGlobalSim: (
    params: SimParams,
    strategies: SimStrategies,
    apsOverrides?: SimApsOverride[],
  ) => Promise<SimResult | null>;
  applySimApsOverride: (override: SimApsOverride) => Promise<SimResult | null>;
  updateSimStrategies: (patch: Partial<SimStrategies>) => Promise<SimResult | null>;
  setSimAffected: (next: { demand: boolean; inventory: boolean; aps: boolean }) => void;
  setApsDraftEdited: (draft: Record<string, unknown> | null) => void;
  publishGlobalSim: (opts?: {
    demandVersionName?: string;
    apsVersionName?: string;
    note?: string;
    selectedChangeIds?: string[];
  }) => Promise<void>;
  sandbox: SandboxState;
  startSandbox: () => Promise<SandboxPayload | null>;
  runSandboxOp: (opType: string, payload: Record<string, unknown>) => Promise<SandboxPayload | null>;
  undoSandboxOp: () => Promise<SandboxPayload | null>;
  commitSandbox: (note?: string) => Promise<boolean>;
  discardSandbox: () => Promise<void>;
}

const GOVERNANCE_ROUTE = '/governance';

/** 兼容历史账号数据：治理中心入口对所有岗位开放，缺失时前端补齐，避免被路由守卫误拦。 */
function withGovernanceRoute(user: LocalUser): LocalUser {
  const routes = user.allowed_routes || [];
  if (routes.includes(GOVERNANCE_ROUTE)) return user;
  return { ...user, allowed_routes: [...routes, GOVERNANCE_ROUTE] };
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
  const [simState, setSimState] = useState<SimState>(EMPTY_SIM);
  const [sandbox, setSandbox] = useState<SandboxState>(EMPTY_SANDBOX);
  const [currentUser, setCurrentUser] = useState<LocalUser>({
    user_id: 'U-ADMIN',
    username: 'admin',
    display_name: '张厂长',
    role: '管理层',
    allowed_routes: ['/', '/ops', '/demand', '/sop', '/aps', '/execution', '/config', '/governance'],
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
          const normalized = res.users.map(withGovernanceRoute);
          setUsers(normalized);
          setCurrentUser((prev) => normalized.find((u) => u.username === prev.username) || normalized[0]);
        }
      })
      .catch(() => {});
  }, []);

  const switchUser = useCallback(async (username: string) => {
    const res = await apiPost<LocalUser & { token: string }>('/auth/switch', { username });
    if (res.token) window.localStorage.setItem('platform_auth_token', res.token);
    setCurrentUser(withGovernanceRoute({
      user_id: res.user_id,
      username: res.username,
      display_name: res.display_name,
      role: res.role,
      allowed_routes: res.allowed_routes,
    }));
    setToasts((prev) => [
      ...prev.slice(-3),
      { id: `u-${Date.now()}`, kind: 'info', text: `已切换身份：${res.display_name}（${res.role} · RBAC 权限已生效）` },
    ]);
  }, []);

  const loginUser = useCallback(async (username: string, password: string) => {
    const res = await apiPost<LocalUser & { token: string }>('/auth/login', { username, password });
    if (res.token) window.localStorage.setItem('platform_auth_token', res.token);
    setCurrentUser(withGovernanceRoute({
      user_id: res.user_id,
      username: res.username,
      display_name: res.display_name,
      role: res.role,
      allowed_routes: res.allowed_routes,
    }));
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

  // ---------------- 全维度高保真模拟推演沙箱 ----------------
  const startSandbox = useCallback(async (): Promise<SandboxPayload | null> => {
    setSandbox((prev) => ({ ...prev, active: true, running: true }));
    try {
      const res = await apiPost<SandboxPayload>('/sandbox/start', {
        factory,
        actor: currentUser.display_name,
      });
      setSandbox({ active: true, sessionId: res.session_id, running: false, data: res });
      pushToast('info', '已开启模拟推演沙箱：需求调整与甘特图全部干预均在沙箱试算，不影响正式版');
      return res;
    } catch (err) {
      setSandbox(EMPTY_SANDBOX);
      pushToast('err', err instanceof Error ? err.message : '开启模拟推演沙箱失败');
      return null;
    }
  }, [factory, currentUser.display_name, pushToast]);

  const runSandboxOp = useCallback(
    async (opType: string, payload: Record<string, unknown>): Promise<SandboxPayload | null> => {
      let sid = sandbox.sessionId;
      if (!sid) {
        const started = await startSandbox();
        if (!started) return null;
        sid = started.session_id;
      }
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPost<SandboxPayload>(`/sandbox/${sid}/op`, {
          op_type: opType,
          payload,
          actor: currentUser.display_name,
        });
        setSandbox({ active: true, sessionId: res.session_id, running: false, data: res });
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '沙箱操作执行失败');
        return null;
      }
    },
    [sandbox.sessionId, startSandbox, currentUser.display_name, pushToast],
  );

  const undoSandboxOp = useCallback(async (): Promise<SandboxPayload | null> => {
    if (!sandbox.sessionId) return null;
    setSandbox((prev) => ({ ...prev, running: true }));
    try {
      const res = await apiPost<SandboxPayload>(`/sandbox/${sandbox.sessionId}/undo`, {});
      setSandbox({ active: true, sessionId: res.session_id, running: false, data: res });
      pushToast('ok', '已撤销沙箱内上一步操作');
      return res;
    } catch (err) {
      setSandbox((prev) => ({ ...prev, running: false }));
      pushToast('warn', err instanceof Error ? err.message : '沙箱撤销失败');
      return null;
    }
  }, [sandbox.sessionId, pushToast]);

  const commitSandbox = useCallback(
    async (note?: string): Promise<boolean> => {
      if (!sandbox.sessionId) return false;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPost<{ applied_ops_count: number; rollback_snapshot_id: string }>(
          `/sandbox/${sandbox.sessionId}/commit`,
          { actor: currentUser.display_name, note: note || '' },
        );
        setSandbox(EMPTY_SANDBOX);
        setSimState(EMPTY_SIM);
        refreshAll();
        pushToast('ok', `已将 ${res.applied_ops_count} 项沙箱调整确认覆盖正式版并持久化落库（备份快照 ${res.rollback_snapshot_id}）`);
        return true;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '覆盖正式版失败');
        return false;
      }
    },
    [sandbox.sessionId, currentUser.display_name, refreshAll, pushToast],
  );

  const discardSandbox = useCallback(async () => {
    const sid = sandbox.sessionId;
    setSandbox(EMPTY_SANDBOX);
    setSimState(EMPTY_SIM);
    if (sid) {
      try {
        await apiDelete(`/sandbox/${sid}`);
      } catch {
        // ignore cleanup error
      }
    }
    refreshAll();
    pushToast('info', '已放弃本次模拟推演，正式版计划已还原且毫发无损');
  }, [sandbox.sessionId, refreshAll, pushToast]);

  // ---------------- 全局模拟经营 ----------------
  const openGlobalSim = useCallback(() => {
    setSimState((prev) => ({ ...prev, active: true, composerOpen: true }));
  }, []);

  const exitGlobalSim = useCallback(() => {
    setSimState({ ...EMPTY_SIM });
  }, []);

  const resetGlobalSim = useCallback(() => {
    setSimState((prev) => ({ ...EMPTY_SIM, active: prev.active, composerOpen: true }));
  }, []);

  const setSimAffected = useCallback((next: { demand: boolean; inventory: boolean; aps: boolean }) => {
    setSimState((prev) => ({ ...prev, affected: next }));
  }, []);

  const setApsDraftEdited = useCallback((draft: Record<string, unknown> | null) => {
    setSimState((prev) => ({
      ...prev,
      apsDraftEdited: draft,
      affected: draft ? { ...prev.affected, aps: true } : prev.affected,
    }));
  }, []);

  const runGlobalSimEvent = useCallback(
    async (text: string, files?: File[]): Promise<SimResult | null> => {
      const trimmed = (text || '').trim();
      if (!trimmed && !(files && files.length)) return null;
      setSimState((prev) => ({ ...prev, running: true, active: true }));
      try {
        const res = await apiPostForm<SimResult>('/sim/parse-and-run', { text: trimmed, factory, actor: currentUser.display_name }, files);
        if (res.needs_clarification) {
          setSimState((prev) => ({
            ...prev,
            running: false,
            composerOpen: true,
            result: res,
          }));
          pushToast('warn', res.clarification_message || '请描述具体的产销推演事件');
          return res;
        }
        setSimState((prev) => ({
          ...prev,
          running: false,
          composerOpen: false,
          result: res,
          events: [...prev.events, trimmed].filter(Boolean).slice(-6),
          affected: {
            demand: Boolean(res.demand_draft),
            inventory: Boolean(res.inventory_draft),
            aps: Boolean(res.aps_draft),
          },
          apsDraftEdited: res.aps_draft,
          apsOverrides: [],
        }));
        return res;
      } catch (err) {
        setSimState((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '模拟推演失败');
        return null;
      }
    },
    [factory, currentUser.display_name, pushToast],
  );

  const recomputeGlobalSim = useCallback(
    async (
      params: SimParams,
      strategies: SimStrategies,
      apsOverrides?: SimApsOverride[],
    ): Promise<SimResult | null> => {
      const nextOverrides = apsOverrides ?? simState.apsOverrides;
      setSimState((prev) => ({ ...prev, running: true, active: true }));
      try {
        const res = await apiPost<SimResult>('/sim/recompute', {
          params,
          strategies,
          aps_overrides: nextOverrides,
          factory,
          actor: currentUser.display_name,
          parsed_by: 'manual-recompute',
        });
        setSimState((prev) => ({
          ...prev,
          running: false,
          result: res,
          affected: {
            demand: Boolean(res.demand_draft),
            inventory: Boolean(res.inventory_draft),
            aps: Boolean(res.aps_draft),
          },
          apsDraftEdited: res.aps_draft,
          apsOverrides: nextOverrides,
        }));
        return res;
      } catch (err) {
        setSimState((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '按调整重算失败');
        return null;
      }
    },
    [factory, currentUser.display_name, pushToast, simState.apsOverrides],
  );

  const applySimApsOverride = useCallback(
    async (override: SimApsOverride): Promise<SimResult | null> => {
      const curParams = simState.result?.parsed_params;
      if (!curParams) return null;
      const curStrat: SimStrategies = simState.result?.strategies ?? {
        enable_transfer: false,
        transfer_qty: 0,
        use_alternate_material: false,
        overtime_hours: 0,
      };
      const nextOverrides = [
        ...simState.apsOverrides.filter((o) => o.mo_id !== override.mo_id),
        override,
      ];
      return recomputeGlobalSim(curParams, curStrat, nextOverrides);
    },
    [simState.result, simState.apsOverrides, recomputeGlobalSim],
  );

  const updateSimStrategies = useCallback(
    async (patch: Partial<SimStrategies>): Promise<SimResult | null> => {
      const curParams = simState.result?.parsed_params;
      if (!curParams) return null;
      const curStrat: SimStrategies = simState.result?.strategies ?? {
        enable_transfer: false,
        transfer_qty: 0,
        use_alternate_material: false,
        overtime_hours: 0,
      };
      const nextStrat: SimStrategies = { ...curStrat, ...patch };
      return recomputeGlobalSim(curParams, nextStrat, simState.apsOverrides);
    },
    [simState.result, simState.apsOverrides, recomputeGlobalSim],
  );

  const publishGlobalSim = useCallback(
    async (opts?: {
      demandVersionName?: string;
      apsVersionName?: string;
      note?: string;
      selectedChangeIds?: string[];
    }) => {
      const res = simState.result;
      const hasApsDraft = Boolean(simState.apsDraftEdited);
      if ((!res || res.needs_clarification) && !hasApsDraft) {
        pushToast('warn', '还没有可发布的推演结果或排产草稿');
        return;
      }
      const stamp = new Date();
      const ymd = `${stamp.getFullYear()}${String(stamp.getMonth() + 1).padStart(2, '0')}${String(stamp.getDate()).padStart(2, '0')}`;
      const demandName = opts?.demandVersionName || `FC-${ymd}-即时预测`;
      const apsName = opts?.apsVersionName || `APS-${ymd}-重排版`;
      const scopeText = [
        simState.affected.demand ? '需求预测' : '',
        simState.affected.inventory ? '库存健康' : '',
        simState.affected.aps ? '智能排产' : '',
      ]
        .filter(Boolean)
        .join(' / ');
      try {
        await apiPost('/sim/publish', {
          publish_demand: Boolean(simState.affected.demand && res?.demand_draft),
          demand_version_name: demandName,
          publish_aps: Boolean(simState.affected.aps && (simState.apsDraftEdited || res?.aps_draft)),
          aps_version_name: apsName,
          note: opts?.note || res?.summary || '排产甘特手工拖拽调整发布',
          demand_draft: res?.demand_draft ?? null,
          aps_draft: simState.apsDraftEdited || res?.aps_draft || null,
          maint_blocks: res?.maint_blocks ?? [],
          selected_change_ids: opts?.selectedChangeIds ?? (res?.change_items || []).filter((c) => c.selected).map((c) => c.id),
          strategies: res?.strategies ?? null,
          actor: currentUser.display_name,
        });
        let crNo = '';
        try {
          const cr = await apiPost<{ cr_no: string; status: string }>('/governance/change-requests', {
            scenario: res?.summary || '排产甘特手工拖拽调整',
            scope: scopeText || '智能排产',
            kpi_preview: res
              ? {
                  forecast_sum: res.diff.new_forecast_sum,
                  otd: res.diff.new_otd,
                  late_count: res.diff.new_late_count,
                }
              : {},
            actor: currentUser.display_name,
            note: opts?.note || res?.scope_rule || '',
          });
          crNo = cr.cr_no;
        } catch (crErr) {
          pushToast('warn', `已发布，但统一变更单签发失败：${crErr instanceof Error ? crErr.message : '未知错误'}`);
        }
        setSimState((prev) => ({
          ...prev,
          active: false,
          composerOpen: false,
          apsOverrides: [],
          apsDraftEdited: null,
          result: null,
          publishedVersion: simState.affected.aps ? apsName : demandName,
          publishedCr: crNo,
        }));
        pushToast('ok', `已发布生效：${simState.affected.aps ? apsName : demandName}${crNo ? ` · 统一变更单 ${crNo}` : ''}`);
        refreshAll();
      } catch (err) {
        pushToast('err', err instanceof Error ? err.message : '发布失败');
      }
    },
    [simState.result, simState.affected, simState.apsDraftEdited, currentUser.display_name, pushToast, refreshAll],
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
        simState,
        openGlobalSim,
        exitGlobalSim,
        resetGlobalSim,
        runGlobalSimEvent,
        recomputeGlobalSim,
        applySimApsOverride,
        updateSimStrategies,
        setSimAffected,
        setApsDraftEdited,
        publishGlobalSim,
        sandbox,
        startSandbox,
        runSandboxOp,
        undoSandboxOp,
        commitSandbox,
        discardSandbox,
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
