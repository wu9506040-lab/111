import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import { apiDelete, apiGet, apiPost, apiPostForm, apiPut } from '../api/client';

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
  policy_ui?: {
    aps_edit_mode: 'strict_sandbox' | 'protected_with_override' | 'direct_edit';
    freeze_mode?: 'fixed_days' | 'order_status' | 'hybrid';
    allow_freeze_gap_insert?: boolean;
    sandbox_auto_navigate_aps: boolean;
    default_regenerate_mode: 'keep_locked' | 'clear_manual' | 'sync_demand_full';
    enable_ss_borrow_pool: boolean;
    enable_shelf_life_control: boolean;
    changeover_mode: 'allergen_cip' | 'color_scent_clean' | 'mold_tooling' | 'none';
    hold_stage_label: string;
    primary_unit: string;
    warehouse_mode: string;
    template_code: string;
    template_name: string;
  };
  llm_configured: boolean;
  llm_model: string;
}


export interface PlatformCapabilityCatalogItem {
  key: string;
  label: string;
  category: string;
  description: string;
}

export interface IndustryPackSummary {
  pack_id: string;
  name: string;
  short_name: string;
  description: string;
  badge?: string;
}

export interface PlatformCapabilitiesData {
  active_pack_id: string;
  active_pack: IndustryPackSummary;
  available_packs: IndustryPackSummary[];
  capabilities: Record<string, boolean>;
  capability_catalog: PlatformCapabilityCatalogItem[];
  uom: {
    base_uom: string;
    alt_uom?: string;
    rate_uom: string;
    currency_symbol: string;
    currency_unit?: string;
  };
  terminology: Record<string, string>;
  ai_starter_prompts?: Record<string, string[]> | string[];
  intel_queries?: string[];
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
  net_profit_wan?: number;
  kitting_rate_pct?: number;
  setup_and_cip_hours?: number;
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
    net_profit_delta_wan?: number;
    kitting_rate_delta?: number;
    kitting_delta_pct?: number;
    setup_hours_delta?: number;
    setup_and_cip_delta_h?: number;
    demand_total_qty_delta?: number;
    demand_total_pct?: number;
    scheduled_total_qty_delta?: number;
    shortage_jobs?: number;
  };
}

export interface BasketParams {
  factor_type?: string;
  pct?: number;
  cost_shock_pct?: number;
  categories?: string[];
  scope_type?: string;
  weeks_count?: number;
  start_offset?: number;
  line_code?: string;
  hours?: number;
  start_date?: string;
  material_id?: string;
  material_name?: string;
  delay_days?: number;
  location?: string;
  data_kind?: string;
  sku_ids?: string[];
  [key: string]: unknown;
}

export interface BasketParsed {
  factor_type: string;
  factor_label: string;
  summary?: string;
  params: BasketParams;
  interpretation_basis?: string;
  confidence?: number;
  warnings?: string[];
  actionable?: boolean;
  parse_mode?: string;
  needs_manual_confirm?: boolean;
  compound_clauses?: string[];
}

export interface BasketItem {
  id: string;
  source_type: 'manual' | 'intel' | 'weather' | string;
  source_label?: string;
  raw_input: string;
  source_ref?: Record<string, unknown>;
  enabled: boolean;
  parsed: BasketParsed;
  created_at?: string;
}

export interface BasketAttribution {
  item_id: string;
  source_type: string;
  source_label?: string;
  raw_input?: string;
  factor_type: string;
  factor_label: string;
  direct_demand_delta_qty?: number;
  effect_summary?: string;
  gross_margin_delta_pt?: number;
  [key: string]: unknown;
}

export interface BasketItemInput {
  raw_input?: string;
  source_type?: 'manual' | 'intel' | 'weather' | string;
  source_ref?: Record<string, unknown>;
  preset?: Record<string, unknown>;
  intel_id?: string;
  location?: string;
  start_date?: string;
  end_date?: string;
}

export interface BasketItemPatch {
  raw_input?: string;
  enabled?: boolean;
  params_patch?: Record<string, unknown>;
}

export interface SandboxOpRecord {
  id: string;
  op_type: string;
  label: string;
  at: string;
  origin?: string;
  source_item?: string;
}

export interface SandboxWoDiffItem {
  mo_id: string;
  sku_id: string;
  sku_name: string;
  line_code: string;
  plan_qty: number;
  start_date?: string;
  due_date?: string;
  status?: string;
  changes?: Record<string, { formal: unknown; sandbox: unknown }>;
  change_summary?: string;
  before_on_time?: boolean;
  after_on_time?: boolean;
}

export interface SandboxWoDiff {
  added: SandboxWoDiffItem[];
  removed: SandboxWoDiffItem[];
  modified: SandboxWoDiffItem[];
  added_count?: number;
  removed_count?: number;
  modified_count?: number;
  summary_text?: string;
}

export interface SandboxConflictAlert {
  level: 'error' | 'warn' | 'risk' | string;
  code?: string;
  target?: string;
  message: string;
  mo_id?: string;
  line_code?: string;
}

export interface SandboxCandidate {
  candidate_id: string;
  title: string;
  subtitle: string;
  strategy_tag: string;
  recommended?: boolean;
  ops_count: number;
  comparison: SandboxComparison;
  wo_diff: SandboxWoDiff;
  conflict_alerts: SandboxConflictAlert[];
}

export interface SandboxEventMeta {
  event_text?: string;
  event_type?: string;
  summary?: string;
  parsed_params?: Record<string, unknown>;
  basket_mode?: string;
  basket_dirty?: boolean;
  basket_evaluated?: boolean;
  evaluated_at?: string;
  evaluation_summary?: string;
  [key: string]: unknown;
}

export interface SandboxPayload {
  session_id: string;
  factory: string;
  actor: string;
  created_at: string;
  expires_at?: string;
  storage_mode?: string;
  ops_count: number;
  ops: SandboxOpRecord[];
  comparison: SandboxComparison;
  aps_overview: Record<string, unknown>;
  demand_board: Record<string, unknown>;
  event_meta?: SandboxEventMeta | null;
  candidates?: SandboxCandidate[];
  active_candidate_id?: string;
  wo_diff?: SandboxWoDiff;
  conflict_alerts?: SandboxConflictAlert[];
  basket?: BasketItem[];
  basket_dirty?: boolean;
  basket_evaluated?: boolean;
  attribution?: BasketAttribution[];
  main_drivers?: string[];
  evaluation_summary?: string;
  added_ids?: string[];
  lightweight?: boolean;
  last_op_summary?: {
    squeezed_orders?: Record<string, unknown>[];
    pushed_orders?: Record<string, unknown>[];
    conflict_warnings?: string[];
  };
}

export interface SandboxAlertResolution {
  alert_id: string;
  playbook_type: string;
  title: string;
  resolved_at: string;
  receipt_text: string;
  before?: Record<string, number | string | null>;
  after?: Record<string, number | string | null>;
}

export interface SandboxCommitReceipt {
  applied_ops_count: number;
  rollback_snapshot_id: string;
  change_request_id?: string;
  note?: string;
  committed_at: string;
  alert_resolution?: SandboxAlertResolution | null;
}

export interface SandboxState {
  active: boolean;
  sessionId: string;
  running: boolean;
  composerOpen: boolean;
  data: SandboxPayload | null;
  lastCommitReceipt: SandboxCommitReceipt | null;
}

const EMPTY_SANDBOX: SandboxState = {
  active: false,
  sessionId: '',
  running: false,
  composerOpen: false,
  data: null,
  lastCommitReceipt: null,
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
  platformCaps: PlatformCapabilitiesData | null;
  switchIndustryPack: (packId: string) => Promise<PlatformCapabilitiesData | null>;
  updatePlatformCaps: (patch: { capabilities?: Record<string, boolean>; uom?: Record<string, unknown>; custom_intel_keywords?: string[] }) => Promise<PlatformCapabilitiesData | null>;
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
  startSandbox: (openComposer?: boolean) => Promise<SandboxPayload | null>;
  startEventSandbox: (eventText: string, params?: Record<string, unknown>) => Promise<SandboxPayload | null>;
  selectSandboxCandidate: (candidateId: string) => Promise<SandboxPayload | null>;
  setSandboxComposerOpen: (open: boolean) => void;
  runSandboxOp: (opType: string, payload: Record<string, unknown>) => Promise<SandboxPayload | null>;
  undoSandboxOp: () => Promise<SandboxPayload | null>;
  commitSandbox: (note?: string) => Promise<boolean>;
  rollbackLastCommit: () => Promise<boolean>;
  dismissCommitReceipt: () => void;
  discardSandbox: () => Promise<void>;
  addBasketItem: (payload: BasketItemInput) => Promise<SandboxPayload | null>;
  importBasketItems: (items: BasketItemInput[], openWorkspace?: boolean) => Promise<SandboxPayload | null>;
  updateBasketItem: (itemId: string, patch: BasketItemPatch) => Promise<SandboxPayload | null>;
  removeBasketItem: (itemId: string) => Promise<SandboxPayload | null>;
  clearBasket: () => Promise<SandboxPayload | null>;
  evaluateBasket: () => Promise<SandboxPayload | null>;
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
  const sandboxSidRef = useRef<string>('');
  useEffect(() => {
    if (sandbox.sessionId) sandboxSidRef.current = sandbox.sessionId;
    else if (!sandbox.active) sandboxSidRef.current = '';
  }, [sandbox.sessionId, sandbox.active]);
  const [currentUser, setCurrentUser] = useState<LocalUser>({
    user_id: 'U-ADMIN',
    username: 'admin',
    display_name: '张厂长',
    role: '管理层',
    allowed_routes: ['/', '/ops', '/demand', '/sop', '/aps', '/execution', '/config', '/governance'],
  });

  const [platformCaps, setPlatformCaps] = useState<PlatformCapabilitiesData | null>(null);

  const loadPlatformCaps = useCallback(() => {
    apiGet<PlatformCapabilitiesData>('/platform/capabilities')
      .then((data) => setPlatformCaps(data))
      .catch(() => {});
  }, []);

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
    loadPlatformCaps();
  }, [loadMeta, loadPlatformCaps, refreshTick]);

  useEffect(() => {
    let alive = true;
    const ensureSignedSession = async () => {
      try {
        const me = await apiGet<LocalUser & { authenticated?: boolean }>('/auth/me');
        if (!alive) return;
        if (me && me.authenticated) {
          setCurrentUser(withGovernanceRoute(me));
          return;
        }
        const switched = await apiPost<LocalUser & { token: string }>('/auth/switch', { username: 'admin' });
        if (!alive) return;
        if (switched.token) window.localStorage.setItem('platform_auth_token', switched.token);
        setCurrentUser(withGovernanceRoute({
          user_id: switched.user_id,
          username: switched.username,
          display_name: switched.display_name,
          role: switched.role,
          allowed_routes: switched.allowed_routes,
        }));
      } catch {
        // 保持只读降级态
      }
    };
    void ensureSignedSession();
    apiGet<{ users: LocalUser[] }>('/auth/users')
      .then((res) => {
        if (!alive || !res.users?.length) return;
        const normalized = res.users.map(withGovernanceRoute);
        setUsers(normalized);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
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

  // ---------------- 统一事件驱动快照沙箱（单轨真引擎） ----------------
  const setSandboxComposerOpen = useCallback((open: boolean) => {
    setSandbox((prev) => ({ ...prev, composerOpen: open }));
  }, []);

  const dismissCommitReceipt = useCallback(() => {
    setSandbox((prev) => ({ ...prev, lastCommitReceipt: null }));
  }, []);

  const startSandbox = useCallback(async (openComposer = true): Promise<SandboxPayload | null> => {
    setSimState(EMPTY_SIM);
    setSandbox((prev) => ({ ...prev, active: true, running: true, composerOpen: openComposer }));
    try {
      const res = await apiPost<SandboxPayload>('/sandbox/start', {
        factory,
        actor: currentUser.display_name,
      });
      sandboxSidRef.current = res.session_id;
      setSandbox((prev) => ({
        active: true,
        sessionId: res.session_id,
        running: false,
        composerOpen: openComposer,
        data: res,
        lastCommitReceipt: prev.lastCommitReceipt,
      }));
      pushToast('info', '已开启多因子推演沙箱：可在事件篮子手动添加消息，或从天气/行业雷达一键带入，试算不影响正式计划');
      return res;
    } catch (err) {
      sandboxSidRef.current = '';
      setSandbox(EMPTY_SANDBOX);
      pushToast('err', err instanceof Error ? err.message : '开启模拟推演沙箱失败');
      return null;
    }
  }, [factory, currentUser.display_name, pushToast]);

  const startEventSandbox = useCallback(
    async (eventText: string, params?: Record<string, unknown>): Promise<SandboxPayload | null> => {
      const trimmed = (eventText || '').trim();
      if (!trimmed && !params) return null;
      setSimState(EMPTY_SIM);
      setSandbox((prev) => ({ ...prev, active: true, running: true }));
      try {
        const res = await apiPost<SandboxPayload>('/sandbox/event', {
          event_text: trimmed,
          ...(params ? { params } : {}),
          factory,
          actor: currentUser.display_name,
        });
        sandboxSidRef.current = res.session_id;
        setSandbox((prev) => ({
          active: true,
          sessionId: res.session_id,
          running: false,
          composerOpen: false,
          data: res,
          lastCommitReceipt: prev.lastCommitReceipt,
        }));
        const candCount = res.candidates?.length ?? 0;
        pushToast('ok', `确定性 APS 沙箱已针对突发事件演算完成 ${candCount} 套可执行工单候选方案，可并排对比并自由微调`);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '突发事件沙箱推演失败');
        return null;
      }
    },
    [factory, currentUser.display_name, pushToast],
  );

  const selectSandboxCandidate = useCallback(
    async (candidateId: string): Promise<SandboxPayload | null> => {
      if (!sandbox.sessionId) return null;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPost<SandboxPayload>(`/sandbox/${sandbox.sessionId}/select-candidate`, {
          candidate_id: candidateId,
          actor: currentUser.display_name,
        });
        setSandbox((prev) => ({ ...prev, active: true, sessionId: res.session_id, running: false, data: res }));
        const activeTitle = res.candidates?.find((c) => c.candidate_id === candidateId)?.title || candidateId;
        pushToast('ok', `已切换至「${activeTitle}」，甘特图与工单清单已同步刷新，可继续精细微调`);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '切换候选方案失败');
        return null;
      }
    },
    [sandbox.sessionId, currentUser.display_name, pushToast],
  );

  const runSandboxOp = useCallback(
    async (opType: string, payload: Record<string, unknown>): Promise<SandboxPayload | null> => {
      let sid = sandbox.sessionId;
      if (!sid) {
        const started = await startSandbox(false);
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
        setSandbox((prev) => ({ ...prev, active: true, sessionId: res.session_id, running: false, data: res }));
        const alerts = res.conflict_alerts ?? [];
        if (alerts.some((a) => a.level === 'error')) {
          pushToast('warn', `⚠ 排程引擎检测到真实冲突：${alerts[0].message}`);
        }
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
      setSandbox((prev) => ({ ...prev, active: true, sessionId: res.session_id, running: false, data: res }));
      pushToast('ok', '已撤销沙箱内上一步操作并重新求解');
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
        const res = await apiPost<{
          applied_ops_count: number;
          rollback_snapshot_id: string;
          change_request_id?: string;
          alert_resolution?: SandboxAlertResolution | null;
        }>(`/sandbox/${sandbox.sessionId}/commit`, {
          actor: currentUser.display_name,
          note: note || '',
        });
        const receipt: SandboxCommitReceipt = {
          applied_ops_count: res.applied_ops_count,
          rollback_snapshot_id: res.rollback_snapshot_id,
          change_request_id: res.change_request_id,
          note: note || '',
          committed_at: new Date().toLocaleTimeString('zh-CN', { hour12: false }),
          alert_resolution: res.alert_resolution ?? null,
        };
        setSandbox({ ...EMPTY_SANDBOX, lastCommitReceipt: receipt });
        sandboxSidRef.current = '';
        setSimState(EMPTY_SIM);
        refreshAll();
        if (res.alert_resolution?.receipt_text) {
          pushToast(
            'ok',
            `控制塔红灯已熄灭 · 量化回执：${res.alert_resolution.receipt_text}${res.change_request_id ? `（变更单 ${res.change_request_id}）` : ''}`,
          );
        } else {
          pushToast(
            'ok',
            `已转正下发车间：${res.applied_ops_count} 项调整生效${res.change_request_id ? ` · 变更单 ${res.change_request_id}` : ''}（支持一键回滚）`,
          );
        }
        return true;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '覆盖正式版失败');
        return false;
      }
    },
    [sandbox.sessionId, currentUser.display_name, refreshAll, pushToast],
  );

  const rollbackLastCommit = useCallback(async (): Promise<boolean> => {
    const snapId = sandbox.lastCommitReceipt?.rollback_snapshot_id;
    if (!snapId) return false;
    try {
      await apiPost(`/ops/snapshots/${snapId}/rollback`, { actor: currentUser.display_name });
      setSandbox((prev) => ({ ...prev, lastCommitReceipt: null }));
      refreshAll();
      pushToast('ok', `已一键回滚至发布前快照 ${snapId}，正式工单与排程已完整还原`);
      return true;
    } catch (err) {
      pushToast('err', err instanceof Error ? err.message : '版本快照回滚失败');
      return false;
    }
  }, [sandbox.lastCommitReceipt, currentUser.display_name, refreshAll, pushToast]);

  const discardSandbox = useCallback(async () => {
    const sid = sandboxSidRef.current || sandbox.sessionId;
    sandboxSidRef.current = '';
    setSandbox((prev) => ({ ...EMPTY_SANDBOX, lastCommitReceipt: prev.lastCommitReceipt }));
    setSimState(EMPTY_SIM);
    if (sid) {
      try {
        await apiDelete(`/sandbox/${sid}`);
      } catch {
        // ignore cleanup error
      }
    }
    refreshAll();
    pushToast('info', '已放弃本次多因子推演，正式预测与排产计划保持原样');
  }, [sandbox.sessionId, refreshAll, pushToast]);

  // ---------------- v12 多因子事件篮子 ----------------
  const mergeLightSandbox = useCallback((light: SandboxPayload, prevData: SandboxPayload | null): SandboxPayload => {
    if (!prevData) return light;
    return {
      ...prevData,
      ...light,
      comparison: prevData.comparison,
      aps_overview: prevData.aps_overview,
      demand_board: prevData.demand_board,
      wo_diff: prevData.wo_diff,
      conflict_alerts: prevData.conflict_alerts,
      candidates: prevData.candidates,
      active_candidate_id: prevData.active_candidate_id,
      storage_mode: prevData.storage_mode,
      lightweight: false,
    };
  }, []);

  const ensureBasketSession = useCallback(async (): Promise<string | null> => {
    if (sandboxSidRef.current) return sandboxSidRef.current;
    setSimState(EMPTY_SIM);
    setSandbox((prev) => ({ ...prev, active: true, running: true, composerOpen: true }));
    try {
      const res = await apiPost<SandboxPayload>('/sandbox/start', {
        factory,
        actor: currentUser.display_name,
      });
      sandboxSidRef.current = res.session_id;
      setSandbox((prev) => ({
        active: true,
        sessionId: res.session_id,
        running: false,
        composerOpen: true,
        data: res,
        lastCommitReceipt: prev.lastCommitReceipt,
      }));
      return res.session_id;
    } catch (err) {
      setSandbox((prev) => ({ ...prev, active: false, running: false, data: null, sessionId: '' }));
      pushToast('err', err instanceof Error ? err.message : '开启推演沙箱失败');
      return null;
    }
  }, [factory, currentUser.display_name, pushToast]);

  const applyBasketLightResponse = useCallback(
    (res: SandboxPayload, fallbackSid: string) => {
      setSandbox((prev) => ({
        ...prev,
        active: true,
        sessionId: res.session_id || fallbackSid,
        running: false,
        composerOpen: true,
        data: mergeLightSandbox(res, prev.data),
      }));
    },
    [mergeLightSandbox],
  );

  const addBasketItem = useCallback(
    async (payload: BasketItemInput): Promise<SandboxPayload | null> => {
      const sid = await ensureBasketSession();
      if (!sid) return null;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPost<SandboxPayload>(`/sandbox/${sid}/basket/items`, {
          ...payload,
          source_type: payload.source_type || 'manual',
          actor: currentUser.display_name,
        });
        applyBasketLightResponse(res, sid);
        const items = res.basket || [];
        const item = items.length ? items[items.length - 1] : null;
        pushToast('ok', `已加入事件篮子${item?.parsed?.factor_label ? `：识别为「${item.parsed.factor_label}」` : ''}`);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '加入事件篮子失败');
        return null;
      }
    },
    [ensureBasketSession, applyBasketLightResponse, currentUser.display_name, pushToast],
  );

  const importBasketItems = useCallback(
    async (items: BasketItemInput[], openWorkspace = true): Promise<SandboxPayload | null> => {
      if (!items.length) {
        pushToast('warn', '请先勾选要带入的信号');
        return null;
      }
      const sid = await ensureBasketSession();
      if (!sid) return null;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPost<SandboxPayload>(`/sandbox/${sid}/basket/import`, {
          items,
          actor: currentUser.display_name,
        });
        applyBasketLightResponse(res, sid);
        if (!openWorkspace) setSandbox((prev) => ({ ...prev, composerOpen: false }));
        const addedCount = res.added_ids?.length ?? items.length;
        pushToast('ok', `已带入 ${addedCount} 条信号到事件篮子，请核对原文与解析标签后点击「开始综合推演」`);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '带入事件篮子失败');
        return null;
      }
    },
    [ensureBasketSession, applyBasketLightResponse, currentUser.display_name, pushToast],
  );

  const updateBasketItem = useCallback(
    async (itemId: string, patch: BasketItemPatch): Promise<SandboxPayload | null> => {
      const sid = sandboxSidRef.current || sandbox.sessionId;
      if (!sid) return null;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiPut<SandboxPayload>(`/sandbox/${sid}/basket/items/${itemId}`, {
          ...patch,
          actor: currentUser.display_name,
        });
        applyBasketLightResponse(res, sid);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '更新事件篮子失败');
        return null;
      }
    },
    [sandbox.sessionId, applyBasketLightResponse, currentUser.display_name, pushToast],
  );

  const removeBasketItem = useCallback(
    async (itemId: string): Promise<SandboxPayload | null> => {
      const sid = sandboxSidRef.current || sandbox.sessionId;
      if (!sid) return null;
      setSandbox((prev) => ({ ...prev, running: true }));
      try {
        const res = await apiDelete<SandboxPayload>(`/sandbox/${sid}/basket/items/${itemId}`);
        applyBasketLightResponse(res, sid);
        pushToast('info', `已从事件篮子移除 ${itemId}`);
        return res;
      } catch (err) {
        setSandbox((prev) => ({ ...prev, running: false }));
        pushToast('err', err instanceof Error ? err.message : '移除事件失败');
        return null;
      }
    },
    [sandbox.sessionId, applyBasketLightResponse, currentUser.display_name, pushToast],
  );

  const clearBasket = useCallback(async (): Promise<SandboxPayload | null> => {
    const sid = sandboxSidRef.current || sandbox.sessionId;
    if (!sid) return null;
    setSandbox((prev) => ({ ...prev, running: true }));
    try {
      const res = await apiDelete<SandboxPayload>(`/sandbox/${sid}/basket`);
      applyBasketLightResponse(res, sid);
      pushToast('info', '事件篮子已清空，正式计划未受影响');
      return res;
    } catch (err) {
      setSandbox((prev) => ({ ...prev, running: false }));
      pushToast('err', err instanceof Error ? err.message : '清空事件篮子失败');
      return null;
    }
  }, [sandbox.sessionId, applyBasketLightResponse, currentUser.display_name, pushToast]);

  const evaluateBasket = useCallback(async (): Promise<SandboxPayload | null> => {
    const sid = sandboxSidRef.current || sandbox.sessionId;
    if (!sid) {
      pushToast('warn', '请先添加至少一条事件后再开始综合推演');
      return null;
    }
    setSandbox((prev) => ({ ...prev, running: true }));
    try {
      const res = await apiPost<SandboxPayload>(`/sandbox/${sid}/basket/evaluate`, {
        actor: currentUser.display_name,
      });
      setSandbox((prev) => ({
        ...prev,
        active: true,
        sessionId: res.session_id || sid,
        running: false,
        composerOpen: true,
        data: res,
      }));
      pushToast('ok', `综合推演完成：${res.evaluation_summary || `已叠加 ${res.attribution?.length || 0} 条因子`}（试算结果，尚未影响正式计划）`);
      return res;
    } catch (err) {
      setSandbox((prev) => ({ ...prev, running: false }));
      pushToast('err', err instanceof Error ? err.message : '综合推演失败，请检查事件篮子中的因子');
      return null;
    }
  }, [sandbox.sessionId, currentUser.display_name, pushToast]);

  // ---------------- 全局模拟经营入口（已收敛至统一事件驱动沙箱，消除双轨冲突） ----------------
  const openGlobalSim = useCallback(() => {
    if (sandbox.active) {
      setSandbox((prev) => ({ ...prev, composerOpen: true }));
    } else {
      void startSandbox(true);
    }
  }, [sandbox.active, startSandbox]);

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

  const switchIndustryPack = useCallback(
    async (packId: string): Promise<PlatformCapabilitiesData | null> => {
      try {
        const res = await apiPut<PlatformCapabilitiesData>('/platform/industry-pack', {
          pack_id: packId,
          actor: currentUser.display_name || '企业管理员',
        });
        setPlatformCaps(res);
        setRefreshTick((t) => t + 1);
        pushToast('ok', `已切换行业包：${res.active_pack?.name || packId}（基础单位：${res.uom?.base_uom || '箱'}）`);
        return res;
      } catch (e) {
        pushToast('err', e instanceof Error ? e.message : '行业包切换失败');
        return null;
      }
    },
    [currentUser.display_name, pushToast],
  );

  const updatePlatformCaps = useCallback(
    async (patch: {
      capabilities?: Record<string, boolean>;
      uom?: Record<string, unknown>;
      custom_intel_keywords?: string[];
    }): Promise<PlatformCapabilitiesData | null> => {
      try {
        const res = await apiPut<PlatformCapabilitiesData>('/platform/capabilities', {
          ...patch,
          actor: currentUser.display_name || '企业管理员',
        });
        setPlatformCaps(res);
        setRefreshTick((t) => t + 1);
        pushToast('ok', '可插拔能力配置已保存并即时生效');
        return res;
      } catch (e) {
        pushToast('err', e instanceof Error ? e.message : '能力配置保存失败');
        return null;
      }
    },
    [currentUser.display_name, pushToast],
  );

  const contextValue = useMemo<AppContextValue>(
    () => ({
      meta,
      platformCaps,
      switchIndustryPack,
      updatePlatformCaps,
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
      startEventSandbox,
      selectSandboxCandidate,
      setSandboxComposerOpen,
      runSandboxOp,
      undoSandboxOp,
      commitSandbox,
      rollbackLastCommit,
      dismissCommitReceipt,
      discardSandbox,
      addBasketItem,
      importBasketItems,
      updateBasketItem,
      removeBasketItem,
      clearBasket,
      evaluateBasket,
    }),
    [
      meta,
      platformCaps,
      switchIndustryPack,
      updatePlatformCaps,
      factory,
      mode,
      version,
      selectedSku,
      aiOpen,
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
      startEventSandbox,
      selectSandboxCandidate,
      setSandboxComposerOpen,
      runSandboxOp,
      undoSandboxOp,
      commitSandbox,
      rollbackLastCommit,
      dismissCommitReceipt,
      discardSandbox,
      addBasketItem,
      importBasketItems,
      updateBasketItem,
      removeBasketItem,
      clearBasket,
      evaluateBasket,
    ],
  );

  return <AppContext.Provider value={contextValue}>{children}</AppContext.Provider>;
}

/** 返回当前系统计划基准日（优先来自 meta.enterprise.as_of_date，绝不硬编码历史日期）。 */
export function useAsOfDate(): string {
  const { meta } = useAppContext();
  return meta?.enterprise?.as_of_date || new Date().toISOString().slice(0, 10);
}

/** 根据工厂代码动态返回主数据中的工厂中文名称（绝不硬编码二元三目）。 */
export function useFactoryLabel(): (code: string | null | undefined) => string {
  const { meta } = useAppContext();
  return useMemo(() => {
    const map = new Map<string, string>();
    (meta?.factories || []).forEach((f) => {
      map.set(f.factory_code, f.factory_name);
    });
    return (code: string | null | undefined) => {
      if (!code || code === 'all') return '全部工厂';
      return map.get(code) || code;
    };
  }, [meta?.factories]);
}


/** 动态返回当前行业包计量单位与币种（绝不硬编码“箱”）。 */
export function useUnitConfig() {
  const { platformCaps, meta } = useAppContext();
  return useMemo(
    () => ({
      baseUom: platformCaps?.uom?.base_uom || meta?.policy_ui?.primary_unit || '箱',
      rateUom: platformCaps?.uom?.rate_uom || `${platformCaps?.uom?.base_uom || '箱'}/h`,
      currencySymbol: platformCaps?.uom?.currency_symbol || '¥',
      currencyUnit: platformCaps?.uom?.currency_unit || '万元',
    }),
    [platformCaps?.uom, meta?.policy_ui?.primary_unit],
  );
}

/** 动态返回当前行业包术语映射（如“效期/批次”“换线/CIP”等）。 */
export function useTerminology() {
  const { platformCaps } = useAppContext();
  const terms = platformCaps?.terminology || {};
  return useCallback((key: string, fallback: string) => terms[key] || fallback, [terms]);
}

/** 动态查询当前启用的可插拔能力开关。 */
export function useCapabilities() {
  const { platformCaps } = useAppContext();
  const caps = platformCaps?.capabilities || {};
  const isEnabled = useCallback((capKey: string, fallback = true) => {
    if (capKey in caps) return Boolean(caps[capKey]);
    return fallback;
  }, [caps]);
  return { caps, isEnabled, activePackId: platformCaps?.active_pack_id || 'fmcg_food', platformCaps };
}

export function useAppContext(): AppContextValue {
  const ctx = useContext(AppContext);
  if (!ctx) throw new Error('useAppContext 必须在 AppProvider 内使用');
  return ctx;
}
