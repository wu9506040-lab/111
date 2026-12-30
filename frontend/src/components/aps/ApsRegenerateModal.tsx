import { createPortal } from 'react-dom';
import { fmtNum } from '../../api/client';
import type { RegeneratePreview } from './apsTypes';

export type RegenMode = 'keep_locked' | 'clear_manual' | 'sync_demand_full';

export interface ApsRegenerateModalProps {
  open: boolean;
  onClose: () => void;
  regenLoading: boolean;
  regenPreview: RegeneratePreview | null;
  regenMode: RegenMode;
  onChangeMode: (mode: RegenMode) => void;
  freezeDays: number;
  horizonDays: number;
  uom: string;
  recomputing: boolean;
  sandboxActive: boolean;
  onRecompute: (mode: RegenMode, runInSandbox: boolean) => void;
}

export function ApsRegenerateModal({
  open,
  onClose,
  regenLoading,
  regenPreview,
  regenMode,
  onChangeMode,
  freezeDays,
  horizonDays,
  uom,
  recomputing,
  sandboxActive,
  onRecompute,
}: ApsRegenerateModalProps) {
  if (!open) return null;

  return createPortal(
    <div className="modal-mask" style={{ zIndex: 'var(--z-modal, 1100)' }} onClick={onClose}>
      <div className="modal-card v3-regen-modal" data-regenerate-modal="1" onClick={(e) => e.stopPropagation()}>
        <div className="modal-head">
          <div>
            <h3>🔄 按当前最新实况重新生成 14 天排产</h3>
            <small>同步最新需求、三仓库存、设备故障、班次加班与节拍配置；改乱了无需狂点撤销，一键清爽重算</small>
          </div>
          <button type="button" className="btn btn-xs" onClick={onClose}>关闭</button>
        </div>
        <div className="modal-body">
          <div className="v3-regen-stats">
            {regenLoading ? (
              <div className="sub-text">正在汇总最新工厂实况快照…</div>
            ) : regenPreview ? (
              <>
                <div className="v3-regen-stat"><span>冻结区保护</span><strong className="tnum">{regenPreview.frozen_count} 单</strong></div>
                <div className="v3-regen-stat"><span>人工锁单/手拖</span><strong className="tnum">{regenPreview.pinned_manual_count} 单</strong></div>
                <div className="v3-regen-stat"><span>故障/检修事件</span><strong className="tnum">{regenPreview.active_downtime_count} 项</strong></div>
                <div className="v3-regen-stat"><span>缺料拦截</span><strong className="tnum is-risk-txt">{regenPreview.shortage_wo_count} 单</strong></div>
                <div className="v3-regen-stat"><span>最新待产净需求</span><strong className="tnum">{fmtNum(regenPreview.pending_net_demand_cases, 0)} {uom}</strong></div>
                <div className="v3-regen-stat"><span>当前选线策略</span><strong>{regenPreview.line_selection_label}</strong></div>
              </>
            ) : null}
          </div>

          <div className="v3-regen-opt-list">
            <label className={`v3-regen-opt ${regenMode === 'keep_locked' ? 'is-active' : ''}`} data-regen-mode="keep_locked">
              <input type="radio" name="regenMode" checked={regenMode === 'keep_locked'} onChange={() => onChangeMode('keep_locked')} />
              <div>
                <div className="v3-regen-opt-head">
                  <strong>🛡️ 保留冻结区与人工锁单 · 按最新实况局部重排</strong>
                  <span className="pill pill-ok">推荐默认</span>
                </div>
                <small>不动前 {freezeDays} 天冻结区与手工勾选「锁单」的工单，同步最新 SKU 节拍、班次日历、故障与齐套后重排其余弹性单。</small>
              </div>
            </label>

            <label className={`v3-regen-opt ${regenMode === 'clear_manual' ? 'is-active' : ''}`} data-regen-mode="clear_manual">
              <input type="radio" name="regenMode" checked={regenMode === 'clear_manual'} onChange={() => onChangeMode('clear_manual')} />
              <div>
                <div className="v3-regen-opt-head">
                  <strong>🧹 清空全部人工拖拽 · 恢复系统最优初稿</strong>
                  <span className="pill pill-brand">告别狂点撤销</span>
                </div>
                <small>保留前 {freezeDays} 天冻结区，一键清除所有非冻结区手拖锚点与并排改动，用当前有效产能与节拍从头算出干净最优排程。</small>
              </div>
            </label>

            <label className={`v3-regen-opt ${regenMode === 'sync_demand_full' ? 'is-active' : ''}`} data-regen-mode="sync_demand_full">
              <input type="radio" name="regenMode" checked={regenMode === 'sync_demand_full'} onChange={() => onChangeMode('sync_demand_full')} />
              <div>
                <div className="v3-regen-opt-head">
                  <strong>🚀 同步最新需求与三仓库存 · 重建弹性工单并全线精排</strong>
                  <span className="pill pill-warn">全链路刷新</span>
                </div>
                <small>先按最新共识预测 + 客户实单 + 效期可用现货 + 安全库存重算净需求并补齐 D{freezeDays + 1}–D{horizonDays} 弹性工单，再全线精排并回传供需。</small>
              </div>
            </label>
          </div>
        </div>
        <div className="modal-foot" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
          <span className="sub-text">所有重排均自动留存快照，随时支持一键回滚或 Ctrl+Z 撤销</span>
          <div style={{ display: 'flex', gap: 8 }}>
            <button
              type="button"
              className="btn btn-sm btn-soft"
              data-regen-sandbox-btn="1"
              disabled={recomputing}
              onClick={() => onRecompute(regenMode, true)}
            >
              {recomputing ? '沙箱生成中…' : '🧪 在沙箱生成并对比'}
            </button>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              data-regen-direct-btn="1"
              disabled={recomputing}
              onClick={() => onRecompute(regenMode, false)}
            >
              {recomputing ? '生成中…' : sandboxActive ? '应用到当前沙箱' : '⚡ 直接重排并生效'}
            </button>
          </div>
        </div>
      </div>
    </div>,
    document.body,
  );
}
