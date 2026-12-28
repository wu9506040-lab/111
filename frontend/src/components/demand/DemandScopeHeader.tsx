import { PlanVersionBar } from '../PlanVersionBar';
import { RichHoverCard } from '../RichHoverCard';
import { TermTip } from '../TermTip';
import TraceNumber from '../TraceNumber';
import { downloadExportFile, fmtNum } from '../../api/client';
import {
  type AggregationMode,
  type EffectiveGranularity,
  type GranularityChoice,
  granularityLabel,
} from '../../utils/timeSeries';
import type {
  Board,
  ForecastConfigData,
  Metric,
  RollingWindow,
  ScopeData,
  ScopeNode,
} from './demandTypes';

export interface DemandScopeHeaderProps {
  effectiveVersion: string;
  activeVersion: string;
  effectiveBoard: Board;
  archived: boolean;
  isCustomDateRange: boolean;
  rollingWindow: RollingWindow;
  rawWeekSpan: number;
  dateStart: string;
  dateEnd: string;
  dateCheck: { valid: boolean; error?: string };
  granularityChoice: GranularityChoice;
  granularity: EffectiveGranularity;
  aggMode: AggregationMode;
  metric: Metric;
  baseUom: string;
  stamp: string;
  pipelineBusy: boolean;
  busy: string;
  factory: string;
  selectedNode: ScopeNode | null;
  scopeSkuCount: number;
  futureN: number;
  activeFutureN: number;
  fcConfig: ForecastConfigData | null;
  isSkuScope: boolean;
  selectedSkuId: string;
  total8AmountWan: number;
  total8: number;
  scopeWape: number;
  summary: ScopeData['summary'];
  scopePending: number;
  setRollingWindow: (w: RollingWindow) => void;
  setDateStart: (v: string) => void;
  setDateEnd: (v: string) => void;
  setGranularityChoice: (c: GranularityChoice) => void;
  setAggMode: (m: AggregationMode) => void;
  setMetric: (m: Metric) => void;
  setVersion: (v: string) => void;
  setPromoOpen: (open: boolean) => void;
  runPromoPreview: () => Promise<void>;
  handleRunPipeline: () => Promise<void>;
  refreshAll: () => void;
  handlePublish: () => Promise<void>;
  openActivityManager: () => Promise<void>;
  openConsensusHistory: () => Promise<void>;
  openEvents: () => Promise<void>;
}

export function DemandScopeHeader({
  effectiveVersion,
  activeVersion,
  effectiveBoard,
  archived,
  isCustomDateRange,
  rollingWindow,
  rawWeekSpan,
  dateStart,
  dateEnd,
  dateCheck,
  granularityChoice,
  granularity,
  aggMode,
  metric,
  baseUom,
  stamp,
  pipelineBusy,
  busy,
  factory,
  selectedNode,
  scopeSkuCount,
  futureN,
  activeFutureN,
  fcConfig,
  isSkuScope,
  selectedSkuId,
  total8AmountWan,
  total8,
  scopeWape,
  summary,
  scopePending,
  setRollingWindow,
  setDateStart,
  setDateEnd,
  setGranularityChoice,
  setAggMode,
  setMetric,
  setVersion,
  setPromoOpen,
  runPromoPreview,
  handleRunPipeline,
  refreshAll,
  handlePublish,
  openActivityManager,
  openConsensusHistory,
  openEvents,
}: DemandScopeHeaderProps) {
  return (
    <>
      <section className="v3-demand-versionbar">
        <div className="v3-version-left">
          <span className="pill pill-brand">当前生效版本</span>
          <strong className="tnum">{effectiveVersion || '—'}</strong>
          {effectiveBoard.locked && <span className="v3-lock-pill">🔒 基准只读</span>}
          <select
            className="ctx-select v3-select v3-window-select"
            aria-label="滚动时间区间"
            value={isCustomDateRange ? 'custom' : String(rollingWindow)}
            onChange={(e) => {
              const v = e.target.value;
              if (v === 'custom') return;
              setRollingWindow(Number(v) as RollingWindow);
              setDateStart('');
              setDateEnd('');
            }}
          >
            <option value="52">近2年（历史1年+预测1年）</option>
            <option value="26">未来半年（近 8 + 未来 26 周）</option>
            <option value="13">未来 3 个月（近 4 + 未来 13 周）</option>
            <option value="8">未来 2 个月（近 4 + 未来 8 周）</option>
            <option value="4">未来 1 个月（近 4 + 未来 4 周）</option>
            {isCustomDateRange && (
              <option value="custom">自定义区间（{rawWeekSpan} 周）</option>
            )}
          </select>
          <div className="v3-daterange-group" data-demand-daterange="1" style={{ display: 'inline-flex', alignItems: 'center', gap: 4 }}>
            <input
              type={dateStart ? 'date' : 'text'}
              placeholder="开始日期"
              onFocus={(e) => { e.currentTarget.type = 'date'; }}
              onBlur={(e) => { if (!e.currentTarget.value) e.currentTarget.type = 'text'; }}
              className="text-input"
              aria-label="自定义开始日期"
              title="自定义起止区间：开始日期"
              value={dateStart}
              onChange={(e) => setDateStart(e.target.value)}
              style={{ height: 28, fontSize: 12, padding: '0 6px', width: 112 }}
            />
            <span style={{ color: 'var(--muted)', fontSize: 12 }}>~</span>
            <input
              type={dateEnd ? 'date' : 'text'}
              placeholder="结束日期"
              onFocus={(e) => { e.currentTarget.type = 'date'; }}
              onBlur={(e) => { if (!e.currentTarget.value) e.currentTarget.type = 'text'; }}
              className="text-input"
              aria-label="自定义结束日期"
              title="自定义起止区间：结束日期"
              value={dateEnd}
              onChange={(e) => setDateEnd(e.target.value)}
              style={{ height: 28, fontSize: 12, padding: '0 6px', width: 112 }}
            />
            {isCustomDateRange && (
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() => { setDateStart(''); setDateEnd(''); }}
                title="恢复快捷滚动区间"
              >
                恢复滚动
              </button>
            )}
            {!dateCheck.valid && (
              <button
                type="button"
                className="btn btn-xs is-risk"
                data-date-swap-btn="1"
                onClick={() => { const s = dateStart; setDateStart(dateEnd); setDateEnd(s); }}
                title={dateCheck.error}
              >
                日期反向 · 点此对调
              </button>
            )}
          </div>
          <div className="seg-group" data-granularity-group="1">
            <button
              type="button"
              className={`seg-btn ${granularityChoice === 'auto' ? 'active' : ''}`}
              onClick={() => setGranularityChoice('auto')}
            >
              自动{granularityChoice === 'auto' ? `(${granularityLabel(granularity)})` : ''}
            </button>
            <button type="button" className={`seg-btn ${granularityChoice === 'week' ? 'active' : ''}`} onClick={() => setGranularityChoice('week')}>周</button>
            <button type="button" className={`seg-btn ${granularityChoice === 'month' ? 'active' : ''}`} onClick={() => setGranularityChoice('month')}>月</button>
            <button type="button" className={`seg-btn ${granularityChoice === 'quarter' ? 'active' : ''}`} onClick={() => setGranularityChoice('quarter')}>季</button>
          </div>
          {granularity !== 'week' && (
            <div className="seg-group" data-agg-mode-group="1" title="月/季视图可切为「周均」以消除残月与 4/5 周差异">
              <button type="button" className={`seg-btn ${aggMode === 'sum' ? 'active' : ''}`} onClick={() => setAggMode('sum')}>总量</button>
              <button type="button" className={`seg-btn ${aggMode === 'weekly_avg' ? 'active' : ''}`} onClick={() => setAggMode('weekly_avg')}>周均</button>
            </div>
          )}
          <div className="seg-group">
            <button className={`seg-btn ${metric === 'amount' ? 'active' : ''}`} onClick={() => setMetric('amount')}>金额 万元</button>
            <button className={`seg-btn ${metric === 'qty' ? 'active' : ''}`} onClick={() => setMetric('qty')}>数量 {baseUom}</button>
          </div>
        </div>
        <div className="v3-demand-actions">
          <span className="v3-updated tnum">上次发布 {stamp ? stamp.replace('T', ' ').slice(5, 16) : '—'}</span>
          <button
            type="button"
            className="btn btn-sm btn-soft"
            onClick={() => {
              setPromoOpen(true);
              void runPromoPreview();
            }}
          >
            多 SKU 临时促销测算
          </button>
          <button className="btn btn-sm" disabled={pipelineBusy} onClick={() => void handleRunPipeline()}>
            {pipelineBusy ? '重算中…' : '智能重算（草稿态）'}
          </button>
          <PlanVersionBar domain="demand" onChanged={() => refreshAll()} />
          <button className="btn btn-sm btn-primary" disabled={busy === 'publish'} onClick={() => void handlePublish()}>
            {busy === 'publish' ? '生成排产中…' : '一键生成/更新生产工单'}
          </button>
          <button type="button" className="btn btn-sm btn-soft" onClick={() => { void openActivityManager(); }} data-open-activity-modal="1">
            + 商业活动管理
          </button>
          <button type="button" className="btn btn-sm btn-soft" onClick={() => { void openConsensusHistory(); }} data-open-consensus-history="1">
            变更历史
          </button>
          <button type="button" className="btn btn-sm" onClick={() => void downloadExportFile('forecast', factory, effectiveVersion)}>导出</button>
        </div>
      </section>

      {archived && (
        <div className="banner banner-warn">
          正在查看历史归档版本 {effectiveVersion}，基线只读；切换回当前执行版可继续协同编辑。
          <button className="btn btn-sm" onClick={() => setVersion(activeVersion)}>返回当前执行版</button>
        </div>
      )}

      <section className="v3-scope-strip">
        <div className="v3-scope-item is-wide">
          <span>当前审阅范围</span>
          <strong>{selectedNode?.label || '集团大盘'}</strong>
          <small>{selectedNode?.demand_class || 'ABC-XYZ 全量'} · {scopeSkuCount} 个 SKU</small>
        </div>
        <RichHoverCard
          as="div"
          className="v3-scope-item"
          content={{
            title: `未来 ${futureN} 周共识预测总额`,
            badge: effectiveVersion || 'v1.7',
            formula: '共识预测 = 基础自然需求 + 季节增量 + 已采纳商业活动 − 促后透支回落',
            rows: [
              { label: '统计基线覆盖模型', value: fcConfig ? fcConfig.model_distribution.slice(0, 3).map((m) => `${m.model_name}(${m.sku_count})`).join(' / ') : '多模型自动赛马', tone: 'brand' },
              { label: '历史清洗处理', value: fcConfig ? `断货还原 ${fcConfig.cleaning_stats.stockout_restored_records} 条 · 3σ过滤 ${fcConfig.cleaning_stats.outlier_smoothed_records} 条` : '已开启缺货还原与异常过滤' },
            ],
            footer: '点击下方「模型与算法配置 ⚙」可人工切换模型或调整清洗开关',
          }}
        >
          <span>{isCustomDateRange ? `区间内 ${activeFutureN} 周预测总额` : `未来 ${activeFutureN} 周预测总额`}</span>
          <strong>
            <TraceNumber
              traceRef={isSkuScope && selectedSkuId ? `demand_week:${selectedSkuId}:main` : 'demand_total:all:main'}
              title="点击查看与当前范围 100% 同源的白盒预测公式链"
            >
              {fmtNum(metric === 'amount' ? total8AmountWan : total8, metric === 'amount' ? 1 : 0)} {metric === 'amount' ? '万元' : baseUom}
            </TraceNumber>
          </strong>
        </RichHoverCard>
        <RichHoverCard
          as="div"
          className="v3-scope-item"
          content={{
            title: '近 4 周预测误差率',
            badge: `准确度 ${fmtNum(Math.max(0, 100 - scopeWape), 1)}%`,
            badgeTone: scopeWape <= 8 ? 'ok' : 'warn',
            formula: 'WAPE = ∑|实际销量 − 预测销量| ÷ ∑实际销量 × 100%',
            rows: [
              { label: '当前范围误差率', value: `${scopeWape}%`, tone: scopeWape <= 8 ? 'ok' : 'warn' },
              { label: '模型择优口径', value: '严格按时间截断留出回测，未到期未来周不计入' },
            ],
          }}
        >
          <span>近 4 周<TermTip term="WAPE" label="预测误差率" /></span><strong>{scopeWape}%</strong>
        </RichHoverCard>
        <RichHoverCard
          as="div"
          className="v3-scope-item"
          content={{
            title: '预测偏差 (Bias) 诊断',
            badge: summary.bias_state,
            badgeTone: Math.abs(summary.bias_4w) <= 2 ? 'ok' : 'warn',
            formula: 'Bias = ∑(预测销量 − 实际销量) ÷ ∑实际销量 × 100%',
            bullets: [
              '正值（> +2%）说明长期高估，容易导致产多积压与临期风险；',
              '负值（< -2%）说明长期低估，容易导致旺季断货欠单；',
              '±2% 以内为健康无偏状态。',
            ],
          }}
        >
          <span>报高/报低偏差</span><strong className={summary.bias_4w > 2 ? 'is-warn' : summary.bias_4w < -2 ? 'is-risk' : 'is-ok'}>{summary.bias_4w > 0 ? '+' : ''}{summary.bias_4w}% · {summary.bias_state}</strong>
        </RichHoverCard>
        <RichHoverCard
          as="div"
          className="v3-scope-item"
          content={{
            title: '人工干预增值 (FVA)',
            badge: summary.fva != null && summary.fva >= 0 ? '正增益' : '待核验',
            badgeTone: summary.fva != null && summary.fva >= 0 ? 'ok' : 'neutral',
            formula: 'FVA = 纯算法基线 WAPE − 人工协同调整后 WAPE（正值代表人工调得更准）',
            bullets: [
              '用于量化销售/计划团队人工干预是否真正提升了预测准度，避免“越调越偏”。',
            ],
          }}
        >
          <span>人工调优增益 (<TermTip term="FVA" label="增益" />)</span><strong>{summary.fva != null ? `${summary.fva >= 0 ? '+' : ''}${summary.fva} pp` : '待核验'}</strong>
        </RichHoverCard>
        <button type="button" className="v3-scope-item is-action" onClick={() => void openEvents()}>
          <span>待确认商业活动</span><strong>{scopePending} 条 <i>→</i></strong>
        </button>
      </section>
    </>
  );
}
