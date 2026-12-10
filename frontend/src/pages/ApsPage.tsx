import { useEffect, useState } from 'react';
import { apiGet, apiPost, apiPut, exportDownloadUrl, fmtNum } from '../api/client';
import { LockIcon } from '../components/Icons';
import { InfoTip } from '../components/InfoTip';
import { OrderFeasibilityModal } from '../components/Phase9Panels';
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
  horizon_days?: number;
  is_persisted_active?: boolean;
  active_source_draft_id?: string;
  day_labels: { label: string; date: string; is_weekend: boolean }[];
  selected_plan_id: string;
  linked_sop_scene?: string;
  plans_comparison: PlanSummary[];
  active_plan: PlanSummary & { items: GanttJob[]; downtime_blocks?: DowntimeBlock[] };
  conflicts: { mo_id: string; sku_name: string; line_code: string; type: string; priority: string; detail: string }[];
  urgent_orders: {
    insert_id: string;
    sku_id: string;
    sku_name: string;
    qty: number;
    orig_due_date: string;
    impact_summary: string;
    action_plan: string;
    status: string;
  }[];
  available_skus?: { sku_id: string; sku_name: string; main_line: string; category: string; unit: string }[];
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

interface ApsOperator {
  op_id: string;
  name: string;
  stage: string;
  description: string;
  is_enabled: boolean;
  is_locked: boolean;
  seq_order: number;
  params: Record<string, unknown>;
  kb_binding: string;
  updated_at: string;
}

interface ApsPlaybook {
  playbook_id: string;
  name: string;
  description: string;
  is_builtin: boolean;
  operator_overrides: Record<string, unknown>;
  created_by: string;
  created_at: string;
}

interface ApsDraftRun {
  draft_id: string;
  version_no: number;
  parent_draft_id: string;
  factory: string;
  playbook_id: string;
  playbook_name: string;
  user_intent: string;
  status: string;
  ai_mode: string;
  operator_plan: Record<string, { name?: string; enabled?: boolean; params?: Record<string, unknown> }>;
  matched_rules: { rule_id: string; description: string; effect: string }[];
  trace: { step: number; stage: string; summary: string; detail: string }[];
  shadow_diff: {
    baseline_plan_id: string;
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
    overflow_before: number;
    overflow_after: number;
    overflow_delta: number;
    load_pct_before: number;
    load_pct_after: number;
    load_delta: number;
    rerouted_jobs?: number;
    atp_unlocked_jobs?: number;
    optimizer_gain?: {
      enabled?: boolean;
      swaps_applied?: number;
      setup_saved_h?: number;
      late_reduced?: number;
      overflow_reduced?: number;
    };
    changed_job_count: number;
    sequence_changes: {
      mo_id: string;
      sku_id: string;
      sku_name: string;
      line_code: string;
      before_window: string;
      after_window: string;
      before_status: string;
      after_status: string;
      change_reason: string;
    }[];
  };
  result_plan: PlanSummary & { items: GanttJob[]; downtime_blocks?: DowntimeBlock[] };
  review_feedback: string;
  created_kb_rule_id: string;
  reviewed_by: string;
  created_at: string;
  reviewed_at: string;
}

interface KbRuleRow {
  rule_id: string;
  category: string;
  description: string;
  condition: string;
  action: string;
  source: string;
  status: string;
  hit_count: number;
}

interface OrchestrationStudio {
  operators: ApsOperator[];
  playbooks: ApsPlaybook[];
  drafts: ApsDraftRun[];
  active_aps_kb_rules: KbRuleRow[];
}

const PALETTE = ['#2563eb', '#6d28d9', '#059669', '#d97706', '#0891b2', '#475569', '#be185d'];

function colorForCategory(cat: string): string {
  let h = 0;
  for (let i = 0; i < cat.length; i++) h = (h * 31 + cat.charCodeAt(i)) >>> 0;
  return PALETTE[h % PALETTE.length];
}

function statusPillClass(status: string): string {
  if (status === '已批准生效') return 'pill-ok';
  if (status === '待人工审核') return 'pill-warn';
  if (status === '已退回重排') return 'pill-brand';
  return 'pill-neutral';
}

export default function ApsPage() {
  const { factory, refreshTick, refreshAll, pushToast, askAiWith, currentUser, canAct, roleDenyReason } = useAppContext();
  const canApproveAps = canAct(['管理层', '计划主管', '排程主管']);
  const apsDenyTip = roleDenyReason(['管理层', '计划主管', '排程主管']);
  const [activeTab, setActiveTab] = useState<'schedule' | 'studio'>('schedule');
  const [data, setData] = useState<ApsOverview | null>(null);
  const [studio, setStudio] = useState<OrchestrationStudio | null>(null);
  const [horizonDays, setHorizonDays] = useState<7 | 14>(14);
  const [zoomDays, setZoomDays] = useState<3 | 7 | 14>(7);
  const [dragJob, setDragJob] = useState<GanttJob | null>(null);
  const [dragOverLine, setDragOverLine] = useState<string | null>(null);
  const [showRawJson, setShowRawJson] = useState(false);
  const [showOrchestrator, setShowOrchestrator] = useState(false);
  const [showUrgentSim, setShowUrgentSim] = useState(false);
  const [feasibilityOpen, setFeasibilityOpen] = useState(false);
  const [explainTarget, setExplainTarget] = useState<WhiteBoxTarget | null>(null);

  const [otToggle, setOtToggle] = useState<boolean | undefined>(undefined);
  const [seqToggle, setSeqToggle] = useState<boolean | undefined>(undefined);
  const [freezeToggle, setFreezeToggle] = useState<boolean | undefined>(undefined);
  const [selectedJob, setSelectedJob] = useState<GanttJob | null>(null);
  const [moveLine, setMoveLine] = useState('');
  const [moveDue, setMoveDue] = useState('');
  const [movePrio, setMovePrio] = useState('高');

  // AI Orchestration state
  const [playbookId, setPlaybookId] = useState<string>('PB-FOOD-CIP');
  const [intentText, setIntentText] = useState<string>('');
  const [orchestrating, setOrchestrating] = useState(false);
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null);
  const [reviewFeedback, setReviewFeedback] = useState<string>('');
  const [reviewing, setReviewing] = useState(false);

  // Studio operator editing state
  const [opParamDrafts, setOpParamDrafts] = useState<Record<string, string>>({});
  const [newPbName, setNewPbName] = useState('');
  const [newPbDesc, setNewPbDesc] = useState('');

  // Urgent order simulator
  const [simSku, setSimSku] = useState('');
  const [simQty, setSimQty] = useState(800);
  const [simDue, setSimDue] = useState('');
  const [simResult, setSimResult] = useState<UrgentSimResult | null>(null);
  const [feedback, setFeedback] = useState<{ kind: 'ok' | 'err'; text: string } | null>(null);

  useEffect(() => {
    let alive = true;
    Promise.all([
      apiGet<ApsOverview>('/aps/overview', {
        factory,
        allow_overtime: otToggle,
        optimize_changeover: seqToggle,
        enforce_freeze: freezeToggle,
        horizon_days: horizonDays,
      }),
      apiGet<OrchestrationStudio>('/aps/orchestration/studio', { factory }),
    ])
      .then(([ov, st]) => {
        if (!alive) return;
        setData(ov);
        setStudio(st);
        setSimSku((prev) => prev || ov.available_skus?.[0]?.sku_id || '');
        setSimDue((prev) => prev || ov.day_labels?.[4]?.date || ov.day_labels?.[0]?.date || '');
        setMoveDue((prev) => prev || ov.day_labels?.[5]?.date || ov.day_labels?.[0]?.date || '');
        const paramMap: Record<string, string> = {};
        st.operators.forEach((op) => {
          paramMap[op.op_id] = JSON.stringify(op.params);
        });
        setOpParamDrafts(paramMap);
      })
      .catch((e) => {
        if (alive) setFeedback({ kind: 'err', text: (e as Error).message });
      });
    return () => {
      alive = false;
    };
  }, [factory, otToggle, seqToggle, freezeToggle, horizonDays, refreshTick]);

  const activeDraft = studio?.drafts.find((d) => d.draft_id === activeDraftId) || null;

  const handleRunOrchestration = async (overridePbId?: string, overrideIntent?: string) => {
    setOrchestrating(true);
    setFeedback(null);
    try {
      const targetPb = overridePbId !== undefined ? overridePbId : playbookId;
      const targetIntent = overrideIntent !== undefined ? overrideIntent : intentText;
      const draft = await apiPost<ApsDraftRun>('/aps/orchestration/run', {
        playbook_id: targetPb || null,
        user_intent: targetIntent,
        factory,
        horizon_days: horizonDays,
        actor: currentUser.display_name,
      });
      setActiveDraftId(draft.draft_id);
      setReviewFeedback('');
      setActiveTab('schedule');
      pushToast(
        'ok',
        `AI 已生成排产草案 ${draft.draft_id} (v${draft.version_no})，状态：待人工审核（准时率 ${draft.result_plan.otd_pct}%）`
      );
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setOrchestrating(false);
    }
  };

  const handleReviewDraft = async (decision: 'approve' | 'revise' | 'reject', reorchestrate = false) => {
    if (!activeDraft) return;
    if (decision === 'revise' && !reviewFeedback.trim()) {
      pushToast('warn', '请先输入具体的工厂经验或排产调整建议，再沉淀为 KB 规则并重排');
      return;
    }
    setReviewing(true);
    try {
      const res = await apiPost<{
        draft: ApsDraftRun;
        created_rule: KbRuleRow | null;
        new_draft: ApsDraftRun | null;
      }>(`/aps/orchestration/drafts/${activeDraft.draft_id}/review`, {
        decision,
        feedback_text: reviewFeedback.trim(),
        save_as_kb_rule: Boolean(reviewFeedback.trim()),
        reorchestrate,
      });
      if (decision === 'approve') {
        pushToast(
          'ok',
          `已批准 ${activeDraft.draft_id} 生效并同步企业算子配置` +
            (res.created_rule ? `（同步沉淀 ${res.created_rule.rule_id}）` : '')
        );
      } else if (decision === 'revise') {
        if (res.new_draft) {
          setActiveDraftId(res.new_draft.draft_id);
        }
        setReviewFeedback('');
        pushToast(
          'ok',
          `已将审核经验沉淀为知识库规则 ${res.created_rule?.rule_id || ''}` +
            (res.new_draft ? `，并自动重排新版 ${res.new_draft.draft_id} (v${res.new_draft.version_no})` : '')
        );
      } else {
        pushToast('info', `已驳回排产草案 ${activeDraft.draft_id}`);
      }
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setReviewing(false);
    }
  };

  const handleToggleOperator = async (op: ApsOperator) => {
    if (op.is_locked) {
      pushToast('warn', `${op.name} 属于安全硬护栏（${op.kb_binding}），不可关闭`);
      return;
    }
    try {
      await apiPut(`/aps/orchestration/operators/${op.op_id}`, {
        is_enabled: !op.is_enabled,
      });
      pushToast('ok', `算子「${op.name}」已${op.is_enabled ? '停用' : '启用'}`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const handleSaveOperatorParams = async (op: ApsOperator) => {
    try {
      const parsed = JSON.parse(opParamDrafts[op.op_id] || '{}') as Record<string, unknown>;
      await apiPut(`/aps/orchestration/operators/${op.op_id}`, {
        params: parsed,
      });
      pushToast('ok', `已更新算子「${op.name}」参数配置`);
      refreshAll();
    } catch (e) {
      pushToast('err', `参数保存失败：${(e as Error).message}`);
    }
  };

  const handleSavePlaybook = async () => {
    if (!newPbName.trim()) {
      pushToast('warn', '请输入企业自定义剧本名称');
      return;
    }
    try {
      const pb = await apiPost<ApsPlaybook>('/aps/orchestration/playbooks', {
        name: newPbName.trim(),
        description: newPbDesc.trim(),
      });
      setNewPbName('');
      setNewPbDesc('');
      setPlaybookId(pb.playbook_id);
      pushToast('ok', `已将当前算子配置保存为企业剧本「${pb.name}」`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const handleMoveJob = async () => {
    if (!selectedJob) return;
    setFeedback(null);
    try {
      await apiPost(`/aps/work-orders/${selectedJob.mo_id}/move`, {
        new_line_code: moveLine || selectedJob.line_code,
        new_due_date: moveDue,
        new_priority: movePrio,
        actor: currentUser.display_name,
      });
      pushToast('ok', `「${selectedJob.sku_name}」微调已生效并重新排程`);
      setSelectedJob(null);
      refreshAll();
    } catch (e) {
      const msg = (e as Error).message;
      setFeedback({ kind: 'err', text: msg });
      pushToast('err', msg);
    }
  };

  const handleSimulate = async () => {
    if (!simSku) return;
    setFeedback(null);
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
    setFeedback(null);
    try {
      const res = await apiPost<{
        insert_id: string;
        mo_id: string;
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
      pushToast(
        res.kitting_status === '缺料' ? 'warn' : 'ok',
        `插单 ${res.insert_id} 已按 ${optionId} 写入 ${res.mo_id}（${res.scheduled_qty}件 / ${res.scheduled_hours}h · 齐套：${res.kitting_status}）`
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
        <div className="skeleton-box" style={{ height: 180 }} />
      </div>
    );
  }

  const displayedPlan = activeDraft ? activeDraft.result_plan : data.active_plan;
  const downtimeBlocks = displayedPlan.downtime_blocks || [];
  const dayLabels =
    activeDraft && (activeDraft.result_plan as unknown as { day_labels?: { label: string; date: string; is_weekend: boolean }[] }).day_labels?.length
      ? (activeDraft.result_plan as unknown as { day_labels: { label: string; date: string; is_weekend: boolean }[] }).day_labels
      : data.day_labels;
  const visibleDays = dayLabels.slice(0, Math.min(zoomDays, dayLabels.length || zoomDays));
  const totalDaySlots = Math.max(3, visibleDays.length);

  const handleDropOnLine = async (targetLineCode: string, e: React.DragEvent<HTMLDivElement>) => {
    e.preventDefault();
    setDragOverLine(null);
    if (!dragJob || activeDraft) return;
    if (dragJob.is_frozen) {
      pushToast('warn', `「${dragJob.sku_name}」处于冻结期，禁止拖拽移动`);
      setDragJob(null);
      return;
    }
    const rect = e.currentTarget.getBoundingClientRect();
    const relX = Math.max(0, Math.min(0.999, (e.clientX - rect.left) / Math.max(rect.width, 1)));
    const dayIdx = Math.min(visibleDays.length - 1, Math.floor(relX * visibleDays.length));
    const targetDate = visibleDays[dayIdx]?.date || dragJob.due_date;
    try {
      await apiPost(`/aps/work-orders/${encodeURIComponent(dragJob.mo_id)}/move`, {
        new_line_code: targetLineCode,
        new_due_date: targetDate,
        new_priority: dragJob.priority,
        actor: currentUser.display_name,
      });
      pushToast('ok', `已将「${dragJob.sku_name}」移至 ${targetLineCode}（目标交期 ${targetDate}），排程已重算`);
      refreshAll();
    } catch (err) {
      pushToast('err', (err as Error).message);
    } finally {
      setDragJob(null);
    }
  };

  const patchOpVisualParam = (op: ApsOperator, patch: Record<string, unknown>) => {
    let cur: Record<string, unknown> = op.params || {};
    try {
      cur = JSON.parse(opParamDrafts[op.op_id] || JSON.stringify(op.params || {}));
    } catch {}
    const next = { ...cur, ...patch };
    setOpParamDrafts((prev) => ({ ...prev, [op.op_id]: JSON.stringify(next) }));
  };

  const openJobDrawer = (job: GanttJob) => {
    setSelectedJob(job);
    setMoveLine(job.line_code);
    setMoveDue(job.due_date);
    setMovePrio(job.priority);
  };

  const jumpToJob = (moId: string) => {
    const found = displayedPlan.items.find((x) => x.mo_id === moId);
    if (found) openJobDrawer(found);
  };

  return (
    <div>
      <div className="page-head">
        <div>
          <h1 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            智能排产工作台
            <InfoTip
              title="有限产能智能排产"
              text={`当前排程窗 ${data.plan_week}${data.linked_sop_scene ? `，联动产销策略：${data.linked_sop_scene}` : ''}。支持拖拽非冻结工单调线改日、急单插单模拟及一键导出车间派工与仓库领料单。`}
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
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
          <button className="btn btn-sm btn-soft" onClick={() => setFeasibilityOpen(true)}>
            急单快速评估
          </button>
          <button
            className={`btn btn-sm ${showUrgentSim ? 'btn-primary' : 'btn-soft'}`}
            onClick={() => setShowUrgentSim((v) => !v)}
          >
            {showUrgentSim ? '收起急单模拟' : '+ 急单插单模拟'}
          </button>
          <button
            className={`btn btn-sm ${showOrchestrator ? 'btn-primary' : 'btn-soft'}`}
            onClick={() => setShowOrchestrator((v) => !v)}
          >
            {showOrchestrator ? '收起排程调优' : '重排与策略'}
          </button>
          <a href={exportDownloadUrl('dispatch', factory)} className="btn btn-primary btn-sm" style={{ textDecoration: 'none' }}>
            导出车间派工单
          </a>
          <a href={exportDownloadUrl('picking', factory)} className="btn btn-sm" style={{ textDecoration: 'none' }}>
            导出仓库领料单
          </a>
        </div>
      </div>

      {/* 两页签：排程甘特工作台 / 排产规则配置 */}
      <OrderFeasibilityModal open={feasibilityOpen} onClose={() => setFeasibilityOpen(false)} />
      <WhiteBoxDrawer open={!!explainTarget} target={explainTarget} onClose={() => setExplainTarget(null)} />
      <div className="tabs" style={{ marginBottom: 14 }}>
        <button
          className={`tab-btn ${activeTab === 'schedule' ? 'active' : ''}`}
          onClick={() => setActiveTab('schedule')}
        >
          14 天排程甘特图与冲突处置
          {studio && studio.drafts.filter((d) => d.status === '待人工审核').length > 0 && (
            <span className="pill pill-warn" style={{ marginLeft: 6 }}>
              {studio.drafts.filter((d) => d.status === '待人工审核').length} 待审草案
            </span>
          )}
        </button>
        <button
          className={`tab-btn ${activeTab === 'studio' ? 'active' : ''}`}
          onClick={() => setActiveTab('studio')}
        >
          排产规则与算子配置（{studio?.operators.length ?? 12}）& 剧本（{studio?.playbooks.length ?? 3}）
        </button>
      </div>

      {feedback && (
        <div className={`banner ${feedback.kind === 'ok' ? 'banner-ok' : 'banner-err'}`}>{feedback.text}</div>
      )}

      {activeTab === 'schedule' ? (
        <>
          {/* 按需展开的急单插单 What-if 面板（贴近顶部方便救火） */}
          {showUrgentSim && (
            <div className="card" style={{ marginBottom: 14, borderColor: '#f59e0b', background: '#fffdf5' }}>
              <div className="card-head">
                <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                  急单插单影响模拟
                  <InfoTip text="试算不会改动当前生效排程，实时检验物料齐套与产线剩余工时，并给出加班、跨线或外协分流方案对比。" />
                </h3>
              </div>
              <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap', marginBottom: simResult ? 12 : 0 }}>
                <span className="ctx-label">商品</span>
                <select className="ctx-select" value={simSku} onChange={(e) => setSimSku(e.target.value)}>
                  {(data.available_skus || []).map((s) => (
                    <option key={s.sku_id} value={s.sku_id}>
                      {s.sku_name} ({s.main_line})
                    </option>
                  ))}
                </select>
                <span className="ctx-label">插单数量</span>
                <input
                  type="number"
                  className="text-input tnum"
                  style={{ width: 100 }}
                  value={simQty}
                  onChange={(e) => setSimQty(Number(e.target.value) || 0)}
                />
                <span className="ctx-label">期望交期</span>
                <select className="ctx-select" value={simDue} onChange={(e) => setSimDue(e.target.value)}>
                  {data.day_labels.map((d) => (
                    <option key={d.date} value={d.date}>
                      {d.label} {d.date}
                    </option>
                  ))}
                </select>
                <button className="btn btn-primary btn-sm" onClick={() => void handleSimulate()}>
                  实时试算影响
                </button>
              </div>
              {simResult && (
                <div>
                  <div className={`banner ${simResult.gap_hours > 0 || simResult.kitting_status === '缺料' ? 'banner-warn' : 'banner-ok'}`}>
                    目标产线 <strong>{simResult.line_name}</strong> 需占用 <strong>{simResult.need_hours}h</strong>，本周剩余{' '}
                    <strong>{simResult.free_hours}h</strong>，缺口 <strong>{simResult.gap_hours}h</strong> · BOM 齐套预检：
                    <strong>{simResult.kitting_status || '齐套'}</strong>
                    {simResult.shortage_detail ? `（${simResult.shortage_detail}）` : ''}
                    {simResult.affected_mos.length > 0 && ` · 可能挤占：${simResult.affected_mos.join('、')}`}
                  </div>
                  <div className="kpi-grid-3">
                    {simResult.options.map((opt) => (
                      <div key={opt.option_id} className="card" style={{ borderColor: opt.recommendation === '推荐' ? 'var(--brand)' : undefined }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 6 }}>
                          <strong>{opt.name}</strong>
                          <span className={`pill ${opt.recommendation === '推荐' ? 'pill-brand' : 'pill-neutral'}`}>{opt.recommendation}</span>
                        </div>
                        <div style={{ fontSize: 12, color: 'var(--ink-2)', marginBottom: 6 }}>{opt.description}</div>
                        <div style={{ fontSize: 11.5, color: 'var(--muted)', marginBottom: 8 }}>
                          交期：{opt.due_impact} · 额外成本：¥{fmtNum(opt.cost_impact)}
                        </div>
                        <button className={`btn btn-sm ${opt.recommendation === '推荐' ? 'btn-primary' : ''}`} onClick={() => void handleCommitUrgent(opt.option_id)}>
                          按此方案加入排程
                        </button>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}

          {/* 1. AI 排产编排指令台（默认折叠，确保甘特图成为首屏 C 位；点击调优或打开草案时展开） */}
          {(showOrchestrator || activeDraft !== null) && (
          <div className="card" style={{ marginBottom: 16, borderColor: '#bfdbfe', background: 'linear-gradient(180deg,#f8fbff 0%,#ffffff 100%)' }}>
            <div className="card-head">
              <div>
                <h3 className="card-title">AI 有限排产编排指令台（读取算子库 + 知识库规则 + SKU 画像）</h3>
                <div className="card-sub">
                  AI 负责把业务意图与知识库规则编排为算子参数并驱动有限产能求解器，结果先出「待人工审核」草案与影子对比，绝不静默下发
                </div>
              </div>
              <span className="pill pill-brand">
                生效排产规则 {studio?.active_aps_kb_rules.length ?? 0} 条
              </span>
            </div>

            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center', marginBottom: 10 }}>
              <select
                className="ctx-select"
                style={{ minWidth: 230 }}
                value={playbookId}
                onChange={(e) => setPlaybookId(e.target.value)}
              >
                <option value="">按企业当前算子配置（无剧本覆写）</option>
                {(studio?.playbooks || []).map((pb) => (
                  <option key={pb.playbook_id} value={pb.playbook_id}>
                    {pb.name}
                  </option>
                ))}
              </select>
              <input
                type="text"
                className="text-input"
                style={{ flex: 1, minWidth: 260 }}
                placeholder="输入本次排产补充要求（如：L2禁止加班，花生/乳酸菌按交期强制插45分钟CIP清洗，预留2h保养缓冲）"
                value={intentText}
                onChange={(e) => setIntentText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !orchestrating) void handleRunOrchestration();
                }}
              />
              <button
                className="btn btn-primary"
                disabled={orchestrating}
                onClick={() => void handleRunOrchestration()}
              >
                {orchestrating ? 'AI 编排求解中…' : 'AI 编排生成待审草案'}
              </button>
            </div>

            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', fontSize: 11.5 }}>
              <span style={{ color: 'var(--faint)' }}>快捷意图：</span>
              {[
                'L2禁止加班，含花生和乳酸菌按交期强制插45分钟CIP清洗',
                'L4禁止加班，启用跨线自动分流、在途到料ATP解锁与局部数学寻优',
                '礼盒线预留 2 小时设备保养缓冲，酥心糖礼盒优先保供',
              ].map((preset) => (
                <button
                  key={preset}
                  className="btn btn-sm"
                  style={{ fontSize: 11 }}
                  onClick={() => setIntentText(preset)}
                >
                  {preset}
                </button>
              ))}
            </div>

            {/* 历史草案切换条 */}
            {studio && studio.drafts.length > 0 && (
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginTop: 12, paddingTop: 10, borderTop: '1px solid var(--line-soft)' }}>
                <span style={{ fontSize: 11.5, color: 'var(--muted)', fontWeight: 600 }}>视图切换：</span>
                <button
                  className={`btn btn-sm ${activeDraftId === null ? 'btn-primary' : ''}`}
                  onClick={() => setActiveDraftId(null)}
                >
                  当前生效基线（{data.selected_plan_id}）
                </button>
                {studio.drafts.slice(0, 6).map((dr) => (
                  <button
                    key={dr.draft_id}
                    className={`btn btn-sm ${activeDraftId === dr.draft_id ? 'btn-soft' : ''}`}
                    onClick={() => setActiveDraftId(dr.draft_id)}
                  >
                    {dr.draft_id} v{dr.version_no}
                    <span className={`pill ${statusPillClass(dr.status)}`} style={{ marginLeft: 4 }}>
                      {dr.status}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
          )}

          {/* 2. 选中 AI 草案时的影子对比、白盒回执 & 人工审核经验沉淀飞轮 */}
          {activeDraft && (
            <div className="card" style={{ marginBottom: 16, borderColor: activeDraft.status === '待人工审核' ? '#f59e0b' : 'var(--brand)' }}>
              <div className="card-head">
                <div>
                  <h3 className="card-title">
                    排产草案审核面板 · {activeDraft.draft_id} (v{activeDraft.version_no}) · {activeDraft.playbook_name}
                  </h3>
                  <div className="card-sub">
                    {activeDraft.user_intent ? `意图指令：${activeDraft.user_intent}` : '按企业算子库与生效知识库规则自动编排'} ·{' '}
                    {activeDraft.ai_mode === 'llm_orchestrated' ? '大模型 + 确定性求解器' : '确定性规则 + 有限产能求解器'}
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                  <span className={`pill ${statusPillClass(activeDraft.status)}`}>{activeDraft.status}</span>
                  {(activeDraft.shadow_diff.rerouted_jobs || 0) > 0 && (
                    <span className="pill pill-brand">跨线分流 {activeDraft.shadow_diff.rerouted_jobs} 单</span>
                  )}
                  {(activeDraft.shadow_diff.atp_unlocked_jobs || 0) > 0 && (
                    <span className="pill pill-ok">ATP到料解锁 {activeDraft.shadow_diff.atp_unlocked_jobs} 单</span>
                  )}
                  {(activeDraft.shadow_diff.optimizer_gain?.swaps_applied || 0) > 0 && (
                    <span className="pill pill-ok">
                      寻优交换 {activeDraft.shadow_diff.optimizer_gain?.swaps_applied} 次（省换线 {activeDraft.shadow_diff.optimizer_gain?.setup_saved_h}h）
                    </span>
                  )}
                  {activeDraft.created_kb_rule_id && (
                    <span className="pill pill-ok">已沉淀规则 {activeDraft.created_kb_rule_id}</span>
                  )}
                </div>
              </div>

              {/* 影子对比 KPI */}
              <div className="kpi-grid-4" style={{ marginBottom: 14 }}>
                <div className="kpi-card">
                  <div className="kpi-label">
                    <span>准时交付率 (vs {activeDraft.shadow_diff.baseline_plan_id})</span>
                  </div>
                  <div className="kpi-value tnum">
                    {activeDraft.shadow_diff.otd_pct_after}%{' '}
                    <span
                      style={{ fontSize: 13 }}
                      className={activeDraft.shadow_diff.otd_delta > 0 ? 'diff-pos' : activeDraft.shadow_diff.otd_delta < 0 ? 'diff-neg' : 'diff-flat'}
                    >
                      ({activeDraft.shadow_diff.otd_delta >= 0 ? '+' : ''}
                      {activeDraft.shadow_diff.otd_delta}%)
                    </span>
                  </div>
                  <div className="kpi-meta">基线 {activeDraft.shadow_diff.otd_pct_before}% · 溢出 {activeDraft.shadow_diff.overflow_after} 单</div>
                </div>

                <div className="kpi-card">
                  <div className="kpi-label">
                    <span>换线与 CIP 深度清洗</span>
                  </div>
                  <div className="kpi-value tnum">
                    {activeDraft.shadow_diff.setup_hours_after}h{' '}
                    <span style={{ fontSize: 13, color: '#d97706' }}>
                      (CIP {activeDraft.shadow_diff.cip_hours_after}h)
                    </span>
                  </div>
                  <div className="kpi-meta">
                    较基线 {activeDraft.shadow_diff.setup_delta >= 0 ? '+' : ''}
                    {activeDraft.shadow_diff.setup_delta}h
                  </div>
                </div>

                <div className="kpi-card">
                  <div className="kpi-label">
                    <span>加班成本估算</span>
                  </div>
                  <div className="kpi-value tnum">
                    ¥{fmtNum(activeDraft.shadow_diff.overtime_cost_after)}
                  </div>
                  <div className="kpi-meta">
                    较基线 {activeDraft.shadow_diff.overtime_cost_delta >= 0 ? '+' : ''}
                    ¥{fmtNum(activeDraft.shadow_diff.overtime_cost_delta)}
                  </div>
                </div>

                <div className="kpi-card">
                  <div className="kpi-label">
                    <span>工单时窗变更 / 负荷</span>
                  </div>
                  <div className="kpi-value tnum">
                    {activeDraft.shadow_diff.changed_job_count} 单 / {activeDraft.shadow_diff.load_pct_after}%
                  </div>
                  <div className="kpi-meta">命中知识库 {activeDraft.matched_rules.length} 条规则</div>
                </div>
              </div>

              {/* 白盒编排回执 + 工单变更对比 */}
              <div className="grid-12" style={{ marginBottom: 14 }}>
                <div className="col-6" style={{ background: 'var(--surface-alt)', border: '1px solid var(--line-soft)', borderRadius: 10, padding: 12 }}>
                  <div style={{ fontWeight: 700, fontSize: 12.5, marginBottom: 8 }}>白盒编排轨迹 & 命中知识库规则</div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 10 }}>
                    {activeDraft.trace.map((t) => (
                      <div key={t.step} style={{ fontSize: 12 }}>
                        <span className="pill pill-neutral" style={{ marginRight: 6 }}>
                          Step {t.step} · {t.stage}
                        </span>
                        <strong style={{ color: 'var(--ink)' }}>{t.summary}</strong>
                        <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 2 }}>{t.detail}</div>
                      </div>
                    ))}
                  </div>
                  <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                    {activeDraft.matched_rules.map((r) => (
                      <span key={r.rule_id} className="pill pill-brand" title={r.effect}>
                        {r.rule_id} · {r.description}
                      </span>
                    ))}
                  </div>
                </div>

                <div className="col-6" style={{ background: 'var(--surface-alt)', border: '1px solid var(--line-soft)', borderRadius: 10, padding: 12 }}>
                  <div style={{ fontWeight: 700, fontSize: 12.5, marginBottom: 8 }}>
                    影子对比 · 工单排程变化明细（{activeDraft.shadow_diff.changed_job_count} 单）
                  </div>
                  {activeDraft.shadow_diff.sequence_changes.length === 0 ? (
                    <div style={{ fontSize: 12, color: 'var(--muted)' }}>与基线方案排程时窗一致，无工单顺延或重序。</div>
                  ) : (
                    <table className="data-table" style={{ fontSize: 11.5 }}>
                      <thead>
                        <tr>
                          <th>工单 / 商品</th>
                          <th>产线</th>
                          <th>基线 → 草案</th>
                          <th>编排原因</th>
                        </tr>
                      </thead>
                      <tbody>
                        {activeDraft.shadow_diff.sequence_changes.slice(0, 6).map((ch) => (
                          <tr key={ch.mo_id} style={{ cursor: 'pointer' }} onClick={() => jumpToJob(ch.mo_id)}>
                            <td>
                              <strong>{ch.mo_id}</strong>
                              <div style={{ fontSize: 11, color: 'var(--muted)' }}>{ch.sku_name}</div>
                            </td>
                            <td>{ch.line_code}</td>
                            <td className="tnum">
                              {ch.before_window.slice(5)} → <strong>{ch.after_window.slice(5)}</strong>
                            </td>
                            <td>{ch.change_reason}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              </div>

              {/* 人工审核与经验沉淀飞轮 */}
              <div style={{ background: '#fffbeb', border: '1px solid #fde68a', borderRadius: 10, padding: 12 }}>
                <div style={{ fontWeight: 700, fontSize: 12.5, color: '#92400e', marginBottom: 6 }}>
                  人工审核与工厂经验沉淀飞轮（审核意见可自动写入知识库 KB 规则并即时重排新版）
                </div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                  <input
                    type="text"
                    className="text-input"
                    style={{ flex: 1, minWidth: 280, background: '#fff' }}
                    placeholder="填写人工审核建议或沉淀为企业长期经验（如：L2 线禁止周末加班，或 含花生产品后切普通产品需 60 分钟 CIP 清洗）"
                    value={reviewFeedback}
                    onChange={(e) => setReviewFeedback(e.target.value)}
                  />
                  <button
                    className="btn btn-primary"
                    disabled={!canApproveAps || reviewing}
                    title={apsDenyTip}
                    onClick={() => void handleReviewDraft('approve', false)}
                  >
                    批准下发排产
                  </button>
                  <button
                    className="btn btn-soft"
                    disabled={!canApproveAps || reviewing}
                    title={apsDenyTip}
                    onClick={() => void handleReviewDraft('revise', true)}
                  >
                    退回 · 沉淀经验为 KB 规则并重排新版
                  </button>
                  <button
                    className="btn"
                    disabled={!canApproveAps || reviewing}
                    title={apsDenyTip}
                    onClick={() => void handleReviewDraft('reject', false)}
                  >
                    驳回草案
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* 3. 精简状态栏 + 3天/7天/14天视野缩放 */}
          <div className="card" style={{ marginBottom: 14, padding: '10px 14px' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap' }}>
                <span className={`pill ${data.is_persisted_active ? 'pill-ok' : 'pill-brand'}`}>
                  {data.is_persisted_active ? '✓ 当前生效排程' : `预览：${data.selected_plan_id}`}
                </span>
                <span style={{ fontSize: 12.5, color: 'var(--ink-2)' }}>
                  准时率 <strong>{displayedPlan.otd_pct}%</strong> · 负荷 <strong>{displayedPlan.load_pct}%</strong> · 换线{' '}
                  <strong>{displayedPlan.setup_hours}h</strong> · 加班费 <strong>¥{fmtNum(displayedPlan.overtime_cost)}</strong>
                </span>
              </div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                <span style={{ fontSize: 11.5, color: 'var(--faint)' }}>时间缩放：</span>
                <div className="seg-group">
                  <button
                    className={`seg-btn ${zoomDays === 3 ? 'active' : ''}`}
                    onClick={() => setZoomDays(3)}
                  >
                    3天细排
                  </button>
                  <button
                    className={`seg-btn ${zoomDays === 7 ? 'active' : ''}`}
                    onClick={() => setZoomDays(7)}
                  >
                    7天本周
                  </button>
                  <button
                    className={`seg-btn ${zoomDays === 14 ? 'active' : ''}`}
                    onClick={() => {
                      if (horizonDays !== 14) setHorizonDays(14);
                      setZoomDays(14);
                    }}
                  >
                    14天全览
                  </button>
                </div>
                {(studio?.playbooks || []).slice(0, 3).map((pb) => (
                  <button
                    key={pb.playbook_id}
                    className={`btn btn-sm ${playbookId === pb.playbook_id ? 'btn-soft' : ''}`}
                    onClick={() => {
                      setPlaybookId(pb.playbook_id);
                      void handleRunOrchestration(pb.playbook_id, '');
                    }}
                  >
                    {pb.name.split('（')[0]}
                  </button>
                ))}
              </div>
            </div>
          </div>

          {/* 4. 交互式可拖拽比例时间轴甘特图（支持 7/14 天跨周滚动 + 拖拽改产线/改日 + CIP 深度清洗块） */}
          <div className="card" style={{ marginBottom: 16 }}>
            <div className="card-head">
              <div>
                <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                  产线有限产能甘特图（{totalDaySlots} 天）
                  <InfoTip
                    title="甘特图操作与图例说明"
                    text={`当前方案准时率 ${displayedPlan.otd_pct}%，已排 ${displayedPlan.scheduled_hours}h / 可用 ${displayedPlan.available_hours}h，换线 ${displayedPlan.setup_hours}h。支持直接拖拽非冻结工单块调整产线或日期；斜纹灰代表常规换线，琥珀纹代表深度清洗，红虚框代表计划停机保养。`}
                  />
                  {activeDraft && (
                    <span className="pill pill-brand" style={{ marginLeft: 8 }}>
                      预览草案 v{activeDraft.version_no} · {activeDraft.status}
                    </span>
                  )}
                </h3>
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                {!activeDraft && (
                  <>
                    <button
                      className={`btn btn-sm ${(otToggle ?? data.selected_plan_id === '方案C') ? 'btn-soft' : ''}`}
                      onClick={() => setOtToggle(!(otToggle ?? data.selected_plan_id === '方案C'))}
                    >
                      {(otToggle ?? data.selected_plan_id === '方案C') ? '✓ ' : ''}允许加班
                    </button>
                    <button
                      className={`btn btn-sm ${(seqToggle ?? data.selected_plan_id === '方案B') ? 'btn-soft' : ''}`}
                      onClick={() => setSeqToggle(!(seqToggle ?? data.selected_plan_id === '方案B'))}
                    >
                      {(seqToggle ?? data.selected_plan_id === '方案B') ? '✓ ' : ''}换线聚合优化
                    </button>
                    <button
                      className={`btn btn-sm ${(freezeToggle ?? true) ? 'btn-soft' : ''}`}
                      onClick={() => setFreezeToggle(!(freezeToggle ?? true))}
                    >
                      {(freezeToggle ?? true) ? '✓ ' : ''}冻结期保护
                    </button>
                  </>
                )}
                <span className="pill pill-neutral">斜纹灰：常规换线</span>
                <span className="pill pill-warn">琥珀纹：CIP 清洗</span>
                <span className="pill pill-risk">红虚框：计划停机</span>
              </div>
            </div>

            <div className="gantt-wrap" style={{ overflowX: 'auto' }}>
              <div style={{ minWidth: totalDaySlots > 7 ? 1080 : undefined }}>
              <div className="gantt-header">
                <div className="gantt-label" style={{ fontWeight: 700, fontSize: 12, color: 'var(--muted)' }}>
                  产线 / 负荷
                </div>
                <div className="gantt-days" style={{ gridTemplateColumns: `repeat(${totalDaySlots}, minmax(0, 1fr))` }}>
                  {visibleDays.map((d, idx) => (
                    <div
                      key={d.date}
                      className={`gantt-day-hd ${d.is_weekend ? 'weekend' : ''}`}
                      style={idx === 7 ? { borderLeft: '2px solid var(--brand)' } : undefined}
                    >
                      <div style={{ fontWeight: 700, color: idx >= 7 ? 'var(--brand)' : 'var(--ink)', fontSize: 11.5 }}>{d.label}</div>
                      <div style={{ fontSize: 10.5, color: 'var(--faint)' }}>
                        {d.date.slice(5)}
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {displayedPlan.line_summary.map((ls) => {
                const jobs = displayedPlan.items.filter((j) => j.line_code === ls.line_code && j.status === '已排产');
                const downs = downtimeBlocks.filter((d) => d.line_code === ls.line_code);
                const selDueOnLine = selectedJob && selectedJob.line_code === ls.line_code ? selectedJob : null;

                return (
                  <div key={ls.line_code} className="gantt-row">
                    <div className="gantt-label">
                      <div style={{ fontWeight: 700, color: 'var(--ink)', fontSize: 12.5 }}>{ls.line_name}</div>
                      <div style={{ fontSize: 11, color: ls.load_pct > 95 ? 'var(--risk)' : 'var(--muted)' }}>
                        负荷 {ls.load_pct}% · {ls.job_count} 单
                        {ls.overtime_allowed === false ? ' · 禁加班' : ''}
                      </div>
                      {(ls.buffer_hours || 0) > 0 && (
                        <div style={{ fontSize: 10.5, color: '#0891b2' }}>维护缓冲 {ls.buffer_hours}h</div>
                      )}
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
                              justifyContent: 'center',
                              background: 'repeating-linear-gradient(135deg, rgba(220,38,38,0.12), rgba(220,38,38,0.12) 4px, rgba(254,226,226,0.22) 4px, rgba(254,226,226,0.22) 8px)',
                            }}
                            title={`${dt.down_type} (${dt.impact_h}h)：${dt.reason}`}
                          >
                            <span style={{ fontSize: 9, fontWeight: 700, color: '#b91c1c', background: 'rgba(255,255,255,0.9)', padding: '0 3px', borderRadius: 3, marginTop: 1 }}>
                              停机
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
                        const sSlot = j.start_slot ?? (j.start_day ?? 0);
                        const eSlot = j.end_slot ?? sSlot + 0.35;
                        if (eSlot <= 0 || sSlot >= totalDaySlots) return null;
                        const cStart = Math.max(0, sSlot);
                        const cEnd = Math.min(totalDaySlots, eSlot);
                        const leftPct = Math.max(0.2, (cStart / totalDaySlots) * 100);
                        const widthPct = Math.max(2.0, ((cEnd - cStart) / totalDaySlots) * 100 - 0.2);
                        const bg = colorForCategory(j.category);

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
                                title={`${isCip ? '深度清洗' : '常规换线'} ${Math.round(j.setup_hours * 60)} 分钟`}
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
                                cursor: j.is_frozen || activeDraft ? 'pointer' : 'grab',
                                zIndex: selectedJob?.mo_id === j.mo_id ? 3 : 2,
                              }}
                              title={`${j.sku_name} · ${fmtNum(j.plan_qty)}件 · ${j.plan_hours}h · 交期 ${j.due_date}${j.is_frozen ? ' [冻结不可拖]' : ' [点击打开详情抽屉 / 拖拽改线]'}`}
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
                                {widthPct >= 6 && j.multi_stage_note && (
                                  <span className="stage-badge" title={j.multi_stage_note}>
                                    {j.multi_stage_note.includes('前道') ? '①前道' : '②后道'}
                                  </span>
                                )}
                                {widthPct >= 5 && isCip && <span className="stage-badge stage-badge-cip">清洗</span>}
                                <span>{widthPct < 4.5 ? `${j.plan_hours}h` : j.sku_name}</span>
                              </div>
                              <div style={{ fontSize: 10, opacity: 0.92, whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>
                                {j.plan_hours}h{widthPct >= 14 ? ` · ${fmtNum(j.plan_qty)}件` : ''}{j.rerouted_from ? ` · 跨线` : ''}{j.atp_unlocked ? ' · 在途解锁' : ''}{j.used_overtime ? ' · 加班' : ''}{!j.on_time ? ' · 延期' : ''}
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
          </div>

          {/* 5. 紧凑型待疏通队列（点击任意项从右侧滑出工单详情抽屉，彻底告别长页底翻找） */}
          <div className="card">
            <div className="card-head">
              <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                待疏通冲突与缺料队列（{data.conflicts.length}）
                <InfoTip text="点击任意异常工单，或直接点击上方甘特图中的任意色块，将从右侧滑出工单详情抽屉，可同屏对照调整产线、交期与优先级。" />
              </h3>
              <span style={{ fontSize: 12, color: 'var(--muted)' }}>点击甘特图任意色块即可在右侧滑出抽屉微调</span>
            </div>
            {data.conflicts.length === 0 ? (
              <div className="banner banner-ok" style={{ marginBottom: 0 }}>当前方案与约束下无排程冲突！</div>
            ) : (
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 10 }}>
                {data.conflicts.map((c, idx) => (
                  <div
                    key={idx}
                    className="list-item clickable"
                    title={`工单号：${c.mo_id}`}
                    onClick={() => jumpToJob(c.mo_id)}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 700, color: 'var(--ink)' }}>
                        {c.sku_name}（{c.line_code}）
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>{c.detail}</div>
                    </div>
                    <span className={`pill ${c.priority === '高' ? 'pill-risk' : 'pill-warn'}`}>{c.type}</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          {/* 右侧滑出工单详情与排程微调抽屉 */}
          <SlideDrawer
            open={Boolean(selectedJob)}
            onClose={() => setSelectedJob(null)}
            title={selectedJob ? selectedJob.sku_name : '工单详情'}
            subtitle={selectedJob ? `工单 ${selectedJob.mo_id} · ${selectedJob.category} · ${selectedJob.line_code}` : ''}
            headerExtra={
              selectedJob && (
                <span className={`pill ${selectedJob.status === '已排产' ? (selectedJob.on_time ? 'pill-ok' : 'pill-warn') : 'pill-risk'}`}>
                  {selectedJob.status === '已排产' ? (selectedJob.on_time ? '按期排产' : '预计延期') : selectedJob.status}
                </span>
              )
            }
          >
            {selectedJob && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 10 }}>
                  <div style={{ padding: 10, borderRadius: 9, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                    <div style={{ fontSize: 11, color: '#64748b' }}>计划产量</div>
                    <div className="tnum" style={{ fontSize: 16, fontWeight: 700, color: '#0f172a', marginTop: 2 }}>
                      {fmtNum(selectedJob.plan_qty)} 件
                    </div>
                  </div>
                  <div style={{ padding: 10, borderRadius: 9, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                    <div style={{ fontSize: 11, color: '#64748b' }}>预计工时 / 换线</div>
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

                {/* 物料齐套与约束标签 */}
                <div style={{ padding: 12, borderRadius: 10, border: '1px solid #e2e8f0', background: selectedJob.kitting_status === '齐套' ? '#f0fdf4' : '#fef2f2' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                    <strong style={{ fontSize: 12.5, color: selectedJob.kitting_status === '齐套' ? '#166534' : '#b91c1c' }}>
                      物料齐套状态：{selectedJob.kitting_status}
                    </strong>
                    {selectedJob.is_frozen && <span className="pill pill-warn">冻结期已锁</span>}
                  </div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', fontSize: 11.5, color: '#475569' }}>
                    <span>优先级：{selectedJob.priority}</span>
                    {selectedJob.setup_type && <span>· 换线类型：{selectedJob.setup_type}</span>}
                    {selectedJob.used_overtime && <span>· 已用加班产能</span>}
                    {selectedJob.rerouted_from && <span>· 跨线自 {selectedJob.rerouted_from}</span>}
                    {selectedJob.atp_unlocked && <span>· 在途到料解锁</span>}
                    {selectedJob.is_allergen && <span>· 含过敏原需清洗隔离</span>}
                  </div>
                </div>

                {/* 交互式微调表单 */}
                <div style={{ padding: 14, borderRadius: 10, border: '1px solid #e2e8f0', background: '#ffffff' }}>
                  <div style={{ fontSize: 13, fontWeight: 700, color: '#0f172a', marginBottom: 10 }}>快速微调与即时重排</div>
                  {selectedJob.is_frozen ? (
                    <div className="banner banner-warn" style={{ marginBottom: 0 }}>
                      该工单已进入车间冻结期，为避免打乱已领料上线计划，已锁定原位禁止移动。
                    </div>
                  ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                      <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: '#475569' }}>
                        目标产线
                        <select className="ctx-select" value={moveLine} onChange={(e) => setMoveLine(e.target.value)}>
                          {displayedPlan.line_summary.map((ls) => (
                            <option key={ls.line_code} value={ls.line_code}>
                              {ls.line_name}（负荷 {ls.load_pct}%）
                            </option>
                          ))}
                        </select>
                      </label>
                      <label style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: '#475569' }}>
                        目标交期
                        <select className="ctx-select" value={moveDue} onChange={(e) => setMoveDue(e.target.value)}>
                          {dayLabels.map((d) => (
                            <option key={d.date} value={d.date}>
                              {d.label}（{d.date}）
                            </option>
                          ))}
                        </select>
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
                      <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
                        <button className="btn btn-primary" style={{ flex: 1, justifyContent: 'center' }} onClick={() => void handleMoveJob()}>
                          应用微调并重排
                        </button>
                        <button
                          className="btn btn-soft"
                          onClick={() => {
                            const name = selectedJob.sku_name;
                            setSelectedJob(null);
                            askAiWith(`请分析「${name}」这张工单的物料齐套、交期风险和最优调单建议`);
                          }}
                        >
                          问助手建议
                        </button>
                      </div>
                    </div>
                  )}
                </div>
              </div>
            )}
          </SlideDrawer>
        </>
      ) : (
        /* Tab 2: 企业可配置编排层工作台（8 算子 + 剧本 + 生效排产知识库） */
        <div className="grid-12">
          <div className="card col-12">
            <div className="card-head">
              <div>
                <h3 className="card-title">企业排产算子工具库（可插拔启停与参数配置）</h3>
                <div className="card-sub">
                  面向不同工厂工艺与班次规则：企业可自行配置算子开关与参数，无需改代码；硬护栏算子（KB-010）受平台锁定保护
                </div>
              </div>
              <div style={{ display: 'flex', gap: 6 }}>
                <button className="btn btn-sm" onClick={() => setShowRawJson((v) => !v)}>
                  {showRawJson ? '切换中文表单模式' : '专家 JSON 模式'}
                </button>
                <button className="btn btn-primary" onClick={() => void handleRunOrchestration('', '')}>
                  按当前算子配置执行 AI 编排
                </button>
              </div>
            </div>

            <div style={{ overflowX: 'auto' }}>
            <table className="data-table" style={{ minWidth: 820 }}>
              <thead>
                <tr>
                  <th style={{ width: 52 }}>顺序</th>
                  <th style={{ width: 96 }}>阶段</th>
                  <th style={{ width: 230 }}>算子名称与说明</th>
                  <th style={{ width: 88 }}>状态</th>
                  <th style={{ minWidth: 250 }}>可视化参数配置</th>
                  <th style={{ width: 142 }}>操作</th>
                </tr>
              </thead>
              <tbody>
                {(studio?.operators || []).map((op) => {
                  let parsedP: Record<string, unknown> = op.params || {};
                  try {
                    parsedP = JSON.parse(opParamDrafts[op.op_id] || JSON.stringify(op.params || {}));
                  } catch {}
                  return (
                  <tr key={op.op_id}>
                    <td className="tnum" style={{ fontWeight: 700 }}>{op.seq_order}</td>
                    <td>
                      <span className="pill pill-neutral">{op.stage}</span>
                    </td>
                    <td>
                      <div style={{ fontWeight: 700, color: 'var(--ink)', display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
                        {op.is_locked && <LockIcon size={12} />}
                        <span>{op.name}</span>
                        <span className="pill pill-brand">{op.kb_binding}</span>
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 3 }}>{op.description}</div>
                    </td>
                    <td>
                      <span className={`pill ${op.is_enabled ? 'pill-ok' : 'pill-neutral'}`}>
                        {op.is_locked ? '锁定启用' : op.is_enabled ? '已启用' : '已停用'}
                      </span>
                    </td>
                    <td>
                      {!showRawJson && op.op_id === 'op_overtime_policy' ? (
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 5, fontSize: 11.5 }}>
                          <label style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                            <span>每日加班上限(h)：</span>
                            <input
                              type="number"
                              step="0.5"
                              min={0}
                              max={6}
                              className="text-input tnum"
                              style={{ width: 64, padding: '2px 6px' }}
                              value={Number(parsedP.daily_ot_cap_h ?? 2)}
                              onChange={(e) => patchOpVisualParam(op, { daily_ot_cap_h: Number(e.target.value) })}
                            />
                          </label>
                          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                            <span style={{ color: 'var(--muted)' }}>禁加班产线：</span>
                            {['L1', 'L2', 'L3', 'L4', 'L5', 'L6'].map((lc) => {
                              const banned = Array.isArray(parsedP.banned_lines) ? (parsedP.banned_lines as string[]) : [];
                              const checked = banned.includes(lc);
                              return (
                                <label key={lc} style={{ display: 'inline-flex', alignItems: 'center', gap: 2, cursor: 'pointer' }}>
                                  <input
                                    type="checkbox"
                                    checked={checked}
                                    onChange={() => {
                                      const next = checked ? banned.filter((x) => x !== lc) : [...banned, lc];
                                      patchOpVisualParam(op, { banned_lines: next });
                                    }}
                                  />
                                  {lc}
                                </label>
                              );
                            })}
                          </div>
                        </div>
                      ) : !showRawJson && op.op_id === 'op_allergen_cip' ? (
                        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', fontSize: 11.5 }}>
                          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                            CIP时长(分)：
                            <input
                              type="number"
                              step="5"
                              min={15}
                              max={180}
                              className="text-input tnum"
                              style={{ width: 64, padding: '2px 6px' }}
                              value={Number(parsedP.cip_duration_min ?? 45)}
                              onChange={(e) => patchOpVisualParam(op, { cip_duration_min: Number(e.target.value) })}
                            />
                          </label>
                          <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, cursor: 'pointer' }}>
                            <input
                              type="checkbox"
                              checked={Boolean(parsedP.push_to_end ?? true)}
                              onChange={(e) => patchOpVisualParam(op, { push_to_end: e.target.checked })}
                            />
                            过敏原尾排隔离
                          </label>
                        </div>
                      ) : !showRawJson && op.op_id === 'op_maintenance_buffer' ? (
                        <div style={{ display: 'flex', gap: 8, alignItems: 'center', fontSize: 11.5 }}>
                          <span>单线保养缓冲(h)：</span>
                          <input
                            type="number"
                            step="0.5"
                            min={0}
                            max={12}
                            className="text-input tnum"
                            style={{ width: 68, padding: '2px 6px' }}
                            value={Number(parsedP.buffer_hours_per_line ?? 2)}
                            onChange={(e) => patchOpVisualParam(op, { buffer_hours_per_line: Number(e.target.value) })}
                          />
                        </div>
                      ) : (
                        <input
                          type="text"
                          className="text-input"
                          style={{ width: '100%', minWidth: 200, fontFamily: 'monospace', fontSize: 11.5 }}
                          value={opParamDrafts[op.op_id] ?? JSON.stringify(op.params)}
                          onChange={(e) =>
                            setOpParamDrafts((prev) => ({ ...prev, [op.op_id]: e.target.value }))
                          }
                        />
                      )}
                    </td>
                    <td>
                      <div style={{ display: 'flex', gap: 6 }}>
                        <button
                          className={`btn btn-sm ${op.is_enabled ? '' : 'btn-soft'}`}
                          disabled={op.is_locked}
                          onClick={() => void handleToggleOperator(op)}
                        >
                          {op.is_locked ? '硬护栏' : op.is_enabled ? '停用' : '启用'}
                        </button>
                        <button className="btn btn-sm btn-primary" onClick={() => void handleSaveOperatorParams(op)}>
                          保存参数
                        </button>
                      </div>
                    </td>
                  </tr>
                  );
                })}
              </tbody>
            </table>
            </div>
          </div>

          {/* 排产剧本库 */}
          <div className="card col-7">
            <div className="card-head">
              <div>
                <h3 className="card-title">企业排产剧本库（内置模板 + 自定义沉淀）</h3>
                <div className="card-sub">一键套用不同经营场景的算子组合，也可把当前调优好的算子保存为新剧本</div>
              </div>
            </div>

            <div className="list-stack" style={{ marginBottom: 14 }}>
              {(studio?.playbooks || []).map((pb) => (
                <div key={pb.playbook_id} className="list-item">
                  <div>
                    <div style={{ fontWeight: 700, color: 'var(--ink)', display: 'flex', alignItems: 'center', gap: 6 }}>
                      <span>{pb.name}</span>
                      <span className={`pill ${pb.is_builtin ? 'pill-brand' : 'pill-ok'}`}>
                        {pb.is_builtin ? '系统模板' : '企业自定义'}
                      </span>
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 3 }}>{pb.description}</div>
                  </div>
                  <button
                    className="btn btn-sm btn-soft"
                    onClick={() => {
                      setPlaybookId(pb.playbook_id);
                      void handleRunOrchestration(pb.playbook_id, '');
                    }}
                  >
                    套用并编排
                  </button>
                </div>
              ))}
            </div>

            <div style={{ background: 'var(--surface-alt)', border: '1px solid var(--line-soft)', borderRadius: 10, padding: 12 }}>
              <div style={{ fontWeight: 700, fontSize: 12.5, marginBottom: 8 }}>将当前算子配置保存为新剧本</div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <input
                  type="text"
                  className="text-input"
                  style={{ width: 200, background: '#fff' }}
                  placeholder="新剧本名称（如：年货礼盒冲刺剧本）"
                  value={newPbName}
                  onChange={(e) => setNewPbName(e.target.value)}
                />
                <input
                  type="text"
                  className="text-input"
                  style={{ flex: 1, minWidth: 180, background: '#fff' }}
                  placeholder="适用场景说明"
                  value={newPbDesc}
                  onChange={(e) => setNewPbDesc(e.target.value)}
                />
                <button className="btn btn-primary" onClick={() => void handleSavePlaybook()}>
                  保存为企业剧本
                </button>
              </div>
            </div>
          </div>

          {/* 生效排产知识库规则 */}
          <div className="card col-5">
            <div className="card-head">
              <div>
                <h3 className="card-title">AI 编排生效知识库（{studio?.active_aps_kb_rules.length ?? 0} 条）</h3>
                <div className="card-sub">每次 AI 编排排产前自动检索并编译以下规则</div>
              </div>
            </div>
            <div className="list-stack">
              {(studio?.active_aps_kb_rules || []).map((r) => (
                <div key={r.rule_id} className="list-item" style={{ alignItems: 'flex-start' }}>
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 12.5, color: 'var(--ink)' }}>
                      <span className="pill pill-brand" style={{ marginRight: 6 }}>{r.rule_id}</span>
                      {r.description}
                    </div>
                    <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 4 }}>{r.action}</div>
                    <div style={{ fontSize: 11, color: 'var(--faint)', marginTop: 3 }}>
                      来源：{r.source} · 命中 {r.hit_count} 次
                    </div>
                  </div>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
