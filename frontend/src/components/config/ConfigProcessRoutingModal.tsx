import { useCallback, useEffect, useMemo, useState } from 'react';
import { apiDelete, apiGet, apiPost, apiPut } from '../../api/client';
import { compareLineCode } from '../../utils/lineCode';
import { useAppContext } from '../../store/AppContext';
import { SlideDrawer } from '../SlideDrawer';

const fmtLineLabel = (code: string, name: string): string => (name.toUpperCase().startsWith(code.toUpperCase()) ? name : `${code} ${name}`);

interface ProcessItem {
  process_code: string;
  process_name: string;
  category?: string;
  default_rate: number;
  process_eff_factor: number;
}
interface CompatItem {
  process_code: string;
  line_code: string;
  priority: number;
  eff_factor: number;
  is_enabled: number;
}
interface LineItem {
  line_code: string;
  line_name: string;
  factory_code: string;
}
interface SkuItem {
  sku_id: string;
  sku_name: string;
  factory_code?: string;
  main_line?: string;
  unit?: string;
  category?: string;
  primary_process_code?: string;
  fulfillment_mode?: string;
  is_decoupling_point?: number | boolean;
}
interface RoutingOpDraft {
  op_seq: number;
  op_name: string;
  process_code: string;
  line_code: string;
  std_rate: number;
  wait_after_hours: number;
  routing_group_id: string;
  is_subcontract: boolean;
  vendor_code: string;
  subcontract_lead_days: number;
  unit_subcontract_fee: number;
}
interface BomOutputItem {
  id: number;
  parent_sku_id: string;
  output_sku_id: string;
  output_type: string;
  yield_ratio: number;
  cost_alloc_ratio: number;
  notes?: string;
}

export function ConfigProcessRoutingModal({ open, onClose, onSaved }: { open: boolean; onClose: () => void; onSaved?: () => void }) {
  const { pushToast } = useAppContext();
  const [tab, setTab] = useState<'compat' | 'routing' | 'archetype'>('compat');
  const [processes, setProcesses] = useState<ProcessItem[]>([]);
  const [lines, setLines] = useState<LineItem[]>([]);
  const [skus, setSkus] = useState<SkuItem[]>([]);
  const [compatAll, setCompatAll] = useState<CompatItem[]>([]);
  const [selectedProc, setSelectedProc] = useState('');
  const [selectedSku, setSelectedSku] = useState('');
  const [ops, setOps] = useState<RoutingOpDraft[]>([]);
  const [bomOutputs, setBomOutputs] = useState<BomOutputItem[]>([]);
  const [modeDraft, setModeDraft] = useState('MTS');
  const [dpDraft, setDpDraft] = useState(false);
  const [newOutSku, setNewOutSku] = useState('');
  const [newOutType, setNewOutType] = useState<'co_product' | 'by_product'>('co_product');
  const [newOutYield, setNewOutYield] = useState(0.1);
  const [newOutCost, setNewOutCost] = useState(0.1);
  const [saving, setSaving] = useState(false);

  const loadBase = useCallback(async () => {
    try {
      const [pRes, lRes, sRes, cRes] = await Promise.all([
        apiGet<{ items: ProcessItem[] }>('/master-data/processes'),
        apiGet<{ items: LineItem[] }>('/master-data/production-lines'),
        apiGet<{ items: SkuItem[] }>('/master-data/skus'),
        apiGet<{ items: CompatItem[] }>('/master-data/process-line-compat'),
      ]);
      const pList = pRes.items || [];
      setProcesses(pList);
      setLines([...(lRes.items || [])].sort((a, b) => compareLineCode(a.line_code, b.line_code)));
      const sList = sRes.items || [];
      setSkus(sList);
      setCompatAll(cRes.items || []);
      setSelectedProc((prev) => prev || pList[0]?.process_code || '');
      setSelectedSku((prev) => prev || sList[0]?.sku_id || '');
    } catch (e) {
      pushToast('err', e instanceof Error ? e.message : '加载工艺主数据失败');
    }
  }, [pushToast]);

  const loadSkuDetails = useCallback(async (sid: string) => {
    if (!sid) return;
    try {
      const [rRes, bRes] = await Promise.all([
        apiGet<{ items: Partial<RoutingOpDraft>[] }>(`/master-data/routings/${encodeURIComponent(sid)}`),
        apiGet<{ items: BomOutputItem[] }>(`/master-data/bom-outputs?parent_sku_id=${encodeURIComponent(sid)}`),
      ]);
      setOps((rRes.items || []).map((o, i) => ({
        op_seq: Number(o.op_seq || i + 1),
        op_name: String(o.op_name || ''),
        process_code: String(o.process_code || ''),
        line_code: String(o.line_code || ''),
        std_rate: Number(o.std_rate || 100),
        wait_after_hours: Number(o.wait_after_hours || 0),
        routing_group_id: String(o.routing_group_id || 'PRIMARY'),
        is_subcontract: Boolean(o.is_subcontract),
        vendor_code: String(o.vendor_code || ''),
        subcontract_lead_days: Number(o.subcontract_lead_days || 0),
        unit_subcontract_fee: Number(o.unit_subcontract_fee || 0),
      })));
      setBomOutputs(bRes.items || []);
    } catch {
      setOps([]);
      setBomOutputs([]);
    }
  }, []);

  useEffect(() => {
    if (open) {
      void loadBase();
    } else {
      setOps([]);
      setBomOutputs([]);
    }
  }, [open, loadBase]);
  useEffect(() => {
    if (!open || !selectedSku) return;
    const sku = skus.find((x) => x.sku_id === selectedSku);
    setModeDraft(String(sku?.fulfillment_mode || 'MTS').toUpperCase());
    setDpDraft(Boolean(Number(sku?.is_decoupling_point || 0)));
    setNewOutSku((prev) => prev || skus.find((x) => x.sku_id !== selectedSku)?.sku_id || '');
    void loadSkuDetails(selectedSku);
  }, [open, selectedSku, skus, loadSkuDetails]);

  const compatMap = useMemo(() => {
    const m = new Map<string, CompatItem>();
    for (const c of compatAll) m.set(`${c.process_code}@@${c.line_code}`, c);
    return m;
  }, [compatAll]);

  const handleToggleCompat = async (lineCode: string, cur?: CompatItem) => {
    if (!selectedProc) return;
    setSaving(true);
    try {
      await apiPost('/master-data/process-line-compat', {
        process_code: selectedProc, line_code: lineCode,
        priority: cur?.priority ?? 2, eff_factor: cur?.eff_factor ?? 0.9, is_enabled: !(cur ? Boolean(cur.is_enabled) : false),
      });
      await loadBase();
      onSaved?.();
      pushToast('ok', `已更新 ${selectedProc} ↔ ${lineCode} 兼容关系`);
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '更新兼容矩阵失败'); }
    finally { setSaving(false); }
  };

  const handleSaveCompatField = async (lineCode: string, priority: number, effFactor: number, enabled: boolean) => {
    if (!selectedProc) return;
    setSaving(true);
    try {
      await apiPost('/master-data/process-line-compat', {
        process_code: selectedProc, line_code: lineCode, priority: Math.max(1, Math.round(priority)), eff_factor: Math.max(0.1, effFactor), is_enabled: enabled,
      });
      await loadBase();
      onSaved?.();
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '保存失败'); }
    finally { setSaving(false); }
  };

  const handleSaveRouting = async () => {
    if (!selectedSku) return;
    setSaving(true);
    try {
      await apiPut(`/master-data/routings/${encodeURIComponent(selectedSku)}`, {
        operations: ops.map((o, i) => ({ ...o, op_seq: i + 1 })),
      });
      onSaved?.();
      pushToast('ok', `已保存 ${selectedSku} 工艺路线（${ops.length} 道工序）`);
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '保存工艺路线失败'); }
    finally { setSaving(false); }
  };

  const handleSaveArchetype = async () => {
    const sku = skus.find((x) => x.sku_id === selectedSku);
    if (!sku) return;
    setSaving(true);
    try {
      await apiPost('/master-data/skus', {
        sku_id: sku.sku_id, sku_name: sku.sku_name, factory_code: sku.factory_code || 'DG',
        main_line: sku.main_line || '', category: sku.category || '通用', unit: sku.unit || '件',
        primary_process_code: sku.primary_process_code || '', fulfillment_mode: modeDraft, is_decoupling_point: dpDraft,
      });
      await loadBase();
      onSaved?.();
      pushToast('ok', `已更新 ${sku.sku_id} 履约模式为 ${modeDraft}${dpDraft ? '（解耦点半成品）' : ''}`);
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '保存履约模式失败'); }
    finally { setSaving(false); }
  };

  const handleAddBomOutput = async () => {
    if (!selectedSku || !newOutSku) return;
    setSaving(true);
    try {
      await apiPost('/master-data/bom-outputs', {
        parent_sku_id: selectedSku, output_sku_id: newOutSku, output_type: newOutType, yield_ratio: newOutYield, cost_alloc_ratio: newOutCost,
      });
      await loadSkuDetails(selectedSku);
      pushToast('ok', '已添加联副产品产出定义');
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '添加失败'); }
    finally { setSaving(false); }
  };

  const handleDeleteBomOutput = async (id: number) => {
    setSaving(true);
    try {
      await apiDelete(`/master-data/bom-outputs/${id}`);
      await loadSkuDetails(selectedSku);
      pushToast('ok', '已删除联副产记录');
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '删除失败'); }
    finally { setSaving(false); }
  };

  return (
    <SlideDrawer open={open} onClose={onClose} title="工艺兼容矩阵、多工序路线与履约模式" subtitle="按制造工艺解耦产线能力池、替代/委外路线、MTS/MTO/ATO 履约模式与联副产 BOM" width={860}>
      <div style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
        <button type="button" className={`btn btn-sm ${tab === 'compat' ? 'btn-primary' : 'btn-soft'}`} onClick={() => setTab('compat')}>① 工艺 × 产线兼容矩阵</button>
        <button type="button" className={`btn btn-sm ${tab === 'routing' ? 'btn-primary' : 'btn-soft'}`} onClick={() => setTab('routing')}>② SKU 多工序/替代/委外路线</button>
        <button type="button" className={`btn btn-sm ${tab === 'archetype' ? 'btn-primary' : 'btn-soft'}`} onClick={() => setTab('archetype')}>③ 履约模式 &amp; 联副产 BOM</button>
      </div>

      {tab === 'compat' && (
        <div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 12 }}>
            <label style={{ fontSize: 12.5, color: '#475569' }}>选择工艺：</label>
            <select className="input" value={selectedProc} onChange={(e) => setSelectedProc(e.target.value)}>
              {processes.map((p) => <option key={p.process_code} value={p.process_code}>{p.process_code} · {p.process_name}</option>)}
            </select>
          </div>
          <table className="v3-table">
            <thead><tr><th>启用</th><th>产线</th><th>工厂</th><th>优先级</th><th>产线效率系数</th></tr></thead>
            <tbody>
              {lines.map((l) => {
                const rec = compatMap.get(`${selectedProc}@@${l.line_code}`);
                const en = Boolean(rec?.is_enabled);
                return (
                  <tr key={l.line_code}>
                    <td><input type="checkbox" checked={en} disabled={saving} onChange={() => void handleToggleCompat(l.line_code, rec)} /></td>
                    <td><strong>{fmtLineLabel(l.line_code, l.line_name)}</strong></td>
                    <td>{l.factory_code}</td>
                    <td><input className="input tnum" type="number" min={1} max={9} style={{ width: 64 }} value={rec?.priority ?? 2} disabled={!en || saving} onChange={(e) => void handleSaveCompatField(l.line_code, Number(e.target.value), rec?.eff_factor ?? 0.9, en)} /></td>
                    <td><input className="input tnum" type="number" step={0.05} min={0.2} max={2} style={{ width: 76 }} value={rec?.eff_factor ?? 0.9} disabled={!en || saving} onChange={(e) => void handleSaveCompatField(l.line_code, rec?.priority ?? 2, Number(e.target.value), en)} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'routing' && (
        <div>
          <div style={{ display: 'flex', gap: 8, alignItems: 'center', marginBottom: 12, flexWrap: 'wrap' }}>
            <label style={{ fontSize: 12.5, color: '#475569' }}>选择 SKU：</label>
            <select className="input" style={{ minWidth: 220 }} value={selectedSku} onChange={(e) => setSelectedSku(e.target.value)}>
              {skus.map((s) => <option key={s.sku_id} value={s.sku_id}>{s.sku_id} · {s.sku_name}</option>)}
            </select>
            <button type="button" className="btn btn-sm btn-soft" onClick={() => setOps((prev) => [...prev, { op_seq: prev.length + 1, op_name: `工序${prev.length + 1}`, process_code: processes[0]?.process_code || '', line_code: '', std_rate: processes[0]?.default_rate || 100, wait_after_hours: 0, routing_group_id: 'PRIMARY', is_subcontract: false, vendor_code: '', subcontract_lead_days: 0, unit_subcontract_fee: 0 }])}>+ 添加工序</button>
            <button type="button" className="btn btn-sm btn-primary" disabled={saving} onClick={() => void handleSaveRouting()}>{saving ? '保存中…' : '保存工艺路线'}</button>
          </div>
          {ops.length === 0 ? (
            <div className="sub-text">当前 SKU 未显式配置多工序路线，将按主工艺与兼容矩阵自动生成默认单工序。</div>
          ) : (
            <table className="v3-table">
              <thead><tr><th>序</th><th>路线组</th><th>工序名称</th><th>委外</th><th>工艺 / 供应商</th><th>首选产线 / 周期(天)</th><th>等待(h)</th><th>操作</th></tr></thead>
              <tbody>
                {ops.map((op, idx) => {
                  const compatLines = compatAll.filter((c) => c.process_code === op.process_code && c.is_enabled).map((c) => c.line_code);
                  return (
                    <tr key={`${idx}-${op.op_seq}`}>
                      <td className="tnum">{idx + 1}</td>
                      <td><input className="input" style={{ width: 84 }} value={op.routing_group_id} onChange={(e) => setOps((prev) => prev.map((x, i) => i === idx ? { ...x, routing_group_id: e.target.value } : x))} /></td>
                      <td><input className="input" style={{ width: 112 }} value={op.op_name} onChange={(e) => setOps((prev) => prev.map((x, i) => i === idx ? { ...x, op_name: e.target.value } : x))} /></td>
                      <td><input type="checkbox" checked={op.is_subcontract} onChange={(e) => setOps((prev) => prev.map((x, i) => i === idx ? { ...x, is_subcontract: e.target.checked } : x))} /></td>
                      <td>
                        {op.is_subcontract ? (
                          <input className="input" placeholder="外协商编码" style={{ width: 110 }} value={op.vendor_code} onChange={(e) => setOps((prev) => prev.map((x, i) => i === idx ? { ...x, vendor_code: e.target.value } : x))} />
                        ) : (
                          <select className="input" value={op.process_code} onChange={(e) => setOps((prev) => prev.map((x, i) => i === idx ? { ...x, process_code: e.target.value, line_code: '' } : x))}>
                            {processes.map((p) => <option key={p.process_code} value={p.process_code}>{p.process_name}</option>)}
                          </select>
                        )}
                      </td>
                      <td>
                        {op.is_subcontract ? (
                          <input className="input tnum" type="number" min={0} style={{ width: 70 }} value={op.subcontract_lead_days} onChange={(e) => setOps((prev) => prev.map((x, i) => i === idx ? { ...x, subcontract_lead_days: Number(e.target.value) || 0 } : x))} />
                        ) : (
                          <select className="input" value={op.line_code} onChange={(e) => setOps((prev) => prev.map((x, i) => i === idx ? { ...x, line_code: e.target.value } : x))}>
                            <option value="">自动选兼容线</option>
                            {lines.filter((l) => compatLines.length === 0 || compatLines.includes(l.line_code)).map((l) => <option key={l.line_code} value={l.line_code}>{fmtLineLabel(l.line_code, l.line_name)}</option>)}
                          </select>
                        )}
                      </td>
                      <td><input className="input tnum" type="number" step={0.5} min={0} style={{ width: 60 }} value={op.wait_after_hours} onChange={(e) => setOps((prev) => prev.map((x, i) => i === idx ? { ...x, wait_after_hours: Number(e.target.value) || 0 } : x))} /></td>
                      <td><button type="button" className="btn btn-xs btn-soft" onClick={() => setOps((prev) => prev.filter((_, i) => i !== idx))}>删除</button></td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
        </div>
      )}

      {tab === 'archetype' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="ds-card-box">
            <div style={{ display: 'flex', gap: 10, alignItems: 'center', flexWrap: 'wrap' }}>
              <label style={{ fontSize: 12.5, color: '#475569' }}>目标 SKU：</label>
              <select className="input" style={{ minWidth: 220 }} value={selectedSku} onChange={(e) => setSelectedSku(e.target.value)}>
                {skus.map((s) => <option key={s.sku_id} value={s.sku_id}>{s.sku_id} · {s.sku_name}</option>)}
              </select>
              <select className="input" value={modeDraft} onChange={(e) => setModeDraft(e.target.value)}>
                <option value="MTS">MTS（按预测备库）</option>
                <option value="MTO">MTO（按实单拉动）</option>
                <option value="ATO">ATO（按单总装）</option>
                <option value="ETO">ETO（项目制）</option>
              </select>
              <label style={{ display: 'inline-flex', alignItems: 'center', gap: 5, fontSize: 12.5 }}>
                <input type="checkbox" checked={dpDraft} onChange={(e) => setDpDraft(e.target.checked)} />
                解耦点半成品
              </label>
              <button type="button" className="btn btn-sm btn-primary" disabled={saving} onClick={() => void handleSaveArchetype()}>保存履约模式</button>
            </div>
          </div>

          <div className="ds-card-box">
            <strong style={{ display: 'block', marginBottom: 8, fontSize: 13 }}>联产品 / 副产品产出定义（{bomOutputs.length} 项）</strong>
            <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap', marginBottom: 10 }}>
              <select className="input" value={newOutSku} onChange={(e) => setNewOutSku(e.target.value)}>
                {skus.filter((s) => s.sku_id !== selectedSku).map((s) => <option key={s.sku_id} value={s.sku_id}>{s.sku_id} · {s.sku_name}</option>)}
              </select>
              <select className="input" value={newOutType} onChange={(e) => setNewOutType(e.target.value as 'co_product' | 'by_product')}>
                <option value="co_product">联产品</option>
                <option value="by_product">副产品</option>
              </select>
              <input className="input tnum" type="number" step={0.05} min={0.01} style={{ width: 80 }} value={newOutYield} onChange={(e) => setNewOutYield(Number(e.target.value) || 0)} title="产出率" />
              <input className="input tnum" type="number" step={0.05} min={0} max={1} style={{ width: 80 }} value={newOutCost} onChange={(e) => setNewOutCost(Number(e.target.value) || 0)} title="成本分摊比" />
              <button type="button" className="btn btn-sm btn-soft" disabled={saving} onClick={() => void handleAddBomOutput()}>+ 添加联副产</button>
            </div>
            {bomOutputs.length === 0 ? (
              <div className="sub-text">暂无联副产品产出记录。</div>
            ) : (
              <table className="v3-table">
                <thead><tr><th>产出 SKU</th><th>类型</th><th className="num">产出率</th><th className="num">成本分摊比</th><th>操作</th></tr></thead>
                <tbody>
                  {bomOutputs.map((bo) => (
                    <tr key={bo.id}>
                      <td>{bo.output_sku_id}</td>
                      <td>{bo.output_type === 'co_product' ? '联产品' : '副产品'}</td>
                      <td className="num tnum">{bo.yield_ratio}</td>
                      <td className="num tnum">{bo.cost_alloc_ratio}</td>
                      <td><button type="button" className="btn btn-xs btn-soft" disabled={saving} onClick={() => void handleDeleteBomOutput(bo.id)}>删除</button></td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </div>
        </div>
      )}
    </SlideDrawer>
  );
}
