import { useCallback, useEffect, useMemo, useState } from 'react';
import { apiGet, apiPut } from '../../api/client';
import { useAppContext } from '../../store/AppContext';
import { compareLineCode } from '../../utils/lineCode';
import { SlideDrawer } from '../SlideDrawer';

interface ProfileSku {
  sku_id: string;
  sku_name: string;
  category: string;
  brand?: string;
  main_line: string;
  unit: string;
  shelf_life_days?: number | null;
  pack_spec?: string;
  primary_process_code: string;
  primary_process_name?: string;
  fulfillment_mode: string;
  is_decoupling_point: boolean;
  item_type: 'finished' | 'semi_finished' | string;
}

interface ProfileOp {
  op_seq: number;
  op_name: string;
  process_code: string;
  process_name?: string;
  line_code: string;
  line_name?: string;
  std_rate: number;
  wait_after_hours: number;
  notes?: string;
}

interface ProfileSfgLink {
  semi_sku_id: string;
  semi_sku_name?: string;
  semi_main_line?: string;
  min_lag_hours: number;
  max_lag_hours: number;
  transfer_batch_ratio: number;
  stage_note: string;
}

interface ProfilePeer {
  sku_id: string;
  sku_name: string;
  main_line: string;
  semi_sku_id?: string;
  min_lag_hours: number;
  transfer_batch_ratio: number;
  stage_note: string;
}

interface ProfileBomItem {
  id: number;
  material_id: string;
  material_name: string;
  unit: string;
  usage_per_unit: number;
  scrap_rate: number;
  child_type: string;
  stage_name: string;
}

interface ProfileProcessRef {
  process_code: string;
  process_name: string;
  default_rate: number;
}

interface ProfileLineRef {
  line_code: string;
  line_name: string;
  factory_code: string;
  parallel_stations: number;
}

interface ProfileCompatRef {
  process_code: string;
  line_code: string;
}

interface ProfileSfgRef {
  sku_id: string;
  sku_name: string;
  main_line: string;
  downstream_count?: number;
}

interface ProfileBriefSku {
  sku_id: string;
  sku_name: string;
  item_type: string;
  category: string;
}

interface SkuProfileResponse {
  sku: ProfileSku;
  routing_operations: ProfileOp[];
  compatible_lines: Array<{ line_code: string; line_name: string; net_rate: number; is_primary: number }>;
  bom_items: ProfileBomItem[];
  sfg_upstream: ProfileSfgLink[];
  divergent_peers: ProfilePeer[];
  downstream_finished: ProfilePeer[];
  all_processes: ProfileProcessRef[];
  all_lines: ProfileLineRef[];
  process_line_compat: ProfileCompatRef[];
  all_sfg_skus: ProfileSfgRef[];
  all_skus: ProfileBriefSku[];
}

export interface SkuProfileDrawerProps {
  open: boolean;
  skuId: string;
  onClose: () => void;
  onSaved?: () => void;
  onSwitchSku?: (nextSkuId: string) => void;
}

export function SkuProfileDrawer({ open, skuId, onClose, onSaved, onSwitchSku }: SkuProfileDrawerProps) {
  const { pushToast, refreshAll } = useAppContext();
  const [activeId, setActiveId] = useState(skuId);
  const [data, setData] = useState<SkuProfileResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);

  // Editable drafts
  const [itemType, setItemType] = useState<'finished' | 'semi_finished'>('finished');
  const [primaryProc, setPrimaryProc] = useState('');
  const [mainLine, setMainLine] = useState('');
  const [fulfillMode, setFulfillMode] = useState('MTS');
  const [isDecouple, setIsDecouple] = useState(false);
  const [opsDraft, setOpsDraft] = useState<ProfileOp[]>([]);
  const [upstreamDraft, setUpstreamDraft] = useState<ProfileSfgLink[]>([]);

  useEffect(() => {
    if (open && skuId) setActiveId(skuId);
  }, [open, skuId]);

  const loadProfile = useCallback(async (targetId: string) => {
    if (!targetId) return;
    setLoading(true);
    try {
      const res = await apiGet<SkuProfileResponse>(`/master-data/skus/${encodeURIComponent(targetId)}/profile`);
      setData(res);
      setItemType(res.sku.item_type === 'semi_finished' ? 'semi_finished' : 'finished');
      setPrimaryProc(res.sku.primary_process_code || '');
      setMainLine(res.sku.main_line || '');
      setFulfillMode(res.sku.fulfillment_mode || 'MTS');
      setIsDecouple(Boolean(res.sku.is_decoupling_point));
      setOpsDraft((res.routing_operations || []).map((o, i) => ({ ...o, op_seq: i + 1 })));
      setUpstreamDraft((res.sfg_upstream || []).map((u) => ({ ...u })));
    } catch (e) {
      pushToast('err', `加载商品画像失败：${e instanceof Error ? e.message : '未知错误'}`);
      setData(null);
    } finally {
      setLoading(false);
    }
  }, [pushToast]);

  useEffect(() => {
    if (open && activeId) void loadProfile(activeId);
  }, [open, activeId, loadProfile]);

  const sortedLines = useMemo(
    () => [...(data?.all_lines || [])].sort((a, b) => compareLineCode(a.line_code, b.line_code)),
    [data?.all_lines],
  );

  const switchTo = (nextId: string) => {
    setActiveId(nextId);
    onSwitchSku?.(nextId);
  };

  const handleSave = async () => {
    if (!data?.sku) return;
    setSaving(true);
    try {
      const res = await apiPut<SkuProfileResponse>(`/master-data/skus/${encodeURIComponent(data.sku.sku_id)}/profile`, {
        item_type: itemType,
        primary_process_code: primaryProc,
        main_line: mainLine,
        fulfillment_mode: fulfillMode,
        is_decoupling_point: isDecouple || itemType === 'semi_finished',
        routing_operations: opsDraft.map((o, i) => ({
          op_seq: i + 1,
          op_name: o.op_name.trim() || `工序${i + 1}`,
          process_code: o.process_code || primaryProc || data.all_processes[0]?.process_code || '',
          line_code: o.line_code || '',
          std_rate: Math.max(1, Number(o.std_rate) || 100),
          wait_after_hours: Math.max(0, Number(o.wait_after_hours) || 0),
          notes: o.notes || '',
        })),
        sfg_upstream: itemType === 'semi_finished' ? [] : upstreamDraft.filter((u) => u.semi_sku_id),
      });
      setData(res);
      refreshAll();
      onSaved?.();
      pushToast('ok', `已保存 ${data.sku.sku_id} 商品画像与工艺路线`);
    } catch (e) {
      pushToast('err', `保存失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setSaving(false);
    }
  };

  const isSfg = itemType === 'semi_finished';

  return (
    <SlideDrawer
      open={open}
      onClose={onClose}
      title={data?.sku ? `商品画像 · ${data.sku.sku_name}` : '商品画像与工艺路线'}
      subtitle="一站式定义商品/半成品属性、专属工艺工序、共前道半成品分化关系与投料清单"
      width={780}
    >
      <div style={{ display: 'flex', flexDirection: 'column', gap: 14, fontSize: 12.5 }} data-sku-profile-drawer="1">
        {/* 顶栏快速切换 */}
        <div style={{ display: 'flex', alignItems: 'center', gap: 8, flexWrap: 'wrap', padding: '8px 10px', borderRadius: 8, background: '#f8fafc', border: '1px solid #e2e8f0' }}>
          <span className={`pill ${isSfg ? 'pill-warn' : 'pill-info'}`} style={{ fontWeight: 700 }}>
            {isSfg ? '半成品 SFG' : '成品 SKU'}
          </span>
          {data?.sku.pack_spec && <span className="pill pill-neutral">{data.sku.pack_spec}</span>}
          {data?.sku.category && <span className="pill pill-neutral">{data.sku.category}</span>}
          <select
            className="text-input"
            style={{ marginLeft: 'auto', minWidth: 230, height: 28, fontSize: 12 }}
            value={activeId}
            onChange={(e) => switchTo(e.target.value)}
            aria-label="切换商品或半成品"
          >
            {(data?.all_skus || []).map((s) => (
              <option key={s.sku_id} value={s.sku_id}>
                {s.item_type === 'semi_finished' ? '[半成品] ' : ''}{s.sku_id} · {s.sku_name}
              </option>
            ))}
          </select>
        </div>

        {loading && !data ? (
          <div className="sub-text" style={{ padding: 24, textAlign: 'center' }}>正在加载商品画像…</div>
        ) : data ? (
          <>
            {/* 1. 基础画像 */}
            <section className="ds-card-box">
              <strong style={{ display: 'block', marginBottom: 8, fontSize: 13 }}>① 基础属性与主工艺</strong>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(150px, 1fr))', gap: 8 }}>
                <label className="field-label">
                  物料形态
                  <select className="text-input" value={itemType} onChange={(e) => setItemType(e.target.value === 'semi_finished' ? 'semi_finished' : 'finished')}>
                    <option value="finished">成品 SKU</option>
                    <option value="semi_finished">半成品 (SFG)</option>
                  </select>
                </label>
                <label className="field-label">
                  主工艺 / 工作中心
                  <select className="text-input" value={primaryProc} onChange={(e) => setPrimaryProc(e.target.value)}>
                    <option value="">未绑定</option>
                    {data.all_processes.map((p) => (
                      <option key={p.process_code} value={p.process_code}>{p.process_name}</option>
                    ))}
                  </select>
                </label>
                <label className="field-label">
                  首选主产线
                  <select className="text-input" value={mainLine} onChange={(e) => setMainLine(e.target.value)}>
                    <option value="">自动匹配</option>
                    {sortedLines.map((l) => (
                      <option key={l.line_code} value={l.line_code}>{l.line_code} {l.line_name.replace(new RegExp(`^${l.line_code}\\s*`), '')}</option>
                    ))}
                  </select>
                </label>
                <label className="field-label">
                  履约模式
                  <select className="text-input" value={fulfillMode} onChange={(e) => setFulfillMode(e.target.value)}>
                    <option value="MTS">MTS 按预测备库</option>
                    <option value="MTO">MTO 按实单拉动</option>
                    <option value="ATO">ATO 按单总装</option>
                  </select>
                </label>
              </div>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 6, marginTop: 8, fontSize: 12 }}>
                <input type="checkbox" checked={isDecouple || isSfg} disabled={isSfg} onChange={(e) => setIsDecouple(e.target.checked)} />
                设为解耦点半成品（供多个下游成品 SKU 共享前道合批生产）
              </label>
            </section>

            {/* 2. 专属工艺工序路线 */}
            <section className="ds-card-box">
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                <strong style={{ fontSize: 13 }}>② 专属工艺工序路线（{opsDraft.length} 道）</strong>
                <button
                  type="button"
                  className="btn btn-xs btn-soft"
                  onClick={() => setOpsDraft((prev) => [
                    ...prev,
                    {
                      op_seq: prev.length + 1,
                      op_name: prev.length === 0 ? '前道主加工' : '后道分装包装',
                      process_code: primaryProc || data.all_processes[0]?.process_code || '',
                      line_code: mainLine || '',
                      std_rate: data.all_processes.find((p) => p.process_code === primaryProc)?.default_rate || 120,
                      wait_after_hours: 0,
                    },
                  ])}
                >
                  + 添加工序
                </button>
              </div>
              {opsDraft.length === 0 ? (
                <div className="sub-text">暂无自定义多工序路线，排程将按主工艺与兼容产线自动生成单工序作业。</div>
              ) : (
                <table className="v3-table" style={{ fontSize: 12 }}>
                  <thead><tr><th>序</th><th>工序名称</th><th>工艺 / 工作中心</th><th>首选产线</th><th>节拍</th><th>静置等待(h)</th><th>操作</th></tr></thead>
                  <tbody>
                    {opsDraft.map((op, idx) => {
                      const compatSet = new Set(
                        data.process_line_compat.filter((c) => c.process_code === op.process_code).map((c) => c.line_code),
                      );
                      return (
                        <tr key={`${idx}-${op.op_seq}`}>
                          <td className="tnum">{idx + 1}</td>
                          <td><input className="text-input" style={{ width: 120, padding: '2px 6px' }} value={op.op_name} onChange={(e) => setOpsDraft((p) => p.map((x, i) => i === idx ? { ...x, op_name: e.target.value } : x))} /></td>
                          <td>
                            <select className="text-input" style={{ padding: '2px 6px' }} value={op.process_code} onChange={(e) => setOpsDraft((p) => p.map((x, i) => i === idx ? { ...x, process_code: e.target.value } : x))}>
                              {data.all_processes.map((p) => <option key={p.process_code} value={p.process_code}>{p.process_name}</option>)}
                            </select>
                          </td>
                          <td>
                            <select className="text-input" style={{ padding: '2px 6px' }} value={op.line_code} onChange={(e) => setOpsDraft((p) => p.map((x, i) => i === idx ? { ...x, line_code: e.target.value } : x))}>
                              <option value="">自动兼容线</option>
                              {sortedLines.filter((l) => compatSet.size === 0 || compatSet.has(l.line_code)).map((l) => <option key={l.line_code} value={l.line_code}>{l.line_code}</option>)}
                            </select>
                          </td>
                          <td><input className="text-input tnum" type="number" style={{ width: 64, padding: '2px 6px' }} value={op.std_rate} onChange={(e) => setOpsDraft((p) => p.map((x, i) => i === idx ? { ...x, std_rate: Number(e.target.value) || 100 } : x))} /></td>
                          <td><input className="text-input tnum" type="number" step="0.5" min="0" style={{ width: 58, padding: '2px 6px' }} value={op.wait_after_hours} onChange={(e) => setOpsDraft((p) => p.map((x, i) => i === idx ? { ...x, wait_after_hours: Number(e.target.value) || 0 } : x))} /></td>
                          <td><button type="button" className="btn btn-xs btn-ghost" onClick={() => setOpsDraft((p) => p.filter((_, i) => i !== idx))}>删</button></td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              )}
            </section>

            {/* 3. 半成品 & V型共前道分化关系 */}
            <section className="ds-card-box">
              {isSfg ? (
                <>
                  <strong style={{ display: 'block', marginBottom: 8, fontSize: 13 }}>
                    ③ 下游分化成品 SKU（共前道 → 分口味/分包装，共 {data.downstream_finished.length} 个）
                  </strong>
                  {data.downstream_finished.length === 0 ? (
                    <div className="sub-text">暂未关联下游成品 SKU，可在任意成品 SKU 的商品画像中选择本半成品作为上游。</div>
                  ) : (
                    <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: 8 }}>
                      {data.downstream_finished.map((df) => (
                        <button
                          key={df.sku_id}
                          type="button"
                          onClick={() => switchTo(df.sku_id)}
                          style={{ textAlign: 'left', padding: '8px 10px', borderRadius: 8, border: '1px solid #cbd5e1', background: '#ffffff', cursor: 'pointer' }}
                        >
                          <div style={{ fontWeight: 700, color: '#0f172a' }}>{df.sku_id} · {df.sku_name}</div>
                          <div style={{ fontSize: 11, color: '#475569', marginTop: 2 }}>
                            后道主线 <b>{df.main_line}</b> · 静置≥{df.min_lag_hours}h{df.transfer_batch_ratio > 0 ? ` · 转批${Math.round(df.transfer_batch_ratio * 100)}%` : ''}
                          </div>
                          {df.stage_note && <div style={{ fontSize: 11, color: '#64748b', marginTop: 2 }}>{df.stage_note}</div>}
                        </button>
                      ))}
                    </div>
                  )}
                </>
              ) : (
                <>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 8 }}>
                    <strong style={{ fontSize: 13 }}>③ 上游共用半成品（V 型共前道）</strong>
                    <button
                      type="button"
                      className="btn btn-xs btn-soft"
                      onClick={() => setUpstreamDraft((prev) => [
                        ...prev,
                        {
                          semi_sku_id: data.all_sfg_skus[0]?.sku_id || '',
                          min_lag_hours: 1.5,
                          max_lag_hours: 24,
                          transfer_batch_ratio: 0.25,
                          stage_note: '',
                        },
                      ])}
                    >
                      + 绑定上游半成品
                    </button>
                  </div>
                  {upstreamDraft.length === 0 ? (
                    <div className="sub-text">未绑定上游半成品母料（独立生产路线）。</div>
                  ) : (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
                      {upstreamDraft.map((u, idx) => (
                        <div key={idx} style={{ display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap', padding: '6px 8px', background: '#f5f3ff', borderRadius: 6, border: '1px solid #ddd6fe' }}>
                          <select className="text-input" style={{ minWidth: 190, padding: '2px 6px' }} value={u.semi_sku_id} onChange={(e) => setUpstreamDraft((p) => p.map((x, i) => i === idx ? { ...x, semi_sku_id: e.target.value } : x))}>
                            {data.all_sfg_skus.map((sf) => <option key={sf.sku_id} value={sf.sku_id}>{sf.sku_id} · {sf.sku_name}</option>)}
                          </select>
                          <label style={{ fontSize: 11 }}>静置(h) <input className="text-input tnum" type="number" step="0.5" min="0" style={{ width: 52, padding: '2px 4px' }} value={u.min_lag_hours} onChange={(e) => setUpstreamDraft((p) => p.map((x, i) => i === idx ? { ...x, min_lag_hours: Number(e.target.value) || 0 } : x))} /></label>
                          <label style={{ fontSize: 11 }}>转批搭接(%) <input className="text-input tnum" type="number" min="0" max="90" style={{ width: 52, padding: '2px 4px' }} value={Math.round((u.transfer_batch_ratio || 0) * 100)} onChange={(e) => setUpstreamDraft((p) => p.map((x, i) => i === idx ? { ...x, transfer_batch_ratio: Math.max(0, Math.min(0.9, (Number(e.target.value) || 0) / 100)) } : x))} /></label>
                          <input className="text-input" style={{ flex: 1, minWidth: 140, padding: '2px 6px' }} placeholder="分化说明（如口味/包装差异）" value={u.stage_note} onChange={(e) => setUpstreamDraft((p) => p.map((x, i) => i === idx ? { ...x, stage_note: e.target.value } : x))} />
                          <button type="button" className="btn btn-xs btn-ghost" onClick={() => setUpstreamDraft((p) => p.filter((_, i) => i !== idx))}>删</button>
                        </div>
                      ))}
                    </div>
                  )}
                  {data.divergent_peers.length > 0 && (
                    <div style={{ marginTop: 8, paddingTop: 8, borderTop: '1px dashed #cbd5e1' }}>
                      <div style={{ fontSize: 11.5, color: '#475569', marginBottom: 4 }}>共前道兄弟 SKU（前道合批，后道分口味/分包装）：</div>
                      <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                        {data.divergent_peers.map((peer) => (
                          <button key={`${peer.semi_sku_id}-${peer.sku_id}`} type="button" className="pill pill-info" style={{ border: 'none', cursor: 'pointer' }} onClick={() => switchTo(peer.sku_id)}>
                            {peer.sku_id} {peer.sku_name} ({peer.main_line})
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                </>
              )}
            </section>

            {/* 4. 工序级 BOM 投料点 */}
            <section className="ds-card-box">
              <strong style={{ display: 'block', marginBottom: 6, fontSize: 13 }}>④ 工序级 BOM 投料清单（{data.bom_items.length} 项）</strong>
              {data.bom_items.length === 0 ? (
                <div className="sub-text">暂无 BOM 投料明细。</div>
              ) : (
                <table className="v3-table" style={{ fontSize: 12 }}>
                  <thead><tr><th>投料工序</th><th>物料编码</th><th>物料名称</th><th>类型</th><th className="num">单耗</th><th className="num">损耗率</th></tr></thead>
                  <tbody>
                    {data.bom_items.map((b) => (
                      <tr key={b.id}>
                        <td>{b.stage_name || '主工序'}</td>
                        <td className="tnum">{b.material_id}</td>
                        <td>{b.material_name}</td>
                        <td><span className={`pill ${b.child_type === '半成品' ? 'pill-warn' : 'pill-neutral'}`}>{b.child_type}</span></td>
                        <td className="num tnum">{b.usage_per_unit} {b.unit}</td>
                        <td className="num tnum">{Math.round((b.scrap_rate || 0) * 100)}%</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              )}
            </section>

            <div style={{ display: 'flex', justifyContent: 'flex-end', gap: 8, paddingTop: 6 }}>
              <button type="button" className="btn btn-sm" onClick={onClose}>关闭</button>
              <button type="button" className="btn btn-sm btn-primary" data-sku-profile-save="1" disabled={saving} onClick={() => void handleSave()}>
                {saving ? '保存中…' : '保存商品画像与工艺'}
              </button>
            </div>
          </>
        ) : (
          <div className="sub-text" style={{ padding: 24, textAlign: 'center' }}>未找到该商品档案</div>
        )}
      </div>
    </SlideDrawer>
  );
}
