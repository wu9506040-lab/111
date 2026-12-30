import { fmtNum } from '../../api/client';
import { useAppContext } from '../../store/AppContext';
import type { ExpiryBoardData } from './sopTypes';

export interface SopExpiryClearancePanelProps {
  expiryBoard: ExpiryBoardData | null;
  uom: string;
  onExportCsv: () => void;
}

export function SopExpiryClearancePanel({
  expiryBoard,
  uom,
  onExportCsv,
}: SopExpiryClearancePanelProps) {
  const { meta } = useAppContext();
  const hasShelfLife = meta?.policy_ui?.enable_shelf_life_control !== false;
  return (
    <div className="card" data-expiry-clearance-panel="1" style={{ padding: '14px 16px' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 12 }}>
        <div>
          <strong style={{ fontSize: 15 }}>{hasShelfLife ? '渠道效期红线与临期止损账本' : '呆滞库龄与折价去化账本'}</strong>
          <span className="sub-text" style={{ marginLeft: 10 }}>
            {hasShelfLife ? '按渠道剩余生命周期准入门槛实时拦截与测算回笼' : '按长库龄风险阈值识别呆滞库存并测算折价去化回笼'}
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', fontSize: 12 }}>
          <span className="pill pill-ok tnum">
            有效可用 {fmtNum(expiryBoard?.summary?.effective_available_qty ?? 0, 0)} {uom}
          </span>
          <span className="pill pill-warn tnum">
            {hasShelfLife ? '渠道拦截' : '库龄预警'} {expiryBoard?.summary?.blocked_sku_count ?? 0} 个 SKU / {fmtNum(expiryBoard?.summary?.at_risk_expiry_qty ?? 0, 0)} {uom}
          </span>
          <span className="pill pill-info tnum">
            去化回笼 ¥{fmtNum(expiryBoard?.summary?.clearance_recovery_wan ?? 0, 2)} 万（现金回笼）
          </span>
          <button
            type="button"
            className="btn btn-sm btn-primary"
            data-export-expiry-csv="1"
            onClick={onExportCsv}
          >
            {hasShelfLife ? '导出临期特通清货清单 (CSV)' : '导出呆滞库龄去化清单 (CSV)'}
          </button>
        </div>
      </div>

      <div className="table-wrap">
        <table className="tbl v3-compact-tbl">
          <thead>
            <tr>
              <th>SKU / 品类</th>
              <th>主渠道与收货红线</th>
              <th className="num">剩余效期</th>
              <th className="num">有效可用</th>
              <th className="num">渠道拦截风险</th>
              <th>状态</th>
              <th>建议止损渠道</th>
              <th className="num" title="清仓回笼现金减去清货费用，表示较直接报废减少的现金损失">较报废少亏</th>
            </tr>
          </thead>
          <tbody>
            {(expiryBoard?.items || []).map((row) => (
              <tr key={row.sku_id} data-expiry-row={row.sku_id}>
                <td>
                  <strong>{row.sku_name}</strong>
                  <div className="v3-cell-sub">{row.sku_id} · {row.category}</div>
                </td>
                <td>
                  <span>{row.main_channel}</span>
                  <div className="v3-cell-sub">{row.gate_desc}</div>
                </td>
                <td className="num tnum">
                  {row.remaining_days} / {row.total_shelf_life_days} 天
                  <div className="v3-cell-sub">{fmtNum(row.remaining_ratio_pct, 1)}%</div>
                </td>
                <td className="num tnum">{fmtNum(row.effective_available_qty, 0)} {uom}</td>
                <td className="num tnum">
                  <span className={row.at_risk_expiry_qty > 0 ? 'is-risk-txt' : ''}>
                    {fmtNum(row.at_risk_expiry_qty, 0)} {uom}
                  </span>
                </td>
                <td>
                  <span className={`pill ${row.status === '可正常发货' ? 'pill-ok' : row.status === '临期折价预警' ? 'pill-warn' : 'pill-risk'}`}>
                    {row.status}
                  </span>
                </td>
                <td>{row.clearance_channel || '正常渠道发货'}</td>
                <td className="num tnum">
                  {row.net_saved_yuan > 0 ? `¥${fmtNum(row.net_saved_yuan, 0)}` : '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
