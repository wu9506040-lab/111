import { useEffect, useMemo, useState } from 'react';
import { useNavigate, useSearchParams } from 'react-router-dom';
import type { CSSProperties } from 'react';
import { apiGet, fmtNum } from '../api/client';
import { downloadCsv } from '../utils/csv';
import { useAppContext } from '../store/AppContext';

interface Product {
  sku_id: string;
  sku_name: string;
  category: string;
  factory_code: string;
  unit: string;
  stock_qty: number;
  in_transit: number;
  safety_stock: number;
  forecast_qty: number;
  scheduled_qty: number;
  coverage_weeks: number;
  coverage_days: number;
  min_shelf_life_days: number;
  alert_type: 'shortage' | 'expiry' | 'ok';
  status_text: string;
  suggestion: string;
}

interface Material {
  material_id: string;
  material_name: string;
  material_type: string;
  unit: string;
  supplier: string;
  lead_time_days: number;
  on_hand: number;
  safety_stock: number;
  usable_on_hand: number;
  in_transit: number;
  eta_date: string;
  plan_week_demand: number;
  plan_week_gap: number;
  affected_mo?: string[];
  min_shelf_life_days?: number;
  status: string;
}

interface SopOverviewLite { products: Product[] }
interface MaterialsData { materials: Material[] }

const subStyle: CSSProperties = { fontSize: 10.5, color: 'var(--muted)' };

const materialSuggestion = (m: Material): string => {
  if (m.status === '缺料') return `排产缺口 ${fmtNum(m.plan_week_gap, 0)} ${m.unit}，建议催料或替代`;
  if (m.on_hand < m.safety_stock) return `低于安全库存 ${fmtNum(m.safety_stock - m.on_hand, 0)} ${m.unit}，建议补料`;
  if (m.status === '触及安全库存') return '已动用安全库存，建议本周补料';
  return '齐套充足，按计划领用';
};

/** 原料风险判定：缺料、低于安全库存、已触安全库存或临期，任一命中即需关注。 */
function isRiskMaterial(m: Material): boolean {
  return m.status !== '充足' || m.on_hand < m.safety_stock || (m.min_shelf_life_days ?? 90) <= 30;
}

export default function SopPage() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const {
    meta, version, factory, refreshTick, pushToast, simState, openGlobalSim, runGlobalSimEvent,
  } = useAppContext();
  const [view, setView] = useState<'product' | 'material'>('product');
  const [onlyRisk, setOnlyRisk] = useState(false);
  const [search, setSearch] = useState('');
  const [products, setProducts] = useState<Product[]>([]);
  const [materials, setMaterials] = useState<Material[]>([]);
  const [loading, setLoading] = useState(true);
  const [replenishing, setReplenishing] = useState('');

  useEffect(() => {
    const tab = searchParams.get('tab');
    if (tab === 'product' || tab === 'material') setView(tab);
    setOnlyRisk(searchParams.get('onlyRisk') === '1');
  }, [searchParams]);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    Promise.all([
      apiGet<SopOverviewLite>('/sop/overview', { version: version || undefined, factory }),
      apiGet<MaterialsData>('/sop/materials', { version: version || undefined, factory }),
    ])
      .then(([ov, mat]) => {
        if (!alive) return;
        setProducts(ov.products || []);
        setMaterials(mat.materials || []);
      })
      .catch((e) => { if (alive) pushToast('err', `库存数据加载失败：${(e as Error).message}`); })
      .finally(() => { if (alive) setLoading(false); });
    return () => { alive = false; };
  }, [version, factory, refreshTick, pushToast]);

  const factoryName = (code: string) =>
    meta?.factories.find((f) => f.factory_code === code)?.factory_name || code || '—';

  const visibleProducts = useMemo(() => {
    const kw = search.trim().toLowerCase();
    return products.filter((p) => {
      const lowWater = p.forecast_qty > 0 && p.coverage_days < 7;
      if (onlyRisk && p.alert_type === 'ok' && !lowWater) return false;
      return !kw || `${p.sku_name}${p.sku_id}${p.category}${p.factory_code}`.toLowerCase().includes(kw);
    });
  }, [products, onlyRisk, search]);

  const visibleMaterials = useMemo(() => {
    const kw = search.trim().toLowerCase();
    return materials
      .filter((m) => {
        if (onlyRisk && !isRiskMaterial(m)) return false;
        return !kw || `${m.material_name}${m.material_id}${m.supplier}${m.material_type}`.toLowerCase().includes(kw);
      })
      .sort((a, b) => {
        const rank = (m: Material) => (m.status === '缺料' ? 0 : m.on_hand < m.safety_stock || m.status === '触及安全库存' ? 1 : 2);
        return rank(a) - rank(b) || b.plan_week_gap - a.plan_week_gap;
      });
  }, [materials, onlyRisk, search]);

  // 成品側与「经营总览」「通知抽屉」统一：覆盖不足 7 天即计入低水位/告急（0 天也计入），临期单独按 ≤30 天统计。
  const shortageCount = view === 'product'
    ? products.filter((p) => p.alert_type === 'shortage' || (p.forecast_qty > 0 && p.coverage_days < 7)).length
    : materials.filter((m) => m.status === '缺料').length;
  const warningCount = view === 'product'
    ? products.filter((p) => p.min_shelf_life_days <= 30).length
    : materials.filter((m) => m.status !== '缺料' && (m.status === '触及安全库存' || m.on_hand < m.safety_stock || (m.min_shelf_life_days ?? 90) <= 30)).length;

  const banner = simState.active && simState.result?.inventory_draft
    ? {
        note: String(simState.result.inventory_draft.note || '模拟经营正在推演库存影响'),
        sku: String(simState.result.inventory_draft.sku_id || '全公司'),
        delta: Number(simState.result.inventory_draft.stock_delta || simState.result.inventory_draft.forecast_delta || 0),
      }
    : null;

  function exportList() {
    const stamp = new Date().toISOString().slice(0, 10);
    if (view === 'product') {
      const rows: (string | number)[][] = [
        ['成品编码', '成品名称', '工厂', '现有库存', '安全库存', '近期预测', '当前排产', '最短剩余保质期(天)', '预警状态', '系统建议'],
        ...visibleProducts.map((p) => [
          p.sku_id, p.sku_name, factoryName(p.factory_code), p.stock_qty, p.safety_stock,
          p.forecast_qty, p.scheduled_qty, p.min_shelf_life_days, p.status_text, p.suggestion,
        ]),
      ];
      downloadCsv(rows, `库存预警清单-成品-${stamp}.csv`);
    } else {
      const rows: (string | number)[][] = [
        ['原料编码', '原料名称', '供应商', '现有库存', '安全库存', '排产需求', '最短剩余保质期(天)', '预警状态', '受影响工单', '系统建议'],
        ...visibleMaterials.map((m) => [
          m.material_id, m.material_name, m.supplier, m.on_hand, m.safety_stock,
          m.plan_week_demand, m.min_shelf_life_days ?? 90, m.status,
          (m.affected_mo || []).join(' / ') || '—', materialSuggestion(m),
        ]),
      ];
      downloadCsv(rows, `库存预警清单-原料-${stamp}.csv`);
    }
    pushToast('ok', `已导出当前筛选的 ${view === 'product' ? visibleProducts.length : visibleMaterials.length} 条清单`);
  }

  function quickReplenish(p: Product) {
    const qty = Math.max(500, Math.round((p.safety_stock + p.forecast_qty - p.stock_qty - p.scheduled_qty) / 100) * 100);
    const text = `${p.sku_name} 紧急补排 ${qty} ${p.unit}，3天后交货`;
    setReplenishing(p.sku_id);
    openGlobalSim();
    navigate('/aps');
    void runGlobalSimEvent(text)
      .then((res) => {
        if (res) pushToast('ok', `已生成补排推演草稿：${p.sku_name} ${fmtNum(qty)} ${p.unit}`);
      })
      .catch((e: unknown) => {
        // 页面已经跳走，不再 setReplenishing；只把失败原因交给全局 toast。
        pushToast('err', `补排推演失败：${e instanceof Error ? e.message : '未知错误'}`);
      });
  }

  if (loading && !products.length && !materials.length) {
    return <div className="empty-state"><div>正在同步 WMS 库存与齐套水位…</div></div>;
  }

  return (
    <div>
      <div className="page-head">
        <div>
          <h1>库存与齐套</h1>
          <div style={{ ...subStyle, marginTop: 2 }}>成品水位、保质期与原料齐套的准实时看板 · 数据随工厂与刷新自动更新</div>
        </div>
      </div>

      {banner && (
        <div className="banner banner-warn" style={{ display: 'flex', justifyContent: 'space-between', gap: 12 }}>
          <span>
            <strong>模拟推演中</strong> · {banner.note} · 影响 {banner.sku}
            {banner.delta !== 0 && <> · 预估库存变动 {banner.delta > 0 ? '+' : ''}{fmtNum(banner.delta, 0)}</>}
          </span>
          <span style={{ whiteSpace: 'nowrap' }}>仅叠加展示，不篡改 WMS 真实库存</span>
        </div>
      )}

      <div className="card sop-toolbar">
        <div className="sop-toolbar-main">
          <div className="seg-group">
            <button className={`seg-btn ${view === 'product' ? 'active' : ''}`} onClick={() => { setView('product'); setSearch(''); }}>
              成品库存
            </button>
            <button className={`seg-btn ${view === 'material' ? 'active' : ''}`} onClick={() => { setView('material'); setSearch(''); }}>
              原料库存
            </button>
          </div>
          <label className="sop-risk-check">
            <input type="checkbox" checked={onlyRisk} onChange={(e) => setOnlyRisk(e.target.checked)} />
            只看缺货 / 预警
          </label>
          <input
            className="text-input sop-search"
            placeholder={view === 'product' ? '搜 SKU 编码、名称或工厂' : '搜原料编码、名称或供应商'}
            value={search}
            onChange={(e) => setSearch(e.target.value)}
          />
        </div>
        <div className="sop-toolbar-side">
          <span className={`pill ${shortageCount > 0 ? 'pill-risk' : 'pill-ok'}`}>{view === 'product' ? '低水位/告急' : '缺料'} {shortageCount}</span>
          <span className={`pill ${warningCount > 0 ? 'pill-warn' : 'pill-ok'}`}>{view === 'product' ? '临期 ≤30 天' : '补料关注'} {warningCount}</span>
          <button className="btn btn-sm" onClick={exportList}>导出缺货与建议清单</button>
        </div>
      </div>


      {view === 'product' ? (
        <div className="card">
          <div className="card-head">
            <h3 className="card-title">成品库存（{visibleProducts.length}）</h3>
            <span style={subStyle}>低于安全库存标红 · 覆盖不足 7 天标橙 · 保质期 ≤30 天单独提示</span>
          </div>
          <div className="tbl-wrap" style={{ maxHeight: 650, overflowY: 'auto' }}>
            <table className="tbl inventory-tbl" style={{ width: '100%', tableLayout: 'fixed' }}>
              <colgroup>
                <col style={{ width: '22%' }} /><col style={{ width: '16%' }} /><col style={{ width: '16%' }} />
                <col style={{ width: '9%' }} /><col style={{ width: '10%' }} /><col style={{ width: '27%' }} />
              </colgroup>
              <thead>
                <tr>
                  <th>成品</th>
                  <th className="num">现有库存 / 安全库存</th>
                  <th className="num">近期预测 / 当前排产</th>
                  <th className="num">最短剩余保质期</th>
                  <th>预警状态</th>
                  <th>系统建议</th>
                </tr>
              </thead>
              <tbody>
                {visibleProducts.map((p) => {
                  const low = p.stock_qty < p.safety_stock;
                  const expiring = p.min_shelf_life_days <= 30;
                  const lowWater = !low && p.forecast_qty > 0 && p.coverage_days < 7;
                  const stockTone = low ? '#b91c1c' : lowWater ? '#c2410c' : undefined;
                  const statusPill = low ? 'pill pill-risk' : lowWater ? 'pill pill-warn' : 'pill pill-ok';
                  const statusLabel = low ? '告急' : lowWater ? '低水位（<7天）' : '正常';
                  return (
                    <tr key={p.sku_id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{p.sku_name}</div>
                        <div className="tnum" style={subStyle}>{p.sku_id} · {factoryName(p.factory_code)} · {p.category}</div>
                      </td>
                      <td className="num tnum">
                        <span style={{ color: stockTone, fontWeight: low ? 800 : lowWater ? 700 : 600 }}>{fmtNum(p.stock_qty, 0)}</span>
                        <span style={subStyle}> / {fmtNum(p.safety_stock, 0)} {p.unit}</span>
                        <div className="sop-stock-sub">
                          <span>{p.in_transit > 0 ? `在途 ${fmtNum(p.in_transit, 0)} ${p.unit}` : '无在途'}</span>
                          <span className={p.forecast_qty > 0 && p.coverage_days < 7 ? 'is-low' : ''}>
                            覆盖 {fmtNum(p.coverage_days, 1)} 天
                          </span>
                        </div>
                      </td>
                      <td className="num tnum">
                        <span>{fmtNum(p.forecast_qty, 0)}</span>
                        <span style={subStyle}> / {fmtNum(p.scheduled_qty, 0)} {p.unit}</span>
                      </td>
                      <td className="num tnum">
                        <span style={{ color: expiring ? '#c2410c' : undefined, fontWeight: expiring ? 800 : 500 }}>
                          {p.min_shelf_life_days} 天
                        </span>
                        {expiring && <span style={{ ...subStyle, color: '#c2410c', marginLeft: 4 }}>临期</span>}
                      </td>
                      <td>
                        <span className={statusPill} title={lowWater ? `覆盖 ${p.coverage_days} 天，低于 7 天安全线` : p.status_text}>
                          {statusLabel}
                        </span>
                      </td>
                      <td>
                        <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'flex-start', gap: 5 }}>
                          <span style={{ fontSize: 11.5, color: '#475569', wordBreak: 'break-word' }}>
                            {lowWater ? '库存覆盖不足 7 天，建议评估补产' : p.suggestion}
                          </span>
                          {p.alert_type === 'shortage' && (
                            <button
                              className="btn btn-sm btn-soft"
                              style={{ whiteSpace: 'nowrap' }}
                              disabled={replenishing === p.sku_id}
                              onClick={() => quickReplenish(p)}
                            >
                              {replenishing === p.sku_id ? '生成中…' : '一键补排 →'}
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {!visibleProducts.length && <div className="empty-state">当前筛选下没有成品库存记录</div>}
        </div>
      ) : (
        <div className="card">
          <div className="card-head">
            <h3 className="card-title">原料库存（{visibleMaterials.length}）</h3>
            <span className="sop-scope-note">现货可售不含在途；齐套缺口按本周排产工单净算 · 保质期 ≤30 天标橙</span>
          </div>
          <div className="tbl-wrap" style={{ maxHeight: 650, overflowY: 'auto' }}>
            <table className="tbl inventory-tbl" style={{ width: '100%', tableLayout: 'fixed' }}>
              <colgroup>
                <col style={{ width: '22%' }} /><col style={{ width: '14%' }} /><col style={{ width: '17%' }} />
                <col style={{ width: '9%' }} /><col style={{ width: '10%' }} /><col style={{ width: '28%' }} />
              </colgroup>
              <thead>
                <tr>
                  <th>原料</th>
                  <th className="num">现有库存 / 安全库存</th>
                  <th className="num">当前排产需求</th>
                  <th className="num">最短剩余保质期</th>
                  <th>预警状态</th>
                  <th>系统建议</th>
                </tr>
              </thead>
              <tbody>
                {visibleMaterials.map((m) => {
                  const low = m.on_hand < m.safety_stock;
                  const shelf = m.min_shelf_life_days ?? 90;
                  const expiring = shelf <= 30;
                  const mos = m.affected_mo || [];
                  return (
                    <tr key={m.material_id}>
                      <td>
                        <div style={{ fontWeight: 600 }}>{m.material_name}</div>
                        <div className="tnum" style={subStyle}>{m.material_id} · {m.supplier} · {m.material_type}</div>
                      </td>
                      <td className="num tnum">
                        <span style={{ color: low ? '#b91c1c' : undefined, fontWeight: low ? 800 : 600 }}>{fmtNum(m.on_hand, 1)}</span>
                        <span style={subStyle}> / {fmtNum(m.safety_stock, 1)} {m.unit}</span>
                        <div className="sop-stock-sub">
                          {m.in_transit > 0 ? (
                            <span>在途 {fmtNum(m.in_transit, 1)} {m.unit} · ETA {m.eta_date ? m.eta_date.slice(5) : '待确认'}</span>
                          ) : (
                            <span>无在途 · 交期 {fmtNum(m.lead_time_days, 0)} 天</span>
                          )}
                        </div>
                      </td>
                      <td className="num tnum">
                        <span style={{ fontWeight: 600 }}>{fmtNum(m.plan_week_demand, 1)} {m.unit}</span>
                        {mos.length ? (
                          <div className="sop-mo-list" title={mos.join(' / ')}>
                            <span>影响 {mos.length} 单：</span>
                            {mos.slice(0, 2).map((mo) => (
                              <button
                                key={mo}
                                type="button"
                                className="sop-mo-link"
                                onClick={() => navigate(`/aps?focusMo=${encodeURIComponent(mo)}&onlyAbnormal=1`)}
                              >
                                {mo}
                              </button>
                            ))}
                            {mos.length > 2 && <span>+{mos.length - 2}</span>}
                          </div>
                        ) : (
                          <div className="sop-stock-sub">无缺料工单</div>
                        )}
                      </td>
                      <td className="num tnum">
                        <span style={{ color: expiring ? '#c2410c' : undefined, fontWeight: expiring ? 800 : 500 }}>{shelf} 天</span>
                        {expiring && <span style={{ ...subStyle, color: '#c2410c', marginLeft: 4 }}>临期</span>}
                      </td>
                      <td>
                        <span className={`pill ${m.status === '缺料' ? 'pill-risk' : m.status === '充足' && !low && !expiring ? 'pill-ok' : 'pill-warn'}`}>
                          {m.status === '缺料' ? '缺料' : m.status === '触及安全库存' ? '触及安全库存' : low ? '低水位' : expiring ? '临期' : '正常'}
                        </span>
                      </td>
                      <td style={{ fontSize: 11.5, color: '#475569' }}>{materialSuggestion(m)}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
          {!visibleMaterials.length && <div className="empty-state">当前筛选下没有原料库存记录</div>}
        </div>
      )}
    </div>
  );
}
