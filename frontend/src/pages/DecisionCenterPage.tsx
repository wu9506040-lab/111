import { useCallback, useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiGet } from '../api/client';
import { useAppContext } from '../store/AppContext';

interface DecisionRow {
  id: string;
  category: 'delivery' | 'shortage' | 'breakdown' | 'constraint' | 'alert';
  severity: 'high' | 'medium';
  title: string;
  detail: string;
  salesImpactYuan: number;
  targetPath: string;
  actionLabel: string;
}

interface IntelItem {
  id?: string | number;
  title?: string;
  summary?: string;
  severity?: string;
  category?: string;
  published_at?: string;
}

function fmtNum(v: number | null | undefined, digits = 0): string {
  const n = Number(v ?? 0);
  if (!Number.isFinite(n)) return '0';
  return n.toLocaleString('zh-CN', { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export default function DecisionCenterPage() {
  const navigate = useNavigate();
  const { factory, refreshTick, startSandbox } = useAppContext();
  const [rows, setRows] = useState<DecisionRow[]>([]);
  const [intelItems, setIntelItems] = useState<IntelItem[]>([]);
  const [bdCount, setBdCount] = useState(0);
  const [loading, setLoading] = useState(true);
  const [catFilter, setCatFilter] = useState<'all' | DecisionRow['category']>('all');

  const loadAll = useCallback(async () => {
    setLoading(true);
    try {
      const [cockpitRes, apsRes, intelRes] = await Promise.all([
        apiGet<{ alerts?: Array<{ id?: string; title?: string; detail?: string; summary?: string; severity?: string; action_path?: string }> }>('/cockpit/overview', { factory }),
        apiGet<{
          active_plan?: {
            items?: Array<{
              mo_id: string;
              sku_name: string;
              line_code: string;
              plan_qty: number;
              status: string;
              on_time?: boolean;
              kitting_status?: string;
              due_date?: string;
              revenue_yuan?: number;
              unit_price?: number;
              secondary_conflict_names?: string[];
              qms_quarantined_qty?: number;
            }>;
            maint_blocks?: Array<{ id?: number; line_code: string; event_category?: string; down_type?: string; label?: string; impact_h?: number; confirm_stage?: string }>;
          };
        }>('/aps/overview', { factory, horizon_days: 14 }),
        apiGet<{ items?: IntelItem[] }>('/intel/feed', { limit: 8 }).catch(() => ({ items: [] })),
      ]);

      const next: DecisionRow[] = [];
      const apsItems = apsRes?.active_plan?.items || [];
      const maints = apsRes?.active_plan?.maint_blocks || [];
      const activeBds = maints.filter((m) => m.event_category === 'BD' || String(m.down_type || '').includes('故障'));
      setBdCount(activeBds.length);

      activeBds.forEach((bd, idx) => {
        next.push({
          id: `bd-${bd.id ?? idx}`,
          category: 'breakdown',
          severity: 'high',
          title: `${bd.line_code} 产线突发故障（${bd.confirm_stage || 'T0_REPORTED'}）`,
          detail: `${bd.label || '突发停机'} · 预计影响 ${bd.impact_h ?? 4}h`,
          salesImpactYuan: Number(bd.impact_h || 4) * 6800,
          targetPath: '/aps',
          actionLabel: '推进 T0–T3',
        });
      });

      apsItems.forEach((it) => {
        const rev = Number(it.revenue_yuan || 0) || Number(it.plan_qty || 0) * Number(it.unit_price || 68);
        if (it.on_time === false || it.status.includes('延') || it.status.includes('溢') || it.status.includes('排不下')) {
          next.push({
            id: `del-${it.mo_id}`,
            category: 'delivery',
            severity: 'high',
            title: `${it.mo_id} · ${it.sku_name}（${it.status === '排不下' ? '产能溢出' : '交期延期'}）`,
            detail: `${it.line_code} · 计划 ${fmtNum(it.plan_qty)} 箱 · 承诺交期 ${String(it.due_date || '').slice(5)}`,
            salesImpactYuan: rev,
            targetPath: '/aps',
            actionLabel: '甘特图救火',
          });
        }
        if (String(it.kitting_status || '').includes('缺')) {
          next.push({
            id: `kit-${it.mo_id}`,
            category: 'shortage',
            severity: 'high',
            title: `${it.mo_id} 缺料阻塞`,
            detail: `${it.sku_name} · ${it.kitting_status}`,
            salesImpactYuan: rev,
            targetPath: '/inventory',
            actionLabel: '查齐套解锁',
          });
        }
        if ((it.secondary_conflict_names && it.secondary_conflict_names.length > 0) || Number(it.qms_quarantined_qty || 0) > 0) {
          next.push({
            id: `con-${it.mo_id}`,
            category: 'constraint',
            severity: 'medium',
            title: `${it.mo_id} 硬约束冲突`,
            detail: it.secondary_conflict_names?.length
              ? `共享模具/技师撞模：${it.secondary_conflict_names.join('、')}`
              : `QMS 质量隔离 ${fmtNum(it.qms_quarantined_qty)} 箱`,
            salesImpactYuan: rev * 0.4,
            targetPath: '/aps',
            actionLabel: '查硬约束',
          });
        }
      });

      (cockpitRes?.alerts || []).forEach((al, idx) => {
        next.push({
          id: `al-${al.id ?? idx}`,
          category: 'alert',
          severity: al.severity === 'high' || al.severity === 'critical' ? 'high' : 'medium',
          title: al.title || '经营预警',
          detail: (al.detail || al.summary || '').replace(/毛利/g, '销售金额'),
          salesImpactYuan: 0,
          targetPath: al.action_path || '/sop',
          actionLabel: '定位核查',
        });
      });

      const sevRank = (v: DecisionRow['severity']) => (v === 'high' ? 0 : v === 'medium' ? 1 : 2);
      next.sort((a, b) => sevRank(a.severity) - sevRank(b.severity) || (b.salesImpactYuan - a.salesImpactYuan));
      setRows(next);
      setIntelItems(intelRes?.items || []);
    } finally {
      setLoading(false);
    }
  }, [factory]);

  useEffect(() => {
    void loadAll();
  }, [loadAll, refreshTick]);

  const filtered = useMemo(
    () => (catFilter === 'all' ? rows : rows.filter((r) => r.category === catFilter)),
    [rows, catFilter],
  );
  const totalSalesImpactWan = useMemo(() => {
    const byKey = new Map<string, number>();
    for (const r of rows) {
      const m = r.id.match(/^(?:late|short|con)-(.+)$/);
      const key = m ? `mo:${m[1]}` : r.id;
      const val = Number(r.salesImpactYuan || 0);
      byKey.set(key, Math.max(byKey.get(key) || 0, val));
    }
    let total = 0;
    for (const v of byKey.values()) total += v;
    return total / 10000;
  }, [rows]);
  const highIntelCount = useMemo(
    () => intelItems.filter((x) => x.severity === 'red' || x.severity === 'high' || x.severity === 'orange').length,
    [intelItems],
  );

  if (loading && rows.length === 0) {
    return <div className="banner banner-info">正在汇总全厂异常池、设备突发故障与行业情报...</div>;
  }

  return (
    <div className="v136-page" data-page-id="decisions">
      <div className="v136-toolbar">
        <div className="v136-toolbar-left">
          <span className="v136-page-badge">异常决策中心 · 全厂风险统一收口</span>
          <span className="v136-toolbar-sub">按涉险销售金额与紧急度排序，一键直达排程救火或沙箱推演</span>
        </div>
        <div className="v136-toolbar-right">
          <button
            type="button"
            className="btn btn-sm btn-primary"
            onClick={() => {
              void startSandbox(true);
              navigate('/aps');
            }}
          >
            拉起多因子沙箱推演 →
          </button>
        </div>
      </div>

      <section className="v136-kpi-grid-4">
        <div className="v136-kpi-card">
          <div className="v136-kpi-label">待处置异常总数</div>
          <div className="v136-kpi-val tnum" style={{ color: rows.length > 0 ? '#dc2626' : '#15803d' }}>
            {rows.length} 条
          </div>
          <div className="v136-kpi-sub">覆盖交期延期、缺料、故障、撞模与经营预警</div>
        </div>
        <div className="v136-kpi-card">
          <div className="v136-kpi-label">涉险预计销售金额</div>
          <div className="v136-kpi-val tnum" style={{ color: '#b45309' }}>¥{fmtNum(totalSalesImpactWan, 1)} 万</div>
          <div className="v136-kpi-sub">按涉险工单与停机影响对应销售金额估算</div>
        </div>
        <div className="v136-kpi-card">
          <div className="v136-kpi-label">活态设备突发故障 (BD)</div>
          <div className="v136-kpi-val tnum" style={{ color: bdCount > 0 ? '#dc2626' : '#15803d' }}>
            {bdCount} 起
          </div>
          <div className="v136-kpi-sub">点击异常可直达主甘特图推进 T0–T3 闭环</div>
        </div>
        <div className="v136-kpi-card">
          <div className="v136-kpi-label">外部情报动态追踪</div>
          <div className="v136-kpi-val tnum">{intelItems.length} 条{highIntelCount > 0 ? ` · 高优 ${highIntelCount}` : ''}</div>
          <div className="v136-kpi-sub">原料波动、冷链天气与渠道异动实时追踪</div>
        </div>
      </section>

      <section className="v136-split-grid" style={{ gridTemplateColumns: '60% 1fr' }}>
        <div className="v136-card">
          <div className="v136-card-head">
            <h3>异常处置任务清单（{filtered.length} 条）</h3>
            <div className="seg-group">
              {(
                [
                  ['all', '全部'],
                  ['delivery', '延期'],
                  ['shortage', '缺料'],
                  ['breakdown', '故障'],
                  ['constraint', '硬约束'],
                  ['alert', '预警'],
                ] as const
              ).map(([k, lbl]) => (
                <button key={k} type="button" className={`seg-btn ${catFilter === k ? 'active' : ''}`} onClick={() => setCatFilter(k)}>
                  {lbl}
                </button>
              ))}
            </div>
          </div>
          <div className="v136-card-scroll">
            <table className="v136-table">
              <thead>
                <tr>
                  <th>级别</th>
                  <th>异常事项与影响说明</th>
                  <th className="num">涉险销售金额</th>
                  <th>处置动作</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <span className={`v136-status ${r.severity === 'high' ? 'is-risk' : 'is-warn'}`}>
                        {r.severity === 'high' ? '高优' : '关注'}
                      </span>
                    </td>
                    <td>
                      <div style={{ fontWeight: 600, color: '#0f172a' }}>{r.title}</div>
                      <div style={{ fontSize: 11.5, color: '#64748b' }}>{r.detail}</div>
                    </td>
                    <td className="num tnum" style={{ fontWeight: 600 }}>
                      {r.salesImpactYuan > 0 ? `¥${fmtNum(r.salesImpactYuan)}` : '—'}
                    </td>
                    <td>
                      <button type="button" className="btn btn-xs btn-ghost" onClick={() => navigate(r.targetPath)}>
                        {r.actionLabel}
                      </button>
                    </td>
                  </tr>
                ))}
                {filtered.length === 0 && (
                  <tr><td colSpan={4} style={{ textAlign: 'center', color: '#64748b', padding: 20 }}>当前分类无待处置异常</td></tr>
                )}
              </tbody>
            </table>
          </div>
        </div>

        <div className="v136-card">
          <div className="v136-card-head">
            <h3>行业情报雷达与外部风险摘要</h3>
            <span className="v136-pill">{intelItems.length} 条</span>
          </div>
          <div className="v136-card-scroll">
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {intelItems.map((item, idx) => (
                <div
                  key={String(item.id ?? idx)}
                  style={{
                    padding: '9px 11px',
                    borderRadius: 8,
                    border: '1px solid #e5e7eb',
                    background: '#f8fafc',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, marginBottom: 4 }}>
                    <strong style={{ fontSize: 12.5, color: '#0f172a' }}>{item.title || '行业情报更新'}</strong>
                    <span className={`v136-status ${item.severity === 'red' || item.severity === 'high' ? 'is-risk' : 'is-warn'}`}>
                      {item.category || '情报'}
                    </span>
                  </div>
                  <div style={{ fontSize: 11.5, color: '#475569', lineHeight: 1.45 }}>
                    {(() => {
                      const rawTitle = (item.title || '').trim();
                      let sum = (item.summary || '').replace(/毛利/g, '销售金额').trim();
                      if (rawTitle && sum.startsWith(rawTitle)) {
                        sum = sum.slice(rawTitle.length).replace(/^[\s·\-—:：]+/, '').trim();
                      }
                      if (!sum) return `分类：${item.category || '行业情报'} · 建议结合需求预测与库存水位评估影响`;
                      return sum.length <= 24 ? `来源：${sum} · 建议关注原料与节令需求波动` : sum;
                    })()}
                  </div>
                </div>
              ))}
              {intelItems.length === 0 && (
                <div style={{ textAlign: 'center', color: '#64748b', padding: 20, fontSize: 12.5 }}>暂无最新外部情报条目</div>
              )}
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
