import { useEffect, useState } from 'react';
import { apiGet, apiPost } from '../api/client';
import { useAppContext } from '../store/AppContext';

interface ConnectorRow {
  connector_id: string;
  name: string;
  system_type: string;
  direction: string;
  last_status: string;
  last_sync_at: string;
}

interface OutboxRow {
  outbox_id: string;
  connector_id: string;
  idempotency_key: string;
  status: string;
  retry_count: number;
  last_error: string;
  created_at: string;
}

interface DashboardData {
  connectors: ConnectorRow[];
  outbox_summary: { pending: number; delivered: number; dead_letter: number };
  outbox_items: OutboxRow[];
}

export default function ConnectorsOutboxPanel() {
  const { pushToast } = useAppContext();
  const [data, setData] = useState<DashboardData | null>(null);
  const [dispatching, setDispatching] = useState(false);
  const [replayingId, setReplayingId] = useState('');

  const load = () => {
    apiGet<DashboardData>('/connectors/dashboard')
      .then((res) => setData(res || null))
      .catch(() => setData(null));
  };

  useEffect(() => {
    load();
  }, []);

  if (!data) return null;

  const handleDispatch = async () => {
    setDispatching(true);
    try {
      const res = await apiPost<{ delivered: number; processed: number }>('/connectors/outbox/dispatch', {
        sandbox_mode: true,
        limit: 10,
      });
      pushToast('ok', `Outbox 沙箱投递完成：成功 ${res?.delivered ?? 0} / 处理 ${res?.processed ?? 0} 条`);
      load();
    } catch (err) {
      pushToast('err', err instanceof Error ? err.message : 'Outbox 投递失败');
    } finally {
      setDispatching(false);
    }
  };

  const handleReplay = async (oid: string) => {
    setReplayingId(oid);
    try {
      await apiPost(`/connectors/outbox/${encodeURIComponent(oid)}/replay`, {});
      pushToast('ok', `已将死信事件 ${oid} 重新入队待投递`);
      load();
    } catch (err) {
      pushToast('err', err instanceof Error ? err.message : '死信重放失败');
    } finally {
      setReplayingId('');
    }
  };

  return (
    <section className="card" style={{ padding: 16, marginBottom: 16 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 10, flexWrap: 'wrap', marginBottom: 12 }}>
        <div>
          <h3 style={{ margin: 0, fontSize: 15, fontWeight: 700, color: '#0f172a' }}>
            ERP / MES 双向连接器与 Outbox 幂等投递监控
          </h3>
          <div className="muted" style={{ fontSize: 12, marginTop: 2 }}>
            DRP 下发与 APS 锁单自动写入 Outbox 队列，携带幂等键可靠投递，断网失败自动指数退避并支持死信重放。
          </div>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
          <span className="pill" style={{ fontSize: 11 }}>待投递 {data.outbox_summary.pending}</span>
          <span className="pill ok" style={{ fontSize: 11 }}>已送达 {data.outbox_summary.delivered}</span>
          <span className={`pill ${data.outbox_summary.dead_letter > 0 ? 'danger' : ''}`} style={{ fontSize: 11 }}>
            死信 {data.outbox_summary.dead_letter}
          </span>
          <button type="button" className="btn-primary" disabled={dispatching} onClick={() => void handleDispatch()}>
            {dispatching ? '投递中…' : '立即触发 Outbox 投递'}
          </button>
        </div>
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 10, marginBottom: 12 }}>
        {data.connectors.map((c) => (
          <div key={c.connector_id} style={{ padding: '10px 12px', borderRadius: 8, border: '1px solid #e2e8f0', background: '#f8fafc' }}>
            <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
              <strong style={{ fontSize: 13 }}>{c.name}</strong>
              <span className="pill ok" style={{ fontSize: 10.5 }}>{c.system_type} · {c.direction}</span>
            </div>
            <div className="muted" style={{ fontSize: 11.5, marginTop: 4 }}>
              最近状态：{c.last_status || '就绪'} {c.last_sync_at ? `(${c.last_sync_at.slice(0, 16)})` : ''}
            </div>
          </div>
        ))}
      </div>

      {data.outbox_items.length > 0 && (
        <table className="tbl" style={{ fontSize: 12 }}>
          <thead>
            <tr>
              <th>Outbox ID</th>
              <th>连接器</th>
              <th>幂等键</th>
              <th>状态</th>
              <th>重试次数</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            {data.outbox_items.slice(0, 8).map((o) => (
              <tr key={o.outbox_id}>
                <td>{o.outbox_id}</td>
                <td>{o.connector_id}</td>
                <td style={{ fontFamily: 'monospace', fontSize: 11.5 }}>{o.idempotency_key}</td>
                <td>
                  <span className={`pill ${o.status === 'delivered' ? 'ok' : o.status === 'dead_letter' ? 'danger' : 'warn'}`} style={{ fontSize: 10.5 }}>
                    {o.status === 'delivered' ? '已投递' : o.status === 'dead_letter' ? '死信待重试' : o.status === 'pending' ? '待投递' : o.status}
                  </span>
                </td>
                <td>{o.retry_count}</td>
                <td>
                  {o.status !== 'delivered' && (
                    <button
                      type="button"
                      className="btn"
                      style={{ fontSize: 11 }}
                      disabled={replayingId === o.outbox_id}
                      onClick={() => void handleReplay(o.outbox_id)}
                    >
                      {replayingId === o.outbox_id ? '重放中…' : '重放'}
                    </button>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </section>
  );
}
