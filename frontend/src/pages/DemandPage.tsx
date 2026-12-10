import { Fragment, useEffect, useMemo, useState } from 'react';
import {
  Area,
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ComposedChart,
  LabelList,
  Line,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { apiGet, apiPost, apiPut, exportDownloadUrl, fmtNum } from '../api/client';
import {
  BalancedChartPoint,
  buildBalancedTimeSeries,
  buildWeekAxisLabels,
  ChartLegendBar,
  ChartTooltipCard,
  defaultHorizonForGranularity,
  fmtSignedQty,
  formatCompactQty,
  formatQtyAxis,
  formatWeekRange,
  GRANULARITY_LABELS,
  HORIZON_PRESETS,
  niceAxisUpper,
  TimeGranularity,
} from '../components/ChartUtils';
import { LockIcon } from '../components/Icons';
import { InfoTip } from '../components/InfoTip';
import { SlideDrawer } from '../components/SlideDrawer';
import { WhiteBoxDrawer, WhiteBoxTarget, WhyButton } from '../components/WhiteBoxDrawer';
import { useAppContext } from '../store/AppContext';

interface DemandSkuRow {
  sku_id: string;
  sku_name: string;
  category: string;
  main_line: string;
  unit: string;
  status: string;
  hist_12w: number;
  baseline_12w: number;
  factor_12w: number;
  event_12w: number;
  current_12w: number;
  selected_model: string;
  wape_baseline: number | null;
  wape_with_events: number | null;
  fva: number | null;
  pending_events: number;
  adopted_events: number;
  risk_level: string;
  risk_reason: string;
}

interface DemandOverview {
  version: string;
  kpis: {
    baseline_wape: number;
    adjusted_wape: number;
    fva: number;
    fva_negative_skus: number;
    forecast_12w_total: number;
    event_impact_total: number;
    adopted_events: number;
    pending_events: number;
    intercepted_events: number;
  };
  skus: DemandSkuRow[];
}

interface SkuDetail {
  sku: { sku_id: string; sku_name: string; category: string; main_line: string; unit: string; status: string };
  history: { week_start: string; actual_qty: number | null; stockout_days: number; quality_flags: string }[];
  history_weeks?: number;
  history_months?: number;
  annual_seasonality_ready?: boolean;
  recommended_granularity?: 'week' | 'month';
  recommended_granularity_reason?: string;
  forecast: {
    week_start: string;
    week_end: string;
    baseline_qty: number;
    factor_qty: number;
    event_qty: number;
    current_qty: number;
    ci_lower: number;
    ci_upper: number;
    ci_lower_base?: number;
    ci_upper_base?: number;
    threshold_flag: string;
  }[];
  waterfall: { name: string; value: number; kind: string }[];
  model_selection: {
    selected_model: string;
    wape_baseline: number | null;
    wape_with_events: number | null;
    fva: number | null;
    runner_up_model: string;
    runner_up_wape: number | null;
    selection_reason: string;
  } | null;
  events: {
    event_id: string;
    event_type: string;
    start_week: string;
    end_week: string;
    total_impact: number;
    reason: string;
    owner: string;
    status: string;
  }[];
}

interface EventDraft {
  sku_id: string;
  event_type: string;
  reason: string;
  rationale: string;
  total_delta: number;
  over_threshold_weeks: number;
  ai_advice_id: string;
  weeks: {
    week_start: string;
    week_end: string;
    baseline_qty: number;
    delta_qty: number;
    suggested_qty: number;
    change_pct: number;
    threshold_status: string;
  }[];
}

interface DemandOperator {
  op_id: string;
  name: string;
  stage: string;
  description: string;
  is_enabled: boolean;
  is_locked: boolean;
  seq_order: number;
  params: Record<string, unknown>;
  kb_binding: string;
}

interface DemandPlaybook {
  playbook_id: string;
  name: string;
  description: string;
  is_builtin: boolean;
}

interface DemandDraftRun {
  draft_id: string;
  version_no: number;
  playbook_id: string;
  playbook_name: string;
  user_intent: string;
  status: string;
  ai_mode: string;
  published_version: string;
  created_kb_rule_id: string;
  matched_rules: { rule_id: string; description: string; effect: string }[];
  trace: { step: number; stage: string; summary: string; detail: string }[];
  shadow_diff: {
    baseline_version: string;
    wape_before: number;
    wape_after: number;
    wape_delta: number;
    bias_after: number;
    total_12w_before: number;
    total_12w_after: number;
    total_12w_delta: number;
    total_12w_p10: number;
    total_12w_p90: number;
    uncensored_weeks: number;
    restored_qty_total: number;
    reconciled_categories: number;
  };
  result_summary: {
    weekly_band_series?: { week_start: string; p10_qty: number; p50_qty: number; p90_qty: number }[];
    fva_layers?: { layer: string; wape: number; fva_vs_prev: number; note: string }[];
    sku_results?: {
      sku_id: string;
      sku_name: string;
      quadrant: string;
      selected_model: string;
      wape: number;
      bias: number;
      total_12w_p50: number;
      dynamic_safety_stock: number;
    }[];
  };
}

interface DemandStudio {
  operators: DemandOperator[];
  playbooks: DemandPlaybook[];
  drafts: DemandDraftRun[];
  active_demand_kb_rules: { rule_id: string; category: string; description: string; action: string; source: string; hit_count: number }[];
  fva_attribution: {
    layers: { layer: string; wape: number | null; fva_gain: number; verdict: string }[];
    total_fva_vs_naive: number;
    positive_event_skus: number;
    negative_event_skus: number;
  };
}

export default function DemandPage() {
  const {
    meta,
    version,
    setVersion,
    factory,
    mode,
    setMode,
    selectedSku,
    setSelectedSku,
    refreshTick,
    refreshAll,
    pushToast,
  } = useAppContext();
  const [activeTab, setActiveTab] = useState<'forecast' | 'batch' | 'studio'>('forecast');
  const [batchCategory, setBatchCategory] = useState<string>('全部');
  const [batchRisk, setBatchRisk] = useState<string>('全部');
  const [batchSort, setBatchSort] = useState<'risk' | 'forecast' | 'event' | 'wape'>('risk');
  const [batchGroupByCat, setBatchGroupByCat] = useState(true);
  const [eventDrawerSku, setEventDrawerSku] = useState<DemandSkuRow | null>(null);
  const [explainTarget, setExplainTarget] = useState<WhiteBoxTarget | null>(null);
  const [showOrchestrator, setShowOrchestrator] = useState(false);
  const [overview, setOverview] = useState<DemandOverview | null>(null);
  const [studio, setStudio] = useState<DemandStudio | null>(null);
  const [detail, setDetail] = useState<SkuDetail | null>(null);
  const [search, setSearch] = useState('');
  const [showBand, setShowBand] = useState(true);
  const [skuGranularity, setSkuGranularity] = useState<TimeGranularity>('month');
  const [skuHorizonWeeks, setSkuHorizonWeeks] = useState<number>(27);
  const [skuChartView, setSkuChartView] = useState<'chart' | 'table'>('chart');

  // AI Demand Orchestration state
  const [playbookId, setPlaybookId] = useState<string>('DPB-PEAK-PROMO');
  const [intentText, setIntentText] = useState('');
  const [orchestrating, setOrchestrating] = useState(false);
  const [activeDraftId, setActiveDraftId] = useState<string | null>(null);
  const [reviewFeedback, setReviewFeedback] = useState('');
  const [reviewing, setReviewing] = useState(false);

  // Studio editing
  const [opParamDrafts, setOpParamDrafts] = useState<Record<string, string>>({});
  const [newPbName, setNewPbName] = useState('');
  const [newPbDesc, setNewPbDesc] = useState('');

  // 事件提交表单
  const [eventText, setEventText] = useState('');
  const [draft, setDraft] = useState<EventDraft | null>(null);
  const [notice, setNotice] = useState<{ kind: 'ok' | 'err' | 'warn'; text: string } | null>(null);

  useEffect(() => {
    let alive = true;
    Promise.all([
      apiGet<DemandOverview>('/demand/overview', { version: version || undefined, factory, mode }),
      apiGet<DemandStudio>('/demand/orchestration/studio', { factory }),
    ])
      .then(([ov, st]) => {
        if (!alive) return;
        setOverview(ov);
        setStudio(st);
        const mp: Record<string, string> = {};
        st.operators.forEach((op) => {
          mp[op.op_id] = JSON.stringify(op.params);
        });
        setOpParamDrafts(mp);
      })
      .catch((e) => {
        if (alive) setNotice({ kind: 'err', text: (e as Error).message });
      });
    return () => {
      alive = false;
    };
  }, [version, factory, mode, refreshTick]);

  useEffect(() => {
    if (!selectedSku) return;
    let alive = true;
    apiGet<SkuDetail>(`/demand/skus/${selectedSku}`, {
      version: version || undefined,
      horizon_weeks: skuHorizonWeeks,
    })
      .then((res) => {
        if (alive) {
          setDetail(res);
          setDraft(null);
        }
      })
      .catch(() => {
        /* 忽略切换瞬态错误 */
      });
    return () => {
      alive = false;
    };
  }, [selectedSku, version, skuHorizonWeeks, refreshTick]);

  const activeDemandDraft = studio?.drafts.find((d) => d.draft_id === activeDraftId) || null;

  const activeSkuChartData = useMemo<BalancedChartPoint[]>(() => {
    if (!detail) return [];
    const raw = [
      ...detail.history.map((x) => ({
        week: x.week_start,
        phase: 'history' as const,
        actual: x.actual_qty,
      })),
      ...detail.forecast.map((x) => ({
        week: x.week_start,
        phase: 'forecast' as const,
        baseline: x.baseline_qty,
        forecast: mode === 'base' ? x.baseline_qty : x.current_qty,
        ciLower: mode === 'base' ? (x.ci_lower_base ?? x.ci_lower) : x.ci_lower,
        ciUpper: mode === 'base' ? (x.ci_upper_base ?? x.ci_upper) : x.ci_upper,
      })),
    ];
    return buildBalancedTimeSeries(raw, skuGranularity, skuHorizonWeeks);
  }, [detail, mode, skuGranularity, skuHorizonWeeks]);

  const skuForecastPoints = useMemo(() => activeSkuChartData.filter((pt) => pt.phase === 'forecast'), [activeSkuChartData]);
  const visibleSkuChartData = activeSkuChartData;
  const skuHorizonOptions = HORIZON_PRESETS[skuGranularity];
  const skuHorizonLabel = skuHorizonOptions.find((o) => o.weeks === skuHorizonWeeks)?.label || skuHorizonOptions[0].label;
  const skuPeriodUnit = skuGranularity === 'year' ? '年' : skuGranularity === 'month' ? '月' : '周';

  const draftBandData = useMemo(() => {
    if (!activeDemandDraft?.result_summary?.weekly_band_series) return [];
    const series = activeDemandDraft.result_summary.weekly_band_series;
    const labels = buildWeekAxisLabels(series.map((w) => w.week_start));
    return series.map((w, idx) => ({
      week: w.week_start,
      axisLabel: labels[idx] || w.week_start.slice(5),
      weekRange: formatWeekRange(w.week_start),
      p10: w.p10_qty,
      p50: w.p50_qty,
      band: [w.p10_qty, w.p90_qty] as [number, number],
      p90: w.p90_qty,
    }));
  }, [activeDemandDraft]);

  const filteredSkus = useMemo(() => {
    if (!overview) return [];
    const kw = search.trim().toLowerCase();
    if (!kw) return overview.skus;
    return overview.skus.filter(
      (s) => s.sku_id.toLowerCase().includes(kw) || s.sku_name.toLowerCase().includes(kw) || s.category.includes(kw)
    );
  }, [overview, search]);

  const handleRunOrchestration = async (overridePbId?: string, overrideIntent?: string) => {
    setOrchestrating(true);
    try {
      const targetPb = overridePbId !== undefined ? overridePbId : playbookId;
      const targetIntent = overrideIntent !== undefined ? overrideIntent : intentText;
      const dr = await apiPost<DemandDraftRun>('/demand/orchestration/run', {
        playbook_id: targetPb || null,
        user_intent: targetIntent,
        factory,
      });
      setActiveDraftId(dr.draft_id);
      setReviewFeedback('');
      setActiveTab('forecast');
      pushToast('ok', `AI 已生成高精度预测草案 ${dr.draft_id} (v${dr.version_no})，核心 WAPE ${dr.shadow_diff.wape_after}%`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setOrchestrating(false);
    }
  };

  const handleReviewDemandDraft = async (decision: 'approve' | 'revise' | 'reject', reorchestrate = false) => {
    if (!activeDemandDraft) return;
    if (decision === 'revise' && !reviewFeedback.trim()) {
      pushToast('warn', '请先输入预测经验或调整要求再沉淀为 KB 规则');
      return;
    }
    setReviewing(true);
    try {
      const res = await apiPost<{
        draft: DemandDraftRun;
        created_rule: { rule_id: string } | null;
        published: { version: string; baseline_wape: number } | null;
        new_draft: DemandDraftRun | null;
      }>(`/demand/orchestration/drafts/${activeDemandDraft.draft_id}/review`, {
        decision,
        feedback_text: reviewFeedback.trim(),
        save_as_kb_rule: Boolean(reviewFeedback.trim()),
        reorchestrate,
      });
      if (decision === 'approve' && res.published) {
        setVersion(res.published.version);
        pushToast('ok', `已批准发布新预测版本 ${res.published.version}（WAPE ${res.published.baseline_wape}%）并刷新全量 SKU 画像`);
      } else if (decision === 'revise') {
        if (res.new_draft) setActiveDraftId(res.new_draft.draft_id);
        setReviewFeedback('');
        pushToast(
          'ok',
          `已沉淀预测规则 ${res.created_rule?.rule_id || ''}` +
            (res.new_draft ? ` 并自动重算新版 ${res.new_draft.draft_id} (v${res.new_draft.version_no})` : '')
        );
      } else {
        pushToast('info', `已驳回预测草案 ${activeDemandDraft.draft_id}`);
      }
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setReviewing(false);
    }
  };

  const handleToggleOp = async (op: DemandOperator) => {
    if (op.is_locked) {
      pushToast('warn', `${op.name} 为预测硬护栏，不可关闭`);
      return;
    }
    try {
      await apiPut(`/demand/orchestration/operators/${op.op_id}`, { is_enabled: !op.is_enabled });
      pushToast('ok', `预测算子「${op.name}」已${op.is_enabled ? '停用' : '启用'}`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const handleSaveOpParams = async (op: DemandOperator) => {
    try {
      const parsed = JSON.parse(opParamDrafts[op.op_id] || '{}') as Record<string, unknown>;
      await apiPut(`/demand/orchestration/operators/${op.op_id}`, { params: parsed });
      pushToast('ok', `已更新算子「${op.name}」参数`);
      refreshAll();
    } catch (e) {
      pushToast('err', `参数格式错误：${(e as Error).message}`);
    }
  };

  const handleSavePlaybook = async () => {
    if (!newPbName.trim()) {
      pushToast('warn', '请输入预测剧本名称');
      return;
    }
    try {
      const pb = await apiPost<DemandPlaybook>('/demand/orchestration/playbooks', {
        name: newPbName.trim(),
        description: newPbDesc.trim(),
      });
      setNewPbName('');
      setNewPbDesc('');
      setPlaybookId(pb.playbook_id);
      pushToast('ok', `已保存企业预测剧本「${pb.name}」`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const batchCategories = useMemo(() => {
    if (!overview) return ['全部'];
    return ['全部', ...Array.from(new Set(overview.skus.map((s) => s.category)))];
  }, [overview]);

  const batchSkus = useMemo(() => {
    if (!overview) return [];
    const kw = search.trim().toLowerCase();
    const list = overview.skus.filter((s) => {
      if (batchCategory !== '全部' && s.category !== batchCategory) return false;
      if (batchRisk !== '全部' && s.risk_level !== batchRisk) return false;
      if (kw && !(s.sku_name.toLowerCase().includes(kw) || s.category.includes(kw) || s.sku_id.toLowerCase().includes(kw))) {
        return false;
      }
      return true;
    });
    const rOrder: Record<string, number> = { 高: 0, 中: 1, 低: 2 };
    return [...list].sort((a, b) => {
      if (batchSort === 'forecast') return b.current_12w - a.current_12w;
      if (batchSort === 'event') return Math.abs(b.event_12w) - Math.abs(a.event_12w);
      if (batchSort === 'wape') return (b.wape_baseline ?? -1) - (a.wape_baseline ?? -1);
      return (rOrder[a.risk_level] ?? 2) - (rOrder[b.risk_level] ?? 2) || b.current_12w - a.current_12w;
    });
  }, [overview, search, batchCategory, batchRisk, batchSort]);

  const batchGroups = useMemo(() => {
    if (!batchGroupByCat) {
      return [{ category: '全部商品', items: batchSkus }];
    }
    const map = new Map<string, DemandSkuRow[]>();
    for (const s of batchSkus) {
      const arr = map.get(s.category) || [];
      arr.push(s);
      map.set(s.category, arr);
    }
    return Array.from(map.entries()).map(([category, items]) => ({ category, items }));
  }, [batchSkus, batchGroupByCat]);

  const handleDraft = async (overrideSkuId?: string) => {
    setNotice(null);
    const targetSku = overrideSkuId || selectedSku;
    try {
      const res = await apiPost<EventDraft>('/demand/events/draft', {
        sku_id: targetSku,
        reason: eventText,
        weeks: 4,
        version: version || undefined,
      });
      setDraft(res);
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    }
  };

  const handleSubmitEvent = async (autoAdopt: boolean) => {
    if (!draft) return;
    setNotice(null);
    try {
      const res = await apiPost<{ event_id: string; status: string; over_threshold?: boolean }>('/demand/events', {
        sku_id: draft.sku_id,
        event_type: draft.event_type,
        reason: draft.reason,
        weekly_deltas: draft.weeks.map((w) => ({ week_start: w.week_start, week_end: w.week_end, delta_qty: w.delta_qty })),
        auto_adopt: autoAdopt,
        ai_advice_id: draft.ai_advice_id,
      });
      setDraft(null);
      setEventText('');
      refreshAll();
      setNotice({
        kind: res.over_threshold ? 'warn' : 'ok',
        text: `事件 ${res.event_id} 已写入（状态：${res.status}）${res.over_threshold ? '，因含超 ±50% 阈值周次已强制转入审核待办' : '，统计基线保持只读未覆写'}。`,
      });
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    }
  };

  const handleEventDecision = async (eventId: string, decision: string) => {
    try {
      await apiPost(`/demand/events/${eventId}/decision`, { decision, actor: '计划主管' });
      refreshAll();
      setNotice({ kind: 'ok', text: `事件 ${eventId} 状态已更新，需求预测与 S&OP 供需已实时联动重算。` });
    } catch (e) {
      setNotice({ kind: 'err', text: (e as Error).message });
    }
  };

  if (!overview) return <div className="banner banner-info">正在加载需求预测工作台...</div>;

  return (
    <div>
      <div className="page-head">
        <div>
          <h1 style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            需求预测与销售事件
            <InfoTip
              title="需求预测工作台"
              text="审阅各商品的历史出货与未来 12 周预测，查看因子拆解并录入促销/大单等业务事件。"
            />
            <WhyButton
              label="为什么是这个数"
              onClick={() =>
                setExplainTarget({
                  kind: 'forecast',
                  skuId: selectedSku || undefined,
                  version: version || undefined,
                  factory,
                })
              }
            />
          </h1>
        </div>
        <WhiteBoxDrawer open={!!explainTarget} target={explainTarget} onClose={() => setExplainTarget(null)} />
        <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
          <div className="seg-group" title="切换预测展示口径">
            <button className={`seg-btn ${mode === 'base' ? 'active' : ''}`} onClick={() => setMode('base')}>
              统计基线
            </button>
            <button className={`seg-btn ${mode === 'adj' ? 'active' : ''}`} onClick={() => setMode('adj')}>
              含事件调整
            </button>
          </div>
          <select
            className="ctx-select tnum"
            value={version || overview.version || 'v1.0'}
            onChange={(e) => setVersion(e.target.value)}
            title="切换预测版本"
          >
            {(meta?.versions?.length ? meta.versions : [{ version: overview.version || 'v1.0', status: '已发布' }]).map((v) => (
              <option key={v.version} value={v.version}>
                版本 {v.version} ({v.status})
              </option>
            ))}
          </select>
          <button
            className={`btn btn-sm ${showOrchestrator ? 'btn-soft' : 'btn-primary'}`}
            onClick={() => setShowOrchestrator((v) => !v)}
          >
            {showOrchestrator ? '收起预测重算' : '重算预测 / 策略'}
          </button>
          <a href={exportDownloadUrl('forecast', factory, version)} className="btn btn-sm" style={{ textDecoration: 'none' }}>
            导出 Excel
          </a>
        </div>
      </div>

      <div className="tabs" style={{ marginBottom: 16 }}>
        <button className={`tab-btn ${activeTab === 'forecast' ? 'active' : ''}`} onClick={() => setActiveTab('forecast')}>
          单品精析与事件
          {studio && studio.drafts.filter((d) => d.status === '待人工审核').length > 0 && (
            <span className="pill pill-warn" style={{ marginLeft: 6 }}>
              {studio.drafts.filter((d) => d.status === '待人工审核').length} 待审草案
            </span>
          )}
        </button>
        <button className={`tab-btn ${activeTab === 'batch' ? 'active' : ''}`} onClick={() => setActiveTab('batch')}>
          全品类批量表（{overview.skus.length}）
        </button>
        <button className={`tab-btn ${activeTab === 'studio' ? 'active' : ''}`} onClick={() => setActiveTab('studio')}>
          预测策略与准度复盘
        </button>
      </div>

      {notice && (
        <div className={`banner ${notice.kind === 'ok' ? 'banner-ok' : notice.kind === 'warn' ? 'banner-warn' : 'banner-err'}`}>
          {notice.text}
        </div>
      )}

      {activeTab === 'batch' ? (
        <div className="card">
          <div className="card-head" style={{ flexWrap: 'wrap', gap: 10 }}>
            <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
              <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center', marginRight: 6 }}>
                全品类 12 周预测批量透视表
                <InfoTip text="类 Excel 多维透视视角：按品类分组小计，快速筛选高风险商品；点击行尾「调事件」可直接从右侧滑出抽屉调整预测，点击「看曲线」进入单品精析。" />
              </h3>
              {batchCategories.map((cat) => (
                <button
                  key={cat}
                  className={`btn btn-sm ${batchCategory === cat ? 'btn-primary' : ''}`}
                  onClick={() => setBatchCategory(cat)}
                >
                  {cat}
                </button>
              ))}
            </div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <select className="ctx-select" value={batchRisk} onChange={(e) => setBatchRisk(e.target.value)}>
                <option value="全部">全部风险</option>
                <option value="高">仅高风险</option>
                <option value="中">仅中风险</option>
                <option value="低">仅平稳</option>
              </select>
              <select className="ctx-select" value={batchSort} onChange={(e) => setBatchSort(e.target.value as 'risk' | 'forecast' | 'event' | 'wape')}>
                <option value="risk">按风险优先排序</option>
                <option value="forecast">按 12 周预测降序</option>
                <option value="event">按事件增量降序</option>
                <option value="wape">按历史误差降序</option>
              </select>
              <input
                className="text-input"
                style={{ width: 150, padding: '4px 8px' }}
                placeholder="搜索商品名称..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
              />
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12, cursor: 'pointer', color: 'var(--muted)' }}>
                <input type="checkbox" checked={batchGroupByCat} onChange={(e) => setBatchGroupByCat(e.target.checked)} />
                按品类小计
              </label>
            </div>
          </div>

          <div className="tbl-wrap" style={{ maxHeight: 560, overflowY: 'auto' }}>
            <table className="tbl">
              <thead>
                <tr>
                  <th>商品名称</th>
                  <th>品类</th>
                  <th>主产线</th>
                  <th className="num">近12周实际</th>
                  <th className="num">算法基线</th>
                  <th className="num">事件增量</th>
                  <th className="num">最终12周预测</th>
                  <th className="num">较历史环比</th>
                  <th className="num">历史误差</th>
                  <th>风险状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {batchGroups.map((grp) => {
                  const sumHist = grp.items.reduce((s, x) => s + x.hist_12w, 0);
                  const sumBase = grp.items.reduce((s, x) => s + x.baseline_12w, 0);
                  const sumEvt = grp.items.reduce((s, x) => s + x.event_12w, 0);
                  const sumCur = grp.items.reduce((s, x) => s + x.current_12w, 0);
                  const grpGrowth = sumHist > 0 ? Math.round(((sumCur - sumHist) / sumHist) * 1000) / 10 : null;
                  return (
                    <Fragment key={`grp-${grp.category}`}>
                      {batchGroupByCat && (
                        <tr style={{ background: '#f8fafc', fontWeight: 700 }}>
                          <td colSpan={3} style={{ color: '#0f172a' }}>
                            ▸ {grp.category}小计（{grp.items.length} 款商品）
                          </td>
                          <td className="num tnum">{fmtNum(sumHist, 0)}</td>
                          <td className="num tnum">{fmtNum(sumBase, 0)}</td>
                          <td className="num tnum" style={{ color: sumEvt !== 0 ? '#6d28d9' : 'var(--muted)' }}>
                            {sumEvt === 0 ? '—' : `${sumEvt > 0 ? '+' : ''}${fmtNum(sumEvt, 0)}`}
                          </td>
                          <td className="num tnum" style={{ color: '#4c1d95' }}>{fmtNum(sumCur, 0)}</td>
                          <td className="num tnum" style={{ color: (grpGrowth ?? 0) >= 0 ? '#047857' : '#b91c1c' }}>
                            {grpGrowth != null ? `${grpGrowth >= 0 ? '+' : ''}${grpGrowth}%` : '—'}
                          </td>
                          <td colSpan={3} />
                        </tr>
                      )}
                      {grp.items.map((s) => {
                        const growth = s.hist_12w > 0 ? Math.round(((s.current_12w - s.hist_12w) / s.hist_12w) * 1000) / 10 : null;
                        return (
                          <tr key={s.sku_id}>
                            <td style={{ fontWeight: 600, paddingLeft: batchGroupByCat ? 22 : undefined }} title={`商品编号：${s.sku_id}`}>
                              {s.sku_name}
                            </td>
                            <td>{s.category}</td>
                            <td>{s.main_line}</td>
                            <td className="num tnum">{fmtNum(s.hist_12w, 0)}</td>
                            <td className="num tnum">{fmtNum(s.baseline_12w, 0)}</td>
                            <td className="num tnum" style={{ color: s.event_12w !== 0 ? '#6d28d9' : 'var(--muted)', fontWeight: s.event_12w !== 0 ? 600 : 400 }}>
                              {s.event_12w === 0 ? '—' : `${s.event_12w > 0 ? '+' : ''}${fmtNum(s.event_12w, 0)}`}
                            </td>
                            <td className="num tnum" style={{ fontWeight: 700, color: '#0f172a' }}>
                              {fmtNum(s.current_12w, 0)} {s.unit}
                            </td>
                            <td className="num tnum" style={{ color: (growth ?? 0) >= 0 ? '#047857' : '#b91c1c' }}>
                              {growth != null ? `${growth >= 0 ? '+' : ''}${growth}%` : '新品'}
                            </td>
                            <td className="num tnum">{s.wape_baseline != null ? `${s.wape_baseline}%` : '—'}</td>
                            <td>
                              <span className={`pill ${s.risk_level === '高' ? 'pill-risk' : s.risk_level === '中' ? 'pill-warn' : 'pill-ok'}`}>
                                {s.risk_level}
                              </span>
                            </td>
                            <td>
                              <div style={{ display: 'flex', gap: 5 }}>
                                <button
                                  className="btn btn-sm"
                                  onClick={() => {
                                    setSelectedSku(s.sku_id);
                                    setActiveTab('forecast');
                                  }}
                                >
                                  看曲线
                                </button>
                                <button
                                  className="btn btn-sm btn-soft"
                                  onClick={() => {
                                    setSelectedSku(s.sku_id);
                                    setEventDrawerSku(s);
                                    setDraft(null);
                                    setEventText('');
                                  }}
                                >
                                  调事件
                                </button>
                              </div>
                            </td>
                          </tr>
                        );
                      })}
                    </Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>

          <SlideDrawer
            open={Boolean(eventDrawerSku)}
            onClose={() => {
              setEventDrawerSku(null);
              setDraft(null);
            }}
            title={eventDrawerSku ? `${eventDrawerSku.sku_name} · 事件调整` : '事件调整'}
            subtitle={eventDrawerSku ? `${eventDrawerSku.category} · 当前 12 周预测 ${fmtNum(eventDrawerSku.current_12w, 0)} ${eventDrawerSku.unit}` : ''}
          >
            {eventDrawerSku && (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
                <div style={{ fontSize: 12, color: '#475569' }}>
                  输入未来促销、大单或断货事件，系统自动折算周度增量，算法基线保持只读不被覆写。
                </div>
                <textarea
                  className="text-input"
                  rows={3}
                  style={{ width: '100%', resize: 'vertical' }}
                  placeholder="例：双12 直播加档，预计每周增 600 件"
                  value={eventText}
                  onChange={(e) => setEventText(e.target.value)}
                />
                <button className="btn btn-primary" onClick={() => void handleDraft(eventDrawerSku.sku_id)}>
                  生成周度增量建议
                </button>
                {draft && (
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <div className="banner banner-info" style={{ marginBottom: 0 }}>
                      识别类型：<strong>{draft.event_type}</strong> · 4 周净影响{' '}
                      <strong>{draft.total_delta >= 0 ? `+${draft.total_delta}` : draft.total_delta} 件</strong>
                    </div>
                    <table className="tbl">
                      <thead>
                        <tr>
                          <th>周起始</th>
                          <th className="num">基线</th>
                          <th className="num">增减</th>
                          <th className="num">调整后</th>
                        </tr>
                      </thead>
                      <tbody>
                        {draft.weeks.map((w) => (
                          <tr key={w.week_start}>
                            <td className="tnum">{w.week_start.slice(5)}</td>
                            <td className="num tnum">{fmtNum(w.baseline_qty)}</td>
                            <td className="num tnum" style={{ color: '#6d28d9', fontWeight: 600 }}>
                              {w.delta_qty >= 0 ? `+${w.delta_qty}` : w.delta_qty}
                            </td>
                            <td className="num tnum" style={{ fontWeight: 700 }}>{fmtNum(w.suggested_qty)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                    <div style={{ display: 'flex', gap: 8 }}>
                      <button
                        className="btn btn-primary"
                        style={{ flex: 1, justifyContent: 'center' }}
                        onClick={async () => {
                          await handleSubmitEvent(true);
                          setEventDrawerSku(null);
                        }}
                      >
                        采纳并生效
                      </button>
                      <button
                        className="btn btn-soft"
                        onClick={async () => {
                          await handleSubmitEvent(false);
                          setEventDrawerSku(null);
                        }}
                      >
                        提交待审
                      </button>
                    </div>
                  </div>
                )}
              </div>
            )}
          </SlideDrawer>
        </div>
      ) : activeTab === 'forecast' ? (
        <>
          {/* AI 预测编排指令台（默认折叠，让 SKU 异常工作台直上首屏 C 位；点击按钮或存在活动草案时展开） */}
          {(showOrchestrator || activeDemandDraft !== null) && (
          <div className="card" style={{ marginBottom: 16, borderColor: '#bfdbfe', background: 'linear-gradient(180deg,#f8fbff 0%,#ffffff 100%)' }}>
            <div className="card-head">
              <div>
                <h3 className="card-title">AI 高精度预测编排指令台（缺货少卖还原 · 多模型集成 · 防缺货备货区间 · 品类调和）</h3>
                <div className="card-sub">
                  仿真结果先以「待人工审核」草案与线上 {overview.version} 做影子对比，批准后发布为新版本并自动更新画像档案
                </div>
              </div>
              <span className="pill pill-brand">生效预测规则 {studio?.active_demand_kb_rules.length ?? 0} 条</span>
            </div>

            <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', alignItems: 'center', marginBottom: 10 }}>
              <select className="ctx-select" style={{ minWidth: 250 }} value={playbookId} onChange={(e) => setPlaybookId(e.target.value)}>
                <option value="">按企业当前预测算子配置</option>
                {(studio?.playbooks || []).map((pb) => (
                  <option key={pb.playbook_id} value={pb.playbook_id}>{pb.name}</option>
                ))}
              </select>
              <input
                type="text"
                className="text-input"
                style={{ flex: 1, minWidth: 240 }}
                placeholder="补充本次预测要求（如：开启断货还原2倍上限，启用全局模型3折集成，输出P90旺季备货上界）"
                value={intentText}
                onChange={(e) => setIntentText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !orchestrating) void handleRunOrchestration();
                }}
              />
              <button className="btn btn-primary" disabled={orchestrating} onClick={() => void handleRunOrchestration()}>
                {orchestrating ? 'AI 多模型仿真中…' : 'AI 编排生成待审预测草案'}
              </button>
            </div>

            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', fontSize: 11.5 }}>
              <span style={{ color: 'var(--faint)' }}>快捷意图：</span>
              {[
                '开启断货还原2倍上限，启用全局模型3折集成，拉宽P90旺季备货上界',
                '关闭断货还原，收紧VIF≤4.0，保守降库存导向并开启层级调和',
                '针对新品与间歇商品强化画像路由和Global集成',
              ].map((p) => (
                <button key={p} className="btn btn-sm" style={{ fontSize: 11 }} onClick={() => setIntentText(p)}>
                  {p}
                </button>
              ))}
            </div>

            {studio && studio.drafts.length > 0 && (
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--line-soft)' }}>
                <span style={{ fontSize: 11.5, color: 'var(--muted)', fontWeight: 600 }}>草案切换：</span>
                <button className={`btn btn-sm ${activeDraftId === null ? 'btn-primary' : ''}`} onClick={() => setActiveDraftId(null)}>
                  收起草案对比
                </button>
                {studio.drafts.slice(0, 5).map((dr) => (
                  <button
                    key={dr.draft_id}
                    className={`btn btn-sm ${activeDraftId === dr.draft_id ? 'btn-soft' : ''}`}
                    onClick={() => setActiveDraftId(dr.draft_id)}
                  >
                    {dr.draft_id} v{dr.version_no}
                    <span className={`pill ${dr.status === '已批准发布' ? 'pill-ok' : dr.status === '待人工审核' ? 'pill-warn' : 'pill-neutral'}`} style={{ marginLeft: 4 }}>
                      {dr.status}
                    </span>
                  </button>
                ))}
              </div>
            )}
          </div>
          )}

          {/* 待审预测草案 · 影子对比 & P10-P90 区间 & 经验飞轮 */}
          {activeDemandDraft && (
            <div className="card" style={{ marginBottom: 16, borderColor: activeDemandDraft.status === '待人工审核' ? '#f59e0b' : 'var(--brand)' }}>
              <div className="card-head">
                <div>
                  <h3 className="card-title">
                    预测草案审核面板 · {activeDemandDraft.draft_id} (v{activeDemandDraft.version_no}) · {activeDemandDraft.playbook_name}
                  </h3>
                  <div className="card-sub">
                    {activeDemandDraft.user_intent || '按剧本与生效知识库自动编排'}
                    {activeDemandDraft.published_version ? ` · 已发布为 ${activeDemandDraft.published_version}` : ''}
                  </div>
                </div>
                <div style={{ display: 'flex', gap: 6 }}>
                  <span className={`pill ${activeDemandDraft.status === '已批准发布' ? 'pill-ok' : 'pill-warn'}`}>
                    {activeDemandDraft.status}
                  </span>
                  {activeDemandDraft.created_kb_rule_id && (
                    <span className="pill pill-ok">沉淀规则 {activeDemandDraft.created_kb_rule_id}</span>
                  )}
                </div>
              </div>

              <div className="kpi-grid-4" style={{ marginBottom: 14 }}>
                <div className="kpi-card" title={`对应统计误差指标 WAPE（越低越准）`}>
                  <div className="kpi-label"><span>历史预测准度（vs {activeDemandDraft.shadow_diff.baseline_version}）</span></div>
                  <div className="kpi-value tnum">
                    {activeDemandDraft.shadow_diff.wape_after}%{' '}
                    <span style={{ fontSize: 13 }} className={activeDemandDraft.shadow_diff.wape_delta <= 0 ? 'diff-pos' : 'diff-neg'}>
                      ({activeDemandDraft.shadow_diff.wape_delta >= 0 ? '+' : ''}{activeDemandDraft.shadow_diff.wape_delta}%)
                    </span>
                  </div>
                  <div className="kpi-meta">线上 {activeDemandDraft.shadow_diff.wape_before}% · Bias {activeDemandDraft.shadow_diff.bias_after}%</div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label"><span>断货需求还原（Uncensoring）</span></div>
                  <div className="kpi-value tnum">{activeDemandDraft.shadow_diff.uncensored_weeks} 周</div>
                  <div className="kpi-meta">还原潜在需求 +{fmtNum(activeDemandDraft.shadow_diff.restored_qty_total)} 件</div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label"><span>12 周 P50 主预测 & P10~P90 区间</span></div>
                  <div className="kpi-value tnum">{fmtNum(activeDemandDraft.shadow_diff.total_12w_after)} 件</div>
                  <div className="kpi-meta">
                    区间 {fmtNum(activeDemandDraft.shadow_diff.total_12w_p10)} ~ {fmtNum(activeDemandDraft.shadow_diff.total_12w_p90)}
                  </div>
                </div>
                <div className="kpi-card">
                  <div className="kpi-label"><span>层级调和 / 知识库规则</span></div>
                  <div className="kpi-value tnum">
                    {activeDemandDraft.shadow_diff.reconciled_categories} 品类 / {activeDemandDraft.matched_rules.length} 规则
                  </div>
                  <div className="kpi-meta">较线上总量 {activeDemandDraft.shadow_diff.total_12w_delta >= 0 ? '+' : ''}{fmtNum(activeDemandDraft.shadow_diff.total_12w_delta)} 件</div>
                </div>
              </div>

              <div className="grid-12" style={{ marginBottom: 14 }}>
                <div className="col-6" style={{ background: 'var(--surface-alt)', border: '1px solid var(--line-soft)', borderRadius: 10, padding: 12 }}>
                  <div style={{ fontWeight: 700, fontSize: 12.5, marginBottom: 6 }}>未来 12 周全量 P10 / P50 / P90 概率分位数区间带（周总量）</div>
                  <ChartLegendBar
                    unitNote="单位：件 / 周"
                    items={[
                      { label: 'P50 主预测', color: '#2563eb', kind: 'line' },
                      { label: 'P90 防缺货上界', color: '#d97706', kind: 'dashed' },
                      { label: 'P10~P90 概率带', color: '#bfdbfe', kind: 'band' },
                    ]}
                  />
                  <div style={{ height: 205 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <ComposedChart data={draftBandData} margin={{ top: 18, right: 12, left: 4, bottom: 4 }}>
                        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                        <XAxis dataKey="axisLabel" interval={1} tick={{ fontSize: 10.5, fill: '#475569' }} tickLine={{ stroke: '#cbd5e1' }} axisLine={{ stroke: '#cbd5e1' }} />
                        <YAxis
                          domain={[0, (m: number) => niceAxisUpper(m)]}
                          tick={{ fontSize: 10.5, fill: '#475569' }}
                          tickFormatter={(v: number) => formatQtyAxis(v)}
                          tickLine={false}
                          axisLine={false}
                          width={52}
                          label={{ value: '件/周', position: 'top', offset: 8, fontSize: 10.5, fill: '#64748b' }}
                        />
                        <Tooltip
                          content={({ active, payload }) => {
                            if (!active || !payload || !payload.length) return null;
                            const pt = payload[0]?.payload as (typeof draftBandData)[number] | undefined;
                            if (!pt) return null;
                            return (
                              <ChartTooltipCard
                                title={pt.weekRange}
                                badge="概率区间"
                                badgeTone="forecast"
                                rows={[
                                  { label: 'P90 防缺货上界', value: `${fmtNum(pt.p90, 0)} 件`, color: '#d97706' },
                                  { label: 'P50 主预测总量', value: `${fmtNum(pt.p50, 0)} 件`, color: '#2563eb', bold: true },
                                  { label: 'P10 保守下界', value: `${fmtNum(pt.p10, 0)} 件`, color: '#64748b' },
                                ]}
                                footer={`波动带宽：±${fmtNum(Math.round((pt.p90 - pt.p10) / 2), 0)} 件`}
                                footerTone="neutral"
                              />
                            );
                          }}
                        />
                        <Area isAnimationActive={false} type="monotone" dataKey="band" name="P10~P90 概率带" fill="#bfdbfe" stroke="none" fillOpacity={0.55} />
                        <Line isAnimationActive={false} type="monotone" dataKey="p10" name="P10 保守下界" stroke="#64748b" strokeWidth={1.3} strokeDasharray="3 3" dot={false} />
                        <Line isAnimationActive={false} type="monotone" dataKey="p50" name="P50 主预测" stroke="#2563eb" strokeWidth={2.4} dot={{ r: 3, fill: '#2563eb', stroke: '#fff', strokeWidth: 1.2 }} />
                        <Line isAnimationActive={false} type="monotone" dataKey="p90" name="P90 防缺货上界" stroke="#d97706" strokeWidth={1.6} strokeDasharray="4 4" dot={false} />
                      </ComposedChart>
                    </ResponsiveContainer>
                  </div>
                </div>

                <div className="col-6" style={{ background: 'var(--surface-alt)', border: '1px solid var(--line-soft)', borderRadius: 10, padding: 12 }}>
                  <div style={{ fontWeight: 700, fontSize: 12.5, marginBottom: 8 }}>白盒编排轨迹（5步）& 逐层 WAPE 增益</div>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: 5, marginBottom: 8 }}>
                    {activeDemandDraft.trace.map((t) => (
                      <div key={t.step} style={{ fontSize: 11.5 }}>
                        <span className="pill pill-neutral" style={{ marginRight: 5 }}>Step {t.step}</span>
                        <strong>{t.summary}</strong>
                      </div>
                    ))}
                  </div>
                  {(activeDemandDraft.result_summary.fva_layers || []).length > 0 && (
                    <table className="data-table" style={{ fontSize: 11.5 }}>
                      <thead>
                        <tr><th>预测层级</th><th className="num">回测 WAPE</th><th className="num">较上层增益</th></tr>
                      </thead>
                      <tbody>
                        {(activeDemandDraft.result_summary.fva_layers || []).map((l) => (
                          <tr key={l.layer}>
                            <td>{l.layer}</td>
                            <td className="num tnum" style={{ fontWeight: 700 }}>{l.wape}%</td>
                            <td className="num tnum">{l.fva_vs_prev > 0 ? `+${l.fva_vs_prev}pt` : `${l.fva_vs_prev}pt`}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              </div>

              <div style={{ background: '#fffbeb', border: '1px solid #fde68a', borderRadius: 10, padding: 12 }}>
                <div style={{ fontWeight: 700, fontSize: 12.5, color: '#92400e', marginBottom: 6 }}>
                  人工审核与预测经验沉淀飞轮（批准即发布新预测版本；退回即沉淀为 KB 规则并重算新版）
                </div>
                <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
                  <input
                    type="text"
                    className="text-input"
                    style={{ flex: 1, minWidth: 260, background: '#fff' }}
                    placeholder="填写预测审核经验（如：关闭断货还原并收紧 VIF≤4.0，保守降库存导向）"
                    value={reviewFeedback}
                    onChange={(e) => setReviewFeedback(e.target.value)}
                  />
                  <button className="btn btn-primary" disabled={reviewing} onClick={() => void handleReviewDemandDraft('approve', false)}>
                    批准发布新预测版本
                  </button>
                  <button className="btn btn-soft" disabled={reviewing} onClick={() => void handleReviewDemandDraft('revise', true)}>
                    退回 · 沉淀为 KB 规则并重算新版
                  </button>
                  <button className="btn" disabled={reviewing} onClick={() => void handleReviewDemandDraft('reject', false)}>
                    驳回草案
                  </button>
                </div>
              </div>
            </div>
          )}

          {/* 4 维 KPI（纯净指标 + 悬浮解释，隐藏技术术语与公式） */}
          <div className="kpi-grid-4">
            <div className="kpi-card">
              <div className="kpi-label">
                <span style={{ display: 'inline-flex', alignItems: 'center' }}>
                  预测回测误差
                  <InfoTip
                    title="误差率与增益口径"
                    text={`基于历史留出回测统计：算法基线误差 ${overview.kpis.baseline_wape}%，结合事件后 ${overview.kpis.adjusted_wape}%；平均提准 +${overview.kpis.fva} 个百分点（负向增益商品 ${overview.kpis.fva_negative_skus} 款）。数值越低代表越准确。`}
                  />
                </span>
              </div>
              <div className="kpi-value">{overview.kpis.baseline_wape}% → {overview.kpis.adjusted_wape}%</div>
              <div className="kpi-meta">综合提准 +{overview.kpis.fva}%</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">
                <span style={{ display: 'inline-flex', alignItems: 'center' }}>
                  未来 12 周预测总量
                  <InfoTip text={`当前生效版本 ${overview.version}，展示口径为「${mode === 'base' ? '仅算法基线' : '基线 + 因子 + 已采纳事件'}」。`} />
                </span>
              </div>
              <div className="kpi-value">{fmtNum(overview.kpis.forecast_12w_total)} 件</div>
              <div className="kpi-meta">版本 {overview.version} · {mode === 'base' ? '算法基线' : '含事件'}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">
                <span style={{ display: 'inline-flex', alignItems: 'center' }}>
                  已采纳事件净增量
                  <InfoTip text="业务团队提交并已审批生效的大促、大单等事件对未来 12 周预测的合计影响。" />
                </span>
              </div>
              <div className="kpi-value" style={{ color: 'var(--violet)' }}>
                {overview.kpis.event_impact_total >= 0 ? '+' : ''}{fmtNum(overview.kpis.event_impact_total)} 件
              </div>
              <div className="kpi-meta">{overview.kpis.adopted_events} 条事件已生效</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">
                <span style={{ display: 'inline-flex', alignItems: 'center' }}>
                  事件审核状态
                  <InfoTip text="未通过审核或缺少原因说明的调整事件均会被自动拦截，绝不混入正式预测。" />
                </span>
              </div>
              <div className="kpi-value">{overview.kpis.pending_events} 待审 / {overview.kpis.intercepted_events} 拦截</div>
              <div className="kpi-meta">异常大幅变动自动转审</div>
            </div>
          </div>

          <div className="grid-12">
            <div className="card col-4">
              <div className="card-head">
                <h3 className="card-title">商品清单（{filteredSkus.length}）</h3>
                <input
                  className="text-input"
                  style={{ width: 150, padding: '4px 8px' }}
                  placeholder="搜商品名称/品类..."
                  value={search}
                  onChange={(e) => setSearch(e.target.value)}
                />
              </div>
              <div className="list-stack" style={{ maxHeight: 460, overflowY: 'auto' }}>
                {filteredSkus.map((s) => (
                  <div
                    key={s.sku_id}
                    className="list-item clickable"
                    title={`商品编号：${s.sku_id} · 品类：${s.category} · 优选模型：${s.selected_model}`}
                    style={{
                      borderColor: s.sku_id === selectedSku ? 'var(--brand)' : undefined,
                      background: s.sku_id === selectedSku ? 'var(--brand-soft)' : undefined,
                    }}
                    onClick={() => setSelectedSku(s.sku_id)}
                  >
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 700, color: 'var(--ink)', fontSize: 12.5 }}>
                        {s.sku_name}
                      </div>
                      <div style={{ fontSize: 11, color: 'var(--muted)' }}>
                        {s.category} · 12周 {fmtNum(s.current_12w)} {s.unit} · {s.risk_reason.replace(/FVA为负\([^)]+\)/g, '人工调整待复核')}
                      </div>
                    </div>
                    <span className={`pill ${s.risk_level === '高' ? 'pill-risk' : s.risk_level === '中' ? 'pill-warn' : 'pill-ok'}`}>
                      {s.risk_level}
                    </span>
                  </div>
                ))}
              </div>
            </div>

            <div className="col-8" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
              <div className="card">
                <div className="card-head" style={{ alignItems: 'center' }}>
                  <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                    {detail ? detail.sku.sku_name : '商品预测'} · 销量走势与预测
                    <InfoTip
                      title="模型与备货区间说明"
                      text={
                        detail?.model_selection
                          ? `历史数据覆盖 ${detail.history_weeks || detail.history.length} 周（${detail.history_months || 12} 个月）。按月口径已按标准自然月日历天数折算，消除大小月失真。优选模型：${detail.model_selection.selected_model}（基线误差 ${detail.model_selection.wape_baseline ?? '—'}%）。`
                          : '左深灰曲线为历史实绩，右紫线为未来预测，阴影为 P10~P90 备货区间。'
                      }
                    />
                    {detail?.recommended_granularity === 'month' && skuGranularity === 'week' && (
                      <button
                        type="button"
                        onClick={() => {
                          setSkuGranularity('month');
                          setSkuHorizonWeeks(defaultHorizonForGranularity('month'));
                        }}
                        title={detail.recommended_granularity_reason || '低频波动商品建议切换按月查看'}
                        style={{
                          padding: '1px 7px',
                          fontSize: 11,
                          fontWeight: 600,
                          color: '#92400e',
                          background: '#fffbeb',
                          border: '1px solid #fde68a',
                          borderRadius: 999,
                          cursor: 'pointer',
                        }}
                      >
                        低频品 · 建议按月
                      </button>
                    )}
                  </h3>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                    <select
                      className="ctx-select"
                      style={{ height: 28, fontSize: 12, padding: '0 8px' }}
                      value={skuGranularity}
                      title="选择周期颗粒度"
                      onChange={(e) => {
                        const next = e.target.value as TimeGranularity;
                        setSkuGranularity(next);
                        setSkuHorizonWeeks(defaultHorizonForGranularity(next));
                      }}
                    >
                      {(['month', 'week', 'year'] as TimeGranularity[]).map((g) => (
                        <option key={g} value={g}>
                          {GRANULARITY_LABELS[g]}
                        </option>
                      ))}
                    </select>
                    <select
                      className="ctx-select"
                      style={{ height: 28, fontSize: 12, padding: '0 8px' }}
                      value={skuHorizonWeeks}
                      title="选择预测展望期"
                      onChange={(e) => setSkuHorizonWeeks(Number(e.target.value))}
                    >
                      {skuHorizonOptions.map((opt) => (
                        <option key={opt.weeks} value={opt.weeks}>
                          {opt.label}
                        </option>
                      ))}
                    </select>
                    <div className="seg-group" title="切换图表或数据表">
                      <button className={`seg-btn ${skuChartView === 'chart' ? 'active' : ''}`} onClick={() => setSkuChartView('chart')}>
                        图
                      </button>
                      <button className={`seg-btn ${skuChartView === 'table' ? 'active' : ''}`} onClick={() => setSkuChartView('table')}>
                        表
                      </button>
                    </div>
                    {skuChartView === 'chart' && skuGranularity !== 'year' && (
                      <button className={`btn btn-sm ${showBand ? 'btn-soft' : ''}`} style={{ height: 28 }} onClick={() => setShowBand((b) => !b)}>
                        区间
                      </button>
                    )}
                  </div>
                </div>

                {skuChartView !== 'table' ? (
                  <>
                    <ChartLegendBar
                      unitNote={`${detail?.sku.unit || '件'} / ${skuPeriodUnit}`}
                      items={[
                        { label: '历史实绩', color: '#475569', kind: skuGranularity === 'year' ? 'bar' : 'line' },
                        { label: `${skuHorizonLabel}预测`, color: '#7c3aed', kind: skuGranularity === 'year' ? 'bar' : 'line' },
                        ...(skuGranularity !== 'year' ? [{ label: '算法基线', color: '#2563eb', kind: 'dashed' as const }] : []),
                        ...(showBand && skuGranularity !== 'year' ? [{ label: '备货区间 (P10~P90)', color: '#ddd6fe', kind: 'band' as const }] : []),
                      ]}
                    />
                    <div style={{ height: 278 }}>
                      <ResponsiveContainer width="100%" height="100%">
                        <ComposedChart data={visibleSkuChartData} margin={{ top: 22, right: 18, left: 6, bottom: 6 }}>
                          <defs>
                            <linearGradient id="skuHistGrad" x1="0" y1="0" x2="0" y2="1">
                              <stop offset="0%" stopColor="#64748b" stopOpacity={0.2} />
                              <stop offset="100%" stopColor="#64748b" stopOpacity={0.02} />
                            </linearGradient>
                          </defs>
                          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#edf2f7" />
                          {skuGranularity !== 'year' && skuForecastPoints.length > 0 && (
                            <ReferenceArea
                              x1={skuForecastPoints[0].axisLabel}
                              x2={skuForecastPoints[skuForecastPoints.length - 1].axisLabel}
                              fill="#f5f3ff"
                              fillOpacity={0.5}
                              ifOverflow="extendDomain"
                            />
                          )}
                          <XAxis
                            dataKey="axisLabel"
                            interval={skuGranularity === 'year' ? 0 : 'preserveStartEnd'}
                            minTickGap={skuGranularity === 'week' ? 22 : 16}
                            tick={{ fontSize: 11, fill: '#475569' }}
                            tickLine={false}
                            axisLine={{ stroke: '#cbd5e1' }}
                          />
                          <YAxis
                            domain={[0, (m: number) => niceAxisUpper(m)]}
                            tick={{ fontSize: 11, fill: '#475569' }}
                            tickFormatter={(v: number) => formatQtyAxis(v)}
                            tickLine={false}
                            axisLine={false}
                            width={52}
                            label={{ value: `${detail?.sku.unit || '件'}/${skuPeriodUnit}`, position: 'top', offset: 10, fontSize: 11, fill: '#64748b' }}
                          />
                          <Tooltip
                            content={({ active, payload }) => {
                              if (!active || !payload || !payload.length) return null;
                              const pt = payload[0]?.payload as BalancedChartPoint | undefined;
                              if (!pt) return null;
                              const unit = detail?.sku.unit || '件';
                              const isFc = pt.phase === 'forecast';
                              const rows = isFc
                                ? [
                                    { label: '最终生效预测', value: `${fmtNum(pt.forecast || 0, 0)} ${unit}`, color: '#7c3aed', bold: true },
                                    ...(pt.baseline != null
                                      ? [{ label: '模型基础预测', value: `${fmtNum(pt.baseline, 0)} ${unit}`, color: '#2563eb' }]
                                      : []),
                                    ...(showBand && pt.ciLower != null && pt.ciUpper != null
                                      ? [{ label: '备货区间 (P10~P90)', value: `${fmtNum(pt.ciLower, 0)} ~ ${fmtNum(pt.ciUpper, 0)} ${unit}`, color: '#a78bfa' }]
                                      : []),
                                  ]
                                : [{ label: `历史${skuPeriodUnit}实际销量`, value: `${fmtNum(pt.actual || 0, 0)} ${unit}`, color: '#475569', bold: true }];
                              const delta = pt.eventDelta || 0;
                              const footer = isFc
                                ? delta !== 0
                                  ? `事件调整净影响：${fmtSignedQty(delta, unit)}`
                                  : `本${skuPeriodUnit}无人工事件调整（与模型基线一致）`
                                : skuGranularity === 'month'
                                  ? '按标准自然月日历天数折算的实际出货量'
                                  : skuGranularity === 'year'
                                    ? '近 52 周全年实际出货累计'
                                    : '该周 7 天合计实际出货量';
                              return (
                                <ChartTooltipCard
                                  title={pt.rangeTitle}
                                  badge={isFc ? '未来预测' : '历史实绩'}
                                  badgeTone={isFc ? 'forecast' : 'history'}
                                  rows={rows}
                                  footer={footer}
                                  footerTone={isFc && delta !== 0 ? 'warn' : 'neutral'}
                                />
                              );
                            }}
                          />
                          {skuGranularity !== 'year' && skuForecastPoints.length > 0 && (
                            <ReferenceLine
                              x={skuForecastPoints[0].axisLabel}
                              stroke="#7c3aed"
                              strokeDasharray="4 4"
                              label={{ value: `${skuHorizonLabel} →`, position: 'insideTopLeft', dx: 6, fontSize: 11, fill: '#6d28d9', fontWeight: 600 }}
                            />
                          )}
                          {skuGranularity === 'year' ? (
                            <>
                              <Bar isAnimationActive={false} dataKey="actual" name="近一年实绩" fill="#64748b" radius={[8, 8, 0, 0]} maxBarSize={76}>
                                <LabelList dataKey="actual" position="top" offset={8} formatter={(v: number) => (v != null ? formatCompactQty(v) : '')} style={{ fontSize: 12, fontWeight: 700, fill: '#334155' }} />
                              </Bar>
                              <Bar isAnimationActive={false} dataKey="forecast" name="未来一年预测" fill="#7c3aed" radius={[8, 8, 0, 0]} maxBarSize={76}>
                                <LabelList dataKey="forecast" position="top" offset={8} formatter={(v: number) => (v != null ? formatCompactQty(v) : '')} style={{ fontSize: 12, fontWeight: 700, fill: '#5b21b6' }} />
                              </Bar>
                            </>
                          ) : (
                            <>
                              {showBand && (
                                <Area
                                  isAnimationActive={false}
                                  type="monotone"
                                  dataKey="band"
                                  name="备货参考区间"
                                  fill="#ddd6fe"
                                  stroke="none"
                                  fillOpacity={0.5}
                                />
                              )}
                              <Area
                                isAnimationActive={false}
                                type="monotone"
                                dataKey="actual"
                                name="历史实际销量"
                                stroke="#475569"
                                strokeWidth={2.2}
                                fill="url(#skuHistGrad)"
                                dot={skuGranularity === 'month' ? { r: 3, fill: '#475569', stroke: '#ffffff', strokeWidth: 1.2 } : false}
                                activeDot={{ r: 4.5, fill: '#334155', stroke: '#ffffff', strokeWidth: 1.5 }}
                              />
                              <Line
                                isAnimationActive={false}
                                type="monotone"
                                dataKey="baselineLine"
                                name="模型基础预测"
                                stroke="#2563eb"
                                strokeWidth={1.6}
                                strokeDasharray="5 4"
                                dot={false}
                              />
                              <Line
                                isAnimationActive={false}
                                type="monotone"
                                dataKey="forecastLine"
                                name="最终生效预测"
                                stroke="#7c3aed"
                                strokeWidth={2.6}
                                dot={(props: { cx?: number; cy?: number; payload?: BalancedChartPoint; index?: number }) => {
                                  if (props.cx == null || props.cy == null || props.payload?.phase !== 'forecast' || props.payload?.forecast == null) {
                                    return <g key={`sku-fc-empty-${props.index}`} />;
                                  }
                                  return (
                                    <circle
                                      key={`sku-fc-dot-${props.index}`}
                                      cx={props.cx}
                                      cy={props.cy}
                                      r={3.5}
                                      fill="#7c3aed"
                                      stroke="#ffffff"
                                      strokeWidth={1.5}
                                    />
                                  );
                                }}
                              />
                            </>
                          )}
                        </ComposedChart>
                      </ResponsiveContainer>
                    </div>
                  </>
                ) : (
                  <div className="tbl-wrap" style={{ maxHeight: 300, overflowY: 'auto' }}>
                    <table className="tbl">
                      <thead>
                        <tr>
                          <th>周期</th>
                          <th className="num">模型基础预测</th>
                          <th className="num">事件增减</th>
                          <th className="num">最终生效预测</th>
                          <th className="num">P10 ~ P90 备货参考</th>
                        </tr>
                      </thead>
                      <tbody>
                        {skuForecastPoints.map((w) => {
                          const unit = detail?.sku.unit || '件';
                          return (
                            <tr key={w.key}>
                              <td className="tnum" style={{ fontWeight: 600 }}>{w.rangeTitle}</td>
                              <td className="num tnum">{fmtNum(w.baseline || 0, 0)} {unit}</td>
                              <td className="num tnum" style={{ color: (w.eventDelta || 0) === 0 ? 'var(--muted)' : (w.eventDelta || 0) > 0 ? '#6d28d9' : 'var(--risk)', fontWeight: 600 }}>
                                {(w.eventDelta || 0) === 0 ? '—' : fmtSignedQty(w.eventDelta || 0, unit)}
                              </td>
                              <td className="num tnum" style={{ fontWeight: 700, color: '#4c1d95' }}>
                                {fmtNum(w.forecast || 0, 0)} {unit}
                              </td>
                              <td className="num tnum" style={{ color: 'var(--muted)' }}>
                                {w.ciLower != null && w.ciUpper != null ? `${fmtNum(w.ciLower, 0)} ~ ${fmtNum(w.ciUpper, 0)}` : '—'}
                              </td>
                            </tr>
                          );
                        })}
                      </tbody>
                    </table>
                  </div>
                )}
              </div>

              <div className="card">
                <div className="card-head">
                  <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                    业务事件调整
                    <InfoTip
                      title="事件驱动调整规则"
                      text="用自然语言告知 AI 促销、大单或断货等未来事件，AI 自动拆解为周度增量建议。算法基线保持只读不覆写，原因必填，单周变动超过 ±50% 将自动转人工审核。"
                    />
                  </h3>
                </div>
                <div style={{ display: 'flex', gap: 8, marginBottom: 10 }}>
                  <input
                    className="text-input"
                    style={{ flex: 1 }}
                    placeholder="例：双12 直播加档，预计每周增 600 件；或：核心原料缺货预计下周减 300 件"
                    value={eventText}
                    onChange={(e) => setEventText(e.target.value)}
                  />
                  <button className="btn btn-primary" onClick={() => void handleDraft()}>
                    生成周度建议
                  </button>
                </div>
                {draft && (
                  <div style={{ marginTop: 10 }}>
                    <div className="banner banner-info">
                      识别事件类型：<strong>{draft.event_type}</strong>（{draft.rationale}）· 预计 4 周净影响{' '}
                      <strong>{draft.total_delta >= 0 ? `+${draft.total_delta}` : draft.total_delta} 件</strong>
                      {draft.over_threshold_weeks > 0 && ` · 含 ${draft.over_threshold_weeks} 周超 ±50% 阈值`}
                    </div>
                    <div className="tbl-wrap" style={{ marginBottom: 10 }}>
                      <table className="tbl">
                        <thead>
                          <tr>
                            <th>周次</th>
                            <th className="num">统计基线</th>
                            <th className="num">AI 建议增减（可微调）</th>
                            <th className="num">建议后预测</th>
                            <th className="num">幅度</th>
                            <th>阈值判定</th>
                          </tr>
                        </thead>
                        <tbody>
                          {draft.weeks.map((w, idx) => (
                            <tr key={w.week_start}>
                              <td>{w.week_start} ~ {w.week_end.slice(5)}</td>
                              <td className="num">{fmtNum(w.baseline_qty)}</td>
                              <td className="num">
                                <input
                                  type="number"
                                  className="text-input tnum"
                                  style={{ width: 92, textAlign: 'right', padding: '3px 6px' }}
                                  value={w.delta_qty}
                                  onChange={(e) => {
                                    const val = Number(e.target.value) || 0;
                                    const nextWeeks = draft.weeks.map((row, rIdx) => {
                                      if (rIdx !== idx) return row;
                                      const pct = row.baseline_qty > 0 ? Math.round((val / row.baseline_qty) * 1000) / 10 : 0;
                                      return {
                                        ...row,
                                        delta_qty: val,
                                        suggested_qty: Math.max(0, row.baseline_qty + val),
                                        change_pct: pct,
                                        threshold_status: Math.abs(pct) > 50 ? '超阈值' : '阈值内',
                                      };
                                    });
                                    setDraft({
                                      ...draft,
                                      weeks: nextWeeks,
                                      total_delta: nextWeeks.reduce((s, r) => s + r.delta_qty, 0),
                                    });
                                  }}
                                />
                              </td>
                              <td className="num" style={{ fontWeight: 700 }}>{fmtNum(w.suggested_qty)}</td>
                              <td className="num">{w.change_pct >= 0 ? `+${w.change_pct}%` : `${w.change_pct}%`}</td>
                              <td>
                                <span className={`pill ${w.threshold_status === '超阈值' ? 'pill-risk' : 'pill-ok'}`}>
                                  {w.threshold_status}
                                </span>
                              </td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                    <div style={{ display: 'flex', gap: 8 }}>
                      <button className="btn btn-primary" onClick={() => void handleSubmitEvent(true)}>
                        采纳并生效（叠加至事件层）
                      </button>
                      <button className="btn btn-soft" onClick={() => void handleSubmitEvent(false)}>
                        提交待审核
                      </button>
                      <button className="btn" onClick={() => setDraft(null)}>
                        丢弃草稿
                      </button>
                    </div>
                  </div>
                )}
              </div>
            </div>

            <div className="card col-5">
              <div className="card-head">
                <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                  12 周预测构成拆解
                  <InfoTip text="将未来 12 周预测总量拆解为算法基线、有效业务因子（白名单）与已采纳事件三层，清楚交代每一份增量来源。" />
                </h3>
              </div>
              {detail && (
                <>
                  <ChartLegendBar
                    unitNote={`单位：${detail.sku.unit || '件'}`}
                    items={[
                      { label: '基线/合计', color: '#2563eb', kind: 'bar' },
                      { label: '正向拉动', color: '#10b981', kind: 'bar' },
                      { label: '负向扣减', color: '#ef4444', kind: 'bar' },
                      { label: '业务事件', color: '#6d28d9', kind: 'bar' },
                    ]}
                  />
                  <div style={{ height: 225 }}>
                    <ResponsiveContainer width="100%" height="100%">
                      <BarChart data={detail.waterfall} layout="vertical" margin={{ top: 4, left: 8, right: 56, bottom: 4 }}>
                        <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="#e2e8f0" />
                        <XAxis
                          type="number"
                          tick={{ fontSize: 11, fill: '#475569' }}
                          tickFormatter={(v: number) => formatQtyAxis(v)}
                          tickLine={false}
                          axisLine={{ stroke: '#cbd5e1' }}
                        />
                        <YAxis type="category" dataKey="name" width={82} tick={{ fontSize: 11.5, fill: '#334155' }} tickLine={false} axisLine={false} />
                        <ReferenceLine x={0} stroke="#94a3b8" />
                        <Tooltip
                          content={({ active, payload }) => {
                            if (!active || !payload || !payload.length) return null;
                            const entry = payload[0]?.payload as { name: string; value: number; kind: string } | undefined;
                            if (!entry) return null;
                            const unit = detail.sku.unit || '件';
                            const kindMap: Record<string, string> = {
                              total: '总量/基线',
                              event: '已采纳事件',
                              factor: entry.value >= 0 ? '正向因子' : '负向因子',
                            };
                            const color =
                              entry.kind === 'total'
                                ? '#2563eb'
                                : entry.kind === 'event'
                                ? '#6d28d9'
                                : entry.value < 0
                                ? '#ef4444'
                                : '#10b981';
                            return (
                              <ChartTooltipCard
                                title={entry.name}
                                badge={kindMap[entry.kind] || '贡献项'}
                                badgeTone={entry.value < 0 ? 'risk' : entry.kind === 'event' ? 'forecast' : 'ok'}
                                rows={[
                                  {
                                    label: '12 周累计贡献',
                                    value: entry.kind === 'total' ? `${fmtNum(entry.value, 0)} ${unit}` : fmtSignedQty(entry.value, unit),
                                    color,
                                    bold: true,
                                  },
                                ]}
                              />
                            );
                          }}
                        />
                        <Bar isAnimationActive={false} dataKey="value" radius={[0, 4, 4, 0]} maxBarSize={22}>
                          {detail.waterfall.map((entry, idx) => (
                            <Cell
                              key={idx}
                              fill={
                                entry.kind === 'total'
                                  ? '#2563eb'
                                  : entry.kind === 'event'
                                  ? '#6d28d9'
                                  : entry.value < 0
                                  ? '#ef4444'
                                  : '#10b981'
                              }
                            />
                          ))}
                          <LabelList
                            dataKey="value"
                            position="right"
                            formatter={(v: number) => (v != null ? formatCompactQty(v) : '')}
                            style={{ fontSize: 11, fontWeight: 600, fill: '#334155' }}
                          />
                        </Bar>
                      </BarChart>
                    </ResponsiveContainer>
                  </div>
                </>
              )}
            </div>

            <div className="card col-7">
              <div className="card-head">
                <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                  {detail?.sku.sku_name || '当前商品'} · 销售事件记录（{detail?.events.length ?? 0}）
                  <InfoTip text="记录该商品的所有促销与人工调整事件，支持直接采纳、驳回或撤销，全程留痕可追溯。" />
                </h3>
              </div>
              <div className="tbl-wrap" style={{ maxHeight: 240, overflowY: 'auto' }}>
                <table className="tbl">
                  <thead>
                    <tr>
                      <th>事件ID</th>
                      <th>类型</th>
                      <th>影响周</th>
                      <th className="num">影响合计</th>
                      <th>原因</th>
                      <th>状态</th>
                      <th>操作</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(detail?.events || []).map((ev) => (
                      <tr key={ev.event_id}>
                        <td style={{ fontWeight: 700, color: 'var(--brand)' }}>{ev.event_id}</td>
                        <td>{ev.event_type}</td>
                        <td>{ev.start_week.slice(5)} ~ {ev.end_week.slice(5)}</td>
                        <td className="num" style={{ fontWeight: 600 }}>
                          {ev.total_impact >= 0 ? `+${fmtNum(ev.total_impact)}` : fmtNum(ev.total_impact)}
                        </td>
                        <td style={{ maxWidth: 200, overflow: 'hidden', textOverflow: 'ellipsis' }} title={ev.reason}>
                          {ev.reason || '（空原因被拦截）'}
                        </td>
                        <td>
                          <span className={`pill ${ev.status === '已采纳' ? 'pill-ok' : ev.status === '待审核' ? 'pill-warn' : 'pill-risk'}`}>
                            {ev.status}
                          </span>
                        </td>
                        <td>
                          {ev.status === '待审核' && (
                            <div style={{ display: 'flex', gap: 4 }}>
                              <button className="btn btn-sm btn-primary" onClick={() => void handleEventDecision(ev.event_id, 'adopt')}>采纳</button>
                              <button className="btn btn-sm" onClick={() => void handleEventDecision(ev.event_id, 'reject')}>驳回</button>
                            </div>
                          )}
                          {ev.status === '已采纳' && (
                            <button className="btn btn-sm" onClick={() => void handleEventDecision(ev.event_id, 'revoke')}>撤销</button>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          </div>
        </>
      ) : (
        /* Tab 2: 预测编排层配置（7算子 + 剧本 + FVA 复盘 + 知识库） */
        <div className="grid-12">
          <div className="card col-12">
            <div className="card-head">
              <div>
                <h3 className="card-title">企业需求预测算子工具库（7 个可插拔算子）</h3>
                <div className="card-sub">面向不同行业与促销周期：可自由启停断货还原、外生因子入模、Global 集成与层级调和</div>
              </div>
              <button className="btn btn-primary" onClick={() => void handleRunOrchestration('', '')}>
                按当前算子执行 AI 预测编排
              </button>
            </div>

            <div style={{ overflowX: 'auto' }}>
              <table className="data-table" style={{ minWidth: 820 }}>
                <thead>
                  <tr>
                    <th style={{ width: 52 }}>顺序</th>
                    <th style={{ width: 96 }}>阶段</th>
                    <th style={{ width: 240 }}>算子名称与说明</th>
                    <th style={{ width: 88 }}>状态</th>
                    <th style={{ minWidth: 220 }}>参数配置（JSON）</th>
                    <th style={{ width: 142 }}>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {(studio?.operators || []).map((op) => (
                    <tr key={op.op_id}>
                      <td className="tnum" style={{ fontWeight: 700 }}>{op.seq_order}</td>
                      <td><span className="pill pill-neutral">{op.stage}</span></td>
                      <td>
                        <div style={{ fontWeight: 700, display: 'flex', alignItems: 'center', gap: 5, flexWrap: 'wrap' }}>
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
                        <input
                          type="text"
                          className="text-input"
                          style={{ width: '100%', minWidth: 200, fontFamily: 'monospace', fontSize: 11.5 }}
                          value={opParamDrafts[op.op_id] ?? JSON.stringify(op.params)}
                          onChange={(e) => setOpParamDrafts((prev) => ({ ...prev, [op.op_id]: e.target.value }))}
                        />
                      </td>
                      <td>
                        <div style={{ display: 'flex', gap: 6 }}>
                          <button className={`btn btn-sm ${op.is_enabled ? '' : 'btn-soft'}`} disabled={op.is_locked} onClick={() => void handleToggleOp(op)}>
                            {op.is_locked ? '硬护栏' : op.is_enabled ? '停用' : '启用'}
                          </button>
                          <button className="btn btn-sm btn-primary" onClick={() => void handleSaveOpParams(op)}>保存参数</button>
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card col-7">
            <div className="card-head">
              <div>
                <h3 className="card-title">预测剧本库 & 保存企业自定义剧本</h3>
                <div className="card-sub">一键切换旺季促销 / 日常抗噪 / 新品冷启动算子组合</div>
              </div>
            </div>
            <div className="list-stack" style={{ marginBottom: 14 }}>
              {(studio?.playbooks || []).map((pb) => (
                <div key={pb.playbook_id} className="list-item">
                  <div>
                    <div style={{ fontWeight: 700, display: 'flex', alignItems: 'center', gap: 6 }}>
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
                    套用并仿真
                  </button>
                </div>
              ))}
            </div>
            <div style={{ background: 'var(--surface-alt)', border: '1px solid var(--line-soft)', borderRadius: 10, padding: 12 }}>
              <div style={{ fontWeight: 700, fontSize: 12.5, marginBottom: 8 }}>将当前算子配置保存为新预测剧本</div>
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                <input className="text-input" style={{ width: 200, background: '#fff' }} placeholder="新剧本名称" value={newPbName} onChange={(e) => setNewPbName(e.target.value)} />
                <input className="text-input" style={{ flex: 1, minWidth: 160, background: '#fff' }} placeholder="适用场景说明" value={newPbDesc} onChange={(e) => setNewPbDesc(e.target.value)} />
                <button className="btn btn-primary" onClick={() => void handleSavePlaybook()}>保存剧本</button>
              </div>
            </div>
          </div>

          <div className="card col-5">
            <div className="card-head">
              <div>
                <h3 className="card-title">FVA 逐层预测增值复盘 & 生效知识库</h3>
                <div className="card-sub">
                  较 Naive 累计降误差 +{studio?.fva_attribution.total_fva_vs_naive ?? 0}pt · 负增值商品 {studio?.fva_attribution.negative_event_skus ?? 0} 个
                </div>
              </div>
            </div>
            <table className="data-table" style={{ marginBottom: 14, fontSize: 12 }}>
              <thead>
                <tr><th>层级</th><th className="num">WAPE</th><th className="num">FVA 增益</th><th>判定</th></tr>
              </thead>
              <tbody>
                {(studio?.fva_attribution.layers || []).map((l) => (
                  <tr key={l.layer}>
                    <td style={{ fontWeight: 600 }}>{l.layer}</td>
                    <td className="num tnum">{l.wape != null ? `${l.wape}%` : '待实绩核验'}</td>
                    <td className="num tnum">{l.wape != null ? (l.fva_gain > 0 ? `+${l.fva_gain}pt` : `${l.fva_gain}pt`) : '—'}</td>
                    <td><span className={`pill ${l.verdict.includes('负') ? 'pill-risk' : l.verdict === '正向增值' ? 'pill-ok' : 'pill-neutral'}`}>{l.verdict}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="list-stack" style={{ maxHeight: 220, overflowY: 'auto' }}>
              {(studio?.active_demand_kb_rules || []).slice(0, 6).map((r) => (
                <div key={r.rule_id} className="list-item" style={{ alignItems: 'flex-start' }}>
                  <div>
                    <div style={{ fontWeight: 700, fontSize: 12 }}>
                      <span className="pill pill-brand" style={{ marginRight: 5 }}>{r.rule_id}</span>
                      {r.description}
                    </div>
                    <div style={{ fontSize: 11, color: 'var(--muted)', marginTop: 2 }}>{r.action}</div>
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
