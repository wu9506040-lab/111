import { useCallback, useEffect, useState } from 'react';
import { apiGet, apiPost } from '../api/client';

export interface FeatureRegistryItem {
  feature_key: string;
  name: string;
  domain: 'aps_constraint' | 'demand_feature';
  category: string;
  enabled: boolean;
  mode: string;
  effective_mode: string;
  mode_label: string;
  allowed_modes: string[];
  description: string;
  applies_to: string[];
  params: Record<string, unknown>;
  impact_summary: string;
  updated_by: string;
  updated_at: string;
}

export interface FeaturePresetItem {
  preset_key: string;
  name: string;
  tag: string;
  description: string;
}

export interface FeatureRegistryPayload {
  features: FeatureRegistryItem[];
  presets: FeaturePresetItem[];
  active_preset: string;
  mode_labels: Record<string, string>;
  summary: {
    aps_enabled: number;
    aps_total: number;
    demand_enabled: number;
    demand_total: number;
  };
}

const MODE_BADGE_STYLE: Record<string, { bg: string; fg: string; border: string }> = {
  hard: { bg: '#fef2f2', fg: '#b91c1c', border: '#fecaca' },
  soft: { bg: '#eff6ff', fg: '#1d4ed8', border: '#bfdbfe' },
  active: { bg: '#ecfdf5', fg: '#047857', border: '#a7f3d0' },
  monitor: { bg: '#fffbeb', fg: '#b45309', border: '#fde68a' },
  off: { bg: '#f8fafc', fg: '#64748b', border: '#e2e8f0' },
};

export default function FeatureRegistryPanel() {
  const [data, setData] = useState<FeatureRegistryPayload | null>(null);
  const [loading, setLoading] = useState(true);
  const [busyKey, setBusyKey] = useState<string>('');
  const [msg, setMsg] = useState<string>('');
  const [errMsg, setErrMsg] = useState<string>('');

  const load = useCallback(async () => {
    setLoading(true);
    setErrMsg('');
    try {
      const res = await apiGet<FeatureRegistryPayload>('/features/registry');
      setData(res);
    } catch (e) {
      setErrMsg(e instanceof Error ? e.message : '加载特征配置失败');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const handleUpdate = async (featureKey: string, patch: { enabled?: boolean; mode?: string }) => {
    setBusyKey(featureKey);
    setMsg('');
    setErrMsg('');
    try {
      const next = await apiPost<FeatureRegistryPayload>('/features/update', {
        feature_key: featureKey,
        ...patch,
      });
      setData(next);
      setMsg('特征配置已保存，排产与预测引擎即时生效。');
    } catch (e) {
      setErrMsg(e instanceof Error ? e.message : '保存失败');
    } finally {
      setBusyKey('');
    }
  };

  const handlePreset = async (presetKey: string, presetName: string) => {
    setBusyKey(`preset:${presetKey}`);
    setMsg('');
    setErrMsg('');
    try {
      const next = await apiPost<FeatureRegistryPayload>('/features/apply-preset', {
        preset_key: presetKey,
      });
      setData(next);
      setMsg(`已一键套用「${presetName}」特征模板。`);
    } catch (e) {
      setErrMsg(e instanceof Error ? e.message : '套用模板失败');
    } finally {
      setBusyKey('');
    }
  };

  if (loading && !data) {
    return <div style={{ padding: 24, color: '#64748b', fontSize: 13 }}>正在加载特征与约束配置中心…</div>;
  }

  if (!data) {
    return <div style={{ padding: 24, color: '#b91c1c', fontSize: 13 }}>{errMsg || '暂无特征配置数据'}</div>;
  }

  const apsFeatures = data.features.filter((f) => f.domain === 'aps_constraint');
  const demandFeatures = data.features.filter((f) => f.domain === 'demand_feature');

  const renderGroup = (title: string, subtitle: string, items: FeatureRegistryItem[]) => (
    <div style={{ marginTop: 20 }}>
      <div style={{ display: 'flex', alignItems: 'baseline', justifyContent: 'space-between', marginBottom: 10 }}>
        <div>
          <h4 style={{ margin: 0, fontSize: 14, fontWeight: 700, color: '#0f172a' }}>{title}</h4>
          <div style={{ fontSize: 12, color: '#64748b', marginTop: 2 }}>{subtitle}</div>
        </div>
      </div>
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(340px, 1fr))', gap: 12 }}>
        {items.map((item) => {
          const st = MODE_BADGE_STYLE[item.effective_mode] || MODE_BADGE_STYLE.off;
          const isBusy = busyKey === item.feature_key;
          return (
            <div
              key={item.feature_key}
              data-feature-key={item.feature_key}
              style={{
                border: `1px solid ${item.enabled ? '#cbd5e1' : '#e2e8f0'}`,
                borderRadius: 10,
                padding: '12px 14px',
                background: item.enabled ? '#ffffff' : '#f8fafc',
                opacity: isBusy ? 0.65 : 1,
                display: 'flex',
                flexDirection: 'column',
                gap: 8,
              }}
            >
              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8 }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8, minWidth: 0 }}>
                  <span style={{ fontWeight: 700, fontSize: 13.5, color: '#0f172a' }}>{item.name}</span>
                  <span
                    style={{
                      fontSize: 11,
                      fontWeight: 600,
                      padding: '1px 7px',
                      borderRadius: 999,
                      background: st.bg,
                      color: st.fg,
                      border: `1px solid ${st.border}`,
                      whiteSpace: 'nowrap',
                    }}
                  >
                    {item.mode_label}
                  </span>
                </div>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, cursor: 'pointer', fontSize: 12 }}>
                  <input
                    type="checkbox"
                    checked={item.enabled}
                    disabled={isBusy}
                    onChange={(e) => void handleUpdate(item.feature_key, { enabled: e.target.checked })}
                  />
                  <span style={{ color: item.enabled ? '#0f172a' : '#94a3b8' }}>
                    {item.enabled ? '启用' : '关闭'}
                  </span>
                </label>
              </div>

              <div style={{ fontSize: 12, color: '#475569', lineHeight: 1.5 }}>{item.description}</div>

              <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 8, marginTop: 'auto', paddingTop: 4, borderTop: '1px dashed #e2e8f0' }}>
                <div style={{ fontSize: 11.5, color: '#334155', fontWeight: 500 }}>
                  {item.impact_summary}
                </div>
                <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                  <span style={{ fontSize: 11, color: '#64748b' }}>约束模式</span>
                  <select
                    value={item.effective_mode}
                    disabled={isBusy}
                    onChange={(e) => {
                      const nextMode = e.target.value;
                      void handleUpdate(item.feature_key, {
                        enabled: nextMode !== 'off',
                        mode: nextMode,
                      });
                    }}
                    style={{
                      fontSize: 12,
                      padding: '2px 6px',
                      borderRadius: 6,
                      border: '1px solid #cbd5e1',
                      background: '#ffffff',
                      color: '#0f172a',
                    }}
                  >
                    {item.allowed_modes.map((m) => (
                      <option key={m} value={m}>
                        {data.mode_labels[m] || m}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
            </div>
          );
        })}
      </div>
    </div>
  );

  return (
    <div style={{ padding: '4px 0 24px' }}>
      {/* 顶部摘要 + 行业模板 */}
      <div
        style={{
          background: '#f8fafc',
          border: '1px solid #e2e8f0',
          borderRadius: 10,
          padding: '12px 14px',
          marginBottom: 14,
        }}
      >
        <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, marginBottom: 10 }}>
          <div>
            <div style={{ fontSize: 14, fontWeight: 700, color: '#0f172a' }}>
              行业特征模板（一键切换排产与事件组合）
            </div>
            <div style={{ fontSize: 12, color: '#64748b', marginTop: 2 }}>
              将模具、冷库、技师池与各类商业事件抽离为可插拔特征；排产与共识引擎仅按已启用特征运行，避免界面与计算过载。
            </div>
          </div>
          <div style={{ display: 'flex', gap: 8, fontSize: 12 }}>
            <span style={{ background: '#eff6ff', color: '#1d4ed8', padding: '3px 9px', borderRadius: 999, fontWeight: 600 }}>
              排产特征 {data.summary.aps_enabled}/{data.summary.aps_total}
            </span>
            <span style={{ background: '#ecfdf5', color: '#047857', padding: '3px 9px', borderRadius: 999, fontWeight: 600 }}>
              事件特征 {data.summary.demand_enabled}/{data.summary.demand_total}
            </span>
          </div>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(240px, 1fr))', gap: 10 }}>
          {data.presets.map((p) => {
            const isActive = data.active_preset === p.preset_key;
            const isBusy = busyKey === `preset:${p.preset_key}`;
            return (
              <button
                key={p.preset_key}
                type="button"
                disabled={isBusy}
                onClick={() => void handlePreset(p.preset_key, p.name)}
                style={{
                  textAlign: 'left',
                  padding: '10px 12px',
                  borderRadius: 8,
                  border: isActive ? '1.5px solid #2563eb' : '1px solid #cbd5e1',
                  background: isActive ? '#eff6ff' : '#ffffff',
                  cursor: 'pointer',
                }}
              >
                <div style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', gap: 6 }}>
                  <span style={{ fontWeight: 700, fontSize: 13, color: '#0f172a' }}>{p.name}</span>
                  <span
                    style={{
                      fontSize: 11,
                      padding: '1px 6px',
                      borderRadius: 999,
                      background: isActive ? '#2563eb' : '#f1f5f9',
                      color: isActive ? '#ffffff' : '#475569',
                      fontWeight: 600,
                    }}
                  >
                    {isActive ? '当前生效' : p.tag}
                  </span>
                </div>
                <div style={{ fontSize: 11.5, color: '#475569', marginTop: 4, lineHeight: 1.45 }}>
                  {p.description}
                </div>
              </button>
            );
          })}
        </div>
      </div>

      {msg && (
        <div style={{ marginBottom: 10, padding: '8px 12px', borderRadius: 8, background: '#ecfdf5', color: '#047857', fontSize: 12.5, border: '1px solid #a7f3d0' }}>
          {msg}
        </div>
      )}
      {errMsg && (
        <div style={{ marginBottom: 10, padding: '8px 12px', borderRadius: 8, background: '#fef2f2', color: '#b91c1c', fontSize: 12.5, border: '1px solid #fecaca' }}>
          {errMsg}
        </div>
      )}

      {renderGroup(
        '排产特征与约束（APS 引擎）',
        '像原料、库存一样以统一特征方式接入 CP-SAT 与启发式排产；可按工厂成熟度灵活切换硬约束 / 软约束 / 仅监控 / 关闭。',
        apsFeatures,
      )}

      {renderGroup(
        '需求与商业事件特征（需求共识引擎）',
        '将促销、上新、大单、缺货恢复、竞品调价与外部天气统一产品化为可配置事件特征，关闭后自动静默不污染共识预测。',
        demandFeatures,
      )}
    </div>
  );
}
