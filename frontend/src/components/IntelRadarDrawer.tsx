import { useCallback, useEffect, useMemo, useState } from 'react';
import { apiGet, apiPost } from '../api/client';
import { useAppContext, type BasketItemInput } from '../store/AppContext';
import { SlideDrawer } from './SlideDrawer';

export interface IntelQuantImpact {
  direction?: string;
  direction_label?: string;
  metric?: string;
  pct_low?: number;
  pct_high?: number;
  cost_up_pct?: number;
  affected_categories?: string[];
  horizon_weeks?: number;
  confidence?: number;
  basis?: string;
  profit_impact_note?: string;
  evidence_quote?: string;
  extraction_mode?: string;
  [key: string]: unknown;
}

export interface IntelItem {
  item_id: string;
  id?: string;
  title: string;
  summary: string;
  source_name: string;
  source_url?: string;
  published_at?: string;
  fetched_at?: string;
  category: string;
  risk_level: 'red' | 'orange' | 'yellow' | 'low' | string;
  risk_label: string;
  relevance_score?: number;
  quant_impact: IntelQuantImpact;
  sandbox_preset?: Record<string, unknown>;
  tags?: string[];
  is_fallback?: boolean | number;
  risk_hits?: string[];
  merged_sources_count?: number;
}

export interface IntelSummary {
  total: number;
  red_count: number;
  orange_count: number;
  yellow_count: number;
  low_count: number;
  attention_count: number;
  latest_at?: string;
  source_status?: string;
  source_note?: string;
  is_live?: boolean;
  top_risks?: {
    item_id: string;
    title: string;
    risk_level: string;
    risk_label: string;
    category?: string;
    impact_text?: string;
  }[];
  categories?: string[];
  readonly?: boolean;
  pack_id?: string;
  pack_label?: string;
  radar_title?: string;
  radar_subtitle?: string;
  isolation_note?: string;
}

export interface IntelFeedResponse {
  items: IntelItem[];
  summary: IntelSummary;
  active_pack_id?: string;
  pack_label?: string;
  radar_title?: string;
  radar_subtitle?: string;
  batch_id?: string;
  generated_at?: string;
  refreshed?: unknown;
}

const RISK_COLOR: Record<string, { bg: string; fg: string; border: string }> = {
  red: { bg: '#fef2f2', fg: '#b91c1c', border: '#fca5a5' },
  orange: { bg: '#fff7ed', fg: '#c2410c', border: '#fdba74' },
  yellow: { bg: '#fefce8', fg: '#a16207', border: '#fde047' },
  low: { bg: '#f0fdf4', fg: '#15803d', border: '#86efac' },
};

const SOURCE_LABEL: Record<string, string> = {
  live: '实时抓取',
  cached: '本地缓存',
  stale_cache: '过期缓存',
  offline_fallback: '离线样例库',
  offline: '离线样例库',
};

const CATEGORY_ORDER = ['全部', '原料价格', '冷链物流', '政策监管', '节令消费', '竞品动态', '行业动态'];

function fmtTime(v?: string): string {
  if (!v) return '—';
  const s = String(v).replace('T', ' ');
  return s.length >= 16 ? s.slice(0, 16) : s;
}

export default function IntelRadarDrawer({
  open,
  onClose,
  onSummary,
}: {
  open: boolean;
  onClose: () => void;
  onSummary?: (summary: IntelSummary) => void;
}) {
  const { importBasketItems, pushToast, platformCaps } = useAppContext();
  const [feed, setFeed] = useState<IntelFeedResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState('');
  const [riskFilter, setRiskFilter] = useState<'all' | 'red' | 'orange' | 'yellow' | 'low'>('all');
  const [categoryFilter, setCategoryFilter] = useState('全部');
  const [selected, setSelected] = useState<Record<string, boolean>>({});
  const [importing, setImporting] = useState(false);

  const loadFeed = useCallback(
    async (force = false) => {
      if (force) setRefreshing(true);
      else setLoading(true);
      setError('');
      try {
        const res = force
          ? await apiPost<IntelFeedResponse>('/intel/refresh', {})
          : await apiGet<IntelFeedResponse>('/intel/feed', { limit: 60 });
        setFeed(res);
        onSummary?.(res.summary);
      } catch (err) {
        setError(err instanceof Error ? err.message : '行业情报加载失败');
      } finally {
        setLoading(false);
        setRefreshing(false);
      }
    },
    [onSummary],
  );

  useEffect(() => {
    if (!open) return;
    void loadFeed(false);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, platformCaps?.active_pack_id]);

  const items = feed?.items || [];
  const summary = feed?.summary;

  const categories = useMemo(() => {
    const present = new Set<string>(items.map((it) => it.category).filter(Boolean));
    return CATEGORY_ORDER.filter((c) => c === '全部' || present.has(c)).concat(
      Array.from(present).filter((c) => !CATEGORY_ORDER.includes(c)),
    );
  }, [items]);

  const filtered = useMemo(
    () =>
      items.filter((it) => {
        if (riskFilter !== 'all' && it.risk_level !== riskFilter) return false;
        if (categoryFilter !== '全部' && it.category !== categoryFilter) return false;
        return true;
      }),
    [items, riskFilter, categoryFilter],
  );

  const selectedIds = useMemo(() => Object.keys(selected).filter((k) => selected[k]), [selected]);

  const toggle = (id: string) => {
    setSelected((prev) => ({ ...prev, [id]: !prev[id] }));
  };

  const handleImport = async () => {
    if (!selectedIds.length) {
      pushToast('warn', '请先勾选至少一条要带入推演的行业资讯');
      return;
    }
    setImporting(true);
    try {
      const payload: BasketItemInput[] = selectedIds.map((id) => ({
        source_type: 'intel',
        intel_id: id,
      }));
      const res = await importBasketItems(payload, true);
      if (res) {
        setSelected({});
        onClose();
      }
    } finally {
      setImporting(false);
    }
  };

  const sourceStatus = summary?.source_status || 'offline_fallback';
  const isLive = Boolean(summary?.is_live);
  const packLabel = feed?.pack_label || summary?.pack_label || platformCaps?.active_pack?.name || '当前行业';
  const radarTitle =
    feed?.radar_title ||
    summary?.radar_title ||
    platformCaps?.radar_title ||
    (platformCaps?.active_pack?.name ? `行业情报雷达 · ${platformCaps.active_pack.name}` : '行业情报雷达');
  const radarSubtitle =
    feed?.radar_subtitle ||
    summary?.radar_subtitle ||
    platformCaps?.radar_subtitle ||
    '自动搜集行业原料价格、物流供应、政策监管与需求异动；仅供研判，不自动改写正式预测与排产';

  return (
    <SlideDrawer
      open={open}
      onClose={onClose}
      title={radarTitle}
      subtitle={radarSubtitle}
      width={640}
      headerExtra={
        <button
          type="button"
          className="btn"
          data-intel-refresh-btn="1"
          disabled={refreshing || loading}
          onClick={() => void loadFeed(true)}
          title="重新抓取最新行业资讯（只读刷新，不影响正式计划）"
        >
          {refreshing ? '抓取中…' : '刷新资讯'}
        </button>
      }
    >
      <div className="intel-drawer" data-intel-drawer="1">
        <div className="intel-isolation-note">
          <span aria-hidden="true">🔒</span>
          {summary?.isolation_note || '行业情报仅供研判；浏览或刷新不会改写任何正式预测与排产，需人工勾选带入沙箱并确认才可能生效。'}
        </div>

        {error && (
          <div className="wx-alert is-warn">
            情报加载失败：{error}。正式预测与排产不受影响，可稍后重试。
          </div>
        )}

        {loading && !feed && <div className="wx-empty">正在搜集{packLabel}最新资讯并做相关性与风险研判…</div>}

        {summary && (
          <>
            <div className="intel-summary-strip" data-intel-summary="1">
              <div className="intel-risk-counters">
                <div className="intel-counter is-red">
                  <span>红色预警</span>
                  <b>{summary.red_count}</b>
                </div>
                <div className="intel-counter is-orange">
                  <span>橙色关注</span>
                  <b>{summary.orange_count}</b>
                </div>
                <div className="intel-counter is-yellow">
                  <span>一般关注</span>
                  <b>{summary.yellow_count}</b>
                </div>
                <div className="intel-counter is-low">
                  <span>正向信号</span>
                  <b>{summary.low_count}</b>
                </div>
              </div>
              <div className="intel-source-row">
                <span className={`pill ${isLive ? 'pill-ok' : 'pill-warn'}`} data-intel-source-status={sourceStatus}>
                  {SOURCE_LABEL[sourceStatus] || sourceStatus}
                </span>
                <span>最近更新：{fmtTime(summary.latest_at)}</span>
                <span>共 {summary.total} 条</span>
              </div>
              {summary.source_note && <div className="wx-source-line">{summary.source_note}</div>}
            </div>

            {(summary.top_risks || []).length > 0 && (
              <div className="intel-top-risks">
                <div className="wx-subtitle">当前需重点关注</div>
                {(summary.top_risks || []).map((r) => (
                  <div key={r.item_id} className={`intel-top-risk is-${r.risk_level}`}>
                    <span className={`intel-risk-badge is-${r.risk_level}`}>{r.risk_label}</span>
                    <span className="intel-top-risk-title">{r.title}</span>
                    {r.impact_text && <span className="intel-top-risk-impact">{r.impact_text}</span>}
                  </div>
                ))}
              </div>
            )}

            <div className="intel-filter-row">
              <div className="intel-filter-group">
                <span className="intel-filter-label">风险</span>
                {[
                  { key: 'all', label: '全部' },
                  { key: 'red', label: `红色 ${summary.red_count}` },
                  { key: 'orange', label: `橙色 ${summary.orange_count}` },
                  { key: 'yellow', label: `一般 ${summary.yellow_count}` },
                  { key: 'low', label: `正向 ${summary.low_count}` },
                ].map((opt) => (
                  <button
                    key={opt.key}
                    type="button"
                    className={`wx-chip ${riskFilter === opt.key ? 'is-on' : ''}`}
                    onClick={() => setRiskFilter(opt.key as typeof riskFilter)}
                  >
                    {opt.label}
                  </button>
                ))}
              </div>
              <div className="intel-filter-group">
                <span className="intel-filter-label">类别</span>
                {categories.map((cat) => (
                  <button
                    key={cat}
                    type="button"
                    className={`wx-chip ${categoryFilter === cat ? 'is-on' : ''}`}
                    onClick={() => setCategoryFilter(cat)}
                  >
                    {cat === '全部' ? '全部类别' : cat}
                  </button>
                ))}
              </div>
            </div>

            {filtered.length === 0 ? (
              <div className="wx-empty">当前筛选条件下暂无资讯；可切换风险等级/类别或点击右上角「刷新资讯」。</div>
            ) : (
              <div className="intel-list">
                {filtered.map((it) => {
                  const colors = RISK_COLOR[it.risk_level] || RISK_COLOR.yellow;
                  const q = it.quant_impact || {};
                  const checked = Boolean(selected[it.item_id]);
                  return (
                    <div
                      key={it.item_id}
                      className={`intel-card ${checked ? 'is-checked' : ''}`}
                      data-intel-item={it.item_id}
                      data-intel-risk={it.risk_level}
                      style={{ borderLeftColor: colors.border }}
                    >
                      <div className="intel-card-top">
                        <label className="intel-check-wrap" title="勾选后可一键带入推演沙箱">
                          <input
                            type="checkbox"
                            checked={checked}
                            onChange={() => toggle(it.item_id)}
                            data-intel-check={it.item_id}
                          />
                          <span>选入推演</span>
                        </label>
                        <span
                          className="intel-risk-badge"
                          style={{ background: colors.bg, color: colors.fg, borderColor: colors.border }}
                        >
                          {it.risk_label || it.risk_level}
                        </span>
                        <span className="intel-cat-tag">{it.category || '行业动态'}</span>
                        {(it.merged_sources_count ?? 1) > 1 && (
                          <span className="pill pill-info" data-intel-merged="1" style={{ fontSize: 11, padding: '1px 6px' }}>
                            合并 {it.merged_sources_count} 篇同源报道
                          </span>
                        )}
                        <span className="intel-meta">
                          {it.source_name || '公开资讯'} · {fmtTime(it.published_at)}
                        </span>
                      </div>

                      <div className="intel-card-title">
                        {it.source_url ? (
                          <a href={it.source_url} target="_blank" rel="noreferrer noopener">
                            {it.title}
                          </a>
                        ) : (
                          it.title
                        )}
                      </div>
                      <div className="intel-card-summary">{it.summary}</div>

                      <div className="intel-impact-box">
                        <div className="intel-impact-head">
                          <strong>量化影响评估：{q.direction_label || q.profit_impact_note || '待研判'}</strong>
                          <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
                            {q.extraction_mode && (
                              <span className="pill pill-neutral" data-intel-mode={q.extraction_mode} style={{ fontSize: 11, padding: '1px 6px' }}>
                                {q.extraction_mode === 'llm_semantic' ? '语义抽取' : '本地规则'}
                              </span>
                            )}
                            {typeof q.confidence === 'number' && <span>置信度 {q.confidence}%</span>}
                          </span>
                        </div>
                        <div className="intel-impact-note">{q.profit_impact_note || '暂无明确量化区间，可在带入推演后手动微调幅度。'}</div>
                        <div className="intel-impact-tags">
                          {(q.affected_categories || []).length > 0 && (
                            <span>受影响品类：{(q.affected_categories || []).join(' / ')}</span>
                          )}
                          {typeof q.horizon_weeks === 'number' && <span>影响窗口：约 {q.horizon_weeks} 周</span>}
                          {typeof q.pct_low === 'number' && typeof q.pct_high === 'number' && (
                            <span>
                              幅度参考：{q.pct_low >= 0 ? '+' : ''}{q.pct_low}% ~ {q.pct_high >= 0 ? '+' : ''}{q.pct_high}%
                            </span>
                          )}
                        </div>
                        {q.evidence_quote && (
                          <div className="intel-impact-basis" data-intel-evidence="1" style={{ color: '#334155', fontStyle: 'italic' }}>
                            原文依据：“{q.evidence_quote}”
                          </div>
                        )}
                        {q.basis && <div className="intel-impact-basis">测算口径：{q.basis}</div>}
                      </div>

                      {it.is_fallback && (
                        <div className="intel-fallback-tag">离线样例库资讯（外部网络不可用时的降级内容，仅作研判示例）</div>
                      )}
                    </div>
                  );
                })}
              </div>
            )}
          </>
        )}
      </div>

      {/* 底部勾选带入条：仅在选择后出现 */}
      {selectedIds.length > 0 && (
        <div className="intel-basket-bar">
          <span>
            已勾选 <b>{selectedIds.length}</b> 条资讯，带入后仅作为推演假设，不会自动改写正式计划
          </span>
          <div className="intel-basket-actions">
            <button type="button" className="btn" onClick={() => setSelected({})}>
              取消勾选
            </button>
            <button
              type="button"
              className="btn btn-primary"
              data-intel-import-btn="1"
              disabled={importing}
              onClick={() => void handleImport()}
            >
              {importing ? '带入中…' : `带入推演沙箱（${selectedIds.length} 条）`}
            </button>
          </div>
        </div>
      )}
    </SlideDrawer>
  );
}