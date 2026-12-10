import { useEffect, useState } from 'react';
import { apiGet, apiPost, apiUpload } from '../api/client';
import { useAppContext } from '../store/AppContext';

interface FactorDef {
  factor_id: string;
  factor_name: string;
  factor_type: string;
  source_mode: string;
  future_availability: string;
  applicable_categories: string[];
  lag_weeks: number;
  corr_threshold: number;
  vif_threshold: number;
  description: string;
  is_enabled: boolean;
}

interface FactorCatScore {
  factor_name: string;
  category: string;
  pearson_r: number | null;
  spearman_rho: number | null;
  best_lag_weeks: number;
  lag_r: number | null;
  future_availability: string;
  verdict: string;
  is_whitelisted: boolean;
  reason: string;
}

interface FactorStudioData {
  definitions: FactorDef[];
  categories: string[];
  category_matrix: FactorCatScore[];
}

export default function FactorStudioPanel() {
  const { refreshTick, refreshAll, pushToast } = useAppContext();
  const [data, setData] = useState<FactorStudioData | null>(null);
  const [screening, setScreening] = useState(false);
  const [showDefs, setShowDefs] = useState(false);

  // 新建自定义因子表单
  const [fname, setFname] = useState('');
  const [avail, setAvail] = useState<'known_future' | 'unknown_future'>('known_future');
  const [catPick, setCatPick] = useState('all');
  const [formulaKind, setFormulaKind] = useState('summer_heat');

  useEffect(() => {
    let alive = true;
    apiGet<FactorStudioData>('/factors/studio')
      .then((res) => {
        if (alive) setData(res);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [refreshTick]);

  const handleScreenAll = async () => {
    setScreening(true);
    try {
      const res = await apiPost<{ whitelisted_pairs: number; recomputed_contributions: number }>('/factors/studio/screen', {
        recompute_contributions: true,
      });
      pushToast('ok', `分品类因子检验完成：入池 ${res.whitelisted_pairs} 项，岭回归动态重算 ${res.recomputed_contributions} 条因子贡献`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setScreening(false);
    }
  };

  const handleCreateFactor = async () => {
    if (!fname.trim()) {
      pushToast('warn', '请输入自定义因子名称');
      return;
    }
    try {
      await apiPost('/factors/studio/definitions', {
        factor_name: fname.trim(),
        factor_type: '企业自建',
        source_mode: 'auto_derived',
        future_availability: avail,
        applicable_categories: [catPick],
        formula_spec: { kind: formulaKind },
        description: `企业自助创建（适用品类：${catPick}，${avail === 'known_future' ? '已知未来' : '未知未来防泄漏'}）`,
        is_enabled: true,
      });
      setFname('');
      pushToast('ok', `已创建因子「${fname.trim()}」，点击一键分品类检验即可生效`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const handleImportCsv = async (file: File) => {
    try {
      const qs = new URLSearchParams({
        factor_name: fname.trim(),
        future_availability: avail,
        categories: catPick,
      });
      const res = await apiUpload<{ factor_name: string; imported_points: number }>(
        `/factors/studio/import?${qs.toString()}`,
        file
      );
      pushToast('ok', `已导入外部因子「${res.factor_name}」（${res.imported_points} 条周度值）并完成分品类筛选`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  if (!data) return null;

  const byFactor = new Map<string, Map<string, FactorCatScore>>();
  data.category_matrix.forEach((m) => {
    if (!byFactor.has(m.factor_name)) byFactor.set(m.factor_name, new Map());
    byFactor.get(m.factor_name)!.set(m.category, m);
  });

  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="card-head">
        <div>
          <h3 className="card-title">企业自助因子工坊（自动衍生 + 外部表导入 + 分品类滞后/防泄漏矩阵）</h3>
          <div className="card-sub">
            按「品类 × 因子」独立检验 Pearson / Spearman / 最优滞后期（告别全厂平均误杀），并由岭回归动态重算预测因子贡献
          </div>
        </div>
        <div style={{ display: 'flex', gap: 6 }}>
          <button className="btn btn-sm" onClick={() => setShowDefs((v) => !v)}>
            {showDefs ? '收起因子定义清单' : `展开因子定义（${data.definitions.length}）`}
          </button>
          <button className="btn btn-primary" disabled={screening} onClick={() => void handleScreenAll()}>
            {screening ? '分品类检验重算中…' : '一键自动衍生 & 分品类筛选重算'}
          </button>
        </div>
      </div>

      {/* 零代码快捷新建 + 上传外部因子表 */}
      <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center', marginBottom: 14, padding: 10, background: 'var(--surface-alt)', borderRadius: 9 }}>
        <input
          className="text-input"
          style={{ width: 170, background: '#fff' }}
          placeholder="自定义因子名（如：开学季）"
          value={fname}
          onChange={(e) => setFname(e.target.value)}
        />
        <select className="ctx-select" value={catPick} onChange={(e) => setCatPick(e.target.value)}>
          <option value="all">适用：全品类</option>
          {data.categories.map((c) => (
            <option key={c} value={c}>仅适用：{c}</option>
          ))}
        </select>
        <select className="ctx-select" value={avail} onChange={(e) => setAvail(e.target.value as 'known_future' | 'unknown_future')}>
          <option value="known_future">已知未来因子（排期/日历）</option>
          <option value="unknown_future">未知未来因子（防泄漏仅滞后）</option>
        </select>
        <select className="ctx-select" value={formulaKind} onChange={(e) => setFormulaKind(e.target.value)}>
          <option value="summer_heat">规则：暑期高温脉冲</option>
          <option value="month_peak">规则：春节/年货旺季</option>
          <option value="promo_calendar">规则：大促日历脉冲</option>
          <option value="month_end">规则：月末发薪效应</option>
          <option value="seasonal_sin">规则：季节周期波</option>
        </select>
        <button className="btn btn-sm btn-primary" onClick={() => void handleCreateFactor()}>
          + 创建企业因子
        </button>
        <label className="btn btn-sm btn-soft" style={{ cursor: 'pointer' }}>
          上传外部因子 CSV/Excel
          <input
            type="file"
            accept=".csv,.xlsx"
            style={{ display: 'none' }}
            onChange={(e) => {
              const f = e.target.files?.[0];
              if (f) void handleImportCsv(f);
              e.currentTarget.value = '';
            }}
          />
        </label>
      </div>

      {/* 品类 × 因子 相关性与滞后效应热力矩阵 */}
      <div style={{ overflowX: 'auto' }}>
        <table className="data-table" style={{ minWidth: 740, fontSize: 12 }}>
          <thead>
            <tr>
              <th style={{ width: 170 }}>因子名称 / 可知性</th>
              {data.categories.map((cat) => (
                <th key={cat} style={{ textAlign: 'center' }}>{cat}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {data.definitions.map((fdef) => {
              const rowMap = byFactor.get(fdef.factor_name);
              return (
                <tr key={fdef.factor_id}>
                  <td>
                    <div style={{ fontWeight: 700 }}>{fdef.factor_name}</div>
                    <div style={{ fontSize: 10.5, color: fdef.future_availability === 'unknown_future' ? '#d97706' : 'var(--muted)' }}>
                      {fdef.future_availability === 'unknown_future' ? '未知未来(防泄漏)' : '已知未来'} · {fdef.factor_type}
                    </div>
                  </td>
                  {data.categories.map((cat) => {
                    const cell = rowMap?.get(cat);
                    if (!cell) return <td key={cat} style={{ textAlign: 'center', color: 'var(--faint)' }}>—</td>;
                    const cls = cell.is_whitelisted
                      ? 'pill-ok'
                      : cell.verdict === '防泄漏拦截'
                      ? 'pill-risk'
                      : cell.verdict === '不适用'
                      ? 'pill-neutral'
                      : 'pill-warn';
                    return (
                      <td key={cat} style={{ textAlign: 'center' }} title={cell.reason}>
                        <span className={`pill ${cls}`}>
                          {cell.is_whitelisted
                            ? `入池 ${cell.lag_r ?? cell.pearson_r ?? ''}${cell.best_lag_weeks ? ` (L${cell.best_lag_weeks > 0 ? '+' : ''}${cell.best_lag_weeks})` : ''}`
                            : cell.verdict}
                        </span>
                      </td>
                    );
                  })}
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>

      {showDefs && (
        <div style={{ marginTop: 12, paddingTop: 10, borderTop: '1px solid var(--line-soft)' }}>
          <div style={{ fontSize: 12, fontWeight: 700, marginBottom: 6 }}>因子工坊定义详情</div>
          <div className="list-stack">
            {data.definitions.map((d) => (
              <div key={d.factor_id} className="list-item">
                <div>
                  <strong>{d.factor_name}</strong>{' '}
                  <span className="pill pill-neutral">适用：{d.applicable_categories.join(', ')}</span>
                  <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 2 }}>{d.description}</div>
                </div>
                <span className={`pill ${d.is_enabled ? 'pill-ok' : 'pill-neutral'}`}>{d.is_enabled ? '启用' : '停用'}</span>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
