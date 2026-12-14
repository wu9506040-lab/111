import { useEffect, useState } from 'react';
import { apiGet } from '../../api/client';
import { useAppContext } from '../../store/AppContext';
import { ModalShell } from './ModalShell';

interface BriefingSection {
  title: string;
  bullets?: string[];
}

interface BriefingDecisionTopic {
  topic_no: string | number;
  title: string;
  owner: string;
  fact: string;
  recommendation: string;
}

interface SopBriefingData {
  title?: string;
  subtitle?: string;
  download_docx_url?: string;
  executive_summary?: string;
  sections?: BriefingSection[];
  decision_topics?: BriefingDecisionTopic[];
}

export function SopBriefingModal({ open, onClose, focusMonth = '2027-01' }: { open: boolean; onClose: () => void; focusMonth?: string }) {
  const { factory, pushToast } = useAppContext();
  const [data, setData] = useState<SopBriefingData | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (!open) return;
    setLoading(true);
    apiGet<SopBriefingData>('/sop/briefing', { factory, focus_month: focusMonth })
      .then(setData)
      .catch((e) => pushToast('err', e instanceof Error ? e.message : '生成简报失败'))
      .finally(() => setLoading(false));
  }, [open, factory, focusMonth, pushToast]);

  return (
    <ModalShell
      open={open}
      onClose={onClose}
      width={780}
      title={data?.title || '每周产销协同（S&OP）会前决策简报'}
      subtitle="全链路真实数据自动汇编 · 告别周四熬夜做汇报"
      headerActions={
        data?.download_docx_url ? (
          <a className="btn btn-sm btn-primary" href={data.download_docx_url} download>
            下载 Word (.docx)
          </a>
        ) : null
      }
    >
      {loading && <div className="empty-state">AI 正在汇编本周产销数据…</div>}
      {!loading && data && (
        <>
          <div className="banner banner-ok" style={{ marginBottom: 0 }}>
            <strong>一分钟高管摘要：</strong>
            {data.executive_summary}
          </div>
          {(data.sections || []).map((s: BriefingSection) => (
            <div key={s.title} style={{ padding: '11px 14px', borderRadius: 10, background: 'var(--surface-alt)', border: '1px solid var(--line)' }}>
              <div style={{ fontWeight: 700, fontSize: 13, color: 'var(--ink)', marginBottom: 6 }}>{s.title}</div>
              <ul style={{ margin: 0, paddingLeft: 18, fontSize: 12.5, lineHeight: 1.7, color: 'var(--ink-2)' }}>
                {(s.bullets || []).map((b: string, idx: number) => <li key={idx}>{b}</li>)}
              </ul>
            </div>
          ))}
          <div style={{ padding: '11px 14px', borderRadius: 10, background: 'var(--warn-soft)', border: '1px solid #fde68a' }}>
            <div style={{ fontWeight: 700, fontSize: 13, marginBottom: 8, color: '#92400e' }}>本次产销会待拍板议题清单</div>
            {(data.decision_topics || []).map((t: BriefingDecisionTopic) => (
              <div key={t.topic_no} style={{ fontSize: 12.5, marginBottom: 8 }}>
                <div>
                  <strong>{t.topic_no}. {t.title}</strong>{' '}
                  <span className="pill pill-neutral">{t.owner}</span>
                </div>
                <div style={{ color: 'var(--muted)' }}>事实：{t.fact}</div>
                <div style={{ color: 'var(--ok)' }}>建议：{t.recommendation}</div>
              </div>
            ))}
          </div>
        </>
      )}
    </ModalShell>
  );
}
