import { useEffect, useState } from 'react';
import { apiGet, apiPost, fmtNum } from '../api/client';
import { useAppContext } from '../store/AppContext';
import { InfoTip } from './InfoTip';
import { WhyButton } from './WhiteBoxDrawer';

interface DecisionOption {
  option_id: string;
  label: string;
  tagline: string;
  suitability: string;
  is_active: boolean;
  actions_summary: string[];
  metrics: {
    otd_pct: number;
    otd_delta: number;
    load_pct: number;
    setup_hours: number;
    overtime_cost: number;
    cost_delta: number;
    overflow_jobs: number;
    shortage_jobs: number;
  };
  tradeoffs: {
    pros: string[];
    cons: string[];
  };
}

interface DecisionOptionsPayload {
  situation_summary: string;
  current_metrics: {
    strategy: string;
    otd_pct: number;
    load_pct: number;
    setup_hours: number;
    overtime_cost: number;
    overflow_jobs: number;
    shortage_jobs: number;
  };
  options: DecisionOption[];
}

/**
 * 主线多方案选择面板：
 * 没有唯一标准答案，系统基于当前真实订单、产能和物料实算 3 套各有侧重的合理方案，
 * 由用户结合当下经营处境自主拍板，选中即在主线生效，并支持一键撤销回滚。
 */
export default function DecisionOptionsPanel({
  onExplainSchedule,
  onOpenSandbox,
}: {
  onExplainSchedule?: () => void;
  onOpenSandbox?: () => void;
}) {
  const { factory, version, refreshTick, refreshAll, pushToast, canAct, currentUser } = useAppContext();
  const canApply = canAct(['管理层', '排程主管']);
  const [data, setData] = useState<DecisionOptionsPayload | null>(null);
  const [loading, setLoading] = useState(false);
  const [applyingId, setApplyingId] = useState<string | null>(null);
  const [lastApplied, setLastApplied] = useState<{ label: string; snapshot_id: string; summary: string } | null>(null);
  const [rollingBack, setRollingBack] = useState(false);

  useEffect(() => {
    let alive = true;
    setLoading(true);
    apiGet<DecisionOptionsPayload>('/cockpit/decision-options', {
      factory,
      version: version || undefined,
    })
      .then((res) => {
        if (alive) setData(res);
      })
      .catch(() => {})
      .finally(() => {
        if (alive) setLoading(false);
      });
    return () => {
      alive = false;
    };
  }, [factory, version, refreshTick]);

  const handleApply = async (opt: DecisionOption) => {
    setApplyingId(opt.option_id);
    try {
      const res = await apiPost<{ option_id: string; label: string; snapshot_id: string; summary: string }>(
        '/cockpit/decision-options/apply',
        {
          option_id: opt.option_id,
          factory,
          actor: currentUser.display_name || currentUser.role || '管理层',
        }
      );
      setLastApplied({ label: res.label, snapshot_id: res.snapshot_id, summary: res.summary });
      pushToast('ok', res.summary);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setApplyingId(null);
    }
  };

  const handleRollback = async () => {
    if (!lastApplied) return;
    setRollingBack(true);
    try {
      await apiPost(`/ops/snapshots/${lastApplied.snapshot_id}/rollback`, {
        actor: currentUser.display_name || '管理层',
      });
      pushToast('ok', `已撤销「${lastApplied.label}」，恢复至切换前排程`);
      setLastApplied(null);
      refreshAll();
    } catch (e) {
      pushToast('err', (e as Error).message);
    } finally {
      setRollingBack(false);
    }
  };

  if (loading && !data) {
    return (
      <div className="card" style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 12.5, color: 'var(--muted)' }}>正在基于实时产能与订单测算多套可选方案…</div>
      </div>
    );
  }
  if (!data) return null;

  return (
    <div className="card" style={{ marginBottom: 16 }}>
      <div className="card-head">
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <h3 className="card-title" style={{ display: 'inline-flex', alignItems: 'center' }}>
            排产与应对方案选择
            <InfoTip text="经营管理没有唯一标准答案，系统已用真实产能与约束实算出 3 套不同侧重点的方案，您可以直接选用最适合当下局面的那一套，并随时一键撤销。" />
          </h3>
          {onExplainSchedule && <WhyButton onClick={onExplainSchedule} label="为什么这样排" />}
        </div>
        {onOpenSandbox && (
          <button className="btn btn-sm btn-soft" onClick={onOpenSandbox}>
            进入自由推演分支 →
          </button>
        )}
      </div>

      <div
        style={{
          fontSize: 12.5,
          color: 'var(--muted)',
          marginBottom: 12,
          padding: '8px 12px',
          background: '#f8fafc',
          borderRadius: 8,
          border: '1px solid var(--line-soft)',
          lineHeight: 1.55,
        }}
      >
        {data.situation_summary}
      </div>

      {lastApplied && (
        <div
          style={{
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
            gap: 10,
            padding: '9px 12px',
            marginBottom: 12,
            borderRadius: 9,
            background: '#f0fdf4',
            border: '1px solid #bbf7d0',
            fontSize: 12.5,
            color: '#166534',
          }}
        >
          <span>✓ {lastApplied.summary}</span>
          <button className="btn btn-sm" disabled={rollingBack} onClick={() => void handleRollback()}>
            {rollingBack ? '撤销中…' : '一键撤销回滚'}
          </button>
        </div>
      )}

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3, minmax(0, 1fr))', gap: 12 }}>
        {data.options.map((opt) => {
          const m = opt.metrics;
          const isBusy = applyingId === opt.option_id;
          return (
            <div
              key={opt.option_id}
              style={{
                border: opt.is_active ? '1.5px solid #2563eb' : '1px solid var(--line-soft)',
                borderRadius: 12,
                padding: '14px 15px',
                background: opt.is_active ? '#fafcff' : '#ffffff',
                display: 'flex',
                flexDirection: 'column',
                justifyContent: 'space-between',
                gap: 10,
              }}
            >
              <div>
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 6 }}>
                  <span style={{ fontSize: 15, fontWeight: 700, color: 'var(--ink)' }}>{opt.label}</span>
                  {opt.is_active && <span className="pill pill-brand">当前生效</span>}
                </div>
                <div style={{ fontSize: 12, color: 'var(--muted)', marginTop: 3 }}>{opt.tagline}</div>

                {/* 3 个核心实算指标 */}
                <div
                  style={{
                    display: 'grid',
                    gridTemplateColumns: 'repeat(3, minmax(0, 1fr))',
                    gap: 6,
                    marginTop: 10,
                    padding: '8px 8px',
                    borderRadius: 9,
                    background: '#f8fafc',
                    border: '1px solid var(--line-soft)',
                  }}
                >
                  <div>
                    <div style={{ fontSize: 10.5, color: 'var(--faint)' }}>订单准时率</div>
                    <div className="tnum" style={{ fontSize: 14.5, fontWeight: 700, color: 'var(--ink)' }}>
                      {m.otd_pct}%
                    </div>
                    {Math.abs(m.otd_delta) >= 0.1 && (
                      <div
                        className="tnum"
                        style={{
                          fontSize: 10.5,
                          fontWeight: 600,
                          color: m.otd_delta > 0 ? '#15803d' : '#b91c1c',
                        }}
                      >
                        {m.otd_delta > 0 ? '+' : ''}
                        {m.otd_delta}%
                      </div>
                    )}
                  </div>
                  <div>
                    <div style={{ fontSize: 10.5, color: 'var(--faint)' }}>加班成本</div>
                    <div className="tnum" style={{ fontSize: 14.5, fontWeight: 700, color: 'var(--ink)' }}>
                      ¥{fmtNum(m.overtime_cost, 0)}
                    </div>
                    <div className="tnum" style={{ fontSize: 10.5, color: 'var(--faint)' }}>
                      负荷 {m.load_pct}%
                    </div>
                  </div>
                  <div>
                    <div style={{ fontSize: 10.5, color: 'var(--faint)' }}>换线耗时</div>
                    <div className="tnum" style={{ fontSize: 14.5, fontWeight: 700, color: 'var(--ink)' }}>
                      {m.setup_hours}h
                    </div>
                    <div className="tnum" style={{ fontSize: 10.5, color: m.overflow_jobs > 0 ? '#b91c1c' : 'var(--faint)' }}>
                      {m.overflow_jobs > 0 ? `溢出 ${m.overflow_jobs} 单` : '无溢出单'}
                    </div>
                  </div>
                </div>

                {/* 利弊取舍 */}
                <div style={{ marginTop: 10, display: 'flex', flexDirection: 'column', gap: 4, fontSize: 12 }}>
                  {opt.tradeoffs.pros.slice(0, 2).map((p, i) => (
                    <div key={i} style={{ color: '#166534' }}>
                      ✓ {p}
                    </div>
                  ))}
                  {opt.tradeoffs.cons.slice(0, 2).map((c, i) => (
                    <div key={i} style={{ color: '#92400e' }}>
                      · {c}
                    </div>
                  ))}
                </div>

                <div style={{ fontSize: 11.5, color: 'var(--faint)', marginTop: 8, lineHeight: 1.5 }}>
                  适用：{opt.suitability}
                </div>
              </div>

              <button
                className={`btn btn-sm ${opt.is_active ? '' : 'btn-primary'}`}
                style={{ width: '100%', justifyContent: 'center' }}
                disabled={!canApply || opt.is_active || applyingId !== null}
                onClick={() => void handleApply(opt)}
              >
                {isBusy ? '正在切入主线…' : opt.is_active ? '当前已采用此方案' : `采用「${opt.label}」`}
              </button>
            </div>
          );
        })}
      </div>
    </div>
  );
}
