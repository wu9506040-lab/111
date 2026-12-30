import { useCallback, useEffect, useState } from 'react';
import { apiDelete, apiGet, apiPost } from '../../api/client';
import { useAppContext } from '../../store/AppContext';
import { SlideDrawer } from '../SlideDrawer';

interface EffectiveEntry {
  key: string;
  value: unknown;
  provenance: string;
  core_value: unknown;
  pack_value: unknown;
  tenant_value: unknown;
}
interface PluginItem {
  key: string;
  name: string;
  domain: string;
  source: string;
  mode: string;
  enabled: boolean;
}
interface UdfDef {
  id: number;
  entity_type: string;
  attr_key: string;
  attr_label: string;
  data_type: string;
  enum_options: string[];
  is_changeover_dim: boolean;
}
interface AttrChgRule {
  id: number;
  attr_key: string;
  from_val: string;
  to_val: string;
  changeover_min: number;
  requires_clean: boolean;
}
interface ScopedRule {
  id: number;
  rule_key: string;
  scope: Record<string, string>;
  value: unknown;
  priority: number;
  description?: string;
}

export function PlatformExtensibilityDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { pushToast } = useAppContext();
  const [tab, setTab] = useState<'config' | 'udf' | 'rules'>('config');
  const [cfgPack, setCfgPack] = useState('');
  const [cfgSummary, setCfgSummary] = useState({ core_count: 0, pack_count: 0, tenant_override_count: 0 });
  const [cfgEntries, setCfgEntries] = useState<EffectiveEntry[]>([]);
  const [plugins, setPlugins] = useState<PluginItem[]>([]);
  const [udfDefs, setUdfDefs] = useState<UdfDef[]>([]);
  const [chgRules, setChgRules] = useState<AttrChgRule[]>([]);
  const [scopedRules, setScopedRules] = useState<ScopedRule[]>([]);
  const [demandMode, setDemandMode] = useState('mts_history');
  const [newKey, setNewKey] = useState('');
  const [newLabel, setNewLabel] = useState('');
  const [newType, setNewType] = useState<'text' | 'number' | 'enum' | 'boolean'>('enum');
  const [newOpts, setNewOpts] = useState('A,B,C');
  const [newIsChg, setNewIsChg] = useState(true);
  const [chgAttr, setChgAttr] = useState('');
  const [chgFrom, setChgFrom] = useState('');
  const [chgTo, setChgTo] = useState('');
  const [chgMin, setChgMin] = useState(30);
  const [chgClean, setChgClean] = useState(false);
  const [rKey, setRKey] = useState('shelf_life_min_pct');
  const [rCat, setRCat] = useState('');
  const [rChan, setRChan] = useState('');
  const [rVal, setRVal] = useState('70');
  const [saving, setSaving] = useState(false);

  const loadAll = useCallback(async () => {
    try {
      const [cRes, pRes, uRes, crRes, srRes, rfRes] = await Promise.all([
        apiGet<{ active_pack_id: string; summary: { core_count: number; pack_count: number; tenant_override_count: number }; entries: Record<string, EffectiveEntry> }>('/platform/effective-config'),
        apiGet<{ items: PluginItem[] }>('/platform/constraints'),
        apiGet<{ items: UdfDef[] }>('/platform/udf/definitions'),
        apiGet<{ items: AttrChgRule[] }>('/platform/udf/changeover-rules'),
        apiGet<{ items: ScopedRule[] }>('/platform/scoped-rules'),
        apiGet<{ demand_mode: string }>('/platform/demand/rolling-forecast'),
      ]);
      setCfgPack(cRes.active_pack_id || '');
      setCfgSummary(cRes.summary || { core_count: 0, pack_count: 0, tenant_override_count: 0 });
      setCfgEntries(Object.values(cRes.entries || {}));
      setPlugins(pRes.items || []);
      const uList = uRes.items || [];
      setUdfDefs(uList);
      setChgAttr((prev) => prev || uList.find((x) => x.is_changeover_dim)?.attr_key || '');
      setChgRules(crRes.items || []);
      setScopedRules(srRes.items || []);
      setDemandMode(rfRes.demand_mode || 'mts_history');
    } catch (e) {
      pushToast('err', e instanceof Error ? e.message : '加载平台扩展底座失败');
    }
  }, [pushToast]);

  useEffect(() => { if (open) void loadAll(); }, [open, loadAll]);

  const handleAddUdf = async () => {
    if (!newKey.trim() || !newLabel.trim()) return;
    setSaving(true);
    try {
      await apiPost('/platform/udf/definitions', {
        entity_type: 'sku', attr_key: newKey.trim(), attr_label: newLabel.trim(), data_type: newType,
        enum_options: newType === 'enum' ? newOpts.split(',').map((s) => s.trim()).filter(Boolean) : [],
        is_changeover_dim: newIsChg, show_in_table: true,
      });
      setNewKey(''); setNewLabel('');
      await loadAll();
      pushToast('ok', '已创建自定义工程属性');
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '创建失败'); }
    finally { setSaving(false); }
  };

  const handleAddChg = async () => {
    if (!chgAttr || !chgFrom.trim() || !chgTo.trim()) return;
    setSaving(true);
    try {
      await apiPost('/platform/udf/changeover-rules', {
        attr_key: chgAttr, from_val: chgFrom.trim(), to_val: chgTo.trim(), changeover_min: chgMin, requires_clean: chgClean,
      });
      setChgFrom(''); setChgTo('');
      await loadAll();
      pushToast('ok', '已保存属性非对称换线规则');
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '保存失败'); }
    finally { setSaving(false); }
  };

  const handleAddScoped = async () => {
    if (!rKey.trim()) return;
    const scope: Record<string, string> = {};
    if (rCat.trim()) scope.category = rCat.trim();
    if (rChan.trim()) scope.channel = rChan.trim();
    setSaving(true);
    try {
      await apiPost('/platform/scoped-rules', { rule_key: rKey.trim(), scope, value: Number.isNaN(Number(rVal)) ? rVal : Number(rVal), priority: 10 });
      setRCat(''); setRChan('');
      await loadAll();
      pushToast('ok', '已新增条件作用域规则');
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '保存失败'); }
    finally { setSaving(false); }
  };

  return (
    <SlideDrawer open={open} onClose={onClose} title="SaaS 可扩展底座控制台" subtitle="三层配置继承溯源 · 统一约束插件中心 · 自定义工程属性 & 通用换线矩阵 · 条件规则" width={880}>
      <div style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
        <button type="button" className={`btn btn-sm ${tab === 'config' ? 'btn-primary' : 'btn-soft'}`} onClick={() => setTab('config')}>① 三层配置溯源 &amp; 约束插件</button>
        <button type="button" className={`btn btn-sm ${tab === 'udf' ? 'btn-primary' : 'btn-soft'}`} onClick={() => setTab('udf')}>② 自定义属性 &amp; 非对称换线</button>
        <button type="button" className={`btn btn-sm ${tab === 'rules' ? 'btn-primary' : 'btn-soft'}`} onClick={() => setTab('rules')}>③ 条件规则 &amp; 需求双模</button>
      </div>

      {tab === 'config' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="ds-card-box ds-row-between">
            <span style={{ fontSize: 13 }}>当前行业包：<strong>{cfgPack || '—'}</strong> · 需求模式：<strong>{demandMode === 'mto_rolling_forecast' ? '大客户滚动预测' : '历史出货 MTS'}</strong></span>
            <div className="ds-chip-bar">
              <span className="pill pill-neutral">内核默认 {cfgSummary.core_count}</span>
              <span className="pill pill-info">行业包 {cfgSummary.pack_count}</span>
              <span className="pill pill-ok">租户覆盖 {cfgSummary.tenant_override_count}</span>
            </div>
          </div>
          <div className="ds-card-box">
            <strong style={{ display: 'block', marginBottom: 6, fontSize: 13 }}>三层继承生效参数（Core → Pack → Tenant）</strong>
            <table className="v3-table">
              <thead><tr><th>参数键</th><th>生效值</th><th>来源层级</th><th>内核值</th><th>行业包值</th></tr></thead>
              <tbody>
                {cfgEntries.map((e) => (
                  <tr key={e.key}>
                    <td className="tnum"><strong>{e.key}</strong></td>
                    <td className="tnum">{String(e.value ?? '—')}</td>
                    <td><span className={`pill ${e.provenance === 'tenant' ? 'pill-ok' : e.provenance.startsWith('pack:') ? 'pill-info' : 'pill-neutral'}`}>{e.provenance === 'tenant' ? '租户覆盖' : e.provenance.startsWith('pack:') ? e.provenance.replace('pack:', '行业包:') : '内核默认'}</span></td>
                    <td className="tnum">{String(e.core_value ?? '—')}</td>
                    <td className="tnum">{String(e.pack_value ?? '—')}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="ds-card-box">
            <strong style={{ display: 'block', marginBottom: 6, fontSize: 13 }}>统一约束插件注册中心（{plugins.length} 项）</strong>
            <table className="v3-table">
              <thead><tr><th>插件名</th><th>来源</th><th>业务域</th><th>模式</th><th>状态</th></tr></thead>
              <tbody>
                {plugins.slice(0, 24).map((p) => (
                  <tr key={p.key}>
                    <td><strong>{p.name}</strong></td>
                    <td>{p.source}</td>
                    <td>{p.domain}</td>
                    <td>{p.mode}</td>
                    <td><span className={`pill ${p.enabled ? 'pill-ok' : 'pill-neutral'}`}>{p.enabled ? '启用' : '关闭'}</span></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'udf' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="ds-card-box">
            <strong style={{ display: 'block', marginBottom: 8, fontSize: 13 }}>SKU 自定义工程属性（{udfDefs.length} 项）</strong>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginBottom: 10 }}>
              <input className="input" placeholder="字段键(如 clean_grade)" style={{ width: 140 }} value={newKey} onChange={(e) => setNewKey(e.target.value)} />
              <input className="input" placeholder="显示名(如 洁净等级)" style={{ width: 130 }} value={newLabel} onChange={(e) => setNewLabel(e.target.value)} />
              <select className="input" value={newType} onChange={(e) => setNewType(e.target.value as 'text' | 'number' | 'enum' | 'boolean')}>
                <option value="enum">枚举</option><option value="text">文本</option><option value="number">数值</option><option value="boolean">布尔</option>
              </select>
              {newType === 'enum' && <input className="input" placeholder="选项逗号分隔" style={{ width: 120 }} value={newOpts} onChange={(e) => setNewOpts(e.target.value)} />}
              <label style={{ fontSize: 12, display: 'inline-flex', gap: 4, alignItems: 'center' }}><input type="checkbox" checked={newIsChg} onChange={(e) => setNewIsChg(e.target.checked)} />参与换线</label>
              <button type="button" className="btn btn-sm btn-primary" disabled={saving} onClick={() => void handleAddUdf()}>+ 添加属性</button>
            </div>
            <table className="v3-table">
              <thead><tr><th>键</th><th>名称</th><th>类型</th><th>选项</th><th>换线维度</th><th>操作</th></tr></thead>
              <tbody>
                {udfDefs.map((u) => (
                  <tr key={`${u.entity_type}.${u.attr_key}`}>
                    <td><strong>{u.attr_key}</strong></td><td>{u.attr_label}</td><td>{u.data_type}</td><td>{u.enum_options.join('/') || '—'}</td><td>{u.is_changeover_dim ? '是' : '否'}</td>
                    <td><button type="button" className="btn btn-xs btn-soft" onClick={() => void apiDelete(`/platform/udf/definitions/${u.entity_type}/${u.attr_key}`).then(loadAll)}>删除</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="ds-card-box">
            <strong style={{ display: 'block', marginBottom: 8, fontSize: 13 }}>非对称属性换线矩阵（A→B ≠ B→A）</strong>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginBottom: 10 }}>
              <select className="input" value={chgAttr} onChange={(e) => setChgAttr(e.target.value)}>
                <option value="">选择属性</option>
                {udfDefs.map((u) => <option key={u.attr_key} value={u.attr_key}>{u.attr_label}</option>)}
              </select>
              <input className="input" placeholder="从(如 C)" style={{ width: 80 }} value={chgFrom} onChange={(e) => setChgFrom(e.target.value)} />
              <input className="input" placeholder="到(如 A)" style={{ width: 80 }} value={chgTo} onChange={(e) => setChgTo(e.target.value)} />
              <input className="input tnum" type="number" min={0} style={{ width: 76 }} value={chgMin} onChange={(e) => setChgMin(Number(e.target.value) || 0)} />
              <label style={{ fontSize: 12, display: 'inline-flex', gap: 4, alignItems: 'center' }}><input type="checkbox" checked={chgClean} onChange={(e) => setChgClean(e.target.checked)} />需清洗</label>
              <button type="button" className="btn btn-sm btn-soft" disabled={saving || !chgAttr} onClick={() => void handleAddChg()}>+ 添加规则</button>
            </div>
            <table className="v3-table">
              <thead><tr><th>属性</th><th>切换方向</th><th className="num">耗时(分)</th><th>清洗</th><th>操作</th></tr></thead>
              <tbody>
                {chgRules.map((cr) => (
                  <tr key={cr.id}>
                    <td>{cr.attr_key}</td><td>{cr.from_val} → {cr.to_val}</td><td className="num tnum">{cr.changeover_min}</td><td>{cr.requires_clean ? '是' : '否'}</td>
                    <td><button type="button" className="btn btn-xs btn-soft" onClick={() => void apiDelete(`/platform/udf/changeover-rules/${cr.id}`).then(loadAll)}>删除</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}

      {tab === 'rules' && (
        <div className="ds-card-box">
          <strong style={{ display: 'block', marginBottom: 8, fontSize: 13 }}>条件作用域规则（按特异性与优先级覆盖）</strong>
          <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginBottom: 10 }}>
            <input className="input" placeholder="规则键" style={{ width: 150 }} value={rKey} onChange={(e) => setRKey(e.target.value)} />
            <input className="input" placeholder="品类条件(可选)" style={{ width: 120 }} value={rCat} onChange={(e) => setRCat(e.target.value)} />
            <input className="input" placeholder="渠道条件(可选)" style={{ width: 120 }} value={rChan} onChange={(e) => setRChan(e.target.value)} />
            <input className="input" placeholder="目标值" style={{ width: 90 }} value={rVal} onChange={(e) => setRVal(e.target.value)} />
            <button type="button" className="btn btn-sm btn-primary" disabled={saving} onClick={() => void handleAddScoped()}>+ 添加规则</button>
          </div>
          <table className="v3-table">
            <thead><tr><th>规则键</th><th>作用域条件</th><th>目标值</th><th>优先级</th><th>操作</th></tr></thead>
            <tbody>
              {scopedRules.map((sr) => (
                <tr key={sr.id}>
                  <td><strong>{sr.rule_key}</strong></td><td>{JSON.stringify(sr.scope)}</td><td className="tnum">{String(sr.value)}</td><td className="tnum">{sr.priority}</td>
                  <td><button type="button" className="btn btn-xs btn-soft" onClick={() => void apiDelete(`/platform/scoped-rules/${sr.id}`).then(loadAll)}>删除</button></td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </SlideDrawer>
  );
}
