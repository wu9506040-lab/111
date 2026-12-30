import { useState } from 'react';
import { fmtNum } from '../../api/client';
import type { ImpactNotice, ProofCheckItem } from './apsTypes';

interface ApsProofPackBannerProps {
  notice: ImpactNotice;
  onDismiss: () => void;
}

function checkToneStyle(sev: ProofCheckItem['severity']) {
  if (sev === 'fail') {
    return { bg: '#fef2f2', color: '#991b1b', border: '#fecaca', icon: '✕' };
  }
  if (sev === 'warn') {
    return { bg: '#fffbeb', color: '#92400e', border: '#fde68a', icon: '⚠' };
  }
  return { bg: '#ecfdf5', color: '#065f46', border: '#a7f3d0', icon: '✓' };
}

export function ApsProofPackBanner({ notice, onDismiss }: ApsProofPackBannerProps) {
  const [expanded, setExpanded] = useState(true);
  const pp = notice.proofPack;

  if (!pp) {
    return (
      <div className="banner banner-warn v3-impact-alert" data-impact-notice="1">
        <div>
          <strong>⚠ {notice.title}</strong>
          <div className="v3-impact-list">
            {notice.items.slice(0, 5).map((it) => (
              <span key={it.mo_id} className={`v3-impact-chip ${it.became_late ? 'is-late' : ''}`}>
                {it.mo_id} ({it.sku_name}): {it.detail}
              </span>
            ))}
          </div>
        </div>
        <button type="button" className="btn btn-xs" onClick={onDismiss}>知道了</button>
      </div>
    );
  }

  const kd = pp.before_after_diff.kpi_delta;
  const verdictBg =
    pp.verdict === 'feasible_verified'
      ? '#ecfdf5'
      : pp.verdict === 'feasible_with_risk'
        ? '#fffbeb'
        : '#fef2f2';
  const verdictColor =
    pp.verdict === 'feasible_verified'
      ? '#065f46'
      : pp.verdict === 'feasible_with_risk'
        ? '#92400e'
        : '#991b1b';
  const verdictBorder =
    pp.verdict === 'feasible_verified'
      ? '#a7f3d0'
      : pp.verdict === 'feasible_with_risk'
        ? '#fde68a'
        : '#fecaca';

  return (
    <div
      data-impact-notice="1"
      data-proof-pack-banner="1"
      style={{
        marginBottom: 10,
        borderRadius: 10,
        border: `1px solid ${verdictBorder}`,
        background: '#ffffff',
        boxShadow: '0 2px 8px rgba(15, 23, 42, 0.05)',
        overflow: 'hidden',
      }}
    >
      <div
        style={{
          display: 'flex',
          justifyContent: 'space-between',
          alignItems: 'flex-start',
          gap: 12,
          padding: '10px 14px',
          background: verdictBg,
          borderBottom: expanded ? `1px solid ${verdictBorder}` : 'none',
        }}
      >
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ display: 'flex', alignItems: 'center', flexWrap: 'wrap', gap: 8 }}>
            <span
              style={{
                display: 'inline-block',
                padding: '2px 8px',
                borderRadius: 999,
                fontSize: 11.5,
                fontWeight: 700,
                background: '#fff',
                color: verdictColor,
                border: `1px solid ${verdictBorder}`,
              }}
            >
              {pp.verdict_label}
            </span>
            <strong style={{ fontSize: 13.5, color: '#0f172a' }}>自证排产验算单 · {notice.title}</strong>
          </div>
          <div style={{ fontSize: 12.5, color: '#334155', marginTop: 4 }}>{pp.summary}</div>
        </div>
        <div style={{ display: 'flex', gap: 6, flexShrink: 0 }}>
          <button
            type="button"
            className="btn btn-xs"
            onClick={() => setExpanded((v) => !v)}
          >
            {expanded ? '收起验算明细' : '展开验算明细'}
          </button>
          <button type="button" className="btn btn-xs" onClick={onDismiss}>知道了</button>
        </div>
      </div>

      <div
        style={{
          display: 'grid',
          gridTemplateColumns: 'repeat(4, minmax(0, 1fr))',
          gap: 10,
          padding: '8px 14px',
          background: '#f8fafc',
          borderBottom: expanded ? '1px solid #e2e8f0' : 'none',
          fontSize: 12,
        }}
      >
        <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <span className="muted">OTD 准时率</span>
          <div className="tnum" style={{ fontWeight: 700, textAlign: 'left', color: kd.otd_delta < 0 ? '#b91c1c' : '#0f172a' }}>
            {kd.otd_before}% → {kd.otd_after}% ({kd.otd_delta >= 0 ? '+' : ''}{kd.otd_delta}%)
          </div>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <span className="muted">产线综合负荷</span>
          <div className="tnum" style={{ fontWeight: 700, textAlign: 'left', color: '#0f172a' }}>
            {kd.load_before}% → {kd.load_after}% ({kd.load_delta >= 0 ? '+' : ''}{kd.load_delta}%)
          </div>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <span className="muted">换线 / 清洗工时</span>
          <div className="tnum" style={{ fontWeight: 700, textAlign: 'left', color: '#0f172a' }}>
            {kd.setup_before}h → {kd.setup_after}h ({kd.setup_delta >= 0 ? '+' : ''}{kd.setup_delta}h)
          </div>
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 2 }}>
          <span className="muted">冻结区守卫</span>
          <div className="tnum" style={{ fontWeight: 700, textAlign: 'left', color: '#047857' }}>
            {pp.before_after_diff.unchanged_frozen_count} 单零扰动
          </div>
        </div>
      </div>

      {expanded && (
        <div style={{ padding: '10px 14px', display: 'grid', gridTemplateColumns: '1.1fr 1fr', gap: 12, fontSize: 12 }}>
          <div style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: 10 }}>
            <div style={{ fontWeight: 700, marginBottom: 6, color: '#0f172a' }}>
              ① 甘特变更因果账本（Before → After）
            </div>
            {pp.before_after_diff.inserted_mos.length > 0 && (
              <div style={{ marginBottom: 6 }}>
                {pp.before_after_diff.inserted_mos.map((im) => (
                  <div
                    key={im.mo_id}
                    style={{
                      padding: '4px 8px',
                      borderRadius: 6,
                      background: '#eff6ff',
                      color: '#1e3a8a',
                      marginBottom: 4,
                      display: 'flex',
                      justifyContent: 'space-between',
                      gap: 8,
                    }}
                  >
                    <span><b>新增</b> {im.mo_id} · {im.sku_name} ({fmtNum(im.plan_qty, 0)})</span>
                    <span className="tnum">{im.line_code} · {im.start_date}</span>
                  </div>
                ))}
              </div>
            )}
            {pp.before_after_diff.moved_mos.length === 0 ? (
              <div className="muted">本次变动未挤压任何现有工单排程位置。</div>
            ) : (
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                {pp.before_after_diff.moved_mos.slice(0, 6).map((m) => (
                  <div
                    key={m.mo_id}
                    style={{
                      padding: '3px 8px',
                      borderRadius: 6,
                      background: m.became_late ? '#fef2f2' : '#f8fafc',
                      color: m.became_late ? '#991b1b' : '#334155',
                      display: 'flex',
                      justifyContent: 'space-between',
                      gap: 8,
                    }}
                  >
                    <span>{m.mo_id} · {m.sku_name} ({m.reason})</span>
                    <span className="tnum">
                      {m.from_line} {m.from_start} → {m.to_line} {m.to_start}
                      {m.became_late ? ' · 延期风险' : ''}
                    </span>
                  </div>
                ))}
                {pp.before_after_diff.moved_mos.length > 6 && (
                  <div className="muted" style={{ fontSize: 11.5 }}>
                    另有 {pp.before_after_diff.moved_mos.length - 6} 张工单联动微调
                  </div>
                )}
              </div>
            )}
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
            <div style={{ border: '1px solid #e2e8f0', borderRadius: 8, padding: 10 }}>
              <div style={{ fontWeight: 700, marginBottom: 6, color: '#0f172a' }}>
                ② 硬约束机器验算证书（Feasibility Certificate）
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4 }}>
                {pp.feasibility_certificate.map((chk) => {
                  const st = checkToneStyle(chk.severity);
                  return (
                    <div
                      key={chk.code}
                      style={{
                        display: 'flex',
                        justifyContent: 'space-between',
                        gap: 8,
                        padding: '3px 8px',
                        borderRadius: 6,
                        background: st.bg,
                        border: `1px solid ${st.border}`,
                        color: st.color,
                      }}
                    >
                      <span style={{ fontWeight: 600, whiteSpace: 'nowrap' }}>{st.icon} {chk.label}</span>
                      <span style={{ textAlign: 'right' }}>{chk.detail}</span>
                    </div>
                  );
                })}
              </div>
            </div>

            <div style={{ border: '1px dashed #cbd5e1', borderRadius: 8, padding: '8px 10px', background: '#f8fafc', color: '#334155' }}>
              <div style={{ fontWeight: 700, marginBottom: 2 }}>③ 瓶颈影子价格</div>
              <div>{pp.shadow_price.explanation}</div>
              {pp.counterfactuals.length > 0 && (
                <div style={{ marginTop: 4, display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                  {pp.counterfactuals.slice(0, 3).map((cf) => (
                    <span
                      key={cf.option_id}
                      style={{
                        fontSize: 11,
                        padding: '2px 6px',
                        borderRadius: 4,
                        background: cf.selected ? '#dbeafe' : '#ffffff',
                        border: '1px solid #cbd5e1',
                        color: cf.selected ? '#1e40af' : '#475569',
                      }}
                    >
                      {cf.selected ? '● ' : ''}{cf.label} · ¥{fmtNum(cf.cost_impact_yuan, 0)}
                    </span>
                  ))}
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
