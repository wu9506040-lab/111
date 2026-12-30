import type { Dispatch, SetStateAction } from 'react';
import { apiPost, fmtNum } from '../../api/client';
import { LockIcon } from '../Icons';
import { PlanVersionBar } from '../PlanVersionBar';
import { ApsFocusFloatingBar } from './ApsFocusFloatingBar';
import { ApsProofPackBanner } from './ApsProofPackBanner';
import { ApsRecomputeReceiptBanner, type RecomputeReceiptData } from './ApsRecomputeReceiptBanner';
import type { ApsOverviewV3, ImpactNotice, MesSyncResult } from './apsTypes';

export interface ApsHeaderToolbarProps {
  ganttFocusMode: boolean;
  sandboxActive: boolean;
  canEditGantt: boolean;
  freezeBadgeText: string;
  overloadedDays: number;
  recomputing: boolean;
  opBusy: boolean;
  canUndo: boolean;
  lastUndoLabel: string;
  moreToolsOpen: boolean;
  setMoreToolsOpen: Dispatch<SetStateAction<boolean>>;
  isPeakStress: boolean;
  peakToggleBusy: boolean;
  changeoverMode: string;
  optimizingSeq: boolean;
  seqBtnLabel: string;
  apsEditMode: string;
  directEditMode: boolean;
  enableSsBorrowPool: boolean;
  syncingMes: boolean;
  factory: string;
  actorName: string;
  uom: string;
  impactNotice: ImpactNotice | null;
  mesNotice: MesSyncResult | null;
  onStartSandbox: () => void;
  onOpenRegenerateModal: () => void;
  onEnsureEditableAndRun: (label: string, fn: () => void) => void;
  onOpenCreateWo: () => void;
  onOpenCtp: () => void;
  onUndo: () => void;
  onOpenExecPlan: () => void;
  onReloadOverview: () => void;
  onOpenExecLoop: () => void;
  onOpenAltBom: () => void;
  onConsolidateBatchesSuccess: (overview: ApsOverviewV3) => void;
  onSetOpBusy: (busy: boolean) => void;
  onPushToast: (type: 'ok' | 'warn' | 'err', msg: string) => void;
  onTogglePeakStress: (enable: boolean) => void;
  onOpenEnterpriseConstraints: () => void;
  onOptimizeSequence: () => void;
  onToggleDirectEditMode: () => void;
  onOpenMergeWo: () => void;
  onOpenAddLine: () => void;
  onOpenCreateDt: () => void;
  onOpenSsBalance: () => void;
  onOpenShortage: () => void;
  onOpenCapDrawer: () => void;
  onOpenFoodEcon: () => void;
  onNavigateConfigRules: () => void;
  onOpenDispatch: () => void;
  onSyncMes: () => void;
  onDismissImpactNotice: () => void;
  onDismissMesNotice: () => void;
  focusSummary?: {
    horizonDays: number;
    otdPct: number;
    bottleneckCode: string;
    bottleneckLoadPct: number;
    setupCipHours: number;
    riskTotal: number;
    sandboxOpsCount: number;
    canUndoFormal: boolean;
  };
  onExitFocus?: () => void;
  recomputeReceipt?: RecomputeReceiptData | null;
  onlyRecomputeChanged?: boolean;
  onToggleOnlyRecomputeChanged?: () => void;
  onDismissRecomputeReceipt?: () => void;
}

export function ApsHeaderToolbar({
  ganttFocusMode,
  sandboxActive,
  canEditGantt,
  freezeBadgeText,
  overloadedDays,
  recomputing,
  opBusy,
  canUndo,
  lastUndoLabel,
  moreToolsOpen,
  setMoreToolsOpen,
  isPeakStress,
  peakToggleBusy,
  changeoverMode,
  optimizingSeq,
  seqBtnLabel,
  apsEditMode,
  directEditMode,
  enableSsBorrowPool,
  syncingMes,
  factory,
  actorName,
  uom,
  impactNotice,
  mesNotice,
  onStartSandbox,
  onOpenRegenerateModal,
  onEnsureEditableAndRun,
  onOpenCreateWo,
  onOpenCtp,
  onUndo,
  onOpenExecPlan,
  onReloadOverview,
  onOpenExecLoop,
  onOpenAltBom,
  onConsolidateBatchesSuccess,
  onSetOpBusy,
  onPushToast,
  onTogglePeakStress,
  onOpenEnterpriseConstraints,
  onOptimizeSequence,
  onToggleDirectEditMode,
  onOpenMergeWo,
  onOpenAddLine,
  onOpenCreateDt,
  onOpenSsBalance,
  onOpenShortage,
  onOpenCapDrawer,
  onOpenFoodEcon,
  onNavigateConfigRules,
  onOpenDispatch,
  onSyncMes,
  onDismissImpactNotice,
  onDismissMesNotice,
  focusSummary,
  onExitFocus,
  recomputeReceipt,
  onlyRecomputeChanged,
  onToggleOnlyRecomputeChanged,
  onDismissRecomputeReceipt,
}: ApsHeaderToolbarProps) {
  return (
    <>
      {ganttFocusMode && focusSummary && onExitFocus && (
        <ApsFocusFloatingBar
          sandboxActive={sandboxActive}
          canEditGantt={canEditGantt}
          horizonDays={focusSummary.horizonDays}
          otdPct={focusSummary.otdPct}
          bottleneckCode={focusSummary.bottleneckCode}
          bottleneckLoadPct={focusSummary.bottleneckLoadPct}
          setupCipHours={focusSummary.setupCipHours}
          riskTotal={focusSummary.riskTotal}
          sandboxOpsCount={focusSummary.sandboxOpsCount}
          canUndoFormal={focusSummary.canUndoFormal}
          lastUndoLabel={lastUndoLabel}
          opBusy={opBusy}
          onUndo={onUndo}
          onExitFocus={onExitFocus}
        />
      )}
      {/* 顶部单行紧凑命令栏（专注甘特图模式下自动隐藏） */}
      {!ganttFocusMode && (
        <div className="v3-aps-topbar v1417-aps-topbar">
          <div className="v3-aps-meta v1417-aps-meta">
            <span
              className={`v3-version-pill ${sandboxActive ? 'is-sandbox' : canEditGantt ? 'is-direct' : 'is-protected'}`}
              data-aps-edit-badge={sandboxActive ? 'sandbox' : canEditGantt ? 'direct' : 'protected'}
              title={
                sandboxActive
                  ? '沙箱调产中（可拖拽 · 改乱一键放弃）'
                  : canEditGantt
                    ? '正式版直改模式（每次改动留撤销快照）'
                    : '正式排产（防误触只读 · 点沙箱自由调）'
              }
            >
              {sandboxActive ? '🧪 沙箱调产中' : canEditGantt ? '🔓 正式直改' : '🔒 正式只读'}
            </span>
            <span className="v3-freeze-pill" data-aps-freeze-pill="1">
              <LockIcon size={11} /> {freezeBadgeText}
            </span>
            {overloadedDays > 0 && (
              <span className="pill pill-risk tnum">⚠ {overloadedDays}日超载</span>
            )}
          </div>

          <div className="v3-aps-actions v1417-aps-actions">
            {!sandboxActive && (
              <button
                type="button"
                className="btn btn-xs btn-sim-entry"
                data-aps-enter-sandbox="1"
                onClick={onStartSandbox}
                title="克隆当前正式排程到隔离沙箱：自由拖拽/拆合单/加班对比，改乱一键放弃，满意后转正"
              >
                🧪 沙箱调产
              </button>
            )}
            <button
              type="button"
              className="btn btn-xs btn-soft"
              data-open-regenerate-modal="1"
              disabled={recomputing || opBusy}
              style={{ borderColor: '#2563eb', color: '#1d4ed8', fontWeight: 600 }}
              onClick={onOpenRegenerateModal}
              title="按当前最新需求、库存、班次、故障与节拍重新生成排产"
            >
              🔄 重排
            </button>
            <button
              type="button"
              className="btn btn-xs"
              disabled={!canUndo || opBusy}
              style={
                canUndo && !opBusy
                  ? { background: '#fef3c7', borderColor: '#f59e0b', color: '#92400e', fontWeight: 700 }
                  : undefined
              }
              title={canUndo ? `撤销：${lastUndoLabel}（快捷键 Ctrl+Z）` : '暂无可撤销操作'}
              data-aps-undo-btn="1"
              onClick={onUndo}
            >
              {`↩ 撤销${sandboxActive ? ` (${focusSummary?.sandboxOpsCount ?? 0})` : ''}`}
            </button>
            <button
              type="button"
              className="btn btn-xs"
              data-open-create-wo="1"
              onClick={() => onEnsureEditableAndRun('新增/急单插队', onOpenCreateWo)}
            >
              + 急单插队
            </button>
            <button
              type="button"
              className="btn btn-xs btn-soft"
              data-aps-ctp-btn="1"
              onClick={onOpenCtp}
              title="一键穿透现货/原料/产线槽位与净增贡献利润，秒答急单能否接"
            >
              ⚡ 急单 CTP 秒答
            </button>
            <button
              type="button"
              className="btn btn-xs btn-primary"
              data-open-exec-plan="1"
              onClick={onOpenExecPlan}
              title="生成可直接下发车间的可执行生产计划表并导出 Excel"
            >
              📋 可执行计划表
            </button>
            <PlanVersionBar domain="aps" onChanged={onReloadOverview} />

            <div className="v3-aps-more-wrap">
              <button
                type="button"
                className={`btn btn-xs ${moreToolsOpen ? 'btn-soft' : ''}`}
                data-aps-more-tools="1"
                onClick={() => setMoreToolsOpen((v) => !v)}
                title="展开合批、BOM替代料、执行闭环、旺季压测、硬约束等高级工具"
              >
                ⚙ 更多工具 {moreToolsOpen ? '▴' : '▾'}
              </button>
              {moreToolsOpen && (
                <div className="v3-aps-more-menu" data-aps-more-menu="1" onMouseLeave={() => setMoreToolsOpen(false)}>
                  <div className="v3-aps-more-group">
                    <span className="v3-aps-more-title">常用高级排程</span>
                    <button
                      type="button"
                      className="v3-aps-more-item"
                      data-open-exec-loop="1"
                      onClick={() => { setMoreToolsOpen(false); onOpenExecLoop(); }}
                    >
                      ⚙️ 执行闭环校准（MES 节拍偏差）
                    </button>
                    <button
                      type="button"
                      className="v3-aps-more-item"
                      onClick={() => { setMoreToolsOpen(false); onOpenAltBom(); }}
                    >
                      🔄 多级 BOM 与替代料
                    </button>
                    <button
                      type="button"
                      className="v3-aps-more-item"
                      data-testid="aps-consolidate-batches-btn"
                      disabled={opBusy || sandboxActive}
                      onClick={async () => {
                        setMoreToolsOpen(false);
                        onSetOpBusy(true);
                        try {
                          const res = await apiPost<{
                            merged_groups: number;
                            removed_orders: number;
                            topped_up_orders: number;
                            added_prebuild_qty: number;
                            saved_changeover_hours: number;
                            overview: ApsOverviewV3;
                          }>('/aps/consolidate-batches', {
                            factory,
                            merge_window_days: 7,
                            min_batch_qty: 800,
                            top_up_small: true,
                            actor: actorName,
                          });
                          onConsolidateBatchesSuccess(res.overview);
                          onPushToast(
                            'ok',
                            `🔗 已完成合批与同工艺连排：合并 ${res.merged_groups} 组（减碎单 ${res.removed_orders} 笔，省换线约 ${res.saved_changeover_hours}h），小单提前备库上浮 ${res.topped_up_orders} 笔（+${fmtNum(res.added_prebuild_qty, 0)} ${uom}）`,
                          );
                        } catch (e: unknown) {
                          onPushToast('err', `合批失败：${e instanceof Error ? e.message : '未知错误'}`);
                        } finally {
                          onSetOpBusy(false);
                        }
                      }}
                    >
                      🔗 小单合批 / 同工艺联排
                    </button>
                    <button
                      type="button"
                      className="v3-aps-more-item"
                      data-testid="v135-peak-toggle-btn"
                      disabled={peakToggleBusy || sandboxActive}
                      onClick={() => { setMoreToolsOpen(false); onTogglePeakStress(!isPeakStress); }}
                    >
                      {peakToggleBusy ? '切换中…' : isPeakStress ? '🔥 退出旺季满载压测（还原基线）' : '🔥 旺季满载压测 (85–95%)'}
                    </button>
                    <button
                      type="button"
                      className="v3-aps-more-item"
                      data-testid="v13-constraints-btn"
                      onClick={() => { setMoreToolsOpen(false); onOpenEnterpriseConstraints(); }}
                    >
                      🛡️ 高级硬约束与闭环（副资源 / 暂存 / 委外）
                    </button>
                  </div>
                  <div className="v3-aps-more-group">
                    <span className="v3-aps-more-title">排程微调与异常处置</span>
                    {changeoverMode !== 'none' && (
                      <button
                        type="button"
                        className="v3-aps-more-item"
                        data-optimize-sequence-btn="1"
                        disabled={optimizingSeq || opBusy}
                        onClick={() => { setMoreToolsOpen(false); onOptimizeSequence(); }}
                      >
                        {optimizingSeq ? '排顺中…' : seqBtnLabel}
                      </button>
                    )}
                    {!sandboxActive && apsEditMode === 'protected_with_override' && (
                      <button
                        type="button"
                        className="v3-aps-more-item"
                        data-aps-direct-edit-toggle="1"
                        onClick={() => {
                          setMoreToolsOpen(false);
                          onToggleDirectEditMode();
                        }}
                      >
                        {directEditMode ? '🔒 锁回正式版只读' : '🔓 临时解锁直改正式版'}
                      </button>
                    )}
                    <button type="button" className="v3-aps-more-item" data-open-merge-wo="1" onClick={() => { setMoreToolsOpen(false); onEnsureEditableAndRun('合单', onOpenMergeWo); }}>
                      工单合单
                    </button>
                    <button type="button" className="v3-aps-more-item" data-open-add-line="1" onClick={() => { setMoreToolsOpen(false); onEnsureEditableAndRun('新增备用产线', onOpenAddLine); }}>
                      + 新增备用产线
                    </button>
                    <button type="button" className="v3-aps-more-item" data-open-create-dt="1" onClick={() => { setMoreToolsOpen(false); onEnsureEditableAndRun('新增故障/检修', onOpenCreateDt); }}>
                      + 新增检修/故障
                    </button>
                  </div>
                  <div className="v3-aps-more-group">
                    <span className="v3-aps-more-title">库存、产能与规则</span>
                    {enableSsBorrowPool && (
                      <button
                        type="button"
                        className="v3-aps-more-item"
                        data-open-ss-balance="1"
                        onClick={() => {
                          setMoreToolsOpen(false);
                          onEnsureEditableAndRun('安全库存平衡池', onOpenSsBalance);
                        }}
                      >
                        安全库存平衡池
                      </button>
                    )}
                    <button
                      type="button"
                      className="v3-aps-more-item"
                      data-open-shortage="1"
                      onClick={() => {
                        setMoreToolsOpen(false);
                        onOpenShortage();
                      }}
                    >
                      缺货分货看板
                    </button>
                    <button type="button" className="v3-aps-more-item" onClick={() => { setMoreToolsOpen(false); onOpenCapDrawer(); }}>
                      日产能与班次明细
                    </button>
                    <button
                      type="button"
                      className="v3-aps-more-item"
                      data-open-food-econ="1"
                      onClick={() => {
                        setMoreToolsOpen(false);
                        onOpenFoodEcon();
                      }}
                    >
                      ⚡ 峰谷电价与替代BOM测算
                    </button>
                    <button type="button" className="v3-aps-more-item" onClick={() => { setMoreToolsOpen(false); onNavigateConfigRules(); }}>
                      排程计划规则配置
                    </button>
                  </div>
                  <div className="v3-aps-more-group">
                    <span className="v3-aps-more-title">车间下发与协同</span>
                    <button
                      type="button"
                      className="v3-aps-more-item"
                      data-open-dispatch="1"
                      onClick={() => {
                        setMoreToolsOpen(false);
                        onOpenDispatch();
                      }}
                    >
                      车间生产计划单
                    </button>
                    {!sandboxActive && (
                      <button type="button" className="v3-aps-more-item" disabled={syncingMes} onClick={() => { setMoreToolsOpen(false); onSyncMes(); }}>
                        {syncingMes ? '下发中…' : '下发至 MES 执行'}
                      </button>
                    )}
                  </div>
                </div>
              )}
            </div>
          </div>
        </div>
      )}

      {/* 重排结果回执横幅（专注模式与常规模式均可见） */}
      <ApsRecomputeReceiptBanner
        receipt={recomputeReceipt ?? null}
        onlyChangedActive={Boolean(onlyRecomputeChanged)}
        onToggleOnlyChanged={onToggleOnlyRecomputeChanged ?? (() => {})}
        onUndo={onUndo}
        onDismiss={onDismissRecomputeReceipt ?? (() => {})}
      />

      {/* 挤占/顺延影响 & 自证排产验算单横幅 */}
      {impactNotice && (
        <ApsProofPackBanner notice={impactNotice} onDismiss={onDismissImpactNotice} />
      )}

      {/* Shadow Mode / MES 下发回执横幅 */}
      {mesNotice && (
        <div className={`banner ${mesNotice.mode === 'shadow' ? 'banner-warn' : 'banner-ok'} v3-sim-notice`}>
          <span>
            <strong>{mesNotice.mode === 'shadow' ? 'Shadow Mode 影子保护提示' : 'MES 下发成功'}</strong> · {mesNotice.message}
          </span>
          <button className="btn btn-xs" onClick={onDismissMesNotice}>关闭提示</button>
        </div>
      )}
    </>
  );
}
