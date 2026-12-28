import { fmtNum } from '../../api/client';

export interface CockpitLineLoadBar {
  line_code: string;
  line_name: string;
  load_pct: number;
  shortage_jobs?: number;
  risk_jobs?: number;
}

export interface CockpitLineLoadsCardProps {
  lineLoadBars: CockpitLineLoadBar[];
  onSelectLine: (lineCode: string) => void;
}

export function CockpitLineLoadsCard({
  lineLoadBars,
  onSelectLine,
}: CockpitLineLoadsCardProps) {
  const sortedBars = [...lineLoadBars].sort((a, b) => {
    const as = Number(a.shortage_jobs || 0);
    const bs = Number(b.shortage_jobs || 0);
    if (bs !== as) return bs - as;
    return Number(b.load_pct || 0) - Number(a.load_pct || 0);
  });

  return (
    <section className="card v136-cockpit-lines" data-testid="v136-cockpit-line-loads">
      <div className="v136-card-head">
        <div>
          <h3>产线负荷与齐套红绿灯</h3>
          <div style={{ fontSize: 11, color: '#64748b', marginTop: 1 }}>
            未来 14 天 APS 排程负荷（年货高峰见左图）
          </div>
        </div>
        <span className="v136-pill">{lineLoadBars.length} 条产线</span>
      </div>
      <div className="v136-card-scroll">
        <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
          {sortedBars.map((ln) => {
            const pct = Number(ln.load_pct || 0);
            const isOver = pct >= 90;
            const isHigh = pct >= 80 && pct < 90;
            const barColor = isOver ? '#ef4444' : isHigh ? '#f59e0b' : pct >= 70 ? '#2563eb' : '#10b981';
            const statusTxt = isOver ? '超负荷' : isHigh ? '高负荷' : pct >= 70 ? '正常' : '充裕';
            const lineShortage = Number(ln.shortage_jobs || 0);
            const kitBad = lineShortage > 0;
            return (
              <button
                key={ln.line_code}
                type="button"
                onClick={() => onSelectLine(ln.line_code)}
                style={{
                  textAlign: 'left',
                  border: 'none',
                  borderBottom: '1px solid #f1f5f9',
                  background: 'transparent',
                  padding: '2px 2px 5px',
                  cursor: 'pointer',
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 5 }}>
                  <span style={{ fontSize: 12.5, fontWeight: 600, color: '#0f172a' }}>
                    {ln.line_name?.startsWith(ln.line_code) ? ln.line_name : `${ln.line_code} ${ln.line_name}`}{isOver ? ' · 瓶颈' : ''}
                  </span>
                  <span className={`v136-status ${kitBad ? 'is-risk' : 'is-ok'}`}>
                    {kitBad ? `缺料风险(${lineShortage})` : '● 齐套'}
                  </span>
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
                  <div style={{ flex: 1, height: 7, background: '#f1f5f9', borderRadius: 99, overflow: 'hidden' }}>
                    <div style={{ width: `${Math.min(100, pct)}%`, height: '100%', background: barColor, borderRadius: 99 }} />
                  </div>
                  <span className="tnum" style={{ fontSize: 11.5, fontWeight: 700, color: barColor, minWidth: 82, textAlign: 'right' }}>
                    ● {statusTxt} {fmtNum(pct, 1)}%
                  </span>
                </div>
              </button>
            );
          })}
          {lineLoadBars.length === 0 && (
            <div style={{ textAlign: 'center', color: '#64748b', fontSize: 12, padding: 16 }}>正在加载产线负荷数据...</div>
          )}
        </div>
      </div>
    </section>
  );
}
