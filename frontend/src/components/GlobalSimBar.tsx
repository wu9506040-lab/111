import { useEffect, useMemo, useState } from 'react';
import { apiDelete, apiGet, apiPost, fmtNum } from '../api/client';
import { useAppContext, type BasketItem, type BasketItemPatch, useUnitConfig } from '../store/AppContext';

import {
  FACTOR_LABEL,
  QUICK_EXAMPLES,
  SOURCE_TAG,
  buildMetrics,
  deltaTone,
  paramChips,
  parseNum,
  toDraft,
  type EditDraft,
  type SavedScenarioItem,
  type ScenarioCompareResp,
} from './sim/globalSimHelpers';
import { GlobalSimModals } from './sim/GlobalSimModals';

/**
 * v12 多因子推演沙箱工作台：
 * 左栏 = 事件篮子（多条天气/情报/手输消息，逐条可见原文与解析标签，可启停/编辑/删除/清空）
 * 右栏 = 正式基线 vs 组合情景对比 + 主要变化归因 + 试算隔离的转正落地/回滚
 */
export default function GlobalSimBar() {
  const { baseUom: _uom, rateUom: _rateUom } = useUnitConfig();
  const {
    factory,
    sandbox,
    addBasketItem,
    updateBasketItem,
    removeBasketItem,
    clearBasket,
    evaluateBasket,
    selectSandboxCandidate,
    commitSandbox,
    rollbackLastCommit,
    dismissCommitReceipt,
    discardSandbox,
    pushToast,
  } = useAppContext();

  const [collapsed, setCollapsed] = useState(false);
  const [inputText, setInputText] = useState('');
  const [inputMode, setInputMode] = useState<'cards' | 'text'>('cards');
  const [cardDemandCat, setCardDemandCat] = useState<string>('全品类');
  const [cardDemandPct, setCardDemandPct] = useState<number>(20);
  const [cardDemandWeeks, setCardDemandWeeks] = useState<number>(4);
  const [cardCapLine, setCardCapLine] = useState<string>('L1');
  const [cardCapType, setCardCapType] = useState<'down' | 'overtime'>('down');
  const [cardCapHours, setCardCapHours] = useState<number>(6);
  const [cardSupplyDays, setCardSupplyDays] = useState<number>(5);
  const [cardCostPct, setCardCostPct] = useState<number>(10);
  const [adding, setAdding] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draft, setDraft] = useState<EditDraft | null>(null);
  const [savingEdit, setSavingEdit] = useState(false);
  const [commitOpen, setCommitOpen] = useState(false);
  const [commitNote, setCommitNote] = useState('');
  const [rollbackBusy, setRollbackBusy] = useState(false);

  // P1-5: 三态方案留痕与双方案 PK
  const [pkOpen, setPkOpen] = useState(false);
  const [financeWbOpen, setFinanceWbOpen] = useState(false);
  const [savedScenarios, setSavedScenarios] = useState<SavedScenarioItem[]>([]);
  const [pkLoading, setPkLoading] = useState(false);
  const [saveName, setSaveName] = useState('');
  const [saveNote, setSaveNote] = useState('');
  const [savingScenario, setSavingScenario] = useState(false);
  const [pkA, setPkA] = useState('');
  const [pkB, setPkB] = useState('');
  const [pkResult, setPkResult] = useState<ScenarioCompareResp | null>(null);
  const [pkBusy, setPkBusy] = useState(false);
  const [splittingId, setSplittingId] = useState<string | null>(null);
  const [mttrLoadingId, setMttrLoadingId] = useState<string | null>(null);
  const [mttrMap, setMttrMap] = useState<Record<string, {
    line_code: string;
    start_date: string;
    tiers: Array<{
      tier: string;
      label: string;
      hours: number;
      moved_mo_count: number;
      freeze_broken_count: number;
      late_jobs_delta: number;
      otd_delta_pct: number;
      schedule_stability_pct?: number;
      nervousness_level?: string;
      recommended_action: string;
    }>;
    alternative_lines: Array<{ line_code: string; line_name: string; load_pct: number; spare_pct: number }>;
    mttr_profile?: {
      sample_count?: number;
      p50_hours?: number;
      p80_hours?: number;
      spare_in_stock?: boolean;
      out_of_stock_parts?: Array<{ part_name: string; lead_time_hours: number }>;
    };
  }>>({});

  async function handleFetchMttr(it: BasketItem) {
    const p = it.parsed?.params || {};
    const lc = String(p.line_code || 'L4');
    const sd = String(p.start_date || new Date().toISOString().slice(0, 10));
    setMttrLoadingId(it.id);
    try {
      const resp = await apiPost<(typeof mttrMap)[string]>('/sandbox/mttr-scenarios', {
        line_code: lc,
        start_date: sd,
        factory: sandbox.data?.factory || 'all',
        actor: '张厂长',
      });
      if (resp?.tiers) {
        setMttrMap((prev) => ({ ...prev, [it.id]: resp }));
      }
    } finally {
      setMttrLoadingId(null);
    }
  }

  const handleSplitCompound = async (it: BasketItem) => {
    const clauses = it.parsed?.compound_clauses || [];
    if (clauses.length < 2) return;
    setSplittingId(it.id);
    try {
      for (const c of clauses) {
        await addBasketItem({ raw_input: c, source_type: 'manual' });
      }
      await removeBasketItem(it.id);
      pushToast('ok', `已将复合口语拆分为 ${clauses.length} 条独立事件，可分别核对幅度后推演`);
    } catch (e) {
      pushToast('err', `拆分失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setSplittingId(null);
    }
  };

  const loadSavedScenarios = async () => {
    setPkLoading(true);
    try {
      const res = await apiGet<{ scenarios: SavedScenarioItem[]; count: number }>(
        `/sandbox/scenarios?factory=${encodeURIComponent(factory || 'all')}&limit=30`,
      );
      const list = res.scenarios || [];
      setSavedScenarios(list);
      if (list.length >= 2) {
        setPkA((prev) => prev || list[0].scenario_id);
        setPkB((prev) => prev || list[1].scenario_id);
      } else if (list.length === 1) {
        setPkA((prev) => prev || list[0].scenario_id);
      }
    } catch (e) {
      pushToast('warn', `加载留痕方案失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setPkLoading(false);
    }
  };

  const handleSaveScenario = async () => {
    const sid = sandbox.data?.session_id;
    if (!sid) return;
    const nm = saveName.trim() || `推演留痕 ${new Date().toLocaleTimeString('zh-CN', { hour12: false }).slice(0, 5)}`;
    setSavingScenario(true);
    try {
      const saved = await apiPost<SavedScenarioItem>(`/sandbox/${encodeURIComponent(sid)}/scenarios`, {
        name: nm,
        note: saveNote.trim(),
        actor: sandbox.data?.actor || '计划员',
      });
      pushToast('ok', `已留存方案「${saved.name}」（留痕方案，不影响正式计划）`);
      setSaveName('');
      setSaveNote('');
      await loadSavedScenarios();
    } catch (e) {
      pushToast('err', `留存方案失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setSavingScenario(false);
    }
  };

  const handleDeleteScenario = async (scenarioId: string) => {
    try {
      await apiDelete(`/sandbox/scenarios/${encodeURIComponent(scenarioId)}`);
      pushToast('ok', '已删除该留痕方案');
      if (pkA === scenarioId) setPkA('');
      if (pkB === scenarioId) setPkB('');
      setPkResult(null);
      await loadSavedScenarios();
    } catch (e) {
      pushToast('err', `删除失败：${e instanceof Error ? e.message : String(e)}`);
    }
  };

  const handleRunPk = async () => {
    if (!pkA || !pkB || pkA === pkB) {
      pushToast('warn', '请选择两个不同的方案进行 PK 对比');
      return;
    }
    setPkBusy(true);
    try {
      const res = await apiGet<ScenarioCompareResp>(
        `/sandbox/scenarios/compare?a=${encodeURIComponent(pkA)}&b=${encodeURIComponent(pkB)}`,
      );
      setPkResult(res);
    } catch (e) {
      pushToast('err', `双方案 PK 失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setPkBusy(false);
    }
  };

  const data = sandbox.data;
  const basket: BasketItem[] = data?.basket || [];
  const enabledItems = basket.filter((it) => it.enabled !== false);
  const dirty = Boolean(data?.basket_dirty);
  const evaluated = Boolean(data?.basket_evaluated);
  const candidates = data?.candidates || [];
  const hasLegacyCandidates = candidates.length > 0 && !evaluated;
  const hasResultView = (evaluated || hasLegacyCandidates) && Boolean(data?.comparison);
  const opsCount = data?.ops_count ?? 0;
  const canCommit = evaluated && !dirty && opsCount > 0 && !sandbox.running;

  const metrics = useMemo(() => buildMetrics(data?.comparison), [data?.comparison]);
  const attribution = data?.attribution || [];
  const mainDrivers = data?.main_drivers || [];
  const woDiff = data?.wo_diff;
  const alerts = data?.conflict_alerts || [];
  const evaluationSummary = data?.evaluation_summary || data?.event_meta?.evaluation_summary || '';

  useEffect(() => {
    if (sandbox.active) setCollapsed(false);
  }, [sandbox.sessionId, sandbox.active]);

  useEffect(() => {
    if (evaluated && !dirty) setCommitOpen(false);
  }, [evaluated, dirty]);

  const handleAdd = async () => {
    const raw = inputText.trim();
    if (!raw) {
      pushToast('warn', '请输入一条事件、消息或判断，例如：客户反馈主力产品订单预计上浮 30%');
      return;
    }
    if (basket.length >= 12) {
      pushToast('warn', '事件篮子最多容纳 12 条信号，请先删除不需要的条目');
      return;
    }
    setAdding(true);
    try {
      const res = await addBasketItem({ source_type: 'manual', raw_input: raw });
      if (res) setInputText('');
    } finally {
      setAdding(false);
    }
  };

  const handleAddStructured = async (rawSentence: string) => {
    if (basket.length >= 12) {
      pushToast('warn', '事件篮子最多容纳 12 条信号，请先删除不需要的条目');
      return;
    }
    setAdding(true);
    try {
      const res = await addBasketItem({ source_type: 'manual', raw_input: rawSentence });
      if (res) pushToast('ok', `已通过结构化参数卡加入：${rawSentence}`);
    } finally {
      setAdding(false);
    }
  };

  const handleQuickSaveFromResult = async () => {
    const sid = sandbox.sessionId;
    if (!sid || !evaluated || dirty) {
      pushToast('warn', '请先点击「开始综合推演」后再留存对比方案');
      return;
    }
    const now = new Date();
    const autoName = `方案 ${savedScenarios.length + 1} (${String(now.getHours()).padStart(2, '0')}:${String(now.getMinutes()).padStart(2, '0')})`;
    setSavingScenario(true);
    try {
      const saved = await apiPost<SavedScenarioItem>(`/sandbox/${encodeURIComponent(sid)}/scenarios`, {
        name: autoName,
        note: evaluationSummary || `综合推演 ${enabledItems.length} 条因子`,
        actor: '排程主管',
      });
      pushToast('ok', `已保存「${saved.name}」，可调整参数后再存一套进行多方案 PK`);
      await loadSavedScenarios();
    } catch (e) {
      pushToast('err', `留存方案失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setSavingScenario(false);
    }
  };

  const beginEdit = (it: BasketItem) => {
    setEditingId(it.id);
    setDraft(toDraft(it));
  };

  const handleSaveEdit = async (it: BasketItem) => {
    if (!draft) return;
    const paramsPatch: Record<string, unknown> = {};
    const ft = it.parsed?.factor_type || 'demand';
    if (draft.categories.trim()) {
      const cats = draft.categories
        .split(/[\/,，、\s]+/)
        .map((x) => x.trim())
        .filter(Boolean);
      if (cats.length > 0) paramsPatch.categories = cats;
    }
    if (draft.weeks_count !== '') {
      const n = parseNum(draft.weeks_count);
      if (n !== undefined) paramsPatch.weeks_count = Math.max(1, Math.round(n));
    }
    if (ft === 'cost') {
      const n = parseNum(draft.cost_shock_pct);
      if (n !== undefined) paramsPatch.cost_shock_pct = n;
    } else if (ft === 'capacity') {
      const n = parseNum(draft.hours);
      if (n !== undefined) paramsPatch.hours = n;
      if (draft.line_code.trim()) paramsPatch.line_code = draft.line_code.trim().toUpperCase();
    } else if (ft === 'supply') {
      const n = parseNum(draft.delay_days);
      if (n !== undefined) paramsPatch.delay_days = Math.round(n);
      if (draft.material_id.trim()) paramsPatch.material_id = draft.material_id.trim().toUpperCase();
    } else {
      const n = parseNum(draft.pct);
      if (n !== undefined) paramsPatch.pct = n;
    }
    const patch: BasketItemPatch = { params_patch: paramsPatch };
    if (it.source_type === 'manual' && draft.raw_input.trim() && draft.raw_input.trim() !== it.raw_input) {
      patch.raw_input = draft.raw_input.trim();
    }
    setSavingEdit(true);
    try {
      const res = await updateBasketItem(it.id, patch);
      if (res) {
        setEditingId(null);
        setDraft(null);
        pushToast('ok', `已更新 ${it.id}，请重新点击「开始综合推演」刷新结果`);
      }
    } finally {
      setSavingEdit(false);
    }
  };

  const handleEvaluate = async () => {
    setEditingId(null);
    await evaluateBasket();
  };

  const handleConfirmCommit = async () => {
    const ok = await commitSandbox(commitNote.trim());
    if (ok) {
      setCommitOpen(false);
      setCommitNote('');
      setCollapsed(false);
    }
  };

  const handleRollback = async () => {
    setRollbackBusy(true);
    try {
      await rollbackLastCommit();
    } finally {
      setRollbackBusy(false);
    }
  };

  // ---------- 转正回执视图 ----------
  if (!sandbox.active && sandbox.lastCommitReceipt) {
    const receipt = sandbox.lastCommitReceipt;
    return (
      <div
        className="sim-banner v3-sandbox-banner v12-receipt-bar"
        role="status"
        data-sandbox-commit-receipt="1"
        style={{ background: '#ecfdf5', borderColor: '#6ee7b7' }}
      >
        <div className="sim-banner-main">
          <span className="sim-banner-tag" style={{ background: '#059669', color: '#fff', padding: '3px 8px', borderRadius: 6 }}>
            已转正生效
          </span>
          <div className="sim-banner-scenario" style={{ color: '#065f46' }}>
            <strong>
              多因子组合推演已落地正式计划：{receipt.applied_ops_count} 项调整生效
              {receipt.change_request_id ? ` · 变更单 ${receipt.change_request_id}` : ''}
            </strong>
            <span style={{ color: '#047857' }}>
              转正时间 {receipt.committed_at}
              {receipt.note ? ` · 备注：${receipt.note}` : ''}
              {receipt.rollback_snapshot_id ? ` · 回滚快照 ${receipt.rollback_snapshot_id}` : ''}
            </span>
          </div>
          <div className="sim-banner-actions">
            <button
              type="button"
              className="btn"
              data-sandbox-rollback-btn="1"
              disabled={rollbackBusy}
              onClick={() => void handleRollback()}
            >
              {rollbackBusy ? '回滚中…' : '一键回滚正式计划'}
            </button>
            <button type="button" className="btn" onClick={dismissCommitReceipt}>
              关闭回执
            </button>
          </div>
        </div>
      </div>
    );
  }

  if (!sandbox.active) return null;

  return (
    <div
      className="sim-banner v3-sandbox-banner v12-sandbox"
      role="status"
      aria-live="polite"
      data-sandbox-active="1"
      style={{ padding: '8px 16px' }}
    >
      {/* 顶栏：状态与关键操作 */}
      <div className="sim-banner-main v12-sb-top">
        <span className="sim-banner-tag">
          <span className="sim-banner-dot" />
          多因子推演沙箱
        </span>
        <span className="v12-isolation-pill" title="所有组合推演均在隔离克隆库上执行，未点击「确认落地」前正式预测与排产零变化">
          试算隔离 · 不影响正式计划
        </span>
        <div className="sim-banner-scenario">
          <strong>
            {enabledItems.length}/{basket.length} 条事件启用
            {evaluated && !dirty ? ' · 已完成综合推演' : dirty ? ' · 有改动待重新推演' : ' · 等待综合推演'}
          </strong>
          <span>
            {data?.session_id} · {factory === 'all' ? '全部工厂' : factory} · {data?.actor || '计划员'}
            {evaluationSummary ? ` · ${evaluationSummary}` : ''}
          </span>
        </div>
        <div className="sim-banner-actions">
          <button
            type="button"
            className={`btn ${pkOpen ? 'btn-soft' : ''}`}
            data-sandbox-pk-btn="1"
            onClick={() => {
              const next = !pkOpen;
              setPkOpen(next);
              if (next) {
                setCollapsed(false);
                void loadSavedScenarios();
              }
            }}
            title="切换至方案留痕与双方案并排 PK 视图（不挤压主画布高度）"
          >
            {pkOpen ? '返回事件篮子' : `留痕与PK${savedScenarios.length > 0 ? ` (${savedScenarios.length})` : ''}`}
          </button>
          <button
            type="button"
            className="btn"
            onClick={() => setCollapsed((v) => !v)}
            title={collapsed ? '展开多因子推演工作台' : '收起工作台，保留顶栏状态'}
          >
            {collapsed ? '展开工作台' : '收起工作台'}
          </button>
          <button
            type="button"
            className="btn btn-primary v12-commit-btn"
            data-sandbox-commit-btn="1"
            disabled={!canCommit}
            title={
              !evaluated
                ? '请先点击「开始综合推演」生成结果'
                : dirty
                  ? '事件篮子已变化，请先重新点击「开始综合推演」'
                  : opsCount <= 0
                    ? '当前没有可落地的调整项'
                    : '确认后将把组合推演的调整应用到正式预测与排产计划'
            }
            onClick={() => setCommitOpen(true)}
          >
            确认落地正式计划
          </button>
          <button
            type="button"
            className="btn"
            data-sandbox-discard-btn="1"
            onClick={() => void discardSandbox()}
            title="放弃本次试算并从正式库重新加载，正式计划保持原样"
          >
            放弃并退出
          </button>
        </div>
      </div>

      {!collapsed && !pkOpen && (
        <div className="v12-sb-grid v132-sb-grid">
          {/* ============ 左栏：事件篮子 ============ */}
          <section className="v12-sb-panel v12-basket-panel" data-basket-panel="1">
            <div className="v12-panel-head">
              <div>
                <strong>事件篮子</strong>
                <span>
                  共 {basket.length} 条（{enabledItems.length} 条启用）· 可叠加天气、行业情报与个人判断
                </span>
              </div>
              <button
                type="button"
                className="v12-link-danger"
                data-basket-clear-btn="1"
                disabled={basket.length === 0 || sandbox.running}
                onClick={() => void clearBasket()}
              >
                清空篮子
              </button>
            </div>

            <div className="v1410-mode-tabs" data-sandbox-input-tabs="1">
              <button
                type="button"
                className={`v1410-mode-tab ${inputMode === 'cards' ? 'is-active' : ''}`}
                data-sandbox-tab="cards"
                onClick={() => setInputMode('cards')}
              >
                🎛 结构化参数卡（推荐）
              </button>
              <button
                type="button"
                className={`v1410-mode-tab ${inputMode === 'text' ? 'is-active' : ''}`}
                data-sandbox-tab="text"
                onClick={() => setInputMode('text')}
              >
                💬 自然语言输入
              </button>
            </div>

            {inputMode === 'cards' ? (
              <div className="v1410-param-grid" data-sandbox-param-cards="1">
                <div className="v1410-param-card">
                  <div className="v1410-card-title">
                    <strong>📈 需求增减</strong>
                    <span className="tnum">{cardDemandPct > 0 ? `+${cardDemandPct}%` : `${cardDemandPct}%`}</span>
                  </div>
                  <div className="v1410-card-row">
                    <select className="ctx-select" value={cardDemandCat} onChange={(e) => setCardDemandCat(e.target.value)} aria-label="需求品类">
                      {['全品类', '核心品类', '常规品类'].map((c) => <option key={c} value={c}>{c}</option>)}
                    </select>
                    <select className="ctx-select" value={cardDemandWeeks} onChange={(e) => setCardDemandWeeks(Number(e.target.value))} aria-label="持续周数">
                      {[2, 4, 8].map((w) => <option key={w} value={w}>未来{w}周</option>)}
                    </select>
                  </div>
                  <div className="v1410-card-row">
                    <input
                      type="range"
                      min={-30}
                      max={50}
                      step={5}
                      value={cardDemandPct}
                      onChange={(e) => setCardDemandPct(Number(e.target.value))}
                      style={{ flex: 1 }}
                      aria-label="需求波动幅度"
                    />
                    <button
                      type="button"
                      className="btn btn-xs btn-primary"
                      data-card-add="demand"
                      disabled={adding || sandbox.running || cardDemandPct === 0}
                      onClick={() =>
                        void handleAddStructured(
                          `${cardDemandCat}未来${cardDemandWeeks}周需求${cardDemandPct > 0 ? `上调 ${cardDemandPct}%` : `下调 ${Math.abs(cardDemandPct)}%`}`,
                        )
                      }
                    >
                      + 加入
                    </button>
                  </div>
                </div>

                <div className="v1410-param-card">
                  <div className="v1410-card-title">
                    <strong>⚙ 产线停机 / 加班</strong>
                    <span className="tnum">{cardCapType === 'down' ? `停机 ${cardCapHours}h` : `加班 +${cardCapHours}h`}</span>
                  </div>
                  <div className="v1410-card-row">
                    <select className="ctx-select" value={cardCapLine} onChange={(e) => setCardCapLine(e.target.value)} aria-label="产线选择">
                      {['L1', 'L2', 'L3', 'L4', 'L5', 'L6', 'L7', 'L8', 'L9', 'L10', 'L11', 'L12'].map((lc) => (
                        <option key={lc} value={lc}>{lc} 产线</option>
                      ))}
                    </select>
                    <select className="ctx-select" value={cardCapType} onChange={(e) => setCardCapType(e.target.value as 'down' | 'overtime')} aria-label="产能动作">
                      <option value="down">突发停机</option>
                      <option value="overtime">加开班次</option>
                    </select>
                  </div>
                  <div className="v1410-card-row">
                    {[4, 6, 8, 12].map((h) => (
                      <button
                        key={h}
                        type="button"
                        className={`v12-example-chip ${cardCapHours === h ? 'is-picked' : ''}`}
                        onClick={() => setCardCapHours(h)}
                      >
                        {h}h
                      </button>
                    ))}
                    <button
                      type="button"
                      className="btn btn-xs btn-primary"
                      data-card-add="capacity"
                      disabled={adding || sandbox.running}
                      onClick={() =>
                        void handleAddStructured(
                          cardCapType === 'down'
                            ? `${cardCapLine}产线突发设备故障停机${cardCapHours}小时`
                            : `${cardCapLine}产线加开班次增加产能${cardCapHours}小时`,
                        )
                      }
                    >
                      + 加入
                    </button>
                  </div>
                </div>

                <div className="v1410-param-card">
                  <div className="v1410-card-title">
                    <strong>🚚 原料延期</strong>
                    <span className="tnum">+{cardSupplyDays} 天</span>
                  </div>
                  <div className="v1410-card-row">
                    {[2, 5, 7, 10].map((d) => (
                      <button
                        key={d}
                        type="button"
                        className={`v12-example-chip ${cardSupplyDays === d ? 'is-picked' : ''}`}
                        onClick={() => setCardSupplyDays(d)}
                      >
                        +{d}天
                      </button>
                    ))}
                    <button
                      type="button"
                      className="btn btn-xs btn-primary"
                      data-card-add="supply"
                      disabled={adding || sandbox.running}
                      onClick={() => void handleAddStructured(`关键原料包材到货延期${cardSupplyDays}天`)}
                    >
                      + 加入
                    </button>
                  </div>
                </div>

                <div className="v1410-param-card">
                  <div className="v1410-card-title">
                    <strong>💰 采购成本波动</strong>
                    <span className="tnum">{cardCostPct > 0 ? `+${cardCostPct}%` : `${cardCostPct}%`}</span>
                  </div>
                  <div className="v1410-card-row">
                    {[-10, 5, 10, 20].map((pct) => (
                      <button
                        key={pct}
                        type="button"
                        className={`v12-example-chip ${cardCostPct === pct ? 'is-picked' : ''}`}
                        onClick={() => setCardCostPct(pct)}
                      >
                        {pct > 0 ? `+${pct}%` : `${pct}%`}
                      </button>
                    ))}
                    <button
                      type="button"
                      className="btn btn-xs btn-primary"
                      data-card-add="cost"
                      disabled={adding || sandbox.running}
                      onClick={() =>
                        void handleAddStructured(
                          `原料采购成本${cardCostPct > 0 ? `上涨 ${cardCostPct}%` : `下降 ${Math.abs(cardCostPct)}%`}`,
                        )
                      }
                    >
                      + 加入
                    </button>
                  </div>
                </div>
              </div>
            ) : (
              <>
                <div className="v12-basket-input">
                  <textarea
                    className="v12-basket-textarea"
                    data-basket-input="1"
                    value={inputText}
                    rows={2}
                    placeholder="输入一条消息、客户反馈或你的判断，例如：客户反馈主力产品订单预计上浮 30%（按 Enter 直接加入，Shift+Enter 换行）"
                    onChange={(e) => setInputText(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                        e.preventDefault();
                        void handleAdd();
                      }
                    }}
                  />
                  <button
                    type="button"
                    className="btn btn-primary v12-add-btn"
                    data-basket-add-btn="1"
                    disabled={adding || sandbox.running || !inputText.trim()}
                    onClick={() => void handleAdd()}
                  >
                    {adding ? '识别中…' : '加入事件篮子'}
                  </button>
                </div>
                <div className="v12-example-row">
                  <span>示例：</span>
                  {QUICK_EXAMPLES.map((ex) => (
                    <button
                      key={ex}
                      type="button"
                      className="v12-example-chip"
                      onClick={() => setInputText(ex)}
                      title="点击填入输入框，可再修改后加入"
                    >
                      {ex}
                    </button>
                  ))}
                </div>
              </>
            )}

            <div className="v12-basket-list" data-basket-list="1">
              {basket.length === 0 ? (
                <div className="v12-basket-empty">
                  <div className="v12-empty-title">事件篮子还是空的</div>
                  <div>
                    在上方输入一条消息并点击「加入事件篮子」，或打开顶栏的「天气」「行业雷达」抽屉，勾选信号一键带入。
                    每条信号会完整显示原文与系统解析结果，你可以逐条启停、编辑和删除。
                  </div>
                </div>
              ) : (
                basket.map((it) => {
                  const src = SOURCE_TAG[it.source_type] || { label: it.parsed?.factor_label || it.source_type, cls: 'is-manual' };
                  const ft = it.parsed?.factor_type || 'demand';
                  const chips = paramChips(it);
                  const isEditing = editingId === it.id && draft;
                  const warnings = it.parsed?.warnings || [];
                  const disabled = sandbox.running;
                  return (
                    <div
                      key={it.id}
                      className={`v12-basket-item ${it.enabled ? '' : 'is-disabled'} ${isEditing ? 'is-editing' : ''}`}
                      data-basket-item={it.id}
                      data-basket-enabled={it.enabled ? '1' : '0'}
                    >
                      <div className="v12-item-top">
                        <label className="v12-item-toggle" title={it.enabled ? '点击停用该条因子' : '点击启用该条因子'}>
                          <input
                            type="checkbox"
                            checked={it.enabled !== false}
                            disabled={disabled}
                            onChange={() => void updateBasketItem(it.id, { enabled: !it.enabled })}
                            data-basket-toggle={it.id}
                          />
                          <span className="v12-item-id">{it.id}</span>
                        </label>
                        <span className={`v12-source-tag ${src.cls}`}>{it.source_label || src.label}</span>
                        <span className="v12-factor-label">{it.parsed?.factor_label || FACTOR_LABEL[ft] || ft}</span>
                        {it.parsed?.confidence !== undefined && (
                          <span className="v12-conf" title="系统对解析结果的置信度">
                            置信度 {Math.round(Number(it.parsed.confidence) * 100)}%
                          </span>
                        )}
                        {it.parsed?.needs_manual_confirm && (
                          <span className="pill pill-warn" data-basket-confirm-badge={it.id} style={{ fontSize: 11, padding: '1px 6px' }}>
                            建议人工复核
                          </span>
                        )}
                        <div className="v12-item-actions">
                          {!isEditing && (
                            <button
                              type="button"
                              className="v12-mini-btn"
                              data-basket-edit-btn={it.id}
                              disabled={disabled}
                              onClick={() => beginEdit(it)}
                            >
                              编辑微调
                            </button>
                          )}
                          <button
                            type="button"
                            className="v12-mini-btn is-danger"
                            data-basket-delete-btn={it.id}
                            disabled={disabled}
                            onClick={() => void removeBasketItem(it.id)}
                          >
                            删除
                          </button>
                        </div>
                      </div>

                      <div className="v12-item-raw" data-basket-raw={it.id}>
                        <span className="v12-raw-label">原始输入</span>
                        {it.raw_input}
                      </div>

                      <div className="v12-item-parsed">
                        {it.parsed?.summary && <span className="v12-parsed-summary">{it.parsed.summary}</span>}
                        {chips.map((c) => (
                          <span key={c} className="v12-param-chip">{c}</span>
                        ))}
                      </div>

                      {it.parsed?.interpretation_basis && (
                        <div className="v12-item-basis">解析依据：{it.parsed.interpretation_basis}</div>
                      )}
                      {ft === 'capacity' && (Boolean(it.parsed?.params?.unknown_duration) || Boolean(it.parsed?.params?.line_code)) && (
                        <div data-mttr-bar={it.id} style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 6 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                            <span style={{ fontSize: 11, color: '#64748b', fontWeight: 600 }}>
                              {it.parsed?.params?.unknown_duration ? '⚡ 修复时长待定 · 一键切档：' : '⏱ 停机时长快切：'}
                            </span>
                            {[
                              { label: '短修 4h', h: 4 },
                              { label: '停班 8h', h: 8 },
                              { label: '停线 24h', h: 24 },
                            ].map((opt) => {
                              const activeH = Number(it.parsed?.params?.hours || 0) === opt.h;
                              return (
                                <button
                                  key={opt.h}
                                  type="button"
                                  className={`btn btn-xs ${activeH ? 'btn-primary' : 'btn-ghost'}`}
                                  data-mttr-pill={`${it.id}-${opt.h}`}
                                  disabled={disabled}
                                  onClick={() => void updateBasketItem(it.id, { params_patch: { hours: opt.h } })}
                                >
                                  {opt.label}
                                </button>
                              );
                            })}
                            <button
                              type="button"
                              className="btn btn-xs btn-ghost"
                              data-mttr-compare-btn={it.id}
                              disabled={mttrLoadingId === it.id || disabled}
                              onClick={() => void handleFetchMttr(it)}
                            >
                              {mttrLoadingId === it.id ? '推演三档中…' : '📊 数据驱动 MTTR 三档冲击'}
                            </button>
                          </div>
                          {mttrMap[it.id] && (
                            <div data-mttr-table={it.id} style={{ background: '#fffbeb', border: '1px solid #fde68a', borderRadius: 8, padding: '8px 10px', fontSize: 11 }}>
                              <div style={{ fontWeight: 700, color: '#92400e', marginBottom: 4, display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 6 }}>
                                <span>{mttrMap[it.id].line_code}（{mttrMap[it.id].start_date}）数据驱动 MTTR 三档重排冲击对比</span>
                                {mttrMap[it.id].mttr_profile && (
                                  <span style={{ fontWeight: 500, color: '#78350f' }}>
                                    历史样本 {mttrMap[it.id].mttr_profile?.sample_count || 0} 次 · P50 {mttrMap[it.id].mttr_profile?.p50_hours}h / P80 {mttrMap[it.id].mttr_profile?.p80_hours}h · {mttrMap[it.id].mttr_profile?.spare_in_stock ? '备件现货' : '含缺件调拨'}
                                  </span>
                                )}
                              </div>
                              <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11 }}>
                                <thead>
                                  <tr style={{ color: '#78350f', borderBottom: '1px solid #fde68a', textAlign: 'left' }}>
                                    <th style={{ padding: '2px 4px' }}>情景档位</th>
                                    <th style={{ padding: '2px 4px' }}>穿透冻结单</th>
                                    <th style={{ padding: '2px 4px' }}>波及挪单</th>
                                    <th style={{ padding: '2px 4px' }}>OTD 变化</th>
                                    <th style={{ padding: '2px 4px' }}>计划稳定性</th>
                                    <th style={{ padding: '2px 4px' }}>建议处置</th>
                                  </tr>
                                </thead>
                                <tbody>
                                  {mttrMap[it.id].tiers.map((t) => (
                                    <tr key={t.tier} style={{ borderBottom: '1px solid #fef3c7' }}>
                                      <td style={{ padding: '3px 4px', fontWeight: 600 }}>{t.label}</td>
                                      <td style={{ padding: '3px 4px', color: t.freeze_broken_count > 0 ? '#b45309' : '#475569' }}>{t.freeze_broken_count} 单</td>
                                      <td style={{ padding: '3px 4px', fontWeight: 600 }}>{t.moved_mo_count} 单</td>
                                      <td style={{ padding: '3px 4px', color: t.otd_delta_pct < 0 ? '#dc2626' : '#059669' }}>{t.otd_delta_pct > 0 ? `+${t.otd_delta_pct}` : t.otd_delta_pct} pt</td>
                                      <td style={{ padding: '3px 4px', fontWeight: 600, color: (t.schedule_stability_pct ?? 100) < 85 ? '#dc2626' : '#059669' }}>{t.schedule_stability_pct ?? 100}% ({t.nervousness_level || '稳定'})</td>
                                      <td style={{ padding: '3px 4px', color: '#334155' }}>{t.recommended_action}</td>
                                    </tr>
                                  ))}
                                </tbody>
                              </table>
                            </div>
                          )}
                        </div>
                      )}
                      {(it.parsed?.compound_clauses?.length ?? 0) > 1 && (
                        <div className="v12-item-warn" data-basket-compound={it.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                          <span>
                            检测到 {it.parsed.compound_clauses!.length} 个复合子句（{it.parsed.compound_clauses!.join(' / ')}），建议拆分为多条独立事件精准推演
                          </span>
                          <button
                            type="button"
                            className="btn btn-xs btn-primary"
                            data-basket-split-btn={it.id}
                            disabled={splittingId === it.id || sandbox.running}
                            onClick={() => void handleSplitCompound(it)}
                          >
                            {splittingId === it.id ? '拆分中…' : `⚡ 一键拆分为 ${it.parsed.compound_clauses!.length} 条独立事件`}
                          </button>
                        </div>
                      )}
                      {warnings.length > 0 && (
                        <div className="v12-item-warn">提示：{warnings.join('；')}</div>
                      )}

                      {isEditing && draft && (
                        <div className="v12-edit-box" data-basket-edit-box={it.id}>
                          {it.source_type === 'manual' && (
                            <label className="v12-edit-field v12-edit-wide">
                              <span>原文（修改后会重新识别）</span>
                              <input
                                className="text-input"
                                data-basket-edit-raw="1"
                                value={draft.raw_input}
                                onChange={(e) => setDraft({ ...draft, raw_input: e.target.value })}
                              />
                            </label>
                          )}
                          <div className="v12-edit-grid">
                            {ft === 'cost' ? (
                              <label className="v12-edit-field">
                                <span>成本冲击（%）</span>
                                <input
                                  className="text-input"
                                  type="number"
                                  data-basket-edit-pct="1"
                                  value={draft.cost_shock_pct}
                                  onChange={(e) => setDraft({ ...draft, cost_shock_pct: e.target.value })}
                                />
                              </label>
                            ) : ft === 'capacity' ? (
                              <>
                                <label className="v12-edit-field">
                                  <span>停机产线</span>
                                  <input
                                    className="text-input"
                                    data-basket-edit-line="1"
                                    value={draft.line_code}
                                    onChange={(e) => setDraft({ ...draft, line_code: e.target.value })}
                                  />
                                </label>
                                <label className="v12-edit-field">
                                  <span>停机小时</span>
                                  <input
                                    className="text-input"
                                    type="number"
                                    data-basket-edit-pct="1"
                                    value={draft.hours}
                                    onChange={(e) => setDraft({ ...draft, hours: e.target.value })}
                                  />
                                </label>
                              </>
                            ) : ft === 'supply' ? (
                              <>
                                <label className="v12-edit-field">
                                  <span>物料编码</span>
                                  <input
                                    className="text-input"
                                    data-basket-edit-material="1"
                                    value={draft.material_id}
                                    onChange={(e) => setDraft({ ...draft, material_id: e.target.value })}
                                  />
                                </label>
                                <label className="v12-edit-field">
                                  <span>延迟天数</span>
                                  <input
                                    className="text-input"
                                    type="number"
                                    data-basket-edit-pct="1"
                                    value={draft.delay_days}
                                    onChange={(e) => setDraft({ ...draft, delay_days: e.target.value })}
                                  />
                                </label>
                              </>
                            ) : (
                              <label className="v12-edit-field">
                                <span>需求/影响幅度（%，可为负）</span>
                                <input
                                  className="text-input"
                                  type="number"
                                  data-basket-edit-pct="1"
                                  value={draft.pct}
                                  onChange={(e) => setDraft({ ...draft, pct: e.target.value })}
                                />
                              </label>
                            )}
                            <label className="v12-edit-field">
                              <span>影响品类（用 / 分隔，留空=全品类）</span>
                              <input
                                className="text-input"
                                data-basket-edit-categories="1"
                                value={draft.categories}
                                onChange={(e) => setDraft({ ...draft, categories: e.target.value })}
                                placeholder="输入适用产品品类"
                              />
                            </label>
                            <label className="v12-edit-field">
                              <span>持续周数</span>
                              <input
                                className="text-input"
                                type="number"
                                data-basket-edit-weeks="1"
                                value={draft.weeks_count}
                                onChange={(e) => setDraft({ ...draft, weeks_count: e.target.value })}
                              />
                            </label>
                          </div>
                          <div className="v12-edit-actions">
                            <button
                              type="button"
                              className="btn btn-primary"
                              data-basket-edit-save={it.id}
                              disabled={savingEdit}
                              onClick={() => void handleSaveEdit(it)}
                            >
                              {savingEdit ? '保存中…' : '保存修改'}
                            </button>
                            <button
                              type="button"
                              className="btn"
                              disabled={savingEdit}
                              onClick={() => {
                                setEditingId(null);
                                setDraft(null);
                              }}
                            >
                              取消
                            </button>
                            <span className="v12-edit-hint">仅调整该条因子的幅度/范围/周数，不会影响正式计划</span>
                          </div>
                        </div>
                      )}
                    </div>
                  );
                })
              )}
            </div>

            <div className="v12-basket-footer">
              <button
                type="button"
                className="btn btn-primary v12-evaluate-btn"
                data-basket-evaluate-btn="1"
                disabled={sandbox.running || enabledItems.length === 0 || basket.length === 0}
                title={
                  basket.length === 0
                    ? '请先添加至少一条事件或信号'
                    : enabledItems.length === 0
                      ? '请至少启用一条事件'
                      : '在隔离环境里把启用的事件组合叠加，计算对需求、产能、齐套、OTD、利润的影响'
                }
                onClick={() => void handleEvaluate()}
              >
                {sandbox.running ? '正在综合推演…' : `开始综合推演（${enabledItems.length} 条启用）`}
              </button>
              <span className="v12-footer-hint">
                试算在隔离环境执行；未点击右上方「确认落地正式计划」前，正式预测与排产保持不变。
              </span>
            </div>
          </section>

          {/* ============ 右栏：基线 vs 组合推演 ============ */}
          <section className="v12-sb-panel v12-result-panel" data-sandbox-result-panel="1">
            <div className="v12-panel-head">
              <div>
                <strong style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                  正式基线 vs 组合推演结果
                  <span className="pill pill-ok" data-sandbox-single-source="1" style={{ fontSize: 11, padding: '1px 6px', fontWeight: 500 }}>
                    同源快照
                  </span>
                </strong>
                <span>
                  {evaluated && !dirty
                    ? `已推演 ${enabledItems.length} 条启用因子${data?.event_meta?.evaluated_at ? ` · ${String(data.event_meta.evaluated_at).replace('T', ' ').slice(0, 16)}` : ''}`
                    : dirty && hasResultView
                      ? '事件篮子已改动，下方为上次结果（已过期）'
                      : dirty
                        ? '已加入事件，点击左下角「开始综合推演」查看基线对比'
                      : hasLegacyCandidates
                        ? '旧版单事件参考预案（可切换候选或改用多因子综合推演）'
                        : '尚未综合推演'}
                </span>
              </div>
              {evaluated && !dirty && (
                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <button
                    type="button"
                    className="btn btn-xs btn-soft"
                    data-quick-save-scenario="1"
                    disabled={savingScenario}
                    onClick={() => void handleQuickSaveFromResult()}
                    title="一键把本次推演结果存为对比方案，随后可改参数再存第二套做横向 PK"
                  >
                    {savingScenario ? '保存中…' : '💾 存为对比方案'}
                  </button>
                  <button
                    type="button"
                    className="btn btn-xs"
                    onClick={() => {
                      setPkOpen(true);
                      void loadSavedScenarios();
                    }}
                  >
                    多方案 PK ({savedScenarios.length})
                  </button>
                </div>
              )}
            </div>

            {dirty && hasResultView && basket.length > 0 && (
              <div className="v12-dirty-banner" data-basket-dirty="1">
                事件篮子已变化，当前对比结果已过期。请点击左下角「开始综合推演」刷新结果后再落地。
              </div>
            )}

            {hasLegacyCandidates && (
              <div className="v12-legacy-box">
                <div className="v12-sub-title">旧版单事件参考预案（3 套）</div>
                <div className="v12-legacy-btns">
                  {candidates.map((c) => (
                    <button
                      key={c.candidate_id}
                      type="button"
                      className={`v12-legacy-btn ${data?.active_candidate_id === c.candidate_id ? 'is-on' : ''}`}
                      disabled={sandbox.running}
                      onClick={() => void selectSandboxCandidate(c.candidate_id)}
                    >
                      <b>{c.title}</b>
                      {c.recommended && <em>推荐</em>}
                      <span>{c.subtitle || c.strategy_tag}</span>
                    </button>
                  ))}
                </div>
                <div className="v12-legacy-hint">
                  你可以在左侧编辑该事件或追加更多信号，然后点击「开始综合推演」改为多因子叠加测算。
                </div>
              </div>
            )}

            {!hasResultView && (
              <div className="v12-result-empty" data-sandbox-result-empty="1">
                <div className="v12-empty-title">还没有组合推演结果</div>
                <div>
                  左侧事件篮子已准备就绪。点击「开始综合推演」后，这里会并排展示：
                  <b>正式基线</b>与<b>组合情景</b>在需求、产能负荷、齐套率、准时交付率、预计销售金额与缺口上的差异，以及逐条因子的变化归因。
                </div>
              </div>
            )}

            {hasResultView && (
              <div className="v12-result-content" data-sandbox-comparison="1">
                {evaluationSummary && evaluated && (
                  <div className="v12-eval-summary">{evaluationSummary}</div>
                )}

                {/* v13.2 一线排产扰动真账条（停机工时/停机直接损失/挪单数/计划稳定性） */}
                {(() => {
                  const dObj = (data?.comparison?.delta || {}) as Record<string, number>;
                  const bdH = Number(dObj.breakdown_hours_delta || 0);
                  const dtLoss = Number(dObj.downtime_loss_yuan_delta || 0);
                  const movedCnt = Number(dObj.moved_orders_count || woDiff?.modified?.length || 0);
                  const stabPct = Number(dObj.schedule_stability_pct ?? 100);
                  const avgShiftH = Number(dObj.avg_shift_hours ?? 0);
                  const sWbRef = ((data?.comparison?.sandbox as unknown as { financial_whitebox?: Record<string, unknown> })?.financial_whitebox || null);
                  const bdRate = Number(sWbRef?.breakdown_rate_per_hour ?? 900);
                  if (bdH <= 0 && movedCnt <= 0) return null;
                  return (
                    <div
                      data-v132-frontline-impact="1"
                      style={{
                        display: 'grid',
                        gridTemplateColumns: 'repeat(auto-fit, minmax(130px, 1fr))',
                        gap: 8,
                        marginBottom: 10,
                        padding: '8px 10px',
                        background: '#fff7ed',
                        border: '1px solid #fed7aa',
                        borderRadius: 8,
                        fontSize: 12,
                      }}
                    >
                      {bdH > 0 && (
                        <div>
                          <div style={{ color: '#9a3412', fontSize: 11 }}>突发停机产能损失</div>
                          <strong style={{ color: '#c2410c', fontSize: 14 }}>-{fmtNum(bdH, 1)} h</strong>
                        </div>
                      )}
                      {dtLoss > 0 && (
                        <div title={`按策略中心标准停机费率 ¥${fmtNum(bdRate, 0)}/小时核算：${fmtNum(bdH, 1)}h × ¥${fmtNum(bdRate, 0)}/h = ¥${fmtNum(dtLoss, 0)}（同步计入停机直接成本对账）`}>
                          <div style={{ color: '#9a3412', fontSize: 11 }}>停机直接损失（空转+折旧）</div>
                          <strong style={{ color: '#dc2626', fontSize: 14 }}>+¥{fmtNum(dtLoss, 0)}</strong>
                        </div>
                      )}
                      <div>
                        <div style={{ color: '#9a3412', fontSize: 11 }}>波及挪单工单</div>
                        <strong style={{ color: '#0f172a', fontSize: 14 }}>{movedCnt} 笔</strong>
                      </div>
                      <div>
                        <div style={{ color: '#9a3412', fontSize: 11 }}>计划稳定性 / 均偏</div>
                        <strong style={{ color: stabPct < 85 ? '#dc2626' : '#0f766e', fontSize: 14 }}>
                          {fmtNum(stabPct, 1)}% · {fmtNum(avgShiftH, 1)}h
                        </strong>
                      </div>
                    </div>
                  );
                })()}

                {/* KPI 对比表 */}
                <div className="v12-kpi-table-wrap">
                  <table className="v12-kpi-table">
                    <thead>
                      <tr>
                        <th>核心指标</th>
                        <th>正式基线</th>
                        <th>组合推演</th>
                        <th>变化（推演 - 基线）</th>
                      </tr>
                    </thead>
                    <tbody>
                      {metrics.map((m) => (
                        <tr key={m.key} data-v12-kpi={m.key}>
                          <td className="v12-kpi-name">
                            {m.label}
                            <span className="v12-kpi-unit">{m.unit}</span>
                            {(m.key === 'sales_revenue' || m.key === 'profit' || m.key === 'downtime_loss') && (
                              <button
                                type="button"
                                data-testid="v133-finance-wb-btn"
                                onClick={() => setFinanceWbOpen(true)}
                                style={{
                                  marginLeft: 6,
                                  fontSize: 11,
                                  padding: '1px 6px',
                                  borderRadius: 999,
                                  border: '1px solid #93c5fd',
                                  background: '#eff6ff',
                                  color: '#1d4ed8',
                                  cursor: 'pointer',
                                  fontWeight: 600,
                                }}
                                title="点击展开 14 天预计销售金额与排程成本白盒对账明细"
                              >
                                🔍 对账明细
                              </button>
                            )}
                          </td>
                          <td className="tnum">{fmtNum(m.formalVal, m.unit === '箱' || m.unit === '单' ? 0 : 1)}</td>
                          <td className="tnum v12-kpi-scenario">
                            {fmtNum(m.sandboxVal, m.unit === '箱' || m.unit === '单' ? 0 : 1)}
                          </td>
                          <td className={`tnum v12-kpi-delta ${deltaTone(m)}`}>{m.deltaText}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>

                {/* 主要变化归因 */}
                {(mainDrivers.length > 0 || attribution.length > 0) && (
                  <div className="v12-attribution-block">
                    <div className="v12-sub-title">主要变化归因</div>
                    {mainDrivers.length > 0 && (
                      <ol className="v12-driver-list" data-v12-drivers="1">
                        {mainDrivers.map((d, idx) => (
                          <li key={idx}>{d}</li>
                        ))}
                      </ol>
                    )}
                    {attribution.length > 0 && (
                      <div className="v12-attribution-list" data-v12-attribution="1">
                        {attribution.map((at) => (
                          <div key={at.item_id} className="v12-attribution-item">
                            <div className="v12-attribution-head">
                              <span className="v12-item-id">{at.item_id}</span>
                              <span className={`v12-source-tag ${SOURCE_TAG[at.source_type]?.cls || 'is-manual'}`}>
                                {at.source_label || SOURCE_TAG[at.source_type]?.label || at.source_type}
                              </span>
                              <b>{at.factor_label}</b>
                            </div>
                            {at.raw_input && <div className="v12-attribution-raw">{at.raw_input}</div>}
                            <div className="v12-attribution-effect">{at.effect_summary}</div>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* 工单 diff 与冲突告警 */}
                {woDiff && (
                  <div className="v12-diff-block">
                    <div className="v12-sub-title">排产工单变化摘要</div>
                    <div className="v12-diff-pills">
                      <span className="is-added">新增工单 <b>{woDiff.added?.length ?? 0}</b></span>
                      <span className="is-modified">调整工单 <b>{woDiff.modified?.length ?? 0}</b></span>
                      <span className="is-removed">减少工单 <b>{woDiff.removed?.length ?? 0}</b></span>
                      <span>当前沙箱调整项 <b>{opsCount}</b> 项</span>
                    </div>
                    {woDiff.modified && woDiff.modified.length > 0 && (
                      <div className="v12-diff-samples">
                        {woDiff.modified.slice(0, 4).map((w) => (
                          <span key={w.mo_id}>
                            {w.mo_id} · {w.sku_name} · {w.change_summary || `${w.line_code || ''}`}
                          </span>
                        ))}
                        {woDiff.modified.length > 4 && <span>等 {woDiff.modified.length} 条调整</span>}
                      </div>
                    )}
                  </div>
                )}

                {alerts.length > 0 && (
                  <div className="v12-alert-block" data-v12-alerts="1">
                    <div className="v12-sub-title">风险与冲突提醒（{alerts.length} 条）</div>
                    {alerts.slice(0, 5).map((a, idx) => (
                      <div key={idx} className={`v12-alert-item is-${a.level || 'warn'}`}>
                        {a.message}
                      </div>
                    ))}
                  </div>
                )}

                <div className="v12-result-footnote">
                  {evaluated && !dirty
                    ? `推演已基于 ${enabledItems.length} 条启用因子完成。确认无误后，点击右上方「确认落地正式计划」才会更新正式预测与排产，并生成可回滚快照。`
                    : '当前展示旧版参考预案对比；切换到多因子综合推演后，将以事件篮子内启用因子为准。'}
                </div>
              </div>
            )}
          </section>
        </div>
      )}

      {/* P1-5: 三态方案留痕与双方案 PK 面板（与事件篮子同层切换，不上下堆叠挤爆视口） */}
      {!collapsed && pkOpen && (
        <div
          className="v12-sb-panel"
          data-sandbox-pk-panel="1"
          style={{
            marginTop: 8,
            padding: '10px 14px',
            background: '#ffffff',
            border: '1px solid #cbd5e1',
            borderRadius: 8,
            maxHeight: '36vh',
            overflowY: 'auto',
          }}
        >
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
              <strong style={{ fontSize: 13 }}>方案留痕与双方案 PK</strong>
              <span className="pill pill-neutral" style={{ fontSize: 11 }}>草稿试算</span>
              <span className="pill pill-info" style={{ fontSize: 11 }}>留痕方案</span>
              <span className="pill pill-ok" style={{ fontSize: 11 }}>正式发布</span>
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <input
                type="text"
                className="text-input"
                data-pk-save-name="1"
                value={saveName}
                onChange={(e) => setSaveName(e.target.value)}
                placeholder="输入留痕方案名（如：加开夜班保交付）"
                style={{ width: 265, height: 28, fontSize: 12 }}
              />
              <input
                type="text"
                className="text-input"
                value={saveNote}
                onChange={(e) => setSaveNote(e.target.value)}
                placeholder="备注（可选）"
                style={{ width: 150, height: 28, fontSize: 12 }}
              />
              <button
                type="button"
                className="btn btn-sm btn-primary"
                data-pk-save-btn="1"
                disabled={savingScenario || !evaluated || dirty}
                title={!evaluated || dirty ? '请先点击「开始综合推演」后再留存方案' : '把当前推演结果存为留痕方案，供后续双方案 PK'}
                onClick={() => void handleSaveScenario()}
              >
                {savingScenario ? '留存中…' : '留存当前方案'}
              </button>
              <button type="button" className="btn btn-sm" onClick={() => setPkOpen(false)}>
                收起
              </button>
            </div>
          </div>

          {pkLoading ? (
            <div className="sub-text">正在加载留痕方案…</div>
          ) : savedScenarios.length === 0 ? (
            <div className="sub-text">暂无留痕或已发布方案。完成一次综合推演后点击「留存当前方案」，即可保存两套方案进行并排 PK。</div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                <span style={{ fontSize: 12, color: '#475569' }}>双方案 PK：</span>
                <select className="ctx-select" data-pk-select-a="1" value={pkA} onChange={(e) => setPkA(e.target.value)} style={{ height: 28, fontSize: 12 }}>
                  <option value="">选择方案 A</option>
                  {savedScenarios.map((sc) => (
                    <option key={sc.scenario_id} value={sc.scenario_id}>
                      [{sc.tier === 'published' ? '正式发布' : '留痕'}] {sc.name}
                    </option>
                  ))}
                </select>
                <span style={{ fontSize: 12, fontWeight: 700, color: '#64748b' }}>VS</span>
                <select className="ctx-select" data-pk-select-b="1" value={pkB} onChange={(e) => setPkB(e.target.value)} style={{ height: 28, fontSize: 12 }}>
                  <option value="">选择方案 B</option>
                  {savedScenarios.map((sc) => (
                    <option key={sc.scenario_id} value={sc.scenario_id}>
                      [{sc.tier === 'published' ? '正式发布' : '留痕'}] {sc.name}
                    </option>
                  ))}
                </select>
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  data-pk-compare-btn="1"
                  disabled={pkBusy || !pkA || !pkB || pkA === pkB}
                  onClick={() => void handleRunPk()}
                >
                  {pkBusy ? '比对中…' : '开始双方案 PK'}
                </button>
              </div>

              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                {savedScenarios.map((sc) => (
                  <div
                    key={sc.scenario_id}
                    data-pk-scenario-item={sc.scenario_id}
                    style={{
                      display: 'inline-flex',
                      alignItems: 'center',
                      gap: 6,
                      padding: '3px 8px',
                      borderRadius: 6,
                      border: '1px solid #e2e8f0',
                      background: '#f8fafc',
                      fontSize: 12,
                    }}
                  >
                    <span className={`pill ${sc.tier === 'published' ? 'pill-ok' : 'pill-info'}`} style={{ fontSize: 10, padding: '0 5px' }}>
                      {sc.tier === 'published' ? '正式发布' : '留痕'}
                    </span>
                    <strong>{sc.name}</strong>
                    {sc.kpis?.sales_revenue_wan !== undefined ? (
                      <span className="tnum" style={{ color: '#64748b' }}>
                        预计销售金额 {fmtNum(sc.kpis.sales_revenue_wan, 1)}万 · 准时交付率 {fmtNum(sc.kpis.otd_pct ?? 0, 1)}%
                      </span>
                    ) : sc.kpis?.net_profit_wan !== undefined ? (
                      <span className="tnum" style={{ color: '#64748b' }}>
                        排程净贡献 {fmtNum(sc.kpis.net_profit_wan, 1)}万 · 准时交付率 {fmtNum(sc.kpis.otd_pct ?? 0, 1)}%
                      </span>
                    ) : null}
                    {sc.tier !== 'published' && (
                      <button
                        type="button"
                        className="v12-mini-btn is-danger"
                        onClick={() => void handleDeleteScenario(sc.scenario_id)}
                        title="删除该留痕方案"
                      >
                        ×
                      </button>
                    )}
                  </div>
                ))}
              </div>

              {savedScenarios.length >= 2 && (() => {
                const revVals = savedScenarios.map((sc) => Number(sc.kpis?.sales_revenue_wan ?? sc.kpis?.net_profit_wan ?? 0));
                const otdVals = savedScenarios.map((sc) => Number(sc.kpis?.otd_pct ?? 0));
                const gapVals = savedScenarios.map((sc) => Number(sc.kpis?.gap_cases ?? 0));
                const bestRev = Math.max(...revVals);
                const bestOtd = Math.max(...otdVals);
                const bestGap = Math.min(...gapVals);
                return (
                  <div className="v1410-multi-pk-wrap" data-multi-pk-matrix="1">
                    <div style={{ fontSize: 12, fontWeight: 700, color: '#0f172a', marginBottom: 4 }}>
                      多方案全景横向对比（共 {savedScenarios.length} 套 · 绿底为该行最优）
                    </div>
                    <table className="v12-kpi-table">
                      <thead>
                        <tr>
                          <th>对比指标</th>
                          {savedScenarios.slice(0, 5).map((sc) => (
                            <th key={`mh-${sc.scenario_id}`}>{sc.name}</th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        <tr>
                          <td className="v12-kpi-name">预计销售金额 <span className="v12-kpi-unit">万元</span></td>
                          {savedScenarios.slice(0, 5).map((sc, idx) => (
                            <td key={`mr-${sc.scenario_id}`} className={`tnum ${revVals[idx] === bestRev && bestRev > 0 ? 'v1410-best-cell' : ''}`}>
                              ¥{fmtNum(revVals[idx], 1)}万
                            </td>
                          ))}
                        </tr>
                        <tr>
                          <td className="v12-kpi-name">准时交付率 <span className="v12-kpi-unit">%</span></td>
                          {savedScenarios.slice(0, 5).map((sc, idx) => (
                            <td key={`mo-${sc.scenario_id}`} className={`tnum ${otdVals[idx] === bestOtd && bestOtd > 0 ? 'v1410-best-cell' : ''}`}>
                              {fmtNum(otdVals[idx], 1)}%
                            </td>
                          ))}
                        </tr>
                        <tr>
                          <td className="v12-kpi-name">产能缺口 <span className="v12-kpi-unit">箱</span></td>
                          {savedScenarios.slice(0, 5).map((sc, idx) => (
                            <td key={`mg-${sc.scenario_id}`} className={`tnum ${gapVals[idx] === bestGap ? 'v1410-best-cell' : ''}`}>
                              {fmtNum(gapVals[idx], 0)}
                            </td>
                          ))}
                        </tr>
                      </tbody>
                    </table>
                  </div>
                );
              })()}

              {pkResult && (
                <div data-pk-result-table="1" style={{ marginTop: 4 }}>
                  <div style={{ fontSize: 12, fontWeight: 600, color: '#0f172a', marginBottom: 6 }}>
                    PK 结论：{pkResult.summary}（A 胜 {pkResult.wins_a} 项 · B 胜 {pkResult.wins_b} 项）
                  </div>
                  <table className="v12-kpi-table">
                    <thead>
                      <tr>
                        <th>核心指标</th>
                        <th>方案 A：{pkResult.scenario_a?.name}</th>
                        <th>方案 B：{pkResult.scenario_b?.name}</th>
                        <th>B 相对 A</th>
                        <th>占优</th>
                      </tr>
                    </thead>
                    <tbody>
                      {(pkResult.metrics || []).map((m) => (
                        <tr key={m.key}>
                          <td className="v12-kpi-name">
                            {m.label}
                            <span className="v12-kpi-unit">{m.unit}</span>
                          </td>
                          <td className="tnum">{fmtNum(m.val_a, m.unit === '箱' || m.unit === '元' ? 0 : 1)}</td>
                          <td className="tnum">{fmtNum(m.val_b, m.unit === '箱' || m.unit === '元' ? 0 : 1)}</td>
                          <td className="tnum">
                            {m.diff_b_vs_a > 0 ? '+' : ''}
                            {fmtNum(m.diff_b_vs_a, m.unit === '箱' || m.unit === '元' ? 0 : 1)} {m.unit}
                          </td>
                          <td>
                            <span className={`pill ${String(m.winner).toLowerCase() === 'tie' ? 'pill-neutral' : 'pill-ok'}`} style={{ fontSize: 11 }}>
                              {String(m.winner).toLowerCase() === 'a' ? '方案 A' : String(m.winner).toLowerCase() === 'b' ? '方案 B' : '持平'}
                            </span>
                          </td>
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

      <GlobalSimModals
        financeWbOpen={financeWbOpen}
        onCloseFinanceWb={() => setFinanceWbOpen(false)}
        comparison={data?.comparison}
        commitOpen={commitOpen}
        onCloseCommit={() => setCommitOpen(false)}
        sandboxRunning={sandbox.running}
        opsCount={opsCount}
        enabledItemsCount={enabledItems.length}
        mainDrivers={mainDrivers}
        commitNote={commitNote}
        setCommitNote={setCommitNote}
        onConfirmCommit={() => { void handleConfirmCommit(); }}
      />
    </div>
  );
}
