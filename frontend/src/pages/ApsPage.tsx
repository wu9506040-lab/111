import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import { apiGet, fmtNum } from '../api/client';
import { LockIcon } from '../components/Icons';
import { SlideDrawer } from '../components/SlideDrawer';
import { useAppContext } from '../store/AppContext';
import { downloadCsv } from '../utils/csv';
interface DayLabel { label: string; date: string; is_weekend: boolean }
interface ApsJob {
  mo_id: string; sku_id: string; sku_name: string;
  line_code: string; line_name: string;
  plan_qty: number; plan_hours: number; setup_hours: number; setup_type?: string;
  is_frozen: boolean; locked?: boolean;
  start_day: number | null; start_hour: number;
  axis_start_hour: number | null; axis_end_hour?: number | null; duration_hours: number;
  start_date: string; due_date: string; due_hour: number; due_margin_hours?: number | null;
  kitting_status: string; shortage_detail: string;
  on_time: boolean; status: string;
  allowed_lines: string[]; changeover_rule?: string; reason?: string;
  multi_stage_note?: string; rerouted_from?: string;
}
interface LineLoad {
  line_code: string; line_name: string;
  load_pct: number; scheduled_hours: number; available_hours: number; job_count: number;
}
interface TimelineBlock {
  line_code: string; start_hour: number; hours: number; type: string; label: string;
  rule?: string; mo_id?: string; sku_name?: string;
}
interface ApsPlan {
  plan_id: string; items: ApsJob[]; line_summary: LineLoad[];
  cleaning_blocks?: TimelineBlock[]; maint_blocks?: TimelineBlock[];
  otd_pct: number; total_jobs: number; late_jobs: number;
  load_pct: number; setup_hours: number; cip_hours?: number;
}
interface ApsOverview {
  plan_week: string; start_date?: string; selected_plan_id: string;
  day_labels: DayLabel[]; active_plan: ApsPlan;
  available_skus?: { sku_id: string; sku_name: string; main_line: string; category: string; unit: string }[];
}
interface SimInsert {
  sku_id: string; sku_name: string; qty: number; due_date: string;
  need_hours: number; kitting_status: string; line_code: string;
}
type JobTone = 'normal' | 'late' | 'shortage' | 'sim' | 'locked';
const DAYS = 7;
const HOURS_PER_DAY = 8;
const HORIZON_HOURS = DAYS * HOURS_PER_DAY;
const DAY_MS = 24 * 60 * 60 * 1000;

function shiftIso(iso: string, deltaDays: number): string {
  const parts = (iso || '').split('-').map(Number);
  if (parts.length !== 3 || parts.some((n) => Number.isNaN(n))) return iso || '';
  return new Date(Date.UTC(parts[0], parts[1] - 1, parts[2] + deltaDays)).toISOString().slice(0, 10);
}

function dayIndex(iso: string, startIso: string): number {
  if (!iso || !startIso) return -1;
  const a = Date.parse(`${iso.slice(0, 10)}T00:00:00Z`);
  const b = Date.parse(`${startIso.slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(a) || Number.isNaN(b)) return -1;
  return Math.round((a - b) / DAY_MS);
}

function clampStart(hour: number): number {
  return Math.max(0, Math.min(HORIZON_HOURS - 0.5, Math.round(hour * 2) / 2));
}

function axisStart(job: ApsJob): number | null {
  if (typeof job.axis_start_hour === 'number') return clampStart(job.axis_start_hour);
  if (job.start_day == null || typeof job.start_hour !== 'number') return null;
  return clampStart(job.start_day * HOURS_PER_DAY + (job.start_hour - 8));
}

function clockText(hour: number): string {
  const totalMinutes = Math.round(hour * 60);
  const h = Math.floor(totalMinutes / 60);
  const m = totalMinutes % 60;
  return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
}

function formatHour(hour: number): string {
  if (hour >= HORIZON_HOURS) return 'Day 7 16:00';
  const h = Math.max(0, Math.min(HORIZON_HOURS - 0.001, hour));
  const day = Math.floor(h / HOURS_PER_DAY) + 1;
  return `Day ${day} ${clockText(8 + h - (day - 1) * HOURS_PER_DAY)}`;
}

function axisEnd(job: ApsJob): number | null {
  if (typeof job.axis_end_hour === 'number') return clampStart(job.axis_end_hour);
  const start = axisStart(job);
  if (start == null) return null;
  return clampStart(start + Number(job.duration_hours || job.plan_hours || 0));
}

function windowText(job: ApsJob): string {
  const start = axisStart(job);
  if (start == null) return '未排入本周';
  const end = axisEnd(job);
  if (end == null) return `${formatHour(start)} → 未排入本周`;
  return `${formatHour(start)} → ${formatHour(end)}`;
}

function jobTone(job: ApsJob, simChanged: boolean): JobTone {
  if (job.is_frozen) return 'locked';
  if (simChanged) return 'sim';
  if (job.status === '缺料待排') return 'shortage';
  if (job.status === '排不下' || job.on_time === false) return 'late';
  return 'normal';
}

function toneClass(tone: JobTone): string {
  if (tone === 'late') return 'pill pill-risk';
  if (tone === 'shortage') return 'pill pill-warn';
  if (tone === 'sim') return 'pill pill-sim';
  if (tone === 'locked') return 'pill pill-lock';
  return 'pill pill-ok';
}

function toneLabel(tone: JobTone, job: ApsJob): string {
  if (tone === 'sim') return '模拟调整';
  if (tone === 'locked') return '已锁定';
  if (tone === 'shortage') return '缺料待排';
  if (tone === 'late') return job.status === '排不下' ? '排不下' : '预计延期';
  return '按期排产';
}

function jobTooltip(job: ApsJob, tone: JobTone): string {
  const margin = job.due_margin_hours == null
    ? '交期余量 —'
    : `交期余量 ${job.due_margin_hours >= 0 ? '+' : ''}${fmtNum(job.due_margin_hours, 1)}h`;
  return `${job.mo_id} · ${job.sku_name} · ${windowText(job)} · 工时 ${fmtNum(job.duration_hours || job.plan_hours, 1)}h · 换线 ${fmtNum(job.setup_hours, 2)}h · ${margin} · ${toneLabel(tone, job)}`;
}

function readObjects(value: unknown): Record<string, unknown>[] {
  return Array.isArray(value)
    ? value.filter((x): x is Record<string, unknown> => typeof x === 'object' && x !== null)
    : [];
}

function draftString(draft: Record<string, unknown> | null | undefined, key: string): string {
  const value = draft?.[key];
  return typeof value === 'string' ? value : '';
}

function draftNumber(draft: Record<string, unknown> | null | undefined, key: string): number | null {
  const value = draft?.[key];
  if (value === null || value === undefined || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

function mergeSimJobs(rawItems: Record<string, unknown>[], baseItems: ApsJob[]): ApsJob[] {
  const baseById = new Map(baseItems.map((j) => [j.mo_id, j]));
  return rawItems
    .map((raw) => {
      const candidate = raw as Partial<ApsJob>;
      const base = baseById.get(String(candidate.mo_id || ''));
      if (!base) return null;
      const status = String(candidate.status ?? base.status ?? '');
      const duration = Math.max(0, Number(candidate.duration_hours ?? candidate.plan_hours ?? base.duration_hours ?? 0));
      const hasStart = candidate.start_day != null && typeof candidate.start_hour === 'number';
      const unschedulable = status === '排不下' || status === '缺料待排';
      let start: number | null = null;
      if (hasStart && !unschedulable) {
        start = typeof candidate.axis_start_hour === 'number'
          ? clampStart(candidate.axis_start_hour)
          : clampStart(Number(candidate.start_day) * HOURS_PER_DAY + (Number(candidate.start_hour) - 8));
      }
      let end: number | null = null;
      if (start != null) {
        end = typeof candidate.axis_end_hour === 'number'
          ? clampStart(candidate.axis_end_hour)
          : clampStart(start + duration);
      }
      const merged: ApsJob = {
        ...base,
        ...candidate,
        allowed_lines: Array.isArray(candidate.allowed_lines) ? candidate.allowed_lines : base.allowed_lines,
        duration_hours: duration,
        // 禁止继承基线的旧轴坐标：candidate 未重排时必须是 null，否则 18h 工单会被旧 end 压扁。
        axis_start_hour: start,
        axis_end_hour: end,
        changeover_rule: candidate.changeover_rule || base.changeover_rule,
        locked: candidate.locked ?? base.locked,
        is_frozen: candidate.is_frozen ?? base.is_frozen,
      };
      return merged;
    })
    .filter((j): j is ApsJob => j !== null);
}

function buildDraft(plan: ApsPlan, items: ApsJob[]): Record<string, unknown> {
  const summary = { ...plan } as Partial<ApsPlan>;
  delete summary.items;
  return { ...summary, plan_summary: summary, items };
}

function movedJob(job: ApsJob, lineCode: string, lineName: string, start: number, weekStart: string): ApsJob {
  const duration = Math.max(0.5, Number(job.duration_hours || job.plan_hours || 0.5));
  const startDay = Math.floor(start / HOURS_PER_DAY);
  const startClock = start - startDay * HOURS_PER_DAY + 8;
  const dueHour = Number(job.due_hour || 0);
  return {
    ...job,
    line_code: lineCode,
    line_name: lineName,
    axis_start_hour: start,
    axis_end_hour: start + duration,
    start_day: startDay,
    start_hour: startClock,
    start_date: shiftIso(weekStart, startDay),
    on_time: dueHour > 0 ? start + duration <= dueHour + 0.001 : job.on_time,
    reason: '模拟经营手工调整，待统一发布',
    is_frozen: false,
    locked: false,
  };
}

function simMaintBlocks(raw: unknown, weekStart: string): TimelineBlock[] {
  return readObjects(raw)
    .map((item) => {
      const line = String(item.line_code || '');
      const idx = dayIndex(String(item.start_date || ''), weekStart);
      if (!line || idx < 0 || idx >= DAYS) return null;
      const hours = Math.max(0.5, Math.min(HOURS_PER_DAY, Number(item.hours || 0) || 1));
      return {
        line_code: line,
        start_hour: idx * HOURS_PER_DAY,
        hours,
        type: String(item.type || 'maint'),
        label: String(item.label || '停机检修'),
      };
    })
    .filter((b): b is TimelineBlock => b !== null);
}

function uniqueBlocks(blocks: TimelineBlock[]): TimelineBlock[] {
  return blocks.filter((b, i) => blocks.findIndex((x) => x.line_code === b.line_code && x.start_hour === b.start_hour && x.hours === b.hours && x.type === b.type) === i);
}

export default function ApsPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const {
    meta, factory, refreshTick, pushToast, simState, openGlobalSim, exitGlobalSim,
    setApsDraftEdited,
  } = useAppContext();
  const [data, setData] = useState<ApsOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [view, setView] = useState<'gantt' | 'table'>('gantt');
  const [onlyAbnormal, setOnlyAbnormal] = useState(false);
  const [urlIntentHandled, setUrlIntentHandled] = useState(false);
  const [viewVersion, setViewVersion] = useState('');
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [moveLine, setMoveLine] = useState('');
  const [moveStart, setMoveStart] = useState('0');
  const [dragJob, setDragJob] = useState<ApsJob | null>(null);
  const [dragOverLine, setDragOverLine] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    apiGet<ApsOverview>('/aps/overview', { factory })
      .then((res) => { if (alive) setData(res); })
      .catch((e: unknown) => {
        if (alive) pushToast('err', `排产计划加载失败：${e instanceof Error ? e.message : '未知错误'}`);
      })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [factory, refreshTick, pushToast]);

  const plan = data?.active_plan;
  const activeVersion = meta?.enterprise.active_version || '';
  const versions = meta?.versions || [];
  const archiveReadonly = Boolean(activeVersion && viewVersion && viewVersion !== activeVersion);
  const simActive = simState.active && Boolean(simState.result?.aps_draft || simState.apsDraftEdited);
  const activeDraft = simActive
    ? (simState.apsDraftEdited || (simState.result?.aps_draft ?? null))
    : null;
  const draftJobs = useMemo(() => (activeDraft ? readObjects(activeDraft.items) : []), [activeDraft]);
  const baseJobs = useMemo(() => plan?.items || [], [plan?.items]);
  const jobs = useMemo(
    () => (draftJobs.length ? mergeSimJobs(draftJobs, baseJobs) : baseJobs),
    [draftJobs, baseJobs],
  );
  const simChangedIds = useMemo(() => {
    if (!simActive || !draftJobs.length) return new Set<string>();
    const baseById = new Map(baseJobs.map((j) => [j.mo_id, j]));
    return new Set(
      jobs
        .filter((j) => {
          const base = baseById.get(j.mo_id);
          if (!base) return false;
          const a = axisStart(base);
          const b = axisStart(j);
          return base.line_code !== j.line_code || (a == null) !== (b == null) || (a != null && b != null && Math.abs(a - b) > 0.01);
        })
        .map((j) => j.mo_id),
    );
  }, [simActive, draftJobs.length, jobs, baseJobs]);
  const lineLoads = useMemo<LineLoad[]>(() => {
    const base = plan?.line_summary || [];
    const raw = activeDraft ? readObjects(activeDraft.line_summary) : [];
    if (!raw.length) return base;
    return base.map((line) => {
      const hit = raw.find((x) => String(x.line_code || '') === line.line_code);
      return hit ? {
        ...line,
        load_pct: Number(hit.load_pct ?? line.load_pct),
        scheduled_hours: Number(hit.scheduled_hours ?? line.scheduled_hours),
        available_hours: Number(hit.available_hours ?? line.available_hours),
        job_count: Number(hit.job_count ?? line.job_count),
      } : line;
    });
  }, [plan?.line_summary, activeDraft]);

  const simInsert = useMemo<SimInsert | null>(() => {
    if (!activeDraft || draftJobs.length) return null;
    const skuId = draftString(activeDraft, 'sku_id');
    if (!skuId) return null;
    const sku = data?.available_skus?.find((x) => x.sku_id === skuId);
    const lineCode = draftString(activeDraft, 'line_code') || sku?.main_line || '';
    return {
      sku_id: skuId,
      sku_name: draftString(activeDraft, 'sku_name') || sku?.sku_name || skuId,
      qty: draftNumber(activeDraft, 'qty') || 0,
      due_date: draftString(activeDraft, 'due_date'),
      need_hours: draftNumber(activeDraft, 'need_hours') || 0,
      kitting_status: draftString(activeDraft, 'kitting_status'),
      line_code: lineCode,
    };
  }, [activeDraft, draftJobs.length, data?.available_skus]);

  const weekStart = data?.start_date || '';
  const moveAxis = Math.min(HORIZON_HOURS - 0.5, Math.max(0, Math.round((Number(moveStart) || 0) * 2) / 2));
  const moveDay = Math.min(DAYS - 1, Math.floor(moveAxis / HOURS_PER_DAY));
  const maxClock = moveDay === DAYS - 1 ? 15.5 : 16;
  const moveClock = Math.min(maxClock, Math.max(8, 8 + moveAxis - moveDay * HOURS_PER_DAY));
  const insertDay = simInsert ? dayIndex(simInsert.due_date, weekStart) : -1;
  const insertDuration = simInsert ? Math.max(1, Math.min(HOURS_PER_DAY, simInsert.need_hours || 4)) : 0;
  const insertStart = insertDay >= 0 && simInsert ? insertDay * HOURS_PER_DAY + Math.max(0, HOURS_PER_DAY - insertDuration) : 0;

  const extendMaint = simState.active ? simMaintBlocks(simState.result?.maint_blocks, weekStart) : [];
  const maintBlocks = uniqueBlocks([...(plan?.maint_blocks || []), ...extendMaint]);
  const cleaningBlocks = uniqueBlocks([
    ...(plan?.cleaning_blocks || []),
    ...jobs
      .filter((j) => j.setup_type === 'CIP深度清洗' && j.setup_hours > 0 && axisStart(j) != null)
      .map((j) => ({
        line_code: j.line_code,
        start_hour: Math.max(0, (axisStart(j) || 0) - j.setup_hours),
        hours: j.setup_hours,
        type: 'clean',
        label: 'CIP 清洗',
      })),
  ]);

  const selectedJob = useMemo(() => jobs.find((j) => j.mo_id === selectedId) || null, [jobs, selectedId]);
  const allowedLines = useMemo(() => {
    if (!selectedJob) return [];
    return lineLoads.filter((l) => selectedJob.allowed_lines.includes(l.line_code));
  }, [selectedJob, lineLoads]);

  useEffect(() => {
    if (!data || urlIntentHandled) return;
    const focusMo = searchParams.get('focusMo');
    if (searchParams.get('onlyAbnormal') === '1') setOnlyAbnormal(true);
    if (focusMo) {
      const hit = jobs.find((job) => job.mo_id === focusMo);
      if (hit) setSelectedId(hit.mo_id);
      else pushToast('warn', `未找到工单 ${focusMo}，已返回当前排产总览`);
    }
    setUrlIntentHandled(true);
  }, [data, jobs, searchParams, urlIntentHandled, pushToast]);

  useEffect(() => {
    if (!viewVersion && activeVersion) setViewVersion(activeVersion);
  }, [activeVersion, viewVersion]);

  useEffect(() => {
    if (selectedJob) {
      setMoveLine(selectedJob.line_code);
      setMoveStart(String(axisStart(selectedJob) ?? 0));
    }
  }, [selectedJob]);

  useEffect(() => {
    if (archiveReadonly && simState.active) {
      exitGlobalSim();
      pushToast('info', '已退出模拟：历史版本只读，请先返回当前执行版');
    }
  }, [archiveReadonly, simState.active, exitGlobalSim, pushToast]);

  const simDiff = simActive ? simState.result?.diff : null;
  const baseOtd = Number(plan?.otd_pct || 0);
  const otdBefore = simDiff ? Number(simDiff.old_otd || baseOtd) : baseOtd;
  const otd = simDiff ? Number(simDiff.new_otd || 0) : baseOtd;
  const loadPct = (activeDraft ? draftNumber(activeDraft, 'load_pct') : null) ?? Number(plan?.load_pct || 0);
  const computedLate = jobs.filter((j) => !j.is_frozen && j.status !== '缺料待排' && (j.on_time === false || j.status === '排不下')).length;
  const lateCount = activeDraft ? Math.max(Number(draftNumber(activeDraft, 'late_jobs') || 0), computedLate) : Number(plan?.late_jobs || 0);
  const shortageCount = jobs.filter((j) => j.status === '缺料待排').length;
  const setupHours = (activeDraft ? draftNumber(activeDraft, 'setup_hours') : null) ?? Number(plan?.setup_hours || 0);
  const cipHours = (activeDraft ? draftNumber(activeDraft, 'cip_hours') : null) ?? Number(plan?.cip_hours || 0);
  const changeoverHours = setupHours + cipHours;
  const isInsertSim = simActive && Boolean(simInsert);
  const unscheduled = jobs.filter((j) => axisStart(j) == null || j.status === '缺料待排' || j.status === '排不下');
  const unitOfSku = (skuId: string) => data?.available_skus?.find((s) => s.sku_id === skuId)?.unit || '件';
  const unitOf = (job: ApsJob) => unitOfSku(job.sku_id);
  const dayLabels = useMemo<DayLabel[]>(() => {
    const raw = data?.day_labels || [];
    return Array.from({ length: DAYS }, (_, i) => raw[i] || {
      label: `Day ${i + 1}`,
      date: shiftIso(weekStart, i),
      is_weekend: false,
    });
  }, [data?.day_labels, weekStart]);

  const tableJobs = useMemo(() => {
    const order = new Map(lineLoads.map((l, i) => [l.line_code, i]));
    return [...jobs].sort((a, b) => {
      const lineDiff = (order.get(a.line_code) ?? 99) - (order.get(b.line_code) ?? 99);
      if (lineDiff) return lineDiff;
      return (axisStart(a) ?? 999) - (axisStart(b) ?? 999) || a.mo_id.localeCompare(b.mo_id);
    });
  }, [jobs, lineLoads]);

  function toastIfReadonly(): boolean {
    if (!archiveReadonly) return false;
    pushToast('warn', '历史版本只读，请先返回当前执行版');
    return true;
  }

  function openDrawer(job: ApsJob) {
    setSelectedId(job.mo_id);
  }

  function applyMove(job: ApsJob, lineCode: string, start: number) {
    if (!simState.active) {
      pushToast('warn', '正式版只读：请先点「模拟调整排产」进入模拟态');
      return;
    }
    if (toastIfReadonly()) return;
    if (job.is_frozen) {
      pushToast('warn', '该工单已领料锁定，不能移动');
      return;
    }
    if (!job.allowed_lines.length || !job.allowed_lines.includes(lineCode)) {
      pushToast('warn', `${job.sku_name} 只允许排在 ${job.allowed_lines.join(' / ') || '原产线'}，已拒绝拖拽`);
      return;
    }
    if (!plan) return;
    const targetLine = lineLoads.find((l) => l.line_code === lineCode);
    const moved = movedJob(job, lineCode, targetLine?.line_name || lineCode, clampStart(start), weekStart);
    const currentItems = jobs.map((j) => (j.mo_id === job.mo_id ? moved : j));
    const baseDraft = activeDraft && draftJobs.length ? activeDraft : buildDraft(plan, currentItems);
    setApsDraftEdited({ ...baseDraft, items: currentItems });
    pushToast('ok', `已写入模拟草稿：${job.mo_id} → ${targetLine?.line_name || lineCode} · ${windowText(moved)}`);
  }

  function handleDrop(event: React.DragEvent<HTMLDivElement>, line: LineLoad) {
    event.preventDefault();
    setDragOverLine(null);
    const job = dragJob;
    setDragJob(null);
    if (!job) return;
    const rect = event.currentTarget.getBoundingClientRect();
    const start = clampStart(((event.clientX - rect.left) / Math.max(1, rect.width)) * HORIZON_HOURS);
    applyMove(job, line.line_code, start);
  }

  function exportSchedule() {
    if (!plan) return;
    const stamp = new Date();
    const ymd = `${stamp.getFullYear()}${String(stamp.getMonth() + 1).padStart(2, '0')}${String(stamp.getDate()).padStart(2, '0')}`;
    const rows: (string | number)[][] = [
      ['工单号', 'SKU编码', 'SKU名称', '产线', '数量', '单位', '计划工时(h)', '换线工时(h)', '开工-完工', '承诺交期', '状态', '齐套状态'],
      ...tableJobs.map((j) => [
        j.mo_id, j.sku_id, j.sku_name, j.line_name, j.plan_qty, unitOf(j), j.plan_hours, j.setup_hours,
        windowText(j), j.due_date, toneLabel(jobTone(j, simChangedIds.has(j.mo_id)), j), j.kitting_status,
      ]),
    ];
    downloadCsv(rows, `智能排产计划-${ymd}.csv`);
    pushToast('ok', `已导出 ${tableJobs.length} 条排产明细（UTF-8 BOM）`);
  }

  function applyDrawerMove() {
    if (!selectedJob) return;
    const start = Number(moveStart);
    if (!Number.isFinite(start)) {
      pushToast('warn', '请填写有效的开工时刻');
      return;
    }
    applyMove(selectedJob, moveLine || selectedJob.line_code, start);
  }

  function syncMoveToSimBar() {
    if (!selectedJob) return;
    applyDrawerMove();
    openGlobalSim();
    pushToast('info', '该工单调整已写入模拟草稿，可在顶部模拟条统一发布');
  }

  if (loading && !data) return <div className="empty-state">正在加载排产计划与产线负荷…</div>;
  if (!data || !plan) return <div className="empty-state">当前工厂暂无可用排产计划</div>;

  const versionLabel = simState.active ? '模拟变动中' : archiveReadonly ? '历史归档只读' : '当前执行版';
  const versionPillClass = simState.active ? 'pill pill-warn' : archiveReadonly ? 'pill' : 'pill pill-ok';

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>智能排产</h1>
          <div className="sub-text">按交期、物料齐套与产线能力排程 · 模拟态可挪单，正式版只读</div>
        </div>
        <div className="sub-text">{data.plan_week} · {plan.plan_id || data.selected_plan_id}</div>
      </div>

      <div className="card aps-toolbar">
        <div className="aps-toolbar-row">
          <div className="aps-toolbar-left">
            <span className={`${versionPillClass} aps-version-pill`}>{versionLabel}</span>
            <select className="ctx-select aps-version-select" value={viewVersion} onChange={(e) => setViewVersion(e.target.value)} aria-label="切换历史版本">
              {(versions.length ? versions : [{ version: activeVersion, status: '已发布', batch_id: '', published_at: '' }]).map((v) => (
                <option key={v.version} value={v.version}>{v.version} · {v.status}</option>
              ))}
            </select>
            <div className="seg-group">
              <button className={`seg-btn ${view === 'gantt' ? 'active' : ''}`} onClick={() => setView('gantt')}>甘特图</button>
              <button className={`seg-btn ${view === 'table' ? 'active' : ''}`} onClick={() => setView('table')}>排产明细表</button>
            </div>
            <label className="aps-check">
              <input type="checkbox" checked={onlyAbnormal} onChange={(e) => setOnlyAbnormal(e.target.checked)} />
              只高亮异常单
            </label>
          </div>
          <div className="aps-toolbar-right">
            <button className="btn btn-sm" onClick={exportSchedule}>导出排产表</button>
            <button className="btn btn-sm btn-primary" disabled={archiveReadonly} onClick={() => openGlobalSim()}>模拟调整排产</button>
          </div>
        </div>
      </div>

      {archiveReadonly && (
        <div className="banner banner-info aps-readonly-banner">
          <span>历史版本 <strong>{viewVersion}</strong> 已归档：当前只读视图仍展示当前生效计划（历史甘特接口未开放），不可拖拽或写入草稿。</span>
          <button className="btn btn-sm btn-soft" onClick={() => setViewVersion(activeVersion)}>返回当前执行版</button>
        </div>
      )}
      {simState.active && simState.result && !simActive && (
        <div className="banner banner-warn aps-banner-gap">
          本次模拟只影响需求/库存侧，未生成排产草稿；排产仍按当前生效计划展示。
        </div>
      )}

      <div className="kpi-grid-4 aps-kpi-row">
        <div className="kpi-card">
          <div className="kpi-label">准时交付率 OTD {isInsertSim && <span className="aps-estimate-tag">估算</span>}</div>
          <div className="kpi-value">
            {simDiff ? (
              <span className="aps-kpi-flow"><span className="aps-kpi-old">{fmtNum(otdBefore, 1)}%</span><span className="aps-kpi-arrow">→</span><span className="aps-kpi-new">{fmtNum(otd, 1)}%</span></span>
            ) : `${fmtNum(otd, 1)}%`}
          </div>
          <div className="kpi-meta">{simDiff ? '模拟推演值，发布前不落库' : `本周 ${plan.total_jobs} 张工单的预计按期完成率`}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">产线平均负荷</div>
          <div className="kpi-value">{fmtNum(loadPct, 1)}%</div>
          <div className="kpi-meta">已排工时 / 可用工时</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">延期 / 缺料待排</div>
          <div className="kpi-value">{fmtNum(lateCount, 0)} <span className="sub-text">/</span> {fmtNum(shortageCount, 0)}</div>
          <div className="kpi-meta">张工单需要计划员关注</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">换线清洗总工时</div>
          <div className="kpi-value">{fmtNum(changeoverHours, 2)} h</div>
          <div className="kpi-meta">换线 {fmtNum(setupHours, 2)}h · CIP {fmtNum(cipHours, 2)}h</div>
        </div>
      </div>

      {view === 'gantt' ? (
        <div className="card aps-gantt-card">
          <div className="card-head">
            <div className="flex-row">
              <h3 className="card-title">连续排程 · 7 天 × 8h</h3>
              {simActive && <span className="pill pill-warn">模拟草稿可拖拽</span>}
            </div>
            <span className="sub-text">横轴固定 56h；灰斜纹=换线清洗，红斜纹=停机检修</span>
          </div>
          <div className="aps-legend">
            <span><i className="aps-dot aps-dot-normal" />正常</span>
            <span><i className="aps-dot aps-dot-late" />延期</span>
            <span><i className="aps-dot aps-dot-shortage" />缺料</span>
            <span><i className="aps-dot aps-dot-sim" />模拟新调</span>
            <span><LockIcon size={10} />冻结锁定</span>
            <span><i className="aps-swatch aps-swatch-clean" />换线 / CIP</span>
            <span><i className="aps-swatch aps-swatch-maint" />停机检修</span>
          </div>
          <div className="aps-gantt-scroll">
            <div className="aps-gantt-inner">
              <div className="aps-gantt-head">
                <div className="aps-gantt-head-label">产线 / 负荷</div>
                <div className="aps-day-head">
                  {dayLabels.map((d, i) => (
                    <div key={`${d.date}-${i}`} className={`aps-day-cell ${d.is_weekend ? 'is-weekend' : ''}`}>
                      <strong>Day {i + 1} · {d.label}</strong>
                      <span>{d.date ? d.date.slice(5) : '—'}</span>
                    </div>
                  ))}
                </div>
              </div>
              {lineLoads.map((line) => {
                const blocks = [...cleaningBlocks, ...maintBlocks].filter((b) => b.line_code === line.line_code);
                return (
                  <div className="aps-gantt-row" key={line.line_code}>
                    <div className="aps-line-meta">
                      <strong title={line.line_name}>{line.line_name}</strong>
                      <span className="sub-text">{line.job_count} 单 · 负荷 {fmtNum(line.load_pct, 0)}%</span>
                    </div>
                    <div
                      className={`aps-track ${dragOverLine === line.line_code ? 'is-drop' : ''}`}
                      aria-label={`${line.line_name} 时间轴`}
                      onDragOver={(e) => { e.preventDefault(); if (dragJob) setDragOverLine(line.line_code); }}
                      onDrop={(e) => handleDrop(e, line)}
                    >
                      {blocks.map((b, i) => {
                        const isMaint = b.type === 'maint';
                        const tip = isMaint
                          ? `${b.label} · 停机 ${fmtNum(b.hours, 1)}h（工单已整段绕开）`
                          : `${b.label}${b.rule && b.rule !== b.label ? ` · ${b.rule}` : ''} · ${fmtNum(b.hours, 2)}h${b.mo_id ? ` · 前置于 ${b.mo_id}` : ''}`;
                        return (
                          <div
                            key={`${b.type}-${b.line_code}-${b.start_hour}-${i}`}
                            className={`aps-block ${isMaint ? 'aps-block-maint' : 'aps-block-clean'}`}
                            style={{ left: `${(b.start_hour / HORIZON_HOURS) * 100}%`, width: `${(b.hours / HORIZON_HOURS) * 100}%` }}
                            title={tip}
                          >
                            {isMaint && <span className="aps-block-label">{b.label}</span>}
                          </div>
                        );
                      })}
                      {jobs.filter((j) => j.line_code === line.line_code && axisStart(j) != null).map((job) => {
                        const start = axisStart(job) || 0;
                        const duration = Math.max(0.5, Number(job.duration_hours || job.plan_hours || 0.5));
                        const end = axisEnd(job);
                        const span = Math.max(0.5, (end == null ? start + duration : end) - start);
                        const left = (start / HORIZON_HOURS) * 100;
                        const width = Math.min(100 - left, Math.max(1.2, (span / HORIZON_HOURS) * 100));
                        const changed = simChangedIds.has(job.mo_id);
                        const tone = jobTone(job, changed);
                        const dim = onlyAbnormal && tone !== 'late' && tone !== 'shortage' && tone !== 'sim';
                        const draggable = simState.active && !archiveReadonly && !job.is_frozen && job.status === '已排产';
                        return (
                          <div
                            key={job.mo_id}
                            role="button"
                            tabIndex={0}
                            draggable={draggable}
                            className={`aps-job aps-job-${tone} ${draggable ? 'is-draggable' : ''} ${dim ? 'is-dim' : ''}`}
                            style={{ left: `${left}%`, width: `${width}%` }}
                            title={`${jobTooltip(job, tone)}${job.is_frozen ? ' · 冻结期内已锁定' : ''}`}
                            onClick={() => openDrawer(job)}
                            onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') openDrawer(job); }}
                            onDragStart={(e) => { if (!draggable) { e.preventDefault(); return; } setDragJob(job); e.dataTransfer.effectAllowed = 'move'; }}
                            onDragEnd={() => { setDragJob(null); setDragOverLine(null); }}
                          >
                            {job.is_frozen && <LockIcon size={10} />}
                            <span className="aps-job-label">{job.sku_name}</span>
                            {width > 5 && <span className="aps-job-hours">{fmtNum(duration, 1)}h</span>}
                          </div>
                        );
                      })}
                      {simInsert && simInsert.line_code === line.line_code && insertDay >= 0 && (
                        <div
                          className="aps-sim-insert"
                          style={{ left: `${(insertStart / HORIZON_HOURS) * 100}%`, width: `${(insertDuration / HORIZON_HOURS) * 100}%` }}
                          title={`模拟插单：${simInsert.sku_name} ${fmtNum(simInsert.qty)} ${simInsert.kitting_status}`}
                          onClick={() => pushToast('info', `模拟插单 ${simInsert.sku_name} ${fmtNum(simInsert.qty)} · 交期 ${simInsert.due_date} · ${simInsert.kitting_status || '待齐套'}`)}
                        >
                          插单
                        </div>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
          {unscheduled.length > 0 && (
            <div className="aps-queue">
              <div className="aps-queue-head">未排 / 缺料待排 {unscheduled.length} 张 <span className="sub-text">点击查看白盒依据</span></div>
              <div className="aps-queue-list">
                {unscheduled.map((job) => (
                  <button key={job.mo_id} className="aps-queue-chip" onClick={() => openDrawer(job)}>
                    {job.mo_id} · {job.sku_name} · {job.status}
                  </button>
                ))}
              </div>
            </div>
          )}
          {simInsert && (
            <div className="aps-sim-note">
              模拟插单草稿：{simInsert.sku_name} {fmtNum(simInsert.qty)} {unitOfSku(simInsert.sku_id)} · 交期 {simInsert.due_date} · {simInsert.kitting_status || '待齐套'}；仅展示，不写入正式排程。
            </div>
          )}
        </div>
      ) : (
        <div className="card">
          <div className="card-head">
            <h3 className="card-title">排产明细（{tableJobs.length}）</h3>
            <span className="sub-text">正式态只读 · 点击任意行查看「白盒依据」</span>
          </div>
          <div className="tbl-wrap aps-table-wrap">
            <table className="tbl aps-tbl">
              <colgroup>
                <col className="aps-col-mo" /><col className="aps-col-line" /><col className="aps-col-window" />
                <col className="aps-col-hours" /><col className="aps-col-due" /><col className="aps-col-kitting" />
                <col className="aps-col-status" /><col className="aps-col-op" />
              </colgroup>
              <thead>
                <tr>
                  <th>工单号 / SKU</th><th>产线</th><th>排程时段</th><th className="num">工时 / 换线</th>
                  <th className="num">承诺交期 / 余量</th><th>齐套状态</th><th>状态标签</th><th>排产依据</th>
                </tr>
              </thead>
              <tbody>
                {tableJobs.map((job) => {
                  const changed = simChangedIds.has(job.mo_id);
                  const tone = jobTone(job, changed);
                  const margin = job.due_margin_hours;
                  return (
                    <tr
                      key={job.mo_id}
                      className="aps-table-row"
                      tabIndex={0}
                      onClick={() => openDrawer(job)}
                      onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openDrawer(job); } }}
                    >
                      <td>
                        <div className="aps-mo-cell">
                          <strong className="tnum">{job.mo_id}</strong>
                          <span>{job.sku_name}</span>
                        </div>
                        <div className="sub-text tnum">{job.sku_id} · {fmtNum(job.plan_qty)} {unitOf(job)}</div>
                      </td>
                      <td>{job.line_name}</td>
                      <td className="aps-time-cell tnum">{windowText(job)}</td>
                      <td className="num tnum">
                        <div>{fmtNum(job.plan_hours, 1)}h</div>
                        <div className="sub-text">换线 {fmtNum(job.setup_hours, 2)}h</div>
                      </td>
                      <td className="num tnum">
                        <div className={job.on_time ? '' : 'aps-risk-text'}>{job.due_date}</div>
                        <div className={`sub-text ${margin != null && margin < 0 ? 'aps-risk-text' : 'aps-ok-text'}`}>
                          {margin == null ? '余量 —' : `余量 ${margin >= 0 ? '+' : ''}${fmtNum(margin, 1)}h`}
                        </div>
                      </td>
                      <td><span className={`pill ${job.kitting_status === '缺料' ? 'pill-risk' : job.kitting_status === '部分齐套' ? 'pill-warn' : 'pill-ok'}`}>{job.kitting_status || '待确认'}</span></td>
                      <td><span className={toneClass(tone)}>{toneLabel(tone, job)}</span></td>
                      <td>
                        <span className="aps-row-link">查看依据 →</span>
                        {job.multi_stage_note && <div className="sub-text">多工序</div>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <SlideDrawer
        open={Boolean(selectedJob)}
        onClose={() => setSelectedId(null)}
        title={selectedJob ? `${selectedJob.sku_name} · 排产白盒依据` : '排产白盒依据'}
        subtitle={selectedJob ? `${selectedJob.mo_id} · ${selectedJob.line_name} · ${windowText(selectedJob)}` : ''}
        width={520}
      >
        {selectedJob && (
          <div className="aps-drawer">
            <section className="aps-drawer-section">
              <div className="aps-drawer-title">一、物料与齐套约束</div>
              <div className="aps-kv"><span>齐套状态</span><strong className={selectedJob.kitting_status === '缺料' ? 'aps-risk-text' : ''}>{selectedJob.kitting_status || '待确认'}</strong></div>
              <div className="aps-kv"><span>冻结 / 锁定</span><span>{selectedJob.is_frozen ? '已领料锁定，保持原位' : '未锁定，可在模拟态挪动'}</span></div>
              <div className="aps-kv"><span>缺料明细</span><span>{selectedJob.shortage_detail || '无缺料记录'}</span></div>
              {(selectedJob.multi_stage_note || selectedJob.rerouted_from) && (
                <div className="aps-kv">
                  <span>工艺 / 分流</span>
                  <span>
                    {selectedJob.multi_stage_note || '单道工序'}
                    {selectedJob.rerouted_from ? ` · 由 ${selectedJob.rerouted_from} 跨线分流` : ''}
                  </span>
                </div>
              )}
              <div className="aps-drawer-note">物料不齐套时系统只生成待排建议，不会为了凑排程强行占用库存。</div>
              {(selectedJob.status === '缺料待排' || selectedJob.kitting_status === '缺料') && (
                <button className="btn btn-sm btn-soft aps-drawer-jump" onClick={() => navigate('/sop?tab=material&onlyRisk=1')}>
                  去库存核对缺料与在途 ETA →
                </button>
              )}
            </section>
            <section className="aps-drawer-section">
              <div className="aps-drawer-title">二、换线与清洗规则</div>
              <div className="aps-kv"><span>换线规则</span><span>{selectedJob.changeover_rule || '常规换线'}</span></div>
              <div className="aps-kv"><span>换线耗时</span><span>{fmtNum(selectedJob.setup_hours, 2)} h{selectedJob.setup_type ? ` · ${selectedJob.setup_type}` : ''}</span></div>
              <div className="aps-kv"><span>工单计划工时</span><span>{fmtNum(selectedJob.plan_hours, 1)} h</span></div>
              <div className="aps-drawer-note">换线清洗块按时间轴灰斜纹展示；CIP 深度清洗会单独占用换线时段。</div>
            </section>
            <section className="aps-drawer-section">
              <div className="aps-drawer-title">三、交期差账与建议</div>
              <div className="aps-kv"><span>预计完工</span><span>{windowText(selectedJob)}</span></div>
              <div className="aps-kv"><span>承诺交期</span><strong className={selectedJob.on_time ? '' : 'aps-risk-text'}>{selectedJob.due_date}</strong></div>
              <div className="aps-kv"><span>交期余量</span><strong className={(selectedJob.due_margin_hours ?? 0) < 0 ? 'aps-risk-text' : 'aps-ok-text'}>{selectedJob.due_margin_hours == null ? '—' : `${fmtNum(selectedJob.due_margin_hours, 1)} h`}</strong></div>
              <div className="aps-kv"><span>交期结论</span><strong className={selectedJob.on_time ? 'aps-ok-text' : 'aps-risk-text'}>{selectedJob.on_time ? '预计按期' : '预计延期'}</strong></div>
              <div className="aps-drawer-note">{selectedJob.reason || '按交期顺序排入，未发现额外冲突。'}</div>
            </section>

            {simState.active && !archiveReadonly && (
              <section className="aps-drawer-section">
                <div className="aps-drawer-title">模拟态 · 调整该工单</div>
                {selectedJob.is_frozen && (
                  <div className="banner banner-warn aps-lock-banner">冻结期内已锁定：该工单已进入执行冻结区，禁止拖拽与调单，模拟重排也保持原位。</div>
                )}
                <div className="aps-drawer-form">
                  <label>改到哪条产线
                    <select value={moveLine || selectedJob.line_code} disabled={selectedJob.is_frozen} onChange={(e) => setMoveLine(e.target.value)}>
                      {allowedLines.map((line) => <option key={line.line_code} value={line.line_code}>{line.line_name}</option>)}
                    </select>
                  </label>
                  <label>开工日期
                    <select
                      value={moveDay}
                      disabled={selectedJob.is_frozen}
                      onChange={(e) => {
                        const day = Number(e.target.value);
                        const clock = Math.min(moveClock, day === DAYS - 1 ? 15.5 : 16);
                        setMoveStart(String(day * HOURS_PER_DAY + (clock - 8)));
                      }}
                    >
                      {Array.from({ length: DAYS }, (_, i) => (
                        <option key={i} value={i}>Day {i + 1} · {shiftIso(weekStart, i).slice(5)}</option>
                      ))}
                    </select>
                  </label>
                  <label>开工时段
                    <select
                      value={moveClock}
                      disabled={selectedJob.is_frozen}
                      onChange={(e) => {
                        const clock = Number(e.target.value);
                        setMoveStart(String(moveDay * HOURS_PER_DAY + (clock - 8)));
                      }}
                    >
                      {Array.from({ length: Math.round((maxClock - 8) * 2) + 1 }, (_, i) => {
                        const clock = 8 + i * 0.5;
                        return <option key={clock} value={clock}>{clockText(clock)}</option>;
                      })}
                    </select>
                  </label>
                </div>
                <div className="aps-drawer-note">
                  目标开工：<strong>{formatHour(moveAxis)}</strong>；按日期与时段调整后只写入模拟草稿，发布前不改变正式排程。
                </div>
                <div className="aps-actions">
                  <button className="btn btn-sm btn-soft" disabled={selectedJob.is_frozen} onClick={applyDrawerMove}>写入模拟草稿</button>
                  <button className="btn btn-sm btn-primary" disabled={selectedJob.is_frozen} onClick={syncMoveToSimBar}>同步到模拟条</button>
                </div>
              </section>
            )}
            {!simState.active && (
              <div className="banner banner-info">正式版严格只读：点击工具栏「模拟调整排产」后才能拖拽或改开工时刻。</div>
            )}
          </div>
        )}
      </SlideDrawer>
    </div>
  );
}
