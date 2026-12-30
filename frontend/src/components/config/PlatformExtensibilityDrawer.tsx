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
interface TenantItem {
  tenant_slug: string;
  display_name: string;
  industry_pack_id: string;
  tenant_type: string;
  parent_tenant: string;
  status: string;
  is_default: boolean;
  storage_label: string;
}
interface ErpRecipeSummary {
  recipe_id: string;
  erp_name: string;
  vendor: string;
  auth_mode: string;
  api_protocol: string;
  entity_field_counts: Record<string, number>;
  uom_preset_count: number;
  outbox_event_types: string[];
}
interface ErpPreviewResult {
  recipe_id: string;
  entity_type: string;
  mapped_rows: Record<string, unknown>[];
  matched_fields: string[];
  unmapped_source_fields: string[];
}
interface HierarchyNodeItem {
  node_id: string;
  node_name: string;
  parent_id: string;
  level: number;
  weight: number;
}
interface DisaggResult {
  parent_node_id: string;
  target_total: number;
  allocated_sum: number;
  leaves: Array<{ node_id: string; node_name: string; weight: number; locked: boolean; allocated_qty: number }>;
}

const ERP_SAMPLE_SKU_ROWS: Record<string, Record<string, unknown>[]> = {
  kingdee_k3cloud: [{ FNumber: 'KD-001', FName: '伺服电机模组', 'FMaterialGroup.FName': '精密机电', 'FBaseUnitId.FName': '台', FRefCost: 420.5, FCustomExt: 'X' }],
  yonyou_u8: [{ cInvCode: 'YY-101', cInvName: '彩盒包装纸', cInvCName: '包装材料', cComUnitName: '张', iInvSPrice: 3.8, cFree1: 'EXTRA' }],
  sap_s4hana: [{ MATNR: 'SAP-9001', MAKTX: '工业树脂颗粒', MATKL: '原料化工', MEINS: 'KG', STPRS: 18.2, ZZ_USER: 'U1' }],
};

export function PlatformExtensibilityDrawer({ open, onClose }: { open: boolean; onClose: () => void }) {
  const { pushToast } = useAppContext();
  const [tab, setTab] = useState<'config' | 'udf' | 'rules' | 'scale'>('config');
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
  const [tenants, setTenants] = useState<TenantItem[]>([]);
  const [tSlug, setTSlug] = useState('');
  const [tName, setTName] = useState('');
  const [tPack, setTPack] = useState('discrete_mfg');
  const [erpRecipes, setErpRecipes] = useState<ErpRecipeSummary[]>([]);
  const [erpPreview, setErpPreview] = useState<ErpPreviewResult | null>(null);
  const [hierDim, setHierDim] = useState<'org' | 'product' | 'channel' | 'geo'>('org');
  const [hierNodes, setHierNodes] = useState<HierarchyNodeItem[]>([]);
  const [hId, setHId] = useState('');
  const [hName, setHName] = useState('');
  const [hParent, setHParent] = useState('');
  const [hWeight, setHWeight] = useState(1);
  const [dParent, setDParent] = useState('');
  const [dTotal, setDTotal] = useState(1000);
  const [disaggRes, setDisaggRes] = useState<DisaggResult | null>(null);

  const loadAll = useCallback(async () => {
    try {
      const [cRes, pRes, uRes, crRes, srRes, rfRes, tRes, eRes, hRes] = await Promise.all([
        apiGet<{ active_pack_id: string; summary: { core_count: number; pack_count: number; tenant_override_count: number }; entries: Record<string, EffectiveEntry> }>('/platform/effective-config'),
        apiGet<{ items: PluginItem[] }>('/platform/constraints'),
        apiGet<{ items: UdfDef[] }>('/platform/udf/definitions'),
        apiGet<{ items: AttrChgRule[] }>('/platform/udf/changeover-rules'),
        apiGet<{ items: ScopedRule[] }>('/platform/scoped-rules'),
        apiGet<{ demand_mode: string }>('/platform/demand/rolling-forecast'),
        apiGet<{ items: TenantItem[] }>('/platform/tenants'),
        apiGet<{ items: ErpRecipeSummary[] }>('/platform/erp-recipes'),
        apiGet<{ nodes: HierarchyNodeItem[] }>(`/platform/hierarchy/${hierDim}`),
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
      setTenants(tRes.items || []);
      setErpRecipes(eRes.items || []);
      const hList = hRes.nodes || [];
      setHierNodes(hList);
      setDParent((prev) => (hList.some((x) => x.node_id === prev) ? prev : hList[0]?.node_id || ''));
    } catch (e) {
      pushToast('err', e instanceof Error ? e.message : '加载平台扩展底座失败');
    }
  }, [pushToast, hierDim]);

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

  const handleCreateTenant = async () => {
    if (!tSlug.trim() || !tName.trim()) return;
    setSaving(true);
    try {
      await apiPost('/platform/tenants', { tenant_slug: tSlug.trim(), display_name: tName.trim(), industry_pack_id: tPack });
      setTSlug(''); setTName('');
      await loadAll();
      pushToast('ok', '已创建隔离租户工作空间');
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '创建租户失败'); }
    finally { setSaving(false); }
  };

  const handleCloneTenant = async (slug: string) => {
    const tgt = `${slug === 'default' ? 'main' : slug}_sim_${Math.floor(Date.now() % 10000)}`;
    setSaving(true);
    try {
      await apiPost(`/platform/tenants/${slug}/clone`, { target_slug: tgt, display_name: `${slug} 沙盘` });
      await loadAll();
      pushToast('ok', `已克隆沙盘租户 ${tgt}`);
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '克隆失败'); }
    finally { setSaving(false); }
  };

  const handlePreviewErp = async (recipeId: string) => {
    try {
      const res = await apiPost<ErpPreviewResult>(`/platform/erp-recipes/${recipeId}/preview-map`, {
        entity_type: 'sku',
        sample_rows: ERP_SAMPLE_SKU_ROWS[recipeId] || [],
      });
      setErpPreview(res);
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '映射预览失败'); }
  };

  const handleAddHierNode = async () => {
    if (!hId.trim() || !hName.trim()) return;
    setSaving(true);
    try {
      await apiPost(`/platform/hierarchy/${hierDim}/nodes`, {
        node_id: hId.trim(), node_name: hName.trim(), parent_id: hParent.trim(), weight: hWeight,
      });
      setHId(''); setHName('');
      await loadAll();
      pushToast('ok', '已保存计划层级节点');
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '保存节点失败'); }
    finally { setSaving(false); }
  };

  const handleDisaggregate = async () => {
    if (!dParent) return;
    try {
      const res = await apiPost<DisaggResult>(`/platform/hierarchy/${hierDim}/disaggregate`, {
        parent_node_id: dParent, target_total: dTotal, mode: 'weight',
      });
      setDisaggRes(res);
    } catch (e) { pushToast('err', e instanceof Error ? e.message : '分摊计算失败'); }
  };

  return (
    <SlideDrawer open={open} onClose={onClose} title="SaaS 可扩展底座控制台" subtitle="三层配置继承溯源 · 统一约束插件中心 · 自定义工程属性 & 通用换线矩阵 · 条件规则" width={880}>
      <div style={{ display: 'flex', gap: 8, marginBottom: 14, flexWrap: 'wrap' }}>
        <button type="button" className={`btn btn-sm ${tab === 'config' ? 'btn-primary' : 'btn-soft'}`} onClick={() => setTab('config')}>① 三层配置溯源 &amp; 约束插件</button>
        <button type="button" className={`btn btn-sm ${tab === 'udf' ? 'btn-primary' : 'btn-soft'}`} onClick={() => setTab('udf')}>② 自定义属性 &amp; 非对称换线</button>
        <button type="button" className={`btn btn-sm ${tab === 'rules' ? 'btn-primary' : 'btn-soft'}`} onClick={() => setTab('rules')}>③ 条件规则 &amp; 需求双模</button>
        <button type="button" className={`btn btn-sm ${tab === 'scale' ? 'btn-primary' : 'btn-soft'}`} onClick={() => setTab('scale')}>④ 多租户 · ERP 配方 · 多维层级</button>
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

      {tab === 'scale' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 14 }}>
          <div className="ds-card-box">
            <strong style={{ display: 'block', marginBottom: 8, fontSize: 13 }}>多租户工作空间隔离（PG Schema / SQLite 独立库）</strong>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginBottom: 10 }}>
              <input className="input" placeholder="租户标识(如 plant_east)" style={{ width: 150 }} value={tSlug} onChange={(e) => setTSlug(e.target.value)} />
              <input className="input" placeholder="显示名称(如 华东工厂)" style={{ width: 150 }} value={tName} onChange={(e) => setTName(e.target.value)} />
              <select className="input" value={tPack} onChange={(e) => setTPack(e.target.value)}>
                <option value="discrete_mfg">离散制造</option>
                <option value="fmcg_food">食品快消</option>
                <option value="process_chem">流程化工</option>
              </select>
              <button type="button" className="btn btn-sm btn-primary" disabled={saving} onClick={() => void handleCreateTenant()}>+ 新建租户</button>
            </div>
            <table className="v3-table">
              <thead><tr><th>标识</th><th>名称</th><th>行业包</th><th>类型</th><th>存储位置</th><th>操作</th></tr></thead>
              <tbody>
                {tenants.map((t) => (
                  <tr key={t.tenant_slug}>
                    <td><strong>{t.tenant_slug}</strong></td>
                    <td>{t.display_name}</td>
                    <td>{t.industry_pack_id}</td>
                    <td><span className={`pill ${t.tenant_type === 'sandbox' ? 'pill-info' : 'pill-ok'}`}>{t.tenant_type === 'sandbox' ? '沙盘' : '生产'}</span></td>
                    <td className="tnum">{t.storage_label}</td>
                    <td style={{ display: 'flex', gap: 6 }}>
                      <button type="button" className="btn btn-xs btn-soft" disabled={saving} onClick={() => void handleCloneTenant(t.tenant_slug)}>克隆沙盘</button>
                      {!t.is_default && (
                        <button type="button" className="btn btn-xs btn-soft" disabled={saving} onClick={() => void apiDelete(`/platform/tenants/${t.tenant_slug}`).then(loadAll)}>删除</button>
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="ds-card-box">
            <strong style={{ display: 'block', marginBottom: 8, fontSize: 13 }}>ERP / MES 预置适配配方（金蝶 · 用友 · SAP）</strong>
            <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(230px, 1fr))', gap: 10 }}>
              {erpRecipes.map((r) => (
                <div key={r.recipe_id} style={{ border: '1px solid var(--border)', borderRadius: 8, padding: 10 }}>
                  <div style={{ fontWeight: 600, fontSize: 13 }}>{r.erp_name}</div>
                  <div style={{ fontSize: 12, color: 'var(--text-muted)', margin: '4px 0 8px' }}>{r.auth_mode} · {r.api_protocol}</div>
                  <div style={{ fontSize: 11, marginBottom: 8 }}>SKU {r.entity_field_counts.sku ?? 0} 字段 · 库存 {r.entity_field_counts.inventory ?? 0} · 订单 {r.entity_field_counts.sales_order ?? 0}</div>
                  <button type="button" className="btn btn-xs btn-soft" onClick={() => void handlePreviewErp(r.recipe_id)}>一键试映射预览</button>
                </div>
              ))}
            </div>
            {erpPreview && (
              <div style={{ marginTop: 10, padding: 8, borderRadius: 6, background: 'var(--surface-soft)', fontSize: 12 }}>
                <div><strong>{erpPreview.recipe_id}</strong> 预览映射结果（未映射源字段：{erpPreview.unmapped_source_fields.join(', ') || '无'}）</div>
                <pre style={{ margin: '6px 0 0', whiteSpace: 'pre-wrap' }}>{JSON.stringify(erpPreview.mapped_rows, null, 2)}</pre>
              </div>
            )}
          </div>

          <div className="ds-card-box">
            <div className="ds-row-between" style={{ marginBottom: 8 }}>
              <strong style={{ fontSize: 13 }}>动态多维计划层级与自顶向下分摊</strong>
              <select className="input" value={hierDim} onChange={(e) => setHierDim(e.target.value as 'org' | 'product' | 'channel' | 'geo')}>
                <option value="org">组织 (org)</option>
                <option value="product">产品 (product)</option>
                <option value="channel">渠道 (channel)</option>
                <option value="geo">区域 (geo)</option>
              </select>
            </div>
            <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap', alignItems: 'center', marginBottom: 10 }}>
              <input className="input" placeholder="节点ID" style={{ width: 100 }} value={hId} onChange={(e) => setHId(e.target.value)} />
              <input className="input" placeholder="节点名称" style={{ width: 120 }} value={hName} onChange={(e) => setHName(e.target.value)} />
              <input className="input" placeholder="父节点(可选)" style={{ width: 110 }} value={hParent} onChange={(e) => setHParent(e.target.value)} />
              <input className="input tnum" type="number" min={0} step={0.1} style={{ width: 72 }} value={hWeight} onChange={(e) => setHWeight(Number(e.target.value) || 0)} />
              <button type="button" className="btn btn-sm btn-primary" disabled={saving} onClick={() => void handleAddHierNode()}>+ 添加节点</button>
            </div>
            <table className="v3-table">
              <thead><tr><th>层级</th><th>节点 ID</th><th>名称</th><th>父节点</th><th className="num">权重</th><th>操作</th></tr></thead>
              <tbody>
                {hierNodes.map((n) => (
                  <tr key={n.node_id}>
                    <td className="tnum">L{n.level}</td>
                    <td><strong>{n.node_id}</strong></td>
                    <td>{n.node_name}</td>
                    <td>{n.parent_id || '—'}</td>
                    <td className="num tnum">{n.weight}</td>
                    <td><button type="button" className="btn btn-xs btn-soft" onClick={() => void apiDelete(`/platform/hierarchy/${hierDim}/nodes/${n.node_id}`).then(loadAll)}>删除</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
            {hierNodes.length > 0 && (
              <div style={{ marginTop: 10, display: 'flex', gap: 6, alignItems: 'center', flexWrap: 'wrap' }}>
                <select className="input" value={dParent} onChange={(e) => setDParent(e.target.value)}>
                  {hierNodes.map((n) => <option key={n.node_id} value={n.node_id}>{n.node_name} ({n.node_id})</option>)}
                </select>
                <input className="input tnum" type="number" min={0} style={{ width: 100 }} value={dTotal} onChange={(e) => setDTotal(Number(e.target.value) || 0)} />
                <button type="button" className="btn btn-sm btn-soft" onClick={() => void handleDisaggregate()}>按权重分摊</button>
              </div>
            )}
            {disaggRes && (
              <div style={{ marginTop: 8, fontSize: 12 }}>
                目标 {disaggRes.target_total} / 分摊合计 {disaggRes.allocated_sum}：{disaggRes.leaves.map((l) => `${l.node_name}=${l.allocated_qty}`).join('，')}
              </div>
            )}
          </div>
        </div>
      )}
    </SlideDrawer>
  );
}
