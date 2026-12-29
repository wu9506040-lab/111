import { Fragment, type ReactNode } from 'react';
import { RichHoverCard, type HoverRow } from '../RichHoverCard';
import TraceNumber from '../TraceNumber';

export interface CockpitKpiCardItem {
  key: 'sales' | 'inventory' | 'production' | 'delivery' | 'prebuild' | 'forecast_quality';
  label: string;
  labelNode?: ReactNode;
  value: string;
  pillText: string;
  pillTone: 'ok' | 'warn' | 'risk';
  subLine: ReactNode;
  footTag: string;
  simulated: boolean;
  hoverFormula: string;
  hoverRows: HoverRow[];
  hoverBullets: string[];
  hoverRoute: string;
}

export interface CockpitKpiChainProps {
  activeKpiCards: CockpitKpiCardItem[];
  onNavigate: (route: string) => void;
  sparkAreaPath: string;
  sparkLinePath: string;
  sparkLast: { x: number; y: number };
  kittingRate: number;
  lineBars: { line_code: string; line_name: string; load_pct: number }[];
  fillRate: number;
  fillTargetPct: number;
  gaugeColor: string;
  gaugeDash: number;
  gaugeArcLen: number;
  capacityGapUnits: number;
  prebuildResolvedUnits: number;
  altLineResolvedUnits: number;
  backtestAccuracyPct: number;
}

export function CockpitKpiChain({
  activeKpiCards,
  onNavigate,
  sparkAreaPath,
  sparkLinePath,
  sparkLast,
  kittingRate,
  lineBars,
  fillRate,
  fillTargetPct,
  gaugeColor,
  gaugeDash,
  gaugeArcLen,
  capacityGapUnits,
  prebuildResolvedUnits,
  altLineResolvedUnits,
  backtestAccuracyPct,
}: CockpitKpiChainProps) {
  return (
    <section className={`v3-kpi-chain cockpit-kpi-strip-4 ${activeKpiCards.length > 4 ? 'is-multi' : ''}`} data-testid="v135-cockpit-kpi-chain">
      {activeKpiCards.map((c, idx) => (
        <Fragment key={c.key}>
          <div className="v3-kpi-chain-slot">
            <RichHoverCard
              title={c.label}
              badge={c.value}
              badgeTone={c.pillTone === 'ok' ? 'ok' : c.pillTone === 'risk' ? 'risk' : 'warn'}
              formula={c.hoverFormula}
              rows={c.hoverRows}
              bullets={c.hoverBullets}
              footer="点击此卡片可直达下钻工作台核验明细"
            >
              <article
                className={`v3-kpi-flow-card ${c.simulated ? 'is-simulated' : ''}`}
                data-kpi-card={c.key}
                onClick={() => onNavigate(c.hoverRoute)}
              >
                <div className="v3-kpi-top">
                  <span className="v3-kpi-title">{c.labelNode ?? c.label}</span>
                  {c.simulated && <span className="v3-sim-pill-inline">推演中</span>}
                </div>
                <div className="v3-kpi-main-row">
                  <div className="v3-kpi-val-wrap">
                    <span className="v3-kpi-big tnum">
                      <TraceNumber
                        traceRef={
                          c.key === 'sales'
                            ? 'revenue_8w:all:main'
                            : c.key === 'inventory'
                              ? 'kitting_rate:all:main'
                              : c.key === 'production'
                                ? 'capacity_bottleneck:top:main'
                                : 'otd_14d:all:main'
                        }
                        title="点击打开白盒公式链（与当前卡片数字 100% 同源）"
                      >
                        {c.value}
                      </TraceNumber>
                    </span>
                    <span className={`v3-kpi-pill is-${c.pillTone}`}>{c.pillText}</span>
                  </div>
                  <div className="v3-kpi-viz" aria-hidden="true">
                    {c.key === 'sales' && (
                      <svg width="74" height="34" viewBox="0 0 76 34" fill="none">
                        <defs>
                          <linearGradient id="kpiSparkGrad" x1="0" y1="0" x2="0" y2="1">
                            <stop offset="0%" stopColor="#3b82f6" stopOpacity="0.24" />
                            <stop offset="100%" stopColor="#3b82f6" stopOpacity="0.02" />
                          </linearGradient>
                        </defs>
                        <line x1="4" y1="30" x2="72" y2="30" stroke="#e2e8f0" strokeWidth="1" />
                        <line x1="4" y1="16" x2="72" y2="16" stroke="#f1f5f9" strokeWidth="1" strokeDasharray="2 2" />
                        <path d={sparkAreaPath} fill="url(#kpiSparkGrad)" />
                        <path d={sparkLinePath} stroke="#2563eb" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" />
                        <circle cx={sparkLast.x} cy={sparkLast.y} r="3" fill="#ffffff" stroke="#2563eb" strokeWidth="2" />
                      </svg>
                    )}
                    {c.key === 'inventory' && (() => {
                      const pct = Math.max(0, Math.min(100, Number(kittingRate) || 0));
                      const fillW = Number(((pct / 100) * 68).toFixed(1));
                      const barColor = c.pillTone === 'ok' ? '#10b981' : c.pillTone === 'warn' ? '#f59e0b' : '#ef4444';
                      const targetX = Number((4 + 0.95 * 68).toFixed(1));
                      return (
                        <svg width="76" height="34" viewBox="0 0 76 34" fill="none">
                          <text x="4" y="10" fontSize="8.5" fontWeight="600" fill="#64748b">齐套</text>
                          <text x="72" y="10" fontSize="9" fontWeight="700" fill={barColor} textAnchor="end">{pct.toFixed(0)}%</text>
                          <rect x="4" y="15" width="68" height="8" rx="4" fill="#e2e8f0" />
                          <rect x="4" y="15" width={Math.max(4, fillW)} height="8" rx="4" fill={barColor} />
                          <line x1={targetX} y1="13" x2={targetX} y2="25" stroke="#475569" strokeWidth="1.2" strokeDasharray="1.5 1.5" />
                          <text x="4" y="32" fontSize="7.5" fill="#94a3b8">0%</text>
                          <text x="72" y="32" fontSize="7.5" fill="#94a3b8" textAnchor="end">目标95%</text>
                        </svg>
                      );
                    })()}
                    {c.key === 'production' && (() => {
                      const top6 = lineBars.slice(0, 6);
                      const maxLoad = Math.max(105, ...top6.map((x) => x.load_pct));
                      const warnY = Number((29 - (85 / maxLoad) * 24).toFixed(1));
                      return (
                        <svg width="76" height="34" viewBox="0 0 76 34" fill="none">
                          <line x1="3" y1="29" x2="73" y2="29" stroke="#cbd5e1" strokeWidth="1" />
                          <line x1="3" y1={warnY} x2="73" y2={warnY} stroke="#f59e0b" strokeWidth="0.9" strokeDasharray="2 2" opacity="0.7" />
                          {top6.map((lb, bi) => {
                            const h = Math.max(4, Math.min(25, (lb.load_pct / maxLoad) * 24));
                            const barColor =
                              lb.load_pct > 100
                                ? '#ef4444'
                                : lb.load_pct >= 85
                                  ? '#f59e0b'
                                  : '#3b82f6';
                            return (
                              <rect
                                key={lb.line_code || bi}
                                x={5 + bi * 11.5}
                                y={Number((29 - h).toFixed(1))}
                                width="7.5"
                                height={Number(h.toFixed(1))}
                                rx="1.5"
                                fill={barColor}
                                opacity={bi === 0 ? 1 : 0.78}
                              />
                            );
                          })}
                        </svg>
                      );
                    })()}
                    {c.key === 'delivery' && (() => {
                      const targetAngle = Math.PI * (1 - Math.max(0, Math.min(1, (fillTargetPct || 95) / 100)));
                      const tx1 = Number((34 + 17 * Math.cos(targetAngle)).toFixed(1));
                      const ty1 = Number((30 - 17 * Math.sin(targetAngle)).toFixed(1));
                      const tx2 = Number((34 + 25 * Math.cos(targetAngle)).toFixed(1));
                      const ty2 = Number((30 - 25 * Math.sin(targetAngle)).toFixed(1));
                      return (
                        <svg width="68" height="38" viewBox="0 0 68 38" fill="none">
                          <path
                            d="M 12 30 A 22 22 0 0 1 56 30"
                            stroke="#e2e8f0"
                            strokeWidth="5.5"
                            strokeLinecap="round"
                          />
                          <path
                            d="M 12 30 A 22 22 0 0 1 56 30"
                            stroke={gaugeColor}
                            strokeWidth="5.5"
                            strokeLinecap="round"
                            strokeDasharray={`${gaugeDash} ${gaugeArcLen}`}
                          />
                          <line x1={tx1} y1={ty1} x2={tx2} y2={ty2} stroke="#475569" strokeWidth="1.5" strokeLinecap="round" />
                          <text x="34" y="29" fontSize="10" fontWeight="700" fill="#0f172a" textAnchor="middle">
                            {fillRate.toFixed(0)}%
                          </text>
                        </svg>
                      );
                    })()}
                    {c.key === 'prebuild' && (() => {
                      const rawGap = Math.max(0, Number(capacityGapUnits || 0));
                      const resolved = Math.max(0, Number(prebuildResolvedUnits || 0) + Number(altLineResolvedUnits || 0));
                      const ratio = rawGap > 0 ? Math.min(100, (resolved / rawGap) * 100) : 100;
                      const fillW = Number(((ratio / 100) * 68).toFixed(1));
                      const barColor = ratio >= 95 ? '#10b981' : ratio >= 50 ? '#0d9488' : '#f59e0b';
                      return (
                        <svg width="76" height="34" viewBox="0 0 76 34" fill="none">
                          <text x="4" y="10" fontSize="8.5" fontWeight="600" fill="#64748b">化解率</text>
                          <text x="72" y="10" fontSize="9" fontWeight="700" fill={barColor} textAnchor="end">{ratio.toFixed(0)}%</text>
                          <rect x="4" y="15" width="68" height="8" rx="4" fill="#e2e8f0" />
                          <rect x="4" y="15" width={Math.max(4, fillW)} height="8" rx="4" fill={barColor} />
                          <text x="4" y="32" fontSize="7.5" fill="#94a3b8">0%</text>
                          <text x="72" y="32" fontSize="7.5" fill="#94a3b8" textAnchor="end">全化解</text>
                        </svg>
                      );
                    })()}
                    {c.key === 'forecast_quality' && (() => {
                      const acc = Math.max(0, Math.min(100, Number(backtestAccuracyPct || 0)));
                      const fillW = Number(((acc / 100) * 68).toFixed(1));
                      const barColor = acc >= 90 ? '#10b981' : acc >= 80 ? '#f59e0b' : '#ef4444';
                      const targetX = Number((4 + 0.9 * 68).toFixed(1));
                      return (
                        <svg width="76" height="34" viewBox="0 0 76 34" fill="none">
                          <text x="4" y="10" fontSize="8.5" fontWeight="600" fill="#64748b">准确率</text>
                          <text x="72" y="10" fontSize="9" fontWeight="700" fill={barColor} textAnchor="end">{acc.toFixed(0)}%</text>
                          <rect x="4" y="15" width="68" height="8" rx="4" fill="#e2e8f0" />
                          <rect x="4" y="15" width={Math.max(4, fillW)} height="8" rx="4" fill={barColor} />
                          <line x1={targetX} y1="13" x2={targetX} y2="25" stroke="#475569" strokeWidth="1.2" strokeDasharray="1.5 1.5" />
                          <text x="4" y="32" fontSize="7.5" fill="#94a3b8">0%</text>
                          <text x="72" y="32" fontSize="7.5" fill="#94a3b8" textAnchor="end">目标90%</text>
                        </svg>
                      );
                    })()}
                  </div>
                </div>
                <div className="v3-kpi-subline">{c.subLine}</div>
                <div className="v3-kpi-foot">
                  <span className="v3-kpi-foot-tag">{c.footTag}</span>
                </div>
              </article>
            </RichHoverCard>
          </div>
          {activeKpiCards.length <= 4 && idx < activeKpiCards.length - 1 && (
            <div className="v3-kpi-arrow" aria-hidden="true">→</div>
          )}
        </Fragment>
      ))}
    </section>
  );
}
