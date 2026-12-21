import { useCallback, useEffect, useState } from 'react';
import { apiGet, apiPost } from '../api/client';
import { downloadCsv } from '../utils/csv';

interface TemplateItem {
  key: string;
  name: string;
  filename: string;
  desc: string;
  required_cols: string[];
  headers: string[];
  sample_count: number;
  dirty_sample_csv: string;
}

interface ValidateIssue {
  row: number;
  field: string;
  severity: 'ERROR' | 'WARN';
  message: string;
  fix: string;
}

interface ValidateResult {
  template_key: string;
  template_name: string;
  total_rows: number;
  valid_rows: number;
  error_count: number;
  warning_count: number;
  pass_rate_pct: number;
  ready_to_import: boolean;
  issues: ValidateIssue[];
}

interface ShadowRow {
  metric: string;
  excel_val: string;
  aps_val: string;
  delta: string;
  basis: string;
}

interface ShadowSnapshot {
  id: number;
  snapshot_code: string;
  actor: string;
  note: string;
  excel_otd_pct: number;
  aps_otd_pct: number;
  otd_gain_pct: number;
  changeover_saved_h: number;
  protected_sales_yuan: number;
  annualized_roi_yuan: number;
  created_at: string;
}

interface ShadowReport {
  horizon_days: number;
  total_jobs: number;
  excel_otd_pct: number;
  aps_otd_pct: number;
  otd_gain_pct: number;
  excel_changeover_h: number;
  aps_changeover_h: number;
  changeover_saved_h: number;
  excel_risk_sales_yuan: number;
  aps_risk_sales_yuan: number;
  protected_sales_yuan: number;
  direct_14d_cost_saved_yuan: number;
  annualized_roi_yuan: number;
  comparison_rows: ShadowRow[];
  snapshots: ShadowSnapshot[];
  generated_at: string;
}

interface OutboxEntry {
  outbox_id: string;
  connector_id: string;
  idempotency_key: string;
  status: string;
  retry_count: number;
  max_retries: number;
  last_http_code: number;
  last_error: string;
  created_at: string;
  delivered_at: string;
}

interface OutboxStatus {
  summary: { total: number; delivered: number; pending: number; dead_letter: number };
  items: OutboxEntry[];
}

export default function EnterpriseRolloutPanel() {
  const [templates, setTemplates] = useState<TemplateItem[]>([]);
  const [selectedKey, setSelectedKey] = useState<string>('skus');
  const [csvText, setCsvText] = useState<string>('');
  const [validating, setValidating] = useState(false);
  const [valResult, setValResult] = useState<ValidateResult | null>(null);

  const [shadow, setShadow] = useState<ShadowReport | null>(null);
  const [savingSnap, setSavingSnap] = useState(false);

  const [outbox, setOutbox] = useState<OutboxStatus | null>(null);
  const [outboxBusy, setOutboxBusy] = useState<string | null>(null);
  const [idemResult, setIdemResult] = useState<string>('');
  const [banner, setBanner] = useState<{ type: 'ok' | 'err'; text: string } | null>(null);

  const loadAll = useCallback(async () => {
    try {
      const [tplRes, srRes, obRes] = await Promise.all([
        apiGet<{ templates: TemplateItem[] }>('/rollout/templates'),
        apiGet<ShadowReport>('/rollout/shadow-run-report'),
        apiGet<OutboxStatus>('/rollout/outbox-status'),
      ]);
      const list = tplRes.templates || [];
      setTemplates(list);
      if (list.length > 0 && !csvText) {
        setCsvText(list[0].dirty_sample_csv || '');
      }
      setShadow(srRes);
      setOutbox(obRes);
    } catch (e) {
      setBanner({ type: 'err', text: `加载上线交付中心失败：${e instanceof Error ? e.message : String(e)}` });
    }
  }, [csvText]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  async function handleValidate() {
    setValidating(true);
    setBanner(null);
    try {
      const res = await apiPost<ValidateResult>('/rollout/validate-csv', {
        template_key: selectedKey,
        csv_text: csvText,
      });
      setValResult(res);
      setBanner({
        type: res.ready_to_import ? 'ok' : 'err',
        text: res.ready_to_import
          ? `✅ 预检通过：${res.valid_rows}/${res.total_rows} 行合规（100%），可直接安全入库`
          : `⚠️ 拦截到 ${res.error_count} 处错误、${res.warning_count} 处警告（合规率 ${res.pass_rate_pct}%），请按修复建议修正后再入库`,
      });
    } catch (e) {
      setBanner({ type: 'err', text: `脏数据预检失败：${e instanceof Error ? e.message : String(e)}` });
    } finally {
      setValidating(false);
    }
  }

  async function handleSaveSnapshot() {
    setSavingSnap(true);
    setBanner(null);
    try {
      const res = await apiPost<{ snapshot: ShadowSnapshot; snapshots: ShadowSnapshot[] }>(
        '/rollout/shadow-run-snapshot',
        { note: 'Shadow Run 平行试运行实测快照' },
      );
      setShadow((prev) => (prev ? { ...prev, snapshots: res.snapshots || prev.snapshots } : prev));
      setBanner({ type: 'ok', text: `📸 已保存本期试运行对账快照：${res.snapshot.snapshot_code}` });
    } catch (e) {
      setBanner({ type: 'err', text: `保存快照失败：${e instanceof Error ? e.message : String(e)}` });
    } finally {
      setSavingSnap(false);
    }
  }

  function handleExportShadowCsv() {
    if (!shadow) return;
    downloadCsv(
      [
        ['核心指标', '传统Excel手工', '本平台APS实测', '差值与量化收益', '核算依据'],
        ...shadow.comparison_rows.map((r) => [r.metric, r.excel_val, r.aps_val, r.delta, r.basis]),
      ],
      `shadow_run_roi_${new Date().toISOString().slice(0, 10)}.csv`,
    );
  }

  async function handleRetryOutbox(outboxId: string) {
    setOutboxBusy(outboxId);
    setBanner(null);
    try {
      const res = await apiPost<{ item: OutboxEntry; status: OutboxStatus }>(
        `/rollout/outbox/${encodeURIComponent(outboxId)}/retry`,
        {},
      );
      setOutbox(res.status);
      setBanner({ type: 'ok', text: `✅ Outbox 记录 ${outboxId} 已重放并送达（HTTP ${res.item.last_http_code}）` });
    } catch (e) {
      setBanner({ type: 'err', text: `重放失败：${e instanceof Error ? e.message : String(e)}` });
    } finally {
      setOutboxBusy(null);
    }
  }

  async function handleTestIdempotency() {
    setOutboxBusy('__idem__');
    setBanner(null);
    try {
      const res = await apiPost<{
        idempotency_key: string;
        first_outbox_id: string;
        second_outbox_id: string;
        duplicate_blocked: boolean;
        status: OutboxStatus;
      }>('/rollout/outbox/test-idempotency', {});
      setOutbox(res.status);
      const msg = res.duplicate_blocked
        ? `✅ 幂等防重校验通过：同一幂等键（${res.idempotency_key}）连续投递 2 次均命中同一记录 ${res.first_outbox_id}，0 重复入库`
        : '❌ 幂等校验未拦截重复投递';
      setIdemResult(msg);
      setBanner({ type: res.duplicate_blocked ? 'ok' : 'err', text: msg });
    } catch (e) {
      setBanner({ type: 'err', text: `幂等测试失败：${e instanceof Error ? e.message : String(e)}` });
    } finally {
      setOutboxBusy(null);
    }
  }

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }} data-testid="v136-rollout-root">
      {banner && (
        <div
          style={{
            padding: '10px 14px',
            borderRadius: 8,
            fontSize: 13,
            fontWeight: 600,
            background: banner.type === 'ok' ? '#ecfdf5' : '#fef2f2',
            color: banner.type === 'ok' ? '#065f46' : '#991b1b',
            border: `1px solid ${banner.type === 'ok' ? '#6ee7b7' : '#fecaca'}`,
          }}
        >
          {banner.text}
        </div>
      )}

      {/* 1. 5 张标准主数据模板 + 脏数据预检器 */}
      <section className="card" style={{ padding: 16 }} data-testid="v136-templates-section">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 10 }}>
          <div>
            <h3 style={{ margin: 0, fontSize: 15 }}>① 5 张标准主数据导入模板与脏数据预检器</h3>
            <p style={{ margin: '4px 0 0', fontSize: 12, color: '#64748b' }}>
              开箱下载标准 UTF-8 CSV 模板；入库前自动拦截缺列、重复主键、负库存/负保质期、BOM 孤儿与自引用、交期倒挂等脏数据。
            </p>
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 10, marginBottom: 14 }}>
          {templates.map((t) => {
            const active = selectedKey === t.key;
            return (
              <div
                key={t.key}
                style={{
                  padding: 12,
                  borderRadius: 8,
                  border: `1px solid ${active ? '#2563eb' : '#e2e8f0'}`,
                  background: active ? '#eff6ff' : '#ffffff',
                  display: 'flex',
                  flexDirection: 'column',
                  gap: 6,
                }}
              >
                <div style={{ fontSize: 13, fontWeight: 700, color: '#0f172a' }}>{t.name}</div>
                <div style={{ fontSize: 11, color: '#475569', lineHeight: 1.45, flex: 1 }}>{t.desc}</div>
                <div style={{ fontSize: 11, color: '#64748b' }}>必填列：{t.required_cols.join(', ')}</div>
                <div style={{ display: 'flex', gap: 6, marginTop: 4 }}>
                  <a
                    className="btn btn-sm"
                    href={`/api/v1/rollout/templates/${encodeURIComponent(t.key)}/download`}
                    download={t.filename}
                    style={{ fontSize: 11, padding: '3px 8px', textDecoration: 'none' }}
                  >
                    ⬇ 下载模板
                  </a>
                  <button
                    type="button"
                    className="btn btn-sm"
                    data-testid={`v136-load-dirty-${t.key}`}
                    onClick={() => {
                      setSelectedKey(t.key);
                      setCsvText(t.dirty_sample_csv);
                      setValResult(null);
                    }}
                    style={{ fontSize: 11, padding: '3px 8px' }}
                  >
                    🧪 载入脏样本
                  </button>
                </div>
              </div>
            );
          })}
        </div>

        <div style={{ display: 'flex', gap: 10, alignItems: 'center', marginBottom: 8, flexWrap: 'wrap' }}>
          <label style={{ fontSize: 12, fontWeight: 600 }}>当前校验模板：</label>
          <select
            className="text-input"
            value={selectedKey}
            onChange={(e) => {
              const k = e.target.value;
              setSelectedKey(k);
              const found = templates.find((x) => x.key === k);
              if (found) setCsvText(found.dirty_sample_csv);
            }}
            style={{ width: 260, fontSize: 12 }}
          >
            {templates.map((t) => (
              <option key={t.key} value={t.key}>{t.name}</option>
            ))}
          </select>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            data-testid="v136-validate-btn"
            disabled={validating}
            onClick={() => void handleValidate()}
          >
            {validating ? '预检中…' : '🔍 开始脏数据预检'}
          </button>
        </div>

        <textarea
          className="text-input"
          data-testid="v136-csv-input"
          rows={4}
          value={csvText}
          onChange={(e) => setCsvText(e.target.value)}
          placeholder="粘贴 CSV 内容或点击上方「🧪 载入脏样本」进行脏数据拦截测试…"
          style={{ width: '100%', fontFamily: 'monospace', fontSize: 12, marginBottom: 10 }}
        />

        {valResult && (
          <div data-testid="v136-validate-result">
            <div style={{ display: 'flex', gap: 16, fontSize: 12, fontWeight: 600, marginBottom: 8 }}>
              <span>总行数：{valResult.total_rows}</span>
              <span style={{ color: '#059669' }}>合规行：{valResult.valid_rows}（{valResult.pass_rate_pct}%）</span>
              <span style={{ color: '#dc2626' }}>拦截错误：{valResult.error_count}</span>
              <span style={{ color: '#d97706' }}>风险警告：{valResult.warning_count}</span>
              <span>放行状态：{valResult.ready_to_import ? '✅ 允许入库' : '⛔ 已拦截阻断'}</span>
            </div>
            {valResult.issues.length > 0 && (
              <table className="data-table" style={{ width: '100%', fontSize: 12 }}>
                <thead>
                  <tr>
                    <th style={{ width: 60 }}>行号</th>
                    <th style={{ width: 120 }}>字段</th>
                    <th style={{ width: 70 }}>级别</th>
                    <th>拦截原因</th>
                    <th>修复建议</th>
                  </tr>
                </thead>
                <tbody>
                  {valResult.issues.map((iss, i) => (
                    <tr key={`${iss.row}-${iss.field}-${i}`}>
                      <td>第 {iss.row} 行</td>
                      <td><code>{iss.field}</code></td>
                      <td>
                        <span
                          style={{
                            padding: '1px 6px',
                            borderRadius: 4,
                            fontSize: 11,
                            fontWeight: 700,
                            background: iss.severity === 'ERROR' ? '#fee2e2' : '#fef3c7',
                            color: iss.severity === 'ERROR' ? '#991b1b' : '#92400e',
                          }}
                        >
                          {iss.severity}
                        </span>
                      </td>
                      <td>{iss.message}</td>
                      <td style={{ color: '#475569' }}>{iss.fix}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        )}
      </section>

      {/* 2. Shadow Run 试运行 ROI 对账战报 */}
      <section className="card" style={{ padding: 16 }} data-testid="v136-shadow-section">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, flexWrap: 'wrap', gap: 8 }}>
          <div>
            <h3 style={{ margin: 0, fontSize: 15 }}>② Shadow Run 平行试运行 ROI 对账战报（传统 Excel 手工 vs 本平台 APS）</h3>
            <p style={{ margin: '4px 0 0', fontSize: 12, color: '#64748b' }}>
              基于当前 14 天真实排程库实时核算（纯销售金额与停机工时口径），供正式切换前向厂长与管理层汇报量化收益。
            </p>
          </div>
          <div style={{ display: 'flex', gap: 8 }}>
            <button
              type="button"
              className="btn btn-primary btn-sm"
              data-testid="v136-save-snapshot-btn"
              disabled={savingSnap}
              onClick={() => void handleSaveSnapshot()}
            >
              {savingSnap ? '保存中…' : '📸 保存本期试运行快照'}
            </button>
            <button type="button" className="btn btn-sm" onClick={handleExportShadowCsv}>
              ⬇ 导出战报 CSV
            </button>
          </div>
        </div>

        {shadow && (
          <>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(4, 1fr)', gap: 10, marginBottom: 12 }}>
              <div style={{ padding: 12, borderRadius: 8, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <div style={{ fontSize: 11, color: '#64748b' }}>OTD 交付率提升</div>
                <div style={{ fontSize: 20, fontWeight: 700, color: '#059669' }}>+{shadow.otd_gain_pct.toFixed(1)} pp</div>
                <div style={{ fontSize: 11, color: '#475569' }}>{shadow.excel_otd_pct}% → {shadow.aps_otd_pct}%</div>
              </div>
              <div style={{ padding: 12, borderRadius: 8, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <div style={{ fontSize: 11, color: '#64748b' }}>14 天换线/CIP 节省</div>
                <div style={{ fontSize: 20, fontWeight: 700, color: '#2563eb' }}>{shadow.changeover_saved_h.toFixed(1)} h</div>
                <div style={{ fontSize: 11, color: '#475569' }}>{shadow.excel_changeover_h}h → {shadow.aps_changeover_h}h</div>
              </div>
              <div style={{ padding: 12, borderRadius: 8, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
                <div style={{ fontSize: 11, color: '#64748b' }}>守住涉险销售金额</div>
                <div style={{ fontSize: 20, fontWeight: 700, color: '#0f172a' }}>¥{Math.round(shadow.protected_sales_yuan).toLocaleString()}</div>
                <div style={{ fontSize: 11, color: '#475569' }}>纯销售金额口径</div>
              </div>
              <div style={{ padding: 12, borderRadius: 8, background: '#ecfdf5', border: '1px solid #6ee7b7' }}>
                <div style={{ fontSize: 11, color: '#065f46' }}>年化直接降本 ROI 估算</div>
                <div style={{ fontSize: 20, fontWeight: 700, color: '#047857' }}>¥{Math.round(shadow.annualized_roi_yuan).toLocaleString()}</div>
                <div style={{ fontSize: 11, color: '#065f46' }}>14天直省 ¥{Math.round(shadow.direct_14d_cost_saved_yuan).toLocaleString()} × 26周期</div>
              </div>
            </div>

            <table className="data-table" style={{ width: '100%', fontSize: 12, marginBottom: 12 }}>
              <thead>
                <tr>
                  <th>核心对账指标</th>
                  <th>传统 Excel 手工基线</th>
                  <th>本平台 APS 实测</th>
                  <th>差值 / 量化收益</th>
                  <th>白盒核算依据</th>
                </tr>
              </thead>
              <tbody>
                {shadow.comparison_rows.map((r) => (
                  <tr key={r.metric}>
                    <td style={{ fontWeight: 600 }}>{r.metric}</td>
                    <td>{r.excel_val}</td>
                    <td style={{ fontWeight: 700, color: '#1d4ed8' }}>{r.aps_val}</td>
                    <td style={{ fontWeight: 700, color: '#059669' }}>{r.delta}</td>
                    <td style={{ color: '#475569' }}>{r.basis}</td>
                  </tr>
                ))}
              </tbody>
            </table>

            <div style={{ fontSize: 12, fontWeight: 600, marginBottom: 6 }} data-testid="v136-snapshot-count">
              已留存试运行快照：{shadow.snapshots.length} 期
            </div>
            {shadow.snapshots.length > 0 && (
              <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                {shadow.snapshots.slice(0, 5).map((s) => (
                  <span
                    key={s.id}
                    style={{
                      fontSize: 11,
                      padding: '4px 8px',
                      borderRadius: 6,
                      background: '#f1f5f9',
                      border: '1px solid #cbd5e1',
                    }}
                  >
                    {s.snapshot_code} · OTD +{s.otd_gain_pct}pp · 年化 ROI ¥{Math.round(s.annualized_roi_yuan).toLocaleString()}（{s.created_at}）
                  </span>
                ))}
              </div>
            )}
          </>
        )}
      </section>

      {/* 3. ERP/MES Outbox 回写加固 */}
      <section className="card" style={{ padding: 16 }} data-testid="v136-outbox-section">
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12, flexWrap: 'wrap', gap: 8 }}>
          <div>
            <h3 style={{ margin: 0, fontSize: 15 }}>③ ERP / MES Outbox 回写加固（死信队列监控、一键重放与幂等防重）</h3>
            <p style={{ margin: '4px 0 0', fontSize: 12, color: '#64748b' }}>
              所有工单下发与报工回写均落盘 Outbox 幂等队列表，断网或目标系统超时自动转死信队列，支持一键安全重放不重单。
            </p>
          </div>
          <button
            type="button"
            className="btn btn-sm"
            data-testid="v136-idempotency-btn"
            disabled={outboxBusy !== null}
            onClick={() => void handleTestIdempotency()}
          >
            🛡️ 测试幂等防重
          </button>
        </div>

        {idemResult && (
          <div
            data-testid="v136-idem-result"
            style={{
              marginBottom: 10,
              padding: '8px 12px',
              borderRadius: 6,
              background: '#eff6ff',
              border: '1px solid #93c5fd',
              fontSize: 12,
              color: '#1e3a8a',
              fontWeight: 600,
            }}
          >
            {idemResult}
          </div>
        )}

        {outbox && (
          <>
            <div style={{ display: 'flex', gap: 16, fontSize: 12, fontWeight: 600, marginBottom: 10 }}>
              <span>总投递：{outbox.summary.total}</span>
              <span style={{ color: '#059669' }}>已送达：{outbox.summary.delivered}</span>
              <span style={{ color: '#d97706' }}>待重试：{outbox.summary.pending}</span>
              <span style={{ color: '#dc2626' }}>死信待处理：{outbox.summary.dead_letter}</span>
            </div>
            <table className="data-table" style={{ width: '100%', fontSize: 12 }}>
              <thead>
                <tr>
                  <th>Outbox ID</th>
                  <th>目标连接器</th>
                  <th>幂等键</th>
                  <th>状态</th>
                  <th>重试 / HTTP</th>
                  <th>错误信息 / 送达时间</th>
                  <th style={{ width: 110 }}>操作</th>
                </tr>
              </thead>
              <tbody>
                {outbox.items.map((item) => (
                  <tr key={item.outbox_id} data-outbox-row={item.outbox_id}>
                    <td><code>{item.outbox_id}</code></td>
                    <td>{item.connector_id}</td>
                    <td><code style={{ fontSize: 11 }}>{item.idempotency_key}</code></td>
                    <td>
                      <span
                        data-outbox-status={item.status}
                        style={{
                          padding: '2px 6px',
                          borderRadius: 4,
                          fontSize: 11,
                          fontWeight: 700,
                          background: item.status === 'delivered' ? '#dcfce7' : item.status === 'dead_letter' ? '#fee2e2' : '#fef3c7',
                          color: item.status === 'delivered' ? '#166534' : item.status === 'dead_letter' ? '#991b1b' : '#92400e',
                        }}
                      >
                        {item.status === 'delivered' ? '已送达' : item.status === 'dead_letter' ? '死信队列' : '待重试'}
                      </span>
                    </td>
                    <td>{item.retry_count}/{item.max_retries} · HTTP {item.last_http_code || '—'}</td>
                    <td style={{ color: item.last_error ? '#b91c1c' : '#475569' }}>
                      {item.last_error || item.delivered_at || item.created_at}
                    </td>
                    <td>
                      {item.status !== 'delivered' ? (
                        <button
                          type="button"
                          className="btn btn-primary btn-sm"
                          data-testid="v136-retry-btn"
                          disabled={outboxBusy === item.outbox_id}
                          onClick={() => void handleRetryOutbox(item.outbox_id)}
                          style={{ fontSize: 11, padding: '3px 8px' }}
                        >
                          🔄 重放恢复
                        </button>
                      ) : (
                        <span style={{ fontSize: 11, color: '#059669' }}>✓ 已闭环</span>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </>
        )}
      </section>
    </div>
  );
}
