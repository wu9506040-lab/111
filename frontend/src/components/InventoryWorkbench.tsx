import { useCallback, useEffect, useMemo, useState } from 'react';
import { apiGet, apiPost, apiPut, fmtNum } from '../api/client';
import { RichHoverCard } from './RichHoverCard';
import { SlideDrawer } from './SlideDrawer';
import { useAppContext } from '../store/AppContext';

interface MacroHealth {
  key: string;
  label: string;
  count: number;
}

interface WorkbenchMacro {
  sku_count: number;
  on_hand_qty: number;
  in_transit_qty: number;
  safety_stock_qty: number;
  stock_value_wan: number;
  health: MacroHealth[];
  formula: string;
}

interface CategoryMacro {
  category: string;
  sku_count: number;
  on_hand: number;
  in_transit: number;
  value_wan: number;
  risk_count: number;
}

interface WorkbenchItem {
  sku_id: string;
  sku_name: string;
  category: string;
  main_line: string;
  unit: string;
  demand_class: string;
  on_hand: number;
  in_transit: number;
  safety_stock: number;
  avg_wk_demand: number;
  dos_days: number;
  min_shelf_life_days: number;
  life_ratio_pct: number;
  wh_count: number;
  health_key: string;
  health_label: string;
  unit_price: number;
  unit_cost: number;
  stock_value_yuan: number;
  pallet_qty: number;
  reorder_mode: string;
  moq_qty: number;
  max_stock_days: number;
  transfer_floor_days: number;
  updated_by: string;
  updated_at: string;
  whitebox: Record<string, string>;
}

interface WorkbenchResponse {
  macro: WorkbenchMacro;
  categories: CategoryMacro[];
  items: WorkbenchItem[];
  pagination: { page: number; page_size: number; total: number; total_pages: number; has_more: boolean };
}

interface SkuBatch {
  batch_id: string;
  qty: number;
  remaining_days: number;
  shelf_life_pct: number;
  status: string;
}

interface SkuLevel {
  warehouse_code: string;
  warehouse_name: string;
  role: string;
  on_hand: number;
  in_transit: number;
  safety_stock_base: number;
  safety_stock: number;
  avg_wk_demand: number;
  dos_days: number;
  min_shelf_life_days: number;
  total_shelf_life_days: number;
  safety_schedule: { effective_from: string; effective_to: string; safety_stock_qty: number; reason: string } | null;
  batches: SkuBatch[];
}

interface SkuDetail {
  sku: { sku_id: string; sku_name: string; category: string; unit: string; pallet_qty: number; unit_price: number; unit_cost: number };
  levels: SkuLevel[];
  params: { reorder_mode: string; moq_qty: number; max_stock_days: number; transfer_floor_days: number; updated_by: string; updated_at: string };
}

interface DrpTransfer {
  proposal_id: string;
  kind: string;
  sku_id: string;
  sku_name: string;
  category: string;
  unit: string;
  qty: number;
  pallet_qty?: number;
  pallets?: number;
  moq_qty?: number;
  moq_batches?: number;
  from_warehouse_code?: string;
  from_warehouse_name?: string;
  to_warehouse_code?: string;
  to_warehouse_name?: string;
  warehouse_name?: string;
  discount_pct?: number;
  line_code?: string;
  route_id?: string;
  allocated_freight_yuan?: number;
  status: string;
}

interface DrpRoute {
  route_id: string;
  from_warehouse_name: string;
  to_warehouse_name: string;
  item_count: number;
  total_qty: number;
  trucks: number;
  freight_yuan: number;
  load_utilization_pct: number;
  item_proposal_ids: string[];
}

interface DrpPlan {
  routes: DrpRoute[];
  transfers: DrpTransfer[];
  produces: DrpTransfer[];
  promos: DrpTransfer[];
  kpis: {
    pending_count: number;
    approved_count: number;
    truck_count: number;
    freight_yuan: number;
    transfer_qty: number;
    produce_qty: number;
    promo_qty: number;
    pallet_qty_rule: string;
  };
}

const HEALTH_TONE: Record<string, string> = {
  shortage: 'pill-risk',
  expiry: 'pill-info',
  low: 'pill-warn',
  overstock: 'pill-info',
  healthy: 'pill-ok',
};

export default function InventoryWorkbench({ factory, refreshKey }: { factory: string; refreshKey?: number }) {
  const { pushToast, currentUser, refreshAll } = useAppContext();
  const [data, setData] = useState<WorkbenchResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [category, setCategory] = useState('all');
  const [health, setHealth] = useState('all');
  const [searchInput, setSearchInput] = useState('');
  const [search, setSearch] = useState('');
  const [page, setPage] = useState(1);
  const [detailOpen, setDetailOpen] = useState(false);
  const [detail, setDetail] = useState<SkuDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [busy, setBusy] = useState('');
  const [drp, setDrp] = useState<DrpPlan | null>(null);
  const [drpPicked, setDrpPicked] = useState<Set<string>>(() => new Set());
  const [drpBusy, setDrpBusy] = useState(false);
  const [drpOpen, setDrpOpen] = useState(true);

  // 行内参数编辑
  const [paramSku, setParamSku] = useState('');
  const [pMode, setPMode] = useState('min_max');
  const [pMoq, setPMoq] = useState(100);
  const [pMaxDays, setPMaxDays] = useState(35);
  const [pFloor, setPFloor] = useState(14);

  // 详情抽屉内：分仓安全库存调参（含分时段与一键补产）
  const [ssWh, setSsWh] = useState('');
  const [ssVal, setSsVal] = useState('');
  const [ssFrom, setSsFrom] = useState('');
  const [ssTo, setSsTo] = useState('');
  const [ssAutoWo, setSsAutoWo] = useState(true);
  const [ssReason, setSsReason] = useState('春节旺季安全备货');

  const load = useCallback(async (targetPage = page) => {
    setLoading(true);
    try {
      const res = await apiGet<WorkbenchResponse>('/sop/workbench', {
        category,
        search,
        health,
        factory,
        page: targetPage,
        page_size: 20,
      });
      setData(res);
      setPage(res.pagination.page);
    } catch (e) {
      pushToast('err', `库存工作台加载失败：${(e as Error).message}`);
    } finally {
      setLoading(false);
    }
  }, [category, search, health, factory, page, pushToast]);

  const loadDrp = useCallback(async () => {
    try {
      const res = await apiGet<DrpPlan>('/sop/drp/plan', { factory });
      setDrp(res);
    } catch {
      setDrp(null);
    }
  }, [factory]);

  useEffect(() => { void load(1); /* eslint-disable-next-line react-hooks/exhaustive-deps */ }, [category, search, health, factory, refreshKey]);
  useEffect(() => { void loadDrp(); }, [loadDrp, refreshKey]);

  const pendingDrp = useMemo(() => {
    if (!drp) return [] as DrpTransfer[];
    return [...drp.transfers, ...drp.produces, ...drp.promos].filter((p) => p.status !== '已下发');
  }, [drp]);

  async function openDetail(skuId: string) {
    setDetailOpen(true);
    setDetailLoading(true);
    setDetail(null);
    try {
      const res = await apiGet<SkuDetail>(`/sop/workbench/sku/${skuId}`);
      setDetail(res);
      setSsWh(res.levels[0]?.warehouse_code || '');
      setSsVal(String(Math.round(res.levels[0]?.safety_stock || 0)));
      setParamSku(res.sku.sku_id);
      setPMode(res.params.reorder_mode);
      setPMoq(res.params.moq_qty);
      setPMaxDays(res.params.max_stock_days);
      setPFloor(res.params.transfer_floor_days);
    } catch (e) {
      pushToast('err', `SKU 明细加载失败：${(e as Error).message}`);
    } finally {
      setDetailLoading(false);
    }
  }

  async function reloadDetail(skuId: string) {
    try {
      const res = await apiGet<SkuDetail>(`/sop/workbench/sku/${skuId}`);
      setDetail(res);
    } catch {
      /* ignore */
    }
  }

  async function saveParams() {
    if (!paramSku) return;
    setBusy('params');
    try {
      await apiPut(`/sop/workbench/params/${paramSku}`, {
        reorder_mode: pMode,
        moq_qty: pMoq,
        max_stock_days: pMaxDays,
        transfer_floor_days: pFloor,
        actor: currentUser.display_name,
      });
      pushToast('ok', `${paramSku} 行内参数已保存：${pMode} · MOQ ${pMoq} · 最大库容 ${pMaxDays} 天 · 调出保底 ${pFloor} 天`);
      await load(page);
      if (detail) await reloadDetail(detail.sku.sku_id);
    } catch (e) {
      pushToast('err', `参数保存失败：${(e as Error).message}`);
    } finally {
      setBusy('');
    }
  }

  async function applySafetyStock() {
    if (!detail) return;
    const qty = Number(ssVal);
    if (!Number.isFinite(qty) || qty < 0) {
      pushToast('warn', '请输入有效的安全库存箱数');
      return;
    }
    setBusy('ss');
    try {
      const res = await apiPut<{
        old_safety_stock: number;
        new_safety_stock: number;
        net_requirement_delta: number;
        generated_work_order: Record<string, unknown> | null;
        schedule: { effective_from: string; effective_to: string } | null;
      }>('/sop/safety-stock', {
        sku_id: detail.sku.sku_id,
        warehouse_code: ssWh,
        safety_stock_qty: qty,
        effective_from: ssFrom,
        effective_to: ssTo,
        auto_generate_wo: ssAutoWo,
        reason: ssReason || '工作台安全库存调参',
        factory,
        actor: currentUser.display_name,
      });
      const wo = res.generated_work_order as { mo_id?: string; error?: string } | null;
      pushToast(
        'ok',
        `${detail.sku.sku_id}@${ssWh} 安全库存 ${fmtNum(res.old_safety_stock, 0)} → ${fmtNum(res.new_safety_stock, 0)} ${detail.sku.unit}` +
        (res.schedule ? `（${res.schedule.effective_from}~${res.schedule.effective_to} 旺季生效，到期自动回落）` : '') +
        (wo?.mo_id ? ` · 已联动生成补产工单 ${wo.mo_id}` : wo?.error ? ` · 工单生成提示：${wo.error}` : ''),
      );
      await reloadDetail(detail.sku.sku_id);
      await load(page);
      await loadDrp();
      refreshAll();
    } catch (e) {
      pushToast('err', `安全库存保存失败：${(e as Error).message}`);
    } finally {
      setBusy('');
    }
  }

  async function bulkCategorySafety() {
    if (category === 'all') {
      pushToast('warn', '请先点击上方品类卡片选择一个品类，再进行整品类安全库存调参');
      return;
    }
    setBusy('bulk');
    try {
      const res = await apiPost<{ matched: number; changed: number; schedule: { effective_from: string; effective_to: string } | null }>('/sop/safety-stock/bulk', {
        scope_type: 'category',
        scope_value: category,
        target_days: 32,
        effective_from: ssFrom || '2026-12-07',
        effective_to: ssTo || '2027-02-28',
        reason: `整品类 ${category} 春节旺季安全库存调高至 32 天覆盖`,
        factory,
        actor: currentUser.display_name,
      });
      pushToast('ok', `整品类「${category}」安全库存批量调参完成：匹配 ${res.matched} 条，变更 ${res.changed} 条${res.schedule ? `（${res.schedule.effective_from}~${res.schedule.effective_to} 到期自动回落）` : ''}`);
      await load(page);
      refreshAll();
    } catch (e) {
      pushToast('err', `整品类调参失败：${(e as Error).message}`);
    } finally {
      setBusy('');
    }
  }

  async function approveDrp(ids: string[]) {
    if (!ids.length) {
      pushToast('warn', '请先勾选要下发的 DRP 建议单');
      return;
    }
    setDrpBusy(true);
    try {
      const res = await apiPost<{ approved: { proposal_id: string; kind: string; qty: number }[]; skipped: { proposal_id: string; reason: string }[] }>('/sop/drp/approve', {
        proposal_ids: ids,
        factory,
        actor: currentUser.display_name,
        note: 'DRP 工作台批量下发',
      });
      pushToast('ok', `DRP 批量下发完成：成功 ${res.approved.length} 条，跳过 ${res.skipped.length} 条${res.skipped[0] ? `（${res.skipped[0].reason}）` : ''}`);
      setDrpPicked(new Set());
      await load(page);
      await loadDrp();
      refreshAll();
    } catch (e) {
      pushToast('err', `DRP 下发失败：${(e as Error).message}`);
    } finally {
      setDrpBusy(false);
    }
  }

  function toggleDrp(id: string) {
    setDrpPicked((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  const metrics = (it: WorkbenchItem): { label: string; value: string }[] => [
    { label: '在库', value: it.whitebox.on_hand || '' },
    { label: '在途', value: it.whitebox.in_transit || '' },
    { label: '安全库存', value: it.whitebox.safety_stock || '' },
    { label: 'DOS', value: it.whitebox.dos_days || '' },
    { label: '库存金额', value: it.whitebox.stock_value_yuan || '' },
  ];

  return (
    <div className="card v3-sop-table-card" data-inventory-workbench="1">
      <div className="v3-panel-head">
        <div>
          <h3>全网成品库存工作台（10 万级 SKU 分层分页架构）</h3>
          <small>顶层品类宏观概览 → 服务端分页 SKU 列表（每页 20 条按需加载）→ 点击任意 SKU 下钻「分仓 × 效期批次」；任意数字悬停可白盒溯源，行内可改补货参数与旺季安全库存。</small>
        </div>
        <button type="button" className="btn btn-sm btn-soft" onClick={() => void bulkCategorySafety()} disabled={busy === 'bulk'} data-bulk-category-safety="1">
          {busy === 'bulk' ? '调参中…' : `整品类旺季调参${category !== 'all' ? `（${category}→32天）` : ''}`}
        </button>
      </div>

      {data && (
        <div className="v3-wb-macro">
          <div className="v3-wb-macro-cards">
            <div className="v3-wb-macro-card">
              <span>在售 SKU</span><strong className="tnum">{fmtNum(data.macro.sku_count, 0)}</strong><small>服务端实时聚合</small>
            </div>
            <div className="v3-wb-macro-card">
              <span>全网在库 / 在途</span><strong className="tnum">{fmtNum(data.macro.on_hand_qty, 0)} / {fmtNum(data.macro.in_transit_qty, 0)}</strong><small>单位：箱</small>
            </div>
            <div className="v3-wb-macro-card">
              <span>安全库存合计</span><strong className="tnum">{fmtNum(data.macro.safety_stock_qty, 0)}</strong><small>支持旺季分时段</small>
            </div>
            <div className="v3-wb-macro-card">
              <span>库存资金占用</span><strong className="tnum">¥{fmtNum(data.macro.stock_value_wan, 1)} 万</strong><small>按单位成本核算</small>
            </div>
          </div>
          <div className="v3-wb-health-row">
            <span className="v3-filter-label">健康分布</span>
            <button type="button" className={`v3-wb-health-chip ${health === 'all' ? 'active' : ''}`} onClick={() => { setHealth('all'); setPage(1); }}>
              全部 <b>{data.macro.sku_count}</b>
            </button>
            {data.macro.health.map((h) => (
              <button key={h.key} type="button" className={`v3-wb-health-chip is-${h.key} ${health === h.key ? 'active' : ''}`} onClick={() => { setHealth(health === h.key ? 'all' : h.key); setPage(1); }}>
                {h.label} <b>{h.count}</b>
              </button>
            ))}
            <span className="sub-text" title={data.macro.formula}>口径：{data.macro.formula}</span>
          </div>
          <div className="v3-wb-cat-row">
            <button type="button" className={`v3-wb-cat-card ${category === 'all' ? 'active' : ''}`} onClick={() => { setCategory('all'); setPage(1); }}>
              <strong>全部品类</strong><small>{data.macro.sku_count} SKU · ¥{fmtNum(data.macro.stock_value_wan, 1)} 万</small>
            </button>
            {data.categories.map((c) => (
              <button key={c.category} type="button" className={`v3-wb-cat-card ${category === c.category ? 'active' : ''}`} onClick={() => { setCategory(category === c.category ? 'all' : c.category); setPage(1); }} data-wb-category={c.category}>
                <strong>{c.category}</strong>
                <small>{c.sku_count} SKU · 在库 {fmtNum(c.on_hand, 0)} 箱 · 风险 {c.risk_count} 项</small>
              </button>
            ))}
          </div>
        </div>
      )}

      <div className="v3-wb-toolbar">
        <input
          className="text-input v3-queue-search"
          placeholder="输入 SKU 编码 / 商品名称，秒级穿透检索 10 万级商品"
          value={searchInput}
          onChange={(e) => setSearchInput(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter') { setSearch(searchInput.trim()); setPage(1); } }}
          data-workbench-search="1"
        />
        <button type="button" className="btn btn-sm btn-primary" onClick={() => { setSearch(searchInput.trim()); setPage(1); }} data-workbench-search-btn="1">搜索</button>
        {(search || category !== 'all' || health !== 'all') && (
          <button type="button" className="btn btn-sm btn-soft" onClick={() => { setSearchInput(''); setSearch(''); setCategory('all'); setHealth('all'); setPage(1); }}>清空筛选</button>
        )}
        <span className="sub-text">当前筛选 {data?.pagination.total ?? 0} 条 · 第 {data?.pagination.page ?? 1} / {data?.pagination.total_pages ?? 1} 页（按需分页，不全量加载）</span>
      </div>

      <div className="tbl-wrap">
        <table className="tbl v3-compact-tbl v3-wb-table">
          <thead>
            <tr>
              <th>商品名称 / SKU</th>
              <th>品类</th>
              <th>健康状态</th>
              <th className="num">在库 / 安全线</th>
              <th className="num">在途</th>
              <th className="num">DOS</th>
              <th className="num">库存金额</th>
              <th>补货参数</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {loading && !data && <tr><td colSpan={9}><div className="empty-state">正在加载库存工作台…</div></td></tr>}
            {data && data.items.length === 0 && <tr><td colSpan={9}><div className="empty-state">当前筛选条件下无 SKU</div></td></tr>}
            {data && data.items.map((it) => (
              <tr key={it.sku_id} data-wb-sku={it.sku_id}>
                <td>
                  <button type="button" className="v3-link-btn" style={{ fontWeight: 700 }} onClick={() => void openDetail(it.sku_id)}>{it.sku_name}</button>
                  <div className="v3-cell-sub tnum">{it.sku_id} · {it.demand_class} · {it.wh_count} 仓</div>
                </td>
                <td>{it.category}</td>
                <td>
                  <button type="button" className={`pill ${HEALTH_TONE[it.health_key] || 'pill-ok'}`} onClick={() => { setHealth(it.health_key); setPage(1); }} title="点击按该健康状态筛选">
                    {it.health_label}
                  </button>
                </td>
                <td className="num tnum">
                  <RichHoverCard
                    as="span"
                    content={{
                      title: `${it.sku_name} · 在库与安全线`,
                      badge: `${fmtNum(it.on_hand, 0)} / ${fmtNum(it.safety_stock, 0)} ${it.unit}`,
                      rows: metrics(it).map((m) => ({ label: m.label, value: m.value })),
                      footer: it.whitebox.safety_stock_formula,
                    }}
                  >
                    <strong className={it.on_hand < it.safety_stock ? 'is-risk-txt' : ''}>{fmtNum(it.on_hand, 0)}</strong>
                    <span className="v3-cell-sub"> / {fmtNum(it.safety_stock, 0)}</span>
                  </RichHoverCard>
                </td>
                <td className="num tnum" title={it.whitebox.in_transit}>{fmtNum(it.in_transit, 0)}</td>
                <td className="num tnum">
                  <RichHoverCard as="span" content={{ title: `${it.sku_name} · DOS 白盒`, badge: `${it.dos_days} 天`, rows: metrics(it).map((m) => ({ label: m.label, value: m.value })) }}>
                    <span className={it.dos_days < 7 ? 'is-risk-txt' : it.dos_days > 42 ? 'is-warn-txt' : ''}>{fmtNum(it.dos_days, 1)} 天</span>
                  </RichHoverCard>
                </td>
                <td className="num tnum" title={it.whitebox.stock_value_yuan}>¥{fmtNum(it.stock_value_yuan / 10000, 1)} 万</td>
                <td>
                  <span className="v3-tag-mini">{it.reorder_mode}</span> <small className="tnum">MOQ {fmtNum(it.moq_qty, 0)} · 库容 {it.max_stock_days}天</small>
                </td>
                <td>
                  <button type="button" className="btn btn-xs btn-soft" onClick={() => void openDetail(it.sku_id)} data-wb-open-detail={it.sku_id}>下钻 / 调参</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="v3-wb-pager">
        <button type="button" className="btn btn-sm btn-soft" disabled={(data?.pagination.page ?? 1) <= 1 || loading} onClick={() => void load(page - 1)}>上一页</button>
        <span className="tnum">第 {data?.pagination.page ?? 1} / {data?.pagination.total_pages ?? 1} 页 · 每页 20 条</span>
        <button type="button" className="btn btn-sm btn-soft" disabled={!data?.pagination.has_more || loading} onClick={() => void load(page + 1)} data-wb-next-page="1">下一页</button>
      </div>

      {/* DRP 补货 / 调拨 / 清仓集单工作台 */}
      <div className="v3-drp-card" data-drp-panel="1">
        <div className="v3-panel-head">
          <div>
            <h3>DRP 补货与调拨审批工作台（整托 · MOQ · 同线多品拼车 TLB）</h3>
            <small>{drp?.kpis.pallet_qty_rule || '调拨按整托取整；补产按 MOQ；同线路多品拼车集单'} · 支持批量勾选下发，调拨真实移库、补产真实生成 APS 工单、促销真实写入共识。</small>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            <span className="pill pill-warn">待审批 {drp?.kpis.pending_count ?? 0} 条</span>
            <button type="button" className="btn btn-sm btn-soft" onClick={() => setDrpOpen((v) => !v)}>{drpOpen ? '收起' : '展开'}</button>
          </div>
        </div>
        {drpOpen && drp && (
          <>
            <div className="v3-drp-kpis">
              <span>待审批 <b>{drp.kpis.pending_count}</b> 条</span>
              <span>拼车整车 <b>{drp.kpis.truck_count}</b> 车 · 干线运费 <b>¥{fmtNum(drp.kpis.freight_yuan / 10000, 2)} 万</b></span>
              <span>整托调拨 <b>{fmtNum(drp.kpis.transfer_qty, 0)}</b> 箱 · MOQ 补产 <b>{fmtNum(drp.kpis.produce_qty, 0)}</b> 箱 · 清仓 <b>{fmtNum(drp.kpis.promo_qty, 0)}</b> 箱</span>
              <button type="button" className="btn btn-sm btn-primary" disabled={drpBusy || drpPicked.size === 0} onClick={() => void approveDrp([...drpPicked])} data-drp-approve="1">
                {drpBusy ? '下发中…' : `批量下发选中（${drpPicked.size}）`}
              </button>
              <button type="button" className="btn btn-sm btn-soft" disabled={drpBusy || pendingDrp.length === 0} onClick={() => void approveDrp(pendingDrp.map((p) => p.proposal_id))} data-drp-approve-all="1">
                一键下发全部待审批
              </button>
            </div>
            {drp.routes.length > 0 && (
              <div className="v3-drp-routes">
                {drp.routes.map((r) => (
                  <div className="v3-drp-route" key={r.route_id} data-drp-route={r.route_id}>
                    <strong>{r.from_warehouse_name} → {r.to_warehouse_name}</strong>
                    <small>{r.item_count} 个 SKU 拼车 · 合计 {fmtNum(r.total_qty, 0)} 箱 · {r.trucks} 辆车（装载率 {r.load_utilization_pct}%）· 运费 ¥{fmtNum(r.freight_yuan, 0)}</small>
                  </div>
                ))}
              </div>
            )}
            <div className="tbl-wrap">
              <table className="tbl v3-compact-tbl">
                <thead>
                  <tr>
                    <th style={{ width: 36 }}><input type="checkbox" aria-label="全选待审批" checked={pendingDrp.length > 0 && pendingDrp.every((p) => drpPicked.has(p.proposal_id))} onChange={(e) => setDrpPicked(e.target.checked ? new Set(pendingDrp.map((p) => p.proposal_id)) : new Set())} /></th>
                    <th>建议单号</th><th>类型</th><th>SKU / 商品</th><th className="num">建议数量</th><th>取整规则</th><th>线路 / 成本</th><th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {pendingDrp.length === 0 && <tr><td colSpan={8}><div className="empty-state">当前无待审批 DRP 建议单</div></td></tr>}
                  {pendingDrp.map((p) => (
                    <tr key={p.proposal_id} data-drp-proposal={p.proposal_id}>
                      <td><input type="checkbox" checked={drpPicked.has(p.proposal_id)} onChange={() => toggleDrp(p.proposal_id)} aria-label={`选择 ${p.proposal_id}`} /></td>
                      <td className="tnum">{p.proposal_id}</td>
                      <td><span className="pill pill-info">{p.kind === 'transfer' ? '整托调拨' : p.kind === 'produce' ? 'MOQ补产' : '促销清仓'}</span></td>
                      <td>{p.sku_id} {p.sku_name}</td>
                      <td className="num tnum"><strong>{fmtNum(p.qty, 0)}</strong> {p.unit}</td>
                      <td>
                        {p.kind === 'transfer' && `整托 ${p.pallet_qty} 箱 × ${p.pallets} 托`}
                        {p.kind === 'produce' && `MOQ ${p.moq_qty} 箱 × ${p.moq_batches} 批`}
                        {p.kind === 'promo' && `折让 ${p.discount_pct}% · 整托 ${p.pallet_qty} 箱`}
                      </td>
                      <td>
                        {p.kind === 'transfer' ? `${p.from_warehouse_code}→${p.to_warehouse_code} · 分摊运费 ¥${fmtNum(p.allocated_freight_yuan ?? 0, 0)}（${p.route_id}）` : p.kind === 'produce' ? `产线 ${p.line_code || '—'}` : `${p.warehouse_name || ''}`}
                      </td>
                      <td><span className="pill pill-warn">{p.status}</span></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </>
        )}
      </div>

      {/* L3 下钻抽屉：分仓 × 效期批次 + 行内参数 + 旺季安全库存 */}
      <SlideDrawer
        open={detailOpen}
        onClose={() => setDetailOpen(false)}
        title={detail ? `${detail.sku.sku_name} · 分仓×效期批次` : 'SKU 下钻'}
        subtitle={detail ? `${detail.sku.sku_id} · ${detail.sku.category} · 整托 ${detail.sku.pallet_qty} 箱` : ''}
        width={620}
      >
        {detailLoading && <div className="empty-state">正在穿透下钻…</div>}
        {detail && (
          <div className="v3-wb-detail">
            <div className="v3-gov-form">
              <label className="v3-gov-field">
                <span>补货模式</span>
                <select className="ctx-select" value={pMode} onChange={(e) => setPMode(e.target.value)} data-wb-param-mode="1">
                  <option value="min_max">min_max 最小最大法</option>
                  <option value="rop_qty">rop_qty 再订货点</option>
                  <option value="dos_cover">dos_cover 覆盖天数</option>
                  <option value="lot_for_lot">lot_for_lot 逐批补货</option>
                </select>
              </label>
              <label className="v3-gov-field">
                <span>MOQ（箱）</span>
                <input type="number" className="text-input tnum" value={pMoq} onChange={(e) => setPMoq(Number(e.target.value) || 0)} data-wb-param-moq="1" />
              </label>
              <label className="v3-gov-field">
                <span>最大库容天数</span>
                <input type="number" className="text-input tnum" value={pMaxDays} onChange={(e) => setPMaxDays(Number(e.target.value) || 0)} />
              </label>
              <label className="v3-gov-field">
                <span>调出保底天数</span>
                <input type="number" className="text-input tnum" value={pFloor} onChange={(e) => setPFloor(Number(e.target.value) || 0)} />
              </label>
              <div className="v3-gov-actions">
                <button type="button" className="btn btn-sm btn-soft" disabled={busy === 'params'} onClick={() => void saveParams()} data-wb-save-params="1">{busy === 'params' ? '保存中…' : '保存行内参数'}</button>
              </div>
            </div>

            {detail.levels.map((lv) => (
              <div className="v3-wb-level" key={lv.warehouse_code}>
                <div className="v3-wb-level-head">
                  <strong>{lv.warehouse_name}</strong>
                  <span className="tnum">在库 {fmtNum(lv.on_hand, 0)} · 在途 {fmtNum(lv.in_transit, 0)} · 安全线 {fmtNum(lv.safety_stock, 0)} · DOS {lv.dos_days} 天</span>
                  {lv.safety_schedule && <span className="pill pill-warn">旺季分时段 {lv.safety_schedule.effective_from}~{lv.safety_schedule.effective_to} 生效，到期回落至 {fmtNum(lv.safety_stock_base, 0)}</span>}
                </div>
                <table className="tbl v3-compact-tbl">
                  <thead><tr><th>批次</th><th className="num">数量</th><th className="num">剩余效期</th><th>效期占比</th><th>状态</th></tr></thead>
                  <tbody>
                    {lv.batches.map((b) => (
                      <tr key={b.batch_id}>
                        <td className="tnum">{b.batch_id}</td>
                        <td className="num tnum">{fmtNum(b.qty, 0)} {detail.sku.unit}</td>
                        <td className="num tnum">{b.remaining_days} 天</td>
                        <td className="tnum">{b.shelf_life_pct}%</td>
                        <td><span className={`pill ${b.status === '近效期' ? 'pill-warn' : 'pill-ok'}`}>{b.status}</span></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ))}

            <div className="v3-wb-safety-form" data-wb-safety-form="1">
              <h4>安全库存全量调参（支持旺季分时段生效 + 自动回落 + 联动补产工单）</h4>
              <div className="v3-gov-form">
                <label className="v3-gov-field">
                  <span>仓库</span>
                  <select className="ctx-select" value={ssWh} onChange={(e) => {
                    setSsWh(e.target.value);
                    const lv = detail.levels.find((x) => x.warehouse_code === e.target.value);
                    if (lv) setSsVal(String(Math.round(lv.safety_stock)));
                  }} data-wb-ss-wh="1">
                    {detail.levels.map((lv) => <option key={lv.warehouse_code} value={lv.warehouse_code}>{lv.warehouse_name}</option>)}
                  </select>
                </label>
                <label className="v3-gov-field">
                  <span>安全库存（箱）</span>
                  <input type="number" className="text-input tnum" value={ssVal} onChange={(e) => setSsVal(e.target.value)} data-wb-ss-val="1" />
                </label>
                <label className="v3-gov-field">
                  <span>分时段生效起（可选）</span>
                  <input type="date" className="text-input" value={ssFrom} onChange={(e) => setSsFrom(e.target.value)} data-wb-ss-from="1" />
                </label>
                <label className="v3-gov-field">
                  <span>分时段结束（到期自动回落）</span>
                  <input type="date" className="text-input" value={ssTo} onChange={(e) => setSsTo(e.target.value)} data-wb-ss-to="1" />
                </label>
                <label className="v3-gov-field is-grow">
                  <span>调整原因</span>
                  <input type="text" className="text-input" value={ssReason} onChange={(e) => setSsReason(e.target.value)} data-wb-ss-reason="1" />
                </label>
                <label className="v3-gov-check">
                  <input type="checkbox" checked={ssAutoWo} onChange={(e) => setSsAutoWo(e.target.checked)} data-wb-ss-auto-wo="1" />
                  <span>同步重算净需求并一键生成补产工单（进入 APS 甘特图与齐套校验）</span>
                </label>
                <div className="v3-gov-actions">
                  <button type="button" className="btn btn-sm btn-primary" disabled={busy === 'ss'} onClick={() => void applySafetyStock()} data-wb-ss-save="1">
                    {busy === 'ss' ? '保存联动中…' : '保存安全库存并联动产线工单'}
                  </button>
                </div>
              </div>
              <div className="sub-text">旺季可设置生效起止日期（如春节 2026-12-07 ~ 2027-02-28）：期间按调高后安全线计算净需求，到期自动回落到基础安全线。</div>
            </div>
          </div>
        )}
      </SlideDrawer>
    </div>
  );
}
