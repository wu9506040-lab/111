import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import { apiGet, fmtNum } from '../api/client';
import {
  type SimParams,
  type SimStrategies,
  useAppContext,
} from '../store/AppContext';

const EVENT_LABEL: Record<string, string> = {
  factory: '产线停机检修',
  insert: '客户急单插单',
  market: '市场需求变动',
  material: '原料到货延迟',
  mixed: '混合事件',
  clarify: '需澄清场景',
};

const QUICK_EXAMPLES = [
  { id: 'ex-insert', label: '急单插单 · 酥心糖礼盒 500箱', text: '客户急单 酥心糖礼盒 500箱 下周三要' },
  { id: 'ex-factory', label: 'L4 线停机 4h', text: 'L4 礼盒线周四上午停机检修 4 小时' },
  { id: 'ex-market', label: '大促加量 20%', text: '年货节大促加量 20%，重点备货礼盒品类' },
  { id: 'ex-material', label: '礼盒内托延迟 3 天', text: '礼盒内托供应商通知到货延迟 3 天' },
];

interface SpeechResultEventLike {
  results?: {
    [index: number]: {
      [index: number]: { transcript?: string };
    };
  };
}

interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((event: SpeechResultEventLike) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

interface SpeechRecognitionConstructor {
  new (): SpeechRecognitionLike;
}

type SpeechWindow = Window & {
  SpeechRecognition?: SpeechRecognitionConstructor;
  webkitSpeechRecognition?: SpeechRecognitionConstructor;
};

/**
 * 全站平行推演态工作台：白盒 4 步演算流水 + 人工可编辑参数 + 3 大应对策略组合拳 + 可逐条审查的统一变更单发布。
 */
export default function GlobalSimBar() {
  const navigate = useNavigate();
  const location = useLocation();
  const {
    meta,
    simState,
    exitGlobalSim,
    resetGlobalSim,
    runGlobalSimEvent,
    recomputeGlobalSim,
    publishGlobalSim,
    pushToast,
    setSimAffected,
    sandbox,
    startEventSandbox,
    selectSandboxCandidate,
    setSandboxComposerOpen,
    undoSandboxOp,
    commitSandbox,
    rollbackLastCommit,
    dismissCommitReceipt,
    discardSandbox,
  } = useAppContext();

  const [sandboxLogOpen, setSandboxLogOpen] = useState(false);
  const [sandboxCommitOpen, setSandboxCommitOpen] = useState(false);
  const [sandboxNote, setSandboxNote] = useState('');
  const [sandboxEventText, setSandboxEventText] = useState('');
  const [sandboxCandidatesOpen, setSandboxCandidatesOpen] = useState(true);

  const [text, setText] = useState('');
  const [files, setFiles] = useState<File[]>([]);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [listening, setListening] = useState(false);
  const [composerOpen, setComposerOpen] = useState(simState.composerOpen);
  const [detailsOpen, setDetailsOpen] = useState(false);
  const [nextCr, setNextCr] = useState('');

  // 人工可编辑参数 + 3 大应对策略组合拳状态
  const [editParams, setEditParams] = useState<SimParams | null>(null);
  const [editStrategies, setEditStrategies] = useState<SimStrategies>({
    enable_transfer: false,
    transfer_qty: 400,
    use_alternate_material: false,
    overtime_hours: 0,
  });
  const [checkedChangeIds, setCheckedChangeIds] = useState<Record<string, boolean>>({});

  const inputRef = useRef<HTMLTextAreaElement | null>(null);
  const sandboxEventInputRef = useRef<HTMLInputElement | null>(null);
  const fileRef = useRef<HTMLInputElement | null>(null);
  const recognitionRef = useRef<SpeechRecognitionLike | null>(null);

  useEffect(() => {
    if (sandbox.active && sandbox.composerOpen) {
      window.setTimeout(() => sandboxEventInputRef.current?.focus(), 60);
    }
  }, [sandbox.active, sandbox.composerOpen]);

  useEffect(() => {
    if (simState.composerOpen) {
      setComposerOpen(true);
      window.setTimeout(() => inputRef.current?.focus(), 40);
    }
  }, [simState.composerOpen]);

  // 同步后端返回的结构化参数、策略和改动清单到可编辑表单；默认保持顶部横幅紧凑收起，不遮挡底层工作台
  useEffect(() => {
    const res = simState.result;
    if (!res) return;
    if (res.needs_clarification) {
      setComposerOpen(true);
      setDetailsOpen(false);
      return;
    }
    if (res.parsed_params) {
      setEditParams({ ...res.parsed_params });
    }
    if (res.strategies) {
      setEditStrategies({
        enable_transfer: Boolean(res.strategies.enable_transfer),
        transfer_qty: res.strategies.transfer_qty || 400,
        use_alternate_material: Boolean(res.strategies.use_alternate_material),
        overtime_hours: (res.strategies.overtime_hours === 4 || res.strategies.overtime_hours === 8
          ? res.strategies.overtime_hours
          : 0),
      });
    }
    if (res.change_items) {
      const nextMap: Record<string, boolean> = {};
      res.change_items.forEach((it) => {
        nextMap[it.id] = it.selected;
      });
      setCheckedChangeIds(nextMap);
    }
    setComposerOpen(false);
  }, [simState.result]);

  useEffect(() => {
    if (!simState.active) return;
    let alive = true;
    apiGet<{ cr_no: string }>('/governance/change-requests/next')
      .then((res) => {
        if (alive) setNextCr(res.cr_no);
      })
      .catch(() => {
        if (alive) setNextCr('');
      });
    return () => {
      alive = false;
    };
  }, [simState.active, simState.result]);

  useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      if (!simState.active) return;
      const items = e.clipboardData?.items;
      if (!items) return;
      const imgs: File[] = [];
      for (let i = 0; i < items.length; i += 1) {
        if (items[i].type.startsWith('image/')) {
          const f = items[i].getAsFile();
          if (f) imgs.push(f);
        }
      }
      if (imgs.length) {
        setFiles((prev) => [...prev, ...imgs]);
        e.preventDefault();
      }
    };
    window.addEventListener('paste', onPaste);
    return () => window.removeEventListener('paste', onPaste);
  }, [simState.active]);

  const result = simState.result;
  const hasValidResult = Boolean(result && !result.needs_clarification);
  const hasPublishable = Boolean(hasValidResult || simState.apsDraftEdited);
  const scenario = result?.summary || simState.events[simState.events.length - 1] || '';

  const submit = async (overrideText?: string) => {
    const payloadText = (overrideText ?? text).trim();
    if (!payloadText && !files.length) return;
    const res = await runGlobalSimEvent(payloadText, overrideText ? undefined : files);
    if (!overrideText) {
      setText('');
      setFiles([]);
    }
    if (res && !res.needs_clarification) {
      setComposerOpen(false);
      setDetailsOpen(false);
    }
  };

  const handleStrategyChange = (patch: Partial<SimStrategies>) => {
    const next: SimStrategies = { ...editStrategies, ...patch };
    setEditStrategies(next);
    if (editParams) {
      void recomputeGlobalSim(editParams, next, simState.apsOverrides);
    }
  };

  const toggleVoice = () => {
    const W = window as SpeechWindow;
    const SR = W.SpeechRecognition || W.webkitSpeechRecognition;
    if (!SR) {
      pushToast('warn', '当前浏览器不支持语音转文字，请直接打字或改用 Chrome / Edge');
      return;
    }
    if (listening) {
      recognitionRef.current?.stop();
      setListening(false);
      return;
    }
    const rec = new SR();
    rec.lang = 'zh-CN';
    rec.continuous = false;
    rec.interimResults = false;
    rec.onresult = (ev: SpeechResultEventLike) => {
      const said = ev.results?.[0]?.[0]?.transcript || '';
      setText((prev) => (prev ? `${prev}${said}` : said));
    };
    rec.onend = () => setListening(false);
    rec.start();
    recognitionRef.current = rec;
    setListening(true);
  };

  if (!simState.active && !sandbox.active) {
    if (!sandbox.lastCommitReceipt) return null;
    const rcpt = sandbox.lastCommitReceipt;
    return (
      <div className="sim-banner v3-sandbox-banner" role="status" data-sandbox-commit-receipt="1" style={{ background: '#ecfdf5', borderColor: '#6ee7b7' }}>
        <div className="sim-banner-main">
          <span className="sim-banner-tag" style={{ background: '#059669', color: '#fff' }}>已转正下发车间</span>
          <div className="sim-banner-scenario">
            <strong>
              已生效 {rcpt.applied_ops_count} 项沙箱排产调整
              {rcpt.change_request_id ? ` · 变更单 ${rcpt.change_request_id}` : ''}
            </strong>
            <span>快照 {rcpt.rollback_snapshot_id} 已留存（{rcpt.committed_at}），发现异常可随时一键回滚还原</span>
          </div>
          <div className="sim-banner-actions">
            <button
              type="button"
              className="btn btn-sm btn-danger"
              data-sandbox-rollback-btn="1"
              onClick={() => void rollbackLastCommit()}
            >
              ↩ 一键回滚至发布前快照
            </button>
            <button type="button" className="btn btn-sm btn-ghost" onClick={dismissCommitReceipt}>
              关闭提示
            </button>
          </div>
        </div>
      </div>
    );
  }

  // 统一事件驱动快照沙箱（单轨真引擎：突发事件 -> 3套可执行新工单方案 -> 全维精细微调 -> 逐单 Diff -> 一键转正 & 回滚）
  if (sandbox.active) {
    const sb = sandbox.data;
    const cmp = sb?.comparison;
    const opsCount = sb?.ops_count ?? 0;
    const candidates = sb?.candidates ?? [];
    const woDiff = sb?.wo_diff;
    const conflictAlerts = sb?.conflict_alerts ?? [];
    const activeCand = candidates.find((c) => c.candidate_id === sb?.active_candidate_id);
    const fmtDelta = (val: number, suffix = '', digits = 1) =>
      `${val > 0 ? '+' : ''}${fmtNum(val, digits)}${suffix}`;

    const runEvent = async (txt?: string) => {
      const q = (txt ?? sandboxEventText).trim();
      if (!q) return;
      const res = await startEventSandbox(q);
      if (res) {
        setSandboxEventText('');
        setSandboxCandidatesOpen(true);
        if ((meta?.policy_ui?.sandbox_auto_navigate_aps ?? true) && location.pathname !== '/aps') {
          navigate('/aps');
        }
      }
    };

    return (
      <div className="sim-banner v3-sandbox-banner" role="status" aria-live="polite" data-sandbox-active="1">
        <div className="sim-banner-main">
          <span className="sim-banner-tag">
            <span className="sim-banner-dot" />
            推演沙箱
          </span>

          <div className="sim-banner-scenario">
            <strong
              title={
                sb?.event_meta?.summary
                  ? `${sb.event_meta.summary}${activeCand ? ` · 当前：${activeCand.title}` : ''}`
                  : `正式 vs 模拟（已试算 ${opsCount} 项）`
              }
            >
              {sb?.event_meta?.summary
                ? `${sb.event_meta.summary}${activeCand ? ` · ${activeCand.title}` : ''}`
                : `正式 vs 模拟（已试算 ${opsCount} 项）`}
            </strong>
            <span>
              隔离快照真引擎重算 · 零污染正式库
            </span>
          </div>

          {cmp && (
            <div className="sim-banner-kpis">
              <span className="sim-banner-kpi" data-sb-kpi="otd">
                交付率 <b className="tnum">{fmtNum(cmp.formal.otd_pct, 1)}%</b>
                <span className="sim-arrow">→</span>
                <b className="tnum sim-kpi-after">{fmtNum(cmp.sandbox.otd_pct, 1)}%</b>
                {cmp.delta.otd_pct !== 0 && <em className="v3-sb-delta">{fmtDelta(cmp.delta.otd_pct, 'pt')}</em>}
              </span>
              <span className="sim-banner-kpi" data-sb-kpi="gap">
                产销缺口 <b className="tnum">{fmtNum(cmp.formal.gap_cases, 0)}</b>
                <span className="sim-arrow">→</span>
                <b className="tnum sim-kpi-after">{fmtNum(cmp.sandbox.gap_cases, 0)} 箱</b>
              </span>
              <span className="sim-banner-kpi" data-sb-kpi="load">
                峰值负荷 <b className="tnum">{fmtNum(cmp.formal.max_line_load_pct, 1)}%</b>
                <span className="sim-arrow">→</span>
                <b className="tnum sim-kpi-after">{fmtNum(cmp.sandbox.max_line_load_pct, 1)}%</b>
              </span>
              <span className="sim-banner-kpi" data-sb-kpi="cost">
                额外成本 <b className="tnum sim-kpi-after">¥{fmtNum(cmp.delta.extra_cost_yuan, 0)}</b>
              </span>
            </div>
          )}

          <div className="sim-banner-actions">
            <button
              type="button"
              className="btn btn-sm btn-soft"
              data-sandbox-event-toggle="1"
              onClick={() => setSandboxComposerOpen(!sandbox.composerOpen)}
            >
              {sandbox.composerOpen ? '收起事件' : '⚡ 突发事件'}
            </button>
            {candidates.length > 0 && (
              <button
                type="button"
                className="btn btn-sm btn-ghost"
                onClick={() => setSandboxCandidatesOpen((v) => !v)}
              >
                {sandboxCandidatesOpen ? `收起方案 (${candidates.length}) ▴` : `候选方案 (${candidates.length}) ▾`}
              </button>
            )}
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              data-sandbox-diff-toggle="1"
              onClick={() => setSandboxLogOpen((v) => !v)}
            >
              {sandboxLogOpen ? '收起 Diff ▴' : `Diff (${opsCount}) ▾`}
            </button>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              disabled={sandbox.running || opsCount === 0}
              data-sandbox-undo-btn="1"
              onClick={() => void undoSandboxOp()}
            >
              ↩ 撤销
            </button>
            {location.pathname !== '/aps' && (
              <button type="button" className="btn btn-sm btn-soft" data-sandbox-goto-aps="1" onClick={() => navigate('/aps')}>
                前往甘特图调产 →
              </button>
            )}
            <button
              type="button"
              className="btn btn-sm btn-cr"
              disabled={sandbox.running || opsCount === 0}
              data-sandbox-commit-open="1"
              onClick={() => setSandboxCommitOpen(true)}
            >
              转正下发车间
            </button>
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              disabled={sandbox.running}
              data-sandbox-discard-btn="1"
              onClick={() => void discardSandbox()}
            >
              放弃推演
            </button>
          </div>
        </div>

        {/* 真实约束冲突与超载实时告警条（绝不虚增利润） */}
        {conflictAlerts.length > 0 && (
          <div
            data-sandbox-conflicts="1"
            style={{
              marginTop: 8,
              padding: '6px 12px',
              borderRadius: 8,
              background: '#fef2f2',
              border: '1px solid #fecaca',
              color: '#991b1b',
              fontSize: 12,
              display: 'flex',
              flexWrap: 'wrap',
              gap: 10,
              alignItems: 'center',
            }}
          >
            <strong>⚠ 真实有限产能冲突预警 ({conflictAlerts.length})：</strong>
            {conflictAlerts.slice(0, 4).map((al, i) => (
              <span key={`${al.code}-${i}`} className="pill pill-risk" style={{ fontSize: 11.5 }}>
                {al.message}
              </span>
            ))}
          </div>
        )}

        {/* 突发事件自然语言输入栏（直接驱动统一事件快照沙箱演算 3 套可执行候选方案） */}
        {sandbox.composerOpen && (
          <div
            data-sandbox-event-composer="1"
            style={{
              marginTop: 10,
              padding: '10px 12px',
              borderRadius: 10,
              background: '#ffffff',
              border: '1px solid #fed7aa',
              display: 'flex',
              flexDirection: 'column',
              gap: 8,
            }}
          >
            <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
              <input
                ref={sandboxEventInputRef}
                type="text"
                className="text-input"
                style={{ flex: 1 }}
                data-sandbox-event-input="1"
                placeholder="输入突发事件（如：客户急单 酥心糖礼盒 500箱 下周三要 / L4 礼盒线停机 4 小时 / 礼盒内托延迟 3 天）"
                value={sandboxEventText}
                onChange={(e) => setSandboxEventText(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') void runEvent();
                }}
              />
              <button
                type="button"
                className="btn btn-sm btn-primary"
                disabled={sandbox.running || !sandboxEventText.trim()}
                data-sandbox-event-submit="1"
                onClick={() => void runEvent()}
              >
                {sandbox.running ? '确定性引擎演算中…' : '演算 3 套候选工单方案'}
              </button>
            </div>
            <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, alignItems: 'center' }}>
              <span className="sub-text" style={{ fontSize: 11.5 }}>典型真实工厂突发场景：</span>
              {QUICK_EXAMPLES.map((ex) => (
                <button
                  key={ex.id}
                  type="button"
                  className="btn btn-xs btn-soft"
                  disabled={sandbox.running}
                  data-sandbox-quick-chip={ex.id}
                  onClick={() => void runEvent(ex.text)}
                >
                  {ex.label}
                </button>
              ))}
            </div>
          </div>
        )}

        {/* 3 套可执行新工单候选方案并排对比卡片 */}
        {candidates.length > 0 && sandboxCandidatesOpen && (
          <div
            data-sandbox-candidates="1"
            style={{
              marginTop: 10,
              display: 'grid',
              gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
              gap: 10,
            }}
          >
            {candidates.map((cand) => {
              const isSelected = cand.candidate_id === sb?.active_candidate_id;
              const cCmp = cand.comparison;
              const addedN = cand.wo_diff?.added?.length ?? 0;
              const modN = cand.wo_diff?.modified?.length ?? 0;
              const alertN = cand.conflict_alerts?.length ?? 0;
              return (
                <div
                  key={cand.candidate_id}
                  data-sandbox-candidate-card={cand.candidate_id}
                  style={{
                    background: isSelected ? '#fffbeb' : '#ffffff',
                    border: isSelected ? '2px solid #d97706' : '1px solid #e2e8f0',
                    borderRadius: 10,
                    padding: '10px 12px',
                    display: 'flex',
                    flexDirection: 'column',
                    gap: 6,
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                    <strong style={{ fontSize: 13 }}>{cand.title}</strong>
                    <div style={{ display: 'flex', gap: 4 }}>
                      {cand.recommended && <span className="pill pill-brand" style={{ fontSize: 10.5 }}>推荐</span>}
                      {isSelected && <span className="pill pill-ok" style={{ fontSize: 10.5 }}>当前微调中</span>}
                    </div>
                  </div>
                  <div className="sub-text" style={{ fontSize: 11.5 }}>{cand.subtitle}</div>
                  <div style={{ display: 'grid', gridTemplateColumns: 'repeat(2, minmax(0, 1fr))', gap: 4, fontSize: 12 }} className="tnum">
                    <span>交付率：<strong>{fmtNum(cCmp.sandbox.otd_pct, 1)}%</strong> ({fmtDelta(cCmp.delta.otd_pct, 'pt')})</span>
                    <span>峰值负荷：<strong>{fmtNum(cCmp.sandbox.max_line_load_pct, 1)}%</strong></span>
                    <span>加班成本：<strong>¥{fmtNum(cCmp.sandbox.overtime_cost_yuan, 0)}</strong></span>
                    <span>工单变动：<strong>+{addedN}增 / {modN}改</strong></span>
                  </div>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginTop: 'auto', paddingTop: 4 }}>
                    <span className={`pill ${alertN > 0 ? 'pill-risk' : 'pill-ok'}`} style={{ fontSize: 10.5 }}>
                      {alertN > 0 ? `⚠ ${alertN} 项冲突` : '✓ 约束通过'}
                    </span>
                    <button
                      type="button"
                      className={`btn btn-xs ${isSelected ? 'btn-soft' : 'btn-primary'}`}
                      disabled={sandbox.running || isSelected}
                      data-select-candidate-btn={cand.candidate_id}
                      onClick={() => void selectSandboxCandidate(cand.candidate_id)}
                    >
                      {isSelected ? '已选中 · 可在下方甘特图微调' : '选中此方案并微调'}
                    </button>
                  </div>
                </div>
              );
            })}
          </div>
        )}

        {sandboxLogOpen && cmp && sb && (
          <div className="sim-workbench" data-sandbox-diff-panel="1">
            <div className="sim-steps-col">
              <div className="sim-panel-head">
                <strong>正式版 vs 模拟版 核心指标对比</strong>
                <span>会话 {sb.session_id} · 创建于 {sb.created_at}</span>
              </div>
              <table className="sim-compare-table">
                <thead>
                  <tr>
                    <th>经营与排产指标</th>
                    <th>正式版（当前落库）</th>
                    <th>模拟版（沙箱试算）</th>
                    <th>变动 Diff</th>
                  </tr>
                </thead>
                <tbody>
                  <tr>
                    <td>14 天交付达成率 (OTD)</td>
                    <td className="tnum">{fmtNum(cmp.formal.otd_pct, 1)}%</td>
                    <td className="tnum"><strong>{fmtNum(cmp.sandbox.otd_pct, 1)}%</strong></td>
                    <td className={`tnum ${cmp.delta.otd_pct >= 0 ? 'is-good' : 'is-bad'}`}>{fmtDelta(cmp.delta.otd_pct, ' pt')}</td>
                  </tr>
                  <tr>
                    <td>预测满足率（APS 回传/共识）</td>
                    <td className="tnum">{fmtNum(cmp.formal.fulfillment_rate_pct, 1)}%</td>
                    <td className="tnum"><strong>{fmtNum(cmp.sandbox.fulfillment_rate_pct, 1)}%</strong></td>
                    <td className={`tnum ${cmp.delta.fulfillment_rate_pct >= 0 ? 'is-good' : 'is-bad'}`}>{fmtDelta(cmp.delta.fulfillment_rate_pct, ' pt')}</td>
                  </tr>
                  <tr>
                    <td>产销缺口箱数</td>
                    <td className="tnum">{fmtNum(cmp.formal.gap_cases, 0)} 箱</td>
                    <td className="tnum"><strong>{fmtNum(cmp.sandbox.gap_cases, 0)} 箱</strong></td>
                    <td className={`tnum ${cmp.delta.gap_cases <= 0 ? 'is-good' : 'is-bad'}`}>{fmtDelta(cmp.delta.gap_cases, ' 箱', 0)}</td>
                  </tr>
                  <tr>
                    <td>最高产线负荷（瓶颈线）</td>
                    <td className="tnum">{fmtNum(cmp.formal.max_line_load_pct, 1)}% ({cmp.formal.bottleneck_line})</td>
                    <td className="tnum"><strong>{fmtNum(cmp.sandbox.max_line_load_pct, 1)}% ({cmp.sandbox.bottleneck_line})</strong></td>
                    <td className={`tnum ${cmp.delta.max_line_load_pct <= 0 ? 'is-good' : 'is-bad'}`}>{fmtDelta(cmp.delta.max_line_load_pct, ' pt')}</td>
                  </tr>
                  <tr>
                    <td>加班与增班额外成本</td>
                    <td className="tnum">¥{fmtNum(cmp.formal.overtime_cost_yuan, 0)}</td>
                    <td className="tnum"><strong>¥{fmtNum(cmp.sandbox.overtime_cost_yuan, 0)}</strong></td>
                    <td className={`tnum ${cmp.delta.extra_cost_yuan <= 0 ? 'is-good' : 'is-bad'}`}>¥{fmtDelta(cmp.delta.extra_cost_yuan, '', 0)}</td>
                  </tr>
                </tbody>
              </table>
            </div>

            <div className="sim-controls-col">
              <div className="sim-panel-head">
                <strong>逐单 Diff 对比（+{woDiff?.added?.length ?? 0} 新增 / {woDiff?.modified?.length ?? 0} 改排 / {woDiff?.removed?.length ?? 0} 删除）</strong>
                <span>操作轨迹 {opsCount} 步 · 未转正前零污染</span>
              </div>
              {woDiff && (woDiff.added.length > 0 || woDiff.modified.length > 0 || woDiff.removed.length > 0) ? (
                <div style={{ maxHeight: 165, overflowY: 'auto', marginBottom: 8 }}>
                  <table className="tbl v3-compact-tbl">
                    <thead>
                      <tr>
                        <th>类型</th>
                        <th>工单 / 商品</th>
                        <th>产线</th>
                        <th className="num">数量(箱)</th>
                        <th>排期 / 变动明细</th>
                      </tr>
                    </thead>
                    <tbody>
                      {woDiff.added.map((it) => (
                        <tr key={`add-${it.mo_id}`}>
                          <td><span className="pill pill-ok">新增</span></td>
                          <td><strong>{it.mo_id}</strong> {it.sku_name}</td>
                          <td>{it.line_code}</td>
                          <td className="num tnum">{fmtNum(it.plan_qty, 0)}</td>
                          <td className="tnum">{it.start_date || '待排'} ~ {it.due_date}</td>
                        </tr>
                      ))}
                      {woDiff.modified.map((it) => (
                        <tr key={`mod-${it.mo_id}`}>
                          <td><span className="pill pill-warn">改排</span></td>
                          <td><strong>{it.mo_id}</strong> {it.sku_name}</td>
                          <td>{it.line_code}</td>
                          <td className="num tnum">{fmtNum(it.plan_qty, 0)}</td>
                          <td className="tnum">
                            {Object.entries(it.changes || {})
                              .map(([k, v]) => `${k}: ${String(v.formal)}→${String(v.sandbox)}`)
                              .join(' · ')}
                          </td>
                        </tr>
                      ))}
                      {woDiff.removed.map((it) => (
                        <tr key={`rem-${it.mo_id}`}>
                          <td><span className="pill pill-risk">删除</span></td>
                          <td><strong>{it.mo_id}</strong> {it.sku_name}</td>
                          <td>{it.line_code}</td>
                          <td className="num tnum">{fmtNum(it.plan_qty, 0)}</td>
                          <td className="tnum">已取消释放产能</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <div className="empty-state" style={{ padding: '12px 10px' }}>
                  <div>尚未产生工单级 Diff：可点击上方「⚡ 突发事件出3方案」，或直接前往甘特图拖拽、改量、锁单、加班。</div>
                </div>
              )}
              {opsCount > 0 && (
                <ol className="v3-sb-oplist">
                  {sb.ops.map((op) => (
                    <li key={op.id}>
                      <strong>{op.id}</strong>
                      <span>{op.label}</span>
                      <small className="tnum">{op.at.slice(11)}</small>
                    </li>
                  ))}
                </ol>
              )}
            </div>
          </div>
        )}

        {sandboxCommitOpen && cmp && sb && (
          <div className="modal-backdrop" onClick={() => setSandboxCommitOpen(false)}>
            <div className="modal-card" style={{ maxWidth: 540 }} onClick={(e) => e.stopPropagation()}>
              <div className="modal-head">
                <strong>一键转正下发车间（共 {opsCount} 项沙箱调整）</strong>
                <button type="button" className="link-btn" onClick={() => setSandboxCommitOpen(false)}>关闭</button>
              </div>
              <div className="modal-body">
                <p className="sub-text" style={{ marginBottom: 10 }}>
                  转正前系统将自动拍摄全量版本快照并签发统一变更单（CR），确认后新工单即刻生效并可导出车间派工与领料单，随时支持一键回滚：
                </p>
                <ol className="v3-sb-oplist" style={{ marginBottom: 10 }}>
                  {sb.ops.map((op) => (
                    <li key={op.id}>
                      <strong>{op.id}</strong>
                      <span>{op.label}</span>
                    </li>
                  ))}
                </ol>
                <div className="sim-modal-summary" style={{ marginBottom: 10 }}>
                  OTD <b>{fmtNum(cmp.formal.otd_pct, 1)}% → {fmtNum(cmp.sandbox.otd_pct, 1)}%</b> ·
                  产销缺口 <b>{fmtNum(cmp.formal.gap_cases, 0)} → {fmtNum(cmp.sandbox.gap_cases, 0)} 箱</b> ·
                  额外成本 <b>¥{fmtNum(cmp.delta.extra_cost_yuan, 0)}</b>
                </div>
                <label className="sim-field">
                  <span>转正与变更单说明（写入治理审计日志）</span>
                  <input
                    type="text"
                    placeholder="如：酥心糖急单方案A确认转正并下发车间"
                    value={sandboxNote}
                    onChange={(e) => setSandboxNote(e.target.value)}
                  />
                </label>
              </div>
              <div className="modal-foot">
                <button type="button" className="btn btn-ghost" onClick={() => setSandboxCommitOpen(false)}>继续微调</button>
                <button
                  type="button"
                  className="btn btn-primary"
                  disabled={sandbox.running}
                  data-sandbox-commit-confirm="1"
                  onClick={async () => {
                    const ok = await commitSandbox(sandboxNote);
                    if (ok) {
                      setSandboxCommitOpen(false);
                      setSandboxNote('');
                    }
                  }}
                >
                  {sandbox.running ? '正在转正落库…' : '确认转正并下发车间'}
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
    );
  }

  const skus = result?.options_meta?.skus ?? [];
  const lines = result?.options_meta?.lines ?? [];
  const materials = result?.options_meta?.materials ?? [];
  const selectedIds = Object.entries(checkedChangeIds)
    .filter(([, on]) => on)
    .map(([id]) => id);

  return (
    <div className="sim-banner" role="status" aria-live="polite">
      <div className="sim-banner-main">
        <span className="sim-banner-tag">
          <span className="sim-banner-dot" />
          全站平行推演态
        </span>

        <div className="sim-banner-scenario" title={scenario || '等待描述场景'}>
          <strong>{scenario ? scenario.slice(0, 96) : '等待你描述或选择推演场景'}</strong>
          <span>
            {hasValidResult && result
              ? `${EVENT_LABEL[result.event_type] || '事件'} · 解析器 ${result.parsed_by} · ${result.computed_at}`
              : 'AI 出初稿，人来调优 · 未签发变更单前不污染正式生效计划'}
          </span>
        </div>

        <div className="sim-banner-kpis">
          {hasValidResult && result ? (
            <>
              <span className="sim-banner-kpi">
                交付率 <b className="tnum">{fmtNum(result.diff.old_otd, 1)}%</b>
                <span className="sim-arrow">→</span>
                <b className="tnum sim-kpi-after">{fmtNum(result.diff.new_otd, 1)}%</b>
              </span>
              <span className="sim-banner-kpi">
                齐套率 <b className="tnum">{fmtNum(result.diff.old_kitting_pct ?? 92.9, 1)}%</b>
                <span className="sim-arrow">→</span>
                <b className="tnum sim-kpi-after">{fmtNum(result.diff.new_kitting_pct ?? 92.9, 1)}%</b>
              </span>
              <span className="sim-banner-kpi">
                净收益 <b className="tnum sim-kpi-after">{(result.diff.net_profit_delta_wan ?? 0) >= 0 ? '+' : ''}{fmtNum(result.diff.net_profit_delta_wan ?? 0, 2)} 万</b>
              </span>
            </>
          ) : (
            (['demand', 'inventory', 'aps'] as const).map((key) => {
              const label = key === 'demand' ? '需求预测' : key === 'inventory' ? '库存健康' : '智能排产';
              const on = simState.affected[key];
              return (
                <button
                  key={key}
                  type="button"
                  className={`sim-chip ${on ? 'on' : ''}`}
                  onClick={() => setSimAffected({ ...simState.affected, [key]: !on })}
                >
                  {on ? '●' : '○'} {label}
                </button>
              );
            })
          )}
        </div>

        <div className="sim-banner-actions">
          {hasValidResult && (
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => setDetailsOpen((v) => !v)}
            >
              {detailsOpen ? '收起依据/调参 ▴' : '查看依据/调参 ▾'}
            </button>
          )}
          {hasValidResult && location.pathname !== '/aps' && (
            <button
              type="button"
              className="btn btn-sm btn-ghost"
              onClick={() => {
                setDetailsOpen(false);
                setComposerOpen(false);
                navigate('/aps');
              }}
            >
              去甘特图调排程
            </button>
          )}
          <button
            type="button"
            className="btn btn-sm btn-cr"
            disabled={!hasPublishable || simState.running}
            onClick={() => setConfirmOpen(true)}
          >
            发布覆盖正式版{nextCr ? ` (${nextCr})` : ''}
          </button>
          <button type="button" className="btn btn-sm btn-ghost" onClick={exitGlobalSim}>
            退出推演
          </button>
          <button type="button" className="link-btn sim-expand" onClick={() => setComposerOpen((v) => !v)}>
            {composerOpen ? '收起输入' : '新场景'}
          </button>
        </div>
      </div>

      {/* 场景输入与 4 个快捷示例 */}
      {composerOpen && (
        <div className="sim-banner-body">
          <div className="sim-examples-row">
            <span className="sim-examples-label">快捷体验场景：</span>
            {QUICK_EXAMPLES.map((ex) => (
              <button
                key={ex.id}
                type="button"
                className="sim-example-chip"
                disabled={simState.running}
                onClick={() => void submit(ex.text)}
              >
                {ex.label}
              </button>
            ))}
          </div>

          {result?.needs_clarification && (
            <div className="sim-clarify-box" role="alert">
              <strong>需要明确业务事件：</strong>
              <span>{result.clarification_message}</span>
            </div>
          )}

          <div
            className="sim-input-wrap"
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              const dropped = Array.from(e.dataTransfer.files || []);
              if (dropped.length) setFiles((prev) => [...prev, ...dropped]);
            }}
          >
            <textarea
              ref={inputRef}
              className="sim-textarea"
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
                  e.preventDefault();
                  void submit();
                }
              }}
              rows={2}
              placeholder="用一句人话描述要推演的业务事件（如：客户急单 酥心糖礼盒 500箱 下周三要 / L4 礼盒线周四停机 4 小时 / 年货大促加量 20%），Ctrl+Enter 立即推演"
            />
            <div className="sim-input-tools">
              <div className="sim-tool-left">
                <button type="button" className="btn btn-sm btn-ghost" onClick={toggleVoice}>
                  {listening ? '正在听...' : '语音输入'}
                </button>
                <button type="button" className="btn btn-sm btn-ghost" onClick={() => fileRef.current?.click()}>
                  上传附件
                </button>
                <input
                  ref={fileRef}
                  type="file"
                  multiple
                  accept=".csv,.txt,.md,.xlsx,.xls,.pdf,.png,.jpg,.jpeg,.webp"
                  style={{ display: 'none' }}
                  onChange={(e) => {
                    const picked = Array.from(e.target.files || []);
                    if (picked.length) setFiles((prev) => [...prev, ...picked]);
                    e.target.value = '';
                  }}
                />
                {files.map((f, idx) => (
                  <span key={`${f.name}-${idx}`} className="sim-file-chip">
                    {f.name}
                    <button type="button" onClick={() => setFiles((prev) => prev.filter((_, i) => i !== idx))}>×</button>
                  </span>
                ))}
              </div>
              <div className="sim-tool-right">
                {hasValidResult && (
                  <button type="button" className="btn btn-sm btn-ghost" onClick={resetGlobalSim}>
                    重置场景
                  </button>
                )}
                <button
                  type="button"
                  className="btn btn-sm btn-primary"
                  disabled={simState.running || (!text.trim() && !files.length)}
                  onClick={() => void submit()}
                >
                  {simState.running ? '白盒推演中...' : '开始白盒推演'}
                </button>
              </div>
            </div>
          </div>
        </div>
      )}

      {/* 白盒 4 步推演过程 + 人工可编辑参数 + 3 大策略组合拳 */}
      {hasValidResult && result && detailsOpen && editParams && (
        <div className="sim-workbench">
          <div className="sim-steps-col">
            <div className="sim-panel-head">
              <strong>4 步白盒演算流水</strong>
              <span>{result.scope_rule}</span>
            </div>
            <div className="sim-steps-list">
              {(result.steps || []).map((st) => (
                <div key={st.key} className={`sim-step-card is-${st.status}`}>
                  <div className="sim-step-head">
                    <span className="sim-step-num">Step {st.step_no}</span>
                    <strong>{st.title}</strong>
                    <span className="sim-step-summary">{st.summary}</span>
                  </div>
                  {st.details && st.details.length > 0 && (
                    <ul className="sim-step-bullets">
                      {st.details.map((d, i) => <li key={i}>{d}</li>)}
                    </ul>
                  )}
                  {st.comparison && st.comparison.length > 0 && (
                    <table className="sim-compare-table">
                      <thead>
                        <tr>
                          <th>业财指标（V3.0 统一基准）</th>
                          <th>推演前</th>
                          <th>推演后</th>
                          <th>差值</th>
                        </tr>
                      </thead>
                      <tbody>
                        {st.comparison.map((row) => (
                          <tr key={row.metric}>
                            <td>{row.metric}</td>
                            <td className="tnum">{fmtNum(row.before, row.unit === '箱' ? 0 : 1)} {row.unit}</td>
                            <td className="tnum"><strong>{fmtNum(row.after, row.unit === '箱' ? 0 : 1)} {row.unit}</strong></td>
                            <td className={`tnum ${row.good ? 'is-good' : 'is-bad'}`}>
                              {row.delta > 0 ? '+' : ''}{fmtNum(row.delta, row.unit === '箱' ? 0 : (row.unit === '万元' ? 2 : 1))} {row.unit}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              ))}
            </div>
          </div>

          <div className="sim-controls-col">
            <div className="sim-panel-head">
              <strong>人工纠偏与应对策略组合拳</strong>
              <span>修改任意参数或勾选策略，点击「按调整重算」实时更新</span>
            </div>

            <div className="sim-form-grid">
              <label className="sim-field">
                <span>事件类型</span>
                <select
                  value={editParams.event_type}
                  onChange={(e) => setEditParams({ ...editParams, event_type: e.target.value as SimParams['event_type'] })}
                >
                  <option value="insert">客户急单插单</option>
                  <option value="factory">产线停机检修</option>
                  <option value="market">市场需求变动</option>
                  <option value="material">原料到货延迟</option>
                </select>
              </label>

              {editParams.event_type === 'factory' ? (
                <label className="sim-field">
                  <span>目标产线</span>
                  <select
                    value={editParams.line_code}
                    onChange={(e) => {
                      const found = lines.find((l) => l.line_code === e.target.value);
                      setEditParams({ ...editParams, line_code: e.target.value, line_name: found?.line_name || e.target.value });
                    }}
                  >
                    {lines.map((l) => (
                      <option key={l.line_code} value={l.line_code}>
                        {l.line_name.startsWith(l.line_code) ? l.line_name : `${l.line_code} ${l.line_name}`}
                      </option>
                    ))}
                  </select>
                </label>
              ) : editParams.event_type === 'material' ? (
                <label className="sim-field">
                  <span>目标物料</span>
                  <select
                    value={editParams.material_code || (materials[0]?.material_code ?? '')}
                    onChange={(e) => {
                      const found = materials.find((m) => m.material_code === e.target.value);
                      setEditParams({ ...editParams, material_code: e.target.value, material_name: found?.material_name || e.target.value });
                    }}
                  >
                    {materials.map((m) => <option key={m.material_code} value={m.material_code}>{m.material_code} {m.material_name}</option>)}
                  </select>
                </label>
              ) : (
                <label className="sim-field">
                  <span>目标商品 (SKU)</span>
                  <select
                    value={editParams.sku_id}
                    onChange={(e) => {
                      const found = skus.find((s) => s.sku_id === e.target.value);
                      setEditParams({
                        ...editParams,
                        sku_id: e.target.value,
                        sku_name: found?.sku_name || '',
                        line_code: found?.main_line || editParams.line_code,
                      });
                    }}
                  >
                    {editParams.event_type === 'market' && <option value="">全公司大盘</option>}
                    {skus.map((s) => <option key={s.sku_id} value={s.sku_id}>{s.sku_id} {s.sku_name}</option>)}
                  </select>
                </label>
              )}

              {editParams.event_type === 'insert' && (
                <label className="sim-field">
                  <span>急单数量（箱）</span>
                  <input
                    type="number"
                    min={50}
                    max={5000}
                    step={50}
                    value={editParams.qty}
                    onChange={(e) => setEditParams({ ...editParams, qty: Number(e.target.value) || 0 })}
                  />
                </label>
              )}
              {editParams.event_type === 'factory' && (
                <label className="sim-field">
                  <span>停机时长（小时）</span>
                  <input
                    type="number"
                    min={1}
                    max={48}
                    step={1}
                    value={editParams.hours}
                    onChange={(e) => setEditParams({ ...editParams, hours: Number(e.target.value) || 0 })}
                  />
                </label>
              )}
              {editParams.event_type === 'market' && (
                <label className="sim-field">
                  <span>需求变动（%）</span>
                  <input
                    type="number"
                    min={-60}
                    max={80}
                    step={5}
                    value={editParams.pct}
                    onChange={(e) => setEditParams({ ...editParams, pct: Number(e.target.value) || 0 })}
                  />
                </label>
              )}
              {editParams.event_type === 'material' && (
                <label className="sim-field">
                  <span>到货延迟（天）</span>
                  <input
                    type="number"
                    min={1}
                    max={30}
                    step={1}
                    value={editParams.delay_days}
                    onChange={(e) => setEditParams({ ...editParams, delay_days: Number(e.target.value) || 1 })}
                  />
                </label>
              )}

              <label className="sim-field">
                <span>目标日期</span>
                <input
                  type="date"
                  value={editParams.target_date}
                  onChange={(e) => setEditParams({ ...editParams, target_date: e.target.value })}
                />
              </label>
            </div>

            <div className="sim-strategy-box">
              <div className="sim-strategy-title">应对策略组合拳（可多选联动算账）</div>

              <div className="sim-strategy-row">
                <label className="sim-check-label">
                  <input
                    type="checkbox"
                    checked={editStrategies.enable_transfer}
                    onChange={(e) => handleStrategyChange({ enable_transfer: e.target.checked })}
                  />
                  <span>跨仓紧急调拨（东莞总仓 → 嘉兴仓）</span>
                </label>
                {editStrategies.enable_transfer && (
                  <div className="sim-transfer-ctrl">
                    <input
                      type="range"
                      min={100}
                      max={1200}
                      step={50}
                      value={editStrategies.transfer_qty}
                      onChange={(e) => setEditStrategies({ ...editStrategies, transfer_qty: Number(e.target.value) })}
                      onMouseUp={() => { if (editParams) void recomputeGlobalSim(editParams, editStrategies, simState.apsOverrides); }}
                    />
                    <span className="tnum">{editStrategies.transfer_qty} 箱</span>
                  </div>
                )}
              </div>

              <div className="sim-strategy-row">
                <label className="sim-check-label">
                  <input
                    type="checkbox"
                    checked={editStrategies.use_alternate_material}
                    onChange={(e) => handleStrategyChange({ use_alternate_material: e.target.checked })}
                  />
                  <span>启用已审批替代料（ALT-M003，齐套 +3.5pt / 释放 1 笔缺料单）</span>
                </label>
              </div>

              <div className="sim-strategy-row">
                <span className="sim-ot-label">瓶颈产线弹性区加班：</span>
                <div className="seg-group">
                  {([0, 4, 8] as const).map((h) => (
                    <button
                      key={h}
                      type="button"
                      className={`seg-btn ${editStrategies.overtime_hours === h ? 'active' : ''}`}
                      onClick={() => handleStrategyChange({ overtime_hours: h })}
                    >
                      {h === 0 ? '不加班 (0h)' : `加班 ${h}h`}
                    </button>
                  ))}
                </div>
              </div>
            </div>

            <div className="sim-recompute-foot">
              <button
                type="button"
                className="btn btn-primary"
                disabled={simState.running}
                onClick={() => { if (editParams) void recomputeGlobalSim(editParams, editStrategies, simState.apsOverrides); }}
              >
                {simState.running ? '正在重算...' : '按修改重算'}
              </button>
              <span className="sim-recompute-hint">
                实时刷新 4 步白盒流水与四个工作台推演对比
              </span>
            </div>
          </div>
        </div>
      )}

      {/* 可逐条审查/撤销的统一变更单发布弹窗 */}
      {confirmOpen && (
        <div className="modal-backdrop" onClick={() => setConfirmOpen(false)}>
          <div className="modal-card" onClick={(e) => e.stopPropagation()}>
            <div className="modal-head">
              <strong>签发并发布统一变更单{nextCr ? `（${nextCr}）` : ''}</strong>
              <button type="button" className="link-btn" onClick={() => setConfirmOpen(false)}>关闭</button>
            </div>
            <div className="modal-body">
              <p className="sub-text" style={{ marginBottom: 10 }}>
                请逐条审查即将生效的人机协同改动项（可取消勾选单条改动以剔除），确认后将写入版本快照与治理中心审计日志：
              </p>
              <div className="sim-change-list">
                {(result?.change_items || []).map((item) => (
                  <label key={item.id} className="sim-change-item">
                    <input
                      type="checkbox"
                      checked={Boolean(checkedChangeIds[item.id])}
                      onChange={(e) => setCheckedChangeIds((prev) => ({ ...prev, [item.id]: e.target.checked }))}
                    />
                    <div>
                      <strong>{item.title}</strong>
                      <span>{item.detail}</span>
                    </div>
                  </label>
                ))}
              </div>
              {hasValidResult && result && (
                <div className="sim-modal-summary">
                  交付率 <b>{result.diff.old_otd}% → {result.diff.new_otd}%</b> ·
                  齐套率 <b>{result.diff.old_kitting_pct}% → {result.diff.new_kitting_pct}%</b> ·
                  综合净收益 <b>{(result.diff.net_profit_delta_wan ?? 0) >= 0 ? '+' : ''}{fmtNum(result.diff.net_profit_delta_wan ?? 0, 2)} 万元</b>
                </div>
              )}
            </div>
            <div className="modal-foot">
              <button type="button" className="btn btn-ghost" onClick={() => setConfirmOpen(false)}>返回继续调整</button>
              <button
                type="button"
                className="btn btn-primary"
                disabled={selectedIds.length === 0}
                onClick={async () => {
                  setConfirmOpen(false);
                  await publishGlobalSim({ selectedChangeIds: selectedIds });
                }}
              >
                确认发布选中改动（{selectedIds.length} 项）
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
