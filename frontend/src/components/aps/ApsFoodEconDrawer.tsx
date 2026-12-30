import { useTerminology } from '../../store/AppContext';
import { fmtNum } from '../../api/client';
import { SlideDrawer } from '../SlideDrawer';
import type { AltBomUnlockOption, FoodEconData } from './apsTypes';

export interface ApsFoodEconDrawerProps {
  open: boolean;
  onClose: () => void;
  loading: boolean;
  data: FoodEconData | null;
  uom: string;
  applyingAltKey: string | null;
  onExportCsv: () => void;
  onApplyAltBomUnlock: (op: AltBomUnlockOption) => void;
}

export function ApsFoodEconDrawer({
  open,
  onClose,
  loading,
  data,
  uom,
  applyingAltKey,
  onExportCsv,
  onApplyAltBomUnlock,
}: ApsFoodEconDrawerProps) {
  const term = useTerminology();
  const tVal = data?.tou_energy?.tariff_yuan_per_kwh;
  return (
    <SlideDrawer
      open={open}
      onClose={onClose}
      title="峰谷电价节能账单与替代 BOM 测算"
      subtitle={term('tou_econ_subtitle', '针对高能耗产线做分时电价避峰排程测算，并对缺料工单评估替代物料成本与销售金额影响')}
      width={680}
    >
      {loading && !data ? (
        <div className="empty-state">正在测算峰谷电价与替代 BOM 成本…</div>
      ) : !data ? (
        <div className="empty-state">暂无测算数据，请稍后重试。</div>
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="card" data-tou-energy-card="1" style={{ padding: '12px 14px' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
              <strong>⚡ 峰谷电价排程节能账单（周度估算）</strong>
              <span className="pill pill-ok tnum">
                预计周省电费 ¥{fmtNum(data.tou_energy?.estimated_weekly_saving_yuan ?? 0, 0)}
              </span>
            </div>
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', fontSize: 12, marginBottom: 8 }}>
              <span className="pill pill-info tnum">
                谷电 {tVal?.valley != null ? `¥${tVal.valley}/kWh` : '待配置'}
              </span>
              <span className="pill pill-neutral tnum">
                平电 {tVal?.flat != null ? `¥${tVal.flat}/kWh` : '待配置'}
              </span>
              <span className="pill pill-warn tnum">
                峰电 {tVal?.peak != null ? `¥${tVal.peak}/kWh` : '待配置'}
              </span>
              <span className="sub-text tnum">
                谷电避峰工单 {data.tou_energy?.valley_shifted_jobs ?? 0} 单 · 转移电量 {fmtNum(data.tou_energy?.valley_shifted_kwh ?? 0, 0)} kWh
              </span>
            </div>
            {data.tou_energy?.summary_note && (
              <div className="sub-text">{data.tou_energy.summary_note}</div>
            )}
          </div>

          <div className="card" data-alt-bom-table="1" style={{ padding: '12px 14px' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, marginBottom: 8 }}>
              <div>
                <strong>📦 缺料工单替代 BOM / 包材替换测算</strong>
                <span className="sub-text tnum" style={{ marginLeft: 8 }}>
                  可解锁 {data.alt_bom?.unlockable_count ?? 0} 单 · 预计增加成本 ¥{fmtNum(data.alt_bom?.total_extra_cost_yuan ?? 0, 0)}
                </span>
              </div>
              <button
                type="button"
                className="btn btn-xs btn-soft"
                data-export-alt-bom-csv="1"
                onClick={onExportCsv}
              >
                导出采购审批单 (CSV)
              </button>
            </div>
            {(data.alt_bom?.options?.length ?? 0) === 0 ? (
              <div className="sub-text">当前筛选工厂下暂无需要替代料解锁的缺料工单。</div>
            ) : (
              <table className="tbl v3-compact-tbl" style={{ width: '100%', tableLayout: 'fixed' }}>
                <colgroup>
                  <col style={{ width: '22%' }} />
                  <col style={{ width: '27%' }} />
                  <col style={{ width: '13%' }} />
                  <col style={{ width: '13%' }} />
                  <col style={{ width: '25%' }} />
                </colgroup>
                <thead>
                  <tr>
                    <th>工单 / SKU</th>
                    <th>缺料 → 建议替代料</th>
                    <th className="num">额外成本</th>
                    <th className="num">单{uom}增量成本</th>
                    <th>操作与说明</th>
                  </tr>
                </thead>
                <tbody>
                  {(data.alt_bom?.options || []).map((op, idx) => {
                    const rowKey = `${op.mo_id}-${op.primary_material_id}`;
                    return (
                      <tr key={`${rowKey}-${idx}`}>
                        <td style={{ overflow: 'hidden' }}>
                          <strong style={{ display: 'block', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={op.mo_id}>{op.mo_id}</strong>
                          <div className="v3-cell-sub" style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }} title={op.sku_name}>{op.sku_name}</div>
                        </td>
                        <td>
                          <span>{op.primary_material_name}</span>
                          <div className="v3-cell-sub" style={{ whiteSpace: 'normal', wordBreak: 'break-word' }}>→ {op.alt_material_name}</div>
                        </td>
                        <td className="num tnum">¥{fmtNum(op.total_cost_delta_yuan, 0)}</td>
                        <td className="num tnum">¥{fmtNum(op.unit_cost_delta_yuan ?? 0, 2)}/{uom}</td>
                        <td>
                          <button
                            type="button"
                            className="btn btn-xs btn-primary"
                            data-apply-alt-bom={op.mo_id}
                            disabled={applyingAltKey === rowKey}
                            onClick={() => onApplyAltBomUnlock(op)}
                          >
                            {applyingAltKey === rowKey ? '解锁中…' : '采纳替代料解锁'}
                          </button>
                          {op.quality_note && <div className="v3-cell-sub" style={{ marginTop: 3, whiteSpace: 'normal', wordBreak: 'break-word', lineHeight: 1.35 }}>{op.quality_note}</div>}
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            )}

            {(data.alt_bom?.applied_approvals?.length ?? 0) > 0 && (
              <div data-alt-bom-applied-list="1" style={{ marginTop: 12, paddingTop: 10, borderTop: '1px solid #e2e8f0' }}>
                <div style={{ fontSize: 12, fontWeight: 600, color: '#15803d', marginBottom: 6 }}>
                  已批准替代料解锁留痕（持久化落库）
                </div>
                {(data.alt_bom?.applied_approvals || []).map((a, idx) => (
                  <div key={`${a.mo_id}-${idx}`} className="sub-text" style={{ marginBottom: 3 }}>
                    ✓ <strong>{a.mo_id}</strong>（{a.sku_name}）：{a.primary_material_name} → {a.alt_material_name}（+¥{fmtNum(a.extra_cost_yuan, 0)}） · {a.actor} · {a.applied_at}
                  </div>
                ))}
              </div>
            )}
          </div>
        </div>
      )}
    </SlideDrawer>
  );
}
