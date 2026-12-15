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

interface ToolTrace {
  tool: string;
  args: Record<string, unknown>;
  ok: boolean;
}

interface Citation {
  label: string;
  route: string;
  external?: string;
}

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

interface ImpactChip {
  role: string;
  entity_type: string;
  id: string;
  label: string;
  level: string;
}

interface ActionDraft {
  kind: string;
  title: string;
  button_label?: string;
  method?: string;
  endpoint?: string;
  payload?: Record<string, unknown>;
  rationale: string;
  submit_payload?: Record<string, unknown>;
}

interface AgentResponse {
  plan_id: string;
  trace_id?: string;
  mode: string;
  model: string;
  answer: string;
  tool_calls: ToolTrace[];
  citations: Citation[];
  chart_spec?: ChartSpec | null;
  impact_chain?: ImpactChip[];
  whitebox_evidence?: string[];
  action_draft?: ActionDraft | null;
  verifier_notes?: string[];
  tokens?: { in: number; out: number };
  elapsed_ms: number;
}

interface ChatItem {
  id: string;
  role: 'user' | 'bot';
  text: string;
  sourceQuestion?: string;
  meta?: Omit<AgentResponse, 'answer'>;
}

const ROUTE_QUESTIONS: Record<string, string[]> = {
  '/': [
    '大促冲量 +30% 做一次经营沙盘推演',
    '生成本周产销协同会前简报',
    '有效产能是如何统计和折算的？',
    '当前紧缺原料影响了哪些商品和工单？',
  ],
  '/demand': [
    '酥心糖礼盒 500g 下个月每周预测情况？',
    '给喜糖散装 5kg 按类比品出冷启动草案',
    '对比各品类未来需求预测变化',
    '历史预测误差率是如何评估的？',
  ],
  '/sop': [
    '生成本周产销协同会前简报',
    '测算本周建议补产工单',
    '当前紧缺原料影响了哪些商品和工单？',
    '库存与齐套看板的数据口径是什么？',
  ],
  '/aps': [
    '山姆渠道加急采购酥心糖礼盒 800 件，能不能接单？',
    '交叉污染转产洗线规定是什么？',
    '方案 A/B/C 排产怎么对比？',
    '为什么有工单被缺料拦截了？',
  ],
};

function normalizeRoute(route: string): string {
  const path = (route.split('?')[0] || '/').replace(/\/+$/, '') || '/';
  if (path === '/' || path === '/demand' || path === '/sop' || path === '/aps') return path;
  if (path.startsWith('/demand')) return '/demand';
  if (path.startsWith('/sop')) return '/sop';
  if (path.startsWith('/aps')) return '/aps';
  return '/';
}

function draftToSimText(draft: ActionDraft, fallback: string): string {
  const title = draft.title?.trim();
  const rationale = draft.rationale?.trim();
  if (title) return title;
  if (rationale) return rationale;
  return fallback;
}

function answerToSimText(message: ChatItem): string {
  const answer = message.text
    .replace(/[#>*`|]/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
  const question = (message.sourceQuestion || '').replace(/\s+/g, ' ').trim();
  const prompt = answer || question;
  return prompt.slice(0, 420);
}

function renderFormattedAnswer(text: string) {
  const rawLines = text.split('\n');
  const formatInline = (line: string) => {
    const cleaned = line.replace(/^[-*]\s+/, '');
    const parts = cleaned.split(/(\*\*[^*]+\*\*|`[^`]+`)/g);
    return parts.map((p, i) => {
      if (p.startsWith('**') && p.endsWith('**')) {
        return <strong key={i}>{p.slice(2, -2)}</strong>;
      }
      if (p.startsWith('`') && p.endsWith('`')) {
        return (
          <code key={i} style={{ background: '#eef2f7', padding: '1px 4px', borderRadius: 4, fontSize: 11.5 }}>
            {p.slice(1, -1)}
          </code>
        );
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
      </ul>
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
    // Markdown 表格块解析（适配真实 LLM 表格输出）
    if (line.startsWith('|') && i + 1 < rawLines.length && /^\|[\s\-:|]+\|$/.test(rawLines[i + 1].trim())) {
      flushBullets(i);
      const parseRow = (r: string) =>
        r
          .trim()
          .replace(/^\|/, '')
          .replace(/\|$/, '')
          .split('|')
          .map((c) => c.trim());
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
        </div>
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
  const hasHistoryActual = spec.type === 'line' && spec.series.some((s) => s.key === 'actual');
  const unitText = spec.unit ? `单位：${spec.unit}` : '';
  return (
    <div
      style={{
        marginTop: 8,
        padding: '8px 10px',
        background: '#fff',
        border: '1px solid var(--line)',
        borderRadius: 8,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6, gap: 8 }}>
        <div style={{ fontSize: 11.5, fontWeight: 700, color: 'var(--ink)' }}>{spec.title}</div>
        {unitText && <span style={{ fontSize: 10.5, color: 'var(--muted)' }}>{unitText}</span>}
      </div>
      <div style={{ width: '100%', height: 185 }}>
        <ResponsiveContainer>
          {spec.type === 'line' ? (
            <ComposedChart data={spec.data} margin={{ top: 8, right: 10, left: 2, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
              <XAxis dataKey={spec.xKey} tick={{ fontSize: 10, fill: '#475569' }} tickLine={false} />
              <YAxis
                tick={{ fontSize: 10, fill: '#475569' }}
                tickFormatter={(v: number) => formatQtyAxis(v)}
                tickLine={false}
                axisLine={false}
                width={44}
              />
              <Tooltip
                formatter={(v: number, name: string) => [`${fmtNum(v, 0)} ${spec.unit || ''}`.trim(), name]}
                contentStyle={{ fontSize: 11, borderRadius: 8, borderColor: '#cbd5e1' }}
              />
              <Legend wrapperStyle={{ fontSize: 10.5 }} />
              {hasHistoryActual && (
                <Bar
                  isAnimationActive={false}
                  dataKey="actual"
                  name={spec.series.find((s) => s.key === 'actual')?.name || '历史实际'}
                  fill="#cbd5e1"
                  stroke="#94a3b8"
                  radius={[3, 3, 0, 0]}
                  maxBarSize={18}
                />
              )}
              {spec.series
                .filter((s) => !(hasHistoryActual && s.key === 'actual'))
                .map((s) => (
                  <Line
                    key={s.key}
                    isAnimationActive={false}
                    type="monotone"
                    dataKey={s.key}
                    name={s.name}
                    stroke={s.color}
                    strokeWidth={2}
                    strokeDasharray={s.dashed ? '4 3' : undefined}
                    dot={{ r: 2.5 }}
                  />
                ))}
            </ComposedChart>
          ) : (
            <BarChart data={spec.data} margin={{ top: 8, right: 10, left: 2, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
              <XAxis dataKey={spec.xKey} tick={{ fontSize: 10, fill: '#475569' }} tickLine={false} />
              <YAxis
                tick={{ fontSize: 10, fill: '#475569' }}
                tickFormatter={(v: number) => formatQtyAxis(v)}
                tickLine={false}
                axisLine={false}
                width={44}
              />
              <Tooltip
                formatter={(v: number, name: string) => [`${fmtNum(v, 0)} ${spec.unit || ''}`.trim(), name]}
                contentStyle={{ fontSize: 11, borderRadius: 8, borderColor: '#cbd5e1' }}
              />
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
    openGlobalSim,
    runGlobalSimEvent,
  } = useAppContext();

  const [wide, setWide] = useState(false);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [simulatingId, setSimulatingId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatItem[]>([
    {
      id: 'welcome',
      role: 'bot',
      text:
        `### ${BRAND.name} · 受控 AI 助手已就绪\n` +
        '- 看板上**有的和没画出来的中台数据**均可随时追问（如“酥心糖礼盒下个月每周预测”、“核心紧缺料影响哪些工单”），自动返回**真实数字 + 交互图表 + 上下游影响链**。\n' +
        '- 我只读不改数：任何调整建议都会先带入顶部**模拟经营**推演，确认 Diff 后再统一发布。\n' +
        '- 需要接入 DeepSeek / 通义千问 / Ollama，请在右上角 ⚙️「系统设置与运维 → 参数与规则配置」中设置。',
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
    setMessages((prev) => [...prev, { id: `u-${Date.now()}`, role: 'user', text: trimmed }]);
    setLoading(true);
    try {
      const normalizedPath = normalizeRoute(pathname);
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
      const res = await apiPost<AgentResponse>('/agent/chat', {
        question: trimmed,
        context: chatContext,
        history: historyPayload,
      });
      setMessages((prev) => [
        ...prev,
        {
          id: res.plan_id,
          role: 'bot',
          text: res.answer,
          sourceQuestion: trimmed,
          meta: {
            plan_id: res.plan_id,
            trace_id: res.trace_id,
            mode: res.mode,
            model: res.model,
            tool_calls: res.tool_calls,
            citations: res.citations,
            chart_spec: res.chart_spec,
            impact_chain: res.impact_chain,
            whitebox_evidence: res.whitebox_evidence,
            action_draft: res.action_draft,
            verifier_notes: res.verifier_notes,
            tokens: res.tokens,
            elapsed_ms: res.elapsed_ms,
          },
        },
      ]);
    } catch (e) {
      setMessages((prev) => [
        ...prev,
        { id: `err-${Date.now()}`, role: 'bot', text: `### 请求异常\n- ${(e as Error).message}` },
      ]);
    } finally {
      setLoading(false);
    }
  };

  const sendToSim = async (messageId: string, prompt: string) => {
    const text = prompt.trim();
    if (!text || simulatingId) return;
    setSimulatingId(messageId);
    setAiOpen(false);
    openGlobalSim();
    await runGlobalSimEvent(text);
    setSimulatingId(null);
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

  const quickQuestions = ROUTE_QUESTIONS[pathname] || ROUTE_QUESTIONS['/'];

  return (
    <aside className={`ai-drawer ${aiOpen ? '' : 'closed'} ${wide ? 'wide' : ''}`}>
      <div className="ai-header">
        <div className="ai-avatar">AI</div>
        <div style={{ minWidth: 0 }}>
          <div style={{ fontWeight: 700, fontSize: 13.5, color: 'var(--ink)' }}>AI 助手 · {BRAND.shortName}</div>
          <div style={{ fontSize: 11, color: 'var(--muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {meta?.llm_configured ? `真 LLM: ${meta.llm_model}` : `${BRAND.name} · 本地工具编排模式`}
          </div>
        </div>
        <div style={{ marginLeft: 'auto', display: 'flex', gap: 4 }}>
          <button
            className="btn btn-sm"
            onClick={() => setMessages((prev) => prev.slice(0, 1))}
            title="清空多轮对话记忆"
          >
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

      <div
        style={{
          padding: '8px 14px',
          background: '#f8fafc',
          borderBottom: '1px solid var(--line)',
          display: 'flex',
          gap: 6,
          flexWrap: 'wrap',
        }}
      >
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
            <div key={m.id} className="ai-msg-bot">
              {m.meta && (
                <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap', marginBottom: 6 }}>
                  <span className="pill pill-neutral">{m.meta.plan_id}</span>
                  {m.meta.tool_calls.map((tc, i) => (
                    <span key={i} className={`pill ${tc.ok ? 'pill-ok' : 'pill-risk'}`}>
                      {tc.tool} {tc.ok ? '✓' : '✗'}
                    </span>
                  ))}
                  <span style={{ fontSize: 10.5, color: 'var(--faint)', marginLeft: 'auto' }}>
                    {m.meta.elapsed_ms}ms
                  </span>
                </div>
              )}

              {renderFormattedAnswer(m.text)}

              {/* 动态交互图表 */}
              {m.meta?.chart_spec && <InlineChart spec={m.meta.chart_spec} />}

              {/* 关系网状中台上下游影响链 */}
              {m.meta?.impact_chain && m.meta.impact_chain.length > 0 && (
                <div className="ai-impact">
                  <div className="ai-impact-title">网状中台上下游影响链</div>
                  <div className="flex-row" style={{ flexWrap: 'wrap' }}>
                    {m.meta.impact_chain.map((chip, idx) => (
                      <span
                        key={idx}
                        className={`pill ${
                          chip.level === 'risk'
                            ? 'pill-risk'
                            : chip.level === 'warn'
                              ? 'pill-warn'
                              : chip.level === 'ok'
                                ? 'pill-ok'
                                : chip.level === 'brand'
                                  ? 'pill-brand'
                                  : 'pill-neutral'
                        }`}
                      >
                        {chip.role}：{chip.label}
                      </span>
                    ))}
                  </div>
                </div>
              )}

              {/* 白盒依据：公式与关键步骤在气泡内直接可见 */}
              {m.meta?.whitebox_evidence && m.meta.whitebox_evidence.length > 0 && (
                <div className="ai-evidence">
                  <div className="ai-evidence-title">白盒计算依据 · {m.meta.whitebox_evidence.length} 步</div>
                  <ol className="ai-evidence-list">
                    {m.meta.whitebox_evidence.map((ev, idx) => (
                      <li key={idx}>
                        <span className="ai-evidence-step">步骤 {idx + 1}</span>
                        <span>{ev}</span>
                      </li>
                    ))}
                  </ol>
                </div>
              )}

              {/* 只读调整建议：不在对话里直接写库，统一带入顶部模拟经营 */}
              {m.meta?.action_draft && (
                <div className="ai-draft-card">
                  <div className="ai-draft-title">可带入模拟条的调整建议：{m.meta.action_draft.title}</div>
                  {m.meta.action_draft.rationale && (
                    <div className="ai-draft-rationale">{m.meta.action_draft.rationale}</div>
                  )}
                  <div className="ai-draft-actions">
                    <button
                      className="btn btn-primary btn-sm"
                      disabled={simulatingId === m.id}
                      onClick={() => void sendToSim(m.id, draftToSimText(m.meta!.action_draft!, answerToSimText(m)))}
                    >
                      {simulatingId === m.id ? '带入中…' : '带入模拟经营推演 →'}
                    </button>
                    <span className="sub-text">只读建议，不直接写库</span>
                  </div>
                </div>
              )}

              {m.meta && m.meta.citations.length > 0 && (
                <div className="ai-citation-row">
                  {m.meta.citations.map((c, idx) =>
                    c.external === 'true' ? (
                      <a key={idx} href={c.route} className="btn btn-sm btn-soft" style={{ textDecoration: 'none' }}>
                        ↓ {c.label}
                      </a>
                    ) : (
                      <button key={idx} className="btn btn-sm btn-soft" onClick={() => navigate(normalizeRoute(c.route))}>
                        → {c.label}
                      </button>
                    )
                  )}
                </div>
              )}

              {m.meta && (m.meta.trace_id || (m.meta.verifier_notes && m.meta.verifier_notes.length > 0)) && (
                <div className="ai-trace">
                  {m.meta.trace_id && (
                    <span className="tnum" title="Trace 仅保留在后台日志与运维抽屉，不跳转主路由">
                      Trace: {m.meta.trace_id}
                    </span>
                  )}
                  <span className="tnum">耗时 {m.meta.elapsed_ms}ms</span>
                  {m.meta.verifier_notes && m.meta.verifier_notes.length > 0 && (
                    <span style={{ color: 'var(--ok)' }}>✓ 已验真({m.meta.verifier_notes[0]})</span>
                  )}
                </div>
              )}

              {m.id !== 'welcome' && (
                <div className="ai-sim-row">
                  <button
                    className="btn btn-sm btn-soft"
                    disabled={simulatingId === m.id}
                    onClick={() => void sendToSim(m.id, answerToSimText(m))}
                  >
                    {simulatingId === m.id ? '带入中…' : '带入模拟经营推演 →'}
                  </button>
                  <span className="sub-text">把当前问题或建议带入顶部模拟条，先看 Diff 再发布</span>
                </div>
              )}
            </div>
          )
        )}
        {loading && (
          <div className="ai-msg-bot" style={{ color: 'var(--muted)' }}>
            正在查询中台数据并生成图表…
          </div>
        )}
      </div>

      <div
        style={{
          padding: '8px 14px',
          borderTop: '1px solid var(--line)',
          display: 'flex',
          gap: 6,
          flexWrap: 'wrap',
          background: '#fbfcfe',
        }}
      >
        {quickQuestions.map((q) => (
          <button
            key={q}
            className="btn btn-sm"
            style={{ fontSize: 11, fontWeight: 500, borderRadius: 99 }}
            onClick={() => void sendQuestion(q)}
          >
            {q}
          </button>
        ))}
      </div>

      <div className="ai-input-bar">
        <input
          className="text-input"
          style={{ flex: 1 }}
          placeholder="追问任意商品/物料/品类，支持出图与草案..."
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') void sendQuestion(input);
          }}
        />
        <button className="btn btn-primary" disabled={loading || !input.trim()} onClick={() => void sendQuestion(input)}>
          发送
        </button>
      </div>
    </aside>
  );
}
