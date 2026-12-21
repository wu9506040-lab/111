import { useCallback, useEffect, useState } from 'react';
import { apiGet, apiPost, apiPut } from '../api/client';
import { useAppContext, useUnitConfig } from '../store/AppContext';

interface PolicyTemplateItem {
  code: string;
  name: string;
  description: string;
  highlights: string[];
}

interface SharedPolicyResponse {
  active_template: string;
  updated_by: string;
  updated_at: string;
  templates: PolicyTemplateItem[];
  policy: {
    aps_edit_mode?: 'strict_sandbox' | 'protected_with_override' | 'direct_edit';
    sandbox_auto_navigate_aps?: boolean;
    default_regenerate_mode?: 'keep_locked' | 'clear_manual' | 'sync_demand_full';
    enable_ss_borrow_pool?: boolean;
    warehouse_mode?: 'auto' | 'multi_drp' | 'single';
    primary_unit?: string;
    enable_shelf_life_control?: boolean;
    channel_shelf_life_ka_pct?: number;
    channel_shelf_life_ecom_pct?: number;
    channel_shelf_life_clearance_pct?: number;
    changeover_mode?: 'allergen_cip' | 'color_scent_clean' | 'mold_tooling' | 'none';
    hold_stage_label?: string;
    freeze_mode?: 'fixed_days' | 'order_status' | 'hybrid';
    allow_freeze_gap_insert?: boolean;
    freeze_days: number;
    demand_fence_days: number;
    planning_fence_days: number;
    horizon_days: number;
    consumption_window_days: number;
    shelf_life_acceptance_ratio: number;
    safety_stock_days: number;
    transit_lead_days: number;
    moq_cases: number;
    lot_multiple_cases: number;
    process_scrap_rate: number;
    release_window_days: number;
    default_shift_hours: number;
    allow_implicit_baseline_overtime: boolean;
    overtime_cost_per_hour: number;
    cip_allergen_hours: number;
    same_family_setup_min: number;
    grace_early_days: number;
    grace_late_days: number;
    drp_transfer_priority: boolean;
    line_selection_strategy?: 'fastest_delivery' | 'lowest_changeover' | 'lowest_cost' | 'load_balance';
    multi_stage_enabled?: boolean;
    parallel_stations_enabled?: boolean;
    fefo_enabled?: boolean;
    qc_hold_hours_default?: number;
  };
}

export default function SharedPolicyPanel() {
  const { baseUom: _uom, rateUom: _rateUom } = useUnitConfig();
  const { currentUser, pushToast, refreshAll, canAct, roleDenyReason } = useAppContext();
  const [data, setData] = useState<SharedPolicyResponse | null>(null);
  const [draft, setDraft] = useState<SharedPolicyResponse['policy'] | null>(null);
  const [busy, setBusy] = useState('');

  const canEdit = canAct(['管理层', '数据管理员', '需求计划员', '排程主管']);
  const denyTip = roleDenyReason(['管理层', '数据管理员', '需求计划员', '排程主管']);

  const load = useCallback(() => {
    apiGet<SharedPolicyResponse>('/policies/shared')
      .then((res) => {
        setData(res);
        setDraft(res.policy);
      })
      .catch((e: Error) => pushToast('err', `统一计划策略加载失败：${e.message}`));
  }, [pushToast]);

  useEffect(() => {
    load();
  }, [load]);

  const handleApplyTemplate = async (code: string, name: string) => {
    setBusy(`tpl-${code}`);
    try {
      const res = await apiPost<SharedPolicyResponse>('/policies/shared/apply-template', {
        template_code: code,
        actor: currentUser.display_name,
      });
      setData(res);
      setDraft(res.policy);
      refreshAll();
      pushToast('ok', `已套用行业模板「${name}」，需求预测、净需求批量与 APS 排产规则已全局联动生效`);
    } catch (e: unknown) {
      pushToast('err', `套用模板失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setBusy('');
    }
  };

  const handleSave = async () => {
    if (!draft) return;
    setBusy('save');
    try {
      const res = await apiPut<SharedPolicyResponse>('/policies/shared', {
        updates: draft,
        actor: currentUser.display_name,
      });
      setData(res);
      setDraft(res.policy);
      refreshAll();
      pushToast('ok', '统一计划策略已保存：时界/冻结期、效期允收、批量损耗与换线规则已三端联动生效');
    } catch (e: unknown) {
      pushToast('err', `保存策略失败：${e instanceof Error ? e.message : '未知错误'}`);
    } finally {
      setBusy('');
    }
  };

  if (!data || !draft) {
    return <div className="card">正在加载统一计划策略中心…</div>;
  }

  const updateNum = <K extends keyof SharedPolicyResponse['policy']>(key: K, val: number) => {
    setDraft((prev) => (prev ? { ...prev, [key]: val } : prev));
  };

  const updateBool = <K extends keyof SharedPolicyResponse['policy']>(key: K, val: boolean) => {
    setDraft((prev) => (prev ? { ...prev, [key]: val } : prev));
  };

  return (
    <div data-shared-policy-center="1">
      <div className="card" style={{ marginBottom: 14 }}>
        <div className="card-head">
          <div>
            <h3 className="card-title">开箱即用 · 跨行业计划策略模板（5 大企业预设）</h3>
            <p className="sub-text" style={{ margin: '2px 0 0' }}>
              一套通用内核 + 可插拔配置积木：一键切换食品快消 / 短保乳饮 / 日化美妆 / 通用离散制造形态，全站 4 页与 AI 助手实时联动变身
            </p>
          </div>
          <div className="flex-row">
            <span className="pill pill-brand">最近更新：{data.updated_by}</span>
            <button
              type="button"
              className="btn btn-sm btn-primary"
              disabled={!canEdit || busy !== ''}
              title={denyTip || '保存全部自定义策略并触发三端联动重算'}
              data-policy-save-btn="1"
              onClick={() => void handleSave()}
            >
              {busy === 'save' ? '联动生效中…' : '保存全部策略并全局联动'}
            </button>
          </div>
        </div>

        <div className="policy-tpl-grid">
          {data.templates.map((tpl) => {
            const active = data.active_template === tpl.code;
            return (
              <div key={tpl.code} className={`policy-tpl-card ${active ? 'is-active' : ''}`} data-policy-tpl={tpl.code}>
                <div className="flex-between">
                  <strong>{tpl.name}</strong>
                  {active && <span className="pill pill-brand">当前生效</span>}
                </div>
                <div className="sub-text">{tpl.description}</div>
                <div className="flex-row" style={{ gap: 4 }}>
                  {tpl.highlights.map((h, i) => (
                    <span key={i} className="pill pill-neutral" style={{ fontSize: 10.5 }}>{h}</span>
                  ))}
                </div>
                <div style={{ marginTop: 'auto', paddingTop: 6 }}>
                  <button
                    type="button"
                    className={`btn btn-sm ${active ? '' : 'btn-soft'}`}
                    disabled={!canEdit || busy !== ''}
                    title={denyTip || `套用「${tpl.name}」`}
                    onClick={() => void handleApplyTemplate(tpl.code, tpl.name)}
                  >
                    {busy === `tpl-${tpl.code}` ? '套用中…' : active ? '重新套用默认参数' : '一键套用此模板'}
                  </button>
                </div>
              </div>
            );
          })}
        </div>
      </div>

      <div className="policy-layer-header" data-policy-layer="L0" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', margin: '14px 0 8px' }}>
        <div>
          <strong style={{ fontSize: 13.5 }}>L0 企业工作流与交互治理（Enterprise Workflow Governance）</strong>
          <span className="sub-text" style={{ marginLeft: 8 }}>按企业管理松紧度自由配置：排产防误触保护、点模拟自动跳排产、默认重排策略、单/多仓模式与计量单位</span>
        </div>
        <span className="pill pill-ok">L0 治理层</span>
      </div>

      <div className="policy-group-grid">
        <div className="policy-group-card">
          <div className="policy-group-head">
            <strong>0. 排产编辑防误触与沙箱工作流</strong>
            <span className="pill pill-ok">L0 · 协同安全</span>
          </div>
          <div className="policy-field-list">
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>排产编辑安全模式</strong>
                <small>严谨大厂可强制全走沙箱；默认只读防误触+允许临时解锁直改；敏捷小厂可直拖</small>
              </div>
              <div className="policy-field-ctrl">
                <select
                  className="ctx-select ctx-select-sm"
                  data-policy-input="aps_edit_mode"
                  value={draft.aps_edit_mode || 'protected_with_override'}
                  onChange={(e) =>
                    setDraft((prev) =>
                      prev
                        ? { ...prev, aps_edit_mode: e.target.value as NonNullable<SharedPolicyResponse['policy']['aps_edit_mode']> }
                        : prev,
                    )
                  }
                >
                  <option value="protected_with_override">正式只读 + 沙箱调产 + 临时直改</option>
                  <option value="strict_sandbox">严控模式：仅沙箱调产转正</option>
                  <option value="direct_edit">敏捷模式：正式版直接拖拽</option>
                </select>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>开启模拟/沙箱自动跳转至排产页</strong>
                <small>在经营总览/预测/库存页点「多因子沙箱」时，自动切至 14 天甘特图方便直接拖拽</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="checkbox"
                  data-policy-input="sandbox_auto_navigate_aps"
                  checked={draft.sandbox_auto_navigate_aps ?? true}
                  onChange={(e) => updateBool('sandbox_auto_navigate_aps', e.target.checked)}
                />
                <span className="sub-text">{(draft.sandbox_auto_navigate_aps ?? true) ? '自动跳排产' : '留在当前页'}</span>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>「按最新实况重排」默认档位</strong>
                <small>决定点击重新生成排产时的默认预选模式</small>
              </div>
              <div className="policy-field-ctrl">
                <select
                  className="ctx-select ctx-select-sm"
                  data-policy-input="default_regenerate_mode"
                  value={draft.default_regenerate_mode || 'keep_locked'}
                  onChange={(e) =>
                    setDraft((prev) =>
                      prev
                        ? { ...prev, default_regenerate_mode: e.target.value as NonNullable<SharedPolicyResponse['policy']['default_regenerate_mode']> }
                        : prev,
                    )
                  }
                >
                  <option value="keep_locked">保留冻结与锁单 · 局部重排</option>
                  <option value="clear_manual">清空人工拖拽 · 恢复最优初稿</option>
                  <option value="sync_demand_full">同步最新需求库存 · 重建工单</option>
                </select>
              </div>
            </div>
          </div>
        </div>

        <div className="policy-group-card">
          <div className="policy-group-head">
            <strong>0b. 组织架构、蓄水池与主计量单位</strong>
            <span className="pill pill-ok">L0 · 企业画像</span>
          </div>
          <div className="policy-field-list">
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>允许借用安全库存蓄水池削峰</strong>
                <small>排产超载时允许动用部分安全库存缓冲，并在淡日自动生成回补工单</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="checkbox"
                  data-policy-input="enable_ss_borrow_pool"
                  checked={draft.enable_ss_borrow_pool ?? true}
                  onChange={(e) => updateBool('enable_ss_borrow_pool', e.target.checked)}
                />
                <span className="sub-text">{(draft.enable_ss_borrow_pool ?? true) ? '允许借库回补' : '严禁动安全垫'}</span>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>仓储网络模式</strong>
                <small>单仓企业自动降级隐藏跨仓调拨与干线运费</small>
              </div>
              <div className="policy-field-ctrl">
                <select
                  className="ctx-select ctx-select-sm"
                  data-policy-input="warehouse_mode"
                  value={draft.warehouse_mode || 'auto'}
                  onChange={(e) =>
                    setDraft((prev) =>
                      prev ? { ...prev, warehouse_mode: e.target.value as NonNullable<SharedPolicyResponse['policy']['warehouse_mode']> } : prev,
                    )
                  }
                >
                  <option value="auto">自动检测（多仓协同 / 单仓自动降级）</option>
                  <option value="multi_drp">多仓 DRP 调拨协同</option>
                  <option value="single">单仓直发模式（隐藏跨仓）</option>
                </select>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>企业成品主计量单位</strong>
                <small>按行业选择成品统计单位（食品常用「箱」，离散常用「件/套」）</small>
              </div>
              <div className="policy-field-ctrl">
                <select
                  className="ctx-select ctx-select-sm"
                  data-policy-input="primary_unit"
                  value={draft.primary_unit || '箱'}
                  onChange={(e) => setDraft((prev) => (prev ? { ...prev, primary_unit: e.target.value } : prev))}
                >
                  <option value="箱">箱（食品/饮料/日化）</option>
                  <option value="件">件（离散/服装/包材）</option>
                  <option value="套">套（礼盒/组装件）</option>
                  <option value="托">托（大宗仓储）</option>
                </select>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div className="policy-layer-header" data-policy-layer="L1" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', margin: '14px 0 8px' }}>
        <div>
          <strong style={{ fontSize: 13.5 }}>L1 通用制造计划内核（Universal Planning Kernel）</strong>
          <span className="sub-text" style={{ marginLeft: 8 }}>跨行业通用排程与净需求规则：时界冻结、批量投放、多线选线权重与并发多工位</span>
        </div>
        <span className="pill pill-brand">L1 内核</span>
      </div>

      <div className="policy-group-grid">
        {/* 1. 三段时界与冻结区 */}
        <div className="policy-group-card">
          <div className="policy-group-head">
            <strong>1. 三段时界与车间冻结保护</strong>
            <span className="pill pill-brand">L1 · 需求 ↔ 排产</span>
          </div>
          <div className="policy-field-list">
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>车间冻结策略模式</strong>
                <small>不同行业差异巨大：快消常按 1–3 天混合冻结；机械/离散厂常按“已开工/已领料工单状态”冻结</small>
              </div>
              <div className="policy-field-ctrl">
                <select
                  className="ctx-select ctx-select-sm"
                  data-policy-input="freeze_mode"
                  value={draft.freeze_mode || 'hybrid'}
                  onChange={(e) =>
                    setDraft((prev) =>
                      prev
                        ? { ...prev, freeze_mode: e.target.value as NonNullable<SharedPolicyResponse['policy']['freeze_mode']> }
                        : prev,
                    )
                  }
                >
                  <option value="hybrid">混合冻结（按天 + 锁单，推荐）</option>
                  <option value="fixed_days">按固定日历天数硬冻结</option>
                  <option value="order_status">按工单执行状态冻结</option>
                </select>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>车间冻结窗口（D1–DN）</strong>
                <small>可按企业工艺灵活设为 0–7 天；0 天即不按日历硬封，仅按工单锁定态保护</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={0}
                  max={7}
                  data-policy-input="freeze_days"
                  value={draft.freeze_days}
                  onChange={(e) => updateNum('freeze_days', Math.max(0, Math.min(7, Number(e.target.value) || 0)))}
                />
                <span className="gov-unit">天</span>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>允许向冻结期空闲产能槽插单</strong>
                <small>开启后：冻结区内已下达工单仍锁死不动，但 D1–DN 剩余空产能允许紧急补单填入</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="checkbox"
                  data-policy-input="allow_freeze_gap_insert"
                  checked={draft.allow_freeze_gap_insert ?? false}
                  onChange={(e) => updateBool('allow_freeze_gap_insert', e.target.checked)}
                />
                <span className="sub-text">{(draft.allow_freeze_gap_insert ?? false) ? '允许空槽插单' : '严禁拖入冻结期'}</span>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>需求时界（实单主导期）</strong>
                <small>时界内以已确认客户实单为主，防止预测频繁波动</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={1}
                  max={14}
                  value={draft.demand_fence_days}
                  onChange={(e) => updateNum('demand_fence_days', Math.max(1, Math.min(14, Number(e.target.value) || 3)))}
                />
                <span className="gov-unit">天</span>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>实单冲销窗口</strong>
                <small>中期窗口内自动以实单冲减滚动预测，避免重复下单</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={3}
                  max={42}
                  data-policy-input="consumption_window_days"
                  value={draft.consumption_window_days ?? draft.planning_fence_days ?? 21}
                  onChange={(e) => updateNum('consumption_window_days', Math.max(3, Math.min(42, Number(e.target.value) || 21)))}
                />
                <span className="gov-unit">天</span>
              </div>
            </div>
          </div>
        </div>

        {/* 2. 多线选线策略、多工序与班次成本（L1） */}
        <div className="policy-group-card">
          <div className="policy-group-head">
            <strong>2. 多线选线权重与有限产能内核</strong>
            <span className="pill pill-brand">L1 · APS 内核</span>
          </div>
          <div className="policy-field-list">
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>多产线自动选线策略</strong>
                <small>当 SKU 具备主备多条产线时，求解器按此目标自动选线分流</small>
              </div>
              <div className="policy-field-ctrl">
                <select
                  className="ctx-select ctx-select-sm"
                  data-policy-input="line_selection_strategy"
                  value={draft.line_selection_strategy || 'fastest_delivery'}
                  onChange={(e) =>
                    setDraft((prev) =>
                      prev
                        ? {
                            ...prev,
                            line_selection_strategy: e.target.value as NonNullable<SharedPolicyResponse['policy']['line_selection_strategy']>,
                          }
                        : prev,
                    )
                  }
                >
                  <option value="fastest_delivery">最快交付优先</option>
                  <option value="lowest_changeover">最低换产清洗优先</option>
                  <option value="lowest_cost">最低加班成本优先</option>
                  <option value="load_balance">多线负载均衡优先</option>
                </select>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>多工序串联与并发多工位</strong>
                <small>开启后按「配料/加工 → 质检静置 → 灌装包装」多工序约束排程</small>
              </div>
              <div className="policy-field-ctrl">
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12 }}>
                  <input
                    type="checkbox"
                    checked={draft.multi_stage_enabled ?? true}
                    onChange={(e) => updateBool('multi_stage_enabled', e.target.checked)}
                  />
                  多工序
                </label>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12, marginLeft: 8 }}>
                  <input
                    type="checkbox"
                    checked={draft.parallel_stations_enabled ?? true}
                    onChange={(e) => updateBool('parallel_stations_enabled', e.target.checked)}
                  />
                  并发多工位
                </label>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>基线默认开启隐式加班</strong>
                <small>关闭时基准排产严格遵守正班工时（基线加班成本 ¥0），需加班时由排产员显式排班</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="checkbox"
                  data-policy-input="allow_implicit_baseline_overtime"
                  checked={draft.allow_implicit_baseline_overtime}
                  onChange={(e) => updateBool('allow_implicit_baseline_overtime', e.target.checked)}
                />
                <span className="sub-text">{draft.allow_implicit_baseline_overtime ? '允许隐式加班' : '严守正班(¥0)'}</span>
              </div>
            </div>
          </div>
        </div>
      </div>

      <div className="policy-layer-header" data-policy-layer="L2" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between', margin: '16px 0 8px' }}>
        <div>
          <strong style={{ fontSize: 13.5 }}>L2 行业特性可插拔配置包（Industry Feature Pack）</strong>
          <span className="sub-text" style={{ marginLeft: 8 }}>效期与分渠道允收开关（关闭即切离散库龄）、换产清洗模式（食品 CIP / 日化清罐 / 离散换模）与静置缓冲</span>
        </div>
        <span className="pill pill-warn">L2 行业插槽</span>
      </div>

      <div className="policy-group-grid">
        {/* 3. 效期与分渠道允收策略 */}
        <div className="policy-group-card">
          <div className="policy-group-head">
            <strong>3. 效期管控开关、分渠道允收与安全垫</strong>
            <span className="pill pill-warn">L2 · 库存 ↔ 净需求</span>
          </div>
          <div className="policy-field-list">
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>启用保质期 / 效期管控（食品/日化/医药）</strong>
                <small>关闭后，库存健康页自动切为离散制造「库龄呆滞监控」，隐藏临期红线</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="checkbox"
                  data-policy-input="enable_shelf_life_control"
                  checked={draft.enable_shelf_life_control ?? true}
                  onChange={(e) => updateBool('enable_shelf_life_control', e.target.checked)}
                />
                <span className="sub-text">{(draft.enable_shelf_life_control ?? true) ? '效期+渠道分级' : '已关(切库龄模式)'}</span>
              </div>
            </div>
            {(draft.enable_shelf_life_control ?? true) && (
              <div className="policy-field-row">
                <div className="policy-field-meta">
                  <strong>分渠道保质期允收分级（高端商超 / 电商 / 特通）</strong>
                  <small>跌破山姆/KA 红线自动提醒改配电商，提前 30 天保销售金额</small>
                </div>
                <div className="policy-field-ctrl" style={{ gap: 4 }}>
                  <input
                    type="number"
                    className="text-input gov-num-input tnum"
                    style={{ width: 54 }}
                    min={40}
                    max={90}
                    data-policy-input="channel_shelf_life_ka_pct"
                    value={draft.channel_shelf_life_ka_pct ?? 67}
                    onChange={(e) => updateNum('channel_shelf_life_ka_pct', Math.max(40, Math.min(90, Number(e.target.value) || 67)))}
                  />
                  <span className="gov-unit">KA%</span>
                  <input
                    type="number"
                    className="text-input gov-num-input tnum"
                    style={{ width: 54 }}
                    min={25}
                    max={80}
                    data-policy-input="channel_shelf_life_ecom_pct"
                    value={draft.channel_shelf_life_ecom_pct ?? 50}
                    onChange={(e) => updateNum('channel_shelf_life_ecom_pct', Math.max(25, Math.min(80, Number(e.target.value) || 50)))}
                  />
                  <span className="gov-unit">电商%</span>
                  <input
                    type="number"
                    className="text-input gov-num-input tnum"
                    style={{ width: 54 }}
                    min={15}
                    max={60}
                    data-policy-input="channel_shelf_life_clearance_pct"
                    value={draft.channel_shelf_life_clearance_pct ?? 33}
                    onChange={(e) => updateNum('channel_shelf_life_clearance_pct', Math.max(15, Math.min(60, Number(e.target.value) || 33)))}
                  />
                  <span className="gov-unit">特通%</span>
                </div>
              </div>
            )}
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>商超剩余保质期允收门槛</strong>
                <small>低于该比例的临期批次在净需求扣减中自动剔除并预警</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="number"
                  className="text-input gov-num-input is-decimal tnum"
                  min={0.15}
                  max={0.8}
                  step={0.05}
                  data-policy-input="shelf_life_acceptance_ratio"
                  value={draft.shelf_life_acceptance_ratio ?? 0.333}
                  onChange={(e) => updateNum('shelf_life_acceptance_ratio', Math.max(0.15, Math.min(0.8, Number(e.target.value) || 0.333)))}
                />
                <span className="gov-unit">比例</span>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>默认安全库存覆盖天数</strong>
                <small>驱动销售预测净需求及三仓缺货预警基线</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={1}
                  max={30}
                  data-policy-input="safety_stock_days"
                  value={draft.safety_stock_days}
                  onChange={(e) => updateNum('safety_stock_days', Math.max(1, Math.min(30, Number(e.target.value) || 7)))}
                />
                <span className="gov-unit">天</span>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>优先跨仓调拨（DRP）与 FEFO 效期先出</strong>
                <small>区域缺口优先跨仓调拨，发货与扣减严格遵守近效期先出</small>
              </div>
              <div className="policy-field-ctrl">
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12 }}>
                  <input
                    type="checkbox"
                    checked={draft.drp_transfer_priority}
                    onChange={(e) => updateBool('drp_transfer_priority', e.target.checked)}
                  />
                  DRP
                </label>
                <label style={{ display: 'inline-flex', alignItems: 'center', gap: 4, fontSize: 12, marginLeft: 8 }}>
                  <input
                    type="checkbox"
                    checked={draft.fefo_enabled ?? true}
                    onChange={(e) => updateBool('fefo_enabled', e.target.checked)}
                  />
                  FEFO
                </label>
              </div>
            </div>
          </div>
        </div>

        {/* 4. 批量成型、MOQ 与工艺损耗 */}
        <div className="policy-group-card">
          <div className="policy-group-head">
            <strong>4. 批量成型、最小起产与分层投放</strong>
            <span className="pill pill-ok">净需求 → 工单</span>
          </div>
          <div className="policy-field-list">
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>最小起产量（MOQ）</strong>
                <small>单笔补产工单低于起产量自动按最小起产批量放大</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={50}
                  max={5000}
                  step={50}
                  data-policy-input="moq_cases"
                  value={draft.moq_cases}
                  onChange={(e) => updateNum('moq_cases', Math.max(50, Number(e.target.value) || 200))}
                />
                <span className="gov-unit"> {_uom}</span>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>整锅 / 整罐投料倍数</strong>
                <small>生产工单自动向上圆整为工艺批量倍数</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={10}
                  max={1000}
                  step={10}
                  data-policy-input="lot_multiple_cases"
                  value={draft.lot_multiple_cases}
                  onChange={(e) => updateNum('lot_multiple_cases', Math.max(10, Number(e.target.value) || 50))}
                />
                <span className="gov-unit"> {_uom}</span>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>工艺损耗率与正式工单投放窗</strong>
                <small>近 {draft.release_window_days} 天内成型为正式生产工单（MO），远期为弹性计划订单</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={0}
                  max={0.15}
                  step={0.005}
                  value={draft.process_scrap_rate}
                  onChange={(e) => updateNum('process_scrap_rate', Math.max(0, Math.min(0.15, Number(e.target.value) || 0)))}
                />
                <span className="gov-unit">损耗</span>
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={3}
                  max={21}
                  value={draft.release_window_days}
                  onChange={(e) => updateNum('release_window_days', Math.max(3, Math.min(21, Number(e.target.value) || 7)))}
                />
                <span className="gov-unit">天投放</span>
              </div>
            </div>
          </div>
        </div>

        {/* 5. 换线/清洗模式与静置缓冲 */}
        <div className="policy-group-card">
          <div className="policy-group-head">
            <strong>5. 换线清洗模式、静置缓冲与工艺矩阵</strong>
            <span className="pill pill-violet">L2 · 行业工艺</span>
          </div>
          <div className="policy-field-list">
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>换产 / 清洗约束类型</strong>
                <small>自动适配食品过敏原 CIP、日化色号清罐或离散换模，联动「一键少换线排顺」</small>
              </div>
              <div className="policy-field-ctrl">
                <select
                  className="ctx-select ctx-select-sm"
                  data-policy-input="changeover_mode"
                  value={draft.changeover_mode || 'allergen_cip'}
                  onChange={(e) =>
                    setDraft((prev) =>
                      prev ? { ...prev, changeover_mode: e.target.value as NonNullable<SharedPolicyResponse['policy']['changeover_mode']> } : prev,
                    )
                  }
                >
                  <option value="allergen_cip">食品过敏原 + 口味 CIP 深洗</option>
                  <option value="color_scent_clean">日化/化工 色号香型清罐</option>
                  <option value="mold_tooling">离散制造 换模/换治具调机</option>
                  <option value="none">无特殊换产清洗约束</option>
                </select>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>半成品 / 冷却质检静置缓冲时长</strong>
                <small>前道工序完工后进入后道灌装/包装前的法定静置或抽检等待时间</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={0}
                  max={24}
                  step={0.5}
                  data-policy-input="qc_hold_hours_default"
                  value={draft.qc_hold_hours_default ?? 2}
                  onChange={(e) => updateNum('qc_hold_hours_default', Math.max(0, Math.min(24, Number(e.target.value) || 0)))}
                />
                <span className="gov-unit">小时</span>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>跨过敏原深度清洗（CIP）时长</strong>
                <small>坚果/乳制品/深色口味跨类换产强制插入深度清洗时间</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={0.5}
                  max={6}
                  step={0.5}
                  data-policy-input="cip_allergen_hours"
                  value={draft.cip_allergen_hours}
                  onChange={(e) => updateNum('cip_allergen_hours', Math.max(0.5, Math.min(6, Number(e.target.value) || 2)))}
                />
                <span className="gov-unit">小时</span>
              </div>
            </div>
            <div className="policy-field-row">
              <div className="policy-field-meta">
                <strong>加班单价与同系列快速换线</strong>
                <small>联动计算排产加班成本与普通换模耗时</small>
              </div>
              <div className="policy-field-ctrl">
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={200}
                  max={5000}
                  step={100}
                  value={draft.overtime_cost_per_hour}
                  onChange={(e) => updateNum('overtime_cost_per_hour', Math.max(200, Number(e.target.value) || 1240))}
                />
                <span className="gov-unit">元/h</span>
                <input
                  type="number"
                  className="text-input gov-num-input tnum"
                  min={5}
                  max={120}
                  step={5}
                  value={draft.same_family_setup_min}
                  onChange={(e) => updateNum('same_family_setup_min', Math.max(5, Number(e.target.value) || 20))}
                />
                <span className="gov-unit">分</span>
              </div>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
