import { useEffect, useState } from 'react';
import { apiGet, apiPatch, apiPost } from '../api/client';
import AutoPlanAndClarificationBar from '../components/AutoPlanAndClarificationBar';
import { InfoTip } from '../components/InfoTip';
import { RootCauseAuditCard } from '../components/Phase9Panels';
import { useAppContext } from '../store/AppContext';
import { cleanAdvicePrefix, humanizeRuleText } from '../utils/terminology';

type LogTab = 'cleaning' | 'factors' | 'audit' | 'agent' | 'trace';

interface OpsOverview {
  active_batch_id: string;
  pending_review_count: number;
  todos: {
    todo_id: string;
    todo_type: string;
    priority: string;
    title: string;
    linked_obj: string;
    ai_advice: string;
    status: string;
    handler: string;
    handled_at: string;
    conclusion: string;
    feedback_rule: string;
  }[];
  batches: {
    batch_id: string;
    trigger_by: string;
    status: string;
    started_at: string;
    finished_at: string;
    summary: string;
  }[];
  pipeline_steps: {
    step_no: number;
    step_name: string;
    status: string;
    duration_ms: number;
    input_rows: number;
    output_rows: number;
    anomaly_msg: string;
    notes: string;
  }[];
  cleaning_logs: {
    id: number;
    batch_id: string;
    step_name: string;
    target_obj: string;
    rule_name: string;
    row_count: number;
    before_val: string;
    after_val: string;
    adj_val: string;
    status: string;
    logged_at: string;
    notes: string;
  }[];
  factor_logs: {
    id: number;
    batch_id: string;
    factor_name: string;
    correlation: number | null;
    vif: number | null;
    verdict: string;
    logged_at: string;
  }[];
  knowledge_rules: {
    rule_id: string;
    category: string;
    description: string;
    condition: string;
    action: string;
    source: string;
    created_at: string;
    status: string;
    hit_count: number;
    notes: string;
  }[];
  audit_logs: {
    id: number;
    logged_at: string;
    actor: string;
    action_type: string;
    target_obj: string;
    before_val: string;
    after_val: string;
    approval_status: string;
    notes: string;
  }[];
}

interface AgentRunItem {
  plan_id: string;
  question: string;
  mode: string;
  status: string;
  elapsed_ms: number;
  created_at: string;
  actor_role?: string;
  tokens_in?: number;
  tokens_out?: number;
  fallback_reason?: string;
  verifier_notes?: string;
  actions: {
    action_id: string;
    step_index: number;
    tool_name: string;
    args_json: string;
    status: string;
    elapsed_ms: number;
  }[];
}

interface RoiDashboard {
  fva: {
    layers: { layer: string; wape: number | null; fva_gain: number; verdict: string }[];
    total_fva_vs_naive: number;
    positive_event_skus: number;
    negative_event_skus: number;
  };
  orchestration_metrics: {
    aps_drafts_total: number;
    aps_approved: number;
    aps_revised: number;
    demand_drafts_total: number;
    demand_approved: number;
    demand_revised: number;
    total_kb_rules: number;
    user_distilled_kb_rules: number;
    total_kb_hits: number;
  };
  kb_ledger: {
    rule_id: string;
    domain: string;
    description: string;
    source: string;
    status: string;
    hit_count: number;
    is_user_distilled: boolean;
    health_status: string;
  }[];
}

export default function OpsPage({ embedded = false }: { embedded?: boolean }) {
  const { factory, refreshTick, refreshAll, pushToast, canAct, roleDenyReason } = useAppContext();
  const canApproveOps = canAct(['管理层', '计划主管']);
  const opsDenyTip = roleDenyReason(['管理层', '计划主管']);
  const [data, setData] = useState<OpsOverview | null>(null);
  const [roi, setRoi] = useState<RoiDashboard | null>(null);
  const [clearingInbox, setClearingInbox] = useState(false);
  const [expText, setExpText] = useState('');
  const [routingExp, setRoutingExp] = useState(false);
  const [runs, setRuns] = useState<AgentRunItem[]>([]);
  const [traces, setTraces] = useState<
    {
      trace_id: string;
      root_name: string;
      started_at: string;
      span_count: number;
      total_ms: number;
      bottleneck: string;
      spans: { span_id: string; parent_span_id: string; span_kind: string; name: string; status: string; elapsed_ms: number }[];
    }[]
  >([]);
  const [kbConflicts, setKbConflicts] = useState<
    { conflict_type: string; rule_a: { rule_id: string; description: string }; rule_b: { rule_id: string; description: string }; advice: string }[]
  >([]);
  const [snapshots, setSnapshots] = useState<
    { snapshot_id: string; domain: string; action_label: string; target_ref: string; status: string; actor: string; created_at: string }[]
  >([]);
  const [onlyPending, setOnlyPending] = useState(true);
  const [showAllTodos, setShowAllTodos] = useState(false);
  const [opsTab, setOpsTab] = useState<'command' | 'governance'>('command');
  const [logTab, setLogTab] = useState<LogTab>('cleaning');
  const [busyId, setBusyId] = useState<string | null>(null);
  const [banner, setBanner] = useState<{ type: 'ok' | 'err' | 'info'; text: string } | null>(null);

  useEffect(() => {
    Promise.all([
      apiGet<OpsOverview>('/ops/overview'),
      apiGet<AgentRunItem[]>('/agent/runs', { limit: 25 }),
      apiGet<RoiDashboard>('/ops/roi-dashboard'),
      apiGet<{ items: { snapshot_id: string; domain: string; action_label: string; target_ref: string; status: string; actor: string; created_at: string }[] }>('/ops/snapshots'),
      apiGet<{ items: typeof traces }>('/traces', { limit: 15 }).catch(() => ({ items: [] })),
      apiGet<{ conflicts: typeof kbConflicts }>('/kb/conflicts').catch(() => ({ conflicts: [] })),
    ])
      .then(([ops, r, roiData, snaps, tr, kc]) => {
        setData(ops);
        setRuns(r);
        setRoi(roiData);
        setSnapshots(snaps.items || []);
        setTraces(tr.items || []);
        setKbConflicts(kc.conflicts || []);
      })
      .catch((e: Error) => setBanner({ type: 'err', text: e.message }));
  }, [factory, refreshTick]);

  const handleClearInbox = async () => {
    setClearingInbox(true);
    try {
      const res = await apiPost<{ cleared_reviews: number; cleared_clarifications: number }>('/ops/inbox/clear', {});
      const total = (res.cleared_reviews || 0) + (res.cleared_clarifications || 0);
      pushToast('ok', total > 0 ? `已归档 ${total} 项历史待办，收件箱已清空` : '当前收件箱已经很干净');
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setClearingInbox(false);
    }
  };

  const handleRollbackSnapshot = async (snapshotId: string) => {
    setBusyId(snapshotId);
    try {
      const res = await apiPost<{ restored_summary: string }>(`/ops/snapshots/${encodeURIComponent(snapshotId)}/rollback`, {
        actor: '计划主管',
      });
      pushToast('ok', `已一键回滚 ${snapshotId}：${res.restored_summary}`);
      setBanner({ type: 'ok', text: `快照 ${snapshotId} 回滚成功：${res.restored_summary}` });
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setBusyId(null);
    }
  };

  const handleRouteExperience = async () => {
    if (!expText.trim()) return;
    setRoutingExp(true);
    try {
      const res = await apiPost<{ summary: string; routed_domain: string; created_rule: { rule_id: string } }>(
        '/ops/experience/route',
        { experience_text: expText.trim() }
      );
      setExpText('');
      pushToast('ok', res.summary);
      setBanner({ type: 'ok', text: res.summary });
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setRoutingExp(false);
    }
  };

  const handleReviewAct = async (todoId: string, action: 'adopt' | 'reject' | 'fix') => {
    setBusyId(todoId);
    setBanner(null);
    try {
      const res = await apiPost<{
        todo_id: string;
        status: string;
        updated_events: string[];
        created_rule_id: string;
      }>(`/ops/reviews/${encodeURIComponent(todoId)}/act`, {
        action,
        write_kb_rule: action !== 'reject',
        actor: '计划主管',
      });
      const evMsg = res.updated_events.length ? `，联动更新事件 ${res.updated_events.join(', ')}` : '';
      const kbMsg = res.created_rule_id ? `，已回流生成规则 ${res.created_rule_id}` : '';
      setBanner({ type: 'ok', text: `审核待办 ${res.todo_id} 已${res.status}${evMsg}${kbMsg}` });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setBusyId(null);
    }
  };

  const handleToggleRule = async (ruleId: string, currentStatus: string) => {
    const nextStatus = currentStatus === '生效' ? '停用' : '生效';
    setBusyId(ruleId);
    setBanner(null);
    try {
      await apiPatch(`/ops/knowledge-rules/${encodeURIComponent(ruleId)}`, { status: nextStatus, actor: '计划主管' });
      setBanner({ type: 'ok', text: `规则 ${ruleId} 已切换为「${nextStatus}」` });
      refreshAll();
    } catch (e) {
      setBanner({ type: 'err', text: (e as Error).message });
    } finally {
      setBusyId(null);
    }
  };

  if (!data) {
    return <div className="card">正在加载计划调度与审核运维中心...</div>;
  }

  const visibleTodos = onlyPending ? data.todos.filter((t) => t.status === '待审核') : data.todos;

  return (
    <div>
      {!embedded && (
        <div className="page-head">
          <div>
            <h1 style={{ display: 'flex', alignItems: 'center' }}>
              计划指挥与拍板台
              <InfoTip
                title="计划指挥中心"
                text="全链路一键或定时运行计划，集中处理 AI 提请拍板的少数例外、审核异常事件，并支持规则沉淀与安全回滚。"
              />
            </h1>
          </div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
            {data.pending_review_count > 0 && (
              <button
                className="btn btn-sm"
                disabled={!canApproveOps || clearingInbox}
                title={opsDenyTip || '一键归档所有示例待办与待澄清，进入清爽空白收件箱（不删业务数据）'}
                onClick={() => void handleClearInbox()}
              >
                {clearingInbox ? '归档中…' : '清空当前待办'}
              </button>
            )}
            <span className={`pill ${data.pending_review_count > 0 ? 'pill-risk' : 'pill-ok'}`} style={{ padding: '6px 12px', fontSize: 12 }}>
              {data.pending_review_count > 0 ? `待处理：${data.pending_review_count} 条` : '已全部处理'}
            </span>
          </div>
        </div>
      )}
      {embedded && (
        <div className="gov-embedded-bar">
          <span>计划指挥与系统日志：待拍板例外、知识库规则、安全回滚快照</span>
          <span className={`pill ${data.pending_review_count > 0 ? 'pill-risk' : 'pill-ok'}`}>
            {data.pending_review_count > 0 ? `待处理 ${data.pending_review_count} 条` : '已全部处理'}
          </span>
        </div>
      )}

      <div className="tabs" style={{ marginBottom: 14 }}>
        <button className={`tab-btn ${opsTab === 'command' ? 'active' : ''}`} onClick={() => setOpsTab('command')}>
          计划指挥与待我拍板
          {data.pending_review_count > 0 && (
            <span className="pill pill-risk" style={{ marginLeft: 6 }}>
              {data.pending_review_count} 待审核
            </span>
          )}
        </button>
        <button className={`tab-btn ${opsTab === 'governance' ? 'active' : ''}`} onClick={() => setOpsTab('governance')}>
          知识库、安全回滚与系统日志
          {snapshots.filter((s) => s.status === '可回滚').length > 0 && (
            <span className="pill pill-brand" style={{ marginLeft: 6 }}>
              {snapshots.filter((s) => s.status === '可回滚').length} 快照
            </span>
          )}
        </button>
      </div>

      {banner && <div className={`banner banner-${banner.type}`}>{banner.text}</div>}

      {opsTab === 'command' && (
      <>
      {/* 全链路一键/定时计划 + 分级自治 + 全局角色化 AI 追问收口中心 */}
      <AutoPlanAndClarificationBar />

      {/* 8:4 主次双栏指挥台：左主栏聚焦“今天要拍板/执行的动作”，右副栏聚焦“失真体检与经验沉淀” */}
      <div className="grid-12" style={{ alignItems: 'start' }}>
        <div className="col-8" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {/* 统一审核中心 */}
          <div className="card">
            <div className="card-head">
              <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
                业务异常与销售事件审核
                <InfoTip text="采纳后将联动生效对应业务事件，并自动沉淀为工厂规则，同类情况后续无需重复审核。" />
              </h3>
              <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                <label style={{ display: 'flex', alignItems: 'center', gap: 6, fontSize: 12, cursor: 'pointer' }}>
                  <input type="checkbox" checked={onlyPending} onChange={(e) => setOnlyPending(e.target.checked)} />
                  仅看「待审核」
                </label>
                {visibleTodos.length > 3 && (
                  <button className="btn btn-sm" onClick={() => setShowAllTodos((v) => !v)}>
                    {showAllTodos ? '收起至前 3 条' : `展开全部 ${visibleTodos.length} 条`}
                  </button>
                )}
              </div>
            </div>
            <div className="list-stack">
                {visibleTodos.length === 0 ? (
                  <div className="empty-state">当前无待审核异常事项</div>
                ) : (
                  (showAllTodos ? visibleTodos : visibleTodos.slice(0, 3)).map((t) => (
                    <div
                      key={t.todo_id}
                      className="list-item"
                      title={`编号：${t.todo_id} · 关联对象：${t.linked_obj}`}
                      style={{ flexDirection: 'column', alignItems: 'stretch', gap: 8 }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: 7, flexWrap: 'wrap' }}>
                        <span className={`pill ${t.priority === '高' ? 'pill-risk' : 'pill-warn'}`}>{t.priority}优先</span>
                        <span className="pill pill-neutral">{t.todo_type}</span>
                        <strong style={{ color: 'var(--ink)', fontSize: 13 }}>{t.title}</strong>
                        <span
                          className={`pill ${
                            t.status === '待审核' ? 'pill-warn' : t.status === '已驳回' ? 'pill-risk' : 'pill-ok'
                          }`}
                          style={{ marginLeft: 'auto' }}
                        >
                          {t.status}
                        </span>
                      </div>
                      <div style={{ fontSize: 12, color: 'var(--ink-2)' }}>
                        建议：{humanizeRuleText(cleanAdvicePrefix(t.ai_advice))}
                      </div>
                      {t.status === '待审核' ? (
                        <div style={{ display: 'flex', gap: 6 }}>
                          <button
                            className="btn btn-primary btn-sm"
                            disabled={!canApproveOps || busyId === t.todo_id}
                            title={opsDenyTip}
                            onClick={() => void handleReviewAct(t.todo_id, 'adopt')}
                          >
                            采纳并记住规则
                          </button>
                          <button
                            className="btn btn-soft btn-sm"
                            disabled={!canApproveOps || busyId === t.todo_id}
                            title={opsDenyTip}
                            onClick={() => void handleReviewAct(t.todo_id, 'fix')}
                          >
                            标记已修正
                          </button>
                          <button
                            className="btn btn-ghost btn-sm"
                            disabled={!canApproveOps || busyId === t.todo_id}
                            title={opsDenyTip}
                            onClick={() => void handleReviewAct(t.todo_id, 'reject')}
                          >
                            驳回
                          </button>
                        </div>
                      ) : (
                        <div style={{ fontSize: 11.5, color: 'var(--muted)' }}>
                          处理人：{t.handler || '—'} · 结论：{t.conclusion || '—'}
                        </div>
                      )}
                    </div>
                  ))
                )}
            </div>
          </div>
        </div>

        <div className="col-4" style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {/* 计划失真体检 */}
          <RootCauseAuditCard />

          {/* 快速记录工厂习惯 */}
          <div className="card" style={{ borderColor: '#fde68a', background: '#fffdf5' }}>
            <div style={{ fontWeight: 700, fontSize: 13, color: '#92400e', marginBottom: 6, display: 'inline-flex', alignItems: 'center' }}>
              添加工厂经验规则
              <InfoTip text="用大白话写下厂里的排产或预测习惯，系统自动归类保存，下次跑计划时自动遵循。" />
            </div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              <input
                type="text"
                className="text-input"
                style={{ width: '100%', background: '#fff' }}
                placeholder="例：礼盒线周末不加班，优先跨线分流"
                value={expText}
                onChange={(e) => setExpText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' && !routingExp && canApproveOps) void handleRouteExperience();
                }}
              />
              <button
                className="btn btn-primary btn-sm"
                style={{ justifyContent: 'center' }}
                disabled={!canApproveOps || routingExp}
                title={opsDenyTip}
                onClick={() => void handleRouteExperience()}
              >
                {routingExp ? '保存中…' : '保存为工厂规则'}
              </button>
            </div>
          </div>
        </div>
      </div>
      </>
      )}

      {opsTab === 'governance' && (
      <>
      {/* 操作安全快照与一键回滚中心（运维/纠错最高频，置顶） */}
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head">
          <div>
            <h3 className="card-title">操作安全快照与一键回滚中心（{snapshots.length} 条）</h3>
            <div className="card-sub">
              数据清洗、预测版本发布、APS 排程批准、MES 节拍校准前均自动生成快照，支持随时一键回滚恢复
            </div>
          </div>
        </div>
        <div className="tbl-wrap">
          <table className="tbl">
            <thead>
              <tr>
                <th>快照编号</th>
                <th>业务域</th>
                <th>操作说明</th>
                <th>操作人</th>
                <th>状态</th>
                <th>生成时间</th>
                <th>操作</th>
              </tr>
            </thead>
            <tbody>
              {snapshots.length === 0 ? (
                <tr>
                  <td colSpan={7} style={{ textAlign: 'center', color: 'var(--muted)', padding: 16 }}>
                    暂无回滚快照；当执行数据清洗、发布预测、批准排程或校准节拍时将自动创建安全快照
                  </td>
                </tr>
              ) : (
                snapshots.map((s) => (
                  <tr key={s.snapshot_id}>
                    <td className="tnum" style={{ fontWeight: 700 }}>{s.snapshot_id}</td>
                    <td><span className="pill pill-brand">{s.domain}</span></td>
                    <td>{s.action_label}</td>
                    <td>{s.actor}</td>
                    <td>
                      <span className={`pill ${s.status === '可回滚' ? 'pill-ok' : 'pill-neutral'}`}>{s.status}</span>
                    </td>
                    <td className="tnum">{s.created_at.slice(0, 19)}</td>
                    <td>
                      <button
                        className="btn btn-sm btn-soft"
                        disabled={!canApproveOps || s.status !== '可回滚' || busyId === s.snapshot_id}
                        title={opsDenyTip}
                        onClick={() => void handleRollbackSnapshot(s.snapshot_id)}
                      >
                        {busyId === s.snapshot_id ? '回滚中…' : s.status === '可回滚' ? '一键回滚' : '已回滚'}
                      </button>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </div>

      {/* AI 价值与知识库 ROI 复盘 */}
      {roi && (
        <div className="card" style={{ marginBottom: 16 }}>
          <div className="card-head">
            <div>
              <h3 className="card-title">AI 价值与知识库规则 ROI 复盘</h3>
              <div className="card-sub">量化预测 AI 提准（FVA）与企业沉淀规则命中回报</div>
            </div>
            <span className="pill pill-brand">知识资产 {roi.orchestration_metrics.total_kb_rules} 条 · 累计命中 {roi.orchestration_metrics.total_kb_hits} 次</span>
          </div>
          <div className="kpi-grid-4">
            <div className="kpi-card">
              <div className="kpi-label"><span>预测 AI 提准累计</span></div>
              <div className="kpi-value tnum" style={{ color: 'var(--ok)' }}>+{roi.fva.total_fva_vs_naive}%</div>
              <div className="kpi-meta">较传统基准线 · 调偏商品 {roi.fva.negative_event_skus} 个</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label"><span>AI 预测草案</span></div>
              <div className="kpi-value tnum">{roi.orchestration_metrics.demand_drafts_total} 版</div>
              <div className="kpi-meta">已批准发布 {roi.orchestration_metrics.demand_approved} · 退回沉淀 {roi.orchestration_metrics.demand_revised}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label"><span>AI 排产草案</span></div>
              <div className="kpi-value tnum">{roi.orchestration_metrics.aps_drafts_total} 版</div>
              <div className="kpi-meta">已批准生效 {roi.orchestration_metrics.aps_approved} · 退回沉淀 {roi.orchestration_metrics.aps_revised}</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label"><span>企业沉淀专属规则</span></div>
              <div className="kpi-value tnum">{roi.orchestration_metrics.user_distilled_kb_rules} 条</div>
              <div className="kpi-meta">全部自动参与后续 AI 编排检索</div>
            </div>
          </div>
        </div>
      )}

      {/* 规则知识库 */}
      <div className="card" style={{ marginBottom: 16 }}>
        <div className="card-head">
          <div>
            <h3 className="card-title">企业业务规则总览（{data.knowledge_rules.filter((r) => r.status !== '已合并').length} 条）</h3>
            <div className="card-sub">「事件必须填写原因」与「缺料工单不进入排产」为系统强制安全底线</div>
          </div>
        </div>
        <div className="tbl-wrap" style={{ maxHeight: 360, overflowY: 'auto' }}>
          <table className="tbl">
            <thead>
              <tr>
                <th style={{ padding: '8px 8px' }}>所属环节</th>
                <th style={{ padding: '8px 8px' }}>规则说明与生效动作</th>
                <th style={{ padding: '8px 6px' }}>状态</th>
                <th style={{ padding: '8px 6px' }}>操作</th>
              </tr>
            </thead>
            <tbody>
              {data.knowledge_rules.filter((r) => r.status !== '已合并').map((r) => {
                const locked = r.rule_id === 'KB-008' || r.rule_id === 'KB-010' || r.rule_id === 'KB-014';
                return (
                  <tr key={r.rule_id} title={`规则编号：${r.rule_id}`}>
                    <td style={{ padding: '8px 8px' }}>
                      <span className="pill pill-neutral">{r.category || '通用'}</span>
                    </td>
                    <td style={{ whiteSpace: 'normal', padding: '8px 8px', lineHeight: 1.4 }}>
                      <div style={{ fontWeight: 600, color: 'var(--ink)' }}>{humanizeRuleText(r.description)}</div>
                      <div style={{ fontSize: 11, color: 'var(--muted)' }}>{humanizeRuleText(r.action || r.condition)}</div>
                    </td>
                    <td style={{ padding: '8px 6px' }}>
                      <span className={`pill ${r.status === '生效' ? 'pill-ok' : 'pill-neutral'}`}>{r.status}</span>
                    </td>
                    <td style={{ padding: '8px 6px' }}>
                      {locked ? (
                        <span className="pill pill-risk">底线</span>
                      ) : (
                        <button
                          className="btn btn-sm"
                          disabled={busyId === r.rule_id}
                          onClick={() => void handleToggleRule(r.rule_id, r.status)}
                        >
                          {r.status === '生效' ? '停用' : '启用'}
                        </button>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      </div>

      {/* 运维日志与 AI 编排台账 */}
      <div className="card">
        {kbConflicts.length > 0 && (
          <div className="banner banner-err" style={{ marginBottom: 12 }}>
            <strong>知识库规则冲突检测预警（{kbConflicts.length} 组）：</strong>
            {kbConflicts.slice(0, 2).map((c, idx) => (
              <div key={idx} style={{ marginTop: 4 }}>
                {c.conflict_type}：{c.rule_a.rule_id}（{c.rule_a.description}） ↔ {c.rule_b.rule_id}（{c.rule_b.description}） — {c.advice}
              </div>
            ))}
          </div>
        )}
        <div className="tabs" style={{ marginBottom: 12 }}>
          {[
            ['cleaning', `数据清洗日志 (${data.cleaning_logs.length})`],
            ['factors', `因子筛选日志 (${data.factor_logs.length})`],
            ['audit', `人工变更审计 (${data.audit_logs.length})`],
            ['agent', `AI Agent 编排台账 (${runs.length})`],
            ['trace', `全链路 Trace 瀑布图 (${traces.length})`],
          ].map(([k, label]) => (
            <button key={k} className={`tab-btn ${logTab === k ? 'active' : ''}`} onClick={() => setLogTab(k as LogTab)}>
              {label}
            </button>
          ))}
        </div>

        {logTab === 'cleaning' && (
          <div className="tbl-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>批次</th>
                  <th>步骤 / 规则</th>
                  <th>目标对象</th>
                  <th className="num">影响行数</th>
                  <th>变更对比</th>
                  <th>状态</th>
                  <th>记录时间</th>
                </tr>
              </thead>
              <tbody>
                {data.cleaning_logs.map((l) => (
                  <tr key={l.id}>
                    <td className="tnum">{l.batch_id}</td>
                    <td>
                      <span className="pill pill-brand">{l.rule_name || l.step_name}</span>
                    </td>
                    <td style={{ fontWeight: 600 }}>{l.target_obj || '—'}</td>
                    <td className="num">{l.row_count}</td>
                    <td style={{ whiteSpace: 'normal', maxWidth: 320 }}>
                      {l.before_val || l.after_val ? `${l.before_val} → ${l.after_val}` : l.notes || '—'}
                    </td>
                    <td>
                      <span className={`pill ${l.status === '待确认' ? 'pill-warn' : 'pill-ok'}`}>{l.status}</span>
                    </td>
                    <td className="tnum">{l.logged_at}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {logTab === 'factors' && (
          <div className="tbl-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>批次</th>
                  <th>因子</th>
                  <th className="num">相关系数 r</th>
                  <th className="num">VIF</th>
                  <th>判定</th>
                  <th>记录时间</th>
                </tr>
              </thead>
              <tbody>
                {data.factor_logs.map((l) => (
                  <tr key={l.id}>
                    <td className="tnum">{l.batch_id}</td>
                    <td style={{ fontWeight: 600 }}>{l.factor_name}</td>
                    <td className="num">{l.correlation !== null ? l.correlation.toFixed(3) : '—'}</td>
                    <td className="num">{l.vif !== null ? l.vif.toFixed(2) : '—'}</td>
                    <td>
                      <span className={`pill ${l.verdict === '入围' ? 'pill-ok' : 'pill-warn'}`}>{l.verdict}</span>
                    </td>
                    <td className="tnum">{l.logged_at}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {logTab === 'audit' && (
          <div className="tbl-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>时间</th>
                  <th>操作人</th>
                  <th>动作类型</th>
                  <th>目标对象</th>
                  <th>变更前</th>
                  <th>变更后</th>
                  <th>状态</th>
                </tr>
              </thead>
              <tbody>
                {data.audit_logs.map((a) => (
                  <tr key={a.id}>
                    <td className="tnum">{a.logged_at}</td>
                    <td>{a.actor}</td>
                    <td>
                      <span className="pill pill-neutral">{a.action_type}</span>
                    </td>
                    <td style={{ fontWeight: 600 }}>{a.target_obj}</td>
                    <td>{a.before_val}</td>
                    <td>{a.after_val}</td>
                    <td>
                      <span className="pill pill-ok">{a.approval_status}</span>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}

        {logTab === 'agent' && (
          <div className="tbl-wrap">
            <table className="tbl">
              <thead>
                <tr>
                  <th>计划 ID / 角色</th>
                  <th>提问内容</th>
                  <th>模式 / Token / 验真</th>
                  <th>调用工具链</th>
                  <th className="num">耗时(ms)</th>
                  <th>状态</th>
                  <th>时间</th>
                </tr>
              </thead>
              <tbody>
                {runs.length === 0 ? (
                  <tr>
                    <td colSpan={7} style={{ textAlign: 'center', color: 'var(--muted)', padding: 18 }}>
                      暂无 AI Agent 调用记录，可在右侧 AI 助手发起一次问数或推演
                    </td>
                  </tr>
                ) : (
                  runs.map((r) => (
                    <tr key={r.plan_id}>
                      <td className="tnum">
                        <div style={{ fontWeight: 700 }}>{r.plan_id}</div>
                        {r.actor_role && <span className="pill pill-neutral">{r.actor_role}</span>}
                      </td>
                      <td style={{ whiteSpace: 'normal', maxWidth: 240 }}>{r.question}</td>
                      <td>
                        <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
                          <span className="pill pill-violet">{r.mode}</span>
                          {((r.tokens_in || 0) + (r.tokens_out || 0)) > 0 && (
                            <span style={{ fontSize: 11, color: 'var(--muted)' }} className="tnum">
                              Token: {r.tokens_in}↑ / {r.tokens_out}↓
                            </span>
                          )}
                          {r.verifier_notes && (
                            <span style={{ fontSize: 10.5, color: 'var(--ok)' }} title={r.verifier_notes}>
                              验真：{r.verifier_notes.slice(0, 36)}
                            </span>
                          )}
                          {r.fallback_reason && r.fallback_reason !== 'llm_unconfigured' && (
                            <span style={{ fontSize: 10.5, color: 'var(--warn)' }}>{r.fallback_reason}</span>
                          )}
                        </div>
                      </td>
                      <td>
                        <div style={{ display: 'flex', gap: 4, flexWrap: 'wrap' }}>
                          {r.actions.map((act) => (
                            <span key={act.action_id} className={`pill ${act.status === 'ok' ? 'pill-ok' : 'pill-risk'}`}>
                              {act.tool_name}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="num">{r.elapsed_ms}</td>
                      <td>
                        <span className={`pill ${r.status === 'done' || r.status === 'ok' ? 'pill-ok' : 'pill-risk'}`}>{r.status}</span>
                      </td>
                      <td className="tnum">{r.created_at.slice(0, 19)}</td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </div>
        )}

        {logTab === 'trace' && (
          <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
            {traces.length === 0 ? (
              <div className="empty-state">暂无全链路 Trace 记录，可在右侧 AI 助手发起提问后自动生成调用树</div>
            ) : (
              traces.map((tr) => {
                const maxMs = Math.max(1, tr.total_ms || 1);
                return (
                  <div key={tr.trace_id} style={{ border: '1px solid var(--line)', borderRadius: 10, padding: 12, background: 'var(--surface-alt)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8, flexWrap: 'wrap', gap: 6 }}>
                      <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                        <span className="pill pill-brand tnum">{tr.trace_id}</span>
                        <strong style={{ fontSize: 12.5, color: 'var(--ink)' }}>{tr.root_name}</strong>
                        <span className="pill pill-neutral">{tr.span_count} Spans</span>
                      </div>
                      <div style={{ fontSize: 11.5, color: 'var(--muted)' }} className="tnum">
                        总耗时 <strong>{tr.total_ms}ms</strong> · 瓶颈：{tr.bottleneck} · {tr.started_at}
                      </div>
                    </div>
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 5 }}>
                      {tr.spans.map((sp) => {
                        const pct = Math.max(4, Math.min(100, Math.round((sp.elapsed_ms / maxMs) * 100)));
                        const indent = sp.parent_span_id ? 18 : 0;
                        return (
                          <div key={sp.span_id} style={{ display: 'grid', gridTemplateColumns: '220px 1fr 64px', gap: 10, alignItems: 'center', paddingLeft: indent }}>
                            <div style={{ fontSize: 11.5, overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                              <span className={`pill ${sp.status === 'ok' ? 'pill-ok' : 'pill-risk'}`} style={{ marginRight: 5 }}>{sp.span_kind}</span>
                              <span>{sp.name}</span>
                            </div>
                            <div style={{ height: 8, borderRadius: 99, background: '#e2e8f0', overflow: 'hidden' }}>
                              <div style={{ width: `${pct}%`, height: '100%', background: sp.span_kind === 'tool' ? 'var(--brand)' : sp.span_kind === 'verifier' ? 'var(--ok)' : 'var(--violet)' }} />
                            </div>
                            <div className="tnum" style={{ textAlign: 'right', fontSize: 11.5, fontWeight: 600 }}>{sp.elapsed_ms}ms</div>
                          </div>
                        );
                      })}
                    </div>
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>
      </>
      )}
    </div>
  );
}
