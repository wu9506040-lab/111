import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiGet } from '../api/client';
import { SlideDrawer } from './SlideDrawer';

export type WhiteBoxTarget =
  | {
      kind: 'forecast';
      skuId?: string;
      category?: string;
      weekStart?: string;
      version?: string;
      factory?: string;
    }
  | {
      kind: 'schedule';
      moId?: string;
      lineCode?: string;
      factory?: string;
    };

interface ExplainPayload {
  kind: string;
  title: string;
  summary: string;
  breakdown: { step: string; value: string; note: string }[];
  events: { label: string; type: string; delta_qty: number; weeks: number }[];
  drivers: string[];
  cleaning_evidence: string[];
  applied_rules: { name: string; detail: string }[];
  deep_links: { label: string; route: string }[];
}

/** 极轻的白盒追溯触发按钮：表层不喧宾夺主，点击即展开完整因果链。 */
export function WhyButton({
  onClick,
  label = '为什么',
  title = '查看白盒计算依据与后台数据追溯',
}: {
  onClick: () => void;
  label?: string;
  title?: string;
}) {
  return (
    <button
      type="button"
      onClick={(e) => {
        e.stopPropagation();
        onClick();
      }}
      title={title}
      style={{
        display: 'inline-flex',
        alignItems: 'center',
        gap: 3,
        padding: '2px 8px',
        fontSize: 11.5,
        fontWeight: 600,
        color: '#2563eb',
        background: '#eff6ff',
        border: '1px solid #dbeafe',
        borderRadius: 999,
        cursor: 'pointer',
        lineHeight: '16px',
        transition: 'all 0.15s ease',
      }}
    >
      <span>?</span>
      <span>{label}</span>
    </button>
  );
}

/** 全站统一的白盒归因右侧抽屉：点击任何核心结果即可看清“怎么算的、清洗了什么、用了什么规则”。 */
export function WhiteBoxDrawer({
  open,
  target,
  onClose,
}: {
  open: boolean;
  target: WhiteBoxTarget | null;
  onClose: () => void;
}) {
  const navigate = useNavigate();
  const [data, setData] = useState<ExplainPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!open || !target) return;
    let alive = true;
    setLoading(true);
    setError('');
    const req =
      target.kind === 'forecast'
        ? apiGet<ExplainPayload>('/explain/forecast', {
            sku_id: target.skuId || undefined,
            category: target.category || undefined,
            week_start: target.weekStart || undefined,
            version: target.version || undefined,
            factory: target.factory || 'all',
          })
        : apiGet<ExplainPayload>('/explain/schedule', {
            mo_id: target.moId || undefined,
            line_code: target.lineCode || undefined,
            factory: target.factory || 'all',
          });

    req
      .then((res) => {
        if (alive) setData(res);
      })
      .catch((e) => {
        if (alive) setError((e as Error).message || '归因数据加载失败');
      })
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [open, target]);

  return (
    <SlideDrawer
      open={open}
      onClose={onClose}
      width={500}
      title={data?.title || '白盒计算依据'}
      subtitle="数据来源、计算拆解与后台自动化处理全透明可追溯"
    >
      {loading && <div className="empty-state">正在追溯底层数据与规则…</div>}
      {!loading && error && (
        <div className="card" style={{ borderColor: '#fecaca', background: '#fef2f2', color: '#991b1b', fontSize: 12.5 }}>
          {error}
        </div>
      )}
      {!loading && data && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          {/* 核心人话结论 */}
          <div
            style={{
              padding: '12px 14px',
              background: '#f8fafc',
              border: '1px solid #e2e8f0',
              borderLeft: '3px solid #2563eb',
              borderRadius: 10,
              fontSize: 13,
              lineHeight: 1.65,
              color: 'var(--ink)',
            }}
          >
            {data.summary}
          </div>

          {/* 组成拆解 */}
          <div>
            <div style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)', marginBottom: 8 }}>一、结果拆解</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8 }}>
              {data.breakdown.map((b, idx) => (
                <div
                  key={idx}
                  style={{
                    padding: '10px 12px',
                    borderRadius: 10,
                    border: '1px solid var(--line-soft)',
                    background: '#fff',
                  }}
                >
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                    <span style={{ fontSize: 12.5, fontWeight: 600, color: 'var(--muted)' }}>{b.step}</span>
                    <span className="tnum" style={{ fontSize: 13.5, fontWeight: 700, color: 'var(--ink)' }}>
                      {b.value}
                    </span>
                  </div>
                  <div style={{ fontSize: 11.5, color: 'var(--faint)', marginTop: 3 }}>{b.note}</div>
                </div>
              ))}
            </div>
          </div>

          {/* 已叠加业务事件 */}
          {data.events.length > 0 && (
            <div>
              <div style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)', marginBottom: 8 }}>
                二、已计入的业务事件（{data.events.length} 项）
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {data.events.map((ev, idx) => (
                  <div
                    key={idx}
                    style={{
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      padding: '8px 12px',
                      borderRadius: 8,
                      background: '#fafbff',
                      border: '1px solid var(--line-soft)',
                      fontSize: 12,
                    }}
                  >
                    <div>
                      <span className="pill pill-brand" style={{ marginRight: 6 }}>
                        {ev.type}
                      </span>
                      <span style={{ color: 'var(--ink)' }}>{ev.label}</span>
                    </div>
                    <span
                      className="tnum"
                      style={{ fontWeight: 700, color: ev.delta_qty >= 0 ? '#15803d' : '#b91c1c', whiteSpace: 'nowrap' }}
                    >
                      {ev.delta_qty >= 0 ? '+' : ''}
                      {ev.delta_qty.toLocaleString('zh-CN')} 件
                    </span>
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* 驱动因子 / 排产约束原因 */}
          {data.drivers.length > 0 && (
            <div>
              <div style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)', marginBottom: 8 }}>
                关键影响因素与逻辑依据
              </div>
              <ul style={{ margin: 0, paddingLeft: 18, display: 'flex', flexDirection: 'column', gap: 6, fontSize: 12.5, color: 'var(--ink)', lineHeight: 1.6 }}>
                {data.drivers.map((d, i) => (
                  <li key={i}>{d}</li>
                ))}
              </ul>
            </div>
          )}

          {/* 幕后数据清洗与齐套证据 */}
          {data.cleaning_evidence.length > 0 && (
            <div
              style={{
                padding: '10px 12px',
                borderRadius: 10,
                background: '#f0fdf4',
                border: '1px solid #bbf7d0',
              }}
            >
              <div style={{ fontSize: 12, fontWeight: 700, color: '#166534', marginBottom: 4 }}>
                后台数据质量与齐套核验
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12, color: '#14532d', lineHeight: 1.55 }}>
                {data.cleaning_evidence.map((c, i) => (
                  <div key={i}>• {c}</div>
                ))}
              </div>
            </div>
          )}

          {/* 生效业务规则 */}
          {data.applied_rules.length > 0 && (
            <div>
              <div style={{ fontSize: 12.5, fontWeight: 700, color: 'var(--ink)', marginBottom: 8 }}>
                当前生效的企业约束与规则
              </div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                {data.applied_rules.map((r, i) => (
                  <div
                    key={i}
                    style={{
                      padding: '8px 10px',
                      borderRadius: 8,
                      border: '1px solid var(--line-soft)',
                      fontSize: 12,
                      background: '#fff',
                    }}
                  >
                    <div style={{ fontWeight: 600, color: 'var(--ink)' }}>{r.name}</div>
                    {r.detail && <div style={{ fontSize: 11.5, color: 'var(--muted)', marginTop: 2 }}>{r.detail}</div>}
                  </div>
                ))}
              </div>
            </div>
          )}

          {/* 快捷深钻入口 */}
          {data.deep_links.length > 0 && (
            <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap', paddingTop: 6, borderTop: '1px solid var(--line-soft)' }}>
              {data.deep_links.map((lk, i) => (
                <button
                  key={i}
                  className="btn btn-sm"
                  onClick={() => {
                    onClose();
                    navigate(lk.route);
                  }}
                >
                  {lk.label} →
                </button>
              ))}
            </div>
          )}
        </div>
      )}
    </SlideDrawer>
  );
}
