import { useEffect, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { fmtNum } from '../../api/client';
import type {
  ApsJob,
  AvailableSkuItem,
  DayLabel,
  LineLoad,
  SafetyStockBalanceBoard,
  ShortageAllocationBoard,
} from './apsInterventionTypes';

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
  const [skuId, setSkuId] = useState(skus[0]?.sku_id || '');
  const [lineCode, setLineCode] = useState(skus[0]?.main_line || lines[0]?.line_code || '');
  const [qty, setQty] = useState(600);
  const [dueDate, setDueDate] = useState(dayLabels[5]?.date || dayLabels[0]?.date || '');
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
            <strong>同 SKU 工单合单（减少换型与重置清洗损耗）</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              勾选 2 笔及以上相同 SKU 的弹性区工单合并生产，避免重复换型清洗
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

// ============================================================================
// V5.0 人机共驾弹窗 1：同线并排添加多 SKU & 多工序重叠（可顺带借用安全库存平衡）
// ============================================================================
export function ParallelAddSkuModal({
  open,
  lineCode,
  lineName,
  skus,
  dayLabels,
  freezeDays,
  dailyCapCases,
  dayUsedCasesByDate,
  busy,
  onClose,
  onSubmit,
}: {
  open: boolean;
  lineCode: string;
  lineName: string;
  skus: AvailableSkuItem[];
  dayLabels: DayLabel[];
  freezeDays: number;
  dailyCapCases: number;
  dayUsedCasesByDate: Record<string, number>;
  busy: boolean;
  onClose: () => void;
  onSubmit: (payload: {
    line_code: string;
    sku_id: string;
    plan_date: string;
    qty: number;
    station_slot: number;
    overlap_ratio: number;
    ss_borrow_qty: number;
    replenish_date: string;
    due_date: string;
    note: string;
  }) => void;
}) {
  const flexDays = useMemo(() => dayLabels.slice(freezeDays), [dayLabels, freezeDays]);
  const sortedSkus = useMemo(
    () =>
      [...skus].sort((a, b) => {
        const aSame = a.main_line === lineCode ? 0 : 1;
        const bSame = b.main_line === lineCode ? 0 : 1;
        return aSame - bSame || a.sku_id.localeCompare(b.sku_id);
      }),
    [skus, lineCode],
  );
  const [skuId, setSkuId] = useState(sortedSkus[0]?.sku_id || '');
  const [planDate, setPlanDate] = useState(flexDays[0]?.date || '');
  const [qty, setQty] = useState(600);
  const [stationSlot, setStationSlot] = useState(2);
  const [overlapPct, setOverlapPct] = useState(40);
  const [ssBorrow, setSsBorrow] = useState(0);
  const [replDate, setReplDate] = useState(flexDays[Math.min(4, Math.max(0, flexDays.length - 1))]?.date || '');
  const [note, setNote] = useState('');
  const initKeyRef = useRef<string>('');

  useEffect(() => {
    if (!open) {
      initKeyRef.current = '';
      return;
    }
    const key = `${open}:${lineCode}`;
    if (initKeyRef.current === key) return;
    initKeyRef.current = key;
    const sameLineSku = sortedSkus.find((s) => s.main_line === lineCode) || sortedSkus[0];
    if (sameLineSku) setSkuId(sameLineSku.sku_id);
    if (flexDays[0]) setPlanDate(flexDays[0].date);
    if (flexDays[Math.min(4, Math.max(0, flexDays.length - 1))]) {
      setReplDate(flexDays[Math.min(4, Math.max(0, flexDays.length - 1))].date);
    }
    setQty(500);
    setStationSlot(2);
    setOverlapPct(40);
    setSsBorrow(0);
    setNote('');
  }, [open, lineCode, sortedSkus, flexDays]);

  if (!open) return null;

  const existingUsed = dayUsedCasesByDate[planDate] ?? 0;
  const prodQty = Math.max(0, qty - ssBorrow);
  const totalAfter = existingUsed + prodQty;
  const overflowCases = Math.max(0, Math.round(totalAfter - dailyCapCases));

  return createPortal(
    <div className="modal-backdrop" style={{ zIndex: 'var(--z-modal, 1100)' }} onClick={onClose}>
      <div className="modal-card" role="dialog" aria-modal="true" style={{ maxWidth: 560 }} onClick={(e) => e.stopPropagation()} data-modal="parallel-add-sku">
        <div className="modal-head">
          <div>
            <strong>同线并排添加多 SKU &amp; 多工序并发 · {lineName} ({lineCode})</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              支持在同产线同一天并排跑多个 SKU 与多工序流水重叠；超出产线日上限时，人工可直接决定借用多少安全库存并定回补日
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          <div className="sim-form-grid">
            <label className="sim-field">
              <span>并排添加的 SKU</span>
              <select className="v3-select" data-parallel-sku-select="1" value={skuId} onChange={(e) => setSkuId(e.target.value)}>
                {sortedSkus.map((s) => (
                  <option key={s.sku_id} value={s.sku_id}>{s.sku_id} · {s.sku_name}（主线 {s.main_line}）</option>
                ))}
              </select>
            </label>
            <label className="sim-field">
              <span>并排生产日期（弹性区）</span>
              <select className="v3-select" data-parallel-date-select="1" value={planDate} onChange={(e) => setPlanDate(e.target.value)}>
                {flexDays.map((d, idx) => (
                  <option key={d.date} value={d.date}>D{freezeDays + idx + 1} · {d.date}</option>
                ))}
              </select>
            </label>
            <label className="sim-field">
              <span>客户需求总量（箱）</span>
              <input
                type="number"
                min={50}
                step={50}
                data-parallel-qty-input="1"
                value={qty}
                onChange={(e) => setQty(Math.max(50, Number(e.target.value) || 50))}
              />
            </label>
            <label className="sim-field">
              <span>并发工位 / 分支通道</span>
              <select className="v3-select" value={stationSlot} onChange={(e) => setStationSlot(Number(e.target.value))}>
                <option value={2}>工位 2（与工位 1 同日并排）</option>
                <option value={3}>工位 3（三通道并排）</option>
                <option value={1}>工位 1（主线顺排）</option>
              </select>
            </label>
          </div>

          <div style={{ marginTop: 10 }}>
            <label className="sim-field">
              <span>前道 → 后道流水重叠转批比例：<strong>{overlapPct}%</strong>（前道完成 {100 - overlapPct}% 即同步启动后道包装）</span>
              <input
                type="range"
                min={0}
                max={80}
                step={5}
                value={overlapPct}
                onChange={(e) => setOverlapPct(Number(e.target.value))}
              />
            </label>
          </div>

          <div
            style={{
              marginTop: 10,
              padding: '10px 12px',
              borderRadius: 8,
              background: overflowCases > 0 ? '#fff7ed' : '#ecfdf5',
              border: `1px solid ${overflowCases > 0 ? '#fdba74' : '#6ee7b7'}`,
              fontSize: 12.5,
            }}
            className="tnum"
          >
            <div>
              {lineCode} 当日上限约 <strong>{fmtNum(dailyCapCases, 0)} 箱</strong> · 已排 {fmtNum(existingUsed, 0)} 箱 + 本次实产 <strong>{fmtNum(prodQty, 0)} 箱</strong> = <strong>{fmtNum(totalAfter, 0)} 箱</strong>
              {overflowCases > 0 ? (
                <span style={{ color: '#c2410c', marginLeft: 6 }}>
                  （超上限 {fmtNum(overflowCases, 0)} 箱 → 建议下方借用安全库存平衡）
                </span>
              ) : (
                <span style={{ color: '#047857', marginLeft: 6 }}>（✓ 产能受控，零加班）</span>
              )}
            </div>
            {overflowCases > 0 && (
              <button
                type="button"
                className="btn btn-xs btn-soft"
                style={{ marginTop: 6 }}
                data-parallel-auto-borrow="1"
                onClick={() => setSsBorrow(Math.min(qty - 50, overflowCases))}
              >
                一键按缺口借用安全库存 {Math.min(qty - 50, overflowCases)} 箱（保 100% 交付 + 零加班）
              </button>
            )}
          </div>

          <div className="sim-form-grid" style={{ marginTop: 10 }}>
            <label className="sim-field">
              <span>人工决定：本次借用安全库存（箱，0 = 不动库存）</span>
              <input
                type="number"
                min={0}
                max={Math.max(0, qty - 50)}
                step={50}
                data-parallel-ss-borrow="1"
                value={ssBorrow}
                onChange={(e) => setSsBorrow(Math.max(0, Math.min(qty - 50, Number(e.target.value) || 0)))}
              />
            </label>
            <label className="sim-field">
              <span>自动生成安全库存回补单日期</span>
              <select className="v3-select" disabled={ssBorrow <= 0} value={replDate} onChange={(e) => setReplDate(e.target.value)}>
                {flexDays.map((d) => (
                  <option key={d.date} value={d.date}>{d.date}</option>
                ))}
              </select>
              {ssBorrow <= 0 && (
                <small style={{ color: '#64748b', fontSize: 11 }}>先在左侧填写借用安全库存数量（&gt; 0）后可选择回补日期</small>
              )}
            </label>
          </div>

          <label className="sim-field" style={{ marginTop: 8 }}>
            <span>人工经验备注（写入工单与审计）</span>
            <input
              type="text"
              placeholder="如：两款糖共用熬糖锅、2号机并排包装，差额先借安全库存下周补回"
              value={note}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy}
            data-parallel-submit="1"
            onClick={() =>
              onSubmit({
                line_code: lineCode,
                sku_id: skuId,
                plan_date: planDate,
                qty,
                station_slot: stationSlot,
                overlap_ratio: overlapPct / 100,
                ss_borrow_qty: ssBorrow,
                replenish_date: replDate,
                due_date: planDate,
                note,
              })
            }
          >
            {busy ? '排程重算中…' : ssBorrow > 0 ? `确认并排生产 ${prodQty}箱 + 借安全库存 ${ssBorrow}箱` : `确认同线并排添加 ${qty}箱`}
          </button>
        </div>
      </div>
    </div>,
    document.body,
  );
}

// ============================================================================
// V5.0 人机共驾弹窗 2：安全库存蓄水池平衡（系统出初稿 + 人工逐 SKU 改写 + 自动淡日回补）
// ============================================================================

export function SafetyStockBalanceModal({
  open,
  board,
  loading,
  busy,
  onClose,
  onApply,
}: {
  open: boolean;
  board: SafetyStockBalanceBoard | null;
  loading: boolean;
  busy: boolean;
  onClose: () => void;
  onApply: (adjustments: { mo_id: string; borrow_qty: number; replenish_date: string; reason: string }[]) => void;
}) {
  const [draftBorrow, setDraftBorrow] = useState<Record<string, number>>({});
  const [draftRepl, setDraftRepl] = useState<Record<string, string>>({});
  const [draftReason, setDraftReason] = useState<Record<string, string>>({});

  useEffect(() => {
    if (!open || !board) return;
    const bMap: Record<string, number> = {};
    const rMap: Record<string, string> = {};
    const nMap: Record<string, string> = {};
    board.candidates.forEach((c) => {
      bMap[c.mo_id] = c.suggested_borrow_qty;
      rMap[c.mo_id] = c.suggested_replenish_date;
      nMap[c.mo_id] = '';
    });
    setDraftBorrow(bMap);
    setDraftRepl(rMap);
    setDraftReason(nMap);
  }, [open, board]);

  if (!open) return null;

  const cands = board?.candidates ?? [];
  const activeCount = cands.filter((c) => (draftBorrow[c.mo_id] ?? 0) > 0).length;
  const totalBorrow = cands.reduce((acc, c) => acc + (draftBorrow[c.mo_id] ?? 0), 0);
  const estHoursFreed = cands.reduce(
    (acc, c) => acc + ((draftBorrow[c.mo_id] ?? 0) / Math.max(1, c.net_rate || 60)),
    0,
  );

  return (
    <div className="modal-backdrop" onClick={onClose}>
      <div className="modal-card" style={{ maxWidth: 940 }} onClick={(e) => e.stopPropagation()} data-modal="ss-balance">
        <div className="modal-head">
          <div>
            <strong>安全库存蓄水池平衡（削峰填谷 · 人工拍板借用 + 自动淡日回补）</strong>
            <small style={{ display: 'block', color: '#64748b', marginTop: 2 }}>
              库存本来就是拿来平衡产能峰谷的：系统先给出高负荷工单借用初稿，您可根据真实业务经验逐单改成 0（保安全垫）或加借，确认后自动在淡日生成回补工单
            </small>
          </div>
          <button type="button" className="link-btn" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          {loading || !board ? (
            <div className="empty-state">正在核算各工单三仓现货、安全库存红线与产线空闲回补窗…</div>
          ) : (
            <>
              <div className="v3-shortage-kpis" style={{ marginBottom: 10 }}>
                <div><span>拟借库工单数</span><strong className="tnum">{activeCount} 笔</strong></div>
                <div><span>拟借用安全库存合计</span><strong className="tnum is-gap-ok">{fmtNum(totalBorrow, 0)} 箱</strong></div>
                <div><span>预计释放当期产线工时</span><strong className="tnum">{fmtNum(estHoursFreed, 1)} h（零加班费）</strong></div>
                <div><span>自动生成淡日回补单</span><strong className="tnum">{activeCount} 笔</strong></div>
              </div>

              <div className="tbl-wrap" style={{ maxHeight: 330, overflowY: 'auto' }}>
                <table className="tbl v3-compact-tbl" data-ss-balance-table="1">
                  <thead>
                    <tr>
                      <th>工单 / SKU</th>
                      <th>产线负荷</th>
                      <th className="num">原排产(箱)</th>
                      <th className="num">在库 / 安全垫</th>
                      <th className="num">人工决定借用(箱)</th>
                      <th>淡日回补日期</th>
                      <th>人工经验备注</th>
                    </tr>
                  </thead>
                  <tbody>
                    {cands.slice(0, 12).map((c) => {
                      const val = draftBorrow[c.mo_id] ?? 0;
                      return (
                        <tr key={c.mo_id}>
                          <td>
                            <strong>{c.mo_id}</strong> {c.sku_name}
                            <br />
                            <small className="tnum">{c.sku_id} · 交期 {c.due_date.slice(5)} {!c.on_time ? '⚠延期风险' : ''}</small>
                          </td>
                          <td>
                            <span className={`pill ${c.line_load_pct >= 85 ? 'pill-risk' : 'pill-neutral'}`}>
                              {c.line_code} {c.line_load_pct}%
                            </span>
                          </td>
                          <td className="num tnum">
                            <strong>{fmtNum(c.plan_qty, 0)}</strong>
                            {val > 0 && <small style={{ display: 'block', color: '#047857' }}>实产 {fmtNum(c.plan_qty - val, 0)}</small>}
                          </td>
                          <td className="num tnum">
                            {fmtNum(c.on_hand_qty, 0)} / {fmtNum(c.safety_stock_qty, 0)}
                            <small style={{ display: 'block', color: '#64748b' }}>最多可借 {fmtNum(c.max_borrowable_qty, 0)}</small>
                          </td>
                          <td className="num">
                            <input
                              type="number"
                              className="v3-cell-input tnum"
                              style={{ width: 76 }}
                              min={0}
                              max={Math.max(0, Math.min(c.plan_qty - 50, c.max_borrowable_qty))}
                              step={50}
                              data-ss-borrow-input={c.mo_id}
                              value={val}
                              onChange={(e) => {
                                const v = Math.max(0, Math.min(c.plan_qty - 50, Number(e.target.value) || 0));
                                setDraftBorrow((prev) => ({ ...prev, [c.mo_id]: v }));
                              }}
                            />
                          </td>
                          <td>
                            <select
                              className="v3-select"
                              disabled={val <= 0}
                              value={draftRepl[c.mo_id] || c.suggested_replenish_date}
                              onChange={(e) => setDraftRepl((prev) => ({ ...prev, [c.mo_id]: e.target.value }))}
                            >
                              {board.available_replenish_dates.map((dt) => (
                                <option key={dt} value={dt}>{dt.slice(5)}</option>
                              ))}
                            </select>
                          </td>
                          <td>
                            <input
                              type="text"
                              className="text-input"
                              style={{ width: 165, padding: '3px 6px', fontSize: 11.5 }}
                              placeholder="如：大促品不动 / 先借后补"
                              value={draftReason[c.mo_id] || ''}
                              onChange={(e) => setDraftReason((prev) => ({ ...prev, [c.mo_id]: e.target.value }))}
                            />
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              {board.active_borrows.length > 0 && (
                <div style={{ marginTop: 12 }}>
                  <div className="sub-text" style={{ marginBottom: 4 }}>
                    <strong>已生效安全库存借用与淡日回补台账（{board.active_borrows.length} 笔）</strong>
                  </div>
                  <div className="tbl-wrap" style={{ maxHeight: 130, overflowY: 'auto' }}>
                    <table className="tbl v3-compact-tbl">
                      <thead>
                        <tr>
                          <th>原工单 / 商品</th>
                          <th className="num">借用箱数</th>
                          <th>关联回补工单</th>
                          <th>计划回补日</th>
                          <th>决策人 / 经验备注</th>
                        </tr>
                      </thead>
                      <tbody>
                        {board.active_borrows.slice(0, 6).map((b) => (
                          <tr key={b.borrow_id}>
                            <td><strong>{b.mo_id}</strong> {b.sku_name}</td>
                            <td className="num tnum is-gap-ok"><strong>{fmtNum(b.borrowed_ss_qty, 0)} 箱</strong></td>
                            <td className="tnum">{b.replenish_mo_id}</td>
                            <td className="tnum">{b.replenish_date}</td>
                            <td>{b.actor} · {b.reason}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}
            </>
          )}
        </div>
        <div className="modal-foot">
          <button type="button" className="btn btn-ghost" onClick={onClose}>取消</button>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || activeCount === 0}
            data-ss-balance-apply="1"
            onClick={() => {
              const list = cands
                .filter((c) => (draftBorrow[c.mo_id] ?? 0) > 0)
                .map((c) => ({
                  mo_id: c.mo_id,
                  borrow_qty: draftBorrow[c.mo_id] ?? 0,
                  replenish_date: draftRepl[c.mo_id] || c.suggested_replenish_date,
                  reason: draftReason[c.mo_id] || '人工拍板借用安全库存平衡产能，淡日自动回补',
                }));
              if (list.length > 0) onApply(list);
            }}
          >
            {busy ? '重排并生成回补单中…' : `确认借用 ${fmtNum(totalBorrow, 0)} 箱安全库存并自动建回补单`}
          </button>
        </div>
      </div>
    </div>
  );
}
