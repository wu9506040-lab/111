import { useEffect, useState } from 'react';
import { useAppContext } from '../store/AppContext';

export default function IndustryPackPanel() {
  const { platformCaps, switchIndustryPack, updatePlatformCaps } = useAppContext();
  const [busyPack, setBusyPack] = useState<string>('');
  const [savingCaps, setSavingCaps] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const [baseUom, setBaseUom] = useState('');
  const [rateUom, setRateUom] = useState('');
  const [currencySymbol, setCurrencySymbol] = useState('¥');

  useEffect(() => {
    if (platformCaps?.uom) {
      setBaseUom(platformCaps.uom.base_uom || '箱');
      setRateUom(platformCaps.uom.rate_uom || '箱/h');
      setCurrencySymbol(platformCaps.uom.currency_symbol || '¥');
    }
  }, [platformCaps?.uom]);

  if (!platformCaps) {
    return (
      <div className="card" style={{ padding: 18 }}>
        <div className="muted">正在加载可插拔行业包与能力矩阵…</div>
      </div>
    );
  }

  const handlePackSwitch = async (packId: string) => {
    if (packId === platformCaps.active_pack_id || busyPack) return;
    setBusyPack(packId);
    try {
      await switchIndustryPack(packId);
    } finally {
      setBusyPack('');
    }
  };

  const handleToggleCap = async (key: string, nextVal: boolean) => {
    setSavingCaps(true);
    try {
      await updatePlatformCaps({ capabilities: { [key]: nextVal } });
    } finally {
      setSavingCaps(false);
    }
  };

  const handleSaveUom = async () => {
    const cleanBase = baseUom.trim() || '箱';
    const cleanRate = rateUom.trim() || `${cleanBase}/h`;
    const cleanCur = currencySymbol.trim() || '¥';
    setSavingCaps(true);
    try {
      await updatePlatformCaps({
        uom: {
          base_uom: cleanBase,
          rate_uom: cleanRate,
          currency_symbol: cleanCur,
        },
      });
    } finally {
      setSavingCaps(false);
    }
  };

  return (
    <section
      className="card"
      style={{
        padding: 20,
        marginBottom: 16,
        border: '1px solid rgba(15, 118, 110, 0.22)',
        background: 'linear-gradient(180deg, rgba(240, 253, 250, 0.55) 0%, #ffffff 42%)',
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 12, flexWrap: 'wrap', marginBottom: expanded ? 14 : 0 }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
          <h3 style={{ margin: 0, fontSize: 14.5, fontWeight: 700, color: '#0f172a' }}>
            可插拔行业包与平台能力矩阵
          </h3>
          <span className="pill ok" style={{ fontSize: 11, whiteSpace: 'nowrap' }}>
            当前激活：{platformCaps.active_pack?.name || platformCaps.active_pack_id}
          </span>
          <span className="muted" style={{ fontSize: 12 }}>
            已开启 {Object.values(platformCaps.capabilities || {}).filter(Boolean).length} / {(platformCaps.capability_catalog || []).length} 项企业能力开关
          </span>
        </div>
        <button
          type="button"
          className="btn btn-sm"
          data-testid="v137-industry-pack-toggle"
          onClick={() => setExpanded((v) => !v)}
          style={{ whiteSpace: 'nowrap' }}
        >
          {expanded ? '收起矩阵 ▲' : '展开切换行业包与开关 ▾'}
        </button>
      </div>

      {expanded && (<>
      {/* 1. 三大内置行业包切换卡片 */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 12, marginBottom: 18 }}>
        {(platformCaps.available_packs || []).map((pack) => {
          const isActive = pack.pack_id === platformCaps.active_pack_id;
          const isLoading = busyPack === pack.pack_id;
          return (
            <button
              key={pack.pack_id}
              type="button"
              disabled={Boolean(busyPack)}
              onClick={() => void handlePackSwitch(pack.pack_id)}
              style={{
                textAlign: 'left',
                padding: '13px 14px',
                borderRadius: 10,
                border: isActive ? '2px solid #0f766e' : '1px solid #cbd5e1',
                background: isActive ? '#f0fdfa' : '#ffffff',
                cursor: isActive ? 'default' : 'pointer',
                transition: 'all 0.15s ease',
              }}
            >
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8 }}>
                <span style={{ fontWeight: 700, fontSize: 13.5, color: '#0f172a' }}>{pack.name}</span>
                {isActive ? (
                  <span className="pill ok" style={{ fontSize: 10.5 }}>已启用</span>
                ) : (
                  <span className="pill" style={{ fontSize: 10.5 }}>{isLoading ? '切换中…' : '一键切换'}</span>
                )}
              </div>
              <div className="muted" style={{ fontSize: 12, marginTop: 6, lineHeight: 1.45 }}>
                {pack.description}
              </div>
            </button>
          );
        })}
      </div>

      {/* 2. 8 项可插拔核心能力开关 */}
      <div style={{ marginBottom: 16 }}>
        <div style={{ fontSize: 13, fontWeight: 700, color: '#334155', marginBottom: 8 }}>
          可插拔企业能力开关（支持按企业实际场景独立启停）
        </div>
        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: 10 }}>
          {(platformCaps.capability_catalog || []).map((item) => {
            const enabled = Boolean(platformCaps.capabilities?.[item.key]);
            return (
              <label
                key={item.key}
                style={{
                  display: 'flex',
                  alignItems: 'flex-start',
                  justifyContent: 'space-between',
                  gap: 10,
                  padding: '10px 12px',
                  borderRadius: 8,
                  border: enabled ? '1px solid rgba(15, 118, 110, 0.35)' : '1px solid #e2e8f0',
                  background: enabled ? 'rgba(240, 253, 250, 0.45)' : '#f8fafc',
                  cursor: savingCaps ? 'wait' : 'pointer',
                }}
              >
                <div style={{ flex: 1 }}>
                  <div style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
                    <span style={{ fontSize: 12.5, fontWeight: 600, color: '#0f172a' }}>{item.label}</span>
                    <span style={{ fontSize: 10, padding: '1px 6px', borderRadius: 4, background: '#e2e8f0', color: '#475569', whiteSpace: 'nowrap', flexShrink: 0 }}>
                      {item.category}
                    </span>
                  </div>
                  <div className="muted" style={{ fontSize: 11.5, marginTop: 3, lineHeight: 1.4 }}>
                    {item.description}
                  </div>
                </div>
                <input
                  type="checkbox"
                  checked={enabled}
                  disabled={savingCaps}
                  onChange={(e) => void handleToggleCap(item.key, e.target.checked)}
                  style={{ width: 16, height: 16, marginTop: 2, accentColor: '#0f766e', cursor: 'pointer' }}
                />
              </label>
            );
          })}
        </div>
      </div>

      {/* 3. 动态计量单位与币种配置 */}
      <div
        style={{
          display: 'flex',
          alignItems: 'flex-end',
          gap: 12,
          flexWrap: 'wrap',
          paddingTop: 12,
          borderTop: '1px dashed #cbd5e1',
        }}
      >
        <div>
          <label style={{ display: 'block', fontSize: 11.5, color: '#475569', marginBottom: 4 }}>基础数量单位</label>
          <input
            className="input"
            value={baseUom}
            onChange={(e) => setBaseUom(e.target.value)}
            placeholder="箱 / 件 / 吨"
            style={{ width: 110 }}
          />
        </div>
        <div>
          <label style={{ display: 'block', fontSize: 11.5, color: '#475569', marginBottom: 4 }}>产线节拍单位</label>
          <input
            className="input"
            value={rateUom}
            onChange={(e) => setRateUom(e.target.value)}
            placeholder="箱/h / 件/h"
            style={{ width: 120 }}
          />
        </div>
        <div>
          <label style={{ display: 'block', fontSize: 11.5, color: '#475569', marginBottom: 4 }}>币种符号</label>
          <input
            className="input"
            value={currencySymbol}
            onChange={(e) => setCurrencySymbol(e.target.value)}
            placeholder="¥ / $"
            style={{ width: 80 }}
          />
        </div>
        <button
          type="button"
          className="btn primary"
          disabled={savingCaps}
          onClick={() => void handleSaveUom()}
        >
          {savingCaps ? '保存中…' : '保存单位配置'}
        </button>
      </div>
          </>)}
    </section>
  );
}
