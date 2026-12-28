export interface BranchOption {
  key?: string;
  label?: string;
}

export interface BranchImpact {
  demand?: string;
  service?: string;
  cost?: string;
  schedule?: string;
  inventory?: string;
  waste?: string;
}

export interface PlanBranchItem {
  branch_id: string;
  parent_branch_id: string;
  base_version_id: string;
  kind: string;
  source: string;
  status: string;
  risk_level: string;
  owner_role: string;
  title: string;
  trigger_reason: string;
  options: Array<BranchOption | string>;
  chosen_option: string;
  impact: BranchImpact;
  snapshot_id: string;
  merged_version_id: string;
  auto_merge_paused: boolean;
  notify_at: string;
  notified_at: string;
  auto_merge_at: string;
  escalate_at: string;
  escalated_at: string;
  created_at: string;
  merged_at: string;
}

export interface OutcomeItem {
  outcome_id: string;
  branch_id: string;
  decision_type: string;
  action: string;
  recommended_option: string;
  chosen_option: string;
  adopted_recommended: number;
  reason: string;
  rating: string;
  actor: string;
  created_at: string;
}

export interface TrustSummary {
  autonomy_mode: string;
  trust_window_days: number;
  trust_min_samples: number;
  trust_adoption_threshold: number;
  sample_count: number;
  adopted_count: number;
  adoption_rate_pct: number;
  recommend_upgrade: boolean;
  upgrade_hint: string;
  auto_merges_today: number;
  max_auto_merges_per_day: number;
  recent_outcomes: OutcomeItem[];
}

export interface AutonomyPolicyState {
  autonomy_mode: string;
  mode_label?: string;
  max_demand_total_delta_pct: number;
  max_aps_ot_cost_increase: number;
  auto_merge_delay_minutes: number;
  auto_merge_clock_mode: string;
  auto_merge_work_start: string;
  auto_merge_work_end: string;
  auto_merge_risk_ceiling: string;
  revert_window_hours: number;
  max_auto_merges_per_day: number;
  trust_window_days: number;
  trust_min_samples: number;
  trust_adoption_threshold: number;
}

export interface AutoPlanScheduleState {
  is_enabled: boolean;
  cadence: string;
  run_weekday: number;
  run_time: string;
  interval_hours: number;
  factory: string;
  notify_mode: string;
  notify_time: string;
  quiet_hours_start: string;
  quiet_hours_end: string;
  remind_before_auto_merge_minutes: number;
  escalate_after_minutes: number;
  escalate_target_role: string;
  next_run_at: string;
  last_run_at: string;
}

export const MODE_BADGE_MAP: Record<string, { label: string; tone: string }> = {
  strict: { label: '严格逐项确认', tone: 'pill-warn' },
  branch_confirm: { label: 'L1 · 分支确认（默认）', tone: 'pill-info' },
  timeout_auto_merge: { label: 'L1.5 · 超时自动合并', tone: 'pill-warn' },
  exception_auto: { label: 'L2 · 护栏自动合并', tone: 'pill-ok' },
  high_auto: { label: '高度自治模式', tone: 'pill-ok' },
};

export const IMPACT_KEY_LABEL: Record<string, string> = {
  demand: '需求影响',
  service: '交付与齐套',
  inventory: '库存水位',
  waste: '临期/呆滞与报废',
  cost: '成本与加班',
  schedule: '排产与负荷',
};

export const CADENCE_LABEL: Record<string, string> = {
  daily: '每天',
  weekdays: '仅工作日',
  weekly: '每周',
  interval_hours: '按小时定间隔',
};

export const OUTCOME_ACTION_LABEL: Record<string, string> = {
  merged: '已确认合并',
  auto_merged: '已自动合并',
  rejected: '已驳回',
  reverted: '已撤销',
  forked: '已修订派生',
};

export function formatCountdown(isoTarget: string, nowMs: number): string {
  if (!isoTarget) return '';
  const norm = isoTarget.replace(' ', 'T');
  const targetMs = Date.parse(norm);
  if (Number.isNaN(targetMs)) return isoTarget.slice(11, 16);
  const diffSec = Math.max(0, Math.floor((targetMs - nowMs) / 1000));
  const hh = Math.floor(diffSec / 3600);
  const mm = Math.floor((diffSec % 3600) / 60);
  return `${String(hh).padStart(2, '0')}:${String(mm).padStart(2, '0')}`;
}

export interface LiveDecisionSummary {
  totalCount: number;
  highCount: number;
  mediumCount: number;
  autoResolvedCases: number;
}

export interface AutonomyBranchPanelProps {
  liveDecisionSummary?: LiveDecisionSummary;
  activeZoneFilter?: 'all' | 'red' | 'yellow';
  onSelectZone?: (zone: 'all' | 'red' | 'yellow') => void;
}
