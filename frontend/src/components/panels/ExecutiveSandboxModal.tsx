import { useState } from 'react';
import { Bar, BarChart, CartesianGrid, Legend, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import { apiPost, fmtNum } from '../../api/client';
import { useAppContext } from '../../store/AppContext';
import { ModalShell } from './ModalShell';

const SHIFT_LINE_OPTIONS = [
  { code: 'L4', label: 'L4 礼盒线' },
  { code: 'L2', label: 'L2 糕点线' },
  { code: 'L1', label: 'L1 糖果线' },
  { code: 'L3', label: 'L3 坚果线' },
];

export function ExecutiveSandboxModal({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { factory, pushToast } = useAppContext();
  const [growth, setGrowth] = useState(25);
  const [extraLines, setExtraLines] = useState<string[]>(['L4']);
  const [dropTail, setDropTail] = useState(0);
  const [outsource, setOutsource] = useState(0);
  const [running, setRunning] = useState(false);
  const [res, setRes] = useState<any>(null);

  const toggleLine = (code: string) => {
    setExtraLines((prev) => (prev.includes(code) ? prev.filter((x) => x !== code) : [...prev, code]));
  };

  const runSim = async (overrides?: { g?: number; lines?: string[]; drop?: number; out?: number }) => {
    const g = overrides?.g ?? growth;
    const ls = overrides?.lines ?? extraLines;
    const d = overrides?.drop ?? dropTail;
    const o = overrides?.out ?? outsource;
    setGrowth(g);
    setExtraLines(ls);
    setDropTail(d);
    setOutsource(o);
    setRunning(true);
    try {
      const data = await apiPost<any>('/cockpit/sandbox/simulate', {
        demand_growth_pct: g,
        extra_shift_lines: ls,
        drop_tail_skus: d,
        outsource_ratio_pct: o,
        factory,
      });
      setRes(data);
    } catch (e) {
      pushToast('err', e instanceof Error ? e.message : '沙盘推演失败');
    } finally {
      setRunning(false);
    }
  };

  const chartData = res?.chart_spec?.data || (res ? [
    { metric: '排程准时率%', before: res.comparison.otd_before, after: res.comparison.otd_after },
    { metric: '产线负荷%', before: res.comparison.load_before, after: res.comparison.load_after },
  ] : []);

  const costParts = res?.comparison?.cost_breakdown
    ? [
        { label: '加班成本变动', val: Number(res.comparison.cost_breakdown.overtime_delta || 0), color: '#2563eb' },
        { label: '增开夜班班组费', val: Number(res.comparison.cost_breakdown.extra_shift_cost || 0), color: '#7c3aed' },
        { label: '外协加工费', val: Number(res.comparison.cost_breakdown.outsource_cost || 0), color: '#d97706' },
      ]
    : [];

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      width={820}
      title="老板战略经营沙盘推演（纯事务沙箱 · 零污染）"
      subtitle="真实联动 S&OP、多级 BOM 采购与 14 天排程，推演结束强制回滚，绝不改坏线上任何数据"
    >
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
        <button className="btn btn-sm btn-soft" onClick={() => void runSim({ g: 30, lines: [], drop: 0, out: 0 })}>
          预设 1：大促冲量 +30% 压测
        </button>
        <button className="btn btn-sm btn-soft" onClick={() => void runSim({ g: 20, lines: ['L4'], drop: 0, out: 25 })}>
          预设 2：L4 增夜班 + 25% 外协
        </button>
        <button className="btn btn-sm btn-soft" onClick={() => void runSim({ g: 0, lines: [], drop: 2, out: 0 })}>
          预设 3：砍掉垫底 2 款长尾 SKU
        </button>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 10 }}>
        <label className="field-label">
          需求增减 (%)
          <input className="text-input" type="number" value={growth} onChange={(e) => setGrowth(Number(e.target.value))} />
        </label>
        <label className="field-label">
          礼盒外协比例 (%)
          <input className="text-input" type="number" min={0} max={50} value={outsource} onChange={(e) => setOutsource(Number(e.target.value))} />
        </label>
        <label className="field-label">
          砍掉尾部长尾 SKU 数
          <input className="text-input" type="number" min={0} max={5} value={dropTail} onChange={(e) => setDropTail(Number(e.target.value))} />
        </label>
      </div>

      <div className="field-label">
        <span>增开夜班产线（支持多选组合）</span>
        <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', marginTop: 2 }}>
          {SHIFT_LINE_OPTIONS.map((opt) => {
            const active = extraLines.includes(opt.code);
            return (
              <button
                key={opt.code}
                type="button"
                className={`chip-toggle ${active ? 'active' : ''}`}
                onClick={() => toggleLine(opt.code)}
              >
                {active ? '✓ ' : '+ '}
                {opt.label}
              </button>
            );
          })}
          {extraLines.length > 0 && (
            <button type="button" className="btn btn-sm btn-ghost" onClick={() => setExtraLines([])}>
              清空夜班
            </button>
          )}
        </div>
      </div>

      <div>
        <button className="btn btn-primary" disabled={running} onClick={() => void runSim()}>
          {running ? '沙箱全链路推演中…' : '开始沙盘推演'}
        </button>
      </div>

      {res && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <div className="banner banner-info" style={{ marginBottom: 0 }}>
            <strong>战略沙盘结论：</strong>
            {res.strategic_advice}
          </div>

          <div className="kpi-grid-4" style={{ marginBottom: 0 }}>
            <div className="kpi-card">
              <div className="kpi-label">排程准时率 OTD</div>
              <div className="kpi-value tnum" style={{ fontSize: 18 }}>
                {res.comparison.otd_before}% → {res.comparison.otd_after}%
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">平均产线负荷</div>
              <div className="kpi-value tnum" style={{ fontSize: 18 }}>
                {res.comparison.load_before}% → {res.comparison.load_after}%
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">紧急催料项</div>
              <div className="kpi-value tnum" style={{ fontSize: 18 }}>
                {res.comparison.urgent_proc_before} → {res.comparison.urgent_proc_after}
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">综合增量成本</div>
              <div className="kpi-value tnum" style={{ fontSize: 18, color: res.comparison.extra_cost_total > 0 ? 'var(--warn)' : 'var(--ok)' }}>
                ¥{fmtNum(res.comparison.extra_cost_total)}
              </div>
            </div>
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: '1.35fr 1fr', gap: 12 }}>
            <div style={{ border: '1px solid var(--line)', borderRadius: 10, padding: 12, background: 'var(--surface-alt)' }}>
              <div style={{ fontSize: 12, fontWeight: 700, color: 'var(--ink)', marginBottom: 8 }}>现状 vs 沙盘核心指标对比（%）</div>
              <div style={{ width: '100%', height: 170 }}>
                <ResponsiveContainer width="100%" height="100%">
                  <BarChart data={chartData} margin={{ top: 6, right: 10, left: -12, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" />
                    <XAxis dataKey="metric" tick={{ fontSize: 11 }} />
                    <YAxis tick={{ fontSize: 11 }} domain={[0, 120]} />
                    <Tooltip />
                    <Legend wrapperStyle={{ fontSize: 11 }} />
                    <Bar dataKey="before" name="当前现状" fill="#94a3b8" radius={[4, 4, 0, 0]} />
                    <Bar dataKey="after" name="沙盘推演" fill="#2563eb" radius={[4, 4, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div style={{ border: '1px solid var(--line)', borderRadius: 10, padding: 12, background: 'var(--surface-alt)', display: 'flex', flexDirection: 'column', justifyContent: 'space-between' }}>
              <div style={{ fontSize: 12, fontWeight: 700, color: 'var(--ink)', marginBottom: 8 }}>增量成本三项拆分</div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                {costParts.map((cp) => (
                  <div key={cp.label} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', fontSize: 12.5 }}>
                    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6, color: 'var(--ink-2)' }}>
                      <span style={{ width: 8, height: 8, borderRadius: 99, background: cp.color }} />
                      {cp.label}
                    </span>
                    <strong className="tnum">¥{fmtNum(cp.val)}</strong>
                  </div>
                ))}
              </div>
              <div style={{ marginTop: 10, paddingTop: 8, borderTop: '1px dashed var(--line)', fontSize: 11.5, color: 'var(--muted)' }}>
                沙箱已自动执行 SQLite SAVEPOINT 回滚，线上排程与预测数据零改动。
              </div>
            </div>
          </div>
        </div>
      )}
    </ModalShell>
  );
}
