import type { BasketItem, BasketItemPatch } from '../../store/AppContext';
import {
  FACTOR_LABEL,
  QUICK_EXAMPLES,
  SOURCE_TAG,
  paramChips,
  type EditDraft,
} from './globalSimHelpers';

export interface MttrScenarioResult {
  line_code: string;
  start_date: string;
  tiers: Array<{
    tier: string;
    label: string;
    hours: number;
    moved_mo_count: number;
    freeze_broken_count: number;
    late_jobs_delta: number;
    otd_delta_pct: number;
    schedule_stability_pct?: number;
    nervousness_level?: string;
    recommended_action: string;
  }>;
  alternative_lines: Array<{ line_code: string; line_name: string; load_pct: number; spare_pct: number }>;
  mttr_profile?: {
    sample_count?: number;
    p50_hours?: number;
    p80_hours?: number;
    spare_in_stock?: boolean;
    out_of_stock_parts?: Array<{ part_name: string; lead_time_hours: number }>;
  };
}

export interface GlobalSimBasketPanelProps {
  basket: BasketItem[];
  enabledItems: BasketItem[];
  running: boolean;
  clearBasket: () => Promise<unknown>;
  inputMode: 'cards' | 'text';
  setInputMode: (mode: 'cards' | 'text') => void;
  cardDemandCat: string;
  setCardDemandCat: (val: string) => void;
  cardDemandPct: number;
  setCardDemandPct: (val: number) => void;
  cardDemandWeeks: number;
  setCardDemandWeeks: (val: number) => void;
  cardCapLine: string;
  setCardCapLine: (val: string) => void;
  cardCapType: 'down' | 'overtime';
  setCardCapType: (val: 'down' | 'overtime') => void;
  cardCapHours: number;
  setCardCapHours: (val: number) => void;
  cardSupplyDays: number;
  setCardSupplyDays: (val: number) => void;
  cardCostPct: number;
  setCardCostPct: (val: number) => void;
  adding: boolean;
  handleAddStructured: (text: string) => Promise<void>;
  inputText: string;
  setInputText: (val: string) => void;
  handleAdd: () => Promise<void>;
  editingId: string | null;
  setEditingId: (val: string | null) => void;
  draft: EditDraft | null;
  setDraft: (val: EditDraft | null) => void;
  savingEdit: boolean;
  beginEdit: (it: BasketItem) => void;
  handleSaveEdit: (it: BasketItem) => Promise<void>;
  updateBasketItem: (itemId: string, patch: BasketItemPatch) => Promise<unknown>;
  removeBasketItem: (itemId: string) => Promise<unknown>;
  mttrLoadingId: string | null;
  mttrMap: Record<string, MttrScenarioResult>;
  handleFetchMttr: (it: BasketItem) => Promise<void>;
  splittingId: string | null;
  handleSplitCompound: (it: BasketItem) => Promise<void>;
  handleEvaluate: () => Promise<void>;
}

export function GlobalSimBasketPanel({
  basket,
  enabledItems,
  running,
  clearBasket,
  inputMode,
  setInputMode,
  cardDemandCat,
  setCardDemandCat,
  cardDemandPct,
  setCardDemandPct,
  cardDemandWeeks,
  setCardDemandWeeks,
  cardCapLine,
  setCardCapLine,
  cardCapType,
  setCardCapType,
  cardCapHours,
  setCardCapHours,
  cardSupplyDays,
  setCardSupplyDays,
  cardCostPct,
  setCardCostPct,
  adding,
  handleAddStructured,
  inputText,
  setInputText,
  handleAdd,
  editingId,
  setEditingId,
  draft,
  setDraft,
  savingEdit,
  beginEdit,
  handleSaveEdit,
  updateBasketItem,
  removeBasketItem,
  mttrLoadingId,
  mttrMap,
  handleFetchMttr,
  splittingId,
  handleSplitCompound,
  handleEvaluate,
}: GlobalSimBasketPanelProps) {
  return (
    <section className="v12-sb-panel v12-basket-panel" data-basket-panel="1">
      <div className="v12-panel-head">
        <div>
          <strong>事件篮子</strong>
          <span>
            共 {basket.length} 条（{enabledItems.length} 条启用）· 可叠加天气、行业情报与个人判断
          </span>
        </div>
        <button
          type="button"
          className="v12-link-danger"
          data-basket-clear-btn="1"
          disabled={basket.length === 0 || running}
          onClick={() => void clearBasket()}
        >
          清空篮子
        </button>
      </div>

      <div className="v1410-mode-tabs" data-sandbox-input-tabs="1">
        <button
          type="button"
          className={`v1410-mode-tab ${inputMode === 'cards' ? 'is-active' : ''}`}
          data-sandbox-tab="cards"
          onClick={() => setInputMode('cards')}
        >
          🎛 结构化参数卡（推荐）
        </button>
        <button
          type="button"
          className={`v1410-mode-tab ${inputMode === 'text' ? 'is-active' : ''}`}
          data-sandbox-tab="text"
          onClick={() => setInputMode('text')}
        >
          💬 自然语言输入
        </button>
      </div>

      {inputMode === 'cards' ? (
        <div className="v1410-param-grid" data-sandbox-param-cards="1">
          <div className="v1410-param-card">
            <div className="v1410-card-title">
              <strong>📈 需求增减</strong>
              <span className="tnum">{cardDemandPct > 0 ? `+${cardDemandPct}%` : `${cardDemandPct}%`}</span>
            </div>
            <div className="v1410-card-row">
              <select className="ctx-select" value={cardDemandCat} onChange={(e) => setCardDemandCat(e.target.value)} aria-label="需求品类">
                {['全品类', '核心品类', '常规品类'].map((c) => <option key={c} value={c}>{c}</option>)}
              </select>
              <select className="ctx-select" value={cardDemandWeeks} onChange={(e) => setCardDemandWeeks(Number(e.target.value))} aria-label="持续周数">
                {[2, 4, 8].map((w) => <option key={w} value={w}>未来{w}周</option>)}
              </select>
            </div>
            <div className="v1410-card-row">
              <input
                type="range"
                min={-30}
                max={50}
                step={5}
                value={cardDemandPct}
                onChange={(e) => setCardDemandPct(Number(e.target.value))}
                style={{ flex: 1 }}
                aria-label="需求波动幅度"
              />
              <button
                type="button"
                className="btn btn-xs btn-primary"
                data-card-add="demand"
                disabled={adding || running || cardDemandPct === 0}
                onClick={() =>
                  void handleAddStructured(
                    `${cardDemandCat}未来${cardDemandWeeks}周需求${cardDemandPct > 0 ? `上调 ${cardDemandPct}%` : `下调 ${Math.abs(cardDemandPct)}%`}`,
                  )
                }
              >
                + 加入
              </button>
            </div>
          </div>

          <div className="v1410-param-card">
            <div className="v1410-card-title">
              <strong>⚙ 产线停机 / 加班</strong>
              <span className="tnum">{cardCapType === 'down' ? `停机 ${cardCapHours}h` : `加班 +${cardCapHours}h`}</span>
            </div>
            <div className="v1410-card-row">
              <select className="ctx-select" value={cardCapLine} onChange={(e) => setCardCapLine(e.target.value)} aria-label="产线选择">
                {['L1', 'L2', 'L3', 'L4', 'L5', 'L6', 'L7', 'L8', 'L9', 'L10', 'L11', 'L12'].map((lc) => (
                  <option key={lc} value={lc}>{lc} 产线</option>
                ))}
              </select>
              <select className="ctx-select" value={cardCapType} onChange={(e) => setCardCapType(e.target.value as 'down' | 'overtime')} aria-label="产能动作">
                <option value="down">突发停机</option>
                <option value="overtime">加开班次</option>
              </select>
            </div>
            <div className="v1410-card-row">
              {[4, 6, 8, 12].map((h) => (
                <button
                  key={h}
                  type="button"
                  className={`v12-example-chip ${cardCapHours === h ? 'is-picked' : ''}`}
                  onClick={() => setCardCapHours(h)}
                >
                  {h}h
                </button>
              ))}
              <button
                type="button"
                className="btn btn-xs btn-primary"
                data-card-add="capacity"
                disabled={adding || running}
                onClick={() =>
                  void handleAddStructured(
                    cardCapType === 'down'
                      ? `${cardCapLine}产线突发设备故障停机${cardCapHours}小时`
                      : `${cardCapLine}产线加开班次增加产能${cardCapHours}小时`,
                  )
                }
              >
                + 加入
              </button>
            </div>
          </div>

          <div className="v1410-param-card">
            <div className="v1410-card-title">
              <strong>🚚 原料延期</strong>
              <span className="tnum">+{cardSupplyDays} 天</span>
            </div>
            <div className="v1410-card-row">
              {[2, 5, 7, 10].map((d) => (
                <button
                  key={d}
                  type="button"
                  className={`v12-example-chip ${cardSupplyDays === d ? 'is-picked' : ''}`}
                  onClick={() => setCardSupplyDays(d)}
                >
                  +{d}天
                </button>
              ))}
              <button
                type="button"
                className="btn btn-xs btn-primary"
                data-card-add="supply"
                disabled={adding || running}
                onClick={() => void handleAddStructured(`关键原料包材到货延期${cardSupplyDays}天`)}
              >
                + 加入
              </button>
            </div>
          </div>

          <div className="v1410-param-card">
            <div className="v1410-card-title">
              <strong>💰 采购成本波动</strong>
              <span className="tnum">{cardCostPct > 0 ? `+${cardCostPct}%` : `${cardCostPct}%`}</span>
            </div>
            <div className="v1410-card-row">
              {[-10, 5, 10, 20].map((pct) => (
                <button
                  key={pct}
                  type="button"
                  className={`v12-example-chip ${cardCostPct === pct ? 'is-picked' : ''}`}
                  onClick={() => setCardCostPct(pct)}
                >
                  {pct > 0 ? `+${pct}%` : `${pct}%`}
                </button>
              ))}
              <button
                type="button"
                className="btn btn-xs btn-primary"
                data-card-add="cost"
                disabled={adding || running}
                onClick={() =>
                  void handleAddStructured(
                    `原料采购成本${cardCostPct > 0 ? `上涨 ${cardCostPct}%` : `下降 ${Math.abs(cardCostPct)}%`}`,
                  )
                }
              >
                + 加入
              </button>
            </div>
          </div>
        </div>
      ) : (
        <>
          <div className="v12-basket-input">
            <textarea
              className="v12-basket-textarea"
              data-basket-input="1"
              value={inputText}
              rows={2}
              placeholder="输入一条消息、客户反馈或你的判断，例如：客户反馈主力产品订单预计上浮 30%（按 Enter 直接加入，Shift+Enter 换行）"
              onChange={(e) => setInputText(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault();
                  void handleAdd();
                }
              }}
            />
            <button
              type="button"
              className="btn btn-primary v12-add-btn"
              data-basket-add-btn="1"
              disabled={adding || running || !inputText.trim()}
              onClick={() => void handleAdd()}
            >
              {adding ? '识别中…' : '加入事件篮子'}
            </button>
          </div>
          <div className="v12-example-row">
            <span>示例：</span>
            {QUICK_EXAMPLES.map((ex) => (
              <button
                key={ex}
                type="button"
                className="v12-example-chip"
                onClick={() => setInputText(ex)}
                title="点击填入输入框，可再修改后加入"
              >
                {ex}
              </button>
            ))}
          </div>
        </>
      )}

      <div className="v12-basket-list" data-basket-list="1">
        {basket.length === 0 ? (
          <div className="v12-basket-empty">
            <div className="v12-empty-title">事件篮子还是空的</div>
            <div>
              在上方输入一条消息并点击「加入事件篮子」，或打开顶栏的「天气」「行业雷达」抽屉，勾选信号一键带入。
              每条信号会完整显示原文与系统解析结果，你可以逐条启停、编辑和删除。
            </div>
          </div>
        ) : (
          basket.map((it) => {
            const src = SOURCE_TAG[it.source_type] || { label: it.parsed?.factor_label || it.source_type, cls: 'is-manual' };
            const ft = it.parsed?.factor_type || 'demand';
            const chips = paramChips(it);
            const isEditing = editingId === it.id && draft;
            const warnings = it.parsed?.warnings || [];
            const disabled = running;
            return (
              <div
                key={it.id}
                className={`v12-basket-item ${it.enabled ? '' : 'is-disabled'} ${isEditing ? 'is-editing' : ''}`}
                data-basket-item={it.id}
                data-basket-enabled={it.enabled ? '1' : '0'}
              >
                <div className="v12-item-top">
                  <label className="v12-item-toggle" title={it.enabled ? '点击停用该条因子' : '点击启用该条因子'}>
                    <input
                      type="checkbox"
                      checked={it.enabled !== false}
                      disabled={disabled}
                      onChange={() => void updateBasketItem(it.id, { enabled: !it.enabled })}
                      data-basket-toggle={it.id}
                    />
                    <span className="v12-item-id">{it.id}</span>
                  </label>
                  <span className={`v12-source-tag ${src.cls}`}>{it.source_label || src.label}</span>
                  <span className="v12-factor-label">{it.parsed?.factor_label || FACTOR_LABEL[ft] || ft}</span>
                  {it.parsed?.confidence !== undefined && (
                    <span className="v12-conf" title="系统对解析结果的置信度">
                      置信度 {Math.round(Number(it.parsed.confidence) * 100)}%
                    </span>
                  )}
                  {it.parsed?.needs_manual_confirm && (
                    <span className="pill pill-warn" data-basket-confirm-badge={it.id} style={{ fontSize: 11, padding: '1px 6px' }}>
                      建议人工复核
                    </span>
                  )}
                  <div className="v12-item-actions">
                    {!isEditing && (
                      <button
                        type="button"
                        className="v12-mini-btn"
                        data-basket-edit-btn={it.id}
                        disabled={disabled}
                        onClick={() => beginEdit(it)}
                      >
                        编辑微调
                      </button>
                    )}
                    <button
                      type="button"
                      className="v12-mini-btn is-danger"
                      data-basket-delete-btn={it.id}
                      disabled={disabled}
                      onClick={() => void removeBasketItem(it.id)}
                    >
                      删除
                    </button>
                  </div>
                </div>

                <div className="v12-item-raw" data-basket-raw={it.id}>
                  <span className="v12-raw-label">原始输入</span>
                  {it.raw_input}
                </div>

                <div className="v12-item-parsed">
                  {it.parsed?.summary && <span className="v12-parsed-summary">{it.parsed.summary}</span>}
                  {chips.map((c) => (
                    <span key={c} className="v12-param-chip">{c}</span>
                  ))}
                </div>

                {it.parsed?.interpretation_basis && (
                  <div className="v12-item-basis">解析依据：{it.parsed.interpretation_basis}</div>
                )}
                {ft === 'capacity' && (Boolean(it.parsed?.params?.unknown_duration) || Boolean(it.parsed?.params?.line_code)) && (
                  <div data-mttr-bar={it.id} style={{ marginTop: 6, display: 'flex', flexDirection: 'column', gap: 6 }}>
                    <div style={{ display: 'flex', alignItems: 'center', gap: 6, flexWrap: 'wrap' }}>
                      <span style={{ fontSize: 11, color: '#64748b', fontWeight: 600 }}>
                        {it.parsed?.params?.unknown_duration ? '⚡ 修复时长待定 · 一键切档：' : '⏱ 停机时长快切：'}
                      </span>
                      {[
                        { label: '短修 4h', h: 4 },
                        { label: '停班 8h', h: 8 },
                        { label: '停线 24h', h: 24 },
                      ].map((opt) => {
                        const activeH = Number(it.parsed?.params?.hours || 0) === opt.h;
                        return (
                          <button
                            key={opt.h}
                            type="button"
                            className={`btn btn-xs ${activeH ? 'btn-primary' : 'btn-ghost'}`}
                            data-mttr-pill={`${it.id}-${opt.h}`}
                            disabled={disabled}
                            onClick={() => void updateBasketItem(it.id, { params_patch: { hours: opt.h } })}
                          >
                            {opt.label}
                          </button>
                        );
                      })}
                      <button
                        type="button"
                        className="btn btn-xs btn-ghost"
                        data-mttr-compare-btn={it.id}
                        disabled={mttrLoadingId === it.id || disabled}
                        onClick={() => void handleFetchMttr(it)}
                      >
                        {mttrLoadingId === it.id ? '推演三档中…' : '📊 数据驱动 MTTR 三档冲击'}
                      </button>
                    </div>
                    {mttrMap[it.id] && (
                      <div data-mttr-table={it.id} style={{ background: '#fffbeb', border: '1px solid #fde68a', borderRadius: 8, padding: '8px 10px', fontSize: 11 }}>
                        <div style={{ fontWeight: 700, color: '#92400e', marginBottom: 4, display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 6 }}>
                          <span>{mttrMap[it.id].line_code}（{mttrMap[it.id].start_date}）数据驱动 MTTR 三档重排冲击对比</span>
                          {mttrMap[it.id].mttr_profile && (
                            <span style={{ fontWeight: 500, color: '#78350f' }}>
                              历史样本 {mttrMap[it.id].mttr_profile?.sample_count || 0} 次 · P50 {mttrMap[it.id].mttr_profile?.p50_hours}h / P80 {mttrMap[it.id].mttr_profile?.p80_hours}h · {mttrMap[it.id].mttr_profile?.spare_in_stock ? '备件现货' : '含缺件调拨'}
                            </span>
                          )}
                        </div>
                        <table style={{ width: '100%', borderCollapse: 'collapse', fontSize: 11 }}>
                          <thead>
                            <tr style={{ color: '#78350f', borderBottom: '1px solid #fde68a', textAlign: 'left' }}>
                              <th style={{ padding: '2px 4px' }}>情景档位</th>
                              <th style={{ padding: '2px 4px' }}>穿透冻结单</th>
                              <th style={{ padding: '2px 4px' }}>波及挪单</th>
                              <th style={{ padding: '2px 4px' }}>OTD 变化</th>
                              <th style={{ padding: '2px 4px' }}>计划稳定性</th>
                              <th style={{ padding: '2px 4px' }}>建议处置</th>
                            </tr>
                          </thead>
                          <tbody>
                            {mttrMap[it.id].tiers.map((t) => (
                              <tr key={t.tier} style={{ borderBottom: '1px solid #fef3c7' }}>
                                <td style={{ padding: '3px 4px', fontWeight: 600 }}>{t.label}</td>
                                <td style={{ padding: '3px 4px', color: t.freeze_broken_count > 0 ? '#b45309' : '#475569' }}>{t.freeze_broken_count} 单</td>
                                <td style={{ padding: '3px 4px', fontWeight: 600 }}>{t.moved_mo_count} 单</td>
                                <td style={{ padding: '3px 4px', color: t.otd_delta_pct < 0 ? '#dc2626' : '#059669' }}>{t.otd_delta_pct > 0 ? `+${t.otd_delta_pct}` : t.otd_delta_pct} pt</td>
                                <td style={{ padding: '3px 4px', fontWeight: 600, color: (t.schedule_stability_pct ?? 100) < 85 ? '#dc2626' : '#059669' }}>{t.schedule_stability_pct ?? 100}% ({t.nervousness_level || '稳定'})</td>
                                <td style={{ padding: '3px 4px', color: '#334155' }}>{t.recommended_action}</td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    )}
                  </div>
                )}
                {(it.parsed?.compound_clauses?.length ?? 0) > 1 && (
                  <div className="v12-item-warn" data-basket-compound={it.id} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, flexWrap: 'wrap' }}>
                    <span>
                      检测到 {it.parsed.compound_clauses!.length} 个复合子句（{it.parsed.compound_clauses!.join(' / ')}），建议拆分为多条独立事件精准推演
                    </span>
                    <button
                      type="button"
                      className="btn btn-xs btn-primary"
                      data-basket-split-btn={it.id}
                      disabled={splittingId === it.id || running}
                      onClick={() => void handleSplitCompound(it)}
                    >
                      {splittingId === it.id ? '拆分中…' : `⚡ 一键拆分为 ${it.parsed.compound_clauses!.length} 条独立事件`}
                    </button>
                  </div>
                )}
                {warnings.length > 0 && (
                  <div className="v12-item-warn">提示：{warnings.join('；')}</div>
                )}

                {isEditing && draft && (
                  <div className="v12-edit-box" data-basket-edit-box={it.id}>
                    {it.source_type === 'manual' && (
                      <label className="v12-edit-field v12-edit-wide">
                        <span>原文（修改后会重新识别）</span>
                        <input
                          className="text-input"
                          data-basket-edit-raw="1"
                          value={draft.raw_input}
                          onChange={(e) => setDraft({ ...draft, raw_input: e.target.value })}
                        />
                      </label>
                    )}
                    <div className="v12-edit-grid">
                      {ft === 'cost' ? (
                        <label className="v12-edit-field">
                          <span>成本冲击（%）</span>
                          <input
                            className="text-input"
                            type="number"
                            data-basket-edit-pct="1"
                            value={draft.cost_shock_pct}
                            onChange={(e) => setDraft({ ...draft, cost_shock_pct: e.target.value })}
                          />
                        </label>
                      ) : ft === 'capacity' ? (
                        <>
                          <label className="v12-edit-field">
                            <span>停机产线</span>
                            <input
                              className="text-input"
                              data-basket-edit-line="1"
                              value={draft.line_code}
                              onChange={(e) => setDraft({ ...draft, line_code: e.target.value })}
                            />
                          </label>
                          <label className="v12-edit-field">
                            <span>停机小时</span>
                            <input
                              className="text-input"
                              type="number"
                              data-basket-edit-pct="1"
                              value={draft.hours}
                              onChange={(e) => setDraft({ ...draft, hours: e.target.value })}
                            />
                          </label>
                        </>
                      ) : ft === 'supply' ? (
                        <>
                          <label className="v12-edit-field">
                            <span>物料编码</span>
                            <input
                              className="text-input"
                              data-basket-edit-material="1"
                              value={draft.material_id}
                              onChange={(e) => setDraft({ ...draft, material_id: e.target.value })}
                            />
                          </label>
                          <label className="v12-edit-field">
                            <span>延迟天数</span>
                            <input
                              className="text-input"
                              type="number"
                              data-basket-edit-pct="1"
                              value={draft.delay_days}
                              onChange={(e) => setDraft({ ...draft, delay_days: e.target.value })}
                            />
                          </label>
                        </>
                      ) : (
                        <label className="v12-edit-field">
                          <span>需求/影响幅度（%，可为负）</span>
                          <input
                            className="text-input"
                            type="number"
                            data-basket-edit-pct="1"
                            value={draft.pct}
                            onChange={(e) => setDraft({ ...draft, pct: e.target.value })}
                          />
                        </label>
                      )}
                      <label className="v12-edit-field">
                        <span>影响品类（用 / 分隔，留空=全品类）</span>
                        <input
                          className="text-input"
                          data-basket-edit-categories="1"
                          value={draft.categories}
                          onChange={(e) => setDraft({ ...draft, categories: e.target.value })}
                          placeholder="输入适用产品品类"
                        />
                      </label>
                      <label className="v12-edit-field">
                        <span>持续周数</span>
                        <input
                          className="text-input"
                          type="number"
                          data-basket-edit-weeks="1"
                          value={draft.weeks_count}
                          onChange={(e) => setDraft({ ...draft, weeks_count: e.target.value })}
                        />
                      </label>
                    </div>
                    <div className="v12-edit-actions">
                      <button
                        type="button"
                        className="btn btn-primary"
                        data-basket-edit-save={it.id}
                        disabled={savingEdit}
                        onClick={() => void handleSaveEdit(it)}
                      >
                        {savingEdit ? '保存中…' : '保存修改'}
                      </button>
                      <button
                        type="button"
                        className="btn"
                        disabled={savingEdit}
                        onClick={() => {
                          setEditingId(null);
                          setDraft(null);
                        }}
                      >
                        取消
                      </button>
                      <span className="v12-edit-hint">仅调整该条因子的幅度/范围/周数，不会影响正式计划</span>
                    </div>
                  </div>
                )}
              </div>
            );
          })
        )}
      </div>

      <div className="v12-basket-footer">
        <button
          type="button"
          className="btn btn-primary v12-evaluate-btn"
          data-basket-evaluate-btn="1"
          disabled={running || enabledItems.length === 0 || basket.length === 0}
          title={
            basket.length === 0
              ? '请先添加至少一条事件或信号'
              : enabledItems.length === 0
                ? '请至少启用一条事件'
                : '在隔离环境里把启用的事件组合叠加，计算对需求、产能、齐套、OTD、利润的影响'
          }
          onClick={() => void handleEvaluate()}
        >
          {running ? '正在综合推演…' : `开始综合推演（${enabledItems.length} 条启用）`}
        </button>
        <span className="v12-footer-hint">
          试算在隔离环境执行；未点击右上方「确认落地正式计划」前，正式预测与排产保持不变。
        </span>
      </div>
    </section>
  );
}
