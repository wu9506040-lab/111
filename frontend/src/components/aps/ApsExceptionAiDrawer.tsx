import { fmtNum } from '../../api/client';
import type { ApsJob } from '../ApsInterventionModals';
import { SlideDrawer } from '../SlideDrawer';
import { getJobTone, toneLabel, tonePill } from './apsHelpers';
import type { AiRecommendation } from './apsTypes';

export interface ApsExceptionAiDrawerProps {
  poolOpen: boolean;
  onClosePool: () => void;
  blockingRiskPool: ApsJob[];
  watchPool: ApsJob[];
  abnormalPool: ApsJob[];
  freezeDays: number;
  simChangedIds: Set<string>;
  uom: string;
  onSelectJob: (job: ApsJob) => void;
  onGoToMaterialSop: () => void;

  aiRecsOpen: boolean;
  onCloseAiRecs: () => void;
  aiRecommendations: AiRecommendation[];
  applyingRecId: string;
  runningRecId: string;
  sandboxActive: boolean;
  onApplyRecommendation: (rec: AiRecommendation) => void;
  onTriggerSim: (scenarioPrompt: string, recId: string) => void;
}

export function ApsExceptionAiDrawer({
  poolOpen,
  onClosePool,
  blockingRiskPool,
  watchPool,
  abnormalPool,
  freezeDays,
  simChangedIds,
  uom,
  onSelectJob,
  onGoToMaterialSop,
  aiRecsOpen,
  onCloseAiRecs,
  aiRecommendations,
  applyingRecId,
  runningRecId,
  sandboxActive,
  onApplyRecommendation,
  onTriggerSim,
}: ApsExceptionAiDrawerProps) {
  return (
    <>
      <SlideDrawer
        open={poolOpen}
        title={`异常工单池（阻塞 ${blockingRiskPool.length} 笔${watchPool.length > 0 ? ` · 关注 ${watchPool.length} 笔` : ''}）`}
        subtitle="阻塞风险与顶部「交付风险」严格同源（缺料拦截 / 排不下 / 预计延期）；关注项为已准时排产但需盯防的部分齐套或 QMS 单"
        width={740}
        onClose={onClosePool}
      >
        <div className="card v3-aps-pool v3-drawer-card">
          <div className="v3-panel-head">
            <div>
              <h3>阻塞风险 {blockingRiskPool.length} 笔{watchPool.length > 0 ? ` · 盯防关注 ${watchPool.length} 笔` : ''}</h3>
              <small>缺料拦截（KB-010）、产能溢出及交期延期风险严格与顶部「交付风险」一一对应</small>
            </div>
          </div>
          <div className="tbl-wrap">
            <table className="tbl v3-compact-tbl">
              <colgroup>
                <col style={{ width: '35%' }} />
                <col style={{ width: '11%' }} />
                <col style={{ width: '10%' }} />
                <col style={{ width: '24%' }} />
                <col style={{ width: '20%' }} />
              </colgroup>
              <thead>
                <tr>
                  <th>工单号 / 商品 / 产线</th>
                  <th className="num">计划量</th>
                  <th>交期</th>
                  <th>状态</th>
                  <th>操作</th>
                </tr>
              </thead>
              <tbody>
                {abnormalPool.map((j) => {
                  const tone = getJobTone(j, freezeDays, simChangedIds.has(j.mo_id));
                  return (
                    <tr key={j.mo_id}>
                      <td className="v3-pool-main-cell">
                        <strong>{j.sku_name}</strong>
                        <div
                          className="v3-cell-sub v3-pool-sub tnum"
                          title={`${j.mo_id} · ${j.line_name} · ${j.shortage_detail || j.reason || '需人工评估'}`}
                        >
                          {j.mo_id} · {j.line_name} · {j.shortage_detail || j.reason || '需人工评估'}
                        </div>
                      </td>
                      <td className="num tnum">{fmtNum(j.plan_qty, 0)} {uom}</td>
                      <td className="tnum">{j.due_date.slice(5)}</td>
                      <td><span className={tonePill(tone)}>{toneLabel(tone)}</span></td>
                      <td>
                        <div className="v3-inline-acts">
                          <button
                            className="btn btn-xs"
                            data-drawer-keep-open="1"
                            onClick={() => {
                              onClosePool();
                              onSelectJob(j);
                            }}
                          >
                            详情
                          </button>
                          {(j.kitting_status === '缺料' || j.status === '缺料待排') && (
                            <button
                              className="btn btn-xs"
                              onClick={() => {
                                onClosePool();
                                onGoToMaterialSop();
                              }}
                            >
                              去齐套
                            </button>
                          )}
                        </div>
                      </td>
                    </tr>
                  );
                })}
                {!abnormalPool.length && (
                  <tr>
                    <td colSpan={5} className="v3-empty-inline">当前 14 天排程无异常阻塞工单</td>
                  </tr>
                )}
              </tbody>
            </table>
          </div>
        </div>
      </SlideDrawer>

      <SlideDrawer
        open={aiRecsOpen}
        title={`AI 智能排程调度推荐（${aiRecommendations.length} 条）`}
        subtitle="一键拉起平行推演对比准时交付率、清洗换型省时与预计销售金额变化；建议应用自动拍快照可回滚"
        width={560}
        onClose={onCloseAiRecs}
      >
        <div className="card v3-aps-ai v3-drawer-card">
          <div className="v3-panel-head">
            <div>
              <h3>AI 智能排程调度推荐</h3>
              <small>一键拉起平行推演对比准时交付率、清洗换型省时与预计销售金额变化</small>
            </div>
          </div>
          <div className="v3-rec-list">
            {aiRecommendations.map((rec) => (
              <div key={rec.id} className="v3-rec-card" data-rec-id={rec.id} data-rec-line={rec.line_code || ''}>
                <div className="v3-rec-top">
                  <span className={`pill ${rec.level === 'risk' ? 'pill-risk' : rec.level === 'warn' ? 'pill-warn' : 'pill-info'}`}>
                    {rec.tag}
                  </span>
                  <div className="v3-inline-acts">
                    <button
                      type="button"
                      className="btn btn-primary btn-xs"
                      disabled={applyingRecId === rec.id || (rec.ops?.length ?? 0) === 0}
                      onClick={() => { onApplyRecommendation(rec); }}
                      data-rec-apply={rec.id}
                      title={(rec.ops?.length ?? 0) === 0 ? '该建议需前往库存健康人工处置' : sandboxActive ? '在当前沙箱中试算应用，确认 KPI 后一键转正' : '直接应用到当前排程（自动拍快照可回滚）'}
                    >
                      {applyingRecId === rec.id ? '应用中…' : sandboxActive ? '沙箱试算应用' : '一键应用到草稿'}
                    </button>
                    <button
                      type="button"
                      className="btn btn-soft btn-xs"
                      disabled={runningRecId === rec.id}
                      onClick={() => { onTriggerSim(rec.scenario_prompt, rec.id); }}
                    >
                      {runningRecId === rec.id ? '推演中…' : '拉起推演'}
                    </button>
                  </div>
                </div>
                <strong className="v3-rec-title">{rec.title}</strong>
                <p className="v3-rec-impact">{rec.impact}</p>
                {(rec.before_after?.length ?? 0) > 0 && (
                  <div className="v3-rec-compare" data-rec-compare={rec.id}>
                    {rec.before_after?.map((b, i) => (
                      <div key={i} className="v3-rec-compare-row">
                        <span>{b.label}</span>
                        <em className="tnum">{b.before}</em>
                        <i>→</i>
                        <strong className="tnum">{b.after}</strong>
                      </div>
                    ))}
                  </div>
                )}
                {(rec.target_mo_ids?.length ?? 0) > 0 && (
                  <div className="v3-rec-mos">覆盖工单：{rec.target_mo_ids?.join('、')}</div>
                )}
              </div>
            ))}
          </div>
        </div>
      </SlideDrawer>
    </>
  );
}
