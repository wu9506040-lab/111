import { useEffect, useState } from 'react';
import { apiGet, apiPost } from '../../api/client';
import { useAppContext } from '../../store/AppContext';

const FIX_ROLES = ['管理层', '计划主管', '排程主管', '需求计划员'];

interface AuditFixAction {
  download?: boolean;
  endpoint: string;
  payload?: Record<string, unknown>;
}

interface AuditBucket {
  bucket_id: string;
  name: string;
  owner_dept: string;
  share_pct: number;
  evidence: string;
  fix_action?: AuditFixAction | null;
  fix_label?: string;
}

interface RootCauseAuditData {
  headline: string;
  buckets?: AuditBucket[];
}

export function RootCauseAuditCard() {
  const { factory, refreshTick, pushToast, refreshAll, canAct, roleDenyReason } = useAppContext();
  const [audit, setAudit] = useState<RootCauseAuditData | null>(null);
  const [fixing, setFixing] = useState('');

  useEffect(() => {
    apiGet<RootCauseAuditData>('/ops/root-cause-audit', { factory }).then(setAudit).catch(() => {});
  }, [factory, refreshTick]);

  if (!audit) return null;

  const allowed = canAct(FIX_ROLES);
  const denyTip = roleDenyReason(FIX_ROLES);

  return (
    <div className="card">
      <div className="card-head">
        <div>
          <h3 className="card-title">计划失真体检官</h3>
          <div className="card-sub">{audit.headline}</div>
        </div>
        <span className="pill pill-brand">全链路根因拆账</span>
      </div>
      <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
        {(audit.buckets || []).map((b: AuditBucket) => (
          <div key={b.bucket_id} style={{ padding: '9px 11px', borderRadius: 9, background: 'var(--surface-alt)', border: '1px solid var(--line)' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 5 }}>
              <div style={{ fontWeight: 700, fontSize: 12.5, color: 'var(--ink)', display: 'flex', alignItems: 'center', gap: 6 }}>
                <span>{b.name}</span>
                <span className="pill pill-neutral">{b.owner_dept}</span>
              </div>
              <span className="tnum" style={{ fontWeight: 800, color: 'var(--brand)', fontSize: 13 }}>{b.share_pct}%</span>
            </div>
            <div style={{ height: 6, borderRadius: 99, background: '#e2e8f0', overflow: 'hidden', marginBottom: 6 }}>
              <div style={{ width: `${Math.min(100, b.share_pct)}%`, height: '100%', background: 'var(--brand)', transition: 'width 260ms ease' }} />
            </div>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
              <span style={{ fontSize: 11.5, color: 'var(--muted)', flex: 1 }}>{b.evidence}</span>
              {b.fix_action && (
                b.fix_action.download ? (
                  <a className="btn btn-sm btn-soft" href={`/api/v1${b.fix_action.endpoint}`} download>
                    {b.fix_label || '下载处置清单'}
                  </a>
                ) : (
                  <button
                    className="btn btn-sm btn-soft"
                    disabled={!allowed || fixing === b.bucket_id}
                    title={denyTip || `点击立即执行：${b.fix_label || '修复'}`}
                    onClick={async () => {
                      const fixAction = b.fix_action;
                      if (!fixAction) return;
                      setFixing(b.bucket_id);
                      try {
                        await apiPost(fixAction.endpoint, fixAction.payload || {});
                        pushToast('ok', `已执行修复：${b.fix_label || '修复动作'}，体检结果正在刷新`);
                        refreshAll();
                      } catch (e) {
                        pushToast('err', e instanceof Error ? e.message : '修复失败');
                      } finally {
                        setFixing('');
                      }
                    }}
                  >
                    {fixing === b.bucket_id ? '执行中…' : (b.fix_label || '执行修复')}
                  </button>
                )
              )}
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}
