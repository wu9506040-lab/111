import { fmtNum } from '../../api/client';
import type { SavedScenarioItem, ScenarioCompareResp } from './globalSimHelpers';

export interface GlobalSimScenarioPkPanelProps {
  saveName: string;
  setSaveName: (val: string) => void;
  saveNote: string;
  setSaveNote: (val: string) => void;
  savingScenario: boolean;
  evaluated: boolean;
  dirty: boolean;
  handleSaveScenario: () => Promise<void>;
  onClose: () => void;
  pkLoading: boolean;
  savedScenarios: SavedScenarioItem[];
  pkA: string;
  setPkA: (val: string) => void;
  pkB: string;
  setPkB: (val: string) => void;
  pkBusy: boolean;
  handleRunPk: () => Promise<void>;
  handleDeleteScenario: (scenarioId: string) => Promise<void>;
  pkResult: ScenarioCompareResp | null;
}

export function GlobalSimScenarioPkPanel({
  saveName,
  setSaveName,
  saveNote,
  setSaveNote,
  savingScenario,
  evaluated,
  dirty,
  handleSaveScenario,
  onClose,
  pkLoading,
  savedScenarios,
  pkA,
  setPkA,
  pkB,
  setPkB,
  pkBusy,
  handleRunPk,
  handleDeleteScenario,
  pkResult,
}: GlobalSimScenarioPkPanelProps) {
  return (
    <div
      className="v12-sb-panel"
      data-sandbox-pk-panel="1"
      style={{
        marginTop: 8,
        padding: '10px 14px',
        background: '#ffffff',
        border: '1px solid #cbd5e1',
        borderRadius: 8,
        maxHeight: '36vh',
        overflowY: 'auto',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <strong style={{ fontSize: 13 }}>方案留痕与双方案 PK</strong>
          <span className="pill pill-neutral" style={{ fontSize: 11 }}>草稿试算</span>
          <span className="pill pill-info" style={{ fontSize: 11 }}>留痕方案</span>
          <span className="pill pill-ok" style={{ fontSize: 11 }}>正式发布</span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
          <input
            type="text"
            className="text-input"
            data-pk-save-name="1"
            value={saveName}
            onChange={(e) => setSaveName(e.target.value)}
            placeholder="输入留痕方案名（如：加开夜班保交付）"
            style={{ width: 265, height: 28, fontSize: 12 }}
          />
          <input
            type="text"
            className="text-input"
            value={saveNote}
            onChange={(e) => setSaveNote(e.target.value)}
            placeholder="备注（可选）"
            style={{ width: 150, height: 28, fontSize: 12 }}
          />
          <button
            type="button"
            className="btn btn-sm btn-primary"
            data-pk-save-btn="1"
            disabled={savingScenario || !evaluated || dirty}
            title={!evaluated || dirty ? '请先点击「开始综合推演」后再留存方案' : '把当前推演结果存为留痕方案，供后续双方案 PK'}
            onClick={() => void handleSaveScenario()}
          >
            {savingScenario ? '留存中…' : '留存当前方案'}
          </button>
          <button type="button" className="btn btn-sm" onClick={onClose}>
            收起
          </button>
        </div>
      </div>

      {pkLoading ? (
        <div className="sub-text">正在加载留痕方案…</div>
      ) : savedScenarios.length === 0 ? (
        <div className="sub-text">暂无留痕或已发布方案。完成一次综合推演后点击「留存当前方案」，即可保存两套方案进行并排 PK。</div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
            <span style={{ fontSize: 12, color: '#475569' }}>双方案 PK：</span>
            <select className="ctx-select" data-pk-select-a="1" value={pkA} onChange={(e) => setPkA(e.target.value)} style={{ height: 28, fontSize: 12 }}>
              <option value="">选择方案 A</option>
              {savedScenarios.map((sc) => (
                <option key={sc.scenario_id} value={sc.scenario_id}>
                  [{sc.tier === 'published' ? '正式发布' : '留痕'}] {sc.name}
                </option>
              ))}
            </select>
            <span style={{ fontSize: 12, fontWeight: 700, color: '#64748b' }}>VS</span>
            <select className="ctx-select" data-pk-select-b="1" value={pkB} onChange={(e) => setPkB(e.target.value)} style={{ height: 28, fontSize: 12 }}>
              <option value="">选择方案 B</option>
              {savedScenarios.map((sc) => (
                <option key={sc.scenario_id} value={sc.scenario_id}>
                  [{sc.tier === 'published' ? '正式发布' : '留痕'}] {sc.name}
                </option>
              ))}
            </select>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              data-pk-compare-btn="1"
              disabled={pkBusy || !pkA || !pkB || pkA === pkB}
              onClick={() => void handleRunPk()}
            >
              {pkBusy ? '比对中…' : '开始双方案 PK'}
            </button>
          </div>

          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
            {savedScenarios.map((sc) => (
              <div
                key={sc.scenario_id}
                data-pk-scenario-item={sc.scenario_id}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: 6,
                  padding: '3px 8px',
                  borderRadius: 6,
                  border: '1px solid #e2e8f0',
                  background: '#f8fafc',
                  fontSize: 12,
                }}
              >
                <span className={`pill ${sc.tier === 'published' ? 'pill-ok' : 'pill-info'}`} style={{ fontSize: 10, padding: '0 5px' }}>
                  {sc.tier === 'published' ? '正式发布' : '留痕'}
                </span>
                <strong>{sc.name}</strong>
                {sc.kpis?.sales_revenue_wan !== undefined ? (
                  <span className="tnum" style={{ color: '#64748b' }}>
                    预计销售金额 {fmtNum(sc.kpis.sales_revenue_wan, 1)}万 · 准时交付率 {fmtNum(sc.kpis.otd_pct ?? 0, 1)}%
                  </span>
                ) : sc.kpis?.net_profit_wan !== undefined ? (
                  <span className="tnum" style={{ color: '#64748b' }}>
                    排程净贡献 {fmtNum(sc.kpis.net_profit_wan, 1)}万 · 准时交付率 {fmtNum(sc.kpis.otd_pct ?? 0, 1)}%
                  </span>
                ) : null}
                {sc.tier !== 'published' && (
                  <button
                    type="button"
                    className="v12-mini-btn is-danger"
                    onClick={() => void handleDeleteScenario(sc.scenario_id)}
                    title="删除该留痕方案"
                  >
                    ×
                  </button>
                )}
              </div>
            ))}
          </div>

          {savedScenarios.length >= 2 && (() => {
            const revVals = savedScenarios.map((sc) => Number(sc.kpis?.sales_revenue_wan ?? sc.kpis?.net_profit_wan ?? 0));
            const otdVals = savedScenarios.map((sc) => Number(sc.kpis?.otd_pct ?? 0));
            const gapVals = savedScenarios.map((sc) => Number(sc.kpis?.gap_cases ?? 0));
            const bestRev = Math.max(...revVals);
            const bestOtd = Math.max(...otdVals);
            const bestGap = Math.min(...gapVals);
            return (
              <div className="v1410-multi-pk-wrap" data-multi-pk-matrix="1">
                <div style={{ fontSize: 12, fontWeight: 700, color: '#0f172a', marginBottom: 4 }}>
                  多方案全景横向对比（共 {savedScenarios.length} 套 · 绿底为该行最优）
                </div>
                <table className="v12-kpi-table">
                  <thead>
                    <tr>
                      <th>对比指标</th>
                      {savedScenarios.slice(0, 5).map((sc) => (
                        <th key={`mh-${sc.scenario_id}`}>{sc.name}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td className="v12-kpi-name">预计销售金额 <span className="v12-kpi-unit">万元</span></td>
                      {savedScenarios.slice(0, 5).map((sc, idx) => (
                        <td key={`mr-${sc.scenario_id}`} className={`tnum ${revVals[idx] === bestRev && bestRev > 0 ? 'v1410-best-cell' : ''}`}>
                          ¥{fmtNum(revVals[idx], 1)}万
                        </td>
                      ))}
                    </tr>
                    <tr>
                      <td className="v12-kpi-name">准时交付率 <span className="v12-kpi-unit">%</span></td>
                      {savedScenarios.slice(0, 5).map((sc, idx) => (
                        <td key={`mo-${sc.scenario_id}`} className={`tnum ${otdVals[idx] === bestOtd && bestOtd > 0 ? 'v1410-best-cell' : ''}`}>
                          {fmtNum(otdVals[idx], 1)}%
                        </td>
                      ))}
                    </tr>
                    <tr>
                      <td className="v12-kpi-name">产能缺口 <span className="v12-kpi-unit">箱</span></td>
                      {savedScenarios.slice(0, 5).map((sc, idx) => (
                        <td key={`mg-${sc.scenario_id}`} className={`tnum ${gapVals[idx] === bestGap ? 'v1410-best-cell' : ''}`}>
                          {fmtNum(gapVals[idx], 0)}
                        </td>
                      ))}
                    </tr>
                  </tbody>
                </table>
              </div>
            );
          })()}

          {pkResult && (
            <div data-pk-result-table="1" style={{ marginTop: 4 }}>
              <div style={{ fontSize: 12, fontWeight: 600, color: '#0f172a', marginBottom: 6 }}>
                PK 结论：{pkResult.summary}（A 胜 {pkResult.wins_a} 项 · B 胜 {pkResult.wins_b} 项）
              </div>
              <table className="v12-kpi-table">
                <thead>
                  <tr>
                    <th>核心指标</th>
                    <th>方案 A：{pkResult.scenario_a?.name}</th>
                    <th>方案 B：{pkResult.scenario_b?.name}</th>
                    <th>B 相对 A</th>
                    <th>占优</th>
                  </tr>
                </thead>
                <tbody>
                  {(pkResult.metrics || []).map((m) => (
                    <tr key={m.key}>
                      <td className="v12-kpi-name">
                        {m.label}
                        <span className="v12-kpi-unit">{m.unit}</span>
                      </td>
                      <td className="tnum">{fmtNum(m.val_a, m.unit === '箱' || m.unit === '元' ? 0 : 1)}</td>
                      <td className="tnum">{fmtNum(m.val_b, m.unit === '箱' || m.unit === '元' ? 0 : 1)}</td>
                      <td className="tnum">
                        {m.diff_b_vs_a > 0 ? '+' : ''}
                        {fmtNum(m.diff_b_vs_a, m.unit === '箱' || m.unit === '元' ? 0 : 1)} {m.unit}
                      </td>
                      <td>
                        <span className={`pill ${String(m.winner).toLowerCase() === 'tie' ? 'pill-neutral' : 'pill-ok'}`} style={{ fontSize: 11 }}>
                          {String(m.winner).toLowerCase() === 'a' ? '方案 A' : String(m.winner).toLowerCase() === 'b' ? '方案 B' : '持平'}
                        </span>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
