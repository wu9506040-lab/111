import { Suspense, lazy, useCallback, useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  CartesianGrid,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { apiGet, apiPost, apiPut, fmtNum } from '../api/client';
import SharedPolicyPanel from '../components/SharedPolicyPanel';
import { useAppContext } from '../store/AppContext';

const ConfigPage = lazy(() => import('./ConfigPage'));
const OpsPage = lazy(() => import('./OpsPage'));

type GovLayer = 'admin' | 'ops';

interface GovReconDay {
  recon_date: string;
  erp_qty: number;
  wms_qty: number;
  diff_qty: number;
  diff_pct: number;
  sku_rows: number;
  quarantined_rows: number;
  breaker_threshold: number;
  status: string;
  frozen_orders: number;
  note: string;
}

interface GovReconciliation {
  today: GovReconDay;
  history: GovReconDay[];
  threshold_pct: number;
  breach_days: number;
  last_breach_date: string;
  max_diff_pct: number;
}

interface GovQuarantineItem {
  item_id: string;
  detected_at: string;
  source_system: string;
  entity: string;
  issue: string;
  raw_value: string;
  expected_value: string;
  affected_rows: number;
  status: string;
  owner: string;
  note: string;
  resolved_at: string;
}

interface GovQuarantine {
  items: GovQuarantineItem[];
  pending_count: number;
  pending_rows: number;
  integrity_pct: number;
  resolved_count: number;
}

interface GovPolicy {
  policy_key: string;
  label: string;
  category: string;
  value_num: number;
  unit: string;
  min_num: number;
  max_num: number;
  description: string;
  updated_by: string;
  updated_at: string;
}

interface GovClock {
  items: GovPolicy[];
  freeze_days: number;
  flex_days: number;
  lock_weekly: boolean;
  deadband_pct: number;
}

interface GovFlag {
  flag_key: string;
  label: string;
  is_enabled: number;
  description: string;
  updated_by: string;
  updated_at: string;
}

interface GovFlags {
  items: GovFlag[];
  shadow_mode: boolean;
  breaker_enabled: boolean;
}

interface GovShadowRun {
  run_date: string;
  accuracy_delta_pct: number;
  saved_changeover_hours: number;
  is_readonly: number;
  sample_orders: number;
  note: string;
}

interface GovShadow {
  day_index: number;
  latest: GovShadowRun | null;
  runs: GovShadowRun[];
  accuracy_delta_pct: number;
  saved_changeover_hours: number;
}

interface GovUnitConversion {
  record_id: string;
  rule_code: string;
  from_unit: string;
  to_unit: string;
  factor: number;
  raw_value: string;
  converted_value: string;
  expected_value: string;
  status: string;
  trace_id: string;
  etl_batch_id: string;
  solver_run_id: string;
  applied_at: string;
  replay_count: number;
  note: string;
}

interface GovChangeRequest {
  cr_no: string;
  created_at: string;
  scenario: string;
  scope: string;
  kpi_preview: Record<string, number>;
  status: string;
  actor: string;
  note: string;
}

interface GovCenterPayload {
  as_of: string;
  reconciliation: GovReconciliation;
  quarantine: GovQuarantine;
  clock: GovClock;
  flags: GovFlags;
  shadow: GovShadow;
  unit_conversions: {
    items: GovUnitConversion[];
    corrected_count: number;
  };
  change_requests: { items: GovChangeRequest[] };
}

interface ConnectorItem {
  connector_id: string;
  name: string;
  system_type: string;
  direction: string;
  is_enabled: boolean;
  last_sync_at: string;
  last_status: string;
  has_auth: boolean;
  schedule_cron: string;
}

interface TraceSpan {
  span_id: string;
  parent_span_id: string;
  span_kind: string;
  name: string;
  status: string;
  elapsed_ms: number;
  started_at: string;
  attributes?: Record<string, unknown>;
}

interface TraceItem {
  trace_id: string;
  root_name: string;
  started_at: string;
  span_count: number;
  total_ms: number;
  bottleneck: string;
  spans: TraceSpan[];
}

interface ReplayResult {
  record_id: string;
  rule_code: string;
  replay_count: number;
  status: string;
  trace_id: string;
  expected_value: string;
  converted_value: string;
  elapsed_ms: number;
}

function attrText(span: TraceSpan, keys: string[]): string {
  const attrs = span.attributes || {};
  for (const key of keys) {
    const raw = attrs[key];
    if (raw !== undefined && raw !== null && String(raw).trim()) return String(raw);
  }
  return '';
}

export default function GovernanceCenter() {
  const { pushToast, refreshTick, canAct, roleDenyReason } = useAppContext();
  const [params, setParams] = useSearchParams();
  const initialLayer: GovLayer = params.get('layer') === 'ops' ? 'ops' : 'admin';
  const [layer, setLayer] = useState<GovLayer>(initialLayer);
  const [adminView, setAdminView] = useState<'summary' | 'policy' | 'config'>(
    params.get('tab') === 'policy' ? 'policy' : params.get('tab') === 'config' ? 'config' : 'summary',
  );
  const [data, setData] = useState<GovCenterPayload | null>(null);
  const [connectors, setConnectors] = useState<ConnectorItem[]>([]);
  const [traces, setTraces] = useState<TraceItem[]>([]);
  const [activeTraceId, setActiveTraceId] = useState('');
  const [policyDraft, setPolicyDraft] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState('');
  const [banner, setBanner] = useState<{ kind: 'ok' | 'err' | 'info'; text: string } | null>(null);
  const [opsConsoleOpen, setOpsConsoleOpen] = useState(false);

  const canGovern = canAct(['管理层', '数据管理员']);
  const denyTip = roleDenyReason(['管理层', '数据管理员']);

  const load = useCallback(() => {
    Promise.all([
      apiGet<GovCenterPayload>('/governance/center'),
      apiGet<{ connectors: ConnectorItem[] }>('/connectors').catch(() => ({ connectors: [] })),
      apiGet<{ items: TraceItem[] }>('/traces', { limit: 12 }).catch(() => ({ items: [] })),
    ])
      .then(([center, conns, tr]) => {
        setData(center);
        setConnectors(conns.connectors || []);
        setTraces(tr.items || []);
        setActiveTraceId((prev) => prev || tr.items?.[0]?.trace_id || '');
        setPolicyDraft((prev) => {
          const next: Record<string, string> = { ...prev };
          center.clock.items.forEach((p) => {
            if (next[p.policy_key] === undefined) next[p.policy_key] = String(p.value_num);
          });
          return next;
        });
      })
      .catch((e: Error) => setBanner({ kind: 'err', text: `治理中心加载失败：${e.message}` }));
  }, []);

  useEffect(() => {
    load();
  }, [load, refreshTick]);

  useEffect(() => {
    setLayer(params.get('layer') === 'ops' ? 'ops' : 'admin');
    const tab = params.get('tab');
    if (tab === 'policy') setAdminView('policy');
    else if (tab === 'config') setAdminView('config');
  }, [params]);

  const switchLayer = (next: GovLayer) => {
    setLayer(next);
    setParams(next === 'ops' ? { layer: 'ops' } : {}, { replace: true });
  };

  const activeTrace = useMemo(
    () => traces.find((t) => t.trace_id === activeTraceId) || traces[0] || null,
    [traces, activeTraceId],
  );

  const traceIds = useMemo(() => {
    if (!activeTrace) return { etl: '', solver: '' };
    let etl = '';
    let solver = '';
    activeTrace.spans.forEach((s) => {
      if (!etl) etl = attrText(s, ['etl_batch_id', 'batch_id', 'etl_id']);
      if (!solver) solver = attrText(s, ['solver_run_id', 'solver_id', 'run_id']);
    });
    return { etl, solver };
  }, [activeTrace]);

  const runRecon = async () => {
    setBusy('recon');
    try {
      const snap = await apiPost<GovReconDay>('/governance/reconciliation/run', {});
      setBanner({ kind: 'ok', text: `对账完成：ERP ${fmtNum(snap.erp_qty, 0)} 箱 / WMS ${fmtNum(snap.wms_qty, 0)} 箱，差异 ${snap.diff_pct}% · ${snap.status}` });
      load();
    } catch (e) {
      setBanner({ kind: 'err', text: e instanceof Error ? e.message : '对账失败' });
    } finally {
      setBusy('');
    }
  };

  const resolveQuarantine = async (item: GovQuarantineItem, action: 'fix' | 'ignore') => {
    setBusy(item.item_id);
    try {
      const res = await apiPost<{ item_id: string; status: string; message: string }>(
        `/governance/quarantine/${encodeURIComponent(item.item_id)}/resolve`,
        { action },
      );
      setBanner({ kind: 'ok', text: res.message });
      load();
    } catch (e) {
      setBanner({ kind: 'err', text: e instanceof Error ? e.message : '处置失败' });
    } finally {
      setBusy('');
    }
  };

  const savePolicy = async (policy: GovPolicy) => {
    const raw = policyDraft[policy.policy_key];
    const value = Number(raw);
    if (!Number.isFinite(value)) {
      setBanner({ kind: 'err', text: `「${policy.label}」请输入数字` });
      return;
    }
    setBusy(policy.policy_key);
    try {
      await apiPut('/governance/policies', { policy_key: policy.policy_key, value_num: value });
      setBanner({ kind: 'ok', text: `${policy.label} 已更新为 ${value}${policy.unit === '开关' ? '' : policy.unit}` });
      load();
    } catch (e) {
      setBanner({ kind: 'err', text: e instanceof Error ? e.message : '参数保存失败' });
    } finally {
      setBusy('');
    }
  };

  /** 开关型三速时钟参数（如周度预测锁版）：直接写 1/0，不经过数字输入框。 */
  const togglePolicy = async (policy: GovPolicy) => {
    const next = policy.value_num ? 0 : 1;
    setBusy(policy.policy_key);
    try {
      await apiPut('/governance/policies', { policy_key: policy.policy_key, value_num: next });
      setBanner({ kind: 'ok', text: `${policy.label} 已${next ? '开启' : '关闭'}` });
      load();
    } catch (e) {
      setBanner({ kind: 'err', text: e instanceof Error ? e.message : '开关切换失败' });
    } finally {
      setBusy('');
    }
  };

  const toggleFlag = async (flag: GovFlag) => {
    setBusy(flag.flag_key);
    try {
      await apiPut(`/governance/flags/${encodeURIComponent(flag.flag_key)}`, { enabled: !flag.is_enabled });
      pushToast('ok', `${flag.label} 已${flag.is_enabled ? '关闭' : '开启'}`);
      load();
    } catch (e) {
      setBanner({ kind: 'err', text: e instanceof Error ? e.message : '开关切换失败' });
    } finally {
      setBusy('');
    }
  };

  const replayConversion = async (record: GovUnitConversion) => {
    setBusy(record.record_id);
    try {
      const res = await apiPost<ReplayResult>(`/governance/unit-conversions/${encodeURIComponent(record.record_id)}/replay`, {});
      setBanner({
        kind: 'ok',
        text: `${res.rule_code} ${res.status}：${res.converted_value} → ${res.expected_value} · ${res.elapsed_ms}ms（第 ${res.replay_count} 次重放）`,
      });
      load();
    } catch (e) {
      setBanner({ kind: 'err', text: e instanceof Error ? e.message : '重放失败' });
    } finally {
      setBusy('');
    }
  };

  if (!data) {
    return <div className="card">正在加载双层治理中心…</div>;
  }

  const { reconciliation, quarantine, clock, flags, shadow, unit_conversions, change_requests } = data;
  const today = reconciliation.today;
  const blankWarehouse = quarantine.items.filter((i) => i.issue.includes('缺仓') && i.status === '待处置').length;
  const shadowFlag = flags.items.find((f) => f.flag_key === 'shadow_mode');
  // 对账明细按日期倒序，首行与顶部 KPI 卡使用同一份“今日实算”快照
  const reconRows = [...reconciliation.history];
  if (!reconRows.some((r) => r.recon_date === today.recon_date)) reconRows.push(today);
  const rows = reconRows.sort((a, b) => b.recon_date.localeCompare(a.recon_date)).slice(0, 7);
  const chartData = reconciliation.history.map((h) => ({
    date: h.recon_date.slice(5),
    diff_pct: h.diff_pct,
    status: h.status,
  }));

  const layerSwitch = (
    <div className="gov-layer-switch">
      <span className="gov-layer-label">当前视角</span>
      <div className="seg-group">
        <button type="button" className={`seg-btn ${layer === 'admin' ? 'active' : ''}`} onClick={() => switchLayer('admin')}>
          企业管理员治理层
        </button>
        <button type="button" className={`seg-btn ${layer === 'ops' ? 'active' : ''}`} onClick={() => switchLayer('ops')}>
          运维 / 实施排障视角
        </button>
      </div>
    </div>
  );

  return (
    <div className="gov-page">
      <div className="gov-head">
        <div>
          <div className="gov-eyebrow">V3.0 · 双层治理中心</div>
          <h1 className="gov-title">
            {layer === 'admin' ? '系统配置与对账中心' : '实施运维与全链路 Trace'}
            <span className={`pill ${layer === 'admin' ? 'pill-brand' : 'pill-warn'}`}>
              {layer === 'admin' ? '企业管理员视角' : '实施排障视角'}
            </span>
          </h1>
          <p className="gov-sub">
            {layer === 'admin'
              ? '每日账实核对 · 0.5% 差异熔断 · 脏数据隔离 · 三速时钟防抖 · Shadow Mode 影子试运行'
              : '连接器健康 · 双血缘 Trace 瀑布（trace_id / etl_batch_id / solver_run_id）· 单位换算留痕与原地重放'}
          </p>
        </div>
        <div className="gov-head-actions">
          {layerSwitch}
          <button
            type="button"
            className="btn btn-sm btn-soft"
            onClick={() => switchLayer(layer === 'admin' ? 'ops' : 'admin')}
            title={layer === 'admin' ? '切到实施运维排障视角' : '切回企业管理员治理层'}
          >
            {layer === 'admin' ? '切换至实施运维 Trace 视图 ↗' : '← 返回企业管理员治理层'}
          </button>
        </div>
      </div>

      {banner && <div className={`banner banner-${banner.kind}`}>{banner.text}</div>}

      {layer === 'admin' && (
        <>
          <div className="gov-view-tabs">
            <div className="seg-group">
              <button type="button" className={`seg-btn ${adminView === 'summary' ? 'active' : ''}`} onClick={() => setAdminView('summary')}>
                治理总览
              </button>
              <button type="button" className={`seg-btn ${adminView === 'policy' ? 'active' : ''}`} data-gov-policy-tab="1" onClick={() => setAdminView('policy')}>
                统一计划策略中心
              </button>
              <button type="button" className={`seg-btn ${adminView === 'config' ? 'active' : ''}`} onClick={() => setAdminView('config')}>
                参数与规则配置
              </button>
            </div>
            <span className="gov-footnote">
              账实核对 {data.as_of} 02:00 自动跑批 · 差异 &gt; {reconciliation.threshold_pct}% 自动熔断锁死下发
            </span>
          </div>

          {adminView === 'policy' ? (
            <SharedPolicyPanel />
          ) : adminView === 'config' ? (
            <Suspense fallback={<div className="empty-state">配置模块加载中…</div>}>
              <ConfigPage embedded />
            </Suspense>
          ) : (
            <>
              <div className="gov-kpi-grid">
                <div className="card gov-kpi">
                  <div className="gov-kpi-label">ERP / WMS 账实总额核对</div>
                  <div className="gov-kpi-value tnum">{fmtNum(today.erp_qty, 0)} <span className="gov-kpi-unit">箱（三仓账面）</span></div>
                  <div className="gov-kpi-meta">
                    实盘 {fmtNum(today.wms_qty, 0)} 箱 · 差异 <b className={today.diff_pct > reconciliation.threshold_pct ? 'gov-risk' : 'gov-ok'}>{today.diff_pct}%</b>
                    <span className={`pill ${today.status === '熔断' ? 'pill-risk' : 'pill-ok'} gov-pill-inline`}>
                      {today.status === '熔断' ? '已熔断锁死' : '阈值内安全'}
                    </span>
                  </div>
                  <div className="gov-kpi-foot">
                    <span>熔断阈值 {reconciliation.threshold_pct}%</span>
                    <span>近 14 天触发 {reconciliation.breach_days} 次{reconciliation.last_breach_date ? `（${reconciliation.last_breach_date.slice(5)}）` : ''}</span>
                    <span>冻结工单保护 {today.frozen_orders} 张</span>
                  </div>
                </div>

                <div className="card gov-kpi">
                  <div className="gov-kpi-label">脏数据隔离保护</div>
                  <div className="gov-kpi-value tnum">{quarantine.integrity_pct}% <span className="gov-kpi-unit">完整通过</span></div>
                  <div className="gov-kpi-meta">
                    {quarantine.pending_count} 条待处置（含 {blankWarehouse} 条缺仓码）· 已处置 {quarantine.resolved_count} 条
                  </div>
                  <div className="gov-kpi-foot">
                    <span>其余 SKU 账实照常核对，不被异常行阻断</span>
                    <span className="tnum">影响 {quarantine.pending_rows} 行</span>
                  </div>
                </div>

                <div className="card gov-kpi">
                  <div className="gov-kpi-label">Shadow Mode 影子试运行</div>
                  <div className="gov-kpi-value tnum">
                    +{fmtNum(shadow.accuracy_delta_pct, 1)}% <span className="gov-kpi-unit">预测准度提升</span>
                  </div>
                  <div className="gov-kpi-meta">
                    第 {shadow.day_index} 天只读回测 · 累计省换线 {fmtNum(shadow.saved_changeover_hours, 1)}h
                    <span className={`pill ${flags.shadow_mode ? 'pill-warn' : 'pill-neutral'} gov-pill-inline`}>
                      {flags.shadow_mode ? '影子模式开启' : '影子模式关闭'}
                    </span>
                  </div>
                  <div className="gov-kpi-foot">
                    <span>开启后每日照常计算并回测打分</span>
                    <span>禁用向 WMS / 车间正式下发</span>
                  </div>
                </div>
              </div>

              <div className="grid-12 gov-grid">
                <div className="card col-8">
                  <div className="card-head">
                    <h3 className="card-title">每日账实对账 · 差异率走势</h3>
                    <div className="gov-card-actions">
                      <span className="pill pill-neutral tnum">SKU 覆盖 {today.sku_rows} / 隔离 {today.quarantined_rows}</span>
                      <button type="button" className="btn btn-sm" disabled={busy === 'recon' || !canGovern} title={denyTip || '按当前 ERP / WMS 快照重算今日对账'} onClick={() => void runRecon()}>
                        {busy === 'recon' ? '对账中…' : '立即对账'}
                      </button>
                    </div>
                  </div>
                  <div className="gov-chart-box">
                    <ResponsiveContainer>
                      <LineChart data={chartData} margin={{ top: 10, right: 16, left: 0, bottom: 0 }}>
                        <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                        <XAxis dataKey="date" tick={{ fontSize: 10.5, fill: '#64748b' }} tickLine={false} axisLine={false} minTickGap={24} interval="preserveStartEnd" />
                        <YAxis
                          tick={{ fontSize: 10.5, fill: '#64748b' }}
                          tickLine={false}
                          axisLine={false}
                          width={44}
                          domain={[0, Math.max(0.8, reconciliation.max_diff_pct + 0.2)]}
                          tickFormatter={(v: number) => `${Number(v.toFixed(2))}%`}
                        />
                        <Tooltip
                          formatter={(v: number) => [`${v}%`, '账实差异']}
                          contentStyle={{ fontSize: 11.5, borderRadius: 8, borderColor: '#cbd5e1' }}
                        />
                        <ReferenceLine
                          y={reconciliation.threshold_pct}
                          stroke="#dc2626"
                          strokeDasharray="4 4"
                          strokeWidth={1.5}
                          label={{ value: `熔断阈值 ${reconciliation.threshold_pct}%`, position: 'insideTopRight', fill: '#b91c1c', fontSize: 10.5 }}
                        />
                        <Line
                          isAnimationActive={false}
                          type="monotone"
                          dataKey="diff_pct"
                          name="账实差异率"
                          stroke="#2563eb"
                          strokeWidth={2}
                          dot={{ r: 3, fill: '#2563eb', strokeWidth: 1, stroke: '#fff' }}
                          activeDot={{ r: 5 }}
                        />
                      </LineChart>
                    </ResponsiveContainer>
                  </div>
                  <div className="tbl-wrap gov-table-wrap">
                    <table className="tbl v3-gov-recon-table">
                      <colgroup>
                        <col style={{ width: '15%' }} />
                        <col style={{ width: '13%' }} />
                        <col style={{ width: '13%' }} />
                        <col style={{ width: '9%' }} />
                        <col style={{ width: '12%' }} />
                        <col style={{ width: '38%' }} />
                      </colgroup>
                      <thead>
                        <tr>
                          <th>对账日</th>
                          <th className="num">ERP 账面</th>
                          <th className="num">WMS 实盘</th>
                          <th className="num">差异率</th>
                          <th>熔断状态</th>
                          <th>说明</th>
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((r) => (
                          <tr key={r.recon_date}>
                            <td className="tnum">{r.recon_date}</td>
                            <td className="num tnum">{fmtNum(r.erp_qty, 0)}</td>
                            <td className="num tnum">{fmtNum(r.wms_qty, 0)}</td>
                            <td className={`num tnum ${r.diff_pct > reconciliation.threshold_pct ? 'gov-risk' : ''}`}>{r.diff_pct}%</td>
                            <td>
                              <span className={`pill ${r.status === '熔断' ? 'pill-risk' : 'pill-ok'}`}>{r.status === '熔断' ? '熔断拦截' : '正常'}</span>
                            </td>
                            <td className="gov-cell-note">{r.note}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>

                <div className="col-4 gov-side">
                  <div className="card">
                    <div className="card-head">
                      <h3 className="card-title">Shadow Mode 影子试运行</h3>
                      <span className={`pill ${flags.shadow_mode ? 'pill-warn' : 'pill-neutral'}`}>{flags.shadow_mode ? '开启' : '关闭'}</span>
                    </div>
                    <p className="gov-card-desc">
                      开启后每日正常计算并回测打分，但禁用向 WMS / 车间正式下发；上线前 2–4 周先跑只读比对。
                    </p>
                    <button
                      type="button"
                      className={`gov-switch ${shadowFlag?.is_enabled ? 'on' : ''}`}
                      disabled={!canGovern || busy === 'shadow_mode'}
                      title={denyTip || '切换影子试运行'}
                      onClick={() => shadowFlag && void toggleFlag(shadowFlag)}
                    >
                      <span className="gov-switch-knob" />
                      <span className="gov-switch-text">{shadowFlag?.is_enabled ? '只读回测中，未下发下游' : '已关闭，恢复正常下发'}</span>
                    </button>
                    <div className="gov-mini-list">
                      {shadow.runs.slice(0, 3).map((r) => (
                        <div key={r.run_date} className="gov-mini-row">
                          <span className="tnum">{r.run_date.slice(5)}</span>
                          <span className="tnum">+{fmtNum(r.accuracy_delta_pct, 1)}%</span>
                          <span className="tnum">省换线 {fmtNum(r.saved_changeover_hours, 1)}h</span>
                        </div>
                      ))}
                    </div>
                  </div>

                  <div className="card">
                    <div className="card-head">
                      <h3 className="card-title">三速时钟防抖参数</h3>
                      <span className="pill pill-brand">日 / 周 / 月</span>
                    </div>
                    <div className="gov-clock-note">
                      快时钟 {clock.freeze_days} 天冻结 + 第 {clock.freeze_days + 1}–{clock.freeze_days + clock.flex_days} 天弹性 · 中时钟{clock.lock_weekly ? '周一 09:00 锁版' : '未锁版'} · 慢时钟死区 {clock.deadband_pct}%
                    </div>
                    {clock.items.map((p) => (
                      <div key={p.policy_key} className="gov-policy-row">
                        <div className="gov-policy-label">
                          <strong>{p.label}</strong>
                          <span>{p.description}</span>
                        </div>
                        <div className="gov-policy-edit">
                          {p.unit === '开关' || p.policy_key === 'demand_lock_weekly' ? (
                            <button
                              type="button"
                              className={`gov-switch gov-switch-inline ${p.value_num ? 'on' : ''}`}
                              role="switch"
                              aria-checked={Boolean(p.value_num)}
                              disabled={!canGovern || busy === p.policy_key}
                              title={denyTip || '切换后立即生效并写入审计日志'}
                              onClick={() => void togglePolicy(p)}
                            >
                              <span className="gov-switch-knob" />
                              <span className="gov-switch-text">
                                {p.value_num ? '已开启 · 周一 09:00 锁版' : '已关闭 · 周内可改预测'}
                              </span>
                            </button>
                          ) : (
                            <>
                              <input
                                className="text-input gov-num-input tnum"
                                value={policyDraft[p.policy_key] ?? String(p.value_num)}
                                onChange={(e) => setPolicyDraft((prev) => ({ ...prev, [p.policy_key]: e.target.value }))}
                                title={`取值 ${p.min_num}–${p.max_num}${p.unit === '开关' ? '（1 开 / 0 关）' : p.unit}`}
                              />
                              <span className="gov-unit">{p.unit}</span>
                              <button
                                type="button"
                                className="btn btn-sm"
                                disabled={!canGovern || busy === p.policy_key}
                                title={denyTip || '保存并写入审计日志'}
                                onClick={() => void savePolicy(p)}
                              >
                                {busy === p.policy_key ? '保存中…' : '保存'}
                              </button>
                            </>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              </div>

              <div className="card">
                <div className="card-head">
                  <h3 className="card-title">脏数据隔离区</h3>
                  <span className="pill pill-warn">{quarantine.pending_count} 条待处置</span>
                </div>
                <div className="tbl-wrap">
                  <table className="tbl">
                    <thead>
                      <tr>
                        <th>发现时间</th>
                        <th>来源</th>
                        <th>对象</th>
                        <th>异常</th>
                        <th>原始值 → 期望值</th>
                        <th>责任人</th>
                        <th>状态</th>
                        <th>处置</th>
                      </tr>
                    </thead>
                    <tbody>
                      {quarantine.items.map((item) => (
                        <tr key={item.item_id}>
                          <td className="tnum">{item.detected_at}</td>
                          <td>{item.source_system}</td>
                          <td className="gov-cell-entity">{item.entity}</td>
                          <td>{item.issue}</td>
                          <td className="gov-cell-value tnum">
                            {item.raw_value} <span className="sim-arrow">→</span> {item.expected_value}
                          </td>
                          <td>{item.owner}</td>
                          <td>
                            <span className={`pill ${item.status === '待处置' ? 'pill-warn' : 'pill-ok'}`}>{item.status}</span>
                          </td>
                          <td>
                            {item.status === '待处置' ? (
                              <div className="gov-row-actions">
                                <button type="button" className="btn btn-sm" disabled={!canGovern || busy === item.item_id} title={denyTip || '修正后回补当日账实'} onClick={() => void resolveQuarantine(item, 'fix')}>
                                  修正回补
                                </button>
                                <button type="button" className="link-btn" disabled={!canGovern || busy === item.item_id} onClick={() => void resolveQuarantine(item, 'ignore')}>
                                  忽略
                                </button>
                              </div>
                            ) : (
                              <span className="sub-text tnum">{item.resolved_at}</span>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>

              <div className="card">
                <div className="card-head">
                  <h3 className="card-title">统一变更单（CR）</h3>
                  <span className="pill pill-neutral">跨页发布统一留痕</span>
                </div>
                {change_requests.items.length === 0 ? (
                  <div className="empty-state">还没有变更单：在任一页面发起推演并点击「生成并发布统一变更单」后自动签发。</div>
                ) : (
                  <div className="list-stack">
                    {change_requests.items.map((cr) => (
                      <div key={cr.cr_no} className="list-item gov-cr-row">
                        <div>
                          <strong className="tnum">{cr.cr_no}</strong>
                          <div className="sub-text">{cr.created_at} · {cr.actor} · {cr.scope}</div>
                        </div>
                        <div className="gov-cr-scenario">{cr.scenario}</div>
                        <span className={`pill ${cr.status === '待审批' ? 'pill-warn' : 'pill-ok'}`}>{cr.status}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            </>
          )}
        </>
      )}

      {layer === 'ops' && (
        <>
          <div className="grid-12 gov-grid">
            <div className="card col-5">
              <div className="card-head">
                <h3 className="card-title">连接器健康</h3>
                <span className="pill pill-neutral tnum">{connectors.filter((c) => c.is_enabled).length}/{connectors.length} 启用</span>
              </div>
              <div className="list-stack">
                {connectors.length === 0 && <div className="empty-state">暂无外部连接器</div>}
                {connectors.map((c) => (
                  <div key={c.connector_id} className="list-item gov-connector">
                    <div>
                      <strong>{c.name}</strong>
                      <div className="sub-text">{c.system_type} · {c.direction} · {c.schedule_cron}</div>
                      <div className="sub-text tnum">上次同步 {c.last_sync_at || '未同步'} · {c.has_auth ? '已配置鉴权' : '未配置鉴权'}</div>
                    </div>
                    <span className={`pill ${c.last_status.includes('失败') ? 'pill-risk' : c.is_enabled ? 'pill-ok' : 'pill-neutral'}`}>
                      {c.is_enabled ? c.last_status : '已停用'}
                    </span>
                  </div>
                ))}
              </div>
            </div>

            <div className="card col-7">
              <div className="card-head">
                <h3 className="card-title">全链路 Trace 瀑布</h3>
                <span className="pill pill-neutral tnum">最近 {traces.length} 条</span>
              </div>
              {traces.length === 0 ? (
                <div className="empty-state">暂无 Trace：在 AI 助手提问或运行一次计划后会生成调用树</div>
              ) : (
                <div className="gov-trace-wrap">
                  <div className="gov-trace-list">
                    {traces.slice(0, 6).map((t) => (
                      <button
                        key={t.trace_id}
                        type="button"
                        className={`gov-trace-item ${t.trace_id === activeTrace?.trace_id ? 'active' : ''}`}
                        onClick={() => setActiveTraceId(t.trace_id)}
                      >
                        <span className="tnum">{t.trace_id.slice(0, 18)}</span>
                        <span className="sub-text tnum">{t.span_count} span · {t.total_ms}ms</span>
                      </button>
                    ))}
                  </div>
                  {activeTrace && (
                    <div className="gov-trace-detail">
                      <div className="gov-trace-head">
                        <strong className="tnum">{activeTrace.trace_id}</strong>
                        <span className="pill pill-brand tnum">{activeTrace.total_ms}ms</span>
                        <span className="sub-text">瓶颈：{activeTrace.bottleneck || '—'}</span>
                      </div>
                      <div className="gov-trace-ids">
                        <span className="pill pill-neutral">trace_id <b>{activeTrace.trace_id}</b></span>
                        <span className="pill pill-neutral">etl_batch_id <b>{traceIds.etl || '—'}</b></span>
                        <span className="pill pill-neutral">solver_run_id <b>{traceIds.solver || '—'}</b></span>
                      </div>
                      <div className="gov-waterfall">
                        {activeTrace.spans.map((s) => {
                          const width = activeTrace.total_ms ? Math.max(2, Math.round((s.elapsed_ms / activeTrace.total_ms) * 100)) : 4;
                          return (
                            <div key={s.span_id} className={`gov-span ${s.parent_span_id ? 'child' : 'root'}`}>
                              <span className="gov-span-kind">{s.span_kind}</span>
                              <span className="gov-span-name">{s.name}</span>
                              <span className="gov-span-bar-wrap">
                                <span className={`gov-span-bar ${s.status === 'error' ? 'err' : ''}`} style={{ width: `${width}%` }} />
                              </span>
                              <span className="gov-span-ms tnum">{s.elapsed_ms}ms</span>
                            </div>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              )}
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <h3 className="card-title">单位换算留痕与原地重放</h3>
              <span className="pill pill-warn">{unit_conversions.items.filter((i) => i.status === '已纠正').length} 条已纠正</span>
            </div>
            <div className="tbl-wrap">
              <table className="tbl">
                <thead>
                  <tr>
                    <th>规则</th>
                    <th>换算</th>
                    <th>系数</th>
                    <th>原始值</th>
                    <th>实际入库</th>
                    <th>期望值</th>
                    <th>双血缘</th>
                    <th>状态</th>
                    <th>重放</th>
                  </tr>
                </thead>
                <tbody>
                  {unit_conversions.items.map((u) => (
                    <tr key={u.record_id}>
                      <td className="tnum">{u.rule_code}</td>
                      <td>{u.from_unit} → {u.to_unit}</td>
                      <td className="tnum">{u.factor}</td>
                      <td className="tnum">{u.raw_value}</td>
                      <td className={`tnum ${u.converted_value !== u.expected_value ? 'gov-risk' : ''}`}>{u.converted_value}</td>
                      <td className="tnum">{u.expected_value}</td>
                      <td className="gov-lineage tnum">
                        <div>{u.trace_id || '—'}</div>
                        <div>{u.etl_batch_id || '—'} / {u.solver_run_id || '—'}</div>
                      </td>
                      <td><span className={`pill ${u.status === '已纠正' ? 'pill-warn' : 'pill-ok'}`}>{u.status}</span></td>
                      <td>
                        <button type="button" className="btn btn-sm" disabled={busy === u.record_id} onClick={() => void replayConversion(u)} title="保存规则后原地重放，验证回补结果">
                          {busy === u.record_id ? '重放中…' : `重放${u.replay_count ? ` (${u.replay_count})` : ''}`}
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="gov-footnote">
              处理原则：先修 RULE 再重放 Trace，禁止直接改数；修正后自动回补当日账实并重算受影响排程。
            </div>
          </div>

          <div className="card">
            <div className="card-head">
              <h3 className="card-title">计划指挥与系统日志</h3>
              <button type="button" className="btn btn-sm" onClick={() => setOpsConsoleOpen((v) => !v)}>
                {opsConsoleOpen ? '收起控制台' : '展开控制台'}
              </button>
            </div>
            <p className="gov-card-desc">
              审核待办、知识库规则、安全回滚快照与 AI Agent 运行记录都在这里；日常排产无需进入。
            </p>
            {opsConsoleOpen && (
              <Suspense fallback={<div className="empty-state">控制台加载中…</div>}>
                <OpsPage embedded />
              </Suspense>
            )}
          </div>
        </>
      )}
    </div>
  );
}