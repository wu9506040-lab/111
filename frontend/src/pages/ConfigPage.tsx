import { useEffect, useState } from 'react';
import { apiGet, apiPatch, apiPost, apiPut, apiUpload, exportDownloadUrl, fmtNum } from '../api/client';
import AutoSetupAndCleaningPanel from '../components/AutoSetupAndCleaningPanel';
import FactorStudioPanel from '../components/FactorStudioPanel';
import { InfoTip } from '../components/InfoTip';
import { ConnectorsPanel, OnboardingWizardModal } from '../components/Phase9Panels';
import { SlideDrawer } from '../components/SlideDrawer';
import WorkspacePreferencesPanel from '../components/WorkspacePreferencesPanel';
import { useAppContext } from '../store/AppContext';

type ConfigTab = 'enterprise' | 'llm' | 'lines' | 'constraints' | 'factors' | 'profiles' | 'data';

interface ConfigBundle {
  enterprise: {
    enterprise_name: string;
    industry_tpl: string;
    planning_mode: string;
    as_of_date: string;
    active_batch_id: string;
    active_version: string;
    active_sop_scene: string;
    active_aps_plan: string;
  };
  templates: {
    name: string;
    planning_mode: string;
    freeze_days: number;
    description: string;
    weights: Record<string, number>;
  }[];
  factories: { factory_code: string; factory_name: string; region?: string; status?: string }[];
  lines: {
    line_code: string;
    line_name: string;
    factory_code: string;
    category: string;
    std_rate: number;
    eff_ratio: number;
    net_rate: number;
    weekly_hours: number;
  }[];
  downtime_events: {
    id: number;
    line_code: string;
    down_type: string;
    start_date: string;
    end_date: string;
    impact_h: number;
    reason: string;
    is_planned: string;
  }[];
  changeover_matrix: {
    scenario: string;
    duration_min: number;
    notes?: string;
  }[];
  constraints: {
    item_name: string;
    item_type: string;
    value_num: number;
    unit?: string;
    is_enabled: number;
    is_editable: number;
    description?: string;
    impact_note?: string;
  }[];
  factors: {
    factor_name: string;
    factor_type: string;
    is_whitelisted: number;
    correlation: number | null;
    vif: number | null;
    verdict: string;
    verdict_reason: string;
    owner: string;
  }[];
  models: {
    model_name: string;
    model_type?: string;
    scenario?: string;
    backtest_wape: number | null;
    status?: string;
  }[];
  data_sources: {
    source_name: string;
    source_type: string;
    frequency?: string;
    status: string;
    last_sync?: string;
    notes?: string;
  }[];
}

interface LlmPreset {
  id: string;
  name: string;
  base_url: string;
  default_model: string;
  requires_key: boolean;
}

interface LlmConfigView {
  provider_preset: string;
  base_url: string;
  model: string;
  temperature: number;
  enabled: boolean;
  configured: boolean;
  source: string;
  has_api_key: boolean;
  api_key_masked: string;
  last_test_status: string;
  last_test_at: string;
  updated_at: string;
  presets: LlmPreset[];
}

interface ProfileItem {
  profile_id: string;
  sku_id: string;
  sku_name?: string;
  category?: string;
  main_line?: string;
  sku_status?: string;
  profile_version: number;
  batch_id: string;
  facts: Record<string, string | number | null>;
  ai_summary: string;
  manual_notes: string;
  risk_explanation: string;
  tags: string[];
  review_status: 'unseen' | 'seen' | 'verified' | 'rejected';
  human_verified: boolean;
  archive_notice: string;
  generated_by: string;
  generated_at: string;
  revisions?: {
    revision_id: string;
    field_name: string;
    old_value: string;
    new_value: string;
    actor: string;
    reason: string;
    created_at: string;
  }[];
}

interface IngestionCol {
  source_col: string;
  target_field: string;
  confidence: number;
  reason: string;
  sample: string;
}

interface IngestionPreview {
  job_id: string;
  filename: string;
  sheets: string[];
  sheet_name: string;
  header_fingerprint: string;
  recipe_matched: boolean;
  recipe_id: string;
  ai_mode: string;
  detected_table: string;
  detected_table_label: string;
  confidence: number;
  granularity: string;
  granularity_note: string;
  unit_hint: string;
  ai_rationale: string;
  auto_mapped: IngestionCol[];
  review_columns: IngestionCol[];
  all_columns: IngestionCol[];
  row_stats: {
    total_rows: number;
    clean_rows: number;
    anomaly_rows: number;
    stripped_summary_rows?: number;
    missing_required_fields: number;
  };
  exceptions: { row_no: number; sku_id: string; issues: string[]; raw_preview: Record<string, string> }[];
  canonical_tables: Record<string, { label: string; required: string[]; optional: string[] }>;
}

interface IngestionState {
  recipes: {
    recipe_id: string;
    recipe_name: string;
    target_table: string;
    granularity: string;
    hit_count: number;
    updated_at: string;
  }[];
  jobs: {
    job_id: string;
    filename: string;
    detected_table: string;
    confidence: number;
    status: string;
    ai_mode: string;
    created_at: string;
  }[];
  connector_specs: {
    connector: string;
    endpoint: string;
    tables: string[];
    auth: string;
    status: string;
  }[];
  readiness?: {
    score_pct: number;
    ready_count: number;
    total_domains: number;
    orphan_skus: number;
    advice: string;
    items: {
      table_key: string;
      label: string;
      row_count: number;
      status: string;
      unlocks: string;
    }[];
  };
}

interface EntityImpactChip {
  role: string;
  entity_type: string;
  id: string;
  label: string;
  level: string;
}

const FACT_LABELS: Record<string, string> = {
  history_weeks: '有效历史周数',
  avg_weekly_sales: '周均实绩',
  sales_cv: '销量变异系数(CV)',
  zero_week_share: '零销量周占比',
  stockout_weeks: '严重断货周数',
  selected_model: '优选模型',
  backtest_wape_baseline: '基线历史误差(%)',
  backtest_wape_with_events: '含事件预测误差(%)',
  fva: '人工调整提准贡献',
  adopted_event_count: '已采纳事件数',
  inventory_coverage_weeks: '成品库存覆盖周',
  forecast_12w_total: '未来12周预测合计',
};

const STATUS_META: Record<string, { label: string; cls: string }> = {
  unseen: { label: '待审阅', cls: 'pill-warn' },
  seen: { label: '已查阅', cls: 'pill-brand' },
  verified: { label: '已确认', cls: 'pill-ok' },
  rejected: { label: '已驳回', cls: 'pill-risk' },
};

export default function ConfigPage({ embedded = false }: { embedded?: boolean }) {
  const { factory, version, refreshTick, refreshAll, askAiWith } = useAppContext();
  const [tab, setTab] = useState<ConfigTab>('enterprise');
  const [wizardOpen, setWizardOpen] = useState(false);
  const [bundle, setBundle] = useState<ConfigBundle | null>(null);
  const [profiles, setProfiles] = useState<ProfileItem[]>([]);
  const [profileFilter, setProfileFilter] = useState<string>('all');
  const [activeProfile, setActiveProfile] = useState<ProfileItem | null>(null);
  const [activeImpactChain, setActiveImpactChain] = useState<EntityImpactChip[]>([]);
  const [editNotes, setEditNotes] = useState('');
  const [editRisk, setEditRisk] = useState('');
  const [editTags, setEditTags] = useState('');
  const [editReason, setEditReason] = useState('');

  // LLM 可视化配置状态
  const [llmView, setLlmView] = useState<LlmConfigView | null>(null);
  const [llmPreset, setLlmPreset] = useState('deepseek');
  const [llmBaseUrl, setLlmBaseUrl] = useState('');
  const [llmModel, setLlmModel] = useState('');
  const [llmKey, setLlmKey] = useState('');
  const [llmTemp, setLlmTemp] = useState('0.1');
  const [llmEnabled, setLlmEnabled] = useState(true);
  const [testingLlm, setTestingLlm] = useState(false);

  // AI 异构数据接入 Harness 状态
  const [ingState, setIngState] = useState<IngestionState | null>(null);
  const [ingFile, setIngFile] = useState<File | null>(null);
  const [ingPreview, setIngPreview] = useState<IngestionPreview | null>(null);
  const [ingTable, setIngTable] = useState('sales_history');
  const [ingGranularity, setIngGranularity] = useState('weekly');
  const [ingMultiplier, setIngMultiplier] = useState('1');
  const [ingMapping, setIngMapping] = useState<Record<string, string>>({});
  const [ingSaveRecipe, setIngSaveRecipe] = useState(true);
  const [ingRecipeName, setIngRecipeName] = useState('');

  const [changeoverEdits, setChangeoverEdits] = useState<Record<string, string>>({});
  const [constraintEdits, setConstraintEdits] = useState<Record<string, string>>({});
  const [uploading, setUploading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err' | 'info'; text: string } | null>(null);

  const loadAll = async () => {
    try {
      const [b, pList, llm, ing] = await Promise.all([
        apiGet<ConfigBundle>('/config/bundle'),
        apiGet<ProfileItem[]>('/profiles', profileFilter === 'all' ? undefined : { review_status: profileFilter }),
        apiGet<LlmConfigView>('/config/llm'),
        apiGet<IngestionState>('/ingestion/state'),
      ]);
      setBundle(b);
      setProfiles(pList);
      setLlmView(llm);
      setLlmPreset(llm.provider_preset || 'deepseek');
      setLlmBaseUrl(llm.base_url || '');
      setLlmModel(llm.model || '');
      setLlmKey(llm.api_key_masked || '');
      setLlmTemp(String(llm.temperature ?? 0.1));
      setLlmEnabled(llm.enabled);
      setIngState(ing);

      const coMap: Record<string, string> = {};
      b.changeover_matrix.forEach((c) => {
        coMap[c.scenario] = String(c.duration_min);
      });
      setChangeoverEdits(coMap);
      const csMap: Record<string, string> = {};
      b.constraints.forEach((c) => {
        csMap[c.item_name] = String(c.value_num);
      });
      setConstraintEdits(csMap);
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    }
  };

  useEffect(() => {
    void loadAll();
  }, [refreshTick, profileFilter]);

  const openProfileDetail = async (skuId: string) => {
    try {
      const [detail, g] = await Promise.all([
        apiGet<ProfileItem>(`/profiles/${encodeURIComponent(skuId)}`),
        apiGet<{ impact_chain: EntityImpactChip[] }>(`/graph/sku/${encodeURIComponent(skuId)}`).catch(() => ({
          impact_chain: [],
        })),
      ]);
      setActiveProfile(detail);
      setActiveImpactChain(g.impact_chain || []);
      setEditNotes(detail.manual_notes || '');
      setEditRisk(detail.risk_explanation || '');
      setEditTags((detail.tags || []).join('，'));
      setEditReason('');
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    }
  };

  const handleAiEnrichProfile = async () => {
    if (!activeProfile) return;
    setBusy(true);
    setBanner(null);
    try {
      const updated = await apiPost<ProfileItem & { ai_mode?: string }>(
        `/profiles/${encodeURIComponent(activeProfile.sku_id)}/ai-enrich`,
        {}
      );
      setActiveProfile(updated);
      setEditRisk(updated.risk_explanation || '');
      setEditTags((updated.tags || []).join('，'));
      setBanner({
        type: 'ok',
        text: `已为 ${activeProfile.sku_id} 生成新版 AI 深度画像 v${updated.profile_version}（模式：${updated.ai_mode || updated.generated_by}），已吸收中台关系与历史人工修订`,
      });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const saveProfile = async (nextStatus?: 'unseen' | 'seen' | 'verified' | 'rejected') => {
    if (!activeProfile) return;
    setBusy(true);
    setBanner(null);
    try {
      const tags = editTags
        .split(/[,，\s]+/)
        .map((s) => s.trim())
        .filter(Boolean);
      const updated = await apiPatch<ProfileItem>(`/profiles/${encodeURIComponent(activeProfile.sku_id)}`, {
        review_status: nextStatus || activeProfile.review_status,
        manual_notes: editNotes,
        risk_explanation: editRisk,
        tags,
        actor: '计划员',
        reason: editReason.trim() || (nextStatus ? `人工更新状态为 ${nextStatus}` : '人工修订档案备注与风险说明'),
      });
      setActiveProfile(updated);
      setBanner({ type: 'ok', text: `SKU ${activeProfile.sku_id} 档案已保存并写入修订知识源` });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleRegenerateProfiles = async () => {
    setBusy(true);
    setBanner(null);
    try {
      const res = await apiPost<{ batch_id: string; generated_profiles: number }>('/profiles/generate', {});
      setBanner({ type: 'ok', text: `已按批次 ${res.batch_id} 生成新版本画像 ${res.generated_profiles} 份（历史版本保留）` });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleSelectLlmPreset = (presetId: string) => {
    setLlmPreset(presetId);
    const found = llmView?.presets.find((p) => p.id === presetId);
    if (found && presetId !== 'custom') {
      setLlmBaseUrl(found.base_url);
      setLlmModel(found.default_model);
    }
  };

  const handleSaveLlm = async () => {
    setBusy(true);
    setBanner(null);
    try {
      const res = await apiPut<LlmConfigView>('/config/llm', {
        provider_preset: llmPreset,
        base_url: llmBaseUrl,
        api_key: llmKey,
        model: llmModel,
        temperature: Number(llmTemp) || 0.1,
        enabled: llmEnabled,
        actor: '管理员',
      });
      setLlmView(res);
      setBanner({
        type: 'ok',
        text: res.configured
          ? `AI 模型配置已生效（${res.model}），全链路 Agent Harness 与画像/接入编排已切换至真实 LLM`
          : '配置已保存（未启用或未填 Key，当前保持本地工具编排降级模式）',
      });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleTestLlm = async () => {
    setTestingLlm(true);
    setBanner(null);
    try {
      const res = await apiPost<{ ok: boolean; latency_ms: number; reply_preview?: string; error?: string }>(
        '/config/llm/test',
        { provider_preset: llmPreset, base_url: llmBaseUrl, api_key: llmKey, model: llmModel }
      );
      if (res.ok) {
        setBanner({ type: 'ok', text: `连通性测试成功（耗时 ${res.latency_ms}ms · 模型回复：${res.reply_preview || 'OK'}）` });
      } else {
        setBanner({ type: 'err', text: res.error || '连通性测试失败' });
      }
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setTestingLlm(false);
    }
  };

  const handleIngestionPreview = async (file: File | null, sheetName?: string) => {
    if (!file) return;
    setIngFile(file);
    setUploading(true);
    setBanner(null);
    try {
      const url = sheetName ? `/ingestion/preview?sheet_name=${encodeURIComponent(sheetName)}` : '/ingestion/preview';
      const res = await apiUpload<IngestionPreview>(url, file);
      setIngPreview(res);
      setIngTable(res.detected_table);
      setIngGranularity(res.granularity);
      setIngMultiplier('1');
      const mapObj: Record<string, string> = {};
      res.all_columns.forEach((c) => {
        mapObj[c.source_col] = c.target_field;
      });
      setIngMapping(mapObj);
      setIngRecipeName(`${file.name.replace(/\.[^.]+$/, '')}${res.sheets.length > 1 ? `-${res.sheet_name}` : ''} 接入配方`);
      const sumMsg = res.row_stats.stripped_summary_rows ? `、自动剥离合计行 ${res.row_stats.stripped_summary_rows} 条` : '';
      setBanner({
        type: 'info',
        text: `AI 探查完成（${res.ai_mode}）：识别为「${res.detected_table_label}」，高置信自动映射 ${res.auto_mapped.length} 列，需人工复核 ${res.review_columns.length} 列、异常行 ${res.row_stats.anomaly_rows} 条${sumMsg}`,
      });
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setUploading(false);
    }
  };

  const handleIngestionCommit = async () => {
    if (!ingPreview) return;
    setBusy(true);
    setBanner(null);
    try {
      const res = await apiPost<{
        batch_id: string;
        target_table: string;
        inserted_rows: number;
        updated_rows?: number;
        skipped_rows: number;
        stripped_summary_rows?: number;
        saved_recipe_id: string;
        refreshed_profiles: number;
      }>('/ingestion/commit', {
        job_id: ingPreview.job_id,
        target_table: ingTable,
        column_mapping: ingMapping,
        granularity: ingGranularity,
        unit_multiplier: Number(ingMultiplier) || 1.0,
        skip_anomalies: true,
        save_recipe: ingSaveRecipe,
        recipe_name: ingRecipeName,
        actor: '计划员',
      });
      setIngPreview(null);
      setBanner({
        type: 'ok',
        text: `已正式写入中台表 ${res.target_table}（批次 ${res.batch_id}）：新增 ${res.inserted_rows} 条 / 幂等覆盖 ${res.updated_rows || 0} 条 / 跳过异常 ${res.skipped_rows} 条 / 剥离合计 ${res.stripped_summary_rows || 0} 条、沉淀配方 ${res.saved_recipe_id || '无'}，并刷新 ${res.refreshed_profiles} 份画像`,
      });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleApplyTemplate = async (tplName: string) => {
    setBusy(true);
    setBanner(null);
    try {
      await apiPost('/config/template', { template_name: tplName, actor: '管理员' });
      setBanner({ type: 'ok', text: `已切换行业模板为「${tplName}」，权重与冻结期默认值已联动更新` });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  const handleSaveChangeover = async (scenario: string) => {
    const val = Number(changeoverEdits[scenario]);
    if (Number.isNaN(val) || val < 0) {
      setBanner({ type: 'err', text: '换线时长必须为非负数字' });
      return;
    }
    try {
      await apiPut('/config/changeover', { scenario, duration_min: val, actor: '工艺工程师' });
      setBanner({ type: 'ok', text: `换线场景「${scenario}」已更新为 ${val} 分钟` });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    }
  };

  const handleSaveConstraint = async (itemName: string, isEnabled: boolean) => {
    const val = Number(constraintEdits[itemName]);
    try {
      await apiPut('/config/constraints', {
        item_name: itemName,
        value_num: Number.isNaN(val) ? undefined : val,
        is_enabled: isEnabled,
        actor: '计划员',
      });
      setBanner({ type: 'ok', text: `约束「${itemName}」已更新并留存审计日志` });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    }
  };

  const handleResetSeed = async () => {
    setBusy(true);
    setBanner(null);
    try {
      const res = await apiPost<{ generated_profiles: number }>('/ops/import/seed', {});
      setBanner({ type: 'ok', text: `已重新导入标准 8 份业务数据并重建 ${res.generated_profiles} 份初始 SKU 画像` });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setBusy(false);
    }
  };

  if (!bundle) {
    return <div className="card">正在加载企业配置与中台数据...</div>;
  }

  const targetFieldOptions = ingPreview?.canonical_tables[ingTable]
    ? [...ingPreview.canonical_tables[ingTable].required, ...ingPreview.canonical_tables[ingTable].optional]
    : [];

  return (
    <div>
      {!embedded && (
        <div className="page-head">
          <div>
            <h1 style={{ display: 'flex', alignItems: 'center' }}>
              数据中台与系统配置
              <InfoTip
                title="数据中台与配置中心"
                text="集中管理企业制度文档自动解析、异构表格智能接入、12 步数据清洗、商品档案、产线与加班成本约束及大模型连接。"
              />
            </h1>
          </div>
          <button className="btn btn-primary btn-sm" onClick={() => setWizardOpen(true)}>
            初始化向导
          </button>
        </div>
      )}
      {embedded && (
        <div className="gov-embedded-bar">
          <span>参数与规则配置：偏好开关、清洗、数据接入、产线约束、模型服务</span>
          <button className="btn btn-primary btn-sm" onClick={() => setWizardOpen(true)}>
            初始化向导
          </button>
        </div>
      )}
      <OnboardingWizardModal open={wizardOpen} onClose={() => setWizardOpen(false)} />

      {banner && <div className={`banner banner-${banner.type}`}>{banner.text}</div>}

      {/* 4 大清晰主分组 Tab（永不折行），内部子视图按需切换 */}
      <div className="tabs">
        {[
          { key: 'enterprise', label: '① 偏好开关、规则与清洗', active: tab === 'enterprise' },
          { key: 'data', label: `② 数据导入与商品档案 (${profiles.length})`, active: tab === 'data' || tab === 'profiles' },
          { key: 'lines', label: '③ 产线工艺、约束与因子', active: tab === 'lines' || tab === 'constraints' || tab === 'factors' },
          { key: 'llm', label: `④ 模型服务与系统集成${llmView?.configured ? ' ●' : ''}`, active: tab === 'llm' },
        ].map((g) => (
          <button key={g.key} className={`tab-btn ${g.active ? 'active' : ''}`} onClick={() => setTab(g.key as ConfigTab)}>
            {g.label}
          </button>
        ))}
      </div>

      {(tab === 'data' || tab === 'profiles') && (
        <div style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
          <button className={`btn btn-sm ${tab === 'data' ? 'btn-primary' : ''}`} onClick={() => setTab('data')}>
            表格导入与报表导出
          </button>
          <button className={`btn btn-sm ${tab === 'profiles' ? 'btn-primary' : ''}`} onClick={() => setTab('profiles')}>
            商品画像档案室 ({profiles.length})
          </button>
        </div>
      )}

      {(tab === 'lines' || tab === 'constraints' || tab === 'factors') && (
        <div style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
          <button className={`btn btn-sm ${tab === 'lines' ? 'btn-primary' : ''}`} onClick={() => setTab('lines')}>
            产线日历与换线矩阵
          </button>
          <button className={`btn btn-sm ${tab === 'constraints' ? 'btn-primary' : ''}`} onClick={() => setTab('constraints')}>
            加班上限、成本与计划约束
          </button>
          <button className={`btn btn-sm ${tab === 'factors' ? 'btn-primary' : ''}`} onClick={() => setTab('factors')}>
            预测影响因子与模型池
          </button>
        </div>
      )}

      {tab === 'enterprise' && (
        <div>
          <WorkspacePreferencesPanel />
          <div
            className="card"
            style={{
              marginBottom: 14,
              borderColor: '#d1fae5',
              background: 'linear-gradient(90deg,#f0fdf4 0%,#ffffff 100%)',
              padding: '10px 14px',
            }}
          >
            <div style={{ display: 'flex', alignItems: 'center', gap: 10, flexWrap: 'wrap', fontSize: 12.5 }}>
              <span className="pill pill-ok">新企业 3 步快速初始化</span>
              <span>① 上传企业制度/规则文档，AI 自动配置清洗、因子、预测与排产参数</span>
              <span style={{ color: 'var(--faint)' }}>→</span>
              <span>② 在「数据接入与商品档案」导入业务表格</span>
              <span style={{ color: 'var(--faint)' }}>→</span>
              <span>③ 在「计划指挥与拍板台」一键或定时运行全链路计划</span>
            </div>
          </div>
          <div style={{ marginBottom: 16 }}>
            <AutoSetupAndCleaningPanel />
          </div>
          <div className="grid-12">
          <div className="card col-5">
            <div className="card-head">
              <h3 className="card-title">当前企业档案（本地单企业部署模式）</h3>
              <span className="pill pill-brand">{bundle.enterprise.industry_tpl}</span>
            </div>
            <div className="list-stack">
              <div className="list-item">
                <span>企业主体</span>
                <strong>{bundle.enterprise.enterprise_name}</strong>
              </div>
              <div className="list-item">
                <span>计划模式</span>
                <strong>{bundle.enterprise.planning_mode}</strong>
              </div>
              <div className="list-item">
                <span>基准数据日期</span>
                <strong className="tnum">{bundle.enterprise.as_of_date}</strong>
              </div>
              <div className="list-item">
                <span>生效批次 / 预测版本</span>
                <strong className="tnum">
                  {bundle.enterprise.active_batch_id} / {bundle.enterprise.active_version}
                </strong>
              </div>
              <div className="list-item">
                <span>当前 S&amp;OP / APS 方案</span>
                <strong>
                  {bundle.enterprise.active_sop_scene} / {bundle.enterprise.active_aps_plan}
                </strong>
              </div>
            </div>
          </div>

          <div className="card col-7">
            <div className="card-head">
              <div>
                <h3 className="card-title">行业模板一键切换</h3>
                <div className="card-sub">联动调整计划模式、默认冻结天数与排产目标权重</div>
              </div>
            </div>
            <div className="grid-12">
              {bundle.templates.map((tpl) => {
                const isCurrent = bundle.enterprise.industry_tpl === tpl.name;
                return (
                  <div
                    key={tpl.name}
                    className="col-6"
                    style={{
                      border: `1px solid ${isCurrent ? 'var(--brand)' : 'var(--line)'}`,
                      borderRadius: 10,
                      padding: 13,
                      background: isCurrent ? 'var(--brand-soft)' : '#fff',
                    }}
                  >
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
                      <strong style={{ fontSize: 13.5, color: 'var(--ink)' }}>{tpl.name}</strong>
                      <span className={`pill ${isCurrent ? 'pill-brand' : 'pill-neutral'}`}>冻结 {tpl.freeze_days} 天</span>
                    </div>
                    <div style={{ fontSize: 12, color: 'var(--muted)', marginBottom: 8 }}>{tpl.description}</div>
                    <button
                      className={`btn btn-sm ${isCurrent ? '' : 'btn-primary'}`}
                      disabled={busy || isCurrent}
                      onClick={() => void handleApplyTemplate(tpl.name)}
                    >
                      {isCurrent ? '当前生效' : '套用此模板'}
                    </button>
                  </div>
                );
              })}
            </div>
          </div>
          </div>
        </div>
      )}

      {tab === 'llm' && llmView && (
        <div className="grid-12">
          <div className="card col-7">
            <div className="card-head">
              <div>
                <h3 className="card-title">OpenAI 兼容大模型接入配置</h3>
                <div className="card-sub">
                  配置生效后将同时驱动：右侧 Agent Harness 对话、AI 异构表映射、事件语义拆解、画像深度撰写与规则提炼；未配 Key 时自动降级本地工具编排
                </div>
              </div>
              <span className={`pill ${llmView.configured ? 'pill-ok' : 'pill-warn'}`}>
                {llmView.configured ? `已启用 (${llmView.model})` : '离线降级模式'}
              </span>
            </div>

            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 14 }}>
              {llmView.presets.map((p) => (
                <button
                  key={p.id}
                  className={`btn btn-sm ${llmPreset === p.id ? 'btn-primary' : ''}`}
                  onClick={() => handleSelectLlmPreset(p.id)}
                >
                  {p.name}
                </button>
              ))}
            </div>

            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              <div>
                <label style={{ fontSize: 12, fontWeight: 600, display: 'block', marginBottom: 4 }}>API Base URL</label>
                <input
                  className="text-input"
                  style={{ width: '100%' }}
                  placeholder="例如 https://api.deepseek.com/v1 或 http://127.0.0.1:11434/v1"
                  value={llmBaseUrl}
                  onChange={(e) => setLlmBaseUrl(e.target.value)}
                />
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: '2fr 1fr', gap: 10 }}>
                <div>
                  <label style={{ fontSize: 12, fontWeight: 600, display: 'block', marginBottom: 4 }}>模型名称 (Model)</label>
                  <input
                    className="text-input"
                    style={{ width: '100%' }}
                    placeholder="如 deepseek-chat / qwen-plus / qwen2.5:14b"
                    value={llmModel}
                    onChange={(e) => setLlmModel(e.target.value)}
                  />
                </div>
                <div>
                  <label style={{ fontSize: 12, fontWeight: 600, display: 'block', marginBottom: 4 }}>温度 (Temperature)</label>
                  <input
                    type="number"
                    step="0.05"
                    min="0"
                    max="1"
                    className="text-input"
                    style={{ width: '100%' }}
                    value={llmTemp}
                    onChange={(e) => setLlmTemp(e.target.value)}
                  />
                </div>
              </div>
              <div>
                <label style={{ fontSize: 12, fontWeight: 600, display: 'block', marginBottom: 4 }}>
                  API Key（本地 Ollama 无需填写；留空或保留掩码则保持已存密钥不变）
                </label>
                <input
                  type="password"
                  className="text-input"
                  style={{ width: '100%' }}
                  placeholder={llmView.has_api_key ? `已存密钥：${llmView.api_key_masked}` : '输入 sk-...'}
                  value={llmKey}
                  onChange={(e) => setLlmKey(e.target.value)}
                />
              </div>
              <label style={{ display: 'flex', alignItems: 'center', gap: 8, fontSize: 12.5, cursor: 'pointer' }}>
                <input type="checkbox" checked={llmEnabled} onChange={(e) => setLlmEnabled(e.target.checked)} />
                启用外部大模型编排（关闭则强制走本地确定性工具编排）
              </label>

              <div style={{ display: 'flex', gap: 8, marginTop: 4 }}>
                <button className="btn btn-primary" disabled={busy} onClick={() => void handleSaveLlm()}>
                  {busy ? '保存中...' : '保存并立即生效'}
                </button>
                <button className="btn btn-soft" disabled={testingLlm} onClick={() => void handleTestLlm()}>
                  {testingLlm ? '测试连接中...' : '测试连通性'}
                </button>
              </div>
            </div>
          </div>

          <div className="card col-5">
            <div className="card-head">
              <h3 className="card-title">当前 AI 编排底座状态</h3>
            </div>
            <div className="list-stack">
              <div className="list-item">
                <span>配置来源</span>
                <strong>{llmView.source === 'db' ? '界面本地配置' : llmView.source === 'env' ? '.env 环境变量' : '未配置'}</strong>
              </div>
              <div className="list-item">
                <span>最近测试结果</span>
                <strong>{llmView.last_test_status || '尚未测试'}</strong>
              </div>
              <div className="list-item">
                <span>白名单工具箱规模</span>
                <strong>14 个受控只读/推演/草案工具</strong>
              </div>
              <div className="list-item">
                <span>安全与防幻觉底线</span>
                <span className="pill pill-ok">强制生效</span>
              </div>
            </div>
            <div style={{ marginTop: 12, fontSize: 12, color: 'var(--muted)', lineHeight: 1.65 }}>
              说明：所有数学核算（销量预测、产销缺口、有限产能排程与物料齐套）均由确定性引擎精确计算；大模型仅负责数据映射、语义理解、文字解释与待确认方案草案生成，严禁静默修改任何生产数据。
            </div>
          </div>
        </div>
      )}

      {tab === 'data' && (
        <div className="grid-12">
          <div className="col-12">
            <ConnectorsPanel />
          </div>
          {ingState?.readiness && (
            <div className="card col-12">
              <div className="card-head">
                <div>
                  <h3 className="card-title">
                    数据中台 6 域完备度体检（{ingState.readiness.ready_count}/{ingState.readiness.total_domains} 域就绪 ·{' '}
                    {ingState.readiness.score_pct}%）
                  </h3>
                  <div className="card-sub">{ingState.readiness.advice}</div>
                </div>
                <span className={`pill ${ingState.readiness.score_pct >= 100 ? 'pill-ok' : 'pill-warn'}`}>
                  {ingState.readiness.score_pct >= 100 ? '全链路已解锁' : '待补齐数据域'}
                </span>
              </div>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 8 }}>
                {ingState.readiness.items.map((it) => (
                  <div key={it.table_key} className="list-item" style={{ padding: '8px 10px' }}>
                    <div style={{ minWidth: 0 }}>
                      <div style={{ fontWeight: 700, fontSize: 12.5, color: 'var(--ink)' }}>{it.label}</div>
                      <div style={{ fontSize: 11, color: 'var(--muted)' }}>{it.unlocks}</div>
                    </div>
                    <div style={{ textAlign: 'right', flex: 'none' }}>
                      <span
                        className={`pill ${
                          it.status === '就绪' ? 'pill-ok' : it.status === '偏少' ? 'pill-warn' : 'pill-risk'
                        }`}
                      >
                        {it.status} ({it.row_count})
                      </span>
                    </div>
                  </div>
                ))}
              </div>
            </div>
          )}

          <div className="card col-12">
            <div className="card-head">
              <div>
                <h3 className="card-title">AI 异构数据接入 Harness（杂乱企业表格 → 统一数据中台）</h3>
                <div className="card-sub">
                  上传任意怪列名、日度/周度混合的 CSV 或 Excel：AI 自动识别目标中台表与粒度，高置信字段自动折叠放行，仅需人工复核低置信/异常例外，确认一次即可沉淀配方下次自动跑通
                </div>
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <button className="btn btn-sm" disabled={busy} onClick={() => void handleResetSeed()}>
                  重置标准 8 表数据
                </button>
              </div>
            </div>

            <div
              style={{
                border: '1.5px dashed #93c5fd',
                borderRadius: 10,
                padding: '14px 16px',
                background: '#f8fbff',
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'space-between',
                gap: 12,
                flexWrap: 'wrap',
              }}
            >
              <div>
                <strong style={{ color: 'var(--ink)' }}>第 1 步：上传任意企业原始表（.csv / .xlsx）</strong>
                <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 2 }}>
                  自动支持：历史销量（含日度自动转周度）、SKU 主数据、成品库存、BOM 清单、生产工单
                </div>
              </div>
              <input
                type="file"
                accept=".csv,.xlsx,.xlsm"
                disabled={uploading}
                onChange={(e) => void handleIngestionPreview(e.target.files?.[0] || null)}
              />
            </div>

            {ingPreview && (
              <div style={{ marginTop: 14, border: '1px solid var(--line)', borderRadius: 10, padding: 14, background: '#fff' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', marginBottom: 10 }}>
                  <span className="pill pill-brand">任务 {ingPreview.job_id}</span>
                  <span className="pill pill-violet">AI 模式：{ingPreview.ai_mode}</span>
                  {ingPreview.recipe_matched && <span className="pill pill-ok">命中企业历史配方 {ingPreview.recipe_id}</span>}
                  {ingPreview.sheets.length > 1 && ingFile && (
                    <select
                      className="ctx-select"
                      value={ingPreview.sheet_name}
                      onChange={(e) => void handleIngestionPreview(ingFile, e.target.value)}
                    >
                      {ingPreview.sheets.map((sh) => (
                        <option key={sh} value={sh}>
                          工作表：{sh}
                        </option>
                      ))}
                    </select>
                  )}
                  <span className="pill pill-neutral">
                    总行数 {ingPreview.row_stats.total_rows} · 干净行 {ingPreview.row_stats.clean_rows} · 例外异常行{' '}
                    {ingPreview.row_stats.anomaly_rows}
                    {ingPreview.row_stats.stripped_summary_rows ? ` · 自动剥离合计 ${ingPreview.row_stats.stripped_summary_rows}` : ''}
                  </span>
                </div>

                <div className="banner banner-info" style={{ marginBottom: 12 }}>
                  <strong>AI 白盒诊断：</strong>
                  {ingPreview.ai_rationale}
                  {ingPreview.unit_hint && <div>⚠ 单位提示：{ingPreview.unit_hint}</div>}
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, minmax(0, 1fr))', gap: 10, marginBottom: 12 }}>
                  <div>
                    <label style={{ fontSize: 11.5, fontWeight: 600, display: 'block', marginBottom: 4 }}>目标中台表</label>
                    <select className="ctx-select" style={{ width: '100%' }} value={ingTable} onChange={(e) => setIngTable(e.target.value)}>
                      {Object.entries(ingPreview.canonical_tables).map(([k, v]) => (
                        <option key={k} value={k}>
                          {v.label}
                        </option>
                      ))}
                    </select>
                  </div>
                  <div>
                    <label style={{ fontSize: 11.5, fontWeight: 600, display: 'block', marginBottom: 4 }}>时间粒度转换</label>
                    <select
                      className="ctx-select"
                      style={{ width: '100%' }}
                      value={ingGranularity}
                      onChange={(e) => setIngGranularity(e.target.value)}
                    >
                      <option value="weekly">周度直接入库</option>
                      <option value="daily">日度自动按周一聚合为周度</option>
                      <option value="monthly">月度按月首周入库</option>
                    </select>
                  </div>
                  <div>
                    <label style={{ fontSize: 11.5, fontWeight: 600, display: 'block', marginBottom: 4 }}>数量单位换算系数</label>
                    <input
                      type="number"
                      step="0.1"
                      className="text-input"
                      style={{ width: '100%' }}
                      value={ingMultiplier}
                      onChange={(e) => setIngMultiplier(e.target.value)}
                    />
                  </div>
                  <div>
                    <label style={{ fontSize: 11.5, fontWeight: 600, display: 'block', marginBottom: 4 }}>沉淀企业配方名称</label>
                    <input
                      className="text-input"
                      style={{ width: '100%' }}
                      value={ingRecipeName}
                      onChange={(e) => setIngRecipeName(e.target.value)}
                    />
                  </div>
                </div>

                {/* 高置信字段默认折叠，减少人工疲劳 */}
                <details style={{ marginBottom: 10, padding: '8px 10px', background: '#ecfdf5', borderRadius: 8, border: '1px solid #a7f3d0' }}>
                  <summary style={{ cursor: 'pointer', fontWeight: 600, color: '#065f46', fontSize: 12.5 }}>
                    ✓ 已自动高置信映射 {ingPreview.auto_mapped.length} 列（置信度 ≥ 85%，默认折叠免逐一核对，点击可展开）
                  </summary>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8 }}>
                    {ingPreview.auto_mapped.map((c) => (
                      <span key={c.source_col} className="pill pill-ok">
                        {c.source_col} → {c.target_field} ({Math.round(c.confidence * 100)}%)
                      </span>
                    ))}
                  </div>
                </details>

                {/* 仅高亮低置信度 / 未映射列 */}
                {ingPreview.review_columns.length > 0 && (
                  <div style={{ marginBottom: 12 }}>
                    <div style={{ fontSize: 12.5, fontWeight: 700, color: '#b45309', marginBottom: 6 }}>
                      需人工复核的低置信/未映射列 ({ingPreview.review_columns.length})
                    </div>
                    <div className="tbl-wrap">
                      <table className="tbl">
                        <thead>
                          <tr>
                            <th>原始列名</th>
                            <th>首行样本</th>
                            <th>映射到标准字段</th>
                            <th>AI 推断理由</th>
                          </tr>
                        </thead>
                        <tbody>
                          {ingPreview.review_columns.map((c) => (
                            <tr key={c.source_col}>
                              <td style={{ fontWeight: 700 }}>{c.source_col}</td>
                              <td className="tnum">{c.sample || '—'}</td>
                              <td>
                                <select
                                  className="ctx-select"
                                  value={ingMapping[c.source_col] || ''}
                                  onChange={(e) => setIngMapping((prev) => ({ ...prev, [c.source_col]: e.target.value }))}
                                >
                                  <option value="">（忽略此列）</option>
                                  {targetFieldOptions.map((tf) => (
                                    <option key={tf} value={tf}>
                                      {tf}
                                    </option>
                                  ))}
                                </select>
                              </td>
                              <td style={{ color: 'var(--muted)' }}>{c.reason}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                {/* 仅展示异常行例外清单 */}
                {ingPreview.exceptions.length > 0 && (
                  <div style={{ marginBottom: 12 }}>
                    <div style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--risk)', marginBottom: 6 }}>
                      行级例外异常清单（共 {ingPreview.row_stats.anomaly_rows} 条，入库时将自动按 KB 规则拦截/跳过异常）
                    </div>
                    <div className="tbl-wrap" style={{ maxHeight: 170, overflowY: 'auto' }}>
                      <table className="tbl">
                        <thead>
                          <tr>
                            <th>行号</th>
                            <th>SKU</th>
                            <th>检测到的异常</th>
                          </tr>
                        </thead>
                        <tbody>
                          {ingPreview.exceptions.map((ex) => (
                            <tr key={ex.row_no}>
                              <td className="tnum">第 {ex.row_no} 行</td>
                              <td style={{ fontWeight: 600 }}>{ex.sku_id}</td>
                              <td style={{ color: 'var(--risk)', whiteSpace: 'normal' }}>{ex.issues.join('；')}</td>
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </div>
                )}

                <div style={{ display: 'flex', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
                  <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12.5 }}>
                    <input type="checkbox" checked={ingSaveRecipe} onChange={(e) => setIngSaveRecipe(e.target.checked)} />
                    沉淀为企业表头指纹配方（下次同格式表格自动映射）
                  </label>
                  <button className="btn btn-primary" disabled={busy} onClick={() => void handleIngestionCommit()}>
                    {busy ? '写入中台中...' : '第 2 步：确认写入数据中台并刷新画像'}
                  </button>
                  <button className="btn btn-sm" onClick={() => setIngPreview(null)}>
                    取消
                  </button>
                </div>
              </div>
            )}
          </div>

          <div className="card col-6">
            <div className="card-head">
              <h3 className="card-title">已沉淀的企业接入配方 ({ingState?.recipes.length || 0})</h3>
              <span className="card-sub">按表头指纹自动命中复用</span>
            </div>
            {!ingState?.recipes.length ? (
              <div style={{ color: 'var(--muted)', fontSize: 12.5, padding: '12px 0' }}>
                暂无自定义配方。上传并确认一次异构表格后，系统会自动按表头指纹沉淀专属接入配方。
              </div>
            ) : (
              <div className="list-stack">
                {ingState.recipes.map((r) => (
                  <div key={r.recipe_id} className="list-item">
                    <div>
                      <strong>{r.recipe_name}</strong>
                      <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>
                        目标表：{r.target_table} · 粒度：{r.granularity}
                      </div>
                    </div>
                    <span className="pill pill-ok">已复用 {r.hit_count} 次</span>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="card col-6">
            <div className="card-head">
              <div>
                <h3 className="card-title">格式化业务报表导出（Excel）</h3>
                <div className="card-sub">均由统一数据中台实时状态生成</div>
              </div>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginBottom: 14 }}>
              <a className="btn btn-soft" href={exportDownloadUrl('forecast', factory, version)} style={{ textDecoration: 'none' }}>
                ↓ 需求预测与事件表
              </a>
              <a className="btn btn-soft" href={exportDownloadUrl('sop', factory, version)} style={{ textDecoration: 'none' }}>
                ↓ S&amp;OP 产销与齐套表
              </a>
              <a className="btn btn-soft" href={exportDownloadUrl('aps', factory, version)} style={{ textDecoration: 'none' }}>
                ↓ APS 排产工单表
              </a>
              <a className="btn btn-soft" href={exportDownloadUrl('execution', factory, version)} style={{ textDecoration: 'none' }}>
                ↓ 执行报工与偏差表
              </a>
            </div>
            <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 6 }}>预留 ERP / MES API 直连规范</div>
            <div className="list-stack">
              {(ingState?.connector_specs || []).map((cs) => (
                <div key={cs.connector} className="list-item" style={{ fontSize: 11.5 }}>
                  <div>
                    <strong>{cs.connector}</strong>
                    <div style={{ color: 'var(--muted)' }}>
                      <code>{cs.endpoint}</code> · {cs.auth}
                    </div>
                  </div>
                  <span className="pill pill-brand">{cs.status}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}

      {tab === 'profiles' && (
        <div className="grid-12">
          <div className="card col-12">
            <div className="card-head">
              <div>
                <h3 className="card-title">SKU 画像档案列表（只增版本、驱动预测与冷启动编排）</h3>
                <div className="card-sub">12 项白名单确定性事实 + 人工修订知识源 + 关系中台联动（点击任意行在下方审阅详情）</div>
              </div>
              <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                <select className="ctx-select" value={profileFilter} onChange={(e) => setProfileFilter(e.target.value)}>
                  <option value="all">全部状态</option>
                  <option value="unseen">待审阅 (unseen)</option>
                  <option value="seen">已查阅 (seen)</option>
                  <option value="verified">已确认 (verified)</option>
                  <option value="rejected">已驳回 (rejected)</option>
                </select>
                <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void handleRegenerateProfiles()}>
                  批量生成新版画像
                </button>
              </div>
            </div>
            <div className="tbl-wrap" style={{ maxHeight: 300, overflowY: 'auto' }}>
              <table className="tbl">
                <thead>
                  <tr>
                    <th>商品名称</th>
                    <th>版本</th>
                    <th>状态</th>
                    <th>标签</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {profiles.map((p) => {
                    const st = STATUS_META[p.review_status] || STATUS_META.unseen;
                    return (
                      <tr
                        key={p.profile_id}
                        className={activeProfile?.sku_id === p.sku_id ? 'selected' : ''}
                        onClick={() => void openProfileDetail(p.sku_id)}
                        style={{ cursor: 'pointer' }}
                      >
                        <td style={{ fontWeight: 700 }} title={`商品编号：${p.sku_id}`}>
                          {p.sku_name || p.sku_id}
                        </td>
                        <td className="tnum">v{p.profile_version}</td>
                        <td>
                          <span className={`pill ${st.cls}`}>{st.label}</span>
                        </td>
                        <td>
                          <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                            {(p.tags || []).slice(0, 3).map((t) => (
                              <span key={t} className="pill pill-neutral">
                                {t}
                              </span>
                            ))}
                          </div>
                        </td>
                        <td>
                          <button
                            className="btn btn-sm btn-soft"
                            onClick={(e) => {
                              e.stopPropagation();
                              void openProfileDetail(p.sku_id);
                            }}
                          >
                            审阅
                          </button>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>

          <SlideDrawer
            open={Boolean(activeProfile)}
            onClose={() => setActiveProfile(null)}
            width={560}
            title={activeProfile ? `${activeProfile.sku_name || activeProfile.sku_id} · 商品档案` : '商品档案'}
            subtitle={activeProfile ? `版本 v${activeProfile.profile_version} · 编号 ${activeProfile.sku_id}` : ''}
            headerExtra={
              activeProfile && (
                <button className="btn btn-sm btn-soft" disabled={busy} onClick={() => void handleAiEnrichProfile()}>
                  重写画像
                </button>
              )
            }
          >
            {activeProfile && (
              <div>
                <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 10 }}>
                  <button
                    className="btn btn-sm"
                    onClick={() => {
                      const nm = activeProfile.sku_name || activeProfile.sku_id;
                      setActiveProfile(null);
                      askAiWith(`给 ${nm} 按画像匹配类比品并出冷启动/场景草案`);
                    }}
                  >
                    类比品草案
                  </button>
                </div>

                {activeProfile.archive_notice && (
                  <div className="banner banner-warn">
                    ⚠ {activeProfile.archive_notice} —— 请计划员核查事实后确认
                  </div>
                )}

                {activeImpactChain.length > 0 && (
                  <div style={{ marginBottom: 10, display: 'flex', gap: 5, flexWrap: 'wrap' }}>
                    {activeImpactChain.map((c, idx) => (
                      <span
                        key={idx}
                        className={`pill ${
                          c.level === 'risk'
                            ? 'pill-risk'
                            : c.level === 'warn'
                              ? 'pill-warn'
                              : c.level === 'ok'
                                ? 'pill-ok'
                                : 'pill-brand'
                        }`}
                      >
                        {c.role}：{c.label}
                      </span>
                    ))}
                  </div>
                )}

                <div style={{ fontSize: 12.5, background: '#f8fafc', border: '1px solid var(--line)', borderRadius: 8, padding: 10, marginBottom: 12 }}>
                  <strong>档案摘要：</strong>
                  {activeProfile.ai_summary}
                </div>

                <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 6, marginBottom: 14 }}>
                  {Object.entries(FACT_LABELS).map(([k, label]) => (
                    <div
                      key={k}
                      style={{
                        border: '1px solid var(--line-soft)',
                        borderRadius: 7,
                        padding: '6px 9px',
                        background: '#fff',
                        display: 'flex',
                        justifyContent: 'space-between',
                        gap: 8,
                        fontSize: 12,
                      }}
                    >
                      <span style={{ color: 'var(--muted)' }}>{label}</span>
                      <strong className="tnum">{activeProfile.facts?.[k] ?? '—'}</strong>
                    </div>
                  ))}
                </div>

                <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 12 }}>
                  <label style={{ fontSize: 12, fontWeight: 600 }}>风险解释（可人工修订）</label>
                  <textarea className="text-input" rows={2} value={editRisk} onChange={(e) => setEditRisk(e.target.value)} />
                  <label style={{ fontSize: 12, fontWeight: 600 }}>人工经验备注（自动随新版本继承）</label>
                  <textarea
                    className="text-input"
                    rows={2}
                    placeholder="填写渠道特点、季节备货规律或大客户下单节奏..."
                    value={editNotes}
                    onChange={(e) => setEditNotes(e.target.value)}
                  />
                  <label style={{ fontSize: 12, fontWeight: 600 }}>标签（逗号分隔）</label>
                  <input className="text-input" value={editTags} onChange={(e) => setEditTags(e.target.value)} />
                  <input
                    className="text-input"
                    placeholder="本次修订说明"
                    value={editReason}
                    onChange={(e) => setEditReason(e.target.value)}
                  />
                </div>

                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginBottom: 14 }}>
                  <button className="btn btn-primary btn-sm" disabled={busy} onClick={() => void saveProfile('verified')}>
                    确认档案
                  </button>
                  <button className="btn btn-soft btn-sm" disabled={busy} onClick={() => void saveProfile('seen')}>
                    标记已阅
                  </button>
                  <button className="btn btn-sm" disabled={busy} onClick={() => void saveProfile('rejected')}>
                    驳回
                  </button>
                  <button className="btn btn-sm" disabled={busy} onClick={() => void saveProfile()}>
                    仅保存修订
                  </button>
                </div>

                {activeProfile.revisions && activeProfile.revisions.length > 0 && (
                  <div>
                    <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 6 }}>
                      历史修订记录 ({activeProfile.revisions.length})
                    </div>
                    <div className="list-stack">
                      {activeProfile.revisions.slice(0, 5).map((rev) => (
                        <div key={rev.revision_id} className="list-item" style={{ fontSize: 11.5 }}>
                          <div>
                            <strong>{rev.field_name}</strong>：{rev.old_value || '空'} → {rev.new_value}
                            <div style={{ color: 'var(--muted)' }}>
                              {rev.actor} · {rev.reason}
                            </div>
                          </div>
                          <span className="tnum" style={{ color: 'var(--faint)' }}>
                            {rev.created_at.slice(0, 16)}
                          </span>
                        </div>
                      ))}
                    </div>
                  </div>
                )}
              </div>
            )}
          </SlideDrawer>
        </div>
      )}

      {tab === 'lines' && (
        <div className="grid-12">
          <div className="card col-12">
            <div className="card-head">
              <h3 className="card-title">产线主数据与有效周产能</h3>
            </div>
            <div className="tbl-wrap">
              <table className="tbl">
                <thead>
                  <tr>
                    <th>产线编码</th>
                    <th>产线名称</th>
                    <th>工厂</th>
                    <th>生产品类</th>
                    <th className="num">节拍(箱/h)</th>
                    <th className="num">OEE</th>
                    <th className="num">周可用工时(h)</th>
                    <th className="num">有效周产能(箱)</th>
                  </tr>
                </thead>
                <tbody>
                  {bundle.lines.map((l) => (
                    <tr key={l.line_code}>
                      <td style={{ fontWeight: 700 }}>{l.line_code}</td>
                      <td>{l.line_name}</td>
                      <td>{l.factory_code}</td>
                      <td>{l.category}</td>
                      <td className="num">{fmtNum(l.std_rate)}</td>
                      <td className="num">{(l.eff_ratio * 100).toFixed(1)}%</td>
                      <td className="num">{l.weekly_hours}</td>
                      <td className="num" style={{ fontWeight: 700 }}>{fmtNum(l.weekly_hours * l.net_rate, 0)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card col-6">
            <div className="card-head">
              <div>
                <h3 className="card-title">换线清洗时长矩阵（可在线校准）</h3>
                <div className="card-sub">保存后即时作用于 APS 换线惩罚与排产耗时计算</div>
              </div>
            </div>
            <div className="tbl-wrap">
              <table className="tbl">
                <thead>
                  <tr>
                    <th>换线场景</th>
                    <th className="num">标准耗时(分钟)</th>
                    <th>操作</th>
                  </tr>
                </thead>
                <tbody>
                  {bundle.changeover_matrix.map((co) => (
                    <tr key={co.scenario}>
                      <td style={{ fontWeight: 600 }}>{co.scenario}</td>
                      <td className="num">
                        <input
                          type="number"
                          className="text-input"
                          style={{ width: 88, textAlign: 'right', padding: '4px 8px' }}
                          value={changeoverEdits[co.scenario] ?? ''}
                          onChange={(e) => setChangeoverEdits((prev) => ({ ...prev, [co.scenario]: e.target.value }))}
                        />
                      </td>
                      <td>
                        <button className="btn btn-sm btn-soft" onClick={() => void handleSaveChangeover(co.scenario)}>
                          保存
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>

          <div className="card col-6">
            <div className="card-head">
              <h3 className="card-title">计划检修与停机日历</h3>
            </div>
            <div className="tbl-wrap">
              <table className="tbl">
                <thead>
                  <tr>
                    <th>产线</th>
                    <th>类型</th>
                    <th>日期区间</th>
                    <th className="num">影响工时(h)</th>
                    <th>原因</th>
                  </tr>
                </thead>
                <tbody>
                  {bundle.downtime_events.map((d) => (
                    <tr key={d.id}>
                      <td style={{ fontWeight: 600 }}>{d.line_code}</td>
                      <td>{d.down_type}</td>
                      <td className="tnum">
                        {d.start_date} ~ {d.end_date}
                      </td>
                      <td className="num">{d.impact_h}</td>
                      <td>{d.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
      )}

      {tab === 'constraints' && (
        <div className="card">
          <div className="card-head">
            <div>
              <h3 className="card-title">APS 排产硬约束与多目标优化权重</h3>
              <div className="card-sub">标注「系统锁定」的底线约束不可关闭或篡改；可调项保存后实时生效</div>
            </div>
          </div>
          <div className="tbl-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>约束/权重项</th>
                  <th>类型</th>
                  <th className="num">参数值</th>
                  <th>状态</th>
                  <th>说明</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {bundle.constraints.map((c) => {
                  const locked = c.is_editable === 0;
                  return (
                    <tr key={c.item_name}>
                      <td style={{ fontWeight: 600 }}>{c.item_name}</td>
                      <td>
                        <span className={`pill ${c.item_type === '硬约束' ? 'pill-risk' : 'pill-brand'}`}>{c.item_type}</span>
                      </td>
                      <td className="num">
                        {locked ? (
                          <span className="tnum">
                            {c.value_num} {c.unit || ''}
                          </span>
                        ) : (
                          <input
                            type="number"
                            step="0.05"
                            className="text-input"
                            style={{ width: 88, textAlign: 'right', padding: '4px 8px' }}
                            value={constraintEdits[c.item_name] ?? ''}
                            onChange={(e) => setConstraintEdits((prev) => ({ ...prev, [c.item_name]: e.target.value }))}
                          />
                        )}
                      </td>
                      <td>
                        <span className={`pill ${c.is_enabled ? 'pill-ok' : 'pill-neutral'}`}>
                          {c.is_enabled ? '已启用' : '已关闭'}
                        </span>
                      </td>
                      <td style={{ color: 'var(--muted)', whiteSpace: 'normal', maxWidth: 260 }}>
                        {c.description || c.impact_note || '—'}
                      </td>
                      <td>
                        {locked ? (
                          <span className="pill pill-neutral">系统锁定</span>
                        ) : (
                          <div style={{ display: 'flex', gap: 6 }}>
                            <button
                              className="btn btn-sm btn-soft"
                              onClick={() => void handleSaveConstraint(c.item_name, Boolean(c.is_enabled))}
                            >
                              保存数值
                            </button>
                            <button
                              className="btn btn-sm"
                              onClick={() => void handleSaveConstraint(c.item_name, !c.is_enabled)}
                            >
                              {c.is_enabled ? '停用' : '启用'}
                            </button>
                          </div>
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'factors' && (
        <div>
          <FactorStudioPanel />
          <div className="grid-12" style={{ marginTop: 14 }}>
            <div className="card col-12">
              <div className="card-head">
                <div>
                  <h3 className="card-title">多模型竞赛候选池</h3>
                  <div className="card-sub">入池因子已由上方「企业自助因子工坊」统一维护与分品类自动筛选，下方展示当前模型竞赛历史准度</div>
                </div>
              </div>
              <div className="tbl-wrap">
                <table className="tbl">
                  <thead>
                    <tr>
                      <th>模型名称</th>
                      <th>算法族</th>
                      <th>适用场景</th>
                      <th className="num">历史平均误差(%)</th>
                      <th>状态</th>
                  </tr>
                </thead>
                <tbody>
                  {bundle.models.map((m) => (
                    <tr key={m.model_name}>
                      <td style={{ fontWeight: 700 }}>{m.model_name}</td>
                      <td>{m.model_type || '—'}</td>
                      <td>{m.scenario || '—'}</td>
                      <td className="num">{m.backtest_wape !== null ? `${m.backtest_wape.toFixed(1)}%` : '—'}</td>
                      <td>
                        <span className="pill pill-brand">{m.status || '启用'}</span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        </div>
        </div>
      )}
    </div>
  );
}
