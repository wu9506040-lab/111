import { useEffect, useState } from 'react';
import { apiGet, apiPost, apiPut } from '../../api/client';
import { useAppContext } from '../../store/AppContext';

const SYNC_ROLES = ['管理层', '计划主管', '数据管理员'];

interface ConnectorRow {
  connector_id: string;
  name: string;
  endpoint_url: string;
  system_type: string;
  direction: string;
  target_table: string;
  last_status: string;
}

interface ConnectorsData {
  connectors?: ConnectorRow[];
}

interface EkbProtocol {
  id: string;
  label: string;
}

interface EkbSource {
  source_id: string;
  protocol?: string;
  endpoint_url?: string;
  min_authority?: string;
  last_status?: string;
  mcp_search_tool?: string;
  mcp_changes_tool?: string;
}

interface ExternalKbData {
  sources?: EkbSource[];
  protocols?: EkbProtocol[];
}

interface DistillDoc {
  title: string;
  domain: string;
  authority: string;
  reason?: string;
}

interface DistillResult {
  scanned_count: number;
  admitted_count: number;
  dropped_noise_count: number;
  invalidated_count: number;
  chunks_indexed: number;
  distilled_imports: unknown[];
  admitted_docs?: DistillDoc[];
  dropped_noise?: DistillDoc[];
}

interface ConnectorSyncResult {
  status: string;
  record_count: number;
  elapsed_ms: number;
}

interface HubMapping {
  mapping_id: string;
  external_system: string;
  external_code: string;
  internal_id: string;
  external_name: string;
}

interface MetricCatalogItem {
  metric_code: string;
  metric_name: string;
  domain: string;
  formula_text: string;
}

interface DataHubData {
  mdm_count: number;
  metric_count: number;
  mdm_mappings?: HubMapping[];
  metric_catalog?: MetricCatalogItem[];
}

export function ConnectorsPanel() {
  const { pushToast, refreshAll, canAct, roleDenyReason } = useAppContext();
  const [data, setData] = useState<ConnectorsData | null>(null);
  const [syncing, setSyncing] = useState('');
  const [ekb, setEkb] = useState<ExternalKbData | null>(null);
  const [ekbProto, setEkbProto] = useState('mock_sandbox');
  const [ekbUrl, setEkbUrl] = useState('');
  const [ekbMinAuth, setEkbMinAuth] = useState('L2');
  const [ekbBusy, setEkbBusy] = useState(false);
  const [distillRes, setDistillRes] = useState<DistillResult | null>(null);
  const [hub, setHub] = useState<DataHubData | null>(null);
  const [hubOpen, setHubOpen] = useState(false);

  const load = () => {
    apiGet<ConnectorsData>('/connectors').then(setData).catch(() => {});
    apiGet<DataHubData>('/data-hub/overview').then(setHub).catch(() => {});
    apiGet<ExternalKbData>('/external-kb/sources')
      .then((res) => {
        setEkb(res);
        const s0 = res?.sources?.[0];
        if (s0) {
          setEkbProto(s0.protocol || 'mock_sandbox');
          setEkbUrl(s0.endpoint_url || '');
          setEkbMinAuth(s0.min_authority || 'L2');
        }
      })
      .catch(() => {});
  };
  useEffect(() => {
    load();
  }, []);

  if (!data) return null;

  const allowed = canAct(SYNC_ROLES);
  const denyTip = roleDenyReason(SYNC_ROLES);
  const src0 = ekb?.sources?.[0];

  const handleSaveEkb = async () => {
    if (!src0) return;
    setEkbBusy(true);
    try {
      await apiPut(`/external-kb/sources/${src0.source_id}`, {
        protocol: ekbProto,
        endpoint_url: ekbUrl,
        min_authority: ekbMinAuth,
      });
      pushToast('ok', `企业知识库桥接已切换为「${ekbProto}」协议`);
      load();
    } catch (e) {
      pushToast('err', e instanceof Error ? e.message : '保存失败');
    } finally {
      setEkbBusy(false);
    }
  };

  const handleDistillEkb = async () => {
    if (!src0) return;
    setEkbBusy(true);
    try {
      const r = await apiPost<DistillResult>(`/external-kb/sources/${src0.source_id}/sync-distill`, {});
      setDistillRes(r);
      pushToast('ok', `AI 安检蒸馏完成：扫描 ${r.scanned_count} 篇 → 放行 ${r.admitted_count} / 拦噪 ${r.dropped_noise_count} / 清理作废 ${r.invalidated_count}`);
      load();
      refreshAll();
    } catch (e) {
      pushToast('err', e instanceof Error ? e.message : '同步蒸馏失败');
    } finally {
      setEkbBusy(false);
    }
  };

  return (
    <>
      <div className="card" style={{ marginTop: 14 }}>
        <div className="card-head">
          <div>
            <h3 className="card-title">外部 ERP / WMS / MES 双向连接器（Webhook + Outbox 幂等）</h3>
            <div className="card-sub">支持将生效派工单与紧急请购单标准 JSON 回推至外部系统（默认 Dry-Run 仿真联调）</div>
          </div>
          <span className="pill pill-brand">{(data.connectors || []).length} 个通道</span>
        </div>
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr>
                <th>连接器</th>
                <th>类型 / 方向</th>
                <th>目标数据</th>
                <th>上次状态</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {(data.connectors || []).map((c: ConnectorRow) => (
                <tr key={c.connector_id}>
                  <td>
                    <strong>{c.name}</strong>
                    <div style={{ fontSize: 11, color: 'var(--faint)' }}>{c.endpoint_url}</div>
                  </td>
                  <td>{c.system_type} · {c.direction === 'push' ? '回推' : '拉取'}</td>
                  <td><code>{c.target_table}</code></td>
                  <td><span className="pill pill-neutral">{c.last_status}</span></td>
                  <td>
                    <button
                      className="btn btn-sm btn-soft"
                      disabled={!allowed || syncing === c.connector_id}
                      title={denyTip || '执行 Dry-Run 仿真推送验证'}
                      onClick={async () => {
                        setSyncing(c.connector_id);
                        try {
                          const r = await apiPost<ConnectorSyncResult>(`/connectors/${c.connector_id}/sync`, { dry_run: true });
                          pushToast('ok', `${c.name}：${r.status}（${r.record_count} 条记录，耗时 ${r.elapsed_ms}ms）`);
                          load();
                        } catch (e) {
                          pushToast('err', e instanceof Error ? e.message : '同步失败');
                        } finally {
                          setSyncing('');
                        }
                      }}
                    >
                      {syncing === c.connector_id ? '推送中…' : '仿真测试推送'}
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>

      {src0 && (
        <div className="card" style={{ marginTop: 14, borderColor: '#c7d2fe', background: 'linear-gradient(180deg,#f8faff 0%,#ffffff 100%)' }}>
          <div className="card-head">
            <div>
              <h3 className="card-title">企业级总知识库桥接预留（HTTP REST API / MCP 双协议 · AI 自动安检蒸馏）</h3>
              <div className="card-sub">
                复用同事的企业全量知识库，自动过滤 HR/行政/草稿/作废噪音，仅将高权威供应链规则蒸馏进计划知识集市
              </div>
            </div>
            <span className="pill pill-violet">{src0.last_status}</span>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1.2fr 1.6fr 0.8fr', gap: 10, marginBottom: 10 }}>
            <label className="field-label">
              接入协议（支持无缝切换）
              <select className="text-input" value={ekbProto} onChange={(e) => setEkbProto(e.target.value)}>
                {(ekb.protocols || []).map((p: EkbProtocol) => (
                  <option key={p.id} value={p.id}>{p.label}</option>
                ))}
              </select>
            </label>
            <label className="field-label">
              知识库接口 / MCP Server 地址
              <input className="text-input" value={ekbUrl} onChange={(e) => setEkbUrl(e.target.value)} placeholder="https://kb.company.local/api/v1 或 /mcp" />
            </label>
            <label className="field-label">
              权威度门禁
              <select className="text-input" value={ekbMinAuth} onChange={(e) => setEkbMinAuth(e.target.value)}>
                <option value="L1">仅 L1 正式红头文件</option>
                <option value="L2">L1 + L2 正式协议（推荐）</option>
                <option value="L3">放宽至 L3 会议纪要</option>
              </select>
            </label>
          </div>

          <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <button className="btn btn-sm btn-soft" disabled={!allowed || ekbBusy} title={denyTip} onClick={() => void handleSaveEkb()}>
              保存协议配置
            </button>
            <button className="btn btn-sm btn-primary" disabled={!allowed || ekbBusy} title={denyTip} onClick={() => void handleDistillEkb()}>
              {ekbBusy ? 'AI 安检蒸馏中…' : '一键运行 AI 安检去噪与规则蒸馏'}
            </button>
            <span style={{ fontSize: 11.5, color: 'var(--muted)' }}>
              MCP 工具契约：<code>{src0.mcp_search_tool}</code> / <code>{src0.mcp_changes_tool}</code>
            </span>
          </div>

          {distillRes && (
            <div style={{ marginTop: 12, padding: '10px 12px', borderRadius: 9, background: '#fff', border: '1px solid var(--line)', fontSize: 12 }}>
              <div style={{ fontWeight: 700, color: 'var(--ink)', marginBottom: 6 }}>
                本次 AI 安检蒸馏回执：扫描 {distillRes.scanned_count} 篇 → 放行 {distillRes.admitted_count} 篇（新增 {distillRes.chunks_indexed} 条切片、{distillRes.distilled_imports.length} 份规则草案）｜拦截杂音 {distillRes.dropped_noise_count} 篇｜清理作废 {distillRes.invalidated_count} 篇
              </div>
              {distillRes.admitted_docs?.length ? (
                <div style={{ color: 'var(--ok)', marginBottom: 4 }}>
                  放行：{(distillRes.admitted_docs || []).map((d: DistillDoc) => `${d.title} [${d.domain}/${d.authority}]`).join('；')}
                </div>
              ) : null}
              {distillRes.dropped_noise?.length ? (
                <div style={{ color: 'var(--muted)' }}>
                  已拦噪：{(distillRes.dropped_noise || []).map((d: DistillDoc) => `${d.title}（${d.reason || '规则拦截'}）`).join('；')}
                </div>
              ) : null}
            </div>
          )}
        </div>
      )}

      {hub && (
        <div className="card" style={{ marginTop: 14 }}>
          <div className="card-head" style={{ marginBottom: hubOpen ? 12 : 0 }}>
            <div>
              <h3 className="card-title">数据中台治理：跨系统编码映射（MDM）与统一指标口径字典</h3>
              <div className="card-sub">
                已维护 {hub.mdm_count} 条 ERP/OMS/MES 编码映射与 {hub.metric_count} 项全站唯一指标公式（支持混合检索与 AI 直接问答）
              </div>
            </div>
            <button className="btn btn-sm btn-soft" onClick={() => setHubOpen(!hubOpen)}>
              {hubOpen ? '收起明细' : '展开查看'}
            </button>
          </div>
          {hubOpen && (
            <div className="grid-12" style={{ alignItems: 'start' }}>
              <div className="col-6 tbl-wrap">
                <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 6 }}>跨系统主数据编码映射（MDM）</div>
                <table className="tbl">
                  <thead>
                    <tr>
                      <th>外部系统</th>
                      <th>外部编码</th>
                      <th>内部标准编码</th>
                      <th>别名</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(hub.mdm_mappings || []).map((m: HubMapping) => (
                      <tr key={m.mapping_id}>
                        <td><span className="pill pill-neutral">{m.external_system}</span></td>
                        <td className="tnum"><code>{m.external_code}</code></td>
                        <td className="tnum"><strong>{m.internal_id}</strong></td>
                        <td>{m.external_name}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="col-6 tbl-wrap">
                <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 6 }}>全站统一指标口径字典</div>
                <table className="tbl">
                  <thead>
                    <tr>
                      <th>指标</th>
                      <th>唯一口径公式</th>
                    </tr>
                  </thead>
                  <tbody>
                    {(hub.metric_catalog || []).map((mt: MetricCatalogItem) => (
                      <tr key={mt.metric_code}>
                        <td>
                          <strong>{mt.metric_name}</strong>
                          <div style={{ fontSize: 11, color: 'var(--faint)' }}>{mt.domain} · {mt.metric_code}</div>
                        </td>
                        <td style={{ whiteSpace: 'normal', fontSize: 12 }}>{mt.formula_text}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </>
  );
}
