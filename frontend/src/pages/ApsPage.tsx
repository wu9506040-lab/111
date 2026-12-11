import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiGet, apiPost, apiPut, exportDownloadUrl, fmtNum } from '../api/client';
import { LockIcon } from '../components/Icons';
import { InfoTip } from '../components/InfoTip';
import { ModalShell, OrderFeasibilityModal } from '../components/Phase9Panels';
import { SlideDrawer } from '../components/SlideDrawer';
import { WhiteBoxDrawer, WhiteBoxTarget, WhyButton } from '../components/WhiteBoxDrawer';
import { useAppContext } from '../store/AppContext';

interface LineSummary {
  line_code: string;
  line_name: string;
  category: string;
  scheduled_hours: number;
  available_hours: number;
  buffer_hours?: number;
  overtime_allowed?: boolean;
  load_pct: number;
  setup_hours?: number;
  cip_hours?: number;
  overtime_hours?: number;
  job_count: number;
  overflow_count: number;
  shortage_count: number;
}

interface PlanSummary {
  plan_id: string;
  strategy: string;
  description?: string;
  recommended?: boolean;
  total_jobs: number;
  on_time_jobs: number;
  late_jobs: number;
  overflow_jobs: number;
  shortage_jobs: number;
  otd_pct: number;
  setup_hours: number;
  cip_hours?: number;
  scheduled_hours: number;
  available_hours: number;
  load_pct: number;
  overtime_hours: number;
  overtime_cost: number;
  line_summary: LineSummary[];
}

interface DowntimeBlock {
  line_code: string;
  down_type: string;
  reason: string;
  impact_h: number;
  start_slot: number;
  end_slot: number;
}

interface GanttJob {
  mo_id: string;
  sku_id: string;
  sku_name: string;
  category: string;
  line_code: string;
  line_name: string;
  plan_qty: number;
  plan_hours: number;
  setup_hours: number;
  setup_type?: string;
  is_allergen?: boolean;
  multi_stage_note?: string;
  profile_boosted?: boolean;
  rerouted_from?: string;
  atp_unlocked?: boolean;
  material_eta_date?: string;
  start_day: number | null;
  start_hour: number;
  end_day: number | null;
  end_hour: number;
  setup_start_slot: number | null;
  setup_end_slot: number | null;
  start_slot: number | null;
  end_slot: number | null;
  start_date: string;
  end_date: string;
  due_date: string;
  due_day: number;
  priority: string;
  is_frozen: boolean;
  kitting_status: string;
  shortage_detail: string;
  used_overtime: boolean;
  on_time: boolean;
  status: string;
}

interface ApsOverview {
  plan_week: string;
  start_date?: string;
  horizon_days?: number;
  is_persisted_active?: boolean;
  active_source_draft_id?: string;
  day_labels: { label: string; date: string; is_weekend: boolean }[];
  selected_plan_id: string;
  linked_sop_scene?: string;
  active_plan: PlanSummary & { items: GanttJob[]; downtime_blocks?: DowntimeBlock[] };
  conflicts: { mo_id: string; sku_name: string; line_code: string; type: string; priority: string; detail: string }[];
  available_skus?: { sku_id: string; sku_name: string; main_line: string; category: string; unit: string }[];
  factories?: { factory_code: string; factory_name: string }[];
  categories?: string[];
}

interface DiagnosticSuggestion {
  id: string;
  severity: 'high' | 'warn' | 'info';
  title: string;
  action_label: string;
  intent_text: string;
  link_to?: string;
  link_label?: string;
}

interface DecisionOption {
  option_id: string;
  label: string;
  tagline: string;
  is_active: boolean;
  metrics: {
    otd_pct: number;
    otd_delta: number;
    setup_hours: number;
    overtime_cost: number;
    load_pct: number;
    shortage_jobs: number;
  };
}

interface FactoryRuleRow {
  rule_id: string;
  plain_title: string;
  plain_effect: string;
  execution_mode: 'auto_enforced' | 'advisory_only';
  execution_label: string;
  source_label: string;
  status: string;
  hit_count: number;
  is_locked: boolean;
  can_toggle: boolean;
}

interface ApsDiagnostics {
  suggestions: DiagnosticSuggestion[];
  decision_options: DecisionOption[];
  factory_rules: FactoryRuleRow[];
  active_rule_count: number;
  latest_undo_snapshot: {
    snapshot_id: string;
    domain: string;
    action_label: string;
    created_at: string;
  } | null;
  line_name_map: Record<string, string>;
}

interface ApsDraftRun {
  draft_id: string;
  version_no: number;
  playbook_name: string;
  user_intent: string;
  status: string;
  shadow_diff: {
    otd_pct_before: number;
    otd_pct_after: number;
    otd_delta: number;
    setup_hours_before: number;
    setup_hours_after: number;
    setup_delta: number;
    cip_hours_after: number;
    overtime_cost_before: number;
    overtime_cost_after: number;
    overtime_cost_delta: number;
    overflow_after: number;
    load_pct_after: number;
    rerouted_jobs?: number;
    atp_unlocked_jobs?: number;
    changed_job_count: number;
    compilation?: {
      executable_effects: string[];
      advisory_notes: string[];
      intent_fully_compiled: boolean;
    };
    sequence_changes: {
      mo_id: string;
      sku_id: string;
      sku_name: string;
      line_code: string;
      before_window: string;
      after_window: string;
      change_reason: string;
    }[];
  };
  result_plan: PlanSummary & { items: GanttJob[]; downtime_blocks?: DowntimeBlock[] };
}

interface UrgentSimResult {
  sku_id: string;
  sku_name: string;
  line_code: string;
  line_name: string;
  need_hours: number;
  free_hours: number;
  gap_hours: number;
  kitting_status?: string;
  shortage_detail?: string;
  affected_mos: string[];
  options: {
    option_id: string;
    name: string;
    recommendation: string;
    description: string;
    due_impact: string;
    cost_impact: number;
    conclusion: string;
  }[];
}

interface RecentManualMove {
  snapshotId: string;
  summary: string;
  learnLabel?: string;
  learnPayload?: Record<string, unknown>;
}

const HORIZON_OPTIONS: { days: number; label: string }[] = [
  { days: 3, label: '3 天细排' },
  { days: 7, label: '7 天本周' },
  { days: 14, label: '14 天双周' },
  { days: 30, label: '30 天月度' },
  { days: 60, label: '60 天双月' },
  { days: 90, label: '90 天季度' },
];

function shiftIsoDate(iso: string, deltaDays: number): string {
  const parts = iso.split('-').map(Number);
  if (parts.length !== 3 || parts.some((n) => Number.isNaN(n))) return iso;
  const d = new Date(Date.UTC(parts[0], parts[1] - 1, parts[2] + deltaDays));
  return d.toISOString().slice(0, 10);
}

function colorForJobStatus(j: GanttJob): string {
  if (j.is_frozen) return '#64748b';
  if (!j.on_time) return '#dc2626';
  if (j.rerouted_from) return '#0d9488';
  return '#2563eb';
}

function loadBarColor(pct: number): string {
  if (pct > 95) return '#dc2626';
  if (pct >= 82) return '#d97706';
  return '#10b981';
}

export default function ApsPage() {
  const navigate = useNavigate();
  const { factory, refreshTick, refreshAll, pushToast, askAiWith, currentUser, canAct, roleDenyReason } = useAppContext();
  const canApproveAps = canAct(['管理层', '计划主管', '排程主管']);
  const apsDenyTip = roleDenyReason(['管理层', '计划主管', '排程主管']);

  const [data, setData] = useState<ApsOverview | null>(null);
  const [diag, setDiag] = useState<ApsDiagnostics | null>(null);
  const [horizonDays, setHorizonDays] = useState<number>(7);
  const [customStartDate, setCustomStartDate] = useState<string>('');
  const [viewMode, setViewMode] = useState<'gantt' | 'orders' | 'table'>('gantt');
  const [sandboxOpen, setSandboxOpen] = useState(false);
  const [moreMenuOpen, setMoreMenuOpen] = useState(false);
  const [rowEdits, setRowEdits] = useState<Record<string, { line: string; due: string; prio: string }>>({});
  const [savingRowId, setSavingRowId] = useState<string | null>(null);
  const [dragJob, setDragJob] = useState<GanttJob | null>(null);
  const [dragOverLine, setDragOverLine] = useState<string | null>(null);

  // Scale filters (hundreds of SKUs/orders) & batch edit
  const [searchQuery, setSearchQuery] = useState('');
  const [filterLine, setFilterLine] = useState('all');
  const [filterStatus, setFilterStatus] = useState<'all' | 'late' | 'shortage' | 'scheduled'>('all');
  const [selectedMoIds, setSelectedMoIds] = useState<string[]>([]);
  const [batchLine, setBatchLine] = useState('');
  const [batchDue, setBatchDue] = useState('');
  const [batchPrio, setBatchPrio] = useState('');
  const [batchBusy, setBatchBusy] = useState(false);

  // Add Work Order / New SKU modal
  const [addWoOpen, setAddWoOpen] = useState(false);
  const [addWoMode, setAddWoMode] = useState<'existing' | 'new_sku'>('existing');
  const [newWoSkuId, setNewWoSkuId] = useState('');
  const [newWoSkuName, setNewWoSkuName] = useState('');
  const [newWoCopyFrom, setNewWoCopyFrom] = useState('');
  const [newWoCategory, setNewWoCategory] = useState('');
  const [newWoLine, setNewWoLine] = useState('');
  const [newWoQty, setNewWoQty] = useState(500);
  const [newWoDue, setNewWoDue] = useState('');
  const [newWoPrio, setNewWoPrio] = useState('高');
  const [creatingWo, setCreatingWo] = useState(false);

  // Add Production Line modal
  const [addLineOpen, setAddLineOpen] = useState(false);
  const [newLineName, setNewLineName] = useState('');
  const [newLineFactory, setNewLineFactory] = useState('');
  const [newLineCategory, setNewLineCategory] = useState('');
  const [newLineHours, setNewLineHours] = useState(8);
  const [newLineWorkdays, setNewLineWorkdays] = useState(6);
  const [newLineRate, setNewLineRate] = useState(95);
  const [creatingLine, setCreatingLine] = useState(false);

  // Clean popovers / drawers
  const [rulesDrawerOpen, setRulesDrawerOpen] = useState(false);
  const [showUrgentSim, setShowUrgentSim] = useState(false);
  const [feasibilityOpen, setFeasibilityOpen] = useState(false);
  const [explainTarget, setExplainTarget] = useState<WhiteBoxTarget | null>(null);
  const [selectedJob, setSelectedJob] = useState<GanttJob | null>(null);

  // Work order adjustment drawer state
  const [moveLine, setMoveLine] = useState('');
  const [moveDue, setMoveDue] = useState('');
  const [movePrio, setMovePrio] = useState('高');
  const [rememberOnMove, setRememberOnMove] = useState(false);

  // One-line natural language scheduling adjustment & draft comparison
  const [intentText, setIntentText] = useState('');
  const [orchestrating, setOrchestrating] = useState(false);
  const [activeDraft, setActiveDraft] = useState<ApsDraftRun | null>(null);
  const [reviewing, setReviewing] = useState(false);

  // Mainline 3-option switching & Undo
  const [applyingOptId, setApplyingOptId] = useState<string | null>(null);
  const [undoing, setUndoing] = useState(false);
  const [recentMove, setRecentMove] = useState<RecentManualMove | null>(null);
  const [learningBusy, setLearningBusy] = useState(false);

  // Quick add rule inside Factory Rules drawer
  const [newRuleText, setNewRuleText] = useState('');

  // Urgent order simulator
  const [simSku, setSimSku] = useState('');
  const [simQty, setSimQty] = useState(800);
  const [simDue, setSimDue] = useState('');
  const [simResult, setSimResult] = useState<UrgentSimResult | null>(null);

  useEffect(() => {
    let alive = true;
    Promise.all([
      apiGet<ApsOverview>('/aps/overview', {
        factory,
        horizon_days: horizonDays,
        start_date: customStartDate || undefined,
      }),
      apiGet<ApsDiagnostics>('/aps/diagnostics', { factory }),
    ])
      .then(([ov, dg]) => {
        if (!alive) return;
        setData(ov);
        setDiag(dg);
        const firstSku = ov.available_skus?.[0]?.sku_id || '';
        const defaultDue = ov.day_labels?.[Math.min(4, Math.max(0, ov.day_labels.length - 1))]?.date || ov.start_date || '';
        setSimSku((prev) => prev || firstSku);
        setSimDue((prev) => prev || defaultDue);
        setMoveDue((prev) => prev || defaultDue);
        setNewWoSkuId((prev) => prev || firstSku);
        setNewWoDue((prev) => prev || defaultDue);
        setNewLineFactory((prev) => prev || ov.factories?.[0]?.factory_code || 'F1');
        setNewLineCategory((prev) => prev || ov.categories?.[0] || '通用');
      })
      .catch((e) => {
        if (alive) pushToast('err', (e as Error).message);
      });
    return () => {
      alive = false;
    };
  }, [factory, horizonDays, customStartDate, refreshTick]);

  const lineNameOf = (code: string): string => {
    const map = diag?.line_name_map || {};
    return map[code?.toUpperCase()] || code;
  };

  const handleRunIntent = async (overrideIntent?: string) => {
    const txt = (overrideIntent ?? intentText).trim();
    if (!txt) {
      pushToast('warn', '请先输入您的排产要求，例如「礼盒线不加班」或「同款连续排减少换线」');
      return;
    }
    setOrchestrating(true);
    try {
      const draft = await apiPost<ApsDraftRun>('/aps/orchestration/run', {
        playbook_id: null,
        user_intent: txt,
        factory,
        horizon_days: horizonDays,
        start_date: customStartDate || undefined,
        actor: currentUser.display_name,
      });
      setActiveDraft(draft);
      if (overrideIntent) setIntentText(overrideIntent);
      pushToast('ok', `已生成新排程对比方案（按期率 ${draft.result_plan.otd_pct}%），满意可点「采纳生效」`);
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setOrchestrating(false);
    }
  };

  const handleApproveDraft = async (rememberRule: boolean) => {
    if (!activeDraft) return;
    setReviewing(true);
    try {
      const res = await apiPost<{
        created_rule: { rule_id: string } | null;
        snapshot_id?: string;
      }>(`/aps/orchestration/drafts/${activeDraft.draft_id}/review`, {
        decision: 'approve',
        feedback_text: rememberRule ? activeDraft.user_intent : '',
        save_as_kb_rule: rememberRule && Boolean(activeDraft.user_intent.trim()),
        reorchestrate: false,
      });
      setActiveDraft(null);
      setIntentText('');
      pushToast(
        'ok',
        rememberRule && res.created_rule
          ? '新排程已生效，并已记住这条本厂排产规矩（支持随时撤销）'
          : '新排程已生效（支持随时撤销）'
      );
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setReviewing(false);
    }
  };

  const handleDiscardDraft = () => {
    setActiveDraft(null);
  };

  const handleApplyOption = async (opt: DecisionOption) => {
    setApplyingOptId(opt.option_id);
    try {
      await apiPost('/cockpit/decision-options/apply', {
        option_id: opt.option_id,
        factory,
        actor: currentUser.display_name,
      });
      setActiveDraft(null);
      pushToast('ok', `已切换为「${opt.label}」方案并更新车间排程（可随时一键撤销）`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setApplyingOptId(null);
    }
  };

  const handleUndoSnapshot = async (snapshotId?: string) => {
    const sid = snapshotId || recentMove?.snapshotId || diag?.latest_undo_snapshot?.snapshot_id;
    if (!sid) return;
    setUndoing(true);
    try {
      await apiPost(`/ops/snapshots/${sid}/rollback`, { actor: currentUser.display_name });
      setRecentMove(null);
      setActiveDraft(null);
      pushToast('ok', '已一键撤销，排程恢复至调整前状态');
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setUndoing(false);
    }
  };

  const handleLearnRule = async (payload: Record<string, unknown>, successMsg?: string) => {
    setLearningBusy(true);
    try {
      const res = await apiPost<{ plain_title: string; execution_label: string }>('/aps/rules/learn', {
        ...payload,
        actor: currentUser.display_name,
      });
      setRecentMove(null);
      pushToast('ok', successMsg || `已记住规矩「${res.plain_title}」（${res.execution_label}）`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setLearningBusy(false);
    }
  };

  const handleToggleRule = async (rule: FactoryRuleRow) => {
    if (!rule.can_toggle) {
      pushToast('warn', '该条属于车间安全底线规矩，不可停用');
      return;
    }
    try {
      const nextEnabled = rule.status !== '生效';
      await apiPut(`/aps/rules/${rule.rule_id}`, {
        enabled: nextEnabled,
        actor: currentUser.display_name,
      });
      pushToast('ok', `已${nextEnabled ? '启用' : '停用'}规矩「${rule.plain_title}」`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const handleAddNoteRule = async () => {
    const txt = newRuleText.trim();
    if (!txt) return;
    setLearningBusy(true);
    try {
      // 先判断能否通过自然语言编排识别，若可直接执行则落入对应规矩，否则诚实记为人工核对提醒
      const draft = await apiPost<ApsDraftRun>('/aps/orchestration/run', {
        playbook_id: null,
        user_intent: txt,
        factory,
        horizon_days: horizonDays,
        start_date: customStartDate || undefined,
        actor: currentUser.display_name,
      });
      const compiled = (draft.shadow_diff.compilation?.executable_effects?.length || 0) > 0;
      if (compiled) {
        await apiPost(`/aps/orchestration/drafts/${draft.draft_id}/review`, {
          decision: 'approve',
          feedback_text: txt,
          save_as_kb_rule: true,
          reorchestrate: false,
        });
        pushToast('ok', '已识别为可执行排产规矩并同步生效');
      } else {
        await apiPost('/aps/rules/learn', {
          rule_type: 'note_only',
          note_text: txt,
          actor: currentUser.display_name,
        });
        pushToast('info', '已记为「人工核对提醒」（超出当前自动约束范围，审核排程时会主动提示）');
      }
      setNewRuleText('');
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setLearningBusy(false);
    }
  };

  const buildLearnPromptFromMove = (res: {
    snapshot_id: string;
    sku_id: string;
    sku_name: string;
    from_line_code: string;
    from_line_name: string;
    to_line_code: string;
    to_line_name: string;
    to_due_date: string;
    to_priority: string;
    line_changed: boolean;
    priority_changed: boolean;
  }): RecentManualMove => {
    if (res.line_changed) {
      return {
        snapshotId: res.snapshot_id,
        summary: `已将「${res.sku_name}」调至 ${res.to_line_name} 并重排`,
        learnLabel: `以后允许 ${res.from_line_name} 满载时自动分流至 ${res.to_line_name}？`,
        learnPayload: {
          rule_type: 'reroute_allow',
          from_line_code: res.from_line_code,
          to_line_code: res.to_line_code,
        },
      };
    }
    if (res.priority_changed && (res.to_priority === '急' || res.to_priority === '高')) {
      return {
        snapshotId: res.snapshot_id,
        summary: `已将「${res.sku_name}」调高为「${res.to_priority}」优先并重排`,
        learnLabel: `以后「${res.sku_name}」自动优先排产保供？`,
        learnPayload: {
          rule_type: 'boost_sku',
          sku_id: res.sku_id,
          sku_name: res.sku_name,
        },
      };
    }
    return {
      snapshotId: res.snapshot_id,
      summary: `已调整「${res.sku_name}」至 ${res.to_line_name}（目标交期 ${res.to_due_date.slice(5)}）并重排`,
    };
  };

  const handleMoveJob = async () => {
    if (!selectedJob) return;
    try {
      const res = await apiPost<{
        snapshot_id: string;
        sku_id: string;
        sku_name: string;
        from_line_code: string;
        from_line_name: string;
        to_line_code: string;
        to_line_name: string;
        to_due_date: string;
        to_priority: string;
        line_changed: boolean;
        priority_changed: boolean;
      }>(`/aps/work-orders/${selectedJob.mo_id}/move`, {
        new_line_code: moveLine || selectedJob.line_code,
        new_due_date: moveDue,
        new_priority: movePrio,
        actor: currentUser.display_name,
      });

      const prompt = buildLearnPromptFromMove(res);
      if (rememberOnMove && prompt.learnPayload) {
        await apiPost('/aps/rules/learn', { ...prompt.learnPayload, actor: currentUser.display_name });
        pushToast('ok', `${prompt.summary}，并已记住为本厂排产规矩`);
        setRecentMove({ snapshotId: res.snapshot_id, summary: `${prompt.summary}（已记住规矩）` });
      } else {
        setRecentMove(prompt);
        pushToast('ok', prompt.summary);
      }
      setSelectedJob(null);
      setRememberOnMove(false);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const handleDropOnLine = async (targetLineCode: string, e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragOverLine(null);
    if (!dragJob || activeDraft) return;
    if (dragJob.is_frozen) {
      pushToast('warn', `「${dragJob.sku_name}」已领料锁定，不能移动`);
      setDragJob(null);
      return;
    }
    const rect = e.currentTarget.getBoundingClientRect();
    const relX = Math.max(0, Math.min(0.999, (e.clientX - rect.left) / Math.max(rect.width, 1)));
    const dayIdx = Math.min(visibleDays.length - 1, Math.floor(relX * visibleDays.length));
    const targetDate = visibleDays[dayIdx]?.date || dragJob.due_date;
    try {
      const res = await apiPost<{
        snapshot_id: string;
        sku_id: string;
        sku_name: string;
        from_line_code: string;
        from_line_name: string;
        to_line_code: string;
        to_line_name: string;
        to_due_date: string;
        to_priority: string;
        line_changed: boolean;
        priority_changed: boolean;
      }>(`/aps/work-orders/${encodeURIComponent(dragJob.mo_id)}/move`, {
        new_line_code: targetLineCode,
        new_due_date: targetDate,
        new_priority: dragJob.priority,
        actor: currentUser.display_name,
      });
      setRecentMove(buildLearnPromptFromMove(res));
      refreshAll();
    } catch (err) {
      pushToast('err', (err as Error).message);
    } finally {
      setDragJob(null);
    }
  };

  const handleQuickRowSave = async (job: GanttJob, alsoLearn: boolean) => {
    const draft = rowEdits[job.mo_id] || { line: job.line_code, due: job.due_date, prio: job.priority };
    setSavingRowId(job.mo_id);
    try {
      const res = await apiPost<{
        snapshot_id: string;
        sku_id: string;
        sku_name: string;
        from_line_code: string;
        from_line_name: string;
        to_line_code: string;
        to_line_name: string;
        to_due_date: string;
        to_priority: string;
        line_changed: boolean;
        priority_changed: boolean;
      }>(`/aps/work-orders/${encodeURIComponent(job.mo_id)}/move`, {
        new_line_code: draft.line,
        new_due_date: draft.due,
        new_priority: draft.prio,
        actor: currentUser.display_name,
      });
      const prompt = buildLearnPromptFromMove(res);
      if (alsoLearn && prompt.learnPayload) {
        await apiPost('/aps/rules/learn', { ...prompt.learnPayload, actor: currentUser.display_name });
        pushToast('ok', `${prompt.summary}，并已沉淀为本厂排产经验`);
        setRecentMove({ snapshotId: res.snapshot_id, summary: `${prompt.summary}（已沉淀经验）` });
      } else {
        setRecentMove(prompt);
        pushToast('ok', prompt.summary);
      }
      setRowEdits((prev) => {
        const next = { ...prev };
        delete next[job.mo_id];
        return next;
      });
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setSavingRowId(null);
    }
  };

  const handleBatchMove = async () => {
    if (selectedMoIds.length === 0) return;
    if (!batchLine && !batchDue && !batchPrio) {
      pushToast('warn', '请至少选择一项批量修改目标（产线、交期或优先级）');
      return;
    }
    setBatchBusy(true);
    try {
      const res = await apiPost<{
        moved_count: number;
        skipped_frozen: string[];
        snapshot_id: string;
        from_line_code: string;
        to_line_code: string;
        to_line_name: string;
      }>('/aps/work-orders/batch-move', {
        mo_ids: selectedMoIds,
        new_line_code: batchLine || null,
        new_due_date: batchDue || null,
        new_priority: batchPrio || null,
        actor: currentUser.display_name,
      });
      const skipNote = res.skipped_frozen.length > 0 ? `（跳过 ${res.skipped_frozen.length} 张冻结单）` : '';
      const summary = `已批量调整 ${res.moved_count} 张工单${skipNote}并重排`;
      const learnPrompt: RecentManualMove =
        res.to_line_code && res.from_line_code && res.to_line_code !== res.from_line_code
          ? {
              snapshotId: res.snapshot_id,
              summary,
              learnLabel: `以后允许 ${lineNameOf(res.from_line_code)} 满载时自动分流至 ${lineNameOf(res.to_line_code)}？`,
              learnPayload: {
                rule_type: 'reroute_allow',
                from_line_code: res.from_line_code,
                to_line_code: res.to_line_code,
              },
            }
          : { snapshotId: res.snapshot_id, summary };
      setRecentMove(learnPrompt);
      setSelectedMoIds([]);
      setBatchLine('');
      setBatchDue('');
      setBatchPrio('');
      pushToast('ok', summary);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setBatchBusy(false);
    }
  };

  const handleCreateWorkOrder = async () => {
    setCreatingWo(true);
    try {
      const res = await apiPost<{
        sku_name: string;
        created_new_sku: boolean;
        line_name: string;
        plan_qty: number;
        plan_hours: number;
        kitting_status: string;
        snapshot_id: string;
      }>('/aps/work-orders', {
        is_new_sku: addWoMode === 'new_sku',
        sku_id: addWoMode === 'existing' ? newWoSkuId : '',
        new_sku_name: addWoMode === 'new_sku' ? newWoSkuName : '',
        category: addWoMode === 'new_sku' ? newWoCategory : '',
        line_code: newWoLine,
        copy_from_sku_id: addWoMode === 'new_sku' ? newWoCopyFrom : '',
        qty: newWoQty,
        due_date: newWoDue,
        priority: newWoPrio,
        actor: currentUser.display_name,
      });
      setAddWoOpen(false);
      setNewWoSkuName('');
      setNewWoCopyFrom('');
      const summary = res.created_new_sku
        ? `已建档新品「${res.sku_name}」并排入 ${lineNameOf(newWoLine) || res.line_name}（${fmtNum(res.plan_qty)} 件）`
        : `已新增「${res.sku_name}」工单（${fmtNum(res.plan_qty)} 件 · ${res.kitting_status}）并重排`;
      setRecentMove({ snapshotId: res.snapshot_id, summary });
      pushToast(res.kitting_status === '缺料' ? 'warn' : 'ok', summary);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setCreatingWo(false);
    }
  };

  const handleCreateLine = async () => {
    if (!newLineName.trim()) {
      pushToast('warn', '请填写新产线名称');
      return;
    }
    setCreatingLine(true);
    try {
      const res = await apiPost<{ line_code: string; line_name: string; weekly_hours: number }>('/aps/lines', {
        line_name: newLineName.trim(),
        factory_code: newLineFactory,
        category: newLineCategory.trim() || '通用',
        hours_per_day: newLineHours,
        workdays_per_wk: newLineWorkdays,
        net_rate: newLineRate,
        actor: currentUser.display_name,
      });
      setAddLineOpen(false);
      setNewLineName('');
      pushToast('ok', `已新增产线「${res.line_name}」（周可用 ${res.weekly_hours}h），甘特图已同步更新`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setCreatingLine(false);
    }
  };

  const handleSimulateUrgent = async () => {
    if (!simSku) return;
    try {
      const res = await apiPost<UrgentSimResult>('/aps/urgent/simulate', {
        sku_id: simSku,
        qty: simQty,
        due_date: simDue,
      });
      setSimResult(res);
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const handleCommitUrgent = async (optionId: string) => {
    try {
      const res = await apiPost<{
        scheduled_qty: number;
        scheduled_hours: number;
        kitting_status: string;
      }>('/aps/urgent/commit', {
        sku_id: simSku,
        qty: simQty,
        due_date: simDue,
        option_id: optionId,
      });
      setSimResult(null);
      setShowUrgentSim(false);
      pushToast(
        res.kitting_status === '缺料' ? 'warn' : 'ok',
        `急单已加入排程（${fmtNum(res.scheduled_qty)} 件 / ${res.scheduled_hours}h · 齐套：${res.kitting_status}）`
      );
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  if (!data) {
    return (
      <div className="card">
        <div className="skeleton-box" style={{ width: '40%', marginBottom: 12 }} />
        <div className="skeleton-box" style={{ height: 220 }} />
      </div>
    );
  }

  const displayedPlan = activeDraft ? activeDraft.result_plan : data.active_plan;
  const downtimeBlocks = displayedPlan.downtime_blocks || [];
  const dayLabels =
    activeDraft &&
    (activeDraft.result_plan as unknown as { day_labels?: { label: string; date: string; is_weekend: boolean }[] }).day_labels?.length
      ? (activeDraft.result_plan as unknown as { day_labels: { label: string; date: string; is_weekend: boolean }[] }).day_labels
      : data.day_labels;
  const visibleDays = dayLabels;
  const totalDaySlots = Math.max(3, visibleDays.length);
  const currentStartIso = customStartDate || data.start_date || visibleDays[0]?.date || '';
  const ganttMinWidth =
    totalDaySlots <= 7
      ? undefined
      : totalDaySlots <= 14
      ? 1120
      : Math.max(1600, totalDaySlots * 54);
  const redCardCount =
    (displayedPlan.shortage_jobs || 0) + (displayedPlan.late_jobs || 0) + (displayedPlan.overflow_jobs || 0);

  // 搜索与多维过滤（支撑几百个商品/工单）
  const qNorm = searchQuery.trim().toLowerCase();
  const filteredItems = displayedPlan.items.filter((j) => {
    if (filterLine !== 'all' && j.line_code !== filterLine) return false;
    if (filterStatus === 'late' && !(j.status === '已排产' && !j.on_time)) return false;
    if (filterStatus === 'shortage' && j.status !== '缺料待排') return false;
    if (filterStatus === 'scheduled' && j.status !== '已排产') return false;
    if (qNorm && !j.sku_name.toLowerCase().includes(qNorm) && !j.category.toLowerCase().includes(qNorm)) {
      return false;
    }
    return true;
  });
  const filteredLines = displayedPlan.line_summary.filter((ls) => {
    if (filterLine !== 'all' && ls.line_code !== filterLine) return false;
    if (qNorm || filterStatus !== 'all') {
      return filteredItems.some((j) => j.line_code === ls.line_code && j.status === '已排产');
    }
    return true;
  });
  const hasFilter = Boolean(qNorm || filterLine !== 'all' || filterStatus !== 'all');
  const unlockedFilteredIds = filteredItems.filter((j) => !j.is_frozen).map((j) => j.mo_id);
  const allUnlockedSelected =
    unlockedFilteredIds.length > 0 && unlockedFilteredIds.every((id) => selectedMoIds.includes(id));

  const openJobDrawer = (job: GanttJob) => {
    setSelectedJob(job);
    setMoveLine(job.line_code);
    setMoveDue(job.due_date);
    setMovePrio(job.priority);
    setRememberOnMove(false);
  };

  const jumpToJob = (moId: string) => {
    const found = displayedPlan.items.find((x) => x.mo_id === moId);
    if (found) openJobDrawer(found);
  };

  const hasUndo = Boolean(recentMove?.snapshotId || diag?.latest_undo_snapshot?.snapshot_id);

  return (
    <div style={{ paddingBottom: recentMove ? 68 : 12 }}>
      {/* 顶部极简标题与 3 个主入口 */}
      <div className="page-head" style={{ marginBottom: 12 }}>
        <div>
          <h1 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            智能排产
            <span className={`pill ${activeDraft || sandboxOpen ? 'pill-warn' : 'pill-ok'}`} style={{ fontSize: 11.5 }}>
              {activeDraft ? '推演对比中' : sandboxOpen ? '沙盘推演态' : '已定稿生效'}
            </span>
            <InfoTip
              title="排产决策与推演工作台"
              text={`当前周期 ${data.plan_week}。默认展示已定稿的清爽排程；点击「模拟推演」可自由试错并对比效果，满意再定稿。`}
            />
            <WhyButton
              label="为什么这样排"
              onClick={() =>
                setExplainTarget({
                  kind: 'schedule',
                  moId: selectedJob?.mo_id || undefined,
                  factory,
                })
              }
            />
          </h1>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', position: 'relative' }}>
          <button
            className={`btn btn-sm ${sandboxOpen || activeDraft ? 'btn-primary' : 'btn-soft'}`}
            onClick={() => {
              if (activeDraft) {
                handleDiscardDraft();
                setSandboxOpen(false);
              } else {
                setSandboxOpen((v) => !v);
              }
            }}
          >
            {activeDraft ? '退出推演对比' : sandboxOpen ? '收起模拟推演' : '模拟推演'}
          </button>
          <button className="btn btn-primary btn-sm" onClick={() => setAddWoOpen(true)}>
            + 新增工单
          </button>
          <div style={{ position: 'relative' }}>
            <button
              className="btn btn-sm"
              onClick={() => setMoreMenuOpen((v) => !v)}
            >
              更多 ▾
            </button>
            {moreMenuOpen && (
              <div
                style={{
                  position: 'absolute',
                  right: 0,
                  top: 'calc(100% + 6px)',
                  minWidth: 168,
                  background: '#ffffff',
                  border: '1px solid var(--line)',
                  borderRadius: 10,
                  boxShadow: '0 12px 28px rgba(15, 23, 42, 0.14)',
                  padding: 6,
                  zIndex: 50,
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 2,
                }}
              >
                <button className="btn btn-sm" style={{ justifyContent: 'flex-start', border: 'none', background: 'transparent' }} onClick={() => { setMoreMenuOpen(false); setAddLineOpen(true); }}>
                  + 新增产线
                </button>
                <button className="btn btn-sm" style={{ justifyContent: 'flex-start', border: 'none', background: 'transparent' }} onClick={() => { setMoreMenuOpen(false); setShowUrgentSim((v) => !v); }}>
                  {showUrgentSim ? '收起急单试算' : '急单试算'}
                </button>
                <button className="btn btn-sm" style={{ justifyContent: 'flex-start', border: 'none', background: 'transparent' }} onClick={() => { setMoreMenuOpen(false); setFeasibilityOpen(true); }}>
                  截图急单评估
                </button>
                <button className="btn btn-sm" style={{ justifyContent: 'flex-start', border: 'none', background: 'transparent' }} onClick={() => { setMoreMenuOpen(false); setRulesDrawerOpen(true); }}>
                  本厂规矩 ({diag?.active_rule_count ?? 0})
                </button>
                <div style={{ height: 1, background: 'var(--line-soft)', margin: '3px 0' }} />
                <button className="btn btn-sm" style={{ justifyContent: 'flex-start', border: 'none', background: 'transparent' }} onClick={() => { setMoreMenuOpen(false); navigate('/config'); }}>
                  导入新数据
                </button>
                <a href={exportDownloadUrl('dispatch', factory)} className="btn btn-sm" style={{ justifyContent: 'flex-start', border: 'none', background: 'transparent', textDecoration: 'none' }} onClick={() => setMoreMenuOpen(false)}>
                  导出派工单
                </a>
                <a href={exportDownloadUrl('picking', factory)} className="btn btn-sm" style={{ justifyContent: 'flex-start', border: 'none', background: 'transparent', textDecoration: 'none' }} onClick={() => setMoreMenuOpen(false)}>
                  导出领料单
                </a>
              </div>
            )}
          </div>
        </div>
      </div>

      <OrderFeasibilityModal open={feasibilityOpen} onClose={() => setFeasibilityOpen(false)} />
      <WhiteBoxDrawer open={!!explainTarget} target={explainTarget} onClose={() => setExplainTarget(null)} />

      {/* ① 实时成绩仪表条 + 三方案一键切换 + 随时撤销 */}
      <div
        className="card"
        style={{
          marginBottom: 12,
          padding: '12px 16px',
          borderColor: activeDraft ? '#6366f1' : undefined,
          background: activeDraft ? 'linear-gradient(180deg,#f5f3ff 0%,#ffffff 100%)' : '#ffffff',
        }}
      >
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 14 }}>
          {/* 4 个核心实时数字 */}
          <div style={{ display: 'flex', gap: 22, flexWrap: 'wrap', alignItems: 'center' }}>
            <div>
              <div style={{ fontSize: 11, color: 'var(--muted)' }}>按期交付率</div>
              <div className="tnum" style={{ fontSize: 19, fontWeight: 800, color: displayedPlan.otd_pct >= 90 ? '#059669' : '#0f172a' }}>
                {displayedPlan.otd_pct}%
                {activeDraft && activeDraft.shadow_diff.otd_delta !== 0 && (
                  <span
                    style={{
                      fontSize: 12,
                      marginLeft: 5,
                      color: activeDraft.shadow_diff.otd_delta > 0 ? '#059669' : '#dc2626',
                    }}
                  >
                    {activeDraft.shadow_diff.otd_delta > 0 ? '↑' : '↓'}
                    {Math.abs(activeDraft.shadow_diff.otd_delta)}%
                  </span>
                )}
              </div>
            </div>

            <div style={{ width: 1, height: 28, background: 'var(--line-soft)' }} />

            <div>
              <div style={{ fontSize: 11, color: 'var(--muted)' }}>待解决红牌单</div>
              <div className="tnum" style={{ fontSize: 19, fontWeight: 800, color: redCardCount > 0 ? '#dc2626' : '#059669' }}>
                {redCardCount} 单
                <span style={{ fontSize: 11, fontWeight: 500, color: 'var(--muted)', marginLeft: 4 }}>
                  ({displayedPlan.shortage_jobs} 缺料 · {displayedPlan.late_jobs} 延期)
                </span>
              </div>
            </div>

            <div style={{ width: 1, height: 28, background: 'var(--line-soft)' }} />

            <div>
              <div style={{ fontSize: 11, color: 'var(--muted)' }}>换线与清洗</div>
              <div className="tnum" style={{ fontSize: 19, fontWeight: 800, color: '#0f172a' }}>
                {displayedPlan.setup_hours}h
                {activeDraft && activeDraft.shadow_diff.setup_delta !== 0 && (
                  <span
                    style={{
                      fontSize: 12,
                      marginLeft: 5,
                      color: activeDraft.shadow_diff.setup_delta < 0 ? '#059669' : '#d97706',
                    }}
                  >
                    {activeDraft.shadow_diff.setup_delta > 0 ? '+' : ''}
                    {activeDraft.shadow_diff.setup_delta}h
                  </span>
                )}
              </div>
            </div>

            <div style={{ width: 1, height: 28, background: 'var(--line-soft)' }} />

            <div>
              <div style={{ fontSize: 11, color: 'var(--muted)' }}>预计加班费</div>
              <div className="tnum" style={{ fontSize: 19, fontWeight: 800, color: '#0f172a' }}>
                ¥{fmtNum(displayedPlan.overtime_cost)}
                {activeDraft && activeDraft.shadow_diff.overtime_cost_delta !== 0 && (
                  <span
                    style={{
                      fontSize: 12,
                      marginLeft: 5,
                      color: activeDraft.shadow_diff.overtime_cost_delta < 0 ? '#059669' : '#d97706',
                    }}
                  >
                    {activeDraft.shadow_diff.overtime_cost_delta > 0 ? '+' : ''}¥{fmtNum(activeDraft.shadow_diff.overtime_cost_delta)}
                  </span>
                )}
              </div>
            </div>
          </div>

          {/* 3 套可选方案 + 一键撤销 */}
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
            <span style={{ fontSize: 11.5, color: 'var(--faint)', marginRight: 2 }}>切换策略：</span>
            {(diag?.decision_options || []).map((opt) => (
              <button
                key={opt.option_id}
                className={`btn btn-sm ${opt.is_active ? 'btn-primary' : 'btn-soft'}`}
                disabled={!canApproveAps || applyingOptId === opt.option_id}
                title={`${opt.tagline}｜按期率 ${opt.metrics.otd_pct}% · 换线 ${opt.metrics.setup_hours}h · 加班费 ¥${fmtNum(opt.metrics.overtime_cost)}`}
                onClick={() => void handleApplyOption(opt)}
              >
                {applyingOptId === opt.option_id ? '切换中…' : opt.label}
                <span style={{ fontSize: 10.5, opacity: opt.is_active ? 0.9 : 0.72, marginLeft: 4 }}>
                  {opt.metrics.otd_pct}%
                </span>
              </button>
            ))}
            {hasUndo && (
              <button
                className="btn btn-sm"
                style={{ borderColor: '#f59e0b', color: '#92400e', background: '#fffbeb' }}
                disabled={undoing}
                title={
                  recentMove
                    ? `撤销：${recentMove.summary}`
                    : `撤销上次改动：${diag?.latest_undo_snapshot?.action_label || ''}`
                }
                onClick={() => void handleUndoSnapshot()}
              >
                {undoing ? '撤销中…' : '↶ 撤销'}
              </button>
            )}
          </div>
        </div>
      </div>

      {/* 按需展开的急单插单试算 */}
      {showUrgentSim && (
        <div className="card" style={{ marginBottom: 12, borderColor: '#f59e0b', background: '#fffdf5' }}>
          <div className="card-head" style={{ marginBottom: 10 }}>
            <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
              急单插单模拟（只试算，确认后才写入排程）
              <InfoTip text="按当前真实 BOM 库存与产线剩余工时测算拆批、整单挤占与外协三套方案，费用读取本厂参数。" />
            </h3>
            <button className="btn btn-sm" onClick={() => setShowUrgentSim(false)}>
              关闭
            </button>
          </div>
          <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginBottom: simResult ? 12 : 0 }}>
            <span className="ctx-label">商品</span>
            <select className="ctx-select" value={simSku} onChange={(e) => setSimSku(e.target.value)}>
              {(data.available_skus || []).map((s) => (
                <option key={s.sku_id} value={s.sku_id}>
                  {s.sku_name}（{lineNameOf(s.main_line)}）
                </option>
              ))}
            </select>
            <span className="ctx-label">数量</span>
            <input
              type="number"
              className="text-input tnum"
              style={{ width: 96 }}
              value={simQty}
              onChange={(e) => setSimQty(Number(e.target.value) || 0)}
            />
            <span className="ctx-label">期望交期</span>
            <input
              type="date"
              className="text-input tnum"
              style={{ width: 145 }}
              value={simDue}
              onChange={(e) => setSimDue(e.target.value)}
            />
            <button className="btn btn-primary btn-sm" onClick={() => void handleSimulateUrgent()}>
              试算影响
            </button>
          </div>
          {simResult && (
            <div>
              <div className={`banner ${simResult.gap_hours > 0 || simResult.kitting_status === '缺料' ? 'banner-warn' : 'banner-ok'}`}>
                目标产线 <strong>{simResult.line_name}</strong> 需占用 <strong>{simResult.need_hours}h</strong>，剩余{' '}
                <strong>{simResult.free_hours}h</strong>，缺口 <strong>{simResult.gap_hours}h</strong> · 物料齐套：
                <strong>{simResult.kitting_status || '齐套'}</strong>
                {simResult.shortage_detail ? `（${simResult.shortage_detail}）` : ''}
              </div>
              <div className="kpi-grid-3">
                {simResult.options.map((opt) => (
                  <div key={opt.option_id} className="card" style={{ borderColor: opt.recommendation === '推荐' ? 'var(--brand)' : undefined }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
                      <strong>{opt.name.replace(/^W\d+\s*/, '')}</strong>
                      <span className={`pill ${opt.recommendation === '推荐' ? 'pill-brand' : 'pill-neutral'}`}>{opt.recommendation}</span>
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--ink-2)', marginBottom: 6 }}>{opt.description}</div>
                    <div style={{ fontSize: 11.5, color: 'var(--muted)', marginBottom: 8 }}>
                      交期：{opt.due_impact} · 额外成本：¥{fmtNum(opt.cost_impact)}
                    </div>
                    <button
                      className={`btn btn-sm ${opt.recommendation === '推荐' ? 'btn-primary' : ''}`}
                      onClick={() => void handleCommitUrgent(opt.option_id)}
                    >
                      按此方案加入排程
                    </button>
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}

      {/* ② 按需展开的「模拟推演」沙盘区（默认收起，让 80% 视野直接留给排程画布） */}
      {(sandboxOpen || activeDraft) && (
      <div className="card" style={{ marginBottom: 12, padding: '12px 16px', borderColor: '#c7d2fe', background: '#fafbff' }}>
        {/* 实时诊断建议 */}
        {diag && diag.suggestions.length > 0 && (
          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 10 }}>
            <span style={{ fontSize: 12, fontWeight: 700, color: '#4338ca' }}>排产建议</span>
            {diag.suggestions.map((sug) => (
              <div
                key={sug.id}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 8,
                  padding: '4px 10px',
                  borderRadius: 999,
                  fontSize: 12,
                  background: sug.severity === 'high' ? '#fef2f2' : sug.severity === 'warn' ? '#fffbeb' : '#f1f5f9',
                  border: `1px solid ${sug.severity === 'high' ? '#fecaca' : sug.severity === 'warn' ? '#fde68a' : '#e2e8f0'}`,
                  color: '#0f172a',
                }}
              >
                <span>{sug.title}</span>
                <button
                  type="button"
                  style={{
                    border: 'none',
                    background: 'transparent',
                    color: '#2563eb',
                    fontWeight: 700,
                    fontSize: 12,
                    cursor: 'pointer',
                    padding: 0,
                  }}
                  disabled={orchestrating}
                  onClick={() => void handleRunIntent(sug.intent_text)}
                >
                  {sug.action_label} →
                </button>
                {sug.link_to && (
                  <button
                    type="button"
                    style={{
                      border: 'none',
                      background: 'transparent',
                      color: '#b45309',
                      fontWeight: 700,
                      fontSize: 12,
                      cursor: 'pointer',
                      padding: 0,
                    }}
                    onClick={() => navigate(sug.link_to!)}
                  >
                    {sug.link_label}
                  </button>
                )}
              </div>
            ))}
          </div>
        )}

        {/* 常驻一句话调排产 */}
        <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
          <input
            type="text"
            className="text-input"
            style={{ flex: 1, minWidth: 260 }}
            placeholder="觉得哪里排得不合理？直接说，如：礼盒线不加班、含坚果的放最后清洗 60 分钟、酥心糖礼盒优先排"
            value={intentText}
            onChange={(e) => setIntentText(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !orchestrating) void handleRunIntent();
            }}
          />
          <button
            className="btn btn-primary btn-sm"
            disabled={orchestrating || !intentText.trim()}
            onClick={() => void handleRunIntent()}
          >
            {orchestrating ? '正在试算…' : '生成对比方案'}
          </button>
        </div>

        {/* 展开的新方案对比条（仅在生成对比方案时出现，100% 诚实展示是否真正被求解器执行） */}
        {activeDraft && (
          <div
            style={{
              marginTop: 12,
              padding: 12,
              borderRadius: 10,
              background: '#f8faff',
              border: '1px solid #c7d2fe',
            }}
          >
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
              <div style={{ fontSize: 13, fontWeight: 700, color: '#1e1b4b' }}>
                新方案预览（共影响 {activeDraft.shadow_diff.changed_job_count} 单 · 甘特图已同步切到新方案）
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <button
                  className="btn btn-primary btn-sm"
                  disabled={!canApproveAps || reviewing}
                  title={apsDenyTip}
                  onClick={() => void handleApproveDraft(true)}
                >
                  采纳生效并记住规矩
                </button>
                <button
                  className="btn btn-sm btn-soft"
                  disabled={!canApproveAps || reviewing}
                  title={apsDenyTip}
                  onClick={() => void handleApproveDraft(false)}
                >
                  仅本次生效
                </button>
                <button className="btn btn-sm" onClick={handleDiscardDraft}>
                  放弃返回
                </button>
              </div>
            </div>

            {/* 诚实编译回执：清楚区分「求解器已自动执行」vs「仅作人工提醒」 */}
            {activeDraft.shadow_diff.compilation && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4, marginBottom: activeDraft.shadow_diff.sequence_changes.length > 0 ? 10 : 0 }}>
                {activeDraft.shadow_diff.compilation.executable_effects.map((eff, i) => (
                  <div key={i} style={{ fontSize: 12, color: '#065f46', display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span className="pill pill-ok">自动执行</span>
                    <span>{eff}</span>
                  </div>
                ))}
                {activeDraft.shadow_diff.compilation.advisory_notes.map((note, i) => (
                  <div key={i} style={{ fontSize: 12, color: '#92400e', display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span className="pill pill-warn">人工提醒</span>
                    <span>{note}</span>
                  </div>
                ))}
              </div>
            )}

            {/* 变动工单简表（零内部编号噪音） */}
            {activeDraft.shadow_diff.sequence_changes.length > 0 && (
              <div style={{ overflowX: 'auto' }}>
                <table className="data-table" style={{ fontSize: 12, background: '#fff' }}>
                  <thead>
                    <tr>
                      <th>商品</th>
                      <th>产线</th>
                      <th>原时段 → 新时段</th>
                      <th>调整说明</th>
                    </tr>
                  </thead>
                  <tbody>
                    {activeDraft.shadow_diff.sequence_changes.slice(0, 10).map((ch) => (
                      <tr key={ch.mo_id} style={{ cursor: 'pointer' }} onClick={() => jumpToJob(ch.mo_id)}>
                        <td style={{ fontWeight: 600 }}>{ch.sku_name}</td>
                        <td>{lineNameOf(ch.line_code)}</td>
                        <td className="tnum">
                          {ch.before_window.slice(5)} → <strong>{ch.after_window.slice(5)}</strong>
                        </td>
                        <td style={{ color: 'var(--muted)' }}>{ch.change_reason}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        )}
      </div>
      )}

      {/* ③ 交互式排程主画布（产线排布 / 订单交期 / 表格快改） */}
      <div className="card" style={{ marginBottom: 12 }}>
        <div className="card-head" style={{ marginBottom: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
            <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center', margin: 0 }}>
              {viewMode === 'gantt' ? '产线排布' : viewMode === 'orders' ? '订单交期' : '工单快改'}
              <InfoTip
                title="视图说明"
                text="产线排布：看各产线负荷与连续生产；订单交期：一眼看每单能不能按期交货；表格快改：批量改线、改交期、改优先级。"
              />
            </h3>
            <div className="seg-group">
              <button className={`seg-btn ${viewMode === 'gantt' ? 'active' : ''}`} onClick={() => setViewMode('gantt')}>
                产线排布
              </button>
              <button className={`seg-btn ${viewMode === 'orders' ? 'active' : ''}`} onClick={() => setViewMode('orders')}>
                订单交期
              </button>
              <button className={`seg-btn ${viewMode === 'table' ? 'active' : ''}`} onClick={() => setViewMode('table')}>
                表格快改
              </button>
            </div>
            {/* 精简日期与长周期下拉控件（支持 3天 ~ 90天 任意拉长 + 自由翻页/选起始日） */}
            <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
              <button
                type="button"
                className="btn btn-sm"
                style={{ padding: '3px 7px' }}
                title={`向前移 ${horizonDays <= 7 ? 7 : Math.min(30, horizonDays)} 天`}
                onClick={() => {
                  const step = horizonDays <= 7 ? 7 : Math.min(30, horizonDays);
                  setCustomStartDate(shiftIsoDate(currentStartIso, -step));
                }}
              >
                ◀
              </button>
              <input
                type="date"
                className="text-input tnum"
                style={{ width: 132, padding: '3px 7px', fontSize: 12 }}
                title="选择排程起始日期"
                value={currentStartIso}
                onChange={(e) => setCustomStartDate(e.target.value)}
              />
              <button
                type="button"
                className="btn btn-sm"
                style={{ padding: '3px 7px' }}
                title={`向后移 ${horizonDays <= 7 ? 7 : Math.min(30, horizonDays)} 天`}
                onClick={() => {
                  const step = horizonDays <= 7 ? 7 : Math.min(30, horizonDays);
                  setCustomStartDate(shiftIsoDate(currentStartIso, step));
                }}
              >
                ▶
              </button>
              <select
                className="ctx-select"
                style={{ fontSize: 12, padding: '4px 8px' }}
                title="选择排程周期跨度（支持 3 天到 90 天）"
                value={horizonDays}
                onChange={(e) => setHorizonDays(Number(e.target.value))}
              >
                {HORIZON_OPTIONS.map((opt) => (
                  <option key={opt.days} value={opt.days}>
                    {opt.label}
                  </option>
                ))}
              </select>
              {customStartDate && (
                <button
                  type="button"
                  className="btn btn-sm"
                  style={{ fontSize: 11, padding: '3px 7px' }}
                  onClick={() => setCustomStartDate('')}
                >
                  回本周
                </button>
              )}
            </div>
            {activeDraft && <span className="pill pill-brand">正在预览对比方案</span>}
          </div>

          {viewMode === 'gantt' ? (
            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center', fontSize: 11.5, color: 'var(--muted)' }}>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <span style={{ width: 10, height: 10, borderRadius: 2, background: '#2563eb', display: 'inline-block' }} /> 正常按期
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <span style={{ width: 10, height: 10, borderRadius: 2, background: '#0d9488', display: 'inline-block' }} /> 跨线分流
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <span style={{ width: 10, height: 10, borderRadius: 2, background: '#dc2626', display: 'inline-block' }} /> 预计延期
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <LockIcon size={11} /> 已锁定
              </span>
              <span style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                <span style={{ width: 10, height: 10, borderRadius: 2, background: '#cbd5e1', display: 'inline-block' }} /> 换线/保养
              </span>
            </div>
          ) : viewMode === 'orders' ? (
            <span style={{ fontSize: 12, color: 'var(--muted)' }}>风险与延期单自动置顶，点击右侧按钮可直接调产线或改交期</span>
          ) : (
            <span style={{ fontSize: 12, color: 'var(--muted)' }}>直接改下拉框点「保存」即重排，支持批量勾选调整</span>
          )}
        </div>

        {/* 几百个商品/工单也能秒找的极简筛选条 + 已沉淀生效经验条 */}
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 8,
            flexWrap: 'wrap',
            marginBottom: 8,
          }}
        >
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
            <input
              type="text"
              className="text-input"
              style={{ width: 175, padding: '4px 9px', fontSize: 12 }}
              placeholder="搜商品或品类…"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
            />
            <select
              className="ctx-select"
              style={{ fontSize: 12, padding: '4px 8px' }}
              value={filterLine}
              onChange={(e) => setFilterLine(e.target.value)}
            >
              <option value="all">全部产线 ({displayedPlan.line_summary.length})</option>
              {displayedPlan.line_summary.map((ls) => (
                <option key={ls.line_code} value={ls.line_code}>
                  {lineNameOf(ls.line_code)}（{ls.job_count} 单）
                </option>
              ))}
            </select>
            <select
              className="ctx-select"
              style={{ fontSize: 12, padding: '4px 8px' }}
              value={filterStatus}
              onChange={(e) => setFilterStatus(e.target.value as 'all' | 'late' | 'shortage' | 'scheduled')}
            >
              <option value="all">全部状态</option>
              <option value="late">只看延期</option>
              <option value="shortage">只看缺料</option>
              <option value="scheduled">只看已排产</option>
            </select>
            {hasFilter && (
              <button
                type="button"
                className="btn btn-sm"
                style={{ fontSize: 11.5 }}
                onClick={() => {
                  setSearchQuery('');
                  setFilterLine('all');
                  setFilterStatus('all');
                }}
              >
                重置 ({filteredItems.length}/{displayedPlan.items.length})
              </button>
            )}
          </div>

          {diag && (
            <button
              type="button"
              className="btn btn-sm"
              style={{ fontSize: 11.5 }}
              onClick={() => setRulesDrawerOpen(true)}
            >
              本厂规矩 ({diag.active_rule_count})
            </button>
          )}
        </div>

        {viewMode === 'orders' ? (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {[...filteredItems]
              .sort((a, b) => {
                const score = (x: GanttJob) =>
                  x.status === '缺料待排' ? 0 : x.status === '排不下' ? 1 : !x.on_time ? 2 : 3;
                return score(a) - score(b);
              })
              .map((j) => {
                const isShortage = j.status === '缺料待排';
                const isOverflow = j.status === '排不下';
                const isLate = j.status === '已排产' && !j.on_time;
                const sSlot = j.start_slot ?? j.start_day ?? 0;
                const eSlot = j.end_slot ?? sSlot + 0.5;
                const barLeft = Math.max(0, Math.min(96, (sSlot / totalDaySlots) * 100));
                const barWidth = Math.max(4, Math.min(100 - barLeft, ((eSlot - sSlot) / totalDaySlots) * 100));
                const dueMarker = Math.max(2, Math.min(98, ((j.due_day + 0.9) / totalDaySlots) * 100));
                const barBg = isLate ? '#dc2626' : j.rerouted_from ? '#0d9488' : '#2563eb';
                return (
                  <div
                    key={j.mo_id}
                    className="list-item"
                    style={{
                      display: 'grid',
                      gridTemplateColumns: 'minmax(180px, 1.3fr) minmax(220px, 2.2fr) auto',
                      gap: 14,
                      alignItems: 'center',
                      borderColor: isShortage || isLate || isOverflow ? '#fecaca' : 'var(--line-soft)',
                      background: isShortage || isLate || isOverflow ? '#fffafa' : '#ffffff',
                    }}
                  >
                    <div>
                      <div style={{ fontWeight: 700, fontSize: 13, color: 'var(--ink)', display: 'flex', alignItems: 'center', gap: 6 }}>
                        <span>{j.sku_name}</span>
                        {j.is_frozen && <LockIcon size={11} />}
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 2 }}>
                        {lineNameOf(j.line_code)} · {fmtNum(j.plan_qty)} 件 · 承诺交期 {j.due_date.slice(5)}
                      </div>
                    </div>

                    <div>
                      {j.status === '已排产' ? (
                        <div style={{ position: 'relative', height: 22, background: '#f1f5f9', borderRadius: 6, overflow: 'hidden' }}>
                          <div
                            style={{
                              position: 'absolute',
                              left: `${barLeft}%`,
                              width: `${barWidth}%`,
                              top: 3,
                              bottom: 3,
                              borderRadius: 4,
                              background: barBg,
                            }}
                            title={`排产时段：${j.start_date.slice(5)} ~ ${j.end_date.slice(5)}`}
                          />
                          {j.due_day < totalDaySlots && (
                            <div
                              style={{
                                position: 'absolute',
                                left: `${dueMarker}%`,
                                top: 0,
                                bottom: 0,
                                width: 2,
                                background: isLate ? '#dc2626' : '#0f172a',
                                opacity: 0.65,
                              }}
                              title={`承诺交期：${j.due_date}`}
                            />
                          )}
                        </div>
                      ) : (
                        <div style={{ fontSize: 12, color: '#b91c1c' }}>
                          {j.shortage_detail || '当前排程周期内产能不足，暂未排入'}
                        </div>
                      )}
                      {j.status === '已排产' && (
                        <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 3 }}>
                          预计排产：{j.start_date.slice(5)} ~ {j.end_date.slice(5)}（{j.plan_hours}h）
                        </div>
                      )}
                    </div>

                    <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                      {isShortage ? (
                        <span className="pill pill-risk">缺料待排</span>
                      ) : isOverflow ? (
                        <span className="pill pill-risk">周期溢出</span>
                      ) : isLate ? (
                        <span className="pill pill-warn">预计延期</span>
                      ) : (
                        <span className="pill pill-ok">按期交付</span>
                      )}
                      {isShortage ? (
                        <button className="btn btn-sm" onClick={() => navigate('/sop')}>
                          去催料
                        </button>
                      ) : (
                        <button className="btn btn-sm btn-soft" onClick={() => openJobDrawer(j)}>
                          调整
                        </button>
                      )}
                    </div>
                  </div>
                );
              })}
          </div>
        ) : viewMode === 'table' ? (
          <div>
            {/* 批量调整栏（勾选 1 单以上自动亮起） */}
            {selectedMoIds.length > 0 && (
              <div
                style={{
                  display: 'flex',
                  gap: 8,
                  flexWrap: 'wrap',
                  alignItems: 'center',
                  padding: '8px 12px',
                  marginBottom: 10,
                  borderRadius: 9,
                  background: '#eef2ff',
                  border: '1px solid #c7d2fe',
                  fontSize: 12,
                }}
              >
                <strong style={{ color: '#312e81' }}>已勾选 {selectedMoIds.length} 单</strong>
                <select className="ctx-select" style={{ fontSize: 12 }} value={batchLine} onChange={(e) => setBatchLine(e.target.value)}>
                  <option value="">批量换产线（不改）</option>
                  {displayedPlan.line_summary.map((ls) => (
                    <option key={ls.line_code} value={ls.line_code}>
                      {lineNameOf(ls.line_code)}（{ls.load_pct}%）
                    </option>
                  ))}
                </select>
                <input
                  type="date"
                  className="text-input tnum"
                  style={{ width: 136, padding: '3px 7px', fontSize: 12 }}
                  title="批量改交期（留空不改）"
                  value={batchDue}
                  onChange={(e) => setBatchDue(e.target.value)}
                />
                <select className="ctx-select" style={{ fontSize: 12 }} value={batchPrio} onChange={(e) => setBatchPrio(e.target.value)}>
                  <option value="">批量改优先（不改）</option>
                  <option value="急">急</option>
                  <option value="高">高</option>
                  <option value="中">中</option>
                  <option value="低">低</option>
                </select>
                <button
                  className="btn btn-primary btn-sm"
                  disabled={batchBusy || !canApproveAps}
                  onClick={() => void handleBatchMove()}
                >
                  {batchBusy ? '批量重排中…' : '应用批量调整'}
                </button>
                <button className="btn btn-sm" onClick={() => setSelectedMoIds([])}>
                  取消勾选
                </button>
              </div>
            )}
            <div style={{ overflowX: 'auto' }}>
              <table className="data-table" style={{ fontSize: 12.5 }}>
                <thead>
                  <tr>
                    <th style={{ width: 32 }}>
                      <input
                        type="checkbox"
                        checked={allUnlockedSelected}
                        onChange={(e) => setSelectedMoIds(e.target.checked ? unlockedFilteredIds : [])}
                        title="全选未锁定工单"
                      />
                    </th>
                    <th>商品</th>
                    <th>数量 / 工时</th>
                    <th>状态</th>
                    <th>生产产线</th>
                    <th>目标交期</th>
                    <th>优先级</th>
                    <th style={{ width: 200 }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {filteredItems.map((j) => {
                    const ed = rowEdits[j.mo_id] || { line: j.line_code, due: j.due_date, prio: j.priority };
                    const dirty = ed.line !== j.line_code || ed.due !== j.due_date || ed.prio !== j.priority;
                    const canLearn = ed.line !== j.line_code || (ed.prio !== j.priority && (ed.prio === '急' || ed.prio === '高'));
                    const checked = selectedMoIds.includes(j.mo_id);
                    return (
                      <tr key={j.mo_id} style={{ background: dirty || checked ? '#f5f3ff' : undefined }}>
                        <td>
                          <input
                            type="checkbox"
                            disabled={j.is_frozen || Boolean(activeDraft)}
                            checked={checked}
                            onChange={(e) =>
                              setSelectedMoIds((prev) =>
                                e.target.checked ? [...prev, j.mo_id] : prev.filter((x) => x !== j.mo_id)
                              )
                            }
                          />
                        </td>
                        <td>
                          <div style={{ fontWeight: 700, color: 'var(--ink)' }}>{j.sku_name}</div>
                          <div style={{ fontSize: 11, color: 'var(--muted)' }}>
                            {j.start_date ? `${j.start_date.slice(5)} → ${j.end_date.slice(5)}` : j.status}
                          </div>
                        </td>
                        <td className="tnum">
                          {fmtNum(j.plan_qty)} 件 · {j.plan_hours}h
                        </td>
                        <td>
                          {j.is_frozen ? (
                            <span className="pill pill-neutral">已领料锁定</span>
                          ) : j.status !== '已排产' ? (
                            <span className="pill pill-risk">{j.status}</span>
                          ) : j.on_time ? (
                            <span className="pill pill-ok">按期</span>
                          ) : (
                            <span className="pill pill-warn">延期</span>
                          )}
                        </td>
                        <td>
                          <select
                            className="ctx-select"
                            disabled={j.is_frozen || Boolean(activeDraft)}
                            value={ed.line}
                            onChange={(e) =>
                              setRowEdits((prev) => ({
                                ...prev,
                                [j.mo_id]: { ...ed, line: e.target.value },
                              }))
                            }
                          >
                            {displayedPlan.line_summary.map((ls) => (
                              <option key={ls.line_code} value={ls.line_code}>
                                {lineNameOf(ls.line_code)}（{ls.load_pct}%）
                              </option>
                            ))}
                          </select>
                        </td>
                        <td>
                          <input
                            type="date"
                            className="text-input tnum"
                            style={{ width: 132, padding: '3px 6px', fontSize: 12 }}
                            disabled={j.is_frozen || Boolean(activeDraft)}
                            value={ed.due}
                            onChange={(e) =>
                              setRowEdits((prev) => ({
                                ...prev,
                                [j.mo_id]: { ...ed, due: e.target.value },
                              }))
                            }
                          />
                        </td>
                        <td>
                          <select
                            className="ctx-select"
                            disabled={j.is_frozen || Boolean(activeDraft)}
                            value={ed.prio}
                            onChange={(e) =>
                              setRowEdits((prev) => ({
                                ...prev,
                                [j.mo_id]: { ...ed, prio: e.target.value },
                              }))
                            }
                          >
                            <option value="急">急</option>
                            <option value="高">高</option>
                            <option value="中">中</option>
                            <option value="低">低</option>
                          </select>
                        </td>
                        <td>
                          {j.is_frozen ? (
                            <span style={{ fontSize: 11.5, color: 'var(--faint)' }}>锁定不可改</span>
                          ) : (
                            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                              <button
                                className={`btn btn-sm ${dirty ? 'btn-primary' : ''}`}
                                disabled={!dirty || savingRowId === j.mo_id || Boolean(activeDraft)}
                                onClick={() => void handleQuickRowSave(j, false)}
                              >
                                {savingRowId === j.mo_id ? '重排中…' : '保存'}
                              </button>
                              {dirty && canLearn && canApproveAps && (
                                <button
                                  className="btn btn-sm btn-soft"
                                  disabled={savingRowId === j.mo_id || Boolean(activeDraft)}
                                  title="保存这次调单，同时自动记住为本厂排产经验"
                                  onClick={() => void handleQuickRowSave(j, true)}
                                >
                                  保存并记住
                                </button>
                              )}
                            </div>
                          )}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
        ) : (
        <div className="gantt-wrap" style={{ overflowX: 'auto' }}>
          <div style={{ minWidth: ganttMinWidth }}>
            <div className="gantt-header">
              <div className="gantt-label" style={{ fontWeight: 700, fontSize: 12, color: 'var(--muted)' }}>
                产线与负荷
              </div>
              <div className="gantt-days" style={{ gridTemplateColumns: `repeat(${totalDaySlots}, minmax(0, 1fr))` }}>
                {visibleDays.map((d, idx) => {
                  const isWeekBorder = idx > 0 && idx % 7 === 0;
                  return (
                    <div
                      key={d.date}
                      className={`gantt-day-hd ${d.is_weekend ? 'weekend' : ''}`}
                      style={isWeekBorder ? { borderLeft: '2px solid #93c5fd' } : undefined}
                    >
                      <div style={{ fontWeight: 700, color: isWeekBorder ? 'var(--brand)' : 'var(--ink)', fontSize: totalDaySlots > 14 ? 10.5 : 11.5 }}>
                        {totalDaySlots > 14 ? d.date.slice(5) : d.label}
                      </div>
                      <div style={{ fontSize: 10, color: 'var(--faint)' }}>
                        {totalDaySlots > 14 ? d.label : d.date.slice(5)}
                      </div>
                    </div>
                  );
                })}
              </div>
            </div>

            {filteredLines.map((ls) => {
              const jobs = filteredItems.filter((j) => j.line_code === ls.line_code && j.status === '已排产');
              const downs = downtimeBlocks.filter((d) => d.line_code === ls.line_code);
              const selDueOnLine = selectedJob && selectedJob.line_code === ls.line_code ? selectedJob : null;
              const barColor = loadBarColor(ls.load_pct);

              return (
                <div key={ls.line_code} className="gantt-row">
                  <div
                    className="gantt-label"
                    style={{ cursor: 'pointer' }}
                    title="点击查看该产线排产依据"
                    onClick={() => setExplainTarget({ kind: 'schedule', lineCode: ls.line_code, factory })}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 4 }}>
                      <span style={{ fontWeight: 700, color: 'var(--ink)', fontSize: 12.5 }}>{lineNameOf(ls.line_code)}</span>
                      <span className="tnum" style={{ fontSize: 11, fontWeight: 700, color: barColor }}>
                        {ls.load_pct}%
                      </span>
                    </div>
                    {/* 游戏级直观负荷进度条 */}
                    <div style={{ height: 5, borderRadius: 99, background: '#e2e8f0', overflow: 'hidden', marginTop: 4, marginBottom: 3 }}>
                      <div
                        style={{
                          width: `${Math.min(100, Math.max(0, ls.load_pct))}%`,
                          height: '100%',
                          background: barColor,
                          borderRadius: 99,
                          transition: 'width 0.25s ease',
                        }}
                      />
                    </div>
                    <div style={{ fontSize: 10.5, color: 'var(--muted)' }}>
                      {ls.job_count} 单{ls.overtime_allowed === false ? ' · 不加班' : ''}
                      {(ls.buffer_hours || 0) > 0 ? ` · 保养${ls.buffer_hours}h` : ''}
                    </div>
                  </div>

                  <div
                    className="gantt-track"
                    style={{
                      background: dragOverLine === ls.line_code ? '#eff6ff' : undefined,
                      outline: dragOverLine === ls.line_code ? '1.5px dashed var(--brand)' : undefined,
                    }}
                    onDragOver={(e) => {
                      if (!dragJob || activeDraft) return;
                      e.preventDefault();
                      setDragOverLine(ls.line_code);
                    }}
                    onDragLeave={() => {
                      if (dragOverLine === ls.line_code) setDragOverLine(null);
                    }}
                    onDrop={(e) => void handleDropOnLine(ls.line_code, e)}
                  >
                    {totalDaySlots > 7 && (
                      <div
                        style={{
                          position: 'absolute',
                          top: 0,
                          bottom: 0,
                          left: `${(7 / totalDaySlots) * 100}%`,
                          borderLeft: '2px dashed #93c5fd',
                          pointerEvents: 'none',
                          zIndex: 1,
                        }}
                      />
                    )}
                    {downs.map((dt, idx) => {
                      if (dt.end_slot <= 0 || dt.start_slot >= totalDaySlots) return null;
                      const cStart = Math.max(0, dt.start_slot);
                      const cEnd = Math.min(totalDaySlots, dt.end_slot);
                      const leftPct = (cStart / totalDaySlots) * 100;
                      const widthPct = Math.max(2.0, ((cEnd - cStart) / totalDaySlots) * 100);
                      return (
                        <div
                          key={`dt-${idx}`}
                          className="gantt-downtime"
                          style={{
                            left: `${leftPct}%`,
                            width: `${Math.min(100 - leftPct, widthPct)}%`,
                            zIndex: 4,
                            pointerEvents: 'none',
                            display: 'flex',
                            alignItems: 'flex-start',
                            justifyContent: 'flex-end',
                            borderColor: 'rgba(100,116,139,0.35)',
                            background:
                              'repeating-linear-gradient(135deg, rgba(148,163,184,0.16), rgba(148,163,184,0.16) 4px, rgba(241,245,249,0.22) 4px, rgba(241,245,249,0.22) 8px)',
                          }}
                          title={`${dt.down_type} (${dt.impact_h}h)：${dt.reason}`}
                        >
                          <span style={{ fontSize: 9, fontWeight: 600, color: '#475569', background: 'rgba(255,255,255,0.88)', padding: '0 4px', borderRadius: 3, margin: '2px 3px 0 0' }}>
                            保养
                          </span>
                        </div>
                      );
                    })}

                    {selDueOnLine && selDueOnLine.due_day < totalDaySlots && (
                      <div
                        className="gantt-due-line"
                        style={{ left: `${Math.min(98.5, ((selDueOnLine.due_day + 0.92) / totalDaySlots) * 100)}%` }}
                      />
                    )}

                    {jobs.map((j) => {
                      const sSlot = j.start_slot ?? j.start_day ?? 0;
                      const eSlot = j.end_slot ?? sSlot + 0.35;
                      if (eSlot <= 0 || sSlot >= totalDaySlots) return null;
                      const cStart = Math.max(0, sSlot);
                      const cEnd = Math.min(totalDaySlots, eSlot);
                      const leftPct = Math.max(0.2, (cStart / totalDaySlots) * 100);
                      const widthPct = Math.max(2.0, ((cEnd - cStart) / totalDaySlots) * 100 - 0.2);
                      const bg = colorForJobStatus(j);

                      const hasSetup =
                        j.setup_start_slot !== null &&
                        j.setup_end_slot !== null &&
                        j.setup_hours > 0 &&
                        (j.setup_end_slot as number) > 0 &&
                        (j.setup_start_slot as number) < totalDaySlots;
                      const setupLeft = hasSetup ? (Math.max(0, j.setup_start_slot as number) / totalDaySlots) * 100 : 0;
                      const setupW = hasSetup
                        ? Math.max(0.7, ((Math.min(totalDaySlots, j.setup_end_slot as number) - Math.max(0, j.setup_start_slot as number)) / totalDaySlots) * 100)
                        : 0;
                      const isCip = j.setup_type === 'CIP深度清洗';

                      return (
                        <div key={j.mo_id} style={{ display: 'contents' }}>
                          {hasSetup && (
                            <div
                              className={`gantt-setup ${isCip ? 'cip' : ''}`}
                              style={{ left: `${setupLeft}%`, width: `${setupW}%` }}
                              title={`${isCip ? '防过敏深度清洗' : '换线准备'} ${Math.round(j.setup_hours * 60)} 分钟`}
                            />
                          )}
                          <div
                            draggable={!j.is_frozen && !activeDraft}
                            onDragStart={() => setDragJob(j)}
                            onDragEnd={() => {
                              setDragJob(null);
                              setDragOverLine(null);
                            }}
                            className={`gantt-job ${selectedJob?.mo_id === j.mo_id ? 'selected' : ''} ${j.is_frozen ? 'frozen' : ''}`}
                            style={{
                              left: `${leftPct}%`,
                              width: `${Math.min(99.6 - leftPct, widthPct)}%`,
                              background: bg,
                              boxShadow: !j.on_time ? 'inset 0 0 0 2px #fca5a5' : undefined,
                              cursor: j.is_frozen || activeDraft ? 'pointer' : 'grab',
                              zIndex: selectedJob?.mo_id === j.mo_id ? 3 : 2,
                            }}
                            title={`${j.sku_name} · ${fmtNum(j.plan_qty)}件 · ${j.plan_hours}h · 交期 ${j.due_date}${j.is_frozen ? ' [已领料锁定]' : ' [可拖拽调线改日 / 点击微调]'}`}
                            onClick={() => openJobDrawer(j)}
                          >
                            <div
                              style={{
                                fontSize: 11.5,
                                fontWeight: 700,
                                whiteSpace: 'nowrap',
                                overflow: 'hidden',
                                textOverflow: 'ellipsis',
                                display: 'flex',
                                alignItems: 'center',
                                gap: 3,
                              }}
                            >
                              {j.is_frozen && <LockIcon size={10} />}
                              {widthPct >= 5 && isCip && <span className="stage-badge stage-badge-cip">清洗</span>}
                              <span>{widthPct < 4.5 ? `${j.plan_hours}h` : j.sku_name}</span>
                            </div>
                            <div style={{ fontSize: 10, opacity: 0.92, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                              {j.plan_hours}h{widthPct >= 14 ? ` · ${fmtNum(j.plan_qty)}件` : ''}
                              {j.rerouted_from ? ' · 分流' : ''}
                              {j.atp_unlocked ? ' · 到料解锁' : ''}
                              {j.used_overtime ? ' · 加班' : ''}
                              {!j.on_time ? ' · 延期' : ''}
                            </div>
                          </div>
                        </div>
                      );
                    })}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
        )}
      </div>

      {/* ④ 待解决红牌单（手牌区：只放缺料/延期/溢出问题单） */}
      <div className="card">
        <div className="card-head" style={{ marginBottom: 10 }}>
          <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center', margin: 0 }}>
            待解决红牌单（{data.conflicts.length}）
            <InfoTip text="正常按期排好的工单无需操心，这里只集中列出缺料、延期或排不下的问题单，逐一消化清零即可下发车间。" />
          </h3>
          <span style={{ fontSize: 12, color: 'var(--muted)' }}>
            {data.conflicts.length === 0 ? '所有工单均已按期排妥' : '点击卡片即可在右侧抽屉快速调线或改优先级'}
          </span>
        </div>

        {data.conflicts.length === 0 ? (
          <div className="banner banner-ok" style={{ marginBottom: 0 }}>
            当前排程无缺料、无延期、无溢出冲突，可直接导出派工单下发车间。
          </div>
        ) : (
          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(300px, 1fr))', gap: 10 }}>
            {data.conflicts.map((c, idx) => {
              const isShortage = c.type.includes('缺料');
              return (
                <div
                  key={idx}
                  className="list-item clickable"
                  style={{
                    borderColor: isShortage ? '#fecaca' : '#fde68a',
                    background: isShortage ? '#fffafa' : '#fffdf5',
                  }}
                  onClick={() => jumpToJob(c.mo_id)}
                >
                  <div style={{ minWidth: 0 }}>
                    <div style={{ fontWeight: 700, color: 'var(--ink)', display: 'flex', alignItems: 'center', gap: 6 }}>
                      <span>{c.sku_name}</span>
                      <span style={{ fontSize: 11.5, fontWeight: 500, color: 'var(--muted)' }}>· {lineNameOf(c.line_code)}</span>
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 2 }}>{(c.detail || '').replace(/L\d+\s+/g, '')}</div>
                  </div>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexShrink: 0 }}>
                    <span className={`pill ${isShortage ? 'pill-risk' : 'pill-warn'}`}>{c.type}</span>
                    {isShortage ? (
                      <button
                        className="btn btn-sm"
                        onClick={(e) => {
                          e.stopPropagation();
                          navigate('/sop');
                        }}
                      >
                        去催料
                      </button>
                    ) : (
                      <button
                        className="btn btn-sm btn-soft"
                        onClick={(e) => {
                          e.stopPropagation();
                          jumpToJob(c.mo_id);
                        }}
                      >
                        调整这单
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        )}
      </div>

      {/* ⑤ 游戏级底部轻量学习气泡：老师傅调单后顺手撤销或沉淀成真规矩 */}
      {recentMove && (
        <div
          style={{
            position: 'fixed',
            bottom: 20,
            left: '50%',
            transform: 'translateX(-50%)',
            zIndex: 45,
            background: '#0f172a',
            color: '#f8fafc',
            padding: '10px 16px',
            borderRadius: 999,
            boxShadow: '0 10px 30px rgba(15,23,42,0.28)',
            display: 'flex',
            alignItems: 'center',
            gap: 12,
            maxWidth: '92vw',
            flexWrap: 'wrap',
          }}
        >
          <span style={{ fontSize: 12.5, fontWeight: 600 }}>{recentMove.summary}</span>
          <button
            type="button"
            disabled={undoing}
            onClick={() => void handleUndoSnapshot(recentMove.snapshotId)}
            style={{
              border: '1px solid rgba(255,255,255,0.25)',
              background: 'rgba(255,255,255,0.1)',
              color: '#fde68a',
              borderRadius: 999,
              padding: '4px 10px',
              fontSize: 12,
              fontWeight: 600,
              cursor: 'pointer',
            }}
          >
            {undoing ? '撤销中…' : '↶ 撤销'}
          </button>
          {recentMove.learnPayload && recentMove.learnLabel && canApproveAps && (
            <button
              type="button"
              disabled={learningBusy}
              onClick={() => void handleLearnRule(recentMove.learnPayload!)}
              style={{
                border: 'none',
                background: '#4f46e5',
                color: '#ffffff',
                borderRadius: 999,
                padding: '4px 12px',
                fontSize: 12,
                fontWeight: 600,
                cursor: 'pointer',
              }}
            >
              {learningBusy ? '记住中…' : `记住：${recentMove.learnLabel}`}
            </button>
          )}
          <button
            type="button"
            onClick={() => setRecentMove(null)}
            style={{
              border: 'none',
              background: 'transparent',
              color: '#94a3b8',
              fontSize: 14,
              cursor: 'pointer',
              padding: '0 4px',
            }}
            aria-label="关闭提示"
          >
            ×
          </button>
        </div>
      )}

      {/* 右侧滑出：工单微调与顺手沉淀抽屉 */}
      <SlideDrawer
        open={Boolean(selectedJob)}
        onClose={() => setSelectedJob(null)}
        title={selectedJob ? selectedJob.sku_name : '工单详情'}
        subtitle={selectedJob ? `${selectedJob.category} · ${selectedJob.line_name}` : ''}
        headerExtra={
          selectedJob && (
            <span className={`pill ${selectedJob.status === '已排产' ? (selectedJob.on_time ? 'pill-ok' : 'pill-warn') : 'pill-risk'}`}>
              {selectedJob.status === '已排产' ? (selectedJob.on_time ? '按期排产' : '预计延期') : selectedJob.status}
            </span>
          )
        }
      >
        {selectedJob && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 10 }}>
              <div style={{ padding: 10, borderRadius: 9, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <div style={{ fontSize: 11, color: '#64748b' }}>计划产量</div>
                <div className="tnum" style={{ fontSize: 16, fontWeight: 700, color: '#0f172a', marginTop: 2 }}>
                  {fmtNum(selectedJob.plan_qty)} 件
                </div>
              </div>
              <div style={{ padding: 10, borderRadius: 9, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <div style={{ fontSize: 11, color: '#64748b' }}>生产 / 换线工时</div>
                <div className="tnum" style={{ fontSize: 16, fontWeight: 700, color: '#0f172a', marginTop: 2 }}>
                  {selectedJob.plan_hours}h <span style={{ fontSize: 12, fontWeight: 500, color: '#64748b' }}>/ 换线 {selectedJob.setup_hours}h</span>
                </div>
              </div>
              <div style={{ padding: 10, borderRadius: 9, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <div style={{ fontSize: 11, color: '#64748b' }}>排程窗口</div>
                <div className="tnum" style={{ fontSize: 13.5, fontWeight: 700, color: '#0f172a', marginTop: 3 }}>
                  {selectedJob.start_date ? `${selectedJob.start_date.slice(5)} → ${selectedJob.end_date.slice(5)}` : selectedJob.status}
                </div>
              </div>
              <div style={{ padding: 10, borderRadius: 9, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <div style={{ fontSize: 11, color: '#64748b' }}>承诺交期</div>
                <div className="tnum" style={{ fontSize: 13.5, fontWeight: 700, color: selectedJob.on_time ? '#047857' : '#b91c1c', marginTop: 3 }}>
                  {selectedJob.due_date}
                </div>
              </div>
            </div>

            <div style={{ padding: 12, borderRadius: 10, border: '1px solid #e2e8f0', background: selectedJob.kitting_status === '齐套' ? '#f0fdf4' : '#fef2f2' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4 }}>
                <strong style={{ fontSize: 12.5, color: selectedJob.kitting_status === '齐套' ? '#166534' : '#b91c1c' }}>
                  物料齐套：{selectedJob.kitting_status}
                </strong>
                {selectedJob.is_frozen && <span className="pill pill-warn">已领料锁定</span>}
              </div>
              <div style={{ fontSize: 12, color: '#475569' }}>
                优先级：{selectedJob.priority}
                {selectedJob.used_overtime ? ' · 已使用加班产能' : ''}
                {selectedJob.rerouted_from ? ` · 从 ${lineNameOf(selectedJob.rerouted_from)} 分流` : ''}
                {selectedJob.is_allergen ? ' · 含过敏原，需清洗隔离' : ''}
                {selectedJob.shortage_detail ? ` · ${selectedJob.shortage_detail}` : ''}
              </div>
            </div>

            <div style={{ padding: 14, borderRadius: 10, border: '1px solid #e2e8f0', background: '#ffffff' }}>
              <div style={{ fontSize: 13, fontWeight: 700, color: '#0f172a', marginBottom: 10 }}>手动微调工单</div>
              {selectedJob.is_frozen ? (
                <div className="banner banner-warn" style={{ marginBottom: 0 }}>
                  该工单已进入车间冻结期（已领料准备上线），为防打乱车间已锁定原位，不可移动。
                </div>
              ) : (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: '#475569' }}>
                    生产产线
                    <select className="ctx-select" value={moveLine} onChange={(e) => setMoveLine(e.target.value)}>
                      {displayedPlan.line_summary.map((ls) => (
                        <option key={ls.line_code} value={ls.line_code}>
                          {ls.line_name}（当前负荷 {ls.load_pct}%）
                        </option>
                      ))}
                    </select>
                  </label>
                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: '#475569' }}>
                    目标交期
                    <input
                      type="date"
                      className="text-input tnum"
                      value={moveDue}
                      onChange={(e) => setMoveDue(e.target.value)}
                    />
                  </label>
                  <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: '#475569' }}>
                    排产优先级
                    <select className="ctx-select" value={movePrio} onChange={(e) => setMovePrio(e.target.value)}>
                      <option value="急">急（最高优先）</option>
                      <option value="高">高</option>
                      <option value="中">中</option>
                      <option value="低">低</option>
                    </select>
                  </label>

                  {/* 顺手沉淀成真规矩的可选勾选项 */}
                  {canApproveAps && (moveLine !== selectedJob.line_code || (movePrio !== selectedJob.priority && (movePrio === '急' || movePrio === '高'))) && (
                    <label
                      style={{
                        display: 'flex',
                        alignItems: 'flex-start',
                        gap: 8,
                        padding: '8px 10px',
                        borderRadius: 8,
                        background: '#eef2ff',
                        border: '1px solid #c7d2fe',
                        fontSize: 12,
                        color: '#312e81',
                        cursor: 'pointer',
                      }}
                    >
                      <input
                        type="checkbox"
                        checked={rememberOnMove}
                        onChange={(e) => setRememberOnMove(e.target.checked)}
                        style={{ marginTop: 2 }}
                      />
                      <span>
                        <strong>顺手记住这条经验：</strong>
                        {moveLine !== selectedJob.line_code
                          ? `以后允许 ${selectedJob.line_name} 满载时自动分流至 ${lineNameOf(moveLine)}`
                          : `以后「${selectedJob.sku_name}」自动优先排产保供`}
                      </span>
                    </label>
                  )}

                  <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
                    <button className="btn btn-primary" style={{ flex: 1, justifyContent: 'center' }} onClick={() => void handleMoveJob()}>
                      应用微调并重排
                    </button>
                    <button
                      className="btn btn-soft"
                      onClick={() => {
                        const name = selectedJob.sku_name;
                        setSelectedJob(null);
                        askAiWith(`请分析「${name}」的物料齐套、交期风险和最优调单建议`);
                      }}
                    >
                      问 AI 建议
                    </button>
                  </div>
                </div>
              )}
            </div>

            {/* 产线快捷规矩按钮 */}
            {canApproveAps && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <button
                  className="btn btn-sm"
                  disabled={learningBusy}
                  onClick={() =>
                    void handleLearnRule(
                      { rule_type: 'ban_line_ot', line_code: selectedJob.line_code },
                      `已记住：${selectedJob.line_name}不安排加班（下次排产自动生效）`
                    )
                  }
                >
                  设 {selectedJob.line_name} 不加班
                </button>
                <button
                  className="btn btn-sm"
                  disabled={learningBusy}
                  onClick={() =>
                    void handleLearnRule(
                      { rule_type: 'add_line_buffer', line_code: selectedJob.line_code, buffer_hours: 2 },
                      `已记住：${selectedJob.line_name}每周预留 2 小时保养（下次排产自动生效）`
                    )
                  }
                >
                  给 {selectedJob.line_name} 留 2h 保养
                </button>
              </div>
            )}
          </div>
        )}
      </SlideDrawer>

      {/* 弹窗 1：新增工单 / 全新商品一键入排 */}
      <ModalShell
        open={addWoOpen}
        onClose={() => setAddWoOpen(false)}
        title="新增排产工单 / 新品首次排产"
        subtitle="既可给现有商品临时加单插队，也可 30 秒建档全新商品并直接排上甘特图（自动保留撤销快照）"
        width={560}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="seg-group" style={{ alignSelf: 'flex-start' }}>
            <button
              type="button"
              className={`seg-btn ${addWoMode === 'existing' ? 'active' : ''}`}
              onClick={() => setAddWoMode('existing')}
            >
              已有商品加单 / 插队
            </button>
            <button
              type="button"
              className={`seg-btn ${addWoMode === 'new_sku' ? 'active' : ''}`}
              onClick={() => setAddWoMode('new_sku')}
            >
              全新商品建档并排产
            </button>
          </div>

          {addWoMode === 'existing' ? (
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155' }}>
              选择商品
              <select className="ctx-select" value={newWoSkuId} onChange={(e) => setNewWoSkuId(e.target.value)}>
                {(data.available_skus || []).map((s) => (
                  <option key={s.sku_id} value={s.sku_id}>
                    {s.sku_name}（默认：{lineNameOf(s.main_line)}）
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 10 }}>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155', gridColumn: 'span 2' }}>
                新商品名称 *
                <input
                  type="text"
                  className="text-input"
                  placeholder="例：春节核桃大礼盒 800g"
                  value={newWoSkuName}
                  onChange={(e) => setNewWoSkuName(e.target.value)}
                />
              </label>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155', gridColumn: 'span 2' }}>
                一键复制相似老品工艺与 BOM（可选）
                <select
                  className="ctx-select"
                  value={newWoCopyFrom}
                  onChange={(e) => {
                    const sid = e.target.value;
                    setNewWoCopyFrom(sid);
                    const matched = (data.available_skus || []).find((x) => x.sku_id === sid);
                    if (matched) {
                      setNewWoCategory(matched.category);
                      setNewWoLine(matched.main_line);
                    }
                  }}
                >
                  <option value="">不复制，手动选产线与品类</option>
                  {(data.available_skus || []).map((s) => (
                    <option key={s.sku_id} value={s.sku_id}>
                      继承「{s.sku_name}」的产线、品类与 BOM 配方
                    </option>
                  ))}
                </select>
              </label>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155' }}>
                所属品类
                <input
                  type="text"
                  className="text-input"
                  list="aps-category-list"
                  placeholder="例：礼盒 / 糕点 / 饮料"
                  value={newWoCategory}
                  onChange={(e) => setNewWoCategory(e.target.value)}
                />
                <datalist id="aps-category-list">
                  {(data.categories || []).map((c) => (
                    <option key={c} value={c} />
                  ))}
                </datalist>
              </label>
              <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155' }}>
                生产产线
                <select className="ctx-select" value={newWoLine} onChange={(e) => setNewWoLine(e.target.value)}>
                  <option value="">自动匹配默认产线</option>
                  {displayedPlan.line_summary.map((ls) => (
                    <option key={ls.line_code} value={ls.line_code}>
                      {lineNameOf(ls.line_code)}（当前负荷 {ls.load_pct}%）
                    </option>
                  ))}
                </select>
              </label>
            </div>
          )}

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 10 }}>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155' }}>
              计划数量（件）
              <input
                type="number"
                className="text-input tnum"
                min={1}
                value={newWoQty}
                onChange={(e) => setNewWoQty(Number(e.target.value) || 0)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155' }}>
              目标交期（任意日期）
              <input
                type="date"
                className="text-input tnum"
                value={newWoDue}
                onChange={(e) => setNewWoDue(e.target.value)}
              />
            </label>
            <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155' }}>
              优先级
              <select className="ctx-select" value={newWoPrio} onChange={(e) => setNewWoPrio(e.target.value)}>
                <option value="急">急（插队优先）</option>
                <option value="高">高</option>
                <option value="中">中</option>
                <option value="低">低</option>
              </select>
            </label>
          </div>

          <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
            <button className="btn btn-sm" onClick={() => setAddWoOpen(false)}>
              取消
            </button>
            <button
              className="btn btn-primary btn-sm"
              disabled={creatingWo || (addWoMode === 'new_sku' ? !newWoSkuName.trim() : !newWoSkuId)}
              onClick={() => void handleCreateWorkOrder()}
            >
              {creatingWo ? '正在排入…' : addWoMode === 'new_sku' ? '建档并排入甘特图' : '确认加入排程'}
            </button>
          </div>
        </div>
      </ModalShell>

      {/* 弹窗 2：动态新增生产线（保存后甘特图立刻多出一行，自动生成 16 周产能日历） */}
      <ModalShell
        open={addLineOpen}
        onClose={() => setAddLineOpen(false)}
        title="新增生产线"
        subtitle="保存后自动补齐未来 16 周产能日历，甘特图与所有调单下拉框立刻生效"
        width={500}
      >
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 12 }}>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155', gridColumn: 'span 2' }}>
            产线名称 *
            <input
              type="text"
              className="text-input"
              placeholder="例：高端礼盒二线 / 无菌灌装新线"
              value={newLineName}
              onChange={(e) => setNewLineName(e.target.value)}
            />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155' }}>
            所属工厂
            <select className="ctx-select" value={newLineFactory} onChange={(e) => setNewLineFactory(e.target.value)}>
              {(data.factories || []).map((f) => (
                <option key={f.factory_code} value={f.factory_code}>
                  {f.factory_name}
                </option>
              ))}
            </select>
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155' }}>
            主产品类
            <input
              type="text"
              className="text-input"
              list="aps-category-list"
              placeholder="例：礼盒 / 糕点"
              value={newLineCategory}
              onChange={(e) => setNewLineCategory(e.target.value)}
            />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155' }}>
            每日班次工时（h）
            <input
              type="number"
              className="text-input tnum"
              min={4}
              max={24}
              value={newLineHours}
              onChange={(e) => setNewLineHours(Number(e.target.value) || 8)}
            />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155' }}>
            每周工作天数（天）
            <input
              type="number"
              className="text-input tnum"
              min={1}
              max={7}
              value={newLineWorkdays}
              onChange={(e) => setNewLineWorkdays(Number(e.target.value) || 6)}
            />
          </label>
          <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12.5, color: '#334155', gridColumn: 'span 2' }}>
            净产出节拍（件 / 小时）
            <input
              type="number"
              className="text-input tnum"
              min={1}
              value={newLineRate}
              onChange={(e) => setNewLineRate(Number(e.target.value) || 95)}
            />
          </label>
          <div style={{ gridColumn: 'span 2', display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 4 }}>
            <button className="btn btn-sm" onClick={() => setAddLineOpen(false)}>
              取消
            </button>
            <button
              className="btn btn-primary btn-sm"
              disabled={creatingLine || !newLineName.trim()}
              onClick={() => void handleCreateLine()}
            >
              {creatingLine ? '创建中…' : '确认新增产线'}
            </button>
          </div>
        </div>
      </ModalShell>

      {/* 右侧滑出：已沉淀排产经验抽屉（纯排产、零串台、全大白话、诚实区分自动生效/人工提醒） */}
      <SlideDrawer
        open={rulesDrawerOpen}
        onClose={() => setRulesDrawerOpen(false)}
        title="已沉淀排产经验"
        subtitle="老师傅调单、审核和文档沉淀下来的经验都在这里，带「自动生效」的每次排产自动照办"
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {/* 直接新增一条排产规矩 */}
          {canApproveAps && (
            <div style={{ padding: 12, borderRadius: 10, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
              <div style={{ fontSize: 12.5, fontWeight: 700, color: '#0f172a', marginBottom: 6 }}>记一条新规矩</div>
              <div style={{ display: 'flex', gap: 6 }}>
                <input
                  type="text"
                  className="text-input"
                  style={{ flex: 1, fontSize: 12 }}
                  placeholder="例：糕点线周末不加班 / 礼盒线留 2 小时保养"
                  value={newRuleText}
                  onChange={(e) => setNewRuleText(e.target.value)}
                  onKeyDown={(e) => {
                    if (e.key === 'Enter' && !learningBusy) void handleAddNoteRule();
                  }}
                />
                <button
                  className="btn btn-primary btn-sm"
                  disabled={learningBusy || !newRuleText.trim()}
                  onClick={() => void handleAddNoteRule()}
                >
                  {learningBusy ? '保存中…' : '保存'}
                </button>
              </div>
              <div style={{ fontSize: 11, color: '#64748b', marginTop: 6 }}>
                系统会自动识别哪些能由求解器直接执行，暂不支持自动执行的会如实标为「人工核对提醒」。
              </div>
            </div>
          )}

          {/* 纯排产规矩列表 */}
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            {(diag?.factory_rules || []).map((r) => {
              const isActive = r.status === '生效';
              return (
                <div
                  key={r.rule_id}
                  style={{
                    padding: '10px 12px',
                    borderRadius: 10,
                    border: '1px solid #e2e8f0',
                    background: isActive ? '#ffffff' : '#f8fafc',
                    opacity: isActive ? 1 : 0.65,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: 8 }}>
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontSize: 13, fontWeight: 700, color: '#0f172a', display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                        {r.is_locked && <LockIcon size={12} />}
                        <span>{r.plain_title}</span>
                        <span className={`pill ${r.execution_mode === 'auto_enforced' ? 'pill-ok' : 'pill-warn'}`}>
                          {r.execution_label}
                        </span>
                      </div>
                      <div style={{ fontSize: 12, color: '#475569', marginTop: 4 }}>{r.plain_effect}</div>
                      <div style={{ fontSize: 11, color: '#94a3b8', marginTop: 4 }}>
                        来源：{r.source_label} · 已生效应用 {r.hit_count} 次
                      </div>
                    </div>
                    {r.can_toggle && canApproveAps && (
                      <button
                        className={`btn btn-sm ${isActive ? '' : 'btn-soft'}`}
                        style={{ flexShrink: 0 }}
                        onClick={() => void handleToggleRule(r)}
                      >
                        {isActive ? '停用' : '启用'}
                      </button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        </div>
      </SlideDrawer>
    </div>
  );
}
