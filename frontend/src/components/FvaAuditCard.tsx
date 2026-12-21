import { useEffect, useState } from 'react';
import { apiGet, fmtNum } from '../api/client';
import { useAppContext } from '../store/AppContext';

interface FvaSkuRow {
  sku_id: string;
  sku_name: string;
  fva_pp: number;
  bias_pct: number;
  bias_label: string;
  verdict: string;
}

interface FvaAuditData {
  summary: {
    total_skus: number;
    avg_fva_pp: number;
    avg_bias_pct: number;
    bias_direction: string;
    value_adding_count: number;
    value_destroying_count: number;
    fva_score: number;
    headline: string;
  };
  negative_fva_skus: FvaSkuRow[];
  positive_fva_skus: FvaSkuRow[];
}

export default function FvaAuditCard() {
  const { factory, refreshTick } = useAppContext();
  const [data, setData] = useState<FvaAuditData | null>(null);
  const [expanded, setExpanded] = useState(false);

  useEffect(() => {
    apiGet<FvaAuditData>(`/demand/fva-audit?factory=${encodeURIComponent(factory || 'all')}`)
      .then((res) => setData(res || null))
      .catch(() => setData(null));
  }, [factory, refreshTick]);

  if (!data?.summary) return null;
  const s = data.summary;

  return (
    <section
      className="card"
      style={{
        padding: '14px 16px',
        marginBottom: 14,
        border: '1px solid rgba(37, 99, 235, 0.2)',
        background: 'linear-gradient(180deg, rgba(239, 246, 255, 0.55) 0%, #ffffff 55%)',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap' }}>
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
            <h3 style={{ margin: 0, fontSize: 14.5, fontWeight: 700, color: '#0f172a' }}>
              FVA 预测价值增值审计（人工干预净贡献）
            </h3>
            <span className={`pill ${s.avg_fva_pp >= 0 ? 'ok' : 'warn'}`} style={{ fontSize: 11 }}>
              综合分 {fmtNum(s.fva_score, 1)} · 净改善 {s.avg_fva_pp >= 0 ? '+' : ''}{fmtNum(s.avg_fva_pp, 2)} pp
            </span>
          </div>
          <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
            {s.headline} · {s.bias_direction}
          </div>
        </div>
        <button type="button" className="btn" style={{ fontSize: 12 }} onClick={() => setExpanded((v) => !v)}>
          {expanded ? '收起归因明细' : '查看正负贡献 SKU'}
        </button>
      </div>

      {expanded && (
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(280px, 1fr))', gap: 12, marginTop: 12 }}>
          <div style={{ padding: 10, borderRadius: 8, background: '#fef2f2', border: '1px solid #fecaca' }}>
            <div style={{ fontSize: 12.5, fontWeight: 700, color: '#991b1b', marginBottom: 6 }}>
              负向噪音 Top SKU（人工调整后误差反而扩大）
            </div>
            {data.negative_fva_skus.length === 0 ? (
              <div className="muted" style={{ fontSize: 12 }}>暂无负向干预 SKU，所有调整均带来正向改善。</div>
            ) : (
              data.negative_fva_skus.map((it) => (
                <div key={it.sku_id} style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, padding: '3px 0' }}>
                  <span>{it.sku_id} · {it.sku_name}</span>
                  <span style={{ color: '#dc2626', fontWeight: 600 }}>{fmtNum(it.fva_pp, 2)} pp ({it.bias_label})</span>
                </div>
              ))
            )}
          </div>
          <div style={{ padding: 10, borderRadius: 8, background: '#f0fdfa', border: '1px solid #99f6e4' }}>
            <div style={{ fontSize: 12.5, fontWeight: 700, color: '#115e59', marginBottom: 6 }}>
              正向增值 Top SKU（事件与共识有效提升精度）
            </div>
            {data.positive_fva_skus.length === 0 ? (
              <div className="muted" style={{ fontSize: 12 }}>暂无显著正向增值记录。</div>
            ) : (
              data.positive_fva_skus.map((it) => (
                <div key={it.sku_id} style={{ display: 'flex', justifyContent: 'space-between', fontSize: 12, padding: '3px 0' }}>
                  <span>{it.sku_id} · {it.sku_name}</span>
                  <span style={{ color: '#0f766e', fontWeight: 600 }}>+{fmtNum(it.fva_pp, 2)} pp ({it.bias_label})</span>
                </div>
              ))
            )}
          </div>
        </div>
      )}
    </section>
  );
}
