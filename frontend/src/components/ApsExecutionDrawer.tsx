import { useCallback, useEffect, useId, useState } from 'react';
import { isTopOverlay, lockBodyScroll, popOverlay, pushOverlay, unlockBodyScroll } from '../utils/overlayStack';
import { apiGet, apiPost, fmtNum } from '../api/client';
import { useAppContext, useUnitConfig } from '../store/AppContext';

interface RateCalibrationRow {
  line_code: string;
  line_name?: string;
  report_count?: number;
  configured_net_rate: number;
  actual_mes_rate: number;
  drift_pct: number;
  suggested_net_rate: number;
  needs_calibration?: boolean;
}

interface Props {
  open: boolean;
  onClose: () => void;
  onChanged?: () => void;
}

export default function ApsExecutionDrawer({ open, onClose, onChanged }: Props) {
  const { factory, pushToast, refreshAll } = useAppContext();
  const { rateUom } = useUnitConfig();
  const [rows, setRows] = useState<RateCalibrationRow[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [busyLine, setBusyLine] = useState('');
  const [replanning, setReplanning] = useState(false);

  const loadCalibrations = useCallback(() => {
    setLoading(true);
    setLoadError('');
    apiGet<{ rate_calibrations?: RateCalibrationRow[] }>(
      `/execution/overview?factory=${encodeURIComponent(factory || 'all')}`,
    )
      .then((res) => {
        setRows(res?.rate_calibrations || []);
      })
      .catch((err) => {
        setLoadError(err instanceof Error ? err.message : '加载产线节拍校准数据失败');
      })
      .finally(() => setLoading(false));
  }, [factory]);

  useEffect(() => {
    if (open) loadCalibrations();
  }, [open, loadCalibrations]);

  const overlayId = useId();
  useEffect(() => {
    if (!open) return;
    pushOverlay(overlayId);
    lockBodyScroll();
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape' && isTopOverlay(overlayId)) { e.preventDefault(); onClose(); } };
    window.addEventListener('keydown', onKey);
    return () => { window.removeEventListener('keydown', onKey); popOverlay(overlayId); unlockBodyScroll(); };
  }, [open, overlayId, onClose]);

  if (!open) return null;

  const handleApplyRate = async (row: RateCalibrationRow) => {
    setBusyLine(row.line_code);
    try {
      await apiPost('/execution/calibrate-rate', {
        line_code: row.line_code,
        new_net_rate: row.suggested_net_rate || row.actual_mes_rate,
        actor: 'APS计划员',
      });
      pushToast('ok', `已按 MES 实绩校准产线 ${row.line_code} 有效节拍为 ${fmtNum(row.suggested_net_rate, 1)} ${rateUom}`);
      loadCalibrations();
      refreshAll();
      onChanged?.();
    } catch (err) {
      pushToast('err', err instanceof Error ? err.message : '节拍校准失败');
    } finally {
      setBusyLine('');
    }
  };

  const handleRollingReplan = async () => {
    setReplanning(true);
    try {
      const res = await apiPost<{ message?: string; replanned_jobs?: number; status?: string }>(
        '/execution/rolling-replan',
        {},
      );
      pushToast('ok', res?.message || `已按最新实绩完成滚动重排（受影响工单 ${res?.replanned_jobs ?? 0} 张）`);
      refreshAll();
      onChanged?.();
      onClose();
    } catch (err) {
      pushToast('err', err instanceof Error ? err.message : '滚动重排失败');
    } finally {
      setReplanning(false);
    }
  };

  return (
    <div
      style={{
        position: 'fixed',
        inset: 0,
        zIndex: 'var(--z-drawer, 1000)',
        background: 'rgba(15, 23, 42, 0.35)',
        display: 'flex',
        justifyContent: 'flex-end',
      }}
      role="dialog"
      aria-modal="true"
      aria-label="执行闭环校准"
      onClick={onClose}
    >
      <div
        style={{
          width: 'min(540px, 94vw)',
          height: '100%',
          background: '#ffffff',
          boxShadow: '-8px 0 28px rgba(15, 23, 42, 0.16)',
          display: 'flex',
          flexDirection: 'column',
          overflow: 'hidden',
        }}
        onClick={(e) => e.stopPropagation()}
      >
        <div
          style={{
            padding: '16px 20px',
            borderBottom: '1px solid #e2e8f0',
            display: 'flex',
            justifyContent: 'space-between',
            alignItems: 'center',
          }}
        >
          <div>
            <h3 style={{ margin: 0, fontSize: 15.5, fontWeight: 700, color: '#0f172a' }}>
              执行闭环校准（MES 节拍反哺 + 滚动重排）
            </h3>
            <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
              基于车间报工实绩自动校准产线节拍并触发滚动重排。
            </div>
          </div>
          <button type="button" className="btn" onClick={onClose}>
            关闭
          </button>
        </div>

        <div style={{ flex: 1, overflowY: 'auto', padding: 20 }}>
          <div
            style={{
              padding: '12px 14px',
              borderRadius: 10,
              background: '#f0fdfa',
              border: '1px solid rgba(15, 118, 110, 0.25)',
              marginBottom: 16,
              display: 'flex',
              justifyContent: 'space-between',
              alignItems: 'center',
              gap: 12,
            }}
          >
            <div>
              <div style={{ fontSize: 13, fontWeight: 700, color: '#0f766e' }}>一键滚动重排 (Rolling Replan)</div>
              <div className="muted" style={{ fontSize: 11.5, marginTop: 2 }}>
                冻结已完工/在制工单，按最新校准节拍与物料到货窗重算后续甘特图。
              </div>
            </div>
            <button
              type="button"
              className="btn-primary"
              disabled={replanning}
              onClick={() => void handleRollingReplan()}
            >
              {replanning ? '重排中…' : '立即滚动重排'}
            </button>
          </div>

          <div style={{ fontSize: 13, fontWeight: 700, color: '#334155', marginBottom: 8 }}>
            产线实际节拍偏差校准 ({rateUom})
          </div>
          {loadError && <div className="alert-banner" style={{ marginBottom: 8 }}>{loadError} <button type="button" className="btn btn-xs" onClick={loadCalibrations}>重试</button></div>}
      {loading ? (
            <div className="muted" style={{ fontSize: 12.5 }}>正在加载 MES 节拍偏差数据…</div>
          ) : rows.length === 0 ? (
            <div className="muted" style={{ fontSize: 12.5, padding: 14, background: '#f8fafc', borderRadius: 8 }}>
              当前暂无产线节拍偏差记录，各产线运行在标准节拍容差范围内。
            </div>
          ) : (
            <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
              {rows.map((r) => {
                const isDrift = Math.abs(r.drift_pct) >= 5 || Boolean(r.needs_calibration);
                return (
                  <div
                    key={r.line_code}
                    style={{
                      padding: '12px 14px',
                      borderRadius: 8,
                      border: isDrift ? '1px solid #fdba74' : '1px solid #e2e8f0',
                      background: isDrift ? '#fff7ed' : '#f8fafc',
                      display: 'flex',
                      justifyContent: 'space-between',
                      alignItems: 'center',
                      gap: 10,
                    }}
                  >
                    <div>
                      <div style={{ fontSize: 13, fontWeight: 700, color: '#0f172a' }}>
                        {r.line_code} {r.line_name ? `· ${r.line_name}` : ''}
                      </div>
                      <div className="muted" style={{ fontSize: 12, marginTop: 3 }}>
                        设定：{fmtNum(r.configured_net_rate, 1)} → 实绩：{fmtNum(r.actual_mes_rate, 1)} {rateUom}
                        <span
                          style={{
                            marginLeft: 8,
                            fontWeight: 600,
                            color: r.drift_pct < 0 ? '#dc2626' : '#0f766e',
                          }}
                        >
                          ({r.drift_pct > 0 ? '+' : ''}{fmtNum(r.drift_pct, 1)}%)
                        </span>
                      </div>
                    </div>
                    <button
                      type="button"
                      className="btn"
                      style={{ fontSize: 12 }}
                      disabled={busyLine === r.line_code}
                      onClick={() => void handleApplyRate(r)}
                    >
                      {busyLine === r.line_code ? '校准中…' : `采用 ${fmtNum(r.suggested_net_rate, 1)}`}
                    </button>
                  </div>
                );
              })}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}
