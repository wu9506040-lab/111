import { useEffect, useMemo, useState } from 'react';
import { fmtNum } from '../api/client';

export interface DayLabel {
  label: string;
  date: string;
  is_weekend: boolean;
}

export interface ApsJob {
  mo_id: string;
  sku_id: string;
  sku_name: string;
  line_code: string;
  line_name: string;
  factory_code?: string;
  plan_qty: number;
  plan_hours: number;
  setup_hours: number;
  setup_type?: string;
  net_rate?: number;
  is_frozen: boolean;
  locked?: boolean;
  is_locked?: boolean;
  pinned_start_hour?: number | null;
  stage_label?: string;
  order_level?: string;
  conflict_reasons?: string[];
  start_day: number | null;
  end_day?: number | null;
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
  root_cause_type?: string;
  root_cause_detail?: string;
}

export interface LineLoad {
  line_code: string;
  line_name: string;
  factory_code?: string;
  category?: string;
  load_pct: number;
  scheduled_hours: number;
  available_hours: number;
  job_count: number;
  overflow_count?: number;
  shortage_count?: number;
}

export interface TimelineBlock {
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
  down_type?: string;
}

export interface DailyCalendarCell {
  day_idx: number;
  plan_date: string;
  shift_mode: string;
  is_custom: boolean;
  is_off: boolean;
  base_hours: number;
  overtime_hours: number;
  downtime_hours: number;
  cap_hours: number;
  used_hours: number;
  used_qty: number;
  sku_count: number;
  load_pct: number;
  is_overloaded: boolean;
}

export interface SkuLineRowMeta {
  sku_id: string;
  sku_name: string;
  line_code: string;
  net_rate: number;
  eff_factor: number;
  is_primary: boolean;
  job_count: number;
  total_qty: number;
  total_hours: number;
}

export interface SkuLineRateEntry {
  sku_id: string;
  sku_name: string;
  line_code: string;
  line_name: string;
  net_rate: number;
  eff_factor: number;
  is_primary: boolean;
  daily_capacity_cases: number;
  is_custom: boolean;
}

export interface UndoStackItem {
  snapshot_id: string;
  action_label: string;
  target_ref: string;
  actor: string;
  created_at: string;
}

export interface AvailableSkuItem {
  sku_id: string;
  sku_name: string;
  main_line: string;
  category: string;
  unit: string;
}

export interface DailyPlanRow {
  plan_date: string;
  day_label: string;
  workshop_name: string;
  line_code: string;
  line_name: string;
  shift_label: string;
  day_cap_hours: number;
  day_load_pct: number;
  mo_id: string;
  sku_id: string;
  sku_name: string;
  daily_qty: number;
  daily_hours: number;
  net_rate: number;
  setup_note: string;
  due_date: string;
  is_frozen: boolean;
  check_status: string;
}

export interface DispatchRow {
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

export interface PickingRow {
  mo_id: string;
  line_name: string;
  start_date: string;
  sku_id: string;
  sku_name: string;
  stage_name?: string;
  material_id: string;
  material_name: string;
  required_qty: number;
  unit: string;
  on_hand: number;
  status: string;
}

export interface ExpediteAlternateRow {
  mo_id?: string;
  sku_id?: string;
  sku_name?: string;
  line_name?: string;
  due_date?: string;
  supplier?: string;
  material_id: string;
  material_name: string;
  required_qty?: number;
  on_hand?: number;
  in_transit?: number;
  shortage_gap?: number;
  shortage_qty?: number;
  unit: string;
  current_eta?: string;
  eta_date?: string;
  impacted_mos?: string[];
  has_alternate?: boolean;
  alt_material_id?: string;
  alt_material_name?: string;
  alt_enabled?: boolean;
  recommended_action?: string;
  action_suggestion?: string;
}

export interface DispatchSheetData {
  factory: string;
  target_date: string;
  line_code?: string;
  available_dates: string[];
  available_lines?: { line_code: string; line_name: string }[];
  summary: {
    total_orders: number;
    total_daily_rows?: number;
    total_qty: number;
    total_hours: number;
    total_materials: number;
    expedite_count?: number;
  };
  daily_plan_rows?: DailyPlanRow[];
  dispatch_rows: DispatchRow[];
  picking_rows: PickingRow[];
  expedite_and_alternate_rows?: ExpediteAlternateRow[];
  abnormal_items?: {
    mo_id: string;
    sku_id: string;
    sku_name: string;
    line_code: string;
    due_date: string;
    status: string;
    root_cause_type: string;
    root_cause_detail: string;
  }[];
}

export interface ShortageChannelRow {
  channel_name: string;
  priority_rank: number;
  share_pct: number;
  demand_qty: number;
  allocated_qty: number;
  shortage_qty: number;
  fill_rate_pct: number;
  status: string;
}

export interface ShortageSkuItem {
  sku_id: string;
  sku_name: string;
  category: string;
  main_line: string;
  demand_qty: number;
  supply_qty: number;
  shortage_qty: number;
  fill_rate_pct: number;
  channels: ShortageChannelRow[];
}

export interface ShortageAllocationBoard {
  factory: string;
  weeks: string[];
  shortage_sku_count: number;
  total_shortage_qty: number;
  items: ShortageSkuItem[];
}

const SHIFT_PRESETS: { value: string; label: string; base: number; ot: number; off: boolean }[] = [
  { value: 'standard', label: '常规单班（8h）', base: 8, ot: 0, off: false },
  { value: 'overtime_2h', label: '平日加班 +2h（10h）', base: 8, ot: 2, off: false },
  { value: 'overtime_4h', label: '平日加班 +4h（12h）', base: 8, ot: 4, off: false },
  { value: 'double_shift', label: '双班满开（16h）', base: 16, ot: 0, off: false },
  { value: 'triple_shift', label: '三班连轴（22h）', base: 22, ot: 0, off: false },
  { value: 'weekend_open', label: '周末开班（8+2h）', base: 8, ot: 2, off: false },
  { value: 'shutdown', label: '计划停线 / 休班（0h）', base: 0, ot: 0, off: true },
];

export function DailyShiftModal({
  open,
  lineCode,
  lineName,
  cell,
  dayLabels = [],
  busy,
  onClose,
  onSubmit,
  onSubmitBatch,
}: {
  open: boolean;
  lineCode: string;
  lineName: string;
  cell: DailyCalendarCell | null;
  dayLabels?: DayLabel[];
  busy: boolean;
  onClose: () => void;
  onSubmit: (payload: {
    line_code: string;
    plan_date: string;
    shift_mode: string;
    base_hours: number;
    overtime_hours: number;
    is_off: boolean;
    notes: string;
  }) => void;
  onSubmitBatch?: (payload: {
    line_code: string;
    plan_dates: string[];
    shift_mode: string;
    base_hours: number;
    overtime_hours: number;
    is_off: boolean;
    notes: string;
  }) => void;
}) {
  const [shiftMode, setShiftMode] = useState('standard');
  const [baseHours, setBaseHours] = useState(8);
  const [otHours, setOtHours] = useState(0);
  const [notes, setNotes] = useState('');
  const [batchMode, setBatchMode] = useState(false);
  const [selectedDates, setSelectedDates] = useState<string[]>([]);

  useEffect(() => {
    if (!cell) return;
    const matched = SHIFT_PRESETS.find((p) => p.value === cell.shift_mode);
    setShiftMode(matched ? matched.value : cell.is_off ? 'shutdown' : 'standard');
    setBaseHours(cell.base_hours);
    setOtHours(cell.overtime_hours);
    setNotes('');
    setBatchMode(false);
    setSelectedDates([cell.plan_date]);
  }, [cell]);

  if (!open || !cell) return null;

  const isOff = shiftMode === 'shutdown';
  const activeDates = batchMode && selectedDates.length > 0 ? selectedDates : [cell.plan_date];
  const estExtraCost = isOff ? 0 : Math.round((Math.max(0, baseHours - 8) * 0.35 + otHours) * 1240) * activeDates.length;

  const toggleDate = (dt: string) => {
    setSelectedDates((prev) => (prev.includes(dt) ? prev.filter((x) => x !== dt) : [...prev, dt]));
  };

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 520 }} onClick={(e) => e.stopPropagation()} data-modal="daily-shift">
        <div className="modal-head">
          <div>
            <strong>单线班次与加班调节 · {lineName} ({lineCode})</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              仅作用于 {lineCode} 本产线，不影响其他产线 · 日期 {cell.plan_date}（D{cell.day_idx + 1}）· 已占 {fmtNum(cell.used_hours, 1)}h / 上限 {fmtNum(cell.cap_hours, 1)}h
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          {dayLabels.length > 1 && onSubmitBatch && (
            <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', marginBottom: 10 }}>
              <div className="seg-group">
                <button type="button" className={`seg-btn ${!batchMode ? 'active' : ''}`} onClick={() => setBatchMode(false)}>
                  单日调班
                </button>
                <button type="button" className={`seg-btn ${batchMode ? 'active' : ''}`} data-shift-batch-tab="1" onClick={() => setBatchMode(true)}>
                  批量多日排班
                </button>
              </div>
              {batchMode && (
                <div style={{ display: 'flex', gap: 5 }}>
                  <button
                    type="button"
                    className="btn btn-xs"
                    onClick={() => setSelectedDates(dayLabels.filter((d) => d.is_weekend).map((d) => d.date))}
                  >
                    全选周末
                  </button>
                  <button
                    type="button"
                    className="btn btn-xs"
                    onClick={() => setSelectedDates(dayLabels.slice(0, 7).map((d) => d.date))}
                  >
                    首周7天
                  </button>
                </div>
              )}
            </div>
          )}

          {batchMode && dayLabels.length > 0 && (
            <div style={{ marginBottom: 10 }}>
              <div className="sub-text">勾选要批量应用班次的日期（已选 {selectedDates.length} 天，单次撤销可整批回退）：</div>
              <div className="v3-batch-days-grid">
                {dayLabels.map((d) => {
                  const picked = selectedDates.includes(d.date);
                  return (
                    <button
                      key={d.date}
                      type="button"
                      className={`v3-batch-day-chip ${picked ? 'is-picked' : ''}`}
                      data-batch-date={d.date}
                      onClick={() => toggleDate(d.date)}
                    >
                      {d.date.slice(5)} {d.is_weekend ? '休' : ''}
                    </button>
                  );
                })}
              </div>
            </div>
          )}

          <div className="v3-shift-presets">
            {SHIFT_PRESETS.map((p) => (
              <button
                key={p.value}
                type="button"
                className={`btn btn-xs ${shiftMode === p.value ? 'btn-primary' : ''}`}
                data-shift-preset={p.value}
                onClick={() => {
                  setShiftMode(p.value);
                  setBaseHours(p.base);
                  setOtHours(p.ot);
                }}
              >
                {p.label}
              </button>
            ))}
          </div>
          <div className="sim-form-grid" style={{ marginTop: 12 }}>
            <label className="sim-field">
              <span>正班工时（h）</span>
              <input
                type="number"
                min={0}
                max={24}
                step={1}
                disabled={isOff}
                value={baseHours}
                onChange={(e) => setBaseHours(Math.max(0, Math.min(24, Number(e.target.value) || 0)))}
              />
            </label>
            <label className="sim-field">
              <span>加班工时（h）</span>
              <input
                type="number"
                min={0}
                max={12}
                step={0.5}
                disabled={isOff}
                value={otHours}
                onChange={(e) => setOtHours(Math.max(0, Math.min(12, Number(e.target.value) || 0)))}
              />
            </label>
          </div>
          <label className="sim-field" style={{ marginTop: 10 }}>
            <span>调班/加班备注（可选）</span>
            <input
              type="text"
              placeholder="如：大促保交期临时开双班 / 订单回落周日停线"
              value={notes}
              onChange={(e) => setNotes(e.target.value)}
            />
          </label>
          <div className="v3-modal-hint tnum" style={{ marginTop: 10 }}>
            适用天数：<strong>{activeDates.length} 天</strong> · 单日上限：<strong>{isOff ? '0 h（停线）' : `${fmtNum(Math.max(0, baseHours + otHours), 1)} h`}</strong>
            · 预计额外班次/加班成本：<strong>¥{fmtNum(estExtraCost, 0)}</strong>
          </div>
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || (batchMode && selectedDates.length === 0)}
            data-daily-shift-save="1"
            onClick={() => {
              if (batchMode && onSubmitBatch && selectedDates.length > 0) {
                onSubmitBatch({
                  line_code: lineCode,
                  plan_dates: selectedDates,
                  shift_mode: shiftMode,
                  base_hours: isOff ? 0 : baseHours,
                  overtime_hours: isOff ? 0 : otHours,
                  is_off: isOff,
                  notes,
                });
              } else {
                onSubmit({
                  line_code: lineCode,
                  plan_date: cell.plan_date,
                  shift_mode: shiftMode,
                  base_hours: isOff ? 0 : baseHours,
                  overtime_hours: isOff ? 0 : otHours,
                  is_off: isOff,
                  notes,
                });
              }
            }}
          >
            {busy ? '正在重算…' : batchMode ? `批量应用 ${selectedDates.length} 天并重算` : '应用班次并重算产能'}
          </button>
        </div>
      </div>
    </div>
  );
}

export function SkuRateModal({
  open,
  skuId,
  skuName,
  lineCode,
  lineName,
  currentRate,
  busy,
  onClose,
  onSubmit,
}: {
  open: boolean;
  skuId: string;
  skuName: string;
  lineCode: string;
  lineName: string;
  currentRate: number;
  busy: boolean;
  onClose: () => void;
  onSubmit: (payload: { sku_id: string; line_code: string; net_rate: number }) => void;
}) {
  const [rate, setRate] = useState(currentRate || 60);

  useEffect(() => {
    setRate(currentRate || 60);
  }, [currentRate, skuId, lineCode]);

  if (!open) return null;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 440 }} onClick={(e) => e.stopPropagation()} data-modal="sku-rate">
        <div className="modal-head">
          <div>
            <strong>调整 SKU 工艺节拍 / 效率</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              {skuId} {skuName} @ {lineName} ({lineCode})
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          <label className="sim-field">
            <span>独立生产节拍（箱 / 小时）</span>
            <input
              type="number"
              min={10}
              max={600}
              step={5}
              value={rate}
              data-sku-rate-input="1"
              onChange={(e) => setRate(Math.max(5, Number(e.target.value) || 0))}
            />
          </label>
          <div className="v3-shift-presets" style={{ marginTop: 10 }}>
            {[0.75, 0.9, 1.0, 1.25, 1.5].map((f) => {
              const targetR = Math.round(Math.max(10, (currentRate || 60) * f));
              return (
                <button key={f} type="button" className="btn btn-xs" onClick={() => setRate(targetR)}>
                  {Math.round(f * 100)}% ({targetR}箱/h)
                </button>
              );
            })}
          </div>
          <div className="v3-modal-hint" style={{ marginTop: 10 }}>
            当前节拍 <strong>{fmtNum(currentRate, 1)}</strong> 箱/h → 调整后 <strong>{fmtNum(rate, 1)}</strong> 箱/h。
            调大节拍后该 SKU 工单耗时缩短、甘特条实时变窄；调小节拍则工单条实时变宽。
          </div>
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || rate <= 0}
            data-sku-rate-save="1"
            onClick={() => onSubmit({ sku_id: skuId, line_code: lineCode, net_rate: rate })}
          >
            {busy ? '重算中…' : '保存节拍并重算甘特图'}
          </button>
        </div>
      </div>
    </div>
  );
}

export function AddBackupLineModal({
  open,
  busy,
  onClose,
  onSubmit,
}: {
  open: boolean;
  busy: boolean;
  onClose: () => void;
  onSubmit: (payload: {
    line_name: string;
    factory_code: string;
    category: string;
    hours_per_day: number;
    workdays_per_wk: number;
    net_rate: number;
    changeover_min: number;
  }) => void;
}) {
  const [lineName, setLineName] = useState('L7 备用高速包装线');
  const [factoryCode, setFactoryCode] = useState('DG');
  const [category, setCategory] = useState('通用');
  const [hoursPerDay, setHoursPerDay] = useState(8);
  const [workdaysPerWk, setWorkdaysPerWk] = useState(6);
  const [netRate, setNetRate] = useState(95);

  if (!open) return null;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 460 }} onClick={(e) => e.stopPropagation()} data-modal="add-line">
        <div className="modal-head">
          <div>
            <strong>新增 / 启用备用产线</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              启用后立即出现在甘特图 Y 轴，并自动开放全品类 SKU 跨线拖拽与拆单分流
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          <div className="sim-form-grid">
            <label className="sim-field">
              <span>备用产线名称</span>
              <input
                type="text"
                value={lineName}
                data-backup-line-name="1"
                onChange={(e) => setLineName(e.target.value)}
              />
            </label>
            <label className="sim-field">
              <span>所属工厂</span>
              <select value={factoryCode} onChange={(e) => setFactoryCode(e.target.value)}>
                <option value="DG">东莞一厂 (DG)</option>
                <option value="FS">佛山二厂 (FS)</option>
              </select>
            </label>
            <label className="sim-field">
              <span>适用工艺品类</span>
              <select value={category} onChange={(e) => setCategory(e.target.value)}>
                <option value="通用">全品类通用备线</option>
                <option value="糖果">糖果专用备线</option>
                <option value="糕点">糕点专用备线</option>
                <option value="坚果">坚果专用备线</option>
                <option value="果冻">果冻专用备线</option>
              </select>
            </label>
            <label className="sim-field">
              <span>标准工艺节拍（箱/h）</span>
              <input type="number" min={20} max={300} step={5} value={netRate} onChange={(e) => setNetRate(Number(e.target.value) || 80)} />
            </label>
            <label className="sim-field">
              <span>日工作时长（h）</span>
              <input type="number" min={4} max={24} value={hoursPerDay} onChange={(e) => setHoursPerDay(Number(e.target.value) || 8)} />
            </label>
            <label className="sim-field">
              <span>周开班天数</span>
              <input type="number" min={1} max={7} value={workdaysPerWk} onChange={(e) => setWorkdaysPerWk(Number(e.target.value) || 6)} />
            </label>
          </div>
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || !lineName.trim()}
            data-backup-line-save="1"
            onClick={() =>
              onSubmit({
                line_name: lineName.trim(),
                factory_code: factoryCode,
                category,
                hours_per_day: hoursPerDay,
                workdays_per_wk: workdaysPerWk,
                net_rate: netRate,
                changeover_min: 15,
              })
            }
          >
            {busy ? '启用中…' : '立即启用并加入排程'}
          </button>
        </div>
      </div>
    </div>
  );
}

export function CreateDowntimeModal({
  open,
  lines,
  dayLabels,
  busy,
  onClose,
  onSubmit,
}: {
  open: boolean;
  lines: LineLoad[];
  dayLabels: DayLabel[];
  busy: boolean;
  onClose: () => void;
  onSubmit: (payload: {
    line_code: string;
    down_type: string;
    start_date: string;
    impact_h: number;
    reason: string;
  }) => void;
}) {
  const [lineCode, setLineCode] = useState(lines[0]?.line_code || 'L1');
  const [downType, setDownType] = useState('突发故障');
  const [startDate, setStartDate] = useState(dayLabels[4]?.date || dayLabels[0]?.date || '2026-12-11');
  const [impactH, setImpactH] = useState(4);
  const [reason, setReason] = useState('主传动伺服异常突发抢修');

  useEffect(() => {
    if (!open) return;
    if (lines.length && !lines.some((l) => l.line_code === lineCode)) setLineCode(lines[0].line_code);
    if (dayLabels[4]?.date) setStartDate(dayLabels[4].date);
  }, [open, lines, dayLabels, lineCode]);

  if (!open) return null;

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 460 }} onClick={(e) => e.stopPropagation()} data-modal="create-downtime">
        <div className="modal-head">
          <div>
            <strong>新增突发故障 / 计划检修停机</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              登记停机后系统将自动顺延受影响产线的后续工单并列出延误清单
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          <div className="sim-form-grid">
            <label className="sim-field">
              <span>受影响产线</span>
              <select value={lineCode} onChange={(e) => setLineCode(e.target.value)} data-dt-line-select="1">
                {lines.map((l) => (
                  <option key={l.line_code} value={l.line_code}>{l.line_name} ({l.line_code})</option>
                ))}
              </select>
            </label>
            <label className="sim-field">
              <span>停机类型</span>
              <select value={downType} onChange={(e) => setDownType(e.target.value)}>
                <option value="突发故障">突发故障停机</option>
                <option value="计划检修">计划设备检修</option>
                <option value="模具保养">模具深度保养</option>
              </select>
            </label>
            <label className="sim-field">
              <span>停机日期</span>
              <select value={startDate} onChange={(e) => setStartDate(e.target.value)}>
                {dayLabels.map((d, idx) => (
                  <option key={d.date} value={d.date}>D{idx + 1} · {d.date} ({d.label})</option>
                ))}
              </select>
            </label>
            <label className="sim-field">
              <span>预计停机时长（h）</span>
              <input type="number" min={1} max={16} step={0.5} value={impactH} onChange={(e) => setImpactH(Number(e.target.value) || 4)} />
            </label>
          </div>
          <label className="sim-field" style={{ marginTop: 10 }}>
            <span>故障 / 检修说明</span>
            <input type="text" value={reason} onChange={(e) => setReason(e.target.value)} />
          </label>
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            data-dt-create-save="1"
            onClick={() => onSubmit({ line_code: lineCode, down_type: downType, start_date: startDate, impact_h: impactH, reason })}
          >
            {busy ? '登记重排中…' : '登记停机并自动顺延工单'}
          </button>
        </div>
      </div>
    </div>
  );
}

export function CreateWoModal({
  open,
  skus,
  lines,
  dayLabels,
  freezeDays,
  busy,
  onClose,
  onSubmit,
}: {
  open: boolean;
  skus: AvailableSkuItem[];
  lines: LineLoad[];
  dayLabels: DayLabel[];
  freezeDays: number;
  busy: boolean;
  onClose: () => void;
  onSubmit: (payload: {
    sku_id: string;
    line_code: string;
    qty: number;
    due_date: string;
    priority: string;
    is_urgent_insert: boolean;
    pinned_start_date: string;
  }) => void;
}) {
  const [skuId, setSkuId] = useState(skus[0]?.sku_id || 'SKU-1001');
  const [lineCode, setLineCode] = useState(skus[0]?.main_line || lines[0]?.line_code || 'L1');
  const [qty, setQty] = useState(600);
  const [dueDate, setDueDate] = useState(dayLabels[5]?.date || '2026-12-12');
  const [priority, setPriority] = useState('急');
  const [isUrgent, setIsUrgent] = useState(true);
  const [pinnedStart, setPinnedStart] = useState('');

  useEffect(() => {
    if (!open) return;
    const first = skus[0];
    if (first && !skus.some((s) => s.sku_id === skuId)) {
      setSkuId(first.sku_id);
      setLineCode(first.main_line || lines[0]?.line_code || 'L1');
    }
    if (dayLabels[5]?.date) setDueDate(dayLabels[5].date);
  }, [open, skus, lines, dayLabels, skuId]);

  if (!open) return null;

  const flexDays = dayLabels.slice(freezeDays);

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 480 }} onClick={(e) => e.stopPropagation()} data-modal="create-wo">
        <div className="modal-head">
          <div>
            <strong>新增工单 / 急单插队</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              开启「急单插队」后优先抢占产线槽位，并实时提示被挤占延后的工单与影响
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          <div className="sim-form-grid">
            <label className="sim-field">
              <span>目标商品 SKU</span>
              <select
                value={skuId}
                data-wo-sku-select="1"
                onChange={(e) => {
                  const sid = e.target.value;
                  setSkuId(sid);
                  const found = skus.find((s) => s.sku_id === sid);
                  if (found?.main_line) setLineCode(found.main_line);
                }}
              >
                {skus.map((s) => (
                  <option key={s.sku_id} value={s.sku_id}>{s.sku_id} {s.sku_name} ({s.main_line})</option>
                ))}
              </select>
            </label>
            <label className="sim-field">
              <span>排产产线（支持备用线）</span>
              <select value={lineCode} onChange={(e) => setLineCode(e.target.value)}>
                {lines.map((l) => (
                  <option key={l.line_code} value={l.line_code}>{l.line_name} ({l.line_code})</option>
                ))}
              </select>
            </label>
            <label className="sim-field">
              <span>工单产量（箱）</span>
              <input
                type="number"
                min={50}
                max={20000}
                step={50}
                value={qty}
                data-wo-qty-input="1"
                onChange={(e) => setQty(Math.max(50, Number(e.target.value) || 50))}
              />
            </label>
            <label className="sim-field">
              <span>承诺交期</span>
              <select value={dueDate} onChange={(e) => setDueDate(e.target.value)}>
                {dayLabels.slice(1).map((d, idx) => (
                  <option key={d.date} value={d.date}>D{idx + 2} · {d.date}</option>
                ))}
              </select>
            </label>
            <label className="sim-field">
              <span>工单优先级</span>
              <select value={priority} onChange={(e) => setPriority(e.target.value)}>
                <option value="急">急（最高优先）</option>
                <option value="高">高</option>
                <option value="中">中</option>
              </select>
            </label>
            <label className="sim-field">
              <span>指定最早开工日（可选）</span>
              <select value={pinnedStart} onChange={(e) => setPinnedStart(e.target.value)}>
                <option value="">自动最优寻槽</option>
                {flexDays.map((d, idx) => (
                  <option key={d.date} value={d.date}>D{freezeDays + idx + 1} · {d.date}</option>
                ))}
              </select>
            </label>
          </div>
          <label className="sim-check-label" style={{ marginTop: 12, fontSize: 12.5, fontWeight: 600, color: '#9a3412' }}>
            <input type="checkbox" checked={isUrgent} onChange={(e) => setIsUrgent(e.target.checked)} />
            <span>以「急单插队」模式入排（优先插队齐套，并检测报告被挤占的工单）</span>
          </label>
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || qty <= 0}
            data-wo-create-save="1"
            onClick={() =>
              onSubmit({
                sku_id: skuId,
                line_code: lineCode,
                qty,
                due_date: dueDate,
                priority: isUrgent ? '急' : priority,
                is_urgent_insert: isUrgent,
                pinned_start_date: pinnedStart,
              })
            }
          >
            {busy ? '正在建单重排…' : isUrgent ? '确认急单插队并重排' : '确认新增工单'}
          </button>
        </div>
      </div>
    </div>
  );
}

export function MergeWoModal({
  open,
  jobs,
  freezeDays,
  busy,
  onClose,
  onSubmit,
}: {
  open: boolean;
  jobs: ApsJob[];
  freezeDays: number;
  busy: boolean;
  onClose: () => void;
  onSubmit: (payload: { mo_ids: string[]; target_due_date: string }) => void;
}) {
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [targetDue, setTargetDue] = useState('');

  const skuGroups = useMemo(() => {
    const map = new Map<string, ApsJob[]>();
    jobs.forEach((j) => {
      const frozen = j.is_frozen || j.locked || (j.start_day !== null && j.start_day < freezeDays);
      if (frozen) return;
      map.set(j.sku_id, [...(map.get(j.sku_id) || []), j]);
    });
    return Array.from(map.entries())
      .filter(([, arr]) => arr.length >= 2)
      .sort((a, b) => b[1].length - a[1].length);
  }, [jobs, freezeDays]);

  useEffect(() => {
    if (!open) return;
    if (skuGroups.length > 0) {
      const firstTwo = skuGroups[0][1].slice(0, 2);
      setSelectedIds(firstTwo.map((x) => x.mo_id));
      setTargetDue(firstTwo[0]?.due_date || '');
    } else {
      setSelectedIds([]);
      setTargetDue('');
    }
  }, [open, skuGroups]);

  if (!open) return null;

  const selectedJobs = jobs.filter((j) => selectedIds.includes(j.mo_id));
  const selectedSku = selectedJobs[0]?.sku_id || '';
  const mergedQty = selectedJobs.reduce((a, b) => a + b.plan_qty, 0);

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 540 }} onClick={(e) => e.stopPropagation()} data-modal="merge-wo">
        <div className="modal-head">
          <div>
            <strong>同 SKU 工单合单（减少换线与 CIP 清洗损耗）</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              勾选 2 笔及以上相同 SKU 的弹性区工单合并生产，避免过敏原重复清洗
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          {skuGroups.length === 0 ? (
            <div className="empty-state">
              当前弹性区暂无同一 SKU 的多笔待合工单（可先拆单或新增同 SKU 工单后合单）。
            </div>
          ) : (
            <div className="v3-merge-groups">
              {skuGroups.map(([sid, list]) => (
                <div key={sid} className="v3-merge-group">
                  <div className="v3-merge-group-head">
                    <strong>{sid} {list[0].sku_name}</strong>
                    <span>{list.length} 笔弹性工单可合单</span>
                  </div>
                  <div className="v3-merge-items">
                    {list.map((j) => {
                      const checked = selectedIds.includes(j.mo_id);
                      const disabled = Boolean(selectedSku && selectedSku !== j.sku_id && !checked);
                      return (
                        <label key={j.mo_id} className={`v3-merge-item ${checked ? 'is-on' : ''}`}>
                          <input
                            type="checkbox"
                            checked={checked}
                            disabled={disabled}
                            onChange={(e) => {
                              if (e.target.checked) {
                                const next = [...selectedIds, j.mo_id];
                                setSelectedIds(next);
                                if (!targetDue || j.due_date < targetDue) setTargetDue(j.due_date);
                              } else {
                                setSelectedIds(selectedIds.filter((id) => id !== j.mo_id));
                              }
                            }}
                          />
                          <span className="tnum">
                            <strong>{j.mo_id}</strong> · {j.line_name} · {fmtNum(j.plan_qty, 0)} 箱 · 交期 {j.due_date}
                          </span>
                        </label>
                      );
                    })}
                  </div>
                </div>
              ))}
              {selectedIds.length >= 2 && (
                <div className="v3-modal-hint tnum">
                  已选 <strong>{selectedIds.length}</strong> 笔同 SKU 工单，合并后总批量 <strong>{fmtNum(mergedQty, 0)} 箱</strong>，交期取 <strong>{targetDue}</strong>。
                </div>
              )}
            </div>
          )}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || selectedIds.length < 2}
            data-wo-merge-save="1"
            onClick={() => onSubmit({ mo_ids: selectedIds, target_due_date: targetDue })}
          >
            {busy ? '合单重排中…' : `确认合并 (${selectedIds.length} 单)`}
          </button>
        </div>
      </div>
    </div>
  );
}

export function ShortageAllocationModal({
  open,
  board,
  loading,
  busy,
  onClose,
  onSave,
}: {
  open: boolean;
  board: ShortageAllocationBoard | null;
  loading: boolean;
  busy: boolean;
  onClose: () => void;
  onSave: (payload: {
    sku_id: string;
    allocations: { channel_name: string; priority_rank: number; share_pct: number }[];
  }) => void;
}) {
  const [activeSku, setActiveSku] = useState('');
  const [draftChannels, setDraftChannels] = useState<{ channel_name: string; priority_rank: number; share_pct: number }[]>([]);

  const activeItem = useMemo(() => {
    if (!board?.items.length) return null;
    return board.items.find((x) => x.sku_id === activeSku) || board.items[0];
  }, [board, activeSku]);

  useEffect(() => {
    if (!activeItem) return;
    setActiveSku(activeItem.sku_id);
    setDraftChannels(
      activeItem.channels.map((c) => ({
        channel_name: c.channel_name,
        priority_rank: c.priority_rank,
        share_pct: c.share_pct,
      })),
    );
  }, [activeItem]);

  if (!open) return null;

  const previewRows = (() => {
    if (!activeItem) return [];
    const sorted = [...draftChannels].sort((a, b) => a.priority_rank - b.priority_rank);
    const totalPct = sorted.reduce((acc, c) => acc + Math.max(0, c.share_pct), 0) || 100;
    let remSupply = activeItem.supply_qty;
    return sorted.map((c) => {
      const chDem = Math.round(activeItem.demand_qty * (Math.max(0, c.share_pct) / totalPct));
      const alloc = Math.min(chDem, remSupply);
      remSupply = Math.max(0, remSupply - alloc);
      const short = Math.max(0, chDem - alloc);
      const fill = chDem > 0 ? Number(((alloc / chDem) * 100).toFixed(1)) : 100;
      return {
        ...c,
        demand_qty: chDem,
        allocated_qty: alloc,
        shortage_qty: short,
        fill_rate_pct: fill,
        status: short <= 0 ? '足额保障' : alloc > 0 ? '部分欠货' : '全额欠货',
      };
    });
  })();

  function movePriority(idx: number, dir: -1 | 1) {
    const sorted = [...draftChannels].sort((a, b) => a.priority_rank - b.priority_rank);
    const target = idx + dir;
    if (target < 0 || target >= sorted.length) return;
    const tmp = sorted[idx];
    sorted[idx] = sorted[target];
    sorted[target] = tmp;
    setDraftChannels(sorted.map((c, i) => ({ ...c, priority_rank: i + 1 })));
  }

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 760, width: '92vw' }} onClick={(e) => e.stopPropagation()} data-modal="shortage-alloc">
        <div className="modal-head">
          <div>
            <strong>产能不足缺货 · 区域/渠道优先分货（保谁、欠谁）</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              按优先级顺序逐级分配有限产能：高优先渠道足额保供，缺口显性归集至低优先渠道
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          {loading || !board ? (
            <div className="empty-state">正在核对各 SKU 产销缺口与渠道分货…</div>
          ) : (
            <>
              <div className="v3-dispatch-bar">
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <span style={{ fontSize: 12, color: '#475569' }}>选择缺口 SKU：</span>
                  <select className="v3-select" value={activeItem?.sku_id || ''} onChange={(e) => setActiveSku(e.target.value)}>
                    {board.items.map((it) => (
                      <option key={it.sku_id} value={it.sku_id}>
                        {it.sku_id} {it.sku_name}（需求 {fmtNum(it.demand_qty, 0)} / 排产 {fmtNum(it.supply_qty, 0)} / 缺口 {fmtNum(it.shortage_qty, 0)} 箱）
                      </option>
                    ))}
                  </select>
                </div>
                <span className="pill pill-warn tnum">
                  缺货 SKU {board.shortage_sku_count} 个 · 总缺口 {fmtNum(board.total_shortage_qty, 0)} 箱
                </span>
              </div>

              {activeItem && (
                <>
                  <div className="v3-promo-kpis" style={{ marginBottom: 10 }}>
                    <div><span>2 周共识需求</span><strong className="tnum">{fmtNum(activeItem.demand_qty, 0)} 箱</strong></div>
                    <div><span>APS 可供排产</span><strong className="tnum">{fmtNum(activeItem.supply_qty, 0)} 箱</strong></div>
                    <div><span>当前供给缺口</span><strong className={`tnum ${activeItem.shortage_qty > 0 ? 'is-gap-neg' : 'is-gap-ok'}`}>{fmtNum(activeItem.shortage_qty, 0)} 箱</strong></div>
                    <div><span>综合满足率</span><strong className="tnum">{activeItem.fill_rate_pct}%</strong></div>
                  </div>
                  <div className="tbl-wrap">
                    <table className="tbl v3-compact-tbl">
                      <thead>
                        <tr>
                          <th>优先级</th>
                          <th>区域 / 渠道</th>
                          <th className="num">需求占比(%)</th>
                          <th className="num">渠道需求(箱)</th>
                          <th className="num">保供分货(箱)</th>
                          <th className="num">欠货缺口(箱)</th>
                          <th>保供状态</th>
                        </tr>
                      </thead>
                      <tbody>
                        {previewRows.map((row, idx) => (
                          <tr key={row.channel_name}>
                            <td>
                              <div style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
                                <strong className="tnum">P{row.priority_rank}</strong>
                                <button type="button" className="btn btn-xs" disabled={idx === 0} onClick={() => movePriority(idx, -1)}>↑</button>
                                <button type="button" className="btn btn-xs" disabled={idx === previewRows.length - 1} onClick={() => movePriority(idx, 1)}>↓</button>
                              </div>
                            </td>
                            <td><strong>{row.channel_name}</strong></td>
                            <td className="num">
                              <input
                                type="number"
                                className="v3-cell-input tnum"
                                style={{ width: 64 }}
                                min={0}
                                max={100}
                                step={5}
                                value={row.share_pct}
                                onChange={(e) => {
                                  const v = Math.max(0, Math.min(100, Number(e.target.value) || 0));
                                  setDraftChannels((prev) =>
                                    prev.map((c) => (c.channel_name === row.channel_name ? { ...c, share_pct: v } : c)),
                                  );
                                }}
                              />
                            </td>
                            <td className="num tnum">{fmtNum(row.demand_qty, 0)}</td>
                            <td className="num tnum is-gap-ok"><strong>{fmtNum(row.allocated_qty, 0)}</strong></td>
                            <td className={`num tnum ${row.shortage_qty > 0 ? 'is-gap-neg' : 'is-gap-ok'}`}>
                              {row.shortage_qty > 0 ? `-${fmtNum(row.shortage_qty, 0)}` : '0'}
                            </td>
                            <td>
                              <span className={`pill ${row.shortage_qty <= 0 ? 'pill-ok' : row.allocated_qty > 0 ? 'pill-warn' : 'pill-risk'}`}>
                                {row.status} ({row.fill_rate_pct}%)
                              </span>
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </>
              )}
            </>
          )}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>关闭</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || !activeItem}
            data-shortage-alloc-save="1"
            onClick={() => {
              if (!activeItem) return;
              onSave({ sku_id: activeItem.sku_id, allocations: draftChannels });
            }}
          >
            {busy ? '保存中…' : '保存优先分货方案'}
          </button>
        </div>
      </div>
    </div>
  );
}
