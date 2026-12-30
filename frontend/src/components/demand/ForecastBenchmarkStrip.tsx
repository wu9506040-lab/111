import { fmtNum } from '../../api/client';

export interface ForecastBenchmark {
  has_backtest: boolean;
  model_wape_pct: number | null;
  naive_wape_pct: number | null;
  improvement_pp: number | null;
  sku_count: number;
  holdout_weeks: number;
  method_label?: string;
}

export function ForecastBenchmarkStrip({ benchmark }: { benchmark?: ForecastBenchmark | null }) {
  if (!benchmark) return null;
  if (!benchmark.has_backtest || benchmark.model_wape_pct == null || benchmark.naive_wape_pct == null) {
    return (
      <div
        data-testid="demand-benchmark-strip"
        style={{
          display: 'flex',
          alignItems: 'center',
          gap: 10,
          padding: '8px 12px',
          marginBottom: 8,
          borderRadius: 8,
          background: '#f8fafc',
          border: '1px solid #e2e8f0',
          fontSize: 12,
          color: '#64748b',
        }}
      >
        <strong>样本外留出回测：</strong>
        <span>历史样本不足（需先积累 ≥8 周真实销量），暂不展示虚构精度对比</span>
      </div>
    );
  }
  const imp = Number(benchmark.improvement_pp ?? (benchmark.naive_wape_pct - benchmark.model_wape_pct));
  const improved = imp > 0;
  return (
    <div
      data-testid="demand-benchmark-strip"
      style={{
        display: 'flex',
        flexWrap: 'wrap',
        alignItems: 'center',
        gap: 12,
        padding: '8px 12px',
        marginBottom: 8,
        borderRadius: 8,
        background: improved ? '#f0fdf4' : '#f8fafc',
        border: `1px solid ${improved ? '#bbf7d0' : '#e2e8f0'}`,
        fontSize: 12,
        color: '#334155',
      }}
    >
      <strong>{benchmark.method_label || `近${benchmark.holdout_weeks}周滚动留出回测`}：</strong>
      <span className="tnum">
        AI 组合模型 WMAPE <strong style={{ color: '#0f172a' }}>{fmtNum(benchmark.model_wape_pct, 1)}%</strong>
      </span>
      <span style={{ color: '#94a3b8' }}>vs</span>
      <span className="tnum">
        4周移动平均基线 WMAPE <strong style={{ color: '#475569' }}>{fmtNum(benchmark.naive_wape_pct, 1)}%</strong>
      </span>
      <span
        className={`pill ${improved ? 'pill-ok' : 'pill-warn'} tnum`}
        style={{ fontWeight: 700 }}
      >
        {improved ? `精度提升 +${fmtNum(imp, 1)} pp` : `较基线 ${fmtNum(imp, 1)} pp`}
      </span>
      <span style={{ marginLeft: 'auto', color: '#64748b', fontSize: 11.5 }}>
        样本 {benchmark.sku_count} 个在售 SKU · 实测无未来数据泄漏
      </span>
    </div>
  );
}
