import { ReactNode } from 'react';

export interface AsyncStateProps {
  loading: boolean;
  error?: string | null;
  empty?: boolean;
  emptyText?: string;
  onRetry?: () => void;
  skeletonRows?: number;
  minHeight?: number;
  children: ReactNode;
}

/**
 * Unified Async Loading Skeleton / Explicit Error Retry / Empty State wrapper (Wave 65 / #117).
 * Prevents silent `.catch(() => null)` from masquerading network failures as empty data.
 */
export function AsyncState({
  loading,
  error,
  empty = false,
  emptyText = '暂无符合条件的数据',
  onRetry,
  skeletonRows = 4,
  minHeight = 140,
  children,
}: AsyncStateProps) {
  if (loading) {
    return (
      <div
        className="async-state-skeleton"
        role="status"
        aria-busy="true"
        aria-label="正在加载数据"
        style={{ minHeight, display: 'flex', flexDirection: 'column', gap: 10, padding: '12px 4px' }}
      >
        {Array.from({ length: skeletonRows }).map((_, idx) => (
          <div
            key={idx}
            className="skeleton-box"
            style={{
              height: idx === 0 ? 22 : 16,
              width: idx % 3 === 0 ? '96%' : idx % 3 === 1 ? '84%' : '72%',
              borderRadius: 6,
            }}
          />
        ))}
      </div>
    );
  }

  if (error) {
    return (
      <div
        className="async-state-error"
        role="alert"
        style={{
          minHeight,
          display: 'flex',
          flexDirection: 'column',
          alignItems: 'center',
          justifyContent: 'center',
          gap: 10,
          padding: 18,
          borderRadius: 8,
          background: '#fef2f2',
          border: '1px solid #fecaca',
          color: '#991b1b',
          textAlign: 'center',
        }}
      >
        <div style={{ fontWeight: 700, fontSize: 13 }}>数据加载失败</div>
        <div style={{ fontSize: 12, color: '#b91c1c', maxWidth: 420 }}>{error}</div>
        {onRetry && (
          <button type="button" className="btn btn-sm btn-secondary" onClick={onRetry}>
            重新加载
          </button>
        )}
      </div>
    );
  }

  if (empty) {
    return (
      <div
        className="async-state-empty"
        style={{
          minHeight,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          color: '#64748b',
          fontSize: 12.5,
          padding: 18,
        }}
      >
        {emptyText}
      </div>
    );
  }

  return <>{children}</>;
}
