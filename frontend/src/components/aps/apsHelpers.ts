import type { ApsJob, DailyCalendarCell, DayLabel, TimelineBlock } from '../ApsInterventionModals';
import type { ElasticCipPreview, JobTone, LaneLayoutResult, LiveRippleResult, PlacedBlock, RippledJobPreview, VisualSegment } from './apsTypes';

export const DEFAULT_HORIZON_DAYS = 14;
export const QUICK_HORIZONS = [3, 7, 14, 21, 30] as const;
export const LANE_ROW_PAD = 6;
export const LANE_ITEM_H = 30;
export const LANE_ROW_GAP = 5;
export const LANE_ROW_STRIDE = LANE_ITEM_H + LANE_ROW_GAP;
export const LANE_GAP_PCT = 0.15;
export const CIP_INNER_GAP_PCT = 0.22;
export const MAX_NUDGE_PCT = 1.6;

export function layoutLaneItems(
  jobs: ApsJob[],
  cips: TimelineBlock[],
  maints: TimelineBlock[],
  totalAxisH: number,
  minHeight = 46,
): LaneLayoutResult {
  const safeAxis = Math.max(1, totalAxisH);
  const toPct = (h: number) => Math.max(0, Math.min(100, (h / safeAxis) * 100));

  const cipByMo = new Map<string, TimelineBlock>();
  const orphanCips: TimelineBlock[] = [];
  const jobMoSet = new Set(jobs.map((j) => j.mo_id));
  cips.forEach((cb) => {
    if (cb.mo_id && jobMoSet.has(cb.mo_id) && !cipByMo.has(cb.mo_id)) {
      cipByMo.set(cb.mo_id, cb);
    } else if (!cb.mo_id) {
      orphanCips.push(cb);
    }
  });

  type Unit =
    | { kind: 'maint'; desiredLeft: number; width: number; startH: number; endH: number; maint: TimelineBlock; key: string }
    | { kind: 'orphanCip'; desiredLeft: number; width: number; startH: number; endH: number; cip: TimelineBlock; key: string }
    | {
        kind: 'job';
        desiredLeft: number;
        totalWidth: number;
        cipWidth: number;
        jobWidth: number;
        startH: number;
        endH: number;
        cip?: TimelineBlock;
        job: ApsJob;
        key: string;
      };

  const units: Unit[] = [];

  maints.forEach((mb, idx) => {
    const startPct = toPct(mb.start_hour);
    const rawW = (Math.max(1, mb.hours) / safeAxis) * 100;
    const width = Math.max(2.2, Math.min(100 - startPct, rawW));
    units.push({ kind: 'maint', desiredLeft: startPct, width, startH: mb.start_hour, endH: mb.start_hour + Math.max(1, mb.hours), maint: mb, key: `m-${mb.id ?? idx}` });
  });

  orphanCips.forEach((cb, idx) => {
    const startPct = toPct(cb.start_hour);
    const width = cb.type === 'cip' ? 1.6 : 1.1;
    units.push({ kind: 'orphanCip', desiredLeft: startPct, width, startH: cb.start_hour, endH: cb.start_hour + Math.max(0.25, cb.hours || 0.3), cip: cb, key: `oc-${idx}` });
  });

  jobs.forEach((job) => {
    const startH = job.axis_start_hour ?? 0;
    const endH =
      job.axis_end_hour !== null && job.axis_end_hour !== undefined && job.axis_end_hour > startH
        ? job.axis_end_hour
        : startH + Math.max(1.0, job.duration_hours || job.plan_hours || 4);
    const jobStartPct = toPct(startH);
    const jobEndPct = toPct(endH);
    const cip = cipByMo.get(job.mo_id);

    if (cip) {
      const cipW = cip.type === 'cip' ? 1.5 : 1.05;
      const cipStartPct = Math.min(jobStartPct, toPct(cip.start_hour));
      const desiredJobLeft = cipStartPct + cipW + CIP_INNER_GAP_PCT;
      const rawJobW = Math.max(1.8, jobEndPct - desiredJobLeft);
      const totalWidth = cipW + CIP_INNER_GAP_PCT + rawJobW;
      units.push({
        kind: 'job',
        desiredLeft: cipStartPct,
        totalWidth,
        cipWidth: cipW,
        jobWidth: rawJobW,
        startH: Math.min(startH, cip.start_hour),
        endH,
        cip,
        job,
        key: job.mo_id,
      });
    } else {
      const rawJobW = Math.max(1.8, jobEndPct - jobStartPct);
      units.push({
        kind: 'job',
        desiredLeft: jobStartPct,
        totalWidth: rawJobW,
        cipWidth: 0,
        jobWidth: rawJobW,
        startH,
        endH,
        job,
        key: job.mo_id,
      });
    }
  });

  units.sort((a, b) => {
    if (Math.abs(a.startH - b.startH) > 0.01) return a.startH - b.startH;
    const rank = (k: Unit['kind']) => (k === 'maint' ? 0 : k === 'orphanCip' ? 1 : 2);
    return rank(a.kind) - rank(b.kind);
  });

  const subLaneEnds: number[] = [-LANE_GAP_PCT];
  const subLaneRealEndH: number[] = [-1];
  const blocks: PlacedBlock[] = [];

  for (const u of units) {
    const unitW = u.kind === 'job' ? u.totalWidth : u.width;
    let chosenLane = -1;
    let placedLeft = u.desiredLeft;

    const slotPref = u.kind === 'job' && (u.job.station_slot ?? 1) >= 2 ? (u.job.station_slot ?? 1) - 1 : -1;
    if (slotPref >= 0) {
      while (subLaneEnds.length <= slotPref) {
        subLaneEnds.push(-LANE_GAP_PCT);
        subLaneRealEndH.push(-1);
      }
      chosenLane = slotPref;
      placedLeft = Math.max(0, u.desiredLeft);
    } else {
      // 核心修复：若真实排程时间不重叠（串行先后衔接），强制留在同一泳道，绝不因视觉最小宽度把串行工单挤到第 2 行造成假重叠！
      for (let li = 0; li < subLaneEnds.length; li += 1) {
        const minAllowed = subLaneEnds[li] + LANE_GAP_PCT;
        if (u.desiredLeft >= minAllowed) {
          chosenLane = li;
          placedLeft = u.desiredLeft;
          break;
        }
        if (u.kind === 'job' && u.startH >= subLaneRealEndH[li] - 0.05) {
          chosenLane = li;
          placedLeft = Math.min(minAllowed, Math.max(0, 99.8 - Math.min(unitW, 2.0)));
          break;
        }
        if (minAllowed - u.desiredLeft <= MAX_NUDGE_PCT && minAllowed + unitW <= 99.8) {
          chosenLane = li;
          placedLeft = minAllowed;
          break;
        }
      }
    }

    if (chosenLane === -1) {
      chosenLane = subLaneEnds.length;
      subLaneEnds.push(-LANE_GAP_PCT);
      subLaneRealEndH.push(-1);
      placedLeft = Math.max(0, u.desiredLeft);
    }

    const minLaneLeft = Math.max(0, subLaneEnds[chosenLane] + LANE_GAP_PCT);
    placedLeft = Math.max(minLaneLeft, placedLeft);
    const maxAvailW = Math.max(1.4, 99.8 - placedLeft);

    if (u.kind === 'maint') {
      const w = Math.min(u.width, maxAvailW);
      blocks.push({ key: u.key, kind: 'maint', leftPct: placedLeft, widthPct: w, subLane: chosenLane, maint: u.maint });
      subLaneEnds[chosenLane] = placedLeft + w;
      subLaneRealEndH[chosenLane] = Math.max(subLaneRealEndH[chosenLane], u.endH);
    } else if (u.kind === 'orphanCip') {
      const w = Math.min(u.width, maxAvailW);
      blocks.push({ key: u.key, kind: 'cip', leftPct: placedLeft, widthPct: w, subLane: chosenLane, cip: u.cip });
      subLaneEnds[chosenLane] = placedLeft + w;
      subLaneRealEndH[chosenLane] = Math.max(subLaneRealEndH[chosenLane], u.endH);
    } else if (u.cip) {
      const cipW = Math.min(u.cipWidth, maxAvailW * 0.4);
      const jobLeft = placedLeft + cipW + CIP_INNER_GAP_PCT;
      const jobW = Math.max(1.5, Math.min(u.jobWidth, 99.8 - jobLeft));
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
      subLaneRealEndH[chosenLane] = Math.max(subLaneRealEndH[chosenLane], u.endH);
    } else {
      const jobW = Math.max(1.5, Math.min(u.jobWidth, maxAvailW));
      blocks.push({
        key: u.job.mo_id,
        kind: 'job',
        leftPct: placedLeft,
        widthPct: jobW,
        subLane: chosenLane,
        job: u.job,
      });
      subLaneEnds[chosenLane] = placedLeft + jobW;
      subLaneRealEndH[chosenLane] = Math.max(subLaneRealEndH[chosenLane], u.endH);
    }
  }

  const subLaneCount = Math.max(1, subLaneEnds.length);
  const trackHeight = Math.max(
    minHeight,
    LANE_ROW_PAD * 2 + subLaneCount * LANE_ITEM_H + (subLaneCount - 1) * LANE_ROW_GAP,
  );
  return { blocks, subLaneCount, trackHeight };
}

export { compareLineCode } from '../../utils/lineCode';

export function formatLineDisplay(lineCode?: string, lineName?: string): string {
  const lc = String(lineCode || '').trim();
  let ln = String(lineName || '').trim();
  if (!ln) return lc;
  if (lc) {
    const escaped = lc.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
    ln = ln.replace(new RegExp(`^(?:${escaped}\\s+)+`, 'i'), `${lc} `);
    if (ln.toUpperCase().startsWith(lc.toUpperCase())) return ln;
    return `${lc} ${ln}`;
  }
  return ln;
}

export function isJobInFreezeZone(job: ApsJob, freezeDays: number, freezeMode = 'hybrid'): boolean {
  const supUnfrozen = Boolean((job as unknown as Record<string, unknown>).supervisor_unfrozen);
  if (supUnfrozen && !job.is_frozen) return false;
  if (job.is_frozen || job.locked) return true;
  if (freezeMode === 'order_status') return false;
  if (freezeDays > 0 && job.start_day !== null && job.start_day < freezeDays) return true;
  return false;
}

export function isJobQmsHeld(job: ApsJob): boolean {
  const rec = job as unknown as Record<string, unknown>;
  return Boolean(rec.qms_blocked) || Number(rec.qms_quarantined_qty || 0) > 0;
}

export function getJobTone(job: ApsJob, freezeDays: number, simChanged: boolean): JobTone {
  if (job.freeze_broken_by_downtime) return 'sim';
  if (isJobInFreezeZone(job, freezeDays)) return 'locked';
  if (simChanged) return 'sim';
  if (job.status === '缺料待排' || job.kitting_status === '缺料' || job.kitting_status === '部分齐套' || isJobQmsHeld(job)) return 'shortage';
  if (job.status === '排不下' || job.status === '产能溢出') return 'overflow';
  if (job.on_time === false) return 'late';
  return 'normal';
}

export function toneLabel(tone: JobTone): string {
  if (tone === 'locked') return '冻结锁定';
  if (tone === 'sim') return '推演草稿';
  if (tone === 'shortage') return '缺料拦截';
  if (tone === 'overflow') return '产能溢出（排不下）';
  if (tone === 'late') return '预计延期';
  return '正常排产';
}

export function tonePill(tone: JobTone): string {
  if (tone === 'locked') return 'pill pill-lock';
  if (tone === 'sim') return 'pill pill-sim';
  if (tone === 'shortage') return 'pill pill-warn';
  if (tone === 'overflow') return 'pill pill-warn';
  if (tone === 'late') return 'pill pill-risk';
  return 'pill pill-ok';
}

function fmtShortHours(val: number): string {
  const n = Number.isFinite(val) ? val : 0;
  return Math.abs(n - Math.round(n)) < 0.05 ? String(Math.round(n)) : n.toFixed(1);
}

export function shiftShortLabel(cell: DailyCalendarCell): string {
  if (cell.is_off) return cell.is_custom ? '停线' : '休';
  if (cell.is_overloaded) return `超${Math.round(cell.load_pct)}%`;
  const used = fmtShortHours(cell.used_hours);
  const cap = fmtShortHours(cell.cap_hours);
  if (cell.shift_mode === 'two_shift' || cell.shift_mode === 'double_shift' || cell.shift_mode === 'triple_shift' || cell.cap_hours >= 20) {
    return `两班 ${used}/${cap}`;
  }
  if (cell.shift_mode === 'day_plus_half_night' || (cell.cap_hours > 12.5 && cell.cap_hours < 20)) {
    return `白+晚 ${used}/${cap}`;
  }
  if (cell.cap_hours >= 11 && cell.cap_hours <= 12.5) {
    return `白 ${used}/${cap}h`;
  }
  return `${used}/${cap}h`;
}

export function formatShiftClock(offsetHours: number, shiftStartHour = 8): string {
  const safeOffset = Math.max(0, Number.isFinite(offsetHours) ? offsetHours : 0);
  const totalMin = Math.round((shiftStartHour + safeOffset) * 60);
  const hh = Math.floor(totalMin / 60) % 24;
  const mm = totalMin % 60;
  return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`;
}

interface AxisInterval {
  start: number;
  end: number;
}

const ALLERGEN_RE = /(坚果|核桃|杏仁|腰果|开心果|花生|乳|奶|芝士|蛋)/;

function subtractIntervals(start: number, end: number, cutouts: AxisInterval[]): AxisInterval[] {
  if (end <= start) return [];
  const merged: AxisInterval[] = [];
  const sorted = cutouts
    .map((c) => ({ start: Math.max(start, c.start), end: Math.min(end, c.end) }))
    .filter((c) => c.end - c.start > 0.02)
    .sort((a, b) => a.start - b.start);
  for (const c of sorted) {
    if (merged.length === 0 || c.start > merged[merged.length - 1].end + 0.01) {
      merged.push(c);
    } else {
      merged[merged.length - 1].end = Math.max(merged[merged.length - 1].end, c.end);
    }
  }
  const out: AxisInterval[] = [];
  let cursor = start;
  for (const c of merged) {
    if (c.start - cursor > 0.02) {
      out.push({ start: cursor, end: c.start });
    }
    cursor = Math.max(cursor, c.end);
  }
  if (end - cursor > 0.02) {
    out.push({ start: cursor, end });
  }
  return out;
}

function buildBlockedWindows(
  dayLabels: DayLabel[],
  hoursPerDay: number,
  maintBlocks: TimelineBlock[],
): AxisInterval[] {
  const safeHpd = Math.max(8, hoursPerDay || 12);
  const blocked: AxisInterval[] = [];
  dayLabels.forEach((d, idx) => {
    if (d.is_weekend) {
      blocked.push({ start: idx * safeHpd, end: (idx + 1) * safeHpd });
    }
  });
  for (const mb of maintBlocks) {
    const evCat = mb.event_category || (mb.down_type?.includes('预警') ? 'PdM' : mb.down_type?.includes('故障') ? 'BD' : 'PM');
    const evStatus = mb.status || 'active';
    if (evCat === 'PdM' || evStatus === 'degraded') continue;
    const dur = Math.max(0.5, Number(mb.impact_h ?? mb.hours ?? 0));
    blocked.push({ start: mb.start_hour, end: mb.start_hour + dur });
  }
  return blocked;
}

export function advancePastBlocked(
  startHour: number,
  durationHours: number,
  blocked: AxisInterval[],
  totalAxisH: number,
): number {
  let s = Math.max(0, Math.min(Math.max(0, totalAxisH - 0.25), startHour));
  const dur = Math.max(0.25, durationHours);
  const sorted = [...blocked].sort((a, b) => a.start - b.start);
  for (let pass = 0; pass < 8; pass += 1) {
    let shifted = false;
    for (const b of sorted) {
      if (s >= b.start - 0.01 && s < b.end - 0.01) {
        s = b.end;
        shifted = true;
      }
    }
    if (!shifted) break;
  }
  if (s + dur > totalAxisH) return Math.max(0, totalAxisH - dur);
  return s;
}

export function computeVisualSegments(
  startHour: number,
  durationHours: number,
  dayLabels: DayLabel[],
  hoursPerDay: number,
  maintBlocks: TimelineBlock[],
  totalAxisH: number,
): VisualSegment[] {
  const safeTotal = Math.max(1, totalAxisH);
  const safeDur = Math.max(0.5, durationHours);
  const clampedStart = Math.max(0, Math.min(safeTotal - 0.25, startHour));
  const clampedEnd = Math.min(safeTotal, clampedStart + safeDur);
  const blocked = buildBlockedWindows(dayLabels, hoursPerDay, maintBlocks);
  const parts = subtractIntervals(clampedStart, clampedEnd, blocked);
  if (parts.length <= 1) {
    return [
      {
        leftPct: (clampedStart / safeTotal) * 100,
        widthPct: Math.max(1.4, ((clampedEnd - clampedStart) / safeTotal) * 100),
      },
    ];
  }
  return parts.map((p) => ({
    leftPct: (p.start / safeTotal) * 100,
    widthPct: Math.max(0.8, ((p.end - p.start) / safeTotal) * 100),
  }));
}

export function estimateElasticChangeover(
  prevJob: ApsJob | null,
  nextJob: ApsJob,
  changeoverMode = 'allergen_cip',
  triggerKeywords?: string[],
): { hours: number; label: string; kind: 'zero' | 'light' | 'cip' } {
  if (!prevJob) {
    return { hours: 0, label: '首单免洗', kind: 'zero' };
  }
  if (prevJob.sku_id === nextJob.sku_id) {
    return { hours: 0, label: '同品续产 0h', kind: 'zero' };
  }
  const prevCat = String((prevJob as unknown as Record<string, unknown>).category || '');
  const nextCat = String((nextJob as unknown as Record<string, unknown>).category || '');
  const prevText = `${prevJob.sku_name} ${prevCat}`;
  const nextText = `${nextJob.sku_name} ${nextCat}`;
  const matchesAttr = (text: string): boolean => {
    if (triggerKeywords && triggerKeywords.length > 0) {
      return triggerKeywords.some((kw) => Boolean(kw) && text.includes(kw));
    }
    if (changeoverMode === 'mold_tooling' || changeoverMode === 'color_scent_clean') {
      return false;
    }
    return ALLERGEN_RE.test(text);
  };
  const prevHasSensitive = matchesAttr(prevText);
  const nextHasSensitive = matchesAttr(nextText);
  const crossCategory = Boolean(prevCat && nextCat && prevCat !== nextCat);
  if (prevHasSensitive !== nextHasSensitive || crossCategory) {
    return {
      hours: 0.75,
      label: changeoverMode === 'mold_tooling' ? '换模 45m' : changeoverMode === 'color_scent_clean' ? '清罐 45m' : '深度CIP 45m',
      kind: 'cip',
    };
  }
  return { hours: 0.25, label: '轻换线 15m', kind: 'light' };
}

export interface LiveRippleInput {
  draggedJob: ApsJob;
  targetLineCode: string;
  rawAxisHour: number;
  lineJobs: ApsJob[];
  maintBlocks: TimelineBlock[];
  dayLabels: DayLabel[];
  hoursPerDay: number;
  totalAxisH: number;
  freezeDays: number;
  freezeMode: string;
  allowFreezeGapInsert: boolean;
  dragSnapStep: 'free' | '30m' | '1h' | 'snap_prev';
  changeoverMode: string;
}

export function computeLiveRipple(input: LiveRippleInput): LiveRippleResult {
  const {
    draggedJob,
    targetLineCode,
    rawAxisHour,
    lineJobs,
    maintBlocks,
    dayLabels,
    hoursPerDay,
    totalAxisH,
    freezeDays,
    freezeMode,
    allowFreezeGapInsert,
    dragSnapStep,
    changeoverMode,
  } = input;

  const safeHpd = Math.max(8, hoursPerDay || 12);
  const safeTotalH = Math.max(safeHpd, totalAxisH || Math.max(1, dayLabels.length) * safeHpd);
  const durH = Math.max(0.75, Number(draggedJob.duration_hours || draggedJob.plan_hours || 4));
  const blocked = buildBlockedWindows(dayLabels, safeHpd, maintBlocks);

  const others = lineJobs
    .filter((j) => j.mo_id !== draggedJob.mo_id)
    .map((j) => {
      const s = Number(j.axis_start_hour ?? 0);
      const jDur = Math.max(0.75, Number(j.duration_hours || j.plan_hours || 4));
      const e = j.axis_end_hour !== null && j.axis_end_hour !== undefined && j.axis_end_hour > s ? Number(j.axis_end_hour) : s + jDur;
      return { job: j, start: s, end: e, dur: e - s };
    })
    .sort((a, b) => a.start - b.start);

  let axisHour = Math.max(0, Math.min(safeTotalH - 0.5, rawAxisHour));
  if (dragSnapStep === 'snap_prev') {
    const prevEnd = [...others].map((o) => o.end).reverse().find((eh) => eh <= axisHour + 0.5);
    axisHour = prevEnd !== undefined ? prevEnd : Math.floor(axisHour / safeHpd) * safeHpd;
  } else {
    // 轻度磁吸：距离前单尾部 ≤ 0.3h 自动贴齐
    const nearPrev = others.find((o) => Math.abs(axisHour - o.end) <= 0.3);
    if (nearPrev) {
      axisHour = nearPrev.end;
    }
  }

  const dayIdx = Math.min(Math.max(0, dayLabels.length - 1), Math.max(0, Math.floor(axisHour / safeHpd)));
  const rawHourInDay = Math.max(0, axisHour - dayIdx * safeHpd);
  const stepH = dragSnapStep === '1h' ? 1.0 : dragSnapStep === '30m' ? 0.5 : 0.25;
  const snappedHour = Math.min(
    Math.max(0, safeHpd - 0.25),
    Math.max(0, Math.round(rawHourInDay / stepH) * stepH),
  );
  const snappedAxisH = Math.min(safeTotalH - 0.5, dayIdx * safeHpd + snappedHour);
  const prevItem = [...others].reverse().find((o) => o.end <= snappedAxisH + 0.35) || null;
  const gapHours =
    prevItem && snappedAxisH - prevItem.end >= 0.05 && snappedAxisH - prevItem.end <= safeHpd
      ? Number((snappedAxisH - prevItem.end).toFixed(2))
      : null;

  const cipEst = estimateElasticChangeover(prevItem ? prevItem.job : null, draggedJob, changeoverMode);
  const cipWidthPct = cipEst.hours > 0 ? Math.max(1.2, (cipEst.hours / safeTotalH) * 100) : 0;
  const leftPct = Math.max(0, Math.min(99, (snappedAxisH / safeTotalH) * 100));
  const widthPct = Math.max(2.2, Math.min(100 - leftPct, (durH / safeTotalH) * 100));
  const elasticCip: ElasticCipPreview = {
    leftPct: Math.max(0, leftPct - cipWidthPct),
    widthPct: cipWidthPct,
    hours: cipEst.hours,
    label: cipEst.label,
    kind: cipEst.kind,
  };

  const d = dayLabels[dayIdx];
  const isFreezeBlocked =
    dayIdx < freezeDays && (freezeMode === 'fixed_days' || (freezeMode === 'hybrid' && !allowFreezeGapInsert));
  const frozenCollision = others.find(
    (o) =>
      isJobInFreezeZone(o.job, freezeDays, freezeMode) &&
      snappedAxisH < o.end - 0.05 &&
      snappedAxisH + durH > o.start + 0.05,
  );
  const isForbidden = Boolean(isFreezeBlocked || frozenCollision);
  const forbiddenReason = isFreezeBlocked
    ? `冻结区 D1–D${freezeDays} 禁落（${d?.date?.slice(5) || ''}）`
    : frozenCollision
      ? `与冻结工单 ${frozenCollision.job.mo_id} 冲突`
      : '';

  // 同线向右实时推挤（Live Ripple）
  const rippledJobs: Record<string, RippledJobPreview> = {};
  if (!isForbidden) {
    let cursor = snappedAxisH + durH;
    let prevForNext: ApsJob = draggedJob;
    for (const o of others) {
      if (isJobInFreezeZone(o.job, freezeDays, freezeMode)) continue;
      if (o.end <= snappedAxisH + 0.05) continue;
      if (o.start < cursor - 0.05) {
        const nextCip = estimateElasticChangeover(prevForNext, o.job, changeoverMode);
        const rawTarget = cursor + nextCip.hours;
        const targetStart = advancePastBlocked(rawTarget, o.dur, blocked, safeTotalH);
        const deltaH = Number((targetStart - o.start).toFixed(2));
        if (deltaH > 0.08) {
          const segs = computeVisualSegments(targetStart, o.dur, dayLabels, safeHpd, maintBlocks, safeTotalH);
          rippledJobs[o.job.mo_id] = {
            moId: o.job.mo_id,
            leftPct: Math.max(0, Math.min(98, (targetStart / safeTotalH) * 100)),
            widthPct: Math.max(2.0, Math.min(100 - (targetStart / safeTotalH) * 100, (o.dur / safeTotalH) * 100)),
            startHour: targetStart,
            deltaHours: deltaH,
            segments: segs,
          };
        }
        cursor = Math.max(cursor, targetStart + o.dur);
        prevForNext = o.job;
      } else {
        cursor = o.end;
        prevForNext = o.job;
      }
    }
  }

  const dragSegments = computeVisualSegments(snappedAxisH, durH, dayLabels, safeHpd, maintBlocks, safeTotalH);

  return {
    lineCode: targetLineCode,
    date: d?.date || '',
    dayIdx,
    startHour: Number(snappedHour.toFixed(2)),
    clockStart: formatShiftClock(snappedHour),
    clockEnd: formatShiftClock(Math.min(safeHpd, snappedHour + durH)),
    gapHours,
    leftPct,
    widthPct,
    dragSegments,
    elasticCip,
    isForbidden,
    forbiddenReason,
    rippledJobs,
    rippleCount: Object.keys(rippledJobs).length,
  };
}
