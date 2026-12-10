import { useEffect, useState } from 'react';
import { apiGet, apiPost, apiPut } from '../api/client';
import { InfoTip } from './InfoTip';
import { useAppContext } from '../store/AppContext';

interface AutonomyPolicy {
  autonomy_mode: 'strict' | 'exception_auto' | 'high_auto';
  mode_label: string;
  max_demand_total_delta_pct: number;
  max_aps_ot_cost_increase: number;
}

interface ScheduleView {
  is_enabled: boolean;
  cadence: 'weekly' | 'daily' | 'interval_hours';
  run_weekday: number;
  run_time: string;
  interval_hours: number;
  last_run_at: string;
  next_run_at: string;
  recent_runs: {
    run_id: string;
    trigger_source: string;
    status: string;
    auto_executed_count: number;
    exceptions_count: number;
    elapsed_ms: number;
    created_at: string;
    steps_summary: { stage: string; status: string; badge: string; summary: string }[];
  }[];
}

interface ClarificationItem {
  clarification_id: string;
  domain: string;
  owner_role: string;
  severity: string;
  question: string;
  context_detail: string;
  options: string[];
  recommended_option: string;
  status: string;
}

const WEEKDAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];

export default function AutoPlanAndClarificationBar() {
  const { factory, refreshTick, refreshAll, pushToast, currentUser } = useAppContext();
  const [policy, setPolicy] = useState<AutonomyPolicy | null>(null);
  const [sched, setSched] = useState<ScheduleView | null>(null);
  const [clarifications, setClarifications] = useState<ClarificationItem[]>([]);
  const [roleFilter, setRoleFilter] = useState<string>('all');
  const [roles, setRoles] = useState<string[]>(['数据管理员', '需求计划员', '排程主管', '管理层']);
  const [showSchedEditor, setShowSchedEditor] = useState(false);

  const [runningAuto, setRunningAuto] = useState(false);
  const [latestRun, setLatestRun] = useState<ScheduleView['recent_runs'][0] | null>(null);
  const [customAnswers, setCustomAnswers] = useState<Record<string, string>>({});
  const [answeringId, setAnsweringId] = useState<string | null>(null);
  const [showAllClar, setShowAllClar] = useState(false);
  const [openCustomId, setOpenCustomId] = useState<string | null>(null);

  useEffect(() => {
    setRoleFilter(currentUser.role === '管理层' ? 'all' : currentUser.role);
  }, [currentUser.role]);

  useEffect(() => {
    let alive = true;
    Promise.all([
      apiGet<AutonomyPolicy>('/autonomy/policy'),
      apiGet<ScheduleView>('/auto-plan/schedule'),
      apiGet<{ items: ClarificationItem[]; roles: string[] }>('/clarifications', {
        owner_role: roleFilter,
        status: '待回答',
      }),
    ])
      .then(([pol, sc, cl]) => {
        if (!alive) return;
        setPolicy(pol);
        setSched(sc);
        setClarifications(cl.items || []);
        if (cl.roles?.length) setRoles(cl.roles);
        if (!latestRun && sc.recent_runs?.length) setLatestRun(sc.recent_runs[0]);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [roleFilter, refreshTick]);

  const handleSetMode = async (mode: 'strict' | 'exception_auto' | 'high_auto') => {
    try {
      const res = await apiPut<AutonomyPolicy>('/autonomy/policy', { autonomy_mode: mode });
      setPolicy(res);
      pushToast('ok', `已切换为「${res.mode_label}」`);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const handleSaveSchedule = async (patch: Partial<ScheduleView>) => {
    try {
      const res = await apiPut<ScheduleView>('/auto-plan/schedule', { ...patch, factory });
      setSched(res);
      pushToast(
        'ok',
        res.is_enabled ? `全链路定时调度已开启（下次自动运行：${res.next_run_at}）` : '全链路定时调度已关闭'
      );
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    }
  };

  const handleRunAutoPlan = async () => {
    setRunningAuto(true);
    try {
      const res = await apiPost<ScheduleView['recent_runs'][0]>('/auto-plan/run', {
        factory,
        trigger_source: '驾驶舱一键全链路',
        actor: currentUser.display_name,
      });
      setLatestRun(res);
      pushToast(
        res.exceptions_count === 0 ? 'ok' : 'info',
        `5 步全链路智能计划完成（${res.run_id}）：${res.status}`
      );
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setRunningAuto(false);
    }
  };

  const handleAnswerClarification = async (cid: string, value: string, ignore = false) => {
    setAnsweringId(cid);
    try {
      const res = await apiPost<{ routed?: { summary?: string } | null; executed_action_summary?: string }>(
        `/clarifications/${cid}/answer`,
        {
          answer_value: value,
          ignore,
          actor: currentUser.display_name,
        }
      );
      const msg = ignore
        ? `已忽略 ${cid}`
        : res.executed_action_summary
          ? `${res.executed_action_summary}（已同步沉淀规则）`
          : res.routed?.summary || `已记住您的选择（${cid}），以后不再重复打扰`;
      pushToast('ok', msg);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setAnsweringId(null);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: 14, marginBottom: 16 }}>
      {/* 1. 一键全链路自动运行 + 定时调度 + 自治模式 */}
      <div className="card" style={{ borderColor: '#bfdbfe', background: 'linear-gradient(180deg,#f8fbff 0%,#ffffff 100%)' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 10 }}>
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <strong style={{ fontSize: 14.5, color: 'var(--ink)', display: 'inline-flex', alignItems: 'center' }}>
                全链路计划运行
                <InfoTip
                  title="全链路自动运转说明"
                  text="按顺序自动完成「清洗 → 因子 → 预测 → 产销补产 → 14 天排产」。安全阈值内自动生效零打扰，仅将超红线异常和需确认项收口至下方待办列表。"
                />
              </strong>
              {policy && (
                <span className={`pill ${policy.autonomy_mode === 'strict' ? 'pill-warn' : 'pill-ok'}`}>
                  {policy.autonomy_mode === 'strict'
                    ? '严格审核模式'
                    : policy.autonomy_mode === 'high_auto'
                    ? '高度自治模式'
                    : '例外自治模式'}
                </span>
              )}
              {sched && (
                <span className={`pill ${sched.is_enabled ? 'pill-brand' : 'pill-neutral'}`}>
                  {sched.is_enabled
                    ? `定时已开启 · 下次 ${sched.next_run_at.slice(5, 16)}`
                    : '定时未开启'}
                </span>
              )}
            </div>
          </div>

          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
            {policy && (
              <select
                className="ctx-select"
                value={policy.autonomy_mode}
                onChange={(e) => void handleSetMode(e.target.value as 'strict' | 'exception_auto' | 'high_auto')}
              >
                <option value="exception_auto">例外自治（推荐）</option>
                <option value="high_auto">高度自治</option>
                <option value="strict">严格人工审核</option>
              </select>
            )}
            <button className="btn btn-sm" onClick={() => setShowSchedEditor((v) => !v)}>
              {showSchedEditor ? '收起定时设置' : '定时自动运行设置'}
            </button>
            <button className="btn btn-primary" disabled={runningAuto} onClick={() => void handleRunAutoPlan()}>
              {runningAuto ? '运行中…' : '立即运行计划'}
            </button>
          </div>
        </div>

        {/* 定时自动运行设置区 */}
        {showSchedEditor && sched && (
          <div style={{ marginTop: 10, padding: 10, background: '#fff', border: '1px solid var(--line)', borderRadius: 9, display: 'flex', gap: 8, flexWrap: 'wrap', alignItems: 'center' }}>
            <button
              className={`btn btn-sm ${sched.is_enabled ? 'btn-primary' : ''}`}
              onClick={() => void handleSaveSchedule({ is_enabled: !sched.is_enabled })}
            >
              {sched.is_enabled ? '✓ 定时调度已开启' : '开启定时调度'}
            </button>
            <select
              className="ctx-select"
              value={sched.cadence}
              onChange={(e) => void handleSaveSchedule({ cadence: e.target.value as ScheduleView['cadence'] })}
            >
              <option value="weekly">按周定时</option>
              <option value="daily">每日定时</option>
              <option value="interval_hours">按小时周期</option>
            </select>
            {sched.cadence === 'weekly' && (
              <select
                className="ctx-select"
                value={sched.run_weekday}
                onChange={(e) => void handleSaveSchedule({ run_weekday: Number(e.target.value) })}
              >
                {WEEKDAYS.map((w, idx) => (
                  <option key={w} value={idx}>{w}</option>
                ))}
              </select>
            )}
            {sched.cadence !== 'interval_hours' ? (
              <input
                type="time"
                className="text-input"
                style={{ width: 110 }}
                value={sched.run_time}
                onChange={(e) => void handleSaveSchedule({ run_time: e.target.value })}
              />
            ) : (
              <input
                type="number"
                className="text-input tnum"
                style={{ width: 90 }}
                value={sched.interval_hours}
                onChange={(e) => void handleSaveSchedule({ interval_hours: Number(e.target.value) || 24 })}
              />
            )}
            <span style={{ fontSize: 11.5, color: 'var(--muted)' }}>
              下次自动触发：{sched.next_run_at || '—'}
              {sched.last_run_at ? ` · 上次：${sched.last_run_at.slice(5, 16)}` : ''}
            </span>
          </div>
        )}

        {/* 最近一次全链路运行 5 步单行回执 */}
        {latestRun && (
          <div style={{ marginTop: 10, paddingTop: 10, borderTop: '1px solid var(--line-soft)' }}>
            <div
              style={{ fontSize: 11.5, color: 'var(--muted)', marginBottom: 6 }}
              title={`运行批次：${latestRun.run_id} · 耗时 ${latestRun.elapsed_ms}ms`}
            >
              最近全链路计划回执（{latestRun.trigger_source} · <strong>{latestRun.status}</strong>）：
            </div>
            <div style={{ display: 'grid', gridTemplateColumns: `repeat(${Math.min(5, Math.max(1, latestRun.steps_summary.length))}, minmax(0, 1fr))`, gap: 8 }}>
              {latestRun.steps_summary.map((s) => (
                <div key={s.stage} style={{ padding: '7px 9px', borderRadius: 8, background: '#fff', border: '1px solid var(--line-soft)', fontSize: 11.5 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 4, marginBottom: 3 }}>
                    <strong style={{ whiteSpace: 'nowrap', overflow: 'hidden', textOverflow: 'ellipsis' }}>{s.stage}</strong>
                    <span className={`pill ${s.status === 'auto_done' ? 'pill-ok' : 'pill-warn'}`} style={{ flexShrink: 0 }}>{s.badge}</span>
                  </div>
                  <div style={{ color: 'var(--muted)', lineHeight: 1.4 }}>{s.summary}</div>
                </div>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* 2. 全局 AI 追问与例外收口中心（默认聚焦前 3 条高优待拍板，减少界面按钮压力） */}
      {clarifications.length > 0 && (
        <div className="card" style={{ borderColor: '#f59e0b', background: '#fffdf5' }}>
          <div className="card-head">
            <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
              待确认口径与例外（{clarifications.length} 项）
              <InfoTip text="点选处理方案即可自动执行并记住工厂习惯，同类情况以后不再重复打扰。" />
            </h3>
            <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap', alignItems: 'center' }}>
              <select
                className="ctx-select"
                style={{ fontSize: 11.5, padding: '4px 8px' }}
                value={roleFilter}
                onChange={(e) => setRoleFilter(e.target.value)}
                title="按责任岗位筛选"
              >
                <option value="all">全部岗位</option>
                {roles.map((r) => (
                  <option key={r} value={r}>{r}</option>
                ))}
              </select>
              {clarifications.length > 3 && (
                <button className="btn btn-sm" onClick={() => setShowAllClar((v) => !v)}>
                  {showAllClar ? '收起至前 3 项' : `展开全部 ${clarifications.length} 项`}
                </button>
              )}
            </div>
          </div>

          <div className="list-stack">
            {(showAllClar ? clarifications : clarifications.slice(0, 3)).map((cl) => {
              const primaryOpt = cl.recommended_option || cl.options[0] || '';
              const otherOpts = cl.options.filter((o) => o !== primaryOpt);
              const isCustomOpen = openCustomId === cl.clarification_id;
              return (
                <div key={cl.clarification_id} style={{ padding: 11, borderRadius: 9, background: '#fff', border: '1px solid #fde68a' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 4, gap: 6, flexWrap: 'wrap' }}>
                    <div style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                      <span className="pill pill-brand">{cl.owner_role}</span>
                      <span className="pill pill-neutral">{cl.domain}</span>
                      <strong style={{ fontSize: 13, color: 'var(--ink)' }}>{cl.question}</strong>
                    </div>
                    <span className={`pill ${cl.severity === '高' ? 'pill-risk' : 'pill-warn'}`} title={cl.clarification_id}>
                      {cl.severity === '高' ? '高优先' : '待确认'}
                    </span>
                  </div>
                  <div style={{ fontSize: 11.5, color: 'var(--muted)', marginBottom: 8 }}>{cl.context_detail}</div>
                  <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center' }}>
                    {primaryOpt && (
                      <button
                        className="btn btn-sm btn-primary"
                        disabled={answeringId === cl.clarification_id}
                        onClick={() => void handleAnswerClarification(cl.clarification_id, primaryOpt)}
                      >
                        {primaryOpt}
                      </button>
                    )}
                    {otherOpts.slice(0, 1).map((opt) => (
                      <button
                        key={opt}
                        className="btn btn-sm btn-soft"
                        disabled={answeringId === cl.clarification_id}
                        onClick={() => void handleAnswerClarification(cl.clarification_id, opt)}
                      >
                        {opt}
                      </button>
                    ))}
                    <button
                      className="btn btn-sm btn-ghost"
                      onClick={() => setOpenCustomId(isCustomOpen ? null : cl.clarification_id)}
                    >
                      {isCustomOpen ? '收起其他选项' : '其他 / 自定义'}
                    </button>
                    <button
                      className="btn btn-sm btn-ghost"
                      disabled={answeringId === cl.clarification_id}
                      onClick={() => void handleAnswerClarification(cl.clarification_id, '', true)}
                    >
                      暂忽略
                    </button>
                  </div>
                  {isCustomOpen && (
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginTop: 8, paddingTop: 8, borderTop: '1px dashed var(--line)' }}>
                      {otherOpts.slice(1).map((opt) => (
                        <button
                          key={opt}
                          className="btn btn-sm"
                          disabled={answeringId === cl.clarification_id}
                          onClick={() => void handleAnswerClarification(cl.clarification_id, opt)}
                        >
                          {opt}
                        </button>
                      ))}
                      <input
                        className="text-input"
                        style={{ width: 220, padding: '4px 8px', fontSize: 11.5 }}
                        placeholder="输入自定义处理口径…"
                        value={customAnswers[cl.clarification_id] || ''}
                        onChange={(e) => setCustomAnswers((p) => ({ ...p, [cl.clarification_id]: e.target.value }))}
                      />
                      <button
                        className="btn btn-sm btn-primary"
                        disabled={answeringId === cl.clarification_id || !customAnswers[cl.clarification_id]?.trim()}
                        onClick={() => void handleAnswerClarification(cl.clarification_id, customAnswers[cl.clarification_id])}
                      >
                        确认并记住
                      </button>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}
    </div>
  );
}
