import type React from 'react';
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
import { fmtNum } from '../../api/client';
import { formatQtyAxis } from '../ChartUtils';

export interface ChartSeries {
  key: string;
  name: string;
  color: string;
  dashed?: boolean;
}

export interface ChartSpec {
  type: 'line' | 'bar';
  title: string;
  xKey: string;
  unit?: string;
  series: ChartSeries[];
  data: Record<string, string | number>[];
}

export interface ActionDraftPreview {
  label?: string;
  forecast_qty?: number;
  delta_qty?: number;
  delta_pct?: number;
  unit?: string;
  week?: string;
  on_hand_qty?: number;
  safety_stock_qty?: number;
  est_hours_delta?: number;
  main_line?: string;
}

export interface ActionDraft {
  kind?: string;
  action_type?: string;
  title: string;
  summary?: string;
  rationale: string;
  sku_id?: string;
  sku_name?: string;
  delta_pct?: number;
  week_label?: string;
  before_preview?: ActionDraftPreview;
  after_preview?: ActionDraftPreview;
  sandbox_payload?: {
    event_text?: string;
    factor_type?: string;
    sku_ids?: string[];
    pct?: number;
    weeks_count?: number;
    [key: string]: unknown;
  };
  apply_payload?: {
    method?: 'POST' | 'PUT' | string;
    endpoint: string;
    body?: Record<string, unknown>;
  };
  method?: string;
  endpoint?: string;
  payload?: Record<string, unknown>;
  button_label?: string;
}

export interface SpeechRecognitionLike {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  onresult: ((ev: { results: ArrayLike<ArrayLike<{ transcript: string }>> }) => void) | null;
  onerror: ((ev: { error?: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
}

export interface StructuredMetric {
  label: string;
  value: string;
  unit?: string;
  sub?: string;
  tone?: 'ok' | 'warn' | 'risk' | 'brand' | 'neutral';
}

export interface StructuredSourceBadge {
  label: string;
  route: string;
  query?: string;
  highlight_id?: string;
  summary?: string;
}

export interface StructuredWhitebox {
  title: string;
  formula: string;
  detail: string;
}

export interface StructuredActionBtn {
  label: string;
  kind: 'navigate' | 'simulate';
  route?: string;
  sim_prompt?: string;
}

export interface StructuredCard {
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

export interface AgentResponse {
  plan_id: string;
  mode: string;
  model: string;
  answer: string;
  trace_refs?: { ref: string; label: string }[];
  checked_sources?: string[];
  citations: { label: string; route: string; external?: string }[];
  chart_spec?: ChartSpec | null;
  whitebox_evidence?: string[];
  action_draft?: ActionDraft | null;
  structured_card?: StructuredCard | null;
  verifier_notes?: string[];
  elapsed_ms: number;
}

export interface ChatItem {
  id: string;
  role: 'user' | 'bot';
  text: string;
  sourceQuestion?: string;
  streaming?: boolean;
  progressSteps?: string[];
  meta?: Omit<AgentResponse, 'answer'>;
}

export const ROUTE_LABELS: Record<string, string> = {
  '/': '经营总览',
  '/demand': '需求计划',
  '/mps': '主计划 MPS',
  '/inventory': '库存与齐套',
  '/sop': '库存健康',
  '/aps': '智能排产 APS',
  '/decisions': '待拍板决策',
  '/config': '系统配置',
  '/governance': '治理与对账',
};

export const ROUTE_QUESTIONS: Record<string, string[]> = {
  '/': [
    '将主力产品下周预测上调 20% 并模拟影响',
    '查询主力 SKU 的当前库存、订单量与净缺口',
    '当前有哪些红灯异常工单？真正原因和解法是什么？',
    '查看 L10、L11、L12 产线当前负荷与在排工单情况',
  ],
  '/demand': [
    '将主力产品下周预测上调 20% 并模拟影响',
    '近期预测的依据是什么？采用了哪些模型？',
    '未来 8 周产销供需缺口多少？哪一周缺口最大？',
    '当前哪些 SKU 存在净需求缺口需要下发补产工单？',
  ],
  '/mps': [
    '未来 8 周各产线（含 L10–L12）产能负荷与净缺口分布如何？',
    '将主力产品下周预测上调 20% 并模拟影响',
    '当前哪些 SKU 存在净需求缺口建议下发 MPS 补产工单？',
    '如何通过单线加班或启用备线消化峰值产能缺口？',
  ],
  '/inventory': [
    '当前缺货高风险 SKU 与呆滞/临期预警批次有哪些？',
    '哪些工单因缺料被拦截？启用已审批替代料能解锁几单？',
    '查询主力 SKU 的当前库存、订单量与净缺口',
    '当前库容偏满的仓库是哪些？怎么跨仓调拨降库？',
  ],
  '/sop': [
    '查询主力 SKU 的当前库存、订单量与净缺口',
    '当前库容偏满的仓库是哪些？为什么这么满？怎么降库？',
    '当前低周转/预警批次明细是什么？建议怎么加速消化？',
    '哪些工单因缺料被拦截？启用已审批替代料能解锁几单？',
  ],
  '/aps': [
    '当前有哪些红灯异常工单？真正原因和解法是什么？',
    '查看 L10、L11、L12 产线当前负荷与在排工单情况',
    '帮我做排产前主数据与物料齐套排雷，有哪些漏配风险？',
    '华东急单需要主力单品 1200 件，后天交货，能不能接？',
  ],
  '/decisions': [
    '今日待拍板异常中，优先处理哪几项能最快提升 OTIF？',
    '当前有哪些红灯异常工单？真正原因和解法是什么？',
    '哪些缺料工单可立即启用替代料解锁排产？',
    '将主力产品下周预测上调 20% 并模拟影响',
  ],
  '/governance': [
    'ERP 与 WMS 今日账实对账差异率多少？触发熔断了吗？',
    '换线/换型重置规则和前 3 天冻结区规定是什么？',
    '帮我挖掘排产员近期高频手工调产的隐性约束规律',
    '帮我做排产前主数据与齐套门禁全链路排雷',
  ],
};

export function normalizeRoute(route: string): string {
  const [pathPart, queryPart] = route.split('?');
  const path = (pathPart || '/').replace(/\/+$/, '') || '/';
  const valid = ['/', '/demand', '/mps', '/inventory', '/sop', '/aps', '/decisions', '/config', '/governance'].includes(path) ? path : '/';
  return queryPart ? `${valid}?${queryPart}` : valid;
}

export function tonePillClass(tone?: string): string {
  if (tone === 'ok') return 'pill pill-ok';
  if (tone === 'warn') return 'pill pill-warn';
  if (tone === 'risk') return 'pill pill-risk';
  if (tone === 'brand') return 'pill pill-brand';
  return 'pill pill-neutral';
}

export function renderFormattedAnswer(text: string) {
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

export function InlineChart({ spec }: { spec: ChartSpec }) {
  if (!spec.data || spec.data.length === 0) return <div className="muted" style={{ padding: '12px 10px', textAlign: 'center', fontSize: 12, background: '#f8fafc', borderRadius: 6, border: '1px dashed #cbd5e1', marginTop: 6 }}>暂无可绘制的图表数据</div>;
  const unitText = spec.unit ? `单位：${spec.unit}` : '';
  return (
    <div className="ai-chart-box">
      <div className="ai-chart-head">
        <span>{spec.title}</span>
        {unitText && <small>{unitText}</small>}
      </div>
      <div style={{ width: '100%', height: 210 }}>
        <ResponsiveContainer>
          {spec.type === 'line' ? (
            <ComposedChart data={spec.data} margin={{ top: 8, right: 8, left: 0, bottom: 0 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
              <XAxis dataKey={spec.xKey} tick={{ fontSize: 10, fill: '#475569' }} tickLine={false} />
              <YAxis tick={{ fontSize: 10, fill: '#475569' }} tickFormatter={(v: number) => formatQtyAxis(v)} tickLine={false} axisLine={false} width={50} />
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
              <YAxis tick={{ fontSize: 10, fill: '#475569' }} tickFormatter={(v: number) => formatQtyAxis(v)} tickLine={false} axisLine={false} width={50} />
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

export function AiActiveEntityChip({
  entity,
  onClear,
}: {
  entity: { type: string; id: string; label?: string } | null;
  onClear: () => void;
}) {
  if (!entity) return null;
  return (
    <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6, padding: '5px 10px', margin: '6px 12px 0', borderRadius: 8, background: '#eff6ff', border: '1px solid #bfdbfe', fontSize: 11.5, color: '#1d4ed8' }}>
      <span>当前聚焦对象：<b>{entity.label || entity.id}</b></span>
      <button type="button" className="btn btn-xs btn-ghost" onClick={onClear} aria-label="清除聚焦对象">×</button>
    </div>
  );
}
