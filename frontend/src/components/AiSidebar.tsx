import { useEffect, useRef, useState } from 'react';
import { useLocation, useNavigate } from 'react-router-dom';
import {
  Bar,
  BarChart,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { apiPost, fmtNum } from '../api/client';
import { BRAND } from '../brand';
import { formatQtyAxis } from './ChartUtils';
import { useAppContext } from '../store/AppContext';

interface ChartSeries {
  key: string;
  name: string;
  color: string;
  dashed?: boolean;
}

interface ChartSpec {
  type: 'line' | 'bar';
  title: string;
  xKey: string;
  unit?: string;
  series: ChartSeries[];
  data: Record<string, string | number>[];
}

interface ActionDraft {
  kind: string;
  title: string;
  rationale: string;
}

interface StructuredMetric {
  label: string;
  value: string;
  unit?: string;
  sub?: string;
  tone?: 'ok' | 'warn' | 'risk' | 'brand' | 'neutral';
}

interface StructuredSourceBadge {
  label: string;
  route: string;
  query?: string;
  highlight_id?: string;
  summary?: string;
}

interface StructuredWhitebox {
  title: string;
  formula: string;
  detail: string;
}

interface StructuredActionBtn {
  label: string;
  kind: 'navigate' | 'simulate';
  route?: string;
  sim_prompt?: string;
}

interface StructuredCard {
  template: string;
  status_badge: { label: string; tone: 'ok' | 'warn' | 'risk' | 'brand' | 'neutral' };
  headline: string;
  metrics: StructuredMetric[];
  table?: { title: string; columns: string[]; rows: string[][] } | null;
  source_badges: StructuredSourceBadge[];
  whitebox_calc: StructuredWhitebox[];
  action_buttons: StructuredActionBtn[];
  clarify_options: { label: string; prompt: string }[];
}

interface AgentResponse {
  plan_id: string;
  mode: string;
  model: string;
  answer: string;
  checked_sources?: string[];
  citations: { label: string; route: string; external?: string }[];
  chart_spec?: ChartSpec | null;
  whitebox_evidence?: string[];
  action_draft?: ActionDraft | null;
  structured_card?: StructuredCard | null;
  verifier_notes?: string[];
  elapsed_ms: number;
}

interface ChatItem {
  id: string;
  role: 'user' | 'bot';
  text: string;
  sourceQuestion?: string;
  streaming?: boolean;
  progressSteps?: string[];
  meta?: Omit<AgentResponse, 'answer'>;
}

const ROUTE_QUESTIONS: Record<string, string[]> = {
  '/': [
    '集团大盘 27w01 预测的依据是什么？采用了哪些模型？',
    'SKU-1001 的库存有多少？订单量是多少？有缺口吗？',
    '当前有哪些红灯异常工单？真正原因和解法是什么？',
    '华东急单需要 SKU-1012 1200 箱，后天交货，能不能接？',
  ],
  '/demand': [
    '集团大盘 27w01 预测的依据是什么？采用了哪些模型？',
    'SKU-1001 的库存有多少？订单量是多少？有缺口吗？',
    '未来 8 周产销供需缺口多少箱？哪一周缺口最大？',
    '当前哪些 SKU 存在净需求缺口需要下发补产工单？',
  ],
  '/sop': [
    'SKU-1001 的库存有多少？订单量是多少？有缺口吗？',
    '当前库容偏满的仓库是哪些？为什么这么满？怎么降库？',
    '当前临期商品明细是什么？建议怎么加速消化？',
    '哪些工单因缺料被拦截？启用已审批替代料能解锁几单？',
  ],
  '/aps': [
    '当前有哪些红灯异常工单？真正原因和解法是什么？',
    '山姆渠道急单需要酥心糖礼盒 800 箱，能不能接单？',
    '帮我做排产前主数据与物料齐套排雷，有哪些漏配风险？',
    '未来 8 周产销缺口怎么通过单线连轴加班或启用备线消化？',
  ],
  '/governance': [
    'ERP 与 WMS 今日账实对账差异率多少？触发熔断了吗？',
    '过敏原换线清洗（CIP）和前 3 天冻结区规定是什么？',
    '帮我挖掘排产员近期高频手工调产的隐性约束规律',
    '帮我做排产前主数据与齐套门禁全链路排雷',
  ],
};

function normalizeRoute(route: string): string {
  const [pathPart, queryPart] = route.split('?');
  const path = (pathPart || '/').replace(/\/+$/, '') || '/';
  const valid = ['/', '/demand', '/sop', '/aps', '/config', '/governance'].includes(path) ? path : '/';
  return queryPart ? `${valid}?${queryPart}` : valid;
}

function tonePillClass(tone?: string): string {
  if (tone === 'ok') return 'pill pill-ok';
  if (tone === 'warn') return 'pill pill-warn';
  if (tone === 'risk') return 'pill pill-risk';
  if (tone === 'brand') return 'pill pill-brand';
  return 'pill pill-neutral';
}

function renderFormattedAnswer(text: string) {
  const rawLines = text.split('\n');
  const formatInline = (line: string) => {
    const cleaned = line.replace(/^[-*]\s+/, '');
    const parts = cleaned.split(/(\*\*[^*]+\*\*)/g);
    return parts.map((p, i) => {
      if (p.startsWith('**') && p.endsWith('**')) {
        return <strong key={i}>{p.slice(2, -2)}</strong>;
      }
      return <span key={i}>{p}</span>;
    });
  };

  const blocks: React.ReactNode[] = [];
  let i = 0;
  let bulletsBuf: string[] = [];

  const flushBullets = (keyPrefix: number) => {
    if (bulletsBuf.length === 0) return;
    blocks.push(
      <ul key={`ul-${keyPrefix}`}>
        {bulletsBuf.map((b, idx) => (
          <li key={idx}>{formatInline(b)}</li>
        ))}
      </ul>,
    );
    bulletsBuf = [];
  };

  while (i < rawLines.length) {
    const line = rawLines[i].trim();
    if (!line) {
      i++;
      continue;
    }
    if (line.startsWith('### ') || line.startsWith('## ')) {
      flushBullets(i);
      blocks.push(<h4 key={`h-${i}`}>{line.replace(/^#{2,3}\s+/, '')}</h4>);
      i++;
      continue;
    }
    if (line.startsWith('> ')) {
      flushBullets(i);
      blocks.push(
        <div key={`q-${i}`} className="ai-callout">
          {formatInline(line.slice(2))}
        </div>,
      );
      i++;
      continue;
    }
    if (line.startsWith('|') && i + 1 < rawLines.length && /^\|[\s\-:|]+\|$/.test(rawLines[i + 1].trim())) {
      flushBullets(i);
      const parseRow = (r: string) =>
        r.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim());
      const headers = parseRow(line);
      i += 2;
      const bodyRows: string[][] = [];
      while (i < rawLines.length && rawLines[i].trim().startsWith('|')) {
        bodyRows.push(parseRow(rawLines[i]));
        i++;
      }
      blocks.push(
        <div key={`tbl-${i}`} style={{ overflowX: 'auto' }}>
          <table className="ai-md-table">
            <thead>
              <tr>
                {headers.map((h, hi) => (
                  <th key={hi}>{formatInline(h)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {bodyRows.map((row, ri) => (
                <tr key={ri}>
                  {row.map((cell, ci) => (
                    <td key={ci}>{formatInline(cell)}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
        </div>,
      );
      continue;
    }
    bulletsBuf.push(line);
    i++;
  }
  flushBullets(rawLines.length);
  return <div>{blocks}</div>;
}

function InlineChart({ spec }: { spec: ChartSpec }) {
  if (!spec.data || spec.data.length === 0) return null;
  const unitText = spec.unit ? `单位：${spec.unit}` : '';
  return (
    <div className="ai-chart-box">
      <div className="ai-chart-head">
        <span>{spec.title}</span>
        {unitText && <small>{unitText}</small>}
      </div>
      <div style={{ width: '100%', height: 175 }}>
        <ResponsiveContainer>
          {spec.type === 'line' ? (
            <ComposedChart data={spec.data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
              <XAxis dataKey={spec.xKey} tick={{ fontSize: 10, fill: '#475569' }} tickLine={false} />
              <YAxis tick={{ fontSize: 10, fill: '#475569' }} tickFormatter={(v: number) => formatQtyAxis(v)} tickLine={false} axisLine={false} width={42} />
              <Tooltip formatter={(v: number, name: string) => [`${fmtNum(v, 0)} ${spec.unit || ''}`.trim(), name]} contentStyle={{ fontSize: 11, borderRadius: 8 }} />
              <Legend wrapperStyle={{ fontSize: 10.5 }} />
              {spec.series.map((s) => (
                <Line key={s.key} isAnimationActive={false} type="monotone" dataKey={s.key} name={s.name} stroke={s.color} strokeWidth={2} strokeDasharray={s.dashed ? '4 3' : undefined} dot={{ r: 2.5 }} />
              ))}
            </ComposedChart>
          ) : (
            <BarChart data={spec.data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
              <XAxis dataKey={spec.xKey} tick={{ fontSize: 10, fill: '#475569' }} tickLine={false} />
              <YAxis tick={{ fontSize: 10, fill: '#475569' }} tickFormatter={(v: number) => formatQtyAxis(v)} tickLine={false} axisLine={false} width={42} />
              <Tooltip formatter={(v: number, name: string) => [`${fmtNum(v, 0)} ${spec.unit || ''}`.trim(), name]} contentStyle={{ fontSize: 11, borderRadius: 8 }} />
              <Legend wrapperStyle={{ fontSize: 10.5 }} />
              {spec.series.map((s) => (
                <Bar key={s.key} isAnimationActive={false} dataKey={s.key} name={s.name} fill={s.color} radius={[4, 4, 0, 0]} maxBarSize={26} />
              ))}
            </BarChart>
          )}
        </ResponsiveContainer>
      </div>
    </div>
  );
}

export default function AiSidebar() {
  const { pathname } = useLocation();
  const navigate = useNavigate();
  const {
    meta,
    factory,
    mode,
    version,
    selectedSku,
    aiOpen,
    setAiOpen,
    pendingPrompt,
    consumePendingPrompt,
    simState,
    exitGlobalSim,
    startEventSandbox,
    platformCaps,
  } = useAppContext();

  const [wide, setWide] = useState(false);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [quickExpanded, setQuickExpanded] = useState(false);
  const [simulatingId, setSimulatingId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatItem[]>([
    {
      id: 'welcome',
      role: 'bot',
      text:
        `### ${BRAND.name} · 智能产销决策助手\n` +
        '- 实时直连经营总览、三仓库存效期、14 天智能排产与物料齐套台账，全站数字 100% 同口径。\n' +
        '- 每条结论均提供**可点击跳转的来源徽章**与**默认折叠的白盒算式依据**，并严守前 3 天冻结区安全红线。\n' +
        '- 所有排产或插单建议均支持一键带入**模拟推演**，确认差值后再落库。',
    },
  ]);

  const bodyRef = useRef<HTMLDivElement>(null);

  const sendQuestion = async (q: string) => {
    const trimmed = q.trim();
    if (!trimmed || loading) return;
    setInput('');
    const historyPayload = messages
      .filter((m) => m.id !== 'welcome')
      .slice(-6)
      .map((m) => ({ role: m.role === 'bot' ? 'assistant' : 'user', content: m.text }));

    const userId = `u-${Date.now()}`;
    const botId = `b-${Date.now() + 1}`;
    setQuickExpanded(false);
    setMessages((prev) => [
      ...prev,
      { id: userId, role: 'user', text: trimmed },
      {
        id: botId,
        role: 'bot',
        text: '',
        sourceQuestion: trimmed,
        streaming: true,
        progressSteps: ['正在连接实时产销台账...'],
      },
    ]);
    setLoading(true);

    const normalizedPath = normalizeRoute(pathname).split('?')[0];
    const chatContext: Record<string, string> = {
      page: pathname,
      route: pathname,
      factory,
      mode,
      version,
    };
    if (normalizedPath === '/demand' && selectedSku) {
      chatContext.sku_id = selectedSku;
    }

    const token = typeof window !== 'undefined' ? window.localStorage.getItem('platform_auth_token') : null;
    const headers: Record<string, string> = { 'Content-Type': 'application/json' };
    if (token) headers['X-Platform-Token'] = token;

    try {
      const resp = await fetch('/api/v1/agent/chat/stream', {
        method: 'POST',
        headers,
        body: JSON.stringify({ question: trimmed, context: chatContext, history: historyPayload }),
      });

      if (!resp.ok || !resp.body) {
        // 回退非流式接口
        const res = await apiPost<AgentResponse>('/agent/chat', {
          question: trimmed,
          context: chatContext,
          history: historyPayload,
        });
        setMessages((prev) =>
          prev.map((m) =>
            m.id === botId
              ? { ...m, id: res.plan_id, text: res.answer, streaming: false, meta: { ...res } }
              : m,
          ),
        );
        return;
      }

      const reader = resp.body.getReader();
      const decoder = new TextDecoder('utf-8');
      let buf = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buf += decoder.decode(value, { stream: true });
        const frames = buf.split('\n\n');
        buf = frames.pop() || '';

        for (const frame of frames) {
          const lines = frame.split('\n');
          let evType = 'message';
          let dataStr = '';
          for (const ln of lines) {
            if (ln.startsWith('event:')) evType = ln.slice(6).trim();
            else if (ln.startsWith('data:')) dataStr += ln.slice(5).trim();
          }
          if (!dataStr) continue;
          try {
            const parsed = JSON.parse(dataStr) as Record<string, unknown>;
            if (evType === 'progress' && typeof parsed.label === 'string') {
              const label = parsed.label;
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === botId
                    ? {
                        ...m,
                        progressSteps: m.progressSteps?.includes(label)
                          ? m.progressSteps
                          : [...(m.progressSteps || []), label],
                      }
                    : m,
                ),
              );
            } else if (evType === 'delta' && typeof parsed.text === 'string') {
              const piece = parsed.text;
              setMessages((prev) =>
                prev.map((m) => (m.id === botId ? { ...m, text: (m.text || '') + piece } : m)),
              );
            } else if (evType === 'complete') {
              const res = parsed as unknown as AgentResponse;
              setMessages((prev) =>
                prev.map((m) =>
                  m.id === botId
                    ? {
                        ...m,
                        id: res.plan_id || botId,
                        text: res.answer,
                        streaming: false,
                        meta: {
                          plan_id: res.plan_id,
                          mode: res.mode,
                          model: res.model,
                          checked_sources: res.checked_sources,
                          citations: res.citations,
                          chart_spec: res.chart_spec,
                          whitebox_evidence: res.whitebox_evidence,
                          action_draft: res.action_draft,
                          structured_card: res.structured_card,
                          verifier_notes: res.verifier_notes,
                          elapsed_ms: res.elapsed_ms,
                        },
                      }
                    : m,
                ),
              );
            } else if (evType === 'error') {
              const msg = typeof parsed.message === 'string' ? parsed.message : '分析服务暂时不可用';
              setMessages((prev) =>
                prev.map((m) => (m.id === botId ? { ...m, streaming: false, text: `### 核查中断\n- ${msg}` } : m)),
              );
            }
          } catch {
            // 忽略单帧解析异常
          }
        }
      }
    } catch (e) {
      setMessages((prev) =>
        prev.map((m) =>
          m.id === botId
            ? { ...m, streaming: false, text: `### 请求异常\n- ${(e as Error).message}` }
            : m,
        ),
      );
    } finally {
      setLoading(false);
    }
  };

  const sendToSim = async (messageId: string, prompt: string) => {
    const text = prompt.trim();
    if (!text || simulatingId) return;
    setSimulatingId(messageId);
    setAiOpen(false);
    if (simState.active) exitGlobalSim();
    await startEventSandbox(text);
    setSimulatingId(null);
  };

  const handleJumpBadge = (badge: StructuredSourceBadge) => {
    const dest = normalizeRoute(`${badge.route}${badge.query || ''}`);
    navigate(dest);
  };

  useEffect(() => {
    if (pendingPrompt) {
      const q = pendingPrompt;
      consumePendingPrompt();
      void sendQuestion(q);
    }
  }, [pendingPrompt, consumePendingPrompt]);

  useEffect(() => {
    if (bodyRef.current) {
      bodyRef.current.scrollTop = bodyRef.current.scrollHeight;
    }
  }, [messages, loading]);

  const packPrompts = platformCaps?.ai_starter_prompts;
  const quickQuestions: string[] = Array.isArray(packPrompts) && packPrompts.length > 0
    ? packPrompts
    : (packPrompts && !Array.isArray(packPrompts) && packPrompts[pathname]?.length
        ? packPrompts[pathname]
        : (ROUTE_QUESTIONS[pathname] || ROUTE_QUESTIONS['/']));

  return (
    <aside className={`ai-drawer ${aiOpen ? '' : 'closed'} ${wide ? 'wide' : ''}`} data-ai-drawer="1">
      <div className="ai-header">
        <div className="ai-avatar">AI</div>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontWeight: 700, fontSize: 13.5, color: 'var(--ink)' }}>决策助手 · {BRAND.shortName}</div>
          <div style={{ fontSize: 11, color: 'var(--muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {meta?.llm_configured ? `智能大模型引擎 · ${meta.llm_model}` : `${BRAND.shortName} · 实时台账推理引擎`}
          </div>
        </div>
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
          <button className="btn btn-sm" onClick={() => setMessages((prev) => prev.slice(0, 1))} title="清空多轮对话记忆">
            清空
          </button>
          <button className="btn btn-sm" onClick={() => setWide((w) => !w)} title="展开/还原">
            {wide ? '窄' : '宽'}
          </button>
          <button className="btn btn-sm" onClick={() => setAiOpen(false)} title="收起">
            ×
          </button>
        </div>
      </div>

      <div className="ai-ctx-bar">
        <span className="pill pill-neutral">版本 {version || 'v1.0'}</span>
        <span className="pill pill-brand">{mode === 'base' ? '统计基线' : '当前调整'}</span>
        <span className="pill pill-neutral">工厂 {factory === 'all' ? '全部' : factory}</span>
        {pathname === '/demand' && <span className="pill pill-violet">{selectedSku}</span>}
      </div>

      <div className="ai-body" ref={bodyRef}>
        {messages.map((m) =>
          m.role === 'user' ? (
            <div key={m.id} className="ai-msg-user">
              {m.text}
            </div>
          ) : (
            <div key={m.id} className="ai-msg-bot" data-ai-msg="bot">
              {/* 流式中文查数进度条 */}
              {m.streaming && m.progressSteps && m.progressSteps.length > 0 && (
                <div className="ai-stream-progress" data-ai-progress="1">
                  <span className="ai-pulse-dot" />
                  <span>{m.progressSteps[m.progressSteps.length - 1]}</span>
                </div>
              )}

              {/* 企业级结构化场景卡片（结论卡 + 指标条 + 核算表） */}
              {m.meta?.structured_card && (
                <div className={`ai-sc-card is-${m.meta.structured_card.template}`} data-ai-template={m.meta.structured_card.template}>
                  <div className="ai-sc-head">
                    <span className={tonePillClass(m.meta.structured_card.status_badge.tone)}>
                      {m.meta.structured_card.status_badge.label}
                    </span>
                    <span className="ai-sc-time tnum">{(m.meta.elapsed_ms / 1000).toFixed(1)}s</span>
                  </div>
                  <div className="ai-sc-headline">{m.meta.structured_card.headline}</div>

                  {m.meta.structured_card.metrics.length > 0 && (
                    <div className="ai-sc-metrics">
                      {m.meta.structured_card.metrics.map((mt, idx) => (
                        <div key={idx} className={`ai-sc-metric is-${mt.tone || 'neutral'}`}>
                          <span className="ai-sc-m-label">{mt.label}</span>
                          <strong className="tnum">
                            {mt.value}
                            {mt.unit && <em>{mt.unit}</em>}
                          </strong>
                          {mt.sub && <small>{mt.sub}</small>}
                        </div>
                      ))}
                    </div>
                  )}

                  {m.meta.structured_card.table && m.meta.structured_card.table.rows.length > 0 && (
                    <div className="ai-sc-table-wrap">
                      <div className="ai-sc-table-title">{m.meta.structured_card.table.title}</div>
                      <table className="ai-md-table">
                        <thead>
                          <tr>
                            {m.meta.structured_card.table.columns.map((col, ci) => (
                              <th key={ci}>{col}</th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {m.meta.structured_card.table.rows.map((row, ri) => (
                            <tr key={ri}>
                              {row.map((cell, ci) => (
                                <td key={ci}>{cell}</td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  )}
                </div>
              )}

              {/* 正文分析 */}
              {m.text && <div className="ai-answer-body">{renderFormattedAnswer(m.text)}</div>}

              {/* 内联 Recharts 迷你图表 */}
              {m.meta?.chart_spec && <InlineChart spec={m.meta.chart_spec} />}

              {/* 克制反问快捷澄清选项 */}
              {m.meta?.structured_card?.clarify_options && m.meta.structured_card.clarify_options.length > 0 && (
                <div className="ai-clarify-chips">
                  {m.meta.structured_card.clarify_options.map((opt, idx) => (
                    <button key={idx} type="button" className="btn btn-sm btn-soft" onClick={() => void sendQuestion(opt.prompt)}>
                      {opt.label}
                    </button>
                  ))}
                </div>
              )}

              {/* 行内可点击跳转定位的中文业务来源徽章 */}
              {m.meta?.structured_card?.source_badges && m.meta.structured_card.source_badges.length > 0 && (
                <div className="ai-sc-sources" data-ai-sources="1">
                  <span className="ai-sc-src-label">核验来源（点击直达定位）</span>
                  <div className="ai-sc-src-list">
                    {m.meta.structured_card.source_badges.map((sb, idx) => (
                      <button
                        key={idx}
                        type="button"
                        className="ai-source-badge"
                        title={sb.summary || '点击跳转至对应业务页面并定位'}
                        data-source-route={`${sb.route}${sb.query || ''}`}
                        onClick={() => handleJumpBadge(sb)}
                      >
                        ↗ {sb.label}
                      </button>
                    ))}
                  </div>
                </div>
              )}

              {/* 默认折叠的「数据来源与计算依据」纯中文白盒算式 */}
              {m.meta?.structured_card?.whitebox_calc && m.meta.structured_card.whitebox_calc.length > 0 && (
                <details className="ai-whitebox-acc" data-ai-whitebox="1">
                  <summary>数据来源与计算依据（{m.meta.structured_card.whitebox_calc.length} 项白盒核验）</summary>
                  <div className="ai-whitebox-body">
                    {m.meta.structured_card.whitebox_calc.map((wb, idx) => (
                      <div key={idx} className="ai-whitebox-item">
                        <strong>{wb.title}</strong>
                        <div className="ai-whitebox-formula">{wb.formula}</div>
                        {wb.detail && <div className="ai-whitebox-detail">{wb.detail}</div>}
                      </div>
                    ))}
                    {m.meta.checked_sources && m.meta.checked_sources.length > 0 && (
                      <div className="ai-whitebox-checked">
                        已核查台账：{Array.from(new Set(m.meta.checked_sources)).join(' · ')}
                      </div>
                    )}
                  </div>
                </details>
              )}

              {/* 一键可执行行动按钮 */}
              {m.meta?.structured_card?.action_buttons && m.meta.structured_card.action_buttons.length > 0 && (
                <div className="ai-sc-actions">
                  {m.meta.structured_card.action_buttons.map((ab, idx) =>
                    ab.kind === 'simulate' && ab.sim_prompt ? (
                      <button
                        key={idx}
                        type="button"
                        className="btn btn-sm btn-primary"
                        disabled={simulatingId === m.id}
                        onClick={() => void sendToSim(m.id, ab.sim_prompt!)}
                      >
                        {simulatingId === m.id ? '带入中…' : ab.label}
                      </button>
                    ) : (
                      <button
                        key={idx}
                        type="button"
                        className="btn btn-sm btn-soft"
                        onClick={() => navigate(normalizeRoute(ab.route || '/'))}
                      >
                        {ab.label} →
                      </button>
                    ),
                  )}
                </div>
              )}
            </div>
          ),
        )}
      </div>

      {(() => {
        const hasConversation = messages.some((m) => m.role === 'user');
        if (hasConversation && !quickExpanded) {
          return (
            <div className="ai-quick-bar is-collapsed" data-ai-quick-collapsed="1">
              <button
                type="button"
                className="ai-quick-toggle-btn"
                onClick={() => setQuickExpanded(true)}
              >
                💡 快捷推荐问题 ({quickQuestions.length}) 展开 ▴
              </button>
              <div className="ai-quick-scroll-row">
                {quickQuestions.map((q) => (
                  <button
                    key={q}
                    type="button"
                    className="btn btn-xs ai-quick-chip-compact"
                    disabled={loading}
                    onClick={() => void sendQuestion(q)}
                  >
                    {q}
                  </button>
                ))}
              </div>
            </div>
          );
        }
        return (
          <div className="ai-quick-bar" data-ai-quick-collapsed="0">
            {hasConversation && (
              <div className="ai-quick-head">
                <span>快捷推荐问题</span>
                <button type="button" className="link-btn" onClick={() => setQuickExpanded(false)}>
                  收起 ▾
                </button>
              </div>
            )}
            {quickQuestions.map((q) => (
              <button
                key={q}
                type="button"
                className="btn btn-sm"
                style={{ fontSize: 11, fontWeight: 500, borderRadius: 99 }}
                disabled={loading}
                onClick={() => void sendQuestion(q)}
              >
                {q}
              </button>
            ))}
          </div>
        );
      })()}

      <div className="ai-input-bar">
        <input
          className="text-input"
          style={{ flex: 1 }}
          placeholder="问全网库存、任意 SKU 急单、红灯工单根因或 8 周供需..."
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') void sendQuestion(input);
          }}
        />
        <button className="btn btn-primary" disabled={loading || !input.trim()} onClick={() => void sendQuestion(input)}>
          {loading ? '核查中…' : '发送'}
        </button>
      </div>
    </aside>
  );
}
