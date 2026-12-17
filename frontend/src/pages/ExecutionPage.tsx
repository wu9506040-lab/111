import { useCallback, useEffect, useMemo, useState } from 'react';
import { apiGet, apiPost, apiUpload, fmtNum } from '../api/client';
import { useAppContext } from '../store/AppContext';

interface ExecWo {
  mo_id: string;
  sku_id: string;
  sku_name: string;
  line_code: string;
  line_name: string;
  factory_code: string;
  plan_qty: number;
  plan_hours: number;
  due_date: string;
  priority: string;
  kitting_status: string;
  exec_status: string;
  completed_qty: number;
  scrap_qty: number;
  original_plan_qty: number;
  received_qty: number;
}

interface ExecReport {
  report_id: string;
  mo_id: string;
  report_date: string;
  good_qty: number;
  scrap_qty: number;
  actual_hours: number;
  operator: string;
  notes: string;
  created_at: string;
}

interface ExecBatch {
  batch_no: string;
  sku_id: string;
  sku_name: string;
  mo_id: string;
  warehouse_code: string;
  production_date: string;
  expiry_date: string;
  total_shelf_life_days: number;
  qty: number;
  remaining_qty: number;
  status: string;
  qa_release_at: string;
}

interface ExecShipment {
  shipment_id: string;
  order_id: string;
  customer: string;
  channel: string;
  sku_id: string;
  sku_name: string;
  batch_no: string;
  qty: number;
  warehouse_code: string;
  ship_date: string;
  actor: string;
  created_at: string;
}

interface ExecOrder {
  order_id: string;
  customer: string;
  channel: string;
  sku_id: string;
  sku_name: string;
  qty: number;
  unit: string;
  base_unit?: string;
  conversion_factor?: number;
  remaining_order_qty?: number;
  remaining_base_qty?: number;
  conversion_hint?: string;
  due_date: string;
  status: string;
  shipped_qty: number;
  shipped_at: string;
  priority: string;
}

interface ExecWarehouse {
  warehouse_code: string;
  warehouse_name: string;
  role: string;
  region?: string;
}

interface Dashboard {
  work_orders: ExecWo[];
  reports: ExecReport[];
  batches: ExecBatch[];
  shipments: ExecShipment[];
  sales_orders: ExecOrder[];
  warehouses?: ExecWarehouse[];
  policy: { fg_qa_hold_hours: number; raw_qa_hold_hours: number; shelf_life_acceptance_ratio: number };
  customer_rules: { rule_id: string; customer_name: string; channel: string; min_accept_pct: number; qa_hold_hours: number }[];
}

interface ReportResp {
  report_id: string;
  mo_id: string;
  good_qty: number;
  scrap_qty: number;
  remaining_qty: number;
  exec_status: string;
  next_day_continuation_date: string;
}

interface ReceiptResp {
  batch_no: string;
  sku_id: string;
  qty: number;
  status: string;
  expiry_date: string;
  materials_consumed: { material_id: string; material_name: string; deducted: number; on_hand_after: number | null }[];
}

interface ShipResp {
  sku_id: string;
  qty: number;
  base_unit?: string;
  order_qty_shipped?: number;
  order_unit?: string;
  conversion_factor?: number;
  customer: string;
  ship_date: string;
  shipments: { shipment_id: string; batch_no: string; qty: number; expiry_date: string; remaining_shelf_life_pct: number }[];
  blocked_batches: { batch_no: string; reason: string }[];
  actual_writeback: { week_start: string; new_qty: number; added_qty: number };
  forecast_refresh: { refreshed: boolean; version?: string; error?: string };
}

type PipelineStep = 'report' | 'receipt' | 'qa' | 'ship';

export default function ExecutionPage() {
  const { pushToast, meta, factory, currentUser, refreshAll } = useAppContext();
  const anchorDate = String(meta?.enterprise?.as_of_date || '2026-12-07').slice(0, 10);
  const actorName = currentUser?.display_name || '车间计划员';

  const [data, setData] = useState<Dashboard | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [lastMsg, setLastMsg] = useState('');
  const [activeTab, setActiveTab] = useState<PipelineStep>('report');
  const [keyword, setKeyword] = useState('');

  const [reportMo, setReportMo] = useState('');
  const [reportGood, setReportGood] = useState('');
  const [reportScrap, setReportScrap] = useState('0');
  const [reportHours, setReportHours] = useState('2');

  const [receiptMo, setReceiptMo] = useState('');
  const [receiptQty, setReceiptQty] = useState('');
  const [receiptWh, setReceiptWh] = useState('');
  const [shipDate, setShipDate] = useState(anchorDate);

  const load = useCallback(() => {
    setLoading(true);
    apiGet<Dashboard>('/execution/dashboard', { factory })
      .then((res) => {
        setData(res);
        const whs = res.warehouses || [];
        if (whs.length > 0) {
          setReceiptWh((prev) => (prev && whs.some((w) => w.warehouse_code === prev) ? prev : whs[0].warehouse_code));
        } else {
          setReceiptWh((prev) => prev || 'WH-DG');
        }
      })
      .catch((e: Error) => pushToast('err', `车间执行数据加载失败：${e.message}`))
      .finally(() => setLoading(false));
  }, [factory, pushToast]);

  useEffect(() => {
    load();
  }, [load]);

  const kw = keyword.trim().toLowerCase();

  const openWos = useMemo(
    () => (data?.work_orders || []).filter((w) => w.exec_status !== '已完工' && Number(w.plan_qty || 0) > 0),
    [data],
  );
  const reportableWos = useMemo(
    () => [...openWos].sort((a, b) => Number(b.plan_qty) - Number(a.plan_qty)),
    [openWos],
  );
  const filteredOpenWos = useMemo(
    () =>
      !kw
        ? openWos
        : openWos.filter((w) =>
            `${w.mo_id} ${w.sku_id} ${w.sku_name} ${w.line_code} ${w.line_name} ${w.exec_status}`.toLowerCase().includes(kw),
          ),
    [openWos, kw],
  );

  const receivableWos = useMemo(
    () => (data?.work_orders || []).filter((w) => Number(w.completed_qty || 0) - Number(w.received_qty || 0) > 0.01),
    [data],
  );
  const filteredReceivableWos = useMemo(
    () =>
      !kw
        ? receivableWos
        : receivableWos.filter((w) =>
            `${w.mo_id} ${w.sku_id} ${w.sku_name} ${w.line_code} ${w.exec_status}`.toLowerCase().includes(kw),
          ),
    [receivableWos, kw],
  );

  const pendingBatches = useMemo(() => (data?.batches || []).filter((b) => b.status === '待检'), [data]);
  const frozenBatches = useMemo(() => (data?.batches || []).filter((b) => b.status === '已冻结'), [data]);
  const releasedBatches = useMemo(
    () => (data?.batches || []).filter((b) => b.status === '已放行' && Number(b.remaining_qty) > 0),
    [data],
  );
  const filteredBatches = useMemo(() => {
    const list = data?.batches || [];
    if (!kw) return list;
    return list.filter((b) =>
      `${b.batch_no} ${b.sku_id} ${b.sku_name} ${b.warehouse_code} ${b.mo_id} ${b.status}`.toLowerCase().includes(kw),
    );
  }, [data, kw]);

  const undeliveredOrders = useMemo(
    () =>
      (data?.sales_orders || []).filter(
        (o) => !['已取消', '已关闭', '已发货'].includes(o.status) && Number(o.qty) - Number(o.shipped_qty || 0) > 0.01,
      ),
    [data],
  );
  const filteredOrders = useMemo(() => {
    if (!kw) return undeliveredOrders;
    return undeliveredOrders.filter((o) =>
      `${o.order_id} ${o.customer} ${o.channel} ${o.sku_id} ${o.sku_name} ${o.status}`.toLowerCase().includes(kw),
    );
  }, [undeliveredOrders, kw]);

  const filteredReports = useMemo(() => {
    const list = data?.reports || [];
    if (!kw) return list;
    return list.filter((r) => `${r.report_id} ${r.mo_id} ${r.operator} ${r.notes}`.toLowerCase().includes(kw));
  }, [data, kw]);

  const filteredShipments = useMemo(() => {
    const list = data?.shipments || [];
    if (!kw) return list;
    return list.filter((s) =>
      `${s.shipment_id} ${s.order_id} ${s.batch_no} ${s.sku_id} ${s.sku_name} ${s.customer}`.toLowerCase().includes(kw),
    );
  }, [data, kw]);

  const warehouses = useMemo<ExecWarehouse[]>(
    () =>
      data?.warehouses && data.warehouses.length > 0
        ? data.warehouses
        : [
            { warehouse_code: 'WH-DG', warehouse_name: '华南东莞总仓', role: 'CDC' },
            { warehouse_code: 'WH-JX', warehouse_name: '华东嘉兴中转仓', role: 'RDC' },
            { warehouse_code: 'WH-TJ', warehouse_name: '华北天津分仓', role: 'RDC' },
          ],
    [data],
  );

  const chooseReportMo = (mo: string) => {
    setReportMo(mo);
    const w = (data?.work_orders || []).find((x) => x.mo_id === mo);
    if (w) {
      setReportGood(String(Math.round(Number(w.plan_qty))));
      setReportHours(String(Math.max(1, Number(w.plan_hours || 1))));
    }
  };

  const chooseReceiptMo = (mo: string) => {
    setReceiptMo(mo);
    const w = (data?.work_orders || []).find((x) => x.mo_id === mo);
    if (w) setReceiptQty(String(Math.round(Number(w.completed_qty) - Number(w.received_qty))));
  };

  const submitReport = async () => {
    if (!reportMo) {
      pushToast('warn', '请先选择报工工单');
      return;
    }
    setBusy('report');
    try {
      const res = await apiPost<ReportResp>('/execution/mes-reports', {
        mo_id: reportMo,
        good_qty: Number(reportGood || 0),
        scrap_qty: Number(reportScrap || 0),
        actual_hours: Number(reportHours || 0),
        report_date: anchorDate,
        operator: actorName,
        notes: '车间执行工作台报工',
      });
      setLastMsg(
        `报工成功：${res.report_id} · 良品 ${fmtNum(res.good_qty, 0)} 箱 / 报废 ${fmtNum(res.scrap_qty, 0)} 箱 · 剩余 ${fmtNum(res.remaining_qty, 0)} 箱（${res.exec_status}${res.next_day_continuation_date ? `，次日 ${res.next_day_continuation_date} 续排` : '，已进入「② 完工入库」队列'}）`,
      );
      pushToast(
        'ok',
        `报工已入库：剩余 ${fmtNum(res.remaining_qty, 0)} 箱${res.next_day_continuation_date ? `，已自动滚入 ${res.next_day_continuation_date} 在制续排` : '，工单已完工待入库'}`,
      );
      setReportMo('');
      load();
      refreshAll();
    } catch (e) {
      pushToast('err', `报工失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setBusy('');
    }
  };

  const uploadReports = async (file: File) => {
    setBusy('import');
    try {
      const res = await apiUpload<{ processed: number; failed: number; errors: { row_no: number; mo_id: string; error: string }[] }>(
        '/execution/mes-reports/import',
        file,
      );
      setLastMsg(`报工模板导入：成功 ${res.processed} 行 / 失败 ${res.failed} 行${res.errors.length ? `（首行错误：${res.errors[0].error}）` : ''}`);
      pushToast(res.failed ? 'warn' : 'ok', `报工批量导入完成：成功 ${res.processed} 行，失败 ${res.failed} 行`);
      load();
      refreshAll();
    } catch (e) {
      pushToast('err', `报工导入失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setBusy('');
    }
  };

  const submitReceipt = async () => {
    if (!receiptMo) {
      pushToast('warn', '请选择有完工待入库量的工单');
      return;
    }
    setBusy('receipt');
    try {
      const res = await apiPost<ReceiptResp>('/execution/receipts', {
        mo_id: receiptMo,
        qty: Number(receiptQty || 0),
        warehouse_code: receiptWh || warehouses[0]?.warehouse_code || 'WH-DG',
        production_date: anchorDate,
        operator: actorName,
      });
      setLastMsg(
        `完工入库成功：批次 ${res.batch_no} · ${fmtNum(res.qty, 0)} 箱（${res.status}）· 效期至 ${res.expiry_date} · 扣减原料 ${res.materials_consumed.length} 项`,
      );
      pushToast('ok', `完工入库 ${fmtNum(res.qty, 0)} 箱 → 批次 ${res.batch_no}（${res.status}，效期 ${res.expiry_date}）`);
      setReceiptMo('');
      load();
      refreshAll();
    } catch (e) {
      pushToast('err', `完工入库失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setBusy('');
    }
  };

  const decideBatch = async (batchNo: string, decision: 'release' | 'reject' | 'freeze') => {
    setBusy(`qa-${batchNo}`);
    try {
      await apiPost('/execution/qa-release', { batch_no: batchNo, decision, actor: actorName });
      const label = decision === 'release' ? '已放行' : decision === 'reject' ? '已拒收并冲减在库' : '已冻结';
      setLastMsg(`批次 ${batchNo} 质检处置完成：${label}`);
      pushToast(
        'ok',
        `批次 ${batchNo} ${decision === 'release' ? '已放行（可用于 FEFO 出货）' : decision === 'reject' ? '已拒收并同步冲减仓库在库' : '已冻结（支持重新放行或拒收）'}`,
      );
      load();
      refreshAll();
    } catch (e) {
      pushToast('err', `质检处置失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setBusy('');
    }
  };

  const shipOrder = async (order: ExecOrder) => {
    setBusy(`ship-${order.order_id}`);
    try {
      const res = await apiPost<ShipResp>('/execution/shipments', {
        order_id: order.order_id,
        ship_date: shipDate,
        actor: actorName,
        refresh_forecast: true,
      });
      const baseU = res.base_unit || order.base_unit || '箱';
      const ordU = res.order_unit || order.unit || baseU;
      const qtySummary =
        ordU !== baseU && res.order_qty_shipped != null
          ? `${fmtNum(res.order_qty_shipped, 0)} ${ordU}（折算 ${fmtNum(res.qty, 2)} ${baseU}）`
          : `${fmtNum(res.qty, 0)} ${baseU}`;
      setLastMsg(
        `销售出货完成：${order.order_id} · ${qtySummary} · FEFO 扣减 ${res.shipments.map((s) => `${s.batch_no}(${fmtNum(s.qty, 2)}${baseU},效期${s.expiry_date})`).join('、')}；实绩回写 ${res.actual_writeback.week_start} +${fmtNum(res.actual_writeback.added_qty, 2)} ${baseU}${res.forecast_refresh.refreshed ? `，已触发预测重算 ${res.forecast_refresh.version || ''}` : ''}`,
      );
      pushToast('ok', `已 FEFO 出货 ${qtySummary}，实绩自动回写并驱动下一轮预测更新`);
      load();
      refreshAll();
    } catch (e) {
      pushToast('err', `销售出货被拦截：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setBusy('');
    }
  };

  if (loading && !data) return <div className="empty-state">正在加载车间执行回流工作台…</div>;
  if (!data) return <div className="empty-state">暂无车间执行数据</div>;

  return (
    <div className="v3-execution" data-execution-page="1">
      <div className="v3-exec-head">
        <div>
          <h2>车间执行与实绩回流</h2>
          <p>① 产线报工 → ② 完工入库（生成批次/扣减多级 BOM 原料）→ ③ QA 放行/冻结/拒收 → ④ FEFO 多单位出货与实绩回流</p>
        </div>
        <div className="v3-exec-policy-pills">
          <span className="pill pill-brand">操作人 {actorName}</span>
          <span className="pill pill-brand">成品待检放行 {data.policy.fg_qa_hold_hours}h</span>
          <span className="pill pill-warn">客户效期允收红线 {Math.round(Number(data.policy.shelf_life_acceptance_ratio || 0) * 100)}%</span>
          <span className="pill pill-neutral">基准日 {anchorDate}</span>
        </div>
      </div>

      {lastMsg && <div className="v3-exec-lastmsg" data-exec-last-msg="1">✅ {lastMsg}</div>}

      <div className="v3-exec-kpis">
        <div className="v3-exec-kpi"><span>待报工工单</span><strong>{openWos.length}</strong></div>
        <div className="v3-exec-kpi"><span>待完工入库工单</span><strong>{receivableWos.length}</strong></div>
        <div className="v3-exec-kpi"><span>待检 / 已冻结批次</span><strong>{pendingBatches.length} / {frozenBatches.length}</strong></div>
        <div className="v3-exec-kpi"><span>已放行可用批次</span><strong>{releasedBatches.length}</strong></div>
        <div className="v3-exec-kpi"><span>待发销售订单</span><strong>{undeliveredOrders.length}</strong></div>
      </div>

      {/* 4 步流水线 Tab + 全局关键词搜索 */}
      <div className="v3-sop-topbar" style={{ marginBottom: 12 }} data-exec-pipeline-tabs="1">
        <div className="v3-sop-tabs">
          <button
            type="button"
            className={`v3-sop-tab ${activeTab === 'report' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('report')}
            data-exec-tab="report"
          >
            ① 产线报工
            <span className="v3-tab-badge">{openWos.length}</span>
          </button>
          <button
            type="button"
            className={`v3-sop-tab ${activeTab === 'receipt' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('receipt')}
            data-exec-tab="receipt"
          >
            ② 完工入库
            <span className="v3-tab-badge">{receivableWos.length}</span>
          </button>
          <button
            type="button"
            className={`v3-sop-tab ${activeTab === 'qa' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('qa')}
            data-exec-tab="qa"
          >
            ③ QA 放行
            <span className={`v3-tab-badge ${(pendingBatches.length + frozenBatches.length) > 0 ? 'is-risk' : ''}`}>
              {pendingBatches.length + frozenBatches.length}
            </span>
          </button>
          <button
            type="button"
            className={`v3-sop-tab ${activeTab === 'ship' ? 'is-active' : ''}`}
            onClick={() => setActiveTab('ship')}
            data-exec-tab="ship"
          >
            ④ FEFO 出货
            <span className="v3-tab-badge">{undeliveredOrders.length}</span>
          </button>
        </div>
        <div className="v3-sop-controls">
          <input
            type="text"
            className="text-input v3-queue-search"
            placeholder="搜索工单 / SKU / 批次 / 订单 / 客户…"
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            data-exec-search="1"
          />
          {keyword && (
            <button type="button" className="btn btn-sm btn-soft" onClick={() => setKeyword('')}>清空</button>
          )}
        </div>
      </div>

      {/* Tab ① 产线报工 */}
      {activeTab === 'report' && (
        <div className="v3-exec-grid">
          <section className="card v3-exec-card">
            <h3>① 产线报工（良品 / 报废 / 实际工时）</h3>
            <div className="v3-exec-form">
              <label>工单
                <select className="text-input" value={reportMo} onChange={(e) => chooseReportMo(e.target.value)} data-exec-report-mo="1">
                  <option value="">选择在排工单…</option>
                  {reportableWos.map((w) => (
                    <option key={w.mo_id} value={w.mo_id}>{w.mo_id} · {w.sku_name} · 剩余 {fmtNum(w.plan_qty, 0)} 箱 · {w.line_code}</option>
                  ))}
                </select>
              </label>
              <label>合格完工量<input className="text-input tnum" type="number" value={reportGood} onChange={(e) => setReportGood(e.target.value)} data-exec-report-good="1" /></label>
              <label>报废量<input className="text-input tnum" type="number" value={reportScrap} onChange={(e) => setReportScrap(e.target.value)} /></label>
              <label>实际工时(h)<input className="text-input tnum" type="number" value={reportHours} onChange={(e) => setReportHours(e.target.value)} /></label>
              <div className="v3-exec-actions">
                <button type="button" className="btn btn-sm btn-primary" disabled={busy === 'report'} onClick={() => void submitReport()} data-exec-submit-report="1">
                  {busy === 'report' ? '报工中…' : '提交报工（剩余自动次日续排）'}
                </button>
                <label className="btn btn-sm btn-soft v3-exec-file-btn">
                  模板批量导入 CSV/XLSX
                  <input
                    type="file"
                    accept=".csv,.xlsx,.xlsm"
                    style={{ display: 'none' }}
                    data-exec-report-import="1"
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) void uploadReports(f);
                      e.target.value = '';
                    }}
                  />
                </label>
              </div>
            </div>
            <div className="v3-exec-table-wrap">
              <table className="v3-exec-table">
                <thead>
                  <tr><th>工单</th><th>SKU</th><th>产线</th><th>剩余计划(箱)</th><th>累计完工</th><th>累计报废</th><th>已入库</th><th>状态</th><th>交期</th><th>快捷</th></tr>
                </thead>
                <tbody>
                  {filteredOpenWos.length === 0 && <tr><td colSpan={10} className="sub-text">暂无符合条件的待报工工单</td></tr>}
                  {filteredOpenWos.map((w) => (
                    <tr key={w.mo_id}>
                      <td>{w.mo_id}</td><td>{w.sku_id} {w.sku_name}</td><td>{w.line_code}</td>
                      <td className="tnum">{fmtNum(w.plan_qty, 0)}</td><td className="tnum">{fmtNum(w.completed_qty, 0)}</td>
                      <td className="tnum">{fmtNum(w.scrap_qty, 0)}</td><td className="tnum">{fmtNum(w.received_qty, 0)}</td>
                      <td><span className="pill pill-neutral">{w.exec_status}</span></td><td className="tnum">{w.due_date}</td>
                      <td><button type="button" className="btn btn-xs btn-soft" onClick={() => chooseReportMo(w.mo_id)}>选填</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          <section className="card v3-exec-card">
            <h3>报工流水（共 {filteredReports.length} 条）</h3>
            <div className="v3-exec-table-wrap">
              <table className="v3-exec-table">
                <thead><tr><th>报工单</th><th>工单</th><th>日期</th><th>良品</th><th>报废</th><th>工时</th><th>操作人</th></tr></thead>
                <tbody>
                  {filteredReports.length === 0 && <tr><td colSpan={7} className="sub-text">暂无报工记录</td></tr>}
                  {filteredReports.map((r) => (
                    <tr key={r.report_id}>
                      <td>{r.report_id}</td><td>{r.mo_id}</td><td className="tnum">{r.report_date}</td>
                      <td className="tnum">{fmtNum(r.good_qty, 0)}</td><td className="tnum">{fmtNum(r.scrap_qty, 0)}</td>
                      <td className="tnum">{fmtNum(r.actual_hours, 1)}</td><td>{r.operator}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}

      {/* Tab ② 完工入库 */}
      {activeTab === 'receipt' && (
        <section className="card v3-exec-card">
          <h3>② 完工入库（含满额报工已完工待入库工单 · 生成待检批次 + 扣减多级 BOM 原料）</h3>
          <div className="v3-exec-form">
            <label>待入库工单
              <select className="text-input" value={receiptMo} onChange={(e) => chooseReceiptMo(e.target.value)} data-exec-receipt-mo="1">
                <option value="">选择已完工待入库工单…</option>
                {receivableWos.map((w) => (
                  <option key={w.mo_id} value={w.mo_id}>
                    {w.mo_id} · {w.sku_name} · 待入库 {fmtNum(Number(w.completed_qty) - Number(w.received_qty), 0)} 箱（{w.exec_status}）
                  </option>
                ))}
              </select>
            </label>
            <label>入库数量(箱)<input className="text-input tnum" type="number" value={receiptQty} onChange={(e) => setReceiptQty(e.target.value)} data-exec-receipt-qty="1" /></label>
            <label>入库仓库
              <select className="text-input" value={receiptWh} onChange={(e) => setReceiptWh(e.target.value)} data-exec-receipt-wh="1">
                {warehouses.map((w) => (
                  <option key={w.warehouse_code} value={w.warehouse_code}>{w.warehouse_code} {w.warehouse_name} ({w.role})</option>
                ))}
              </select>
            </label>
            <div className="v3-exec-actions">
              <button type="button" className="btn btn-sm btn-primary" disabled={busy === 'receipt'} onClick={() => void submitReceipt()} data-exec-submit-receipt="1">
                {busy === 'receipt' ? '入库中…' : '完工入库（生成待检批次 + 扣减原料）'}
              </button>
            </div>
          </div>
          <div className="v3-exec-table-wrap">
            <table className="v3-exec-table" data-exec-receivable-table="1">
              <thead><tr><th>工单</th><th>SKU</th><th>产线</th><th>累计完工(箱)</th><th>已入库(箱)</th><th>待入库(箱)</th><th>执行状态</th><th>交期</th><th>操作</th></tr></thead>
              <tbody>
                {filteredReceivableWos.length === 0 && (
                  <tr><td colSpan={9} className="sub-text">暂无待入库工单，请先在「① 产线报工」提交合格完工量</td></tr>
                )}
                {filteredReceivableWos.map((w) => {
                  const pending = Math.max(0, Number(w.completed_qty || 0) - Number(w.received_qty || 0));
                  return (
                    <tr key={w.mo_id}>
                      <td>{w.mo_id}</td><td>{w.sku_id} {w.sku_name}</td><td>{w.line_code}</td>
                      <td className="tnum">{fmtNum(w.completed_qty, 0)}</td><td className="tnum">{fmtNum(w.received_qty, 0)}</td>
                      <td className="tnum"><strong>{fmtNum(pending, 0)}</strong></td>
                      <td><span className={`pill ${w.exec_status === '已完工' ? 'pill-ok' : 'pill-warn'}`}>{w.exec_status}</span></td>
                      <td className="tnum">{w.due_date}</td>
                      <td><button type="button" className="btn btn-xs btn-primary" onClick={() => chooseReceiptMo(w.mo_id)}>填写入库</button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Tab ③ QA 放行 */}
      {activeTab === 'qa' && (
        <section className="card v3-exec-card">
          <h3>③ QA 质检放行与批次台账（共 {filteredBatches.length} 个批次 · 已冻结批次支持重新放行或拒收冲减在库）</h3>
          <div className="v3-exec-table-wrap">
            <table className="v3-exec-table" data-exec-batches="1">
              <thead><tr><th>批次号</th><th>SKU</th><th>来源工单</th><th>仓库</th><th>生产日期</th><th>到期日</th><th>剩余(箱)</th><th>状态</th><th>质检处置</th></tr></thead>
              <tbody>
                {filteredBatches.length === 0 && <tr><td colSpan={9} className="sub-text">暂无符合条件的成品批次</td></tr>}
                {filteredBatches.map((b) => (
                  <tr key={b.batch_no} data-batch-no={b.batch_no} data-batch-status={b.status}>
                    <td>{b.batch_no}</td><td>{b.sku_id} {b.sku_name}</td><td>{b.mo_id || '—'}</td><td>{b.warehouse_code}</td>
                    <td className="tnum">{b.production_date}</td><td className="tnum">{b.expiry_date}</td>
                    <td className="tnum">{fmtNum(b.remaining_qty, 1)}</td>
                    <td>
                      <span className={`pill ${b.status === '已放行' ? 'pill-ok' : b.status === '待检' ? 'pill-warn' : 'pill-risk'}`}>
                        {b.status}
                      </span>
                    </td>
                    <td>
                      {b.status === '待检' ? (
                        <div style={{ display: 'flex', gap: 4 }}>
                          <button type="button" className="btn btn-xs btn-primary" disabled={busy === `qa-${b.batch_no}`} onClick={() => void decideBatch(b.batch_no, 'release')} data-exec-release-batch={b.batch_no}>放行</button>
                          <button type="button" className="btn btn-xs btn-soft" disabled={busy === `qa-${b.batch_no}`} onClick={() => void decideBatch(b.batch_no, 'freeze')} data-exec-freeze-batch={b.batch_no}>冻结</button>
                          <button type="button" className="btn btn-xs btn-soft" disabled={busy === `qa-${b.batch_no}`} onClick={() => void decideBatch(b.batch_no, 'reject')} data-exec-reject-batch={b.batch_no}>拒收</button>
                        </div>
                      ) : b.status === '已冻结' ? (
                        <div style={{ display: 'flex', gap: 4 }}>
                          <button type="button" className="btn btn-xs btn-primary" disabled={busy === `qa-${b.batch_no}`} onClick={() => void decideBatch(b.batch_no, 'release')} data-exec-re-release-batch={b.batch_no}>重新放行</button>
                          <button type="button" className="btn btn-xs btn-soft" disabled={busy === `qa-${b.batch_no}`} onClick={() => void decideBatch(b.batch_no, 'reject')} data-exec-reject-batch={b.batch_no}>拒收</button>
                        </div>
                      ) : (
                        <span className="sub-text">{b.qa_release_at ? `质检完成 ${b.qa_release_at.slice(5, 16)}` : '—'}</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </section>
      )}

      {/* Tab ④ FEFO 出货 */}
      {activeTab === 'ship' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          {releasedBatches.length === 0 && (
            <div className="banner banner-info" data-exec-no-batch-hint="1">
              当前没有「已放行」成品批次，FEFO 出货按钮暂不可用：请先完成 <strong>产线报工 → 完工入库 → QA 放行</strong>。
            </div>
          )}
          <section className="card v3-exec-card">
            <div className="v3-exec-sec-head">
              <h3>④ 销售出货（FEFO 先到期先出 + 多单位自动换算 + 客户效期红线校验 + 实绩回写预测）</h3>
              <label className="v3-exec-inline-label">
                出货日期 <input type="date" className="text-input v3-date-input" value={shipDate} onChange={(e) => setShipDate(e.target.value)} data-exec-ship-date="1" />
              </label>
            </div>
            <div className="v3-exec-table-wrap">
              <table className="v3-exec-table" data-exec-orders="1">
                <thead><tr><th>订单号</th><th>客户</th><th>渠道</th><th>SKU / 品名</th><th>订单量（含换算）</th><th>已发</th><th>交期</th><th>状态</th><th>出货</th></tr></thead>
                <tbody>
                  {filteredOrders.length === 0 && <tr><td colSpan={9} className="sub-text">暂无符合条件的待发销售订单</td></tr>}
                  {filteredOrders.map((o) => {
                    const remOrder = o.remaining_order_qty ?? Math.max(0, Number(o.qty) - Number(o.shipped_qty || 0));
                    const baseU = o.base_unit || '箱';
                    const ordU = o.unit || baseU;
                    const remBase = o.remaining_base_qty ?? remOrder;
                    const hasBatch = releasedBatches.some((b) => b.sku_id === o.sku_id);
                    return (
                      <tr key={o.order_id} data-order-row={o.order_id}>
                        <td>{o.order_id}</td><td>{o.customer}</td><td>{o.channel}</td><td>{o.sku_id} {o.sku_name}</td>
                        <td className="tnum">
                          <div>{fmtNum(o.qty, 0)} {ordU}</div>
                          {o.conversion_hint && <div className="sub-text" style={{ fontSize: 11 }}>{o.conversion_hint}</div>}
                        </td>
                        <td className="tnum">{fmtNum(o.shipped_qty, 0)} {ordU}</td>
                        <td className="tnum">{o.due_date}</td><td><span className="pill pill-neutral">{o.status}</span></td>
                        <td>
                          <button
                            type="button"
                            className="btn btn-xs btn-primary"
                            disabled={busy === `ship-${o.order_id}` || !hasBatch}
                            title={
                              hasBatch
                                ? `按近效期先出扣减已放行批次（折算 ${fmtNum(remBase, 2)} ${baseU}）并核销订单`
                                : `SKU ${o.sku_id} 暂无已放行可用批次，请先完成完工入库与质检放行`
                            }
                            onClick={() => void shipOrder(o)}
                            data-exec-ship-order={o.order_id}
                          >
                            {busy === `ship-${o.order_id}`
                              ? '出货中…'
                              : hasBatch
                                ? `FEFO 出货 ${fmtNum(remOrder, 0)} ${ordU}${ordU !== baseU ? ` (≈${fmtNum(remBase, 1)}${baseU})` : ''}`
                                : `待质检放行 (${fmtNum(remOrder, 0)} ${ordU})`}
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </section>

          <section className="card v3-exec-card">
            <h3>出货流水与实绩回写（共 {filteredShipments.length} 条）</h3>
            <div className="v3-exec-table-wrap">
              <table className="v3-exec-table">
                <thead><tr><th>出货单</th><th>订单</th><th>批次</th><th>SKU</th><th>扣减数量(箱)</th><th>仓库</th><th>出货日</th><th>操作人</th></tr></thead>
                <tbody>
                  {filteredShipments.length === 0 && <tr><td colSpan={8} className="sub-text">暂无出货记录</td></tr>}
                  {filteredShipments.map((s) => (
                    <tr key={s.shipment_id}>
                      <td>{s.shipment_id}</td><td>{s.order_id || '—'}</td><td>{s.batch_no}</td><td>{s.sku_id} {s.sku_name}</td>
                      <td className="tnum">{fmtNum(s.qty, 2)}</td><td>{s.warehouse_code}</td><td className="tnum">{s.ship_date}</td><td>{s.actor || '—'}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>
        </div>
      )}
    </div>
  );
}
