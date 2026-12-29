import { useState } from 'react';
import { getLoadSeverity } from '../../utils/loadSeverity';

export interface ApsLineLoadItem {
  line_code: string;
  line_name?: string;
  load_pct: number;
  job_count?: number;
}

interface Props {
  lines: ApsLineLoadItem[];
  onSelectLine: (lineCode: string) => void;
  defaultExpanded?: boolean;
}

/**
 * Collapsible 12-line 14-day load SVG bar overview above the APS Gantt (Wave 65 / #144).
 * Uses canonical getLoadSeverity() colors; clicking any line bar scrolls straight to that swimlane.
 */
export function ApsLineLoadOverview({ lines, onSelectLine, defaultExpanded = true }: Props) {
  const [expanded, setExpanded] = useState(defaultExpanded);

  if (!lines.length) return null;

  const maxPct = Math.max(115, ...lines.map((l) => l.load_pct || 0));
  const barW = 42;
  const gap = 14;
  const chartH = 74;
  const svgW = Math.max(360, lines.length * (barW + gap) + 24);
  const y100 = chartH - (100 / maxPct) * (chartH - 12);

  return (
    <div className="aps-load-overview-strip" style={{ marginBottom: 6 }}>
      <div className="aps-load-overview-hdr">
        <button
          type="button"
          className="btn btn-xs btn-ghost"
          onClick={() => setExpanded((v) => !v)}
          aria-expanded={expanded}
        >
          {expanded ? '▾ 收起' : '▸ 展开'} 产线 14 天负荷概览（{lines.length} 条线 · 点击直达泳道）
        </button>
        <div style={{ display: 'flex', gap: 10, fontSize: 11, color: '#64748b' }}>
          <span><i style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 2, background: '#b91c1c', marginRight: 4 }} />超负荷 &gt;100%</span>
          <span><i style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 2, background: '#b45309', marginRight: 4 }} />紧平衡 90–100%</span>
          <span><i style={{ display: 'inline-block', width: 8, height: 8, borderRadius: 2, background: '#15803d', marginRight: 4 }} />正常 75–90%</span>
        </div>
      </div>
      {expanded && (
        <div style={{ overflowX: 'auto', padding: '4px 8px 2px' }}>
          <svg
            width={svgW}
            height={chartH + 22}
            viewBox={`0 0 ${svgW} ${chartH + 22}`}
            role="img"
            aria-label="14 天产线负荷柱状概览"
            style={{ display: 'block', minWidth: '100%' }}
          >
            <line
              x1={8}
              y1={y100}
              x2={svgW - 8}
              y2={y100}
              stroke="#dc2626"
              strokeDasharray="4 3"
              strokeWidth={1}
              opacity={0.7}
            />
            {lines.map((l, idx) => {
              const pct = Number.isFinite(l.load_pct) ? l.load_pct : 0;
              const sev = getLoadSeverity(pct);
              const h = Math.max(4, (Math.min(pct, maxPct) / maxPct) * (chartH - 14));
              const x = 14 + idx * (barW + gap);
              const y = chartH - h;
              return (
                <g
                  key={l.line_code}
                  style={{ cursor: 'pointer' }}
                  onClick={() => onSelectLine(l.line_code)}
                >
                  <title>{`${l.line_code} ${l.line_name || ''}：${pct.toFixed(1)}%（${sev.label}）`}</title>
                  <rect
                    x={x}
                    y={y}
                    width={barW}
                    height={h}
                    rx={4}
                    fill={sev.color}
                    opacity={0.86}
                  />
                  <text
                    x={x + barW / 2}
                    y={Math.max(10, y - 3)}
                    textAnchor="middle"
                    fontSize={10}
                    fontWeight={600}
                    fill={sev.color}
                  >
                    {pct.toFixed(0)}%
                  </text>
                  <text
                    x={x + barW / 2}
                    y={chartH + 14}
                    textAnchor="middle"
                    fontSize={10.5}
                    fontWeight={600}
                    fill="#334155"
                  >
                    {l.line_code}
                  </text>
                </g>
              );
            })}
          </svg>
        </div>
      )}
    </div>
  );
}
