import { useMemo, useState } from 'react';
import { fmtNum } from '../../api/client';
import type { LineLoad } from '../ApsInterventionModals';
import type { FjspRoutingNetwork } from './apsTypes';

export interface ApsProcessCapabilityMatrixProps {
  network: FjspRoutingNetwork;
  lines: LineLoad[];
  uom: string;
  onJumpToSku: (skuId: string) => void;
}

export function ApsProcessCapabilityMatrix({
  network,
  lines,
  uom,
  onJumpToSku,
}: ApsProcessCapabilityMatrixProps) {
  const [onlyMulti, setOnlyMulti] = useState(false);
  const [skuSearch, setSkuSearch] = useState('');

  const lineCols = useMemo(() => {
    const map = new Map<string, string>();
    lines.forEach((l) => map.set(l.line_code, l.line_name));
    network.work_centers.forEach((wc) => wc.lines.forEach((wl) => {
      if (!map.has(wl.line_code)) map.set(wl.line_code, wl.line_name);
    }));
    return Array.from(map.entries()).map(([line_code, line_name]) => ({ line_code, line_name }));
  }, [lines, network.work_centers]);

  const filteredSkus = useMemo(() => {
    const q = skuSearch.trim().toLowerCase();
    return network.sku_process_matrix.filter((row) => {
      if (onlyMulti && !(row.process_count > 1 || row.has_multi_level_bom || row.compatible_line_count > 1)) return false;
      if (q && !row.sku_id.toLowerCase().includes(q) && !row.sku_name.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [network.sku_process_matrix, onlyMulti, skuSearch]);

  const processCols = useMemo(
    () => network.work_centers.map((wc) => ({ process_code: wc.process_code, process_name: wc.process_name })),
    [network.work_centers],
  );

  return (
    <div className="v3-proc-matrix" data-aps-process-matrix-view="1">
      {/* Part A: Work Center Pools (Multiple SKUs sharing the same process) */}
      <div className="v3-pm-section">
        <div className="v3-pm-sec-head">
          <h4>A. 工作中心 / 工艺池总览（多个 SKU 共用同一工艺）</h4>
          <span className="sub-text">
            {network.summary.work_center_count} 个工作中心 · {network.summary.shared_process_sku_count} 个 SKU 存在同工艺争抢 · 点击 SKU 胶囊跳转至订单/BOM 工序视图
          </span>
        </div>
        <div className="v3-pm-wc-grid">
          {network.work_centers.map((wc) => (
            <div key={wc.process_code} className={`v3-pm-wc-card ${wc.is_bottleneck ? 'is-bottleneck' : ''}`}>
              <div className="v3-pm-wc-top">
                <div>
                  <strong>{wc.process_name}</strong>
                  <small>{wc.process_code} · {wc.line_count} 条兼容产线 · {wc.sku_count} 个共用 SKU</small>
                </div>
                <span className={`pill tnum ${wc.is_bottleneck ? 'pill-risk' : wc.avg_load_pct >= 65 ? 'pill-warn' : 'pill-ok'}`}>
                  负荷 {wc.avg_load_pct}%
                </span>
              </div>
              <div className="v3-pm-wc-lines">
                {wc.lines.map((wl) => (
                  <div key={wl.line_code} className="v3-pm-wc-line-row tnum">
                    <span className="v3-pm-line-badge">{wl.line_code}</span>
                    <span className="v3-pm-line-name">{wl.line_name}</span>
                    <span className={`v3-pm-pri ${wl.is_primary ? 'is-pri' : ''}`}>
                      {wl.is_primary ? '主' : '替'} {Math.round(wl.eff_factor * 100)}%
                    </span>
                    <div className="v3-pm-mini-bar">
                      <div style={{ width: `${Math.min(100, wl.load_pct)}%`, background: wl.load_pct >= 85 ? '#dc2626' : wl.load_pct >= 65 ? '#d97706' : '#2563eb' }} />
                    </div>
                    <span className="v3-pm-load-txt">{wl.load_pct}%</span>
                  </div>
                ))}
              </div>
              {wc.shared_skus.length > 0 && (
                <div className="v3-pm-shared-skus">
                  {wc.shared_skus.slice(0, 8).map((sk) => (
                    <button
                      key={sk.sku_id}
                      type="button"
                      className="v3-pm-sku-chip tnum"
                      title={`${sk.sku_id} ${sk.sku_name} · ${sk.mo_count}单 · ${fmtNum(sk.total_qty, 0)}${uom} · 占用 ${sk.total_hours}h（产线: ${sk.lines_used.join('/')}）`}
                      onClick={() => onJumpToSku(sk.sku_id)}
                    >
                      {sk.sku_name} · {sk.mo_count}单
                    </button>
                  ))}
                  {wc.shared_skus.length > 8 && (
                    <span className="v3-pm-more">+{wc.shared_skus.length - 8} 个</span>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      </div>

      {/* Part B: Process x Line Capability Matrix */}
      <div className="v3-pm-section">
        <div className="v3-pm-sec-head">
          <h4>B. 工艺 × 产线能力矩阵（Capability Matrix）</h4>
          <span className="sub-text">展示每道工艺可分配的主线与替代产线及其节拍折损系数</span>
        </div>
        <div className="v3-pm-table-wrap">
          <table className="v3-pm-table">
            <thead>
              <tr>
                <th className="is-sticky-col">工艺 / 工作中心</th>
                {lineCols.map((lc) => (
                  <th key={lc.line_code} title={lc.line_name}>{lc.line_code}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {network.work_centers.map((wc) => {
                const lineMap = new Map(wc.lines.map((wl) => [wl.line_code, wl]));
                return (
                  <tr key={wc.process_code}>
                    <td className="is-sticky-col">
                      <strong>{wc.process_name}</strong>
                      <small>{wc.process_code}</small>
                    </td>
                    {lineCols.map((lc) => {
                      const wl = lineMap.get(lc.line_code);
                      return (
                        <td key={lc.line_code} className={wl ? (wl.is_primary ? 'is-pri-cell' : 'is-alt-cell') : 'is-empty-cell'}>
                          {wl ? (
                            <div className="tnum">
                              <strong>{wl.is_primary ? '主' : '替'} {Math.round(wl.eff_factor * 100)}%</strong>
                              <small>{wl.scheduled_hours}h</small>
                            </div>
                          ) : '—'}
                        </td>
                      );
                    })}
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* Part C: SKU x Process Many-to-Many Coverage Matrix */}
      <div className="v3-pm-section">
        <div className="v3-pm-sec-head">
          <h4>C. SKU × 工艺多对多覆盖矩阵（横向：1 SKU 跨多工艺 · 纵向：多 SKU 共用同工艺）</h4>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <label className="sop-risk-check">
              <input type="checkbox" checked={onlyMulti} onChange={(e) => setOnlyMulti(e.target.checked)} />
              仅看多工艺 / 多产线 / 半成品 SKU
            </label>
            <input
              className="text-input v3-queue-search"
              style={{ width: 170, height: 26 }}
              placeholder="搜 SKU 编码 / 名称"
              value={skuSearch}
              onChange={(e) => setSkuSearch(e.target.value)}
            />
          </div>
        </div>
        <div className="v3-pm-table-wrap">
          <table className="v3-pm-table">
            <thead>
              <tr>
                <th className="is-sticky-col">SKU</th>
                {processCols.map((pc) => (
                  <th key={pc.process_code} title={pc.process_code}>{pc.process_name}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {filteredSkus.slice(0, 30).map((row) => (
                <tr key={row.sku_id}>
                  <td className="is-sticky-col">
                    <button type="button" className="link-btn" style={{ padding: 0, textAlign: 'left', fontWeight: 600 }} onClick={() => onJumpToSku(row.sku_id)}>
                      {row.sku_name}
                    </button>
                    <small>
                      {row.sku_id} · {row.process_count}工艺 / {row.compatible_line_count}线
                      {row.has_multi_level_bom ? ' · BOM半成品' : ''}
                    </small>
                  </td>
                  {processCols.map((pc) => {
                    const matched = row.processes.filter((p) => p.process_code === pc.process_code);
                    return (
                      <td key={pc.process_code} className={matched.length > 0 ? 'is-covered-cell' : 'is-empty-cell'}>
                        {matched.length > 0 ? matched.map((m) => (
                          <div key={`${m.op_seq}`} className="tnum">
                            <strong>Op{m.op_seq} · {m.primary_line}</strong>
                            {m.alt_lines.length > 1 && <small>替:{m.alt_lines.filter((a) => a.line_code !== m.primary_line).map((a) => a.line_code).join(',')}</small>}
                          </div>
                        )) : '—'}
                      </td>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
          {filteredSkus.length > 30 && (
            <div className="sub-text" style={{ padding: '6px 10px' }}>仅展示前 30 条（共 {filteredSkus.length} 条），请使用搜索框精确定位 SKU。</div>
          )}
        </div>
      </div>
    </div>
  );
}
