import { useCallback, useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiGet, apiPost } from '../api/client';
import type { FeatureRegistryItem, FeatureRegistryPayload } from './FeatureRegistryPanel';

interface ActiveFeaturesStripProps {
  domain: 'aps_constraint' | 'demand_feature';
  onUpdated?: () => void;
}

const MODE_COLORS: Record<string, { bg: string; fg: string; border: string }> = {
  hard: { bg: '#fef2f2', fg: '#b91c1c', border: '#fecaca' },
  soft: { bg: '#eff6ff', fg: '#1d4ed8', border: '#bfdbfe' },
  active: { bg: '#ecfdf5', fg: '#047857', border: '#a7f3d0' },
  monitor: { bg: '#fffbeb', fg: '#b45309', border: '#fde68a' },
  off: { bg: '#f8fafc', fg: '#94a3b8', border: '#e2e8f0' },
};

export default function ActiveFeaturesStrip({ domain, onUpdated }: ActiveFeaturesStripProps) {
  const navigate = useNavigate();
  const [items, setItems] = useState<FeatureRegistryItem[]>([]);
  const [modeLabels, setModeLabels] = useState<Record<string, string>>({});
  const [openKey, setOpenKey] = useState<string>('');
  const [busyKey, setBusyKey] = useState<string>('');
  const [loadErr, setLoadErr] = useState(false);

  const load = useCallback(async () => {
    try {
      setLoadErr(false);
      const res = await apiGet<FeatureRegistryPayload>('/features/registry');
      setItems((res.features || []).filter((f) => f.domain === domain));
      setModeLabels(res.mode_labels || {});
    } catch {
      setLoadErr(true);
    }
  }, [domain]);

  useEffect(() => {
    void load();
  }, [load]);

  const handleSetMode = async (featureKey: string, mode: string) => {
    setBusyKey(featureKey);
    try {
      const next = await apiPost<FeatureRegistryPayload>('/features/update', {
        feature_key: featureKey,
        enabled: mode !== 'off',
        mode,
      });
      setItems((next.features || []).filter((f) => f.domain === domain));
      setOpenKey('');
      onUpdated?.();
    } finally {
      setBusyKey('');
    }
  };

  if (loadErr) return <div className="v3-feature-strip" style={{ padding: '4px 10px', fontSize: 11.5, color: '#b91c1c' }}>事件特征加载失败 <button type="button" className="btn btn-xs btn-ghost" onClick={() => void load()}>重试</button></div>;
  if (items.length === 0) return null;

  const label = domain === 'aps_constraint' ? '排产特征' : '事件特征';

  return (
    <div
      data-feature-strip={domain}
      style={{
        display: 'flex',
        alignItems: 'center',
        flexWrap: 'wrap',
        gap: 6,
        padding: '4px 10px',
        background: '#f8fafc',
        border: '1px solid #e2e8f0',
        borderRadius: 8,
        fontSize: 11.5,
        marginBottom: 6,
      }}
    >
      <span style={{ fontWeight: 700, color: '#475569', whiteSpace: 'nowrap' }}>{label}：</span>
      {items.map((item) => {
        const c = MODE_COLORS[item.effective_mode] || MODE_COLORS.off;
        const isOpen = openKey === item.feature_key;
        const isBusy = busyKey === item.feature_key;
        return (
          <div key={item.feature_key} style={{ position: 'relative', display: 'inline-block' }}>
            <button
              type="button"
              disabled={isBusy}
              onClick={() => setOpenKey(isOpen ? '' : item.feature_key)}
              title={`${item.description}（${item.impact_summary}）`}
              style={{
                display: 'inline-flex',
                alignItems: 'center',
                gap: 4,
                padding: '2px 8px',
                borderRadius: 999,
                border: `1px solid ${c.border}`,
                background: c.bg,
                color: c.fg,
                fontSize: 11.5,
                fontWeight: 600,
                cursor: 'pointer',
                textDecoration: item.effective_mode === 'off' ? 'line-through' : 'none',
                opacity: isBusy ? 0.6 : 1,
              }}
            >
              <span>{item.name.replace(/约束$|事件$|特征$/, '')}</span>
              <span style={{ opacity: 0.78, fontWeight: 500 }}>· {item.mode_label}</span>
            </button>
            {isOpen && (
              <div
                style={{
                  position: 'absolute',
                  top: 'calc(100% + 4px)',
                  left: 0,
                  zIndex: 40,
                  minWidth: 210,
                  background: '#ffffff',
                  border: '1px solid #cbd5e1',
                  borderRadius: 8,
                  boxShadow: '0 8px 20px rgba(15, 23, 42, 0.12)',
                  padding: '8px 10px',
                }}
              >
                <div style={{ fontWeight: 700, fontSize: 12, color: '#0f172a', marginBottom: 2 }}>{item.name}</div>
                <div style={{ fontSize: 11, color: '#64748b', marginBottom: 6 }}>{item.impact_summary}</div>
                <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4 }}>
                  {item.allowed_modes.map((m) => {
                    const active = item.effective_mode === m;
                    return (
                      <button
                        key={m}
                        type="button"
                        onClick={() => void handleSetMode(item.feature_key, m)}
                        style={{
                          fontSize: 11,
                          padding: '2px 7px',
                          borderRadius: 6,
                          border: active ? '1px solid #2563eb' : '1px solid #cbd5e1',
                          background: active ? '#2563eb' : '#f8fafc',
                          color: active ? '#ffffff' : '#334155',
                          cursor: 'pointer',
                          fontWeight: active ? 600 : 500,
                        }}
                      >
                        {modeLabels[m] || m}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}
          </div>
        );
      })}
      <button
        type="button"
        onClick={() => navigate('/config?tab=features')}
        style={{
          marginLeft: 'auto',
          background: 'transparent',
          border: 'none',
          color: '#2563eb',
          fontSize: 11.5,
          fontWeight: 600,
          cursor: 'pointer',
          padding: '2px 4px',
          whiteSpace: 'nowrap',
        }}
      >
        配置模板 →
      </button>
    </div>
  );
}
