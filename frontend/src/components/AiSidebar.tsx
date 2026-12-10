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
  meta?: Omit<AgentResponse, 'answer'>;
  draftSubmitted?: string;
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
    '导出产销平衡报表',
  ],
  '/aps': [
    '山姆渠道加急采购酥心糖礼盒 800 件，能不能接单？',
    '交叉污染转产洗线规定是什么？',
    '方案 A/B/C 排产怎么对比？',
    '为什么有工单被缺料拦截了？',
  ],
  '/execution': ['做一次计划失真体检，看看为什么总延期', '哪些产线工时偏差最大？', '导出执行偏差报表'],
  '/config': [
    '查一下酥心糖礼盒 500g 的商品画像与上下游关系',
    '数据中台完备度体检，还缺哪些表？',
  ],
  '/ops': ['做一次计划失真体检，看看为什么总延期', '待审核异常有哪些？', '生成本周产销会前简报'],
};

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
  const { meta, factory, mode, version, selectedSku, aiOpen, setAiOpen, pendingPrompt, consumePendingPrompt, refreshAll, pushToast } =
    useAppContext();

  const [wide, setWide] = useState(false);
  const [input, setInput] = useState('');
  const [loading, setLoading] = useState(false);
  const [submittingDraftId, setSubmittingDraftId] = useState<string | null>(null);
  const [messages, setMessages] = useState<ChatItem[]>([
    {
      id: 'welcome',
      role: 'bot',
      text:
        '### 受控 AI Agent Harness 助手已就绪\n' +
        '- 看板上**有的和没画出来的中台数据**均可随时追问（如“酥心糖礼盒下个月每周预测”、“核心紧缺料影响哪些工单”），自动返回**真实数字 + 交互图表 + 上下游影响链**。\n' +
        '- 支持基于 SKU 画像与类比品生成冷启动/促销/缺料草案，并在对话内一键提交人工审核。\n' +
        '- 可在「配置与画像档案 → AI 模型配置」中随时接入 DeepSeek / 通义千问 / Ollama 等任意 OpenAI 兼容模型。',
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
      const res = await apiPost<AgentResponse>('/agent/chat', {
        question: trimmed,
        context: { page: pathname, route: pathname, factory, mode, version, sku_id: selectedSku },
        history: historyPayload,
      });
      setMessages((prev) => [
        ...prev,
        {
          id: res.plan_id,
          role: 'bot',
          text: res.answer,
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

  const handleSubmitDraft = async (msgId: string, draft: ActionDraft) => {
    setSubmittingDraftId(msgId);
    try {
      const endpoint = draft.endpoint || '/demand/events';
      const body = draft.payload || draft.submit_payload || {};
      const res = await apiPost<Record<string, unknown>>(endpoint, body);
      const summary =
        draft.kind === 'demand_event'
          ? `已提交审核队列（事件 ${String(res.event_id || '')} · ${String(res.status || '待审核')}）`
          : draft.kind === 'mps_commit'
            ? `已下发 ${String(res.created_count || 0)} 张 MPS 工单至 APS 排产`
            : draft.kind === 'sop_scenario'
              ? `已切换 S&OP 方案为「${String(res.selected_scene || '')}」（联动 APS ${String(res.linked_aps_plan || '')}）`
              : draft.kind === 'aps_move'
                ? `已调优工单 ${String(res.mo_id || '')} 优先级为「${String(res.priority || '')}」并重排`
                : draft.kind === 'review_act'
                  ? `已完成审核 ${String(res.todo_id || '')}（生成规则 ${String(res.created_rule_id || '无')}）`
                  : '人工确认执行成功';
      setMessages((prev) => prev.map((m) => (m.id === msgId ? { ...m, draftSubmitted: summary } : m)));
      pushToast('ok', summary);
      refreshAll();
    } catch (e) {
      const errMsg = `执行失败：${(e as Error).message}`;
      setMessages((prev) => prev.map((m) => (m.id === msgId ? { ...m, draftSubmitted: errMsg } : m)));
      pushToast('err', errMsg);
    } finally {
      setSubmittingDraftId(null);
    }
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
          <div style={{ fontWeight: 700, fontSize: 13.5, color: 'var(--ink)' }}>计划智能体助手</div>
          <div style={{ fontSize: 11, color: 'var(--muted)', overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
            {meta?.llm_configured ? `真 LLM: ${meta.llm_model}` : '本地工具编排模式（可在配置页接 LLM）'}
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
                <div style={{ marginTop: 8, padding: '7px 9px', background: '#fff', border: '1px solid var(--line)', borderRadius: 8 }}>
                  <div style={{ fontSize: 11, fontWeight: 700, color: 'var(--muted)', marginBottom: 5 }}>
                    网状中台上下游影响链
                  </div>
                  <div style={{ display: 'flex', gap: 5, flexWrap: 'wrap' }}>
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

              {/* 白盒证据链 */}
              {m.meta?.whitebox_evidence && m.meta.whitebox_evidence.length > 0 && (
                <details style={{ marginTop: 7, fontSize: 11.5, color: 'var(--muted)' }}>
                  <summary style={{ cursor: 'pointer', fontWeight: 600, color: 'var(--ink-2)' }}>
                    查看白盒依据 ({m.meta.whitebox_evidence.length})
                  </summary>
                  <ul style={{ margin: '4px 0 0 16px', padding: 0 }}>
                    {m.meta.whitebox_evidence.map((ev, idx) => (
                      <li key={idx} style={{ marginBottom: 2 }}>
                        {ev}
                      </li>
                    ))}
                  </ul>
                </details>
              )}

              {/* 可确认草案卡（人工确认门控） */}
              {m.meta?.action_draft && (
                <div
                  style={{
                    marginTop: 8,
                    padding: '9px 10px',
                    background: '#f5f3ff',
                    border: '1px solid #ddd6fe',
                    borderRadius: 8,
                  }}
                >
                  <div style={{ fontSize: 12, fontWeight: 700, color: '#5b21b6', marginBottom: 4 }}>
                    待确认草案：{m.meta.action_draft.title}
                  </div>
                  {m.draftSubmitted ? (
                    <div style={{ fontSize: 11.5, color: '#047857', fontWeight: 600 }}>✓ {m.draftSubmitted}</div>
                  ) : (
                    <button
                      className="btn btn-primary btn-sm"
                      disabled={submittingDraftId === m.id}
                      onClick={() => void handleSubmitDraft(m.id, m.meta!.action_draft!)}
                    >
                      {submittingDraftId === m.id
                        ? '执行中...'
                        : m.meta.action_draft.button_label || '确认提交审核队列（不直接覆盖基线）'}
                    </button>
                  )}
                </div>
              )}

              {m.meta && m.meta.citations.length > 0 && (
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8 }}>
                  {m.meta.citations.map((c, idx) =>
                    c.external === 'true' ? (
                      <a key={idx} href={c.route} className="btn btn-sm btn-soft" style={{ textDecoration: 'none' }}>
                        ↓ {c.label}
                      </a>
                    ) : (
                      <button key={idx} className="btn btn-sm btn-soft" onClick={() => navigate(c.route)}>
                        → {c.label}
                      </button>
                    )
                  )}
                </div>
              )}

              {m.meta && (m.meta.trace_id || (m.meta.verifier_notes && m.meta.verifier_notes.length > 0)) && (
                <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', marginTop: 8, paddingTop: 6, borderTop: '1px dashed var(--line-soft)', fontSize: 10.5, color: 'var(--faint)' }}>
                  {m.meta.trace_id && (
                    <span className="tnum" style={{ cursor: 'pointer' }} onClick={() => navigate('/ops')} title="前往 /ops 治理页查看全链路 Trace 瀑布图">
                      Trace: {m.meta.trace_id}
                    </span>
                  )}
                  <span className="tnum">耗时 {m.meta.elapsed_ms}ms</span>
                  {m.meta.verifier_notes && m.meta.verifier_notes.length > 0 && (
                    <span style={{ color: 'var(--ok)' }}>✓ 已验真({m.meta.verifier_notes[0]})</span>
                  )}
                </div>
              )}
            </div>
          )
        )}
        {loading && (
          <div className="ai-msg-bot" style={{ color: 'var(--muted)' }}>
            正在调度 Agent Harness 工具穿透中台数据并生成图表...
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
