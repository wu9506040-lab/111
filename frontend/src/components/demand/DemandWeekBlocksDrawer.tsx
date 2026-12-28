import { fmtNum } from '../../api/client';
import { formatWeekRange } from '../../utils/weekFormat';
import { SlideDrawer } from '../SlideDrawer';
import { activityId } from './demandHelpers';
import type { Activity, Block } from './demandTypes';

export interface DemandWeekBlocksDrawerProps {
  open: boolean;
  onClose: () => void;
  formulaBlock: Block | null;
  anchorYear: number;
  blocks: Block[];
  selectedWeek: string;
  onSelectWeek: (weekStart: string) => void;
  selectedActivities: Activity[];
  busy: string;
  fmtSignedQty: (v: number, unit?: string) => string;
  onDecision: (activity: Activity, decision: 'adopt' | 'reject') => void;
}

export function DemandWeekBlocksDrawer({
  open,
  onClose,
  formulaBlock,
  anchorYear,
  blocks,
  selectedWeek,
  onSelectWeek,
  selectedActivities,
  busy,
  fmtSignedQty,
  onDecision,
}: DemandWeekBlocksDrawerProps) {
  return (
    <SlideDrawer
      open={open}
      onClose={onClose}
      title="当前选中周活动与需求构成拆解（Demand Building Blocks）"
      subtitle={formulaBlock ? `${formatWeekRange(formulaBlock.week_start, anchorYear)} · 共识会口径` : '点击共识表任意周次即可切换'}
      width={580}
    >
      <div className="v3-drawer-stack">
        {formulaBlock && (
          <div style={{ display: 'flex', justifyContent: 'flex-end', marginBottom: 4 }}>
            <span className={`v3-closed-pill ${formulaBlock.formula_closed ? 'is-ok' : 'is-risk'}`}>
              {formulaBlock.formula_closed ? '✓ 等式严格闭合' : '× 等式存在尾差'}
            </span>
          </div>
        )}
        {formulaBlock ? (
          <div className="v3-blocks-grid">
            <div className="v3-formula-side">
              <div className="v3-formula">
                <div className="v3-formula-term is-base"><span>基础自然需求</span><strong>{fmtNum(formulaBlock.base_qty, 0)}</strong></div>
                <b>+</b>
                <div className="v3-formula-term is-season"><span>季节性系数</span><strong>{fmtSignedQty(formulaBlock.seasonal_qty)}</strong></div>
                <b>+</b>
                <div className="v3-formula-term is-activity"><span>已确认商业活动</span><strong>{fmtSignedQty(formulaBlock.activity_qty)}</strong></div>
                <b>+</b>
                <div className="v3-formula-term is-manual"><span>人工调整</span><strong>{fmtSignedQty(formulaBlock.manual_adj_qty ?? 0)}</strong></div>
                <b>−</b>
                <div className="v3-formula-term is-pull"><span>促后透支</span><strong>{fmtNum(formulaBlock.pullforward_qty, 0)}</strong></div>
                <b>=</b>
                <div className="v3-formula-term is-total"><span>共识预测</span><strong>{fmtNum(formulaBlock.consensus_qty, 0)}</strong></div>
              </div>
              <div className="v3-formula-note">
                <span>等式：{formulaBlock.formula}</span>
                <span>人工编辑共识独立落入「人工调整」行，不污染统计基线与季节/活动口径，等式恒等闭合。</span>
              </div>
              <div className="v3-week-tabs">
                {blocks.map((b) => (
                  <button
                    key={b.week_start}
                    className={`v3-week-tab ${b.week_start === selectedWeek ? 'active' : ''}`}
                    onClick={() => onSelectWeek(b.week_start)}
                  >
                    {b.week_label}
                  </button>
                ))}
              </div>
            </div>
            <div className="v3-activity-side">
              <div className="v3-activity-head">
                <strong>当周商业活动明细</strong>
                <span>{selectedActivities.length} 条 · 纳入后实时重算</span>
              </div>
              <div className="v3-activity-list">
                {selectedActivities.map((a) => (
                  <div className={`v3-activity-item ${a.included ? 'is-included' : a.ignored ? 'is-ignored' : ''}`} key={activityId(a)}>
                    <div className="v3-activity-main">
                      <span className="v3-activity-type">{a.event_type}</span>
                      <strong>{a.reason || a.event_type}</strong>
                      <small>{a.sku_name} · {a.event_id} · 来源 {a.source || '—'}</small>
                    </div>
                    <span className={`v3-activity-delta ${a.delta_qty >= 0 ? 'is-up' : 'is-down'}`}>{fmtSignedQty(a.delta_qty)}</span>
                    <div className="v3-activity-actions">
                      <button
                        type="button"
                        className="btn btn-sm btn-primary"
                        disabled={busy === a.event_id || a.included || a.ignored}
                        onClick={() => onDecision(a, 'adopt')}
                      >
                        {a.included ? '已纳入' : '纳入预测'}
                      </button>
                      <button
                        type="button"
                        className="btn btn-sm"
                        disabled={busy === a.event_id || a.ignored}
                        onClick={() => onDecision(a, 'reject')}
                      >
                        {a.ignored ? '已忽略' : '忽略'}
                      </button>
                    </div>
                  </div>
                ))}
                {!selectedActivities.length && <div className="empty-state">当周无商业活动，需求构成仅含基础自然需求与季节性。</div>}
              </div>
            </div>
          </div>
        ) : <div className="empty-state">请选择周次</div>}
      </div>
    </SlideDrawer>
  );
}
