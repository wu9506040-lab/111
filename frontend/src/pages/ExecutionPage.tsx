import { useEffect, useState } from 'react';
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  LabelList,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { apiGet, apiPost, exportDownloadUrl, fmtNum } from '../api/client';
import { ChartLegendBar, ChartTooltipCard } from '../components/ChartUtils';
import { InfoTip } from '../components/InfoTip';
import { useAppContext } from '../store/AppContext';
import { stripLinePrefix } from '../utils/terminology';

interface ExecutionData {
  kpis: {
    plan_achieve_pct: number;
    on_time_finish_pct: number;
    dev_hours: number;
    lost_hours_total: number;
    active_work_orders: number;
    shortage_work_orders: number;
  };
  line_performance: {
    line_code: string;
    line_name: string;
    plan_hours: number;
    actual_hours: number;
    dev_hours: number;
    plan_qty: number;
    actual_qty: number;
    achieve_pct: number;
    status: string;
  }[];
  rate_calibrations?: {
    line_code: string;
    line_name: string;
    report_count: number;
    configured_net_rate: number;
    actual_mes_rate: number;
    drift_pct: number;
    suggested_net_rate: number;
    needs_calibration: boolean;
  }[];
  causes: {
    cause_code: string;
    category: string;
    description: string;
    lost_hours: number;
    share: number;
    owner_dept: string;
    improvement: string;
  }[];
  reports: {
    mo_id: string;
    line_code: string;
    line_name: string;
    sku_id: string;
    sku_name: string;
    plan_qty: number;
    actual_qty: number;
    plan_hours: number;
    actual_hours: number;
    on_time_flag: string;
    dev_cause: string;
    report_date: string;
  }[];
}

export default function ExecutionPage() {
  const { factory, version, refreshTick, refreshAll, askAiWith, pushToast } = useAppContext();
  const [data, setData] = useState<ExecutionData | null>(null);
  const [loading, setLoading] = useState(true);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err' | 'info'; text: string } | null>(null);
  const [busyCode, setBusyCode] = useState<string | null>(null);
  const [replanning, setReplanning] = useState(false);
  const [repMo, setRepMo] = useState('');
  const [repQty, setRepQty] = useState('');
  const [repHours, setRepHours] = useState('');
  const [repCause, setRepCause] = useState('正常');
  const [submittingRep, setSubmittingRep] = useState(false);
  const [calibratingLine, setCalibratingLine] = useState<string | null>(null);

  const handleCalibrateRate = async (lineCode: string, suggestedRate: number) => {
    setCalibratingLine(lineCode);
    try {
      const res = await apiPost<{ line_code: string; old_net_rate: number; new_net_rate: number }>('/execution/calibrate-rate', {
        line_code: lineCode,
        new_net_rate: suggestedRate,
      });
      pushToast('ok', `产线标准速度已校准：${res.old_net_rate} → ${res.new_net_rate} 件/小时，后续排产立即生效`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setCalibratingLine(null);
    }
  };

  useEffect(() => {
    setLoading(true);
    apiGet<ExecutionData>('/execution/overview', { factory })
      .then((res) => {
        setData(res);
        if (!repMo && res.reports.length > 0) {
          setRepMo(res.reports[0].mo_id);
          setRepQty(String(res.reports[0].actual_qty));
          setRepHours(String(res.reports[0].actual_hours));
        }
      })
      .catch((e: Error) => setBanner({ type: 'err', text: e.message }))
      .finally(() => setLoading(false));
  }, [factory, refreshTick]);

  const handleSubmitReport = async () => {
    if (!repMo.trim()) return;
    setSubmittingRep(true);
    setBanner(null);
    try {
      const res = await apiPost<{ mo_id: string; achieve_pct: number; dev_hours: number }>('/execution/reports', {
        mo_id: repMo.trim(),
        actual_qty: Number(repQty) || 0,
        actual_hours: Number(repHours) || 0,
        dev_cause: repCause,
      });
      pushToast('ok', `报工已保存：计划达成率 ${res.achieve_pct}%，耗时偏差 ${res.dev_hours > 0 ? '+' : ''}${res.dev_hours} 小时`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setSubmittingRep(false);
    }
  };

  const handleFeedback = async (causeCode: string) => {
    setBusyCode(causeCode);
    setBanner(null);
    try {
      const res = await apiPost<{ applied_action: string }>('/execution/feedback', {
        cause_code: causeCode,
        actor: '生产主管',
      });
      setBanner({ type: 'ok', text: `偏差已回流：${res.applied_action}` });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setBusyCode(null);
    }
  };

  const handleRollingReplan = async () => {
    setReplanning(true);
    setBanner(null);
    try {
      const res = await apiPost<{
        plan_id: string;
        frozen_kept: number;
        reoptimized_jobs: number;
        otd_pct: number;
      }>('/execution/rolling-replan', {});
      setBanner({
        type: 'ok',
        text: `滚动重排完成（${res.plan_id}）：锁定冻结工单 ${res.frozen_kept} 单，重排未冻结 ${res.reoptimized_jobs} 单，准时率 ${res.otd_pct}%`,
      });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setReplanning(false);
    }
  };

  if (loading && !data) {
    return <div className="card">正在加载执行闭环数据...</div>;
  }
  if (!data) {
    return <div className="banner banner-err">{banner?.text || '暂无执行报工数据'}</div>;
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h1 style={{ display: 'flex', alignItems: 'center' }}>
            车间执行与报工台
            <InfoTip
              title="车间执行闭环"
              text="追踪各产线达成进度、录入工单实际产出与工时，并将实测停机与节拍偏差一键回流给计划部校准。"
            />
          </h1>
        </div>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
          <button className="btn btn-soft" onClick={() => askAiWith('上周达成率低的原因是什么？哪些车间瓶颈最值得先改进？')}>
            偏差诊断
          </button>
          <a
            className="btn"
            href={exportDownloadUrl('execution', factory, version)}
            style={{ textDecoration: 'none' }}
          >
            ↓ 导出报工报表
          </a>
          <button
            className="btn btn-sm"
            disabled={replanning}
            onClick={() => void handleRollingReplan()}
            title="将最新报工进度同步给计划部触发未冻结工单滚动重排"
          >
            {replanning ? '同步中...' : '通知计划部滚动重排'}
          </button>
        </div>
      </div>

      {banner && <div className={`banner banner-${banner.type}`}>{banner.text}</div>}

      <div className="kpi-grid-4">
        <div className="kpi-card">
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              计划数量达成率
              <InfoTip text="按实际报工产量占计划产量的比例计算，92% 为达标红线。" />
            </span>
            <span className={`pill ${data.kpis.plan_achieve_pct >= 92 ? 'pill-ok' : 'pill-warn'}`}>
              {data.kpis.plan_achieve_pct >= 92 ? '达标' : '偏低'}
            </span>
          </div>
          <div className="kpi-value">{data.kpis.plan_achieve_pct}%</div>
          <div className="kpi-meta">车间综合达成水平</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              工单按期完工率
              <InfoTip text="按近期已完工报工工单中未超期交付的占比统计。" />
            </span>
            <span className={`pill ${data.kpis.on_time_finish_pct >= 85 ? 'pill-ok' : 'pill-warn'}`}>
              实绩报工
            </span>
          </div>
          <div className="kpi-value">{data.kpis.on_time_finish_pct}%</div>
          <div className="kpi-meta">上周共 {data.reports.length} 张工单</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              累计工时偏差
              <InfoTip text="按实际耗用工时减去计划工时汇总：正数代表超耗，负数代表效率提升节余。" />
            </span>
            <span className={`pill ${data.kpis.lost_hours_total > 0 ? 'pill-risk' : 'pill-ok'}`}>
              {data.kpis.lost_hours_total > 0 ? `净损失 ${data.kpis.lost_hours_total}h` : `净节约 ${Math.abs(data.kpis.lost_hours_total)}h`}
            </span>
          </div>
          <div className="kpi-value" style={{ color: data.kpis.lost_hours_total > 0 ? 'var(--risk)' : 'var(--ok)' }}>
            {data.kpis.dev_hours > 0 ? '+' : ''}
            {data.kpis.dev_hours} h
          </div>
          <div className="kpi-meta">{data.kpis.dev_hours > 0 ? '较计划超耗' : '较计划节余'}</div>
        </div>
        <div className="kpi-card">
          <div className="kpi-label">
            <span style={{ display: 'inline-flex', alignItems: 'center' }}>
              在制 / 缺料工单
              <InfoTip text="缺料工单会被系统硬拦截在主排程之外，待物料到货齐套后再放行上线。" />
            </span>
            <span className={`pill ${data.kpis.shortage_work_orders > 0 ? 'pill-risk' : 'pill-ok'}`}>
              齐套监控
            </span>
          </div>
          <div className="kpi-value">
            {data.kpis.active_work_orders} / <span style={{ color: 'var(--risk)' }}>{data.kpis.shortage_work_orders}</span>
          </div>
          <div className="kpi-meta">缺料自动拦截保护</div>
        </div>
      </div>

      <div className="grid-12" style={{ marginBottom: 16 }}>
        <div className="card col-7">
          <div className="card-head">
            <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
              各产线计划达成率对照
              <InfoTip text="按各产线实际产出占计划产量的比例计算；92% 为车间达标红线，低于红线标红提示，悬停柱子可查看件数与工时偏差。" />
            </h3>
          </div>
          <ChartLegendBar
            unitNote="%"
            items={[
              { label: '≥ 92% 达标', color: '#2563eb', kind: 'bar' },
              { label: '< 92% 预警', color: '#dc2626', kind: 'bar' },
              { label: '92% 达标红线', color: '#dc2626', kind: 'dashed' },
            ]}
          />
          <div style={{ width: '100%', height: 255 }}>
            <ResponsiveContainer>
              <BarChart data={data.line_performance} margin={{ top: 24, right: 20, left: 6, bottom: 4 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                <XAxis dataKey="line_name" tick={{ fontSize: 12, fill: '#334155' }} tickLine={false} axisLine={{ stroke: '#cbd5e1' }} />
                <YAxis
                  domain={[0, 110]}
                  ticks={[0, 25, 50, 75, 100]}
                  tick={{ fontSize: 11.5, fill: '#475569' }}
                  tickLine={false}
                  axisLine={false}
                  unit="%"
                  width={48}
                />
                <Tooltip
                  content={({ active, payload }) => {
                    if (!active || !payload || !payload.length) return null;
                    const row = payload[0]?.payload as ExecutionData['line_performance'][number] | undefined;
                    if (!row) return null;
                    const ok = row.achieve_pct >= 92;
                    return (
                      <ChartTooltipCard
                        title={`${row.line_code} · ${row.line_name}`}
                        badge={ok ? '达成达标' : '低于红线'}
                        badgeTone={ok ? 'ok' : 'risk'}
                        rows={[
                          { label: '计划达成率', value: `${row.achieve_pct}%`, color: ok ? '#2563eb' : '#dc2626', bold: true },
                          { label: '实际产出 / 计划', value: `${fmtNum(row.actual_qty, 0)} / ${fmtNum(row.plan_qty, 0)} 件` },
                          { label: '实耗工时 / 计划', value: `${row.actual_hours}h / ${row.plan_hours}h` },
                        ]}
                        footer={
                          row.dev_hours > 0
                            ? `工时超耗 +${row.dev_hours}h（建议核查右侧归因回流）`
                            : `工时节余 ${row.dev_hours}h（产线效率良好）`
                        }
                        footerTone={row.dev_hours > 0 ? 'warn' : 'ok'}
                      />
                    );
                  }}
                />
                <ReferenceLine
                  y={92}
                  stroke="#dc2626"
                  strokeDasharray="4 4"
                  label={{ value: '92% 达标红线', position: 'insideTopRight', fill: '#dc2626', fontSize: 11, fontWeight: 600 }}
                />
                <Bar isAnimationActive={false} dataKey="achieve_pct" radius={[6, 6, 0, 0]} maxBarSize={46}>
                  {data.line_performance.map((row) => (
                    <Cell key={row.line_code} fill={row.achieve_pct >= 92 ? '#2563eb' : '#dc2626'} />
                  ))}
                  <LabelList dataKey="achieve_pct" position="top" formatter={(v: number) => `${v}%`} style={{ fontSize: 11, fill: '#334155', fontWeight: 600 }} />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="card col-5">
          <div className="card-head">
            <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
              工时损失归因与回流
              <InfoTip text="点击右侧「回流修正配置」可将实测偏差写回换线时间或停机日历，自动校准下一轮排产。" />
            </h3>
          </div>
          <div className="list-stack">
            {data.causes.map((c) => (
              <div key={c.cause_code} className="list-item" style={{ alignItems: 'flex-start' }}>
                <div style={{ flex: 1, minWidth: 0 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6, marginBottom: 4 }}>
                    <span className="pill pill-brand">{c.cause_code}</span>
                    <span className="pill pill-neutral">{c.category}</span>
                    <strong style={{ color: c.lost_hours < 0 ? 'var(--ok)' : 'var(--risk)', fontSize: 12.5 }}>
                      {c.lost_hours < 0
                        ? `节约 ${Math.abs(c.lost_hours)}h（效率提升）`
                        : `损失 ${c.lost_hours}h（${(c.share <= 1 ? c.share * 100 : c.share).toFixed(1)}%）`}
                    </strong>
                  </div>
                  <div style={{ fontSize: 12, color: 'var(--ink-2)', marginBottom: 3 }}>{c.description}</div>
                  <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>
                    建议：{c.improvement} · 责任部门：{c.owner_dept}
                  </div>
                </div>
                <button
                  className="btn btn-sm btn-soft"
                  disabled={busyCode === c.cause_code}
                  onClick={() => void handleFeedback(c.cause_code)}
                >
                  {busyCode === c.cause_code ? '回流中...' : '回流修正配置'}
                </button>
              </div>
            ))}
          </div>
        </div>
      </div>

      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head">
          <div>
            <h3 className="card-title">录入 / 更新车间工单报工</h3>
            <div className="card-sub">选择在制工单录入实际完工量与工时，保存后点击「滚动重排」即可按最新进度刷新后续排程</div>
          </div>
        </div>
        <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
          <select
            className="ctx-select"
            style={{ minWidth: 220 }}
            value={repMo}
            onChange={(e) => {
              const id = e.target.value;
              setRepMo(id);
              const hit = data.reports.find((r) => r.mo_id === id);
              if (hit) {
                setRepQty(String(hit.actual_qty));
                setRepHours(String(hit.actual_hours));
                setRepCause(hit.dev_cause || '正常');
              }
            }}
          >
            {data.reports.map((r) => (
              <option key={r.mo_id} value={r.mo_id}>
                {stripLinePrefix(r.line_name, r.line_code)} · {r.sku_name}（计划 {fmtNum(r.plan_qty)} 件）
              </option>
            ))}
          </select>
          <input
            type="number"
            className="text-input tnum"
            style={{ width: 120 }}
            placeholder="实报产量"
            value={repQty}
            onChange={(e) => setRepQty(e.target.value)}
          />
          <input
            type="number"
            step="0.5"
            className="text-input tnum"
            style={{ width: 120 }}
            placeholder="实际工时(h)"
            value={repHours}
            onChange={(e) => setRepHours(e.target.value)}
          />
          <input
            className="text-input"
            style={{ width: 180 }}
            placeholder="偏差原因（正常/设备故障/换线超时）"
            value={repCause}
            onChange={(e) => setRepCause(e.target.value)}
          />
          <button className="btn btn-primary" disabled={submittingRep} onClick={() => void handleSubmitReport()}>
            {submittingRep ? '保存中...' : '保存报工实绩'}
          </button>
        </div>
      </div>

      {/* 车间实绩反哺产线标准速度校准 */}
      {(data.rate_calibrations || []).length > 0 && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-head">
            <div>
              <h3 className="card-title">
                产线实际生产速度自校准
                <InfoTip text="自动比对近期车间报工实际产出速度与系统设定标准速度，偏差超过 6% 时建议一键校准，让排产越来越贴近车间真实速度。" />
              </h3>
              <div className="card-sub">按近期车间真实报工数据校准产线标准速度，校准后自动同步更新排产产能</div>
            </div>
          </div>
          <div className="tbl-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>产线</th>
                  <th className="num">报工样本</th>
                  <th className="num">系统标准速度</th>
                  <th className="num">车间实测速度</th>
                  <th className="num">速度偏差</th>
                  <th className="num">建议校准为</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {(data.rate_calibrations || []).map((c) => (
                  <tr key={c.line_code} title={`产线编码：${c.line_code}`}>
                    <td style={{ fontWeight: 700 }}>{stripLinePrefix(c.line_name, c.line_code)}</td>
                    <td className="num">{c.report_count} 单</td>
                    <td className="num">{c.configured_net_rate} 件/h</td>
                    <td className="num" style={{ fontWeight: 700 }}>{c.actual_mes_rate} 件/h</td>
                    <td className="num">
                      <span className={`pill ${c.needs_calibration ? 'pill-warn' : 'pill-ok'}`}>
                        {c.drift_pct >= 0 ? `+${c.drift_pct}%` : `${c.drift_pct}%`}
                      </span>
                    </td>
                    <td className="num" style={{ fontWeight: 700, color: 'var(--brand)' }}>{c.suggested_net_rate} 件/h</td>
                    <td>
                      <button
                        className={`btn btn-sm ${c.needs_calibration ? 'btn-primary' : ''}`}
                        disabled={calibratingLine === c.line_code}
                        onClick={() => void handleCalibrateRate(c.line_code, c.suggested_net_rate)}
                      >
                        {calibratingLine === c.line_code ? '校准中...' : '一键应用到排产'}
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      <div className="card">
        <div className="card-head">
          <div>
            <h3 className="card-title">工单报工明细</h3>
            <div className="card-sub">按工单粒度追踪计划 vs 实际数量与工时差异</div>
          </div>
          <span className="pill pill-neutral">共 {data.reports.length} 条</span>
        </div>
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr>
                <th>工单号</th>
                <th>产线</th>
                <th>商品名称</th>
                <th className="num">计划数量</th>
                <th className="num">实际报工</th>
                <th className="num">计划工时(h)</th>
                <th className="num">实际工时(h)</th>
                <th>按期完工</th>
                <th>偏差原因</th>
              </tr>
            </thead>
            <tbody>
              {data.reports.map((r) => (
                <tr key={r.mo_id}>
                  <td style={{ fontWeight: 600 }}>{r.mo_id}</td>
                  <td>{stripLinePrefix(r.line_name, r.line_code)}</td>
                  <td title={`商品编号：${r.sku_id}`} style={{ fontWeight: 600 }}>{r.sku_name}</td>
                  <td className="num">{fmtNum(r.plan_qty)}</td>
                  <td className="num">{fmtNum(r.actual_qty)}</td>
                  <td className="num">{r.plan_hours.toFixed(1)}</td>
                  <td className="num">{r.actual_hours.toFixed(1)}</td>
                  <td>
                    <span className={`pill ${r.on_time_flag === '是' ? 'pill-ok' : 'pill-risk'}`}>
                      {r.on_time_flag === '是' ? '按期' : '延期'}
                    </span>
                  </td>
                  <td>{r.dev_cause || '—'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
