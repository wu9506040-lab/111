import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiGet, apiPost, apiPut, fmtNum } from '../api/client';
import { LockIcon } from '../components/Icons';
import { SlideDrawer } from '../components/SlideDrawer';
import { useAppContext } from '../store/AppContext';
import { downloadCsv } from '../utils/csv';

interface DayLabel {
  label: string;
  date: string;
  is_weekend: boolean;
}

interface ApsJob {
  mo_id: string;
  sku_id: string;
  sku_name: string;
  line_code: string;
  line_name: string;
  plan_qty: number;
  plan_hours: number;
  setup_hours: number;
  setup_type?: string;
  is_frozen: boolean;
  locked?: boolean;
  start_day: number | null;
  start_hour: number;
  axis_hours_per_day?: number;
  axis_start_hour: number | null;
  axis_end_hour?: number | null;
  duration_hours: number;
  start_date: string;
  end_date?: string;
  due_date: string;
  due_hour: number;
  due_margin_hours?: number | null;
  kitting_status: string;
  shortage_detail: string;
  on_time: boolean;
  status: string;
  allowed_lines: string[];
  changeover_rule?: string;
  reason?: string;
  is_sandbox_new?: boolean;
  is_sandbox_modified?: boolean;
  sandbox_note?: string;
  check_status?: 'green' | 'red' | 'yellow_override';
  check_issues?: string[];
  replenish_warning?: string;
  override_reason?: string;
  overtime_hours_added?: number;
}

interface LineLoad {
  line_code: string;
  line_name: string;
  load_pct: number;
  scheduled_hours: number;
  available_hours: number;
  job_count: number;
}

interface TimelineBlock {
  id?: number;
  line_code: string;
  start_date?: string;
  start_hour: number;
  hours: number;
  type: string;
  label: string;
  rule?: string;
  mo_id?: string;
  sku_name?: string;
}

interface LineCapacityItem {
  line_code: string;
  line_name: string;
  factory_code: string;
  category: string;
  hours_per_day: number;
  workdays_per_wk: number;
  net_rate: number;
  daily_capacity_cases: number;
}

interface DonorCandidate {
  mo_id: string;
  sku_id: string;
  sku_name: string;
  line_name: string;
  due_date: string;
  plan_qty: number;
}

interface TrafficMeta {
  check_status: 'green' | 'red' | 'yellow_override';
  check_issues: string[];
  replenish_warning: string;
  override_reason: string;
  donor_candidates: DonorCandidate[];
}

interface DispatchRow {
  mo_id: string;
  factory_code: string;
  workshop_name: string;
  line_code: string;
  line_name: string;
  start_date: string;
  due_date: string;
  sku_id: string;
  sku_name: string;
  plan_qty: number;
  plan_hours: number;
  is_frozen: boolean;
  check_status: string;
}

interface PickingRow {
  mo_id: string;
  line_name: string;
  start_date: string;
  sku_id: string;
  sku_name: string;
  material_id: string;
  material_name: string;
  required_qty: number;
  unit: string;
  on_hand: number;
  status: string;
}

interface DispatchSheetData {
  factory: string;
  target_date: string;
  available_dates: string[];
  summary: {
    total_orders: number;
    total_qty: number;
    total_hours: number;
    total_materials: number;
  };
  dispatch_rows: DispatchRow[];
  picking_rows: PickingRow[];
}

interface AiRecommendation {
  id: string;
  tag: string;
  level: string;
  title: string;
  impact: string;
  scenario_prompt: string;
}

interface BomEtaEntry {
  material_id: string;
  material_name: string;
  in_transit: number;
  eta_date: string;
  unit: string;
  status: string;
}

interface ApsPlan {
  plan_id: string;
  items: ApsJob[];
  line_summary: LineLoad[];
  cleaning_blocks?: TimelineBlock[];
  maint_blocks?: TimelineBlock[];
  otd_pct: number;
  total_jobs: number;
  late_jobs: number;
  shortage_jobs?: number;
  overflow_jobs?: number;
  load_pct: number;
  setup_hours: number;
  cip_hours?: number;
}

interface ApsOverviewV3 {
  plan_week: string;
  start_date: string;
  horizon_days: number;
  freeze_days: number;
  shadow_mode: boolean;
  selected_plan_id: string;
  day_labels: DayLabel[];
  active_plan: ApsPlan;
  ai_recommendations: AiRecommendation[];
  bom_eta_map: Record<string, BomEtaEntry[]>;
  traffic_meta?: Record<string, TrafficMeta>;
  line_capacities?: LineCapacityItem[];
}

interface MesSyncResult {
  mode: 'shadow' | 'live';
  synced: boolean;
  batch_no: string;
  frozen_count: number;
  message: string;
}

type JobTone = 'locked' | 'normal' | 'late' | 'shortage' | 'sim';

const HORIZON_DAYS = 14;
const LANE_ROW_PAD = 8;
const LANE_ITEM_H = 34;
const LANE_ROW_GAP = 6;
const LANE_ROW_STRIDE = LANE_ITEM_H + LANE_ROW_GAP;
const LANE_GAP_PCT = 0.35;
const CIP_INNER_GAP_PCT = 0.22;
const MAX_NUDGE_PCT = 1.6;

interface PlacedBlock {
  key: string;
  kind: 'maint' | 'cip' | 'job';
  leftPct: number;
  widthPct: number;
  subLane: number;
  maint?: TimelineBlock;
  cip?: TimelineBlock;
  job?: ApsJob;
}

interface LaneLayoutResult {
  blocks: PlacedBlock[];
  subLaneCount: number;
  trackHeight: number;
}

/**
 * 严格非重叠泳道布局引擎：
 * 1) 按真实比例坐标 [axis_start_hour, axis_end_hour] 计算每个块；
 * 2) 换线/CIP 作为前置独立紧凑胶囊紧贴关联工单左侧（绝不压盖工单正文）；
 * 3) 同泳道严格满足 next.left >= prev.right + gap，极端密集时自动分配子行并自适应增高，保证 0px 重叠。
 */
function layoutLaneItems(
  jobs: ApsJob[],
  cips: TimelineBlock[],
  maints: TimelineBlock[],
  totalAxisH: number,
): LaneLayoutResult {
  const safeAxis = Math.max(1, totalAxisH);
  const toPct = (h: number) => Math.max(0, Math.min(100, (h / safeAxis) * 100));

  const cipByMo = new Map<string, TimelineBlock>();
  const orphanCips: TimelineBlock[] = [];
  const jobMoSet = new Set(jobs.map((j) => j.mo_id));
  cips.forEach((cb) => {
    if (cb.mo_id && jobMoSet.has(cb.mo_id) && !cipByMo.has(cb.mo_id)) {
      cipByMo.set(cb.mo_id, cb);
    } else {
      orphanCips.push(cb);
    }
  });

  type Unit =
    | { kind: 'maint'; desiredLeft: number; width: number; maint: TimelineBlock; key: string }
    | { kind: 'orphanCip'; desiredLeft: number; width: number; cip: TimelineBlock; key: string }
    | {
        kind: 'job';
        desiredLeft: number;
        totalWidth: number;
        cipWidth: number;
        jobWidth: number;
        cip?: TimelineBlock;
        job: ApsJob;
        key: string;
      };

  const units: Unit[] = [];

  maints.forEach((mb, idx) => {
    const startPct = toPct(mb.start_hour);
    const rawW = (Math.max(1, mb.hours) / safeAxis) * 100;
    const width = Math.max(2.6, Math.min(100 - startPct, rawW));
    units.push({ kind: 'maint', desiredLeft: startPct, width, maint: mb, key: `m-${idx}` });
  });

  orphanCips.forEach((cb, idx) => {
    const startPct = toPct(cb.start_hour);
    const width = cb.type === 'cip' ? 2.1 : 1.45;
    units.push({ kind: 'orphanCip', desiredLeft: startPct, width, cip: cb, key: `oc-${idx}` });
  });

  jobs.forEach((job) => {
    const startH = job.axis_start_hour ?? 0;
    const endH =
      job.axis_end_hour !== null && job.axis_end_hour !== undefined && job.axis_end_hour > startH
        ? job.axis_end_hour
        : startH + Math.max(2, job.duration_hours || job.plan_hours || 4);
    const jobStartPct = toPct(startH);
    const jobEndPct = toPct(endH);
    const cip = cipByMo.get(job.mo_id);

    if (cip) {
      const cipW = cip.type === 'cip' ? 2.1 : 1.45;
      const cipStartPct = Math.min(jobStartPct, toPct(cip.start_hour));
      const desiredJobLeft = cipStartPct + cipW + CIP_INNER_GAP_PCT;
      const rawJobW = Math.max(3.2, jobEndPct - desiredJobLeft);
      const totalWidth = cipW + CIP_INNER_GAP_PCT + rawJobW;
      units.push({
        kind: 'job',
        desiredLeft: cipStartPct,
        totalWidth,
        cipWidth: cipW,
        jobWidth: rawJobW,
        cip,
        job,
        key: job.mo_id,
      });
    } else {
      const rawJobW = Math.max(3.2, jobEndPct - jobStartPct);
      units.push({
        kind: 'job',
        desiredLeft: jobStartPct,
        totalWidth: rawJobW,
        cipWidth: 0,
        jobWidth: rawJobW,
        job,
        key: job.mo_id,
      });
    }
  });

  units.sort((a, b) => {
    if (Math.abs(a.desiredLeft - b.desiredLeft) > 0.01) return a.desiredLeft - b.desiredLeft;
    const rank = (k: Unit['kind']) => (k === 'maint' ? 0 : k === 'orphanCip' ? 1 : 2);
    return rank(a.kind) - rank(b.kind);
  });

  const subLaneEnds: number[] = [-LANE_GAP_PCT];
  const blocks: PlacedBlock[] = [];

  for (const u of units) {
    const unitW = u.kind === 'job' ? u.totalWidth : u.width;
    let chosenLane = -1;
    let placedLeft = u.desiredLeft;

    for (let li = 0; li < subLaneEnds.length; li += 1) {
      const minAllowed = subLaneEnds[li] + LANE_GAP_PCT;
      if (u.desiredLeft >= minAllowed) {
        chosenLane = li;
        placedLeft = u.desiredLeft;
        break;
      }
      if (minAllowed - u.desiredLeft <= MAX_NUDGE_PCT && minAllowed + unitW <= 99.8) {
        chosenLane = li;
        placedLeft = minAllowed;
        break;
      }
    }

    if (chosenLane === -1) {
      chosenLane = subLaneEnds.length;
      subLaneEnds.push(-LANE_GAP_PCT);
      placedLeft = Math.max(0, u.desiredLeft);
    }

    // 边界保护：确保不超过 99.8% 右边界，且绝不向左侵入同子行前一块
    const minLaneLeft = Math.max(0, subLaneEnds[chosenLane] + LANE_GAP_PCT);
    placedLeft = Math.max(minLaneLeft, placedLeft);
    const maxAvailW = Math.max(1.4, 99.8 - placedLeft);

    if (u.kind === 'maint') {
      const w = Math.min(u.width, maxAvailW);
      blocks.push({ key: u.key, kind: 'maint', leftPct: placedLeft, widthPct: w, subLane: chosenLane, maint: u.maint });
      subLaneEnds[chosenLane] = placedLeft + w;
    } else if (u.kind === 'orphanCip') {
      const w = Math.min(u.width, maxAvailW);
      blocks.push({ key: u.key, kind: 'cip', leftPct: placedLeft, widthPct: w, subLane: chosenLane, cip: u.cip });
      subLaneEnds[chosenLane] = placedLeft + w;
    } else if (u.cip) {
      const cipW = Math.min(u.cipWidth, maxAvailW * 0.4);
      const jobLeft = placedLeft + cipW + CIP_INNER_GAP_PCT;
      const jobW = Math.max(1.8, Math.min(u.jobWidth, 99.8 - jobLeft));
      blocks.push({
        key: `cip-${u.job.mo_id}`,
        kind: 'cip',
        leftPct: placedLeft,
        widthPct: cipW,
        subLane: chosenLane,
        cip: u.cip,
      });
      blocks.push({
        key: u.job.mo_id,
        kind: 'job',
        leftPct: jobLeft,
        widthPct: jobW,
        subLane: chosenLane,
        job: u.job,
      });
      subLaneEnds[chosenLane] = jobLeft + jobW;
    } else {
      const jobW = Math.max(1.8, Math.min(u.jobWidth, maxAvailW));
      blocks.push({
        key: u.job.mo_id,
        kind: 'job',
        leftPct: placedLeft,
        widthPct: jobW,
        subLane: chosenLane,
        job: u.job,
      });
      subLaneEnds[chosenLane] = placedLeft + jobW;
    }
  }

  const subLaneCount = Math.max(1, subLaneEnds.length);
  const trackHeight = Math.max(
    54,
    LANE_ROW_PAD * 2 + subLaneCount * LANE_ITEM_H + (subLaneCount - 1) * LANE_ROW_GAP,
  );
  return { blocks, subLaneCount, trackHeight };
}

function isJobInFreezeZone(job: ApsJob, freezeDays: number): boolean {
  if (job.is_frozen || job.locked) return true;
  if (job.start_day !== null && job.start_day < freezeDays) return true;
  return false;
}

function getJobTone(job: ApsJob, freezeDays: number, simChanged: boolean): JobTone {
  if (isJobInFreezeZone(job, freezeDays)) return 'locked';
  if (simChanged) return 'sim';
  if (job.status === '缺料待排' || job.kitting_status === '缺料') return 'shortage';
  if (job.status === '排不下' || job.on_time === false) return 'late';
  return 'normal';
}

function toneLabel(tone: JobTone): string {
  if (tone === 'locked') return '冻结锁定';
  if (tone === 'sim') return '推演草稿';
  if (tone === 'shortage') return '缺料拦截';
  if (tone === 'late') return '预计延期';
  return '正常排产';
}

function tonePill(tone: JobTone): string {
  if (tone === 'locked') return 'pill pill-lock';
  if (tone === 'sim') return 'pill pill-sim';
  if (tone === 'shortage') return 'pill pill-warn';
  if (tone === 'late') return 'pill pill-risk';
  return 'pill pill-ok';
}

export default function ApsPage() {
  const navigate = useNavigate();
  const {
    factory, refreshTick, refreshAll, currentUser, pushToast,
    simState, openGlobalSim, runGlobalSimEvent, applySimApsOverride,
  } = useAppContext();

  const [data, setData] = useState<ApsOverviewV3 | null>(null);
  const [loading, setLoading] = useState<boolean>(true);
  const [recomputing, setRecomputing] = useState<boolean>(false);
  const [syncingMes, setSyncingMes] = useState<boolean>(false);
  const [mesNotice, setMesNotice] = useState<MesSyncResult | null>(null);

  const [search, setSearch] = useState<string>('');
  const [onlyAbnormal, setOnlyAbnormal] = useState<boolean>(false);
  const [selectedMoId, setSelectedMoId] = useState<string | null>(null);
  const [editLine, setEditLine] = useState<string>('');
  const [editDueDate, setEditDueDate] = useState<string>('');
  const [savingMove, setSavingMove] = useState<boolean>(false);
  const [runningRecId, setRunningRecId] = useState<string>('');

  // 阶段二三向调节 & 4大干预 & 阶段三车间派工领料单状态
  const [capDrawerOpen, setCapDrawerOpen] = useState<boolean>(false);
  const [capDraft, setCapDraft] = useState<Record<string, string>>({});
  const [savingCapLine, setSavingCapLine] = useState<string>('');
  const [editingMaint, setEditingMaint] = useState<TimelineBlock | null>(null);
  const [maintDate, setMaintDate] = useState<string>('');
  const [maintHours, setMaintHours] = useState<number>(4);
  const [savingMaint, setSavingMaint] = useState<boolean>(false);

  const [intervening, setIntervening] = useState<string>('');
  const [expEta, setExpEta] = useState<string>('2026-12-09');
  const [donorMo, setDonorMo] = useState<string>('');
  const [altMatId, setAltMatId] = useState<string>('M-003');
  const [splitQty, setSplitQty] = useState<number>(0);
  const [overrideReason, setOverrideReason] = useState<string>('');

  const [dispatchOpen, setDispatchOpen] = useState<boolean>(false);
  const [dispatchDate, setDispatchDate] = useState<string>('all');
  const [dispatchTab, setDispatchTab] = useState<'dispatch' | 'picking'>('dispatch');
  const [dispatchData, setDispatchData] = useState<DispatchSheetData | null>(null);
  const [dispatchLoading, setDispatchLoading] = useState<boolean>(false);

  const loadOverview = useCallback(() => {
    let alive = true;
    setLoading(true);
    apiGet<ApsOverviewV3>('/aps/overview', { factory, horizon_days: HORIZON_DAYS })
      .then((res) => {
        if (alive) setData(res);
      })
      .catch((e: unknown) => {
        if (alive) pushToast('err', `智能排产加载失败：${e instanceof Error ? e.message : '未知错误'}`);
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => { alive = false; };
  }, [factory, pushToast]);

  useEffect(() => {
    return loadOverview();
  }, [loadOverview, refreshTick]);

  const plan = data?.active_plan;
  const freezeDays = data?.freeze_days ?? 3;
  const horizonDays = data?.horizon_days ?? HORIZON_DAYS;
  const dayLabels = useMemo(() => (data?.day_labels ?? []).slice(0, horizonDays), [data, horizonDays]);

  const activeSim = simState.active && simState.result && !simState.result.needs_clarification ? simState.result : null;
  const sandboxItems = useMemo<ApsJob[] | null>(() => {
    const raw = (simState.apsDraftEdited?.items ?? activeSim?.aps_draft?.items) as unknown;
    return Array.isArray(raw) && raw.length > 0 ? (raw as ApsJob[]) : null;
  }, [simState.apsDraftEdited, activeSim]);
  const sandboxLineSummary = useMemo<LineLoad[] | null>(() => {
    const raw = (simState.apsDraftEdited?.line_summary ?? activeSim?.aps_draft?.line_summary) as unknown;
    return Array.isArray(raw) && raw.length > 0 ? (raw as LineLoad[]) : null;
  }, [simState.apsDraftEdited, activeSim]);
  const isSandboxMode = Boolean(activeSim && sandboxItems);

  const lines = useMemo(() => sandboxLineSummary ?? plan?.line_summary ?? [], [sandboxLineSummary, plan]);
  const allJobs = useMemo(() => sandboxItems ?? plan?.items ?? [], [sandboxItems, plan]);
  const cleaningBlocks = useMemo(() => plan?.cleaning_blocks ?? [], [plan]);
  const maintBlocks = useMemo(() => {
    const base = plan?.maint_blocks ?? [];
    if (!activeSim || !Array.isArray(activeSim.maint_blocks) || !activeSim.maint_blocks.length) return base;
    const hpd = allJobs[0]?.axis_hours_per_day || 8;
    const startIso = data?.start_date || '2026-12-07';
    const extra: TimelineBlock[] = activeSim.maint_blocks.map((mb) => {
      const sd = String(mb.start_date || startIso).slice(0, 10);
      const dayDiff = Math.max(
        0,
        Math.min(
          horizonDays - 1,
          Math.round((Date.parse(sd) - Date.parse(startIso)) / 86400000),
        ),
      );
      return {
        line_code: String(mb.line_code || ''),
        start_hour: dayDiff * hpd,
        hours: Number(mb.hours || 4),
        type: 'maint',
        label: String(mb.label || '沙箱停机检修'),
      };
    });
    return [...base, ...extra];
  }, [plan, activeSim, allJobs, data?.start_date, horizonDays]);

  // 检测推演态中发生变动的工单（含后端 is_sandbox_new / is_sandbox_modified 标记）
  const simChangedIds = useMemo(() => {
    const set = new Set<string>();
    if (!activeSim) return set;
    allJobs.forEach((j) => {
      if (j.is_sandbox_new || j.is_sandbox_modified) set.add(j.mo_id);
    });
    return set;
  }, [activeSim, allJobs]);

  const visibleJobs = useMemo(() => {
    const kw = search.trim().toLowerCase();
    return allJobs.filter((j) => {
      if (onlyAbnormal) {
        const abn = j.status === '缺料待排' || j.status === '排不下' || j.kitting_status === '缺料' || j.on_time === false;
        if (!abn) return false;
      }
      if (!kw) return true;
      return `${j.mo_id}${j.sku_id}${j.sku_name}${j.line_name}`.toLowerCase().includes(kw);
    });
  }, [allJobs, onlyAbnormal, search]);

  const selectedJob = useMemo(
    () => (selectedMoId ? allJobs.find((j) => j.mo_id === selectedMoId) ?? null : null),
    [allJobs, selectedMoId],
  );

  useEffect(() => {
    if (!selectedJob) return;
    setEditLine(selectedJob.line_code);
    setEditDueDate(selectedJob.due_date);
    setSplitQty(Math.max(100, Math.round(selectedJob.plan_qty * 0.6)));
    const donors = data?.traffic_meta?.[selectedJob.mo_id]?.donor_candidates ?? [];
    setDonorMo(donors[0]?.mo_id || '');
    setOverrideReason('');
  }, [selectedJob, data?.traffic_meta]);

  useEffect(() => {
    if (!data?.line_capacities) return;
    const next: Record<string, string> = {};
    data.line_capacities.forEach((lc) => {
      next[lc.line_code] = String(Math.round(lc.daily_capacity_cases));
    });
    setCapDraft(next);
  }, [data?.line_capacities]);

  const loadDispatchSheet = useCallback((dateVal: string) => {
    setDispatchLoading(true);
    apiGet<DispatchSheetData>('/aps/dispatch-sheet', { factory, target_date: dateVal })
      .then((res) => setDispatchData(res))
      .catch((e: unknown) => pushToast('err', `派工领料单加载失败：${e instanceof Error ? e.message : '未知错误'}`))
      .finally(() => setDispatchLoading(false));
  }, [factory, pushToast]);

  async function handleSaveLineCapacity(lineCode: string) {
    const val = Number(capDraft[lineCode]);
    if (!Number.isFinite(val) || val <= 0) {
      pushToast('warn', '请输入有效的日产能箱数');
      return;
    }
    setSavingCapLine(lineCode);
    try {
      const res = await apiPut<{ old_daily_capacity: number; new_daily_capacity: number; overview: ApsOverviewV3 }>(
        `/aps/lines/${lineCode}/capacity`,
        { daily_capacity_cases: val, factory, actor: currentUser.display_name },
      );
      setData(res.overview);
      refreshAll();
      pushToast('ok', `${lineCode} 日产能已调整：${fmtNum(res.old_daily_capacity, 0)} → ${fmtNum(res.new_daily_capacity, 0)} 箱/天，甘特图工单条宽与 OTD 已重算`);
    } catch (e: unknown) {
      pushToast('err', `日产能更新失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setSavingCapLine('');
    }
  }

  async function handleSaveMaint() {
    if (!editingMaint || !editingMaint.id) {
      setEditingMaint(null);
      return;
    }
    setSavingMaint(true);
    try {
      const res = await apiPut<{ overview: ApsOverviewV3 }>(`/aps/downtime/${editingMaint.id}`, {
        start_date: maintDate,
        impact_h: maintHours,
        factory,
        actor: currentUser.display_name,
      });
      setData(res.overview);
      setEditingMaint(null);
      refreshAll();
      pushToast('ok', `检修窗口已调整至 ${maintDate}（${maintHours}h），产线可用工时与甘特图已刷新`);
    } catch (e: unknown) {
      pushToast('err', `检修窗口调整失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setSavingMaint(false);
    }
  }

  async function handleIntervene(
    action: 'expedite_po' | 'borrow_shared_material' | 'use_alternate' | 'split_or_overtime' | 'yellow_override',
    extra?: { overtime_hours?: number; split_qty?: number },
  ) {
    if (!selectedJob) return;
    setIntervening(action);
    try {
      const res = await apiPost<{ receipt: string; overview: ApsOverviewV3 }>(
        `/aps/work-orders/${selectedJob.mo_id}/intervene`,
        {
          action,
          new_eta_date: expEta,
          donor_mo_id: donorMo,
          material_id: altMatId,
          split_qty: extra?.split_qty ?? 0,
          overtime_hours: extra?.overtime_hours ?? 0,
          reason: overrideReason,
          factory,
          actor: currentUser.display_name,
        },
      );
      setData(res.overview);
      refreshAll();
      pushToast('ok', `人工干预已生效并写入审计日志（回执 ${res.receipt}）`);
    } catch (e: unknown) {
      pushToast('err', `干预执行失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setIntervening('');
    }
  }

  function handleExportDispatchCsv() {
    if (!dispatchData) return;
    const stamp = new Date().toISOString().slice(0, 10);
    if (dispatchTab === 'dispatch') {
      const rows: (string | number)[][] = [
        ['车间', '产线', '排产日期', '承诺交期', '工单号', 'SKU编码', '商品名称', '计划量(箱)', '工时(h)', '校验状态'],
        ...dispatchData.dispatch_rows.map((r) => [
          r.workshop_name, r.line_name, r.start_date, r.due_date, r.mo_id, r.sku_id, r.sku_name, r.plan_qty, r.plan_hours, r.check_status,
        ]),
      ];
      downloadCsv(rows, `车间生产派工指令单-${dispatchDate}-${stamp}.csv`);
    } else {
      const rows: (string | number)[][] = [
        ['排产日期', '产线', '工单号', 'SKU编码', '商品名称', '物料编码', '物料名称', '需领用量', '单位', '当前在库', '库存状态'],
        ...dispatchData.picking_rows.map((r) => [
          r.start_date, r.line_name, r.mo_id, r.sku_id, r.sku_name, r.material_id, r.material_name, r.required_qty, r.unit, r.on_hand, r.status,
        ]),
      ];
      downloadCsv(rows, `仓库领料清单-${dispatchDate}-${stamp}.csv`);
    }
    pushToast('ok', '已导出车间派工 / 仓库领料 CSV');
  }

  const bottleneckLine = useMemo(() => {
    if (!lines.length) return null;
    return lines.reduce((best, cur) => (cur.load_pct > best.load_pct ? cur : best), lines[0]);
  }, [lines]);

  const shortageJobs = useMemo(
    () => allJobs.filter((j) => j.status === '缺料待排' || j.kitting_status === '缺料'),
    [allJobs],
  );

  const abnormalPool = useMemo(
    () => allJobs.filter((j) => j.status === '缺料待排' || j.status === '排不下' || j.kitting_status === '缺料' || j.on_time === false),
    [allJobs],
  );

  const totalSetupAndCip = useMemo(() => {
    const s = Number(plan?.setup_hours ?? 0);
    const c = Number(plan?.cip_hours ?? 0);
    return Number((s + c).toFixed(1));
  }, [plan]);

  const flexDayOptions = useMemo(() => dayLabels.slice(freezeDays), [dayLabels, freezeDays]);

  function handleSelectJob(job: ApsJob) {
    setSelectedMoId(job.mo_id);
    if (isJobInFreezeZone(job, freezeDays)) {
      pushToast('warn', `🔒 ${job.mo_id}（${job.sku_name}）处于前 ${freezeDays} 天硬冻结区，禁止直接改排；如需紧急插单请走全站平行推演。`);
    }
  }

  async function handleRecompute() {
    setRecomputing(true);
    try {
      const updated = await apiPost<ApsOverviewV3>('/aps/recompute', {
        factory,
        horizon_days: HORIZON_DAYS,
        actor: currentUser.display_name,
      });
      setData(updated);
      pushToast('ok', `14 天最优排程重算完成：OTD ${updated.active_plan.otd_pct}%，前 ${updated.freeze_days} 天冻结区已锁定保护`);
    } catch (e: unknown) {
      pushToast('err', `重算排程失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setRecomputing(false);
    }
  }

  function handleExportFrozenCsv() {
    const frozenJobs = allJobs.filter((j) => isJobInFreezeZone(j, freezeDays) && j.kitting_status !== '缺料');
    const stamp = new Date().toISOString().slice(0, 10);
    const rows: (string | number)[][] = [
      ['工单号', 'SKU编码', '商品名称', '产线', '计划产量(箱)', '计划工时(h)', '换线/CIP(h)', '排产开始日', '交期', '齐套状态', '冻结区标识'],
      ...frozenJobs.map((j) => [
        j.mo_id, j.sku_id, j.sku_name, j.line_name, j.plan_qty, j.plan_hours,
        j.setup_hours, j.start_date || '—', j.due_date, j.kitting_status, `D1-D${freezeDays}硬冻结`,
      ]),
    ];
    downloadCsv(rows, `冻结期车间派工单-D1至D${freezeDays}-${stamp}.csv`);
    pushToast('ok', `已导出 ${frozenJobs.length} 笔前 ${freezeDays} 天冻结期已齐套派工单 (CSV)`);
  }

  async function handleSyncMes() {
    setSyncingMes(true);
    try {
      const res = await apiPost<MesSyncResult>('/aps/sync-mes', {
        factory,
        horizon_days: HORIZON_DAYS,
        actor: currentUser.display_name,
      });
      setMesNotice(res);
      pushToast(res.mode === 'shadow' ? 'warn' : 'ok', res.message);
    } catch (e: unknown) {
      pushToast('err', `同步下发 MES 失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setSyncingMes(false);
    }
  }

  async function handleSaveMove() {
    if (!selectedJob) return;
    if (isJobInFreezeZone(selectedJob, freezeDays)) {
      pushToast('warn', '冻结期工单不可直接移动，请使用全站平行推演进行紧急插单评估');
      return;
    }
    setSavingMove(true);
    try {
      if (isSandboxMode) {
        const res = await applySimApsOverride({
          mo_id: selectedJob.mo_id,
          line_code: editLine,
          start_date: editDueDate,
          due_date: editDueDate,
        });
        if (res) {
          setSelectedMoId(null);
          pushToast('ok', `沙箱态已原地重排 ${selectedJob.mo_id} → ${editLine} · ${editDueDate}（交付率 ${res.diff.new_otd}%，未修改正式版）`);
        }
        return;
      }
      await apiPost(`/aps/work-orders/${selectedJob.mo_id}/move`, {
        new_line_code: editLine,
        new_due_date: editDueDate,
        actor: currentUser.display_name,
      });
      pushToast('ok', `已调整 ${selectedJob.mo_id} 至 ${editLine} · 交期 ${editDueDate}，正在刷新 14 天甘特图`);
      const refreshed = await apiGet<ApsOverviewV3>('/aps/overview', { factory, horizon_days: HORIZON_DAYS });
      setData(refreshed);
    } catch (e: unknown) {
      pushToast('err', `改线/移日失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setSavingMove(false);
    }
  }

  async function handleTriggerSim(prompt: string, recId?: string) {
    if (recId) setRunningRecId(recId);
    openGlobalSim();
    try {
      const res = await runGlobalSimEvent(prompt);
      if (res) {
        pushToast('ok', '已拉起橙色全站平行推演态，可实时对比 OTD、瓶颈负荷与变更单影响');
      }
    } finally {
      if (recId) setRunningRecId('');
    }
  }

  if (loading && !data) {
    return <div className="empty-state"><div>正在求解 14 天有限产能双区车间甘特图…</div></div>;
  }

  const freezePct = (freezeDays / horizonDays) * 100;

  return (
    <div className="v3-aps">
      {/* 顶部版本与主操作栏 */}
      <div className="v3-aps-topbar">
        <div className="v3-aps-meta">
          <span className="v3-version-pill">排产计划：{data?.selected_plan_id || '方案A'}</span>
          <span className="v3-freeze-pill">
            <LockIcon size={12} /> 前 {freezeDays} 天硬冻结区保护 (D1–D{freezeDays})
          </span>
          <span className="v3-window-chip">{data?.plan_week || '14天滚动窗口'}</span>
          {data?.shadow_mode && (
            <span className="v3-shadow-pill" title="治理中心已开启 Shadow Mode，下发 MES 仅留存影子快照">
              Shadow Mode 影子试运行中
            </span>
          )}
        </div>

        <div className="v3-aps-actions">
          <button className="btn btn-sm" onClick={() => setCapDrawerOpen(true)}>
            工艺与日产能设置
          </button>
          <button
            className="btn btn-sm"
            onClick={() => {
              setDispatchOpen(true);
              loadDispatchSheet(dispatchDate);
            }}
          >
            车间派工与领料单
          </button>
          <button className="btn btn-sm" disabled={recomputing} onClick={() => { void handleRecompute(); }}>
            {recomputing ? '求解重算中…' : '重算最优排程'}
          </button>
          <button className="btn btn-sm" onClick={handleExportFrozenCsv}>
            导出冻结期派工单 (CSV)
          </button>
          <button className="btn btn-primary btn-sm" disabled={syncingMes} onClick={() => { void handleSyncMes(); }}>
            {syncingMes ? '下发处理中…' : data?.shadow_mode ? '同步下发 MES（影子模式）' : '同步下发 MES'}
          </button>
        </div>
      </div>

      {/* Shadow Mode / MES 下发回执横幅 */}
      {mesNotice && (
        <div className={`banner ${mesNotice.mode === 'shadow' ? 'banner-warn' : 'banner-ok'} v3-sim-notice`}>
          <span>
            <strong>{mesNotice.mode === 'shadow' ? 'Shadow Mode 影子保护提示' : 'MES 下发成功'}</strong> · {mesNotice.message}
          </span>
          <button className="btn btn-xs" onClick={() => setMesNotice(null)}>关闭提示</button>
        </div>
      )}

      {/* 顶部 4 项核心指标 */}
      <div className="v3-aps-kpis">
        <div className="card v3-kpi-card">
          <div className="v3-kpi-head">
            <span>14 天 OTD 达成率{isSandboxMode ? '（沙箱）' : ''}</span>
            <span className={`pill ${(isSandboxMode ? (activeSim?.diff.new_late_count ?? 0) : (plan?.late_jobs ?? 0)) === 0 ? 'pill-ok' : 'pill-warn'}`}>
              {isSandboxMode ? (activeSim?.diff.new_late_count ?? 0) : (plan?.late_jobs ?? 0)} 单延期风险
            </span>
          </div>
          <div className="v3-kpi-val tnum">{fmtNum(isSandboxMode ? (activeSim?.diff.new_otd ?? plan?.otd_pct ?? 0) : (plan?.otd_pct ?? 0), 1)}%</div>
          <div className="v3-kpi-foot">共 {allJobs.length} 笔 14 天排产工单 · 目标 ≥ 96.0%</div>
        </div>

        <div className="card v3-kpi-card">
          <div className="v3-kpi-head">
            <span>瓶颈产线负荷</span>
            <span className={`pill ${(bottleneckLine?.load_pct ?? 0) >= 90 ? 'pill-risk' : 'pill-ok'}`}>
              {(bottleneckLine?.load_pct ?? 0) >= 90 ? '负荷偏紧' : '受控'}
            </span>
          </div>
          <div className="v3-kpi-val tnum">{fmtNum(bottleneckLine?.load_pct ?? plan?.load_pct ?? 0, 1)}%</div>
          <div className="v3-kpi-foot">
            瓶颈：{bottleneckLine?.line_name || '—'}（已排 {fmtNum(bottleneckLine?.scheduled_hours ?? 0, 1)}h / 可用 {fmtNum(bottleneckLine?.available_hours ?? 0, 1)}h）
          </div>
        </div>

        <div className="card v3-kpi-card">
          <div className="v3-kpi-head">
            <span>换线与 CIP 清洗总耗时</span>
            <span className="pill pill-info">食品无菌标准</span>
          </div>
          <div className="v3-kpi-val tnum">{fmtNum(totalSetupAndCip, 1)} h</div>
          <div className="v3-kpi-foot">
            常规换线 {fmtNum(plan?.setup_hours ?? 0, 1)}h · 过敏原/无菌 CIP 深度清洗 {fmtNum(plan?.cip_hours ?? 0, 1)}h
          </div>
        </div>

        <div className="card v3-kpi-card">
          <div className="v3-kpi-head">
            <span>缺料拦截工单数</span>
            <span className={`pill ${shortageJobs.length > 0 ? 'pill-risk' : 'pill-ok'}`}>
              {shortageJobs.length > 0 ? 'KB-010 拦截中' : '全部齐套'}
            </span>
          </div>
          <div className="v3-kpi-val tnum">{shortageJobs.length} 笔</div>
          <div className="v3-kpi-foot">
            <button type="button" className="v3-link-btn" onClick={() => navigate('/sop?tab=material')}>
              前往库存健康查看替代料解锁 →
            </button>
          </div>
        </div>
      </div>

      {/* 14 天双区车间甘特图 */}
      <div className="card v3-gantt-card">
        <div className="v3-gantt-head">
          <div>
            <h3>14 天双区车间产线排程甘特图（D1–D{horizonDays}）</h3>
            <small>前 {freezeDays} 天为硬冻结区禁止直接改排；D{freezeDays + 1}–D{horizonDays} 弹性区点击工单即可改线/移日</small>
          </div>
          <div className="v3-gantt-tools">
            <label className="sop-risk-check">
              <input type="checkbox" checked={onlyAbnormal} onChange={(e) => setOnlyAbnormal(e.target.checked)} />
              仅看异常工单
            </label>
            <input
              className="text-input v3-queue-search"
              placeholder="搜工单号 / SKU / 产线"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
        </div>

        {/* 图例 */}
        <div className="v3-gantt-legend">
          <span><i className="v3-lg is-locked" />冻结锁定 (D1–D{freezeDays})</span>
          <span><i className="v3-lg is-normal" />正常排产</span>
          <span><i className="v3-lg is-late" />预计延期</span>
          <span><i className="v3-lg is-shortage" />缺料拦截</span>
          <span><i className="v3-lg is-cip" />换线 / CIP 清洗损耗</span>
          <span><i className="v3-lg is-maint" />设备检修窗口</span>
          {simState.active && <span><i className="v3-lg is-sim" />推演草稿变动</span>}
        </div>

        {/* 甘特时间轴网格（零横向滚动条，完整适配 1440x900） */}
        <div className="v3-gantt-wrap">
          {/* 分区横幅：硬冻结区 vs 弹性排程区 */}
          <div className="v3-gantt-zone-row">
            <div className="v3-gantt-lane-col">产线与负荷</div>
            <div className="v3-gantt-zone-track">
              <div className="v3-zone-frozen" style={{ width: `${freezePct}%` }}>
                <LockIcon size={11} /> 硬冻结区 (D1–D{freezeDays} · 禁止改排)
              </div>
              <div className="v3-zone-flex" style={{ width: `${100 - freezePct}%` }}>
                弹性排程区 (D{freezeDays + 1}–D{horizonDays} · 点击工单支持改线/移日)
              </div>
            </div>
          </div>

          {/* 14 天日期表头 */}
          <div className="v3-gantt-days-row">
            <div className="v3-gantt-lane-col is-sub">东莞一厂 / 佛山二厂</div>
            <div className="v3-gantt-days-grid" style={{ gridTemplateColumns: `repeat(${horizonDays}, minmax(0, 1fr))` }}>
              {dayLabels.map((d, idx) => (
                <div
                  key={d.date}
                  className={`v3-gantt-day-cell ${idx < freezeDays ? 'is-frozen-day' : ''} ${d.is_weekend ? 'is-wknd' : ''}`}
                >
                  <strong>D{idx + 1}</strong>
                  <span>{d.date.slice(5)}</span>
                </div>
              ))}
            </div>
          </div>

          {/* 各产线泳道 */}
          {lines.map((line) => {
            const lineJobs = visibleJobs.filter(
              (j) => j.line_code === line.line_code && j.axis_start_hour !== null && j.status !== '缺料待排' && j.status !== '排不下',
            );
            const hpd = lineJobs[0]?.axis_hours_per_day || 8;
            const totalAxisH = horizonDays * hpd;
            const lineCips = cleaningBlocks.filter((b) => b.line_code === line.line_code);
            const lineMaints = maintBlocks.filter((b) => b.line_code === line.line_code);
            const layout = layoutLaneItems(lineJobs, lineCips, lineMaints, totalAxisH);

            return (
              <div key={line.line_code} className="v3-gantt-lane" data-line={line.line_code}>
                <div className="v3-gantt-lane-col is-line">
                  <div className="v3-lane-name">
                    <strong>{line.line_name}</strong>
                    <span className={`tnum ${line.load_pct >= 90 ? 'is-risk-txt' : ''}`}>{line.load_pct}%</span>
                  </div>
                  <div className="v3-wh-sat-track">
                    <div
                      className="v3-wh-sat-fill"
                      style={{
                        width: `${Math.min(100, line.load_pct)}%`,
                        background: line.load_pct >= 90 ? '#ef4444' : line.load_pct >= 75 ? '#f59e0b' : '#10b981',
                      }}
                    />
                  </div>
                  <small className="tnum">{line.job_count} 单 · {fmtNum(line.scheduled_hours, 1)}h</small>
                </div>

                <div className="v3-gantt-track" style={{ height: `${layout.trackHeight}px` }}>
                  {/* 冻结区淡灰底纹与红线边界 */}
                  <div className="v3-track-freeze-bg" style={{ width: `${freezePct}%` }} />
                  <div className="v3-track-freeze-line" style={{ left: `${freezePct}%` }} />

                  {/* 14 天背景网格线 */}
                  <div className="v3-track-grid" style={{ gridTemplateColumns: `repeat(${horizonDays}, minmax(0, 1fr))` }}>
                    {dayLabels.map((d, idx) => (
                      <div key={d.date} className={`v3-track-cell ${d.is_weekend ? 'is-wknd' : ''} ${idx < freezeDays ? 'is-frz' : ''}`} />
                    ))}
                  </div>

                  {/* 严格非重叠布局块（检修 / 换线与CIP / 工单条） */}
                  {layout.blocks.map((blk) => {
                    const topPx = LANE_ROW_PAD + blk.subLane * LANE_ROW_STRIDE;
                    if (blk.kind === 'maint' && blk.maint) {
                      const mb = blk.maint;
                      return (
                        <button
                          key={blk.key}
                          type="button"
                          className="v3-gantt-maint"
                          style={{
                            left: `${blk.leftPct}%`,
                            width: `${blk.widthPct}%`,
                            top: `${topPx}px`,
                            height: `${LANE_ITEM_H}px`,
                          }}
                          title={`设备检修（点击可平移或压缩）：${mb.label}（${mb.hours}h）`}
                          onClick={() => {
                            if (!mb.id) return;
                            setEditingMaint(mb);
                            setMaintDate(mb.start_date || data?.start_date || '2026-12-10');
                            setMaintHours(mb.hours || 4);
                          }}
                        >
                          检修
                        </button>
                      );
                    }
                    if (blk.kind === 'cip' && blk.cip) {
                      const cb = blk.cip;
                      const isCip = cb.type === 'cip';
                      return (
                        <div
                          key={blk.key}
                          className={`v3-gantt-cip ${isCip ? 'is-cip' : ''}`}
                          style={{
                            left: `${blk.leftPct}%`,
                            width: `${blk.widthPct}%`,
                            top: `${topPx + 3}px`,
                            height: `${LANE_ITEM_H - 6}px`,
                          }}
                          title={`${cb.label}（${cb.hours}h）· ${cb.rule || '换线工艺'} · 前置工单 ${cb.mo_id || ''}`}
                        >
                          {isCip ? 'CIP' : '换'}
                        </div>
                      );
                    }
                    if (blk.kind === 'job' && blk.job) {
                      const job = blk.job;
                      const tone = getJobTone(job, freezeDays, simChangedIds.has(job.mo_id));
                      const isSel = selectedMoId === job.mo_id;
                      const tlStatus = job.check_status || (tone === 'late' || tone === 'shortage' ? 'red' : 'green');
                      return (
                        <button
                          key={blk.key}
                          type="button"
                          data-mo-id={job.mo_id}
                          data-line-code={job.line_code}
                          className={`v3-gantt-job is-${tone} ${isSel ? 'is-selected' : ''}`}
                          style={{
                            left: `${blk.leftPct}%`,
                            width: `${blk.widthPct}%`,
                            top: `${topPx}px`,
                            height: `${LANE_ITEM_H}px`,
                          }}
                          title={`${job.mo_id} · ${job.sku_id} ${job.sku_name} · ${fmtNum(job.plan_qty, 0)}箱 · 工时 ${fmtNum(job.plan_hours, 1)}h · 换线 ${fmtNum(job.setup_hours, 2)}h · 交期 ${job.due_date}${job.replenish_warning ? ` · ${job.replenish_warning}` : ''}${job.sandbox_note ? ` · ${job.sandbox_note}` : ''}`}
                          onClick={() => handleSelectJob(job)}
                        >
                          <i className={`v3-tl-dot is-${tlStatus}`} aria-label={`状态灯:${tlStatus}`} />
                          {tone === 'locked' && <LockIcon size={10} />}
                          {tone === 'sim' && <span className="v3-sim-badge">沙箱</span>}
                          {job.replenish_warning && <span className="v3-repl-badge">待补采</span>}
                          <span className="v3-job-txt">{job.sku_id} {job.sku_name}</span>
                        </button>
                      );
                    }
                    return null;
                  })}
                </div>
              </div>
            );
          })}
        </div>
      </div>

      {/* 下方双栏：异常工单池 + AI 排程调度推荐 */}
      <div className="v3-aps-bottom">
        {/* 左侧：待排产/异常工单池 */}
        <div className="card v3-aps-pool">
          <div className="v3-panel-head">
            <div>
              <h3>待排产与异常工单池（{abnormalPool.length} 笔）</h3>
              <small>包含缺料拦截（KB-010）、产能溢出及交期延期风险工单</small>
            </div>
          </div>
          <div className="tbl-wrap">
            <table className="tbl v3-compact-tbl">
              <colgroup>
                <col style={{ width: '37%' }} />
                <col style={{ width: '13%' }} />
                <col style={{ width: '15%' }} />
                <col style={{ width: '15%' }} />
                <col style={{ width: '20%' }} />
              </colgroup>
              <thead>
                <tr>
                  <th>工单号 / 商品 / 产线</th>
                  <th className="num">计划量</th>
                  <th>交期</th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {abnormalPool.map((j) => {
                  const tone = getJobTone(j, freezeDays, simChangedIds.has(j.mo_id));
                  return (
                    <tr key={j.mo_id}>
                      <td className="v3-pool-main-cell">
                        <strong>{j.sku_name}</strong>
                        <div
                          className="v3-cell-sub v3-pool-sub tnum"
                          title={`${j.mo_id} · ${j.line_name} · ${j.shortage_detail || j.reason || '需人工评估'}`}
                        >
                          {j.mo_id} · {j.line_name} · {j.shortage_detail || j.reason || '需人工评估'}
                        </div>
                      </td>
                      <td className="num tnum">{fmtNum(j.plan_qty, 0)} 箱</td>
                      <td className="tnum">{j.due_date.slice(5)}</td>
                      <td><span className={tonePill(tone)}>{toneLabel(tone)}</span></td>
                      <td>
                        <div className="v3-inline-acts">
                          <button className="btn btn-xs" data-drawer-keep-open="1" onClick={() => handleSelectJob(j)}>详情</button>
                          {(j.kitting_status === '缺料' || j.status === '缺料待排') && (
                            <button className="btn btn-xs" onClick={() => navigate('/sop?tab=material')}>去齐套</button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
                {!abnormalPool.length && (
                  <tr>
                    <td colSpan={5} className="v3-empty-inline">当前 14 天排程无异常阻塞工单</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        {/* 右侧：AI 智能排程调度推荐卡片 */}
        <div className="card v3-aps-ai">
          <div className="v3-panel-head">
            <div>
              <h3>AI 智能排程调度推荐</h3>
              <small>一键拉起橙色全站平行推演态，实时对比 OTD、CIP 省时与毛利变化</small>
            </div>
          </div>
          <div className="v3-rec-list">
            {(data?.ai_recommendations ?? []).map((rec) => (
              <div key={rec.id} className="v3-rec-card">
                <div className="v3-rec-top">
                  <span className={`pill ${rec.level === 'risk' ? 'pill-risk' : rec.level === 'warn' ? 'pill-warn' : 'pill-info'}`}>
                    {rec.tag}
                  </span>
                  <button
                    className="btn btn-primary btn-xs"
                    disabled={runningRecId === rec.id}
                    onClick={() => { void handleTriggerSim(rec.scenario_prompt, rec.id); }}
                  >
                    {runningRecId === rec.id ? '推演中…' : '拉起全站推演对比'}
                  </button>
                </div>
                <strong className="v3-rec-title">{rec.title}</strong>
                <p className="v3-rec-impact">{rec.impact}</p>
              </div>
            ))}
          </div>
        </div>
      </div>

      {/* 右侧精简工单详情抽屉（nonBlocking：点击外部关闭，或直接点击弹性区工单无缝切换） */}
      <SlideDrawer
        open={Boolean(selectedJob)}
        nonBlocking
        title={selectedJob ? `工单详情 · ${selectedJob.mo_id}` : '工单详情'}
        subtitle={selectedJob ? `${selectedJob.sku_name} (${selectedJob.sku_id}) · ${selectedJob.line_name}` : ''}
        onClose={() => setSelectedMoId(null)}
      >
        {selectedJob && (() => {
          const frozen = isJobInFreezeZone(selectedJob, freezeDays);
          const tone = getJobTone(selectedJob, freezeDays, simChangedIds.has(selectedJob.mo_id));
          const bomEntries = data?.bom_eta_map?.[selectedJob.mo_id] ?? [];
          const tMeta = data?.traffic_meta?.[selectedJob.mo_id];
          const tlStatus = selectedJob.check_status || tMeta?.check_status || (tone === 'late' || tone === 'shortage' ? 'red' : 'green');
          const tlIssues = selectedJob.check_issues || tMeta?.check_issues || [];
          const donors = tMeta?.donor_candidates ?? [];
          const allowedLines = selectedJob.allowed_lines.length ? selectedJob.allowed_lines : lines.map((l) => l.line_code);
          const curLineIdx = allowedLines.indexOf(editLine);

          return (
            <div className="v3-wo-drawer">
              <div className="v3-wo-head-strip">
                <span className={tonePill(tone)}>{toneLabel(tone)}</span>
                <span className={`v3-tl-pill is-${tlStatus}`}>
                  {tlStatus === 'green' ? '● 绿灯通过' : tlStatus === 'yellow_override' ? '● 黄灯特批放行' : '● 红灯预警'}
                </span>
                <span className="tnum">计划量：{fmtNum(selectedJob.plan_qty, 0)} 箱</span>
                <span className="tnum">工时：{fmtNum(selectedJob.plan_hours, 1)} h</span>
              </div>

              {selectedJob.replenish_warning && (
                <div className="v3-sim-drawer-note">⚠️ {selectedJob.replenish_warning}</div>
              )}
              {tlStatus === 'yellow_override' && selectedJob.override_reason && (
                <div className="v3-sim-drawer-note">🟡 黄色特批放行原因：{selectedJob.override_reason}</div>
              )}
              {tlIssues.length > 0 && (
                <div className="v3-tl-issues">
                  {tlIssues.map((iss, idx) => <div key={idx}>• {iss}</div>)}
                </div>
              )}

              {frozen && (
                <div className="v3-freeze-alert">
                  <strong>🔒 前 {freezeDays} 天硬冻结区保护</strong>
                  <p>该工单已领料开工，系统禁止在正式计划中直接改线或移日。如需评估紧急插单或设备异常改排，请进入全站平行推演态。</p>
                  <button
                    className="btn btn-primary btn-sm"
                    onClick={() => {
                      const prompt = `评估紧急插单并调整冻结期工单 ${selectedJob.mo_id}（${selectedJob.sku_name}，${selectedJob.plan_qty}箱）的产线与交期影响`;
                      setSelectedMoId(null);
                      void handleTriggerSim(prompt);
                    }}
                  >
                    拉起全站平行推演（紧急插单）
                  </button>
                </div>
              )}

              <div className="v3-wo-grid">
                <div><span>排产起始</span><strong className="tnum">{selectedJob.start_date || '待排'}</strong></div>
                <div><span>承诺交期</span><strong className="tnum">{selectedJob.due_date}</strong></div>
                <div><span>换线 / CIP 耗时</span><strong className="tnum">{fmtNum(selectedJob.setup_hours, 2)} h</strong></div>
                <div><span>换线工艺规则</span><strong>{selectedJob.changeover_rule || '常规换线'}</strong></div>
              </div>

              <div className="v3-wo-sec">
                <h4>BOM 齐套状态与原料到货 ETA</h4>
                <div className="v3-bom-list">
                  {bomEntries.map((b) => (
                    <div key={b.material_id} className="v3-bom-item">
                      <div>
                        <strong>{b.material_name}</strong>
                        <small>{b.material_id} · 在途 {fmtNum(b.in_transit, 0)} {b.unit}</small>
                      </div>
                      <div className="v3-bom-right">
                        <span className={`pill ${b.status === '齐套' ? 'pill-ok' : 'pill-risk'}`}>{b.status}</span>
                        <small className="tnum">ETA: {b.eta_date}</small>
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              {!frozen && (
                <div className="v3-wo-sec v3-wo-edit">
                  <h4>{isSandboxMode ? '沙箱原地改线 / 移日（实时联动顶栏，不改正式版）' : '弹性区人工改线 / 移日（实时重排）'}</h4>
                  {selectedJob.sandbox_note && (
                    <div className="v3-sim-drawer-note">{selectedJob.sandbox_note}</div>
                  )}
                  <div className="v3-wo-form">
                    <label>
                      <span>目标产线（上下换线）</span>
                      <div className="v3-line-step-row">
                        <select className="v3-select" value={editLine} onChange={(e) => setEditLine(e.target.value)}>
                          {allowedLines.map((lc) => {
                            const lName = lines.find((x) => x.line_code === lc)?.line_name || lc;
                            return <option key={lc} value={lc}>{lName}</option>;
                          })}
                        </select>
                        <button
                          type="button"
                          className="btn btn-xs"
                          disabled={curLineIdx <= 0}
                          onClick={() => { if (curLineIdx > 0) setEditLine(allowedLines[curLineIdx - 1]); }}
                        >
                          ↑ 上移
                        </button>
                        <button
                          type="button"
                          className="btn btn-xs"
                          disabled={curLineIdx < 0 || curLineIdx >= allowedLines.length - 1}
                          onClick={() => { if (curLineIdx >= 0 && curLineIdx < allowedLines.length - 1) setEditLine(allowedLines[curLineIdx + 1]); }}
                        >
                          ↓ 下移
                        </button>
                      </div>
                    </label>
                    <label>
                      <span>调整目标交期（D{freezeDays + 1}–D{horizonDays} 弹性区）</span>
                      <select className="v3-select" value={editDueDate} onChange={(e) => setEditDueDate(e.target.value)}>
                        {!flexDayOptions.some((d) => d.date === editDueDate) && (
                          <option value={editDueDate}>{editDueDate}（当前交期）</option>
                        )}
                        {flexDayOptions.map((d, idx) => (
                          <option key={d.date} value={d.date}>
                            D{freezeDays + idx + 1} · {d.date} ({d.label})
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                  <div className="v3-wo-edit-acts">
                    <button
                      className="btn btn-primary"
                      disabled={savingMove}
                      onClick={() => { void handleSaveMove(); }}
                    >
                      {savingMove ? '正在保存并重排…' : '保存改线/移日并实时刷新'}
                    </button>
                  </div>

                  {/* 4 大人工干预动作 + 黄色警告兜底放行 */}
                  {!isSandboxMode && (tlStatus === 'red' || selectedJob.kitting_status === '缺料' || selectedJob.on_time === false) && (
                    <div className="v3-intervene-box">
                      <h5>红灯异常 · 4 大人工干预动作（均写入审计日志）</h5>

                      <div className="v3-int-row">
                        <span>1) 催采购提前到货（改 ETA）</span>
                        <div className="v3-int-ctrl">
                          <input type="date" className="text-input" value={expEta} onChange={(e) => setExpEta(e.target.value)} />
                          <button
                            type="button"
                            className="btn btn-xs btn-primary"
                            disabled={intervening !== ''}
                            onClick={() => { void handleIntervene('expedite_po'); }}
                          >
                            催采转绿
                          </button>
                        </div>
                      </div>

                      <div className="v3-int-row">
                        <span>2) 挪用远期公用料（远期单挂待补采提醒）</span>
                        <div className="v3-int-ctrl">
                          <select className="v3-select" value={donorMo} onChange={(e) => setDonorMo(e.target.value)}>
                            {donors.map((d) => (
                              <option key={d.mo_id} value={d.mo_id}>
                                {d.mo_id} · {d.sku_name} ({d.due_date.slice(5)})
                              </option>
                            ))}
                          </select>
                          <button
                            type="button"
                            className="btn btn-xs btn-primary"
                            disabled={intervening !== '' || !donorMo}
                            onClick={() => { void handleIntervene('borrow_shared_material'); }}
                          >
                            借调转绿
                          </button>
                        </div>
                      </div>

                      <div className="v3-int-row">
                        <span>3) 启用已审批替代料</span>
                        <div className="v3-int-ctrl">
                          <select className="v3-select" value={altMatId} onChange={(e) => setAltMatId(e.target.value)}>
                            <option value="M-003">M-003 → 环保可降解内托 (ALT-M003)</option>
                            <option value="M-006">M-006 → 国产碱化可可粉 (ALT-M006)</option>
                          </select>
                          <button
                            type="button"
                            className="btn btn-xs btn-primary"
                            disabled={intervening !== ''}
                            onClick={() => { void handleIntervene('use_alternate'); }}
                          >
                            启用替代料
                          </button>
                        </div>
                      </div>

                      <div className="v3-int-row">
                        <span>4) 拆单先产齐套量 / 周末加班班次</span>
                        <div className="v3-int-ctrl">
                          <input
                            type="number"
                            className="text-input"
                            style={{ width: 84 }}
                            min={50}
                            max={Math.max(50, selectedJob.plan_qty - 50)}
                            value={splitQty}
                            onChange={(e) => setSplitQty(Number(e.target.value) || 0)}
                          />
                          <button
                            type="button"
                            className="btn btn-xs"
                            disabled={intervening !== ''}
                            onClick={() => { void handleIntervene('split_or_overtime', { split_qty: splitQty }); }}
                          >
                            一键拆单
                          </button>
                          <button
                            type="button"
                            className="btn btn-xs"
                            disabled={intervening !== ''}
                            onClick={() => { void handleIntervene('split_or_overtime', { overtime_hours: 4 }); }}
                          >
                            加班+4h
                          </button>
                          <button
                            type="button"
                            className="btn btn-xs"
                            disabled={intervening !== ''}
                            onClick={() => { void handleIntervene('split_or_overtime', { overtime_hours: 8 }); }}
                          >
                            加班+8h
                          </button>
                        </div>
                      </div>

                      <div className="v3-int-row is-override">
                        <span>兜底：带黄色警告特批放行</span>
                        <div className="v3-int-ctrl">
                          <input
                            type="text"
                            className="text-input"
                            placeholder="填写特批放行原因"
                            value={overrideReason}
                            onChange={(e) => setOverrideReason(e.target.value)}
                          />
                          <button
                            type="button"
                            className="btn btn-xs"
                            disabled={intervening !== ''}
                            onClick={() => { void handleIntervene('yellow_override'); }}
                          >
                            黄灯放行
                          </button>
                        </div>
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          );
        })()}
      </SlideDrawer>

      {/* 工艺与日产能设置抽屉（三向调节·长短） */}
      <SlideDrawer
        open={capDrawerOpen}
        title="工艺与日产能设置（三向调节·长短）"
        subtitle="调整各产线日产能（箱/天）后，系统实时重算工单耗时、甘特图条宽、产线负荷与向上回传口径"
        width={480}
        onClose={() => setCapDrawerOpen(false)}
      >
        <div className="v3-cap-list">
          {(data?.line_capacities ?? []).map((lc) => (
            <div key={lc.line_code} className="v3-cap-row" data-cap-line={lc.line_code}>
              <div>
                <strong>{lc.line_name}</strong>
                <small className="tnum">当前节拍 {fmtNum(lc.net_rate, 1)} 箱/h · {lc.hours_per_day}h/天 · {lc.workdays_per_wk}天/周</small>
              </div>
              <div className="v3-cap-ctrl">
                <input
                  type="number"
                  className="text-input tnum"
                  min={100}
                  max={20000}
                  step={50}
                  value={capDraft[lc.line_code] ?? String(Math.round(lc.daily_capacity_cases))}
                  onChange={(e) => setCapDraft((prev) => ({ ...prev, [lc.line_code]: e.target.value }))}
                />
                <span>箱/天</span>
                <button
                  type="button"
                  className="btn btn-xs btn-primary"
                  disabled={savingCapLine === lc.line_code}
                  onClick={() => { void handleSaveLineCapacity(lc.line_code); }}
                >
                  {savingCapLine === lc.line_code ? '重算中…' : '保存重算'}
                </button>
              </div>
            </div>
          ))}
        </div>
      </SlideDrawer>

      {/* 设备检修窗口平移/压缩精简弹窗（三向调节·左右） */}
      {editingMaint && (
        <div className="modal-backdrop" onClick={() => setEditingMaint(null)}>
          <div className="modal-card" style={{ maxWidth: 420 }} onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <strong>调整设备检修窗口 · {editingMaint.line_code}</strong>
              <button type="button" className="link-btn" onClick={() => setEditingMaint(null)}>关闭</button>
            </div>
            <div className="modal-body">
              <p className="sub-text" style={{ marginBottom: 10 }}>{editingMaint.label}</p>
              <div className="v3-wo-form">
                <label>
                  <span>平移检修日期</span>
                  <input type="date" className="text-input" value={maintDate} onChange={(e) => setMaintDate(e.target.value)} />
                </label>
                <label>
                  <span>压缩/调整检修时长（小时）</span>
                  <input
                    type="number"
                    className="text-input"
                    min={1}
                    max={16}
                    step={0.5}
                    value={maintHours}
                    onChange={(e) => setMaintHours(Number(e.target.value) || 1)}
                  />
                </label>
              </div>
              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, marginTop: 14 }}>
                <button type="button" className="btn btn-sm" onClick={() => setEditingMaint(null)}>取消</button>
                <button type="button" className="btn btn-sm btn-primary" disabled={savingMaint} onClick={() => { void handleSaveMaint(); }}>
                  {savingMaint ? '保存中…' : '保存并刷新甘特图'}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 阶段三向下输出：车间生产派工与仓库领料单弹窗 */}
      {dispatchOpen && (
        <div className="modal-backdrop" onClick={() => setDispatchOpen(false)}>
          <div className="modal-card v3-dispatch-modal" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <div>
                <strong>车间生产派工指令单 &amp; 仓库领料清单</strong>
                <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
                  按「车间 → 产线 → 日期 → SKU」汇总最终可执行派工与 BOM 领料明细
                </small>
              </div>
              <button type="button" className="link-btn" onClick={() => setDispatchOpen(false)}>关闭</button>
            </div>
            <div className="modal-body">
              <div className="v3-dispatch-bar">
                <div className="seg-group">
                  <button
                    type="button"
                    className={`seg-btn ${dispatchTab === 'dispatch' ? 'active' : ''}`}
                    onClick={() => setDispatchTab('dispatch')}
                  >
                    生产派工指令单 ({dispatchData?.dispatch_rows.length ?? 0})
                  </button>
                  <button
                    type="button"
                    className={`seg-btn ${dispatchTab === 'picking' ? 'active' : ''}`}
                    onClick={() => setDispatchTab('picking')}
                  >
                    仓库领料清单 ({dispatchData?.picking_rows.length ?? 0})
                  </button>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <select
                    className="v3-select"
                    value={dispatchDate}
                    onChange={(e) => {
                      setDispatchDate(e.target.value);
                      loadDispatchSheet(e.target.value);
                    }}
                  >
                    <option value="all">全部 14 天排程</option>
                    {(dispatchData?.available_dates ?? []).map((dt) => (
                      <option key={dt} value={dt}>{dt}</option>
                    ))}
                  </select>
                  <button type="button" className="btn btn-sm btn-primary" onClick={handleExportDispatchCsv}>
                    导出 CSV
                  </button>
                </div>
              </div>

              {dispatchLoading ? (
                <div className="empty-state">正在汇总车间派工与仓库领料清单…</div>
              ) : dispatchTab === 'dispatch' ? (
                <div className="tbl-wrap" style={{ maxHeight: 420, overflow: 'auto' }}>
                  <table className="tbl v3-compact-tbl">
                    <thead>
                      <tr>
                        <th>车间</th>
                        <th>产线</th>
                        <th>排产日期</th>
                        <th>工单号</th>
                        <th>SKU / 商品</th>
                        <th className="num">计划量</th>
                        <th className="num">工时</th>
                        <th>校验灯</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(dispatchData?.dispatch_rows ?? []).map((r) => (
                        <tr key={r.mo_id}>
                          <td>{r.workshop_name}</td>
                          <td>{r.line_name}</td>
                          <td className="tnum">{r.start_date}</td>
                          <td className="tnum">{r.mo_id}</td>
                          <td><strong>{r.sku_id}</strong> {r.sku_name}</td>
                          <td className="num tnum">{fmtNum(r.plan_qty, 0)} 箱</td>
                          <td className="num tnum">{fmtNum(r.plan_hours, 1)} h</td>
                          <td><span className={`v3-tl-pill is-${r.check_status}`}>{r.check_status === 'green' ? '绿灯' : r.check_status === 'yellow_override' ? '黄灯特批' : '红灯'}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="tbl-wrap" style={{ maxHeight: 420, overflow: 'auto' }}>
                  <table className="tbl v3-compact-tbl">
                    <thead>
                      <tr>
                        <th>排产日期</th>
                        <th>产线 / 工单</th>
                        <th>产品 SKU</th>
                        <th>物料编码 / 品名</th>
                        <th className="num">需领用量</th>
                        <th className="num">当前在库</th>
                        <th>状态</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(dispatchData?.picking_rows ?? []).map((r, idx) => (
                        <tr key={`${r.mo_id}-${r.material_id}-${idx}`}>
                          <td className="tnum">{r.start_date}</td>
                          <td>{r.line_name} · {r.mo_id}</td>
                          <td>{r.sku_id} {r.sku_name}</td>
                          <td><strong>{r.material_id}</strong> {r.material_name}</td>
                          <td className="num tnum"><strong>{fmtNum(r.required_qty, 1)} {r.unit}</strong></td>
                          <td className="num tnum">{fmtNum(r.on_hand, 1)} {r.unit}</td>
                          <td><span className={`pill ${r.status === '库存充足' ? 'pill-ok' : 'pill-warn'}`}>{r.status}</span></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
