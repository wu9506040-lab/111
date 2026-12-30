export interface DecisionRow {
  id: string;
  moId?: string;
  skuId?: string;
  lineCode?: string;
  alertId?: string;
  category: 'delivery' | 'shortage' | 'breakdown' | 'constraint' | 'alert';
  categories: Array<'delivery' | 'shortage' | 'breakdown' | 'constraint' | 'alert'>;
  severity: 'high' | 'medium';
  title: string;
  detail: string;
  amountKind: '涉险销售' | '资金占用';
  salesImpactYuan: number;
  targetPath: string;
  actionLabel: string;
  branchKind: 'near_expiry_scan' | 'forecast_adjust' | 'safety_stock_change';
  branchPayload: Record<string, unknown>;
}

export interface CockpitAlertInput {
  id?: string;
  title?: string;
  detail?: string;
  summary?: string;
  level?: string;
  severity?: string;
  target_route?: string;
  target_query?: string;
  action_path?: string;
  impact_cash?: number;
  impact_yuan?: number;
  risk_sales_yuan?: number;
  impact_wan?: number;
}

export interface ApsItemInput {
  mo_id: string;
  sku_id?: string;
  sku_name: string;
  line_code: string;
  plan_qty: number;
  status: string;
  on_time?: boolean;
  kitting_status?: string;
  due_date?: string;
  revenue_yuan?: number;
  unit_price?: number;
  secondary_conflict_names?: string[];
  qms_quarantined_qty?: number;
}

export interface MaintBlockInput {
  id?: number;
  line_code: string;
  event_category?: string;
  down_type?: string;
  label?: string;
  impact_h?: number;
  downtime_loss_yuan?: number;
  confirm_stage?: string;
}

export function buildDecisionRows(params: {
  factory: string;
  uom: string;
  avgPrice: number;
  policyDowntimeRate: number;
  lineRateMap: Map<string, number>;
  activeBds: MaintBlockInput[];
  apsItems: ApsItemInput[];
  cockpitAlerts: CockpitAlertInput[];
  fmtNum: (n: number, digits?: number) => string;
}): DecisionRow[] {
  const { factory, uom, avgPrice, policyDowntimeRate, lineRateMap, activeBds, apsItems, cockpitAlerts, fmtNum } = params;
  const next: DecisionRow[] = [];

  activeBds.forEach((bd, idx) => {
    const impactH = Number(bd.impact_h ?? 0);
    const lineRate = lineRateMap.get(bd.line_code) || 0;
    const impactYuan =
      Number(bd.downtime_loss_yuan || 0)
      || (lineRate > 0 && avgPrice > 0 ? Math.round(impactH * lineRate * avgPrice) : Math.round(impactH * policyDowntimeRate));
    next.push({
      id: `bd-${bd.id ?? idx}`,
      lineCode: bd.line_code,
      category: 'breakdown',
      categories: ['breakdown'],
      severity: 'high',
      title: `${bd.line_code} 产线突发故障（${bd.confirm_stage || 'T0_REPORTED'}）`,
      detail: `${bd.label || '突发停机'} · 预计影响 ${impactH}h`,
      amountKind: '涉险销售',
      salesImpactYuan: impactYuan,
      targetPath: `/aps?line=${encodeURIComponent(bd.line_code)}`,
      actionLabel: '推进 T0–T3',
      branchKind: 'forecast_adjust',
      branchPayload: { factory, delta_pct: 0, line_code: bd.line_code },
    });
  });

  const seenMo = new Set<string>();
  let hasItemizedMatOrQms = false;

  apsItems.forEach((it) => {
    if (!it.mo_id || seenMo.has(it.mo_id)) return;
    const rev = Number(it.revenue_yuan || 0) || Math.round(Number(it.plan_qty || 0) * Number(it.unit_price || avgPrice));
    const kitStr = String(it.kitting_status || '');
    const isDelayed = it.on_time === false || it.status.includes('延') || it.status.includes('溢') || it.status.includes('排不下');
    const isShortage = kitStr.includes('缺') || kitStr.includes('部分');
    const isQms = Number(it.qms_quarantined_qty || 0) > 0;
    const isConstraint = Boolean((it.secondary_conflict_names && it.secondary_conflict_names.length > 0) || isQms);
    if (!isDelayed && !isShortage && !isConstraint) return;
    seenMo.add(it.mo_id);
    if (isShortage || isQms) hasItemizedMatOrQms = true;

    const tags: string[] = [];
    const rowCats: DecisionRow['category'][] = [];
    if (isShortage) {
      tags.push(kitStr.includes('部分') ? '部分齐套' : '缺料阻塞');
      rowCats.push('shortage');
    }
    if (isDelayed) {
      tags.push(it.status === '排不下' ? '交期延期·产能溢出' : '交期延期');
      rowCats.push('delivery');
    }
    if (isQms) {
      tags.push('质检隔离');
      rowCats.push('constraint');
    } else if (it.secondary_conflict_names?.length) {
      tags.push('硬约束冲突');
      rowCats.push('constraint');
    }

    const details: string[] = [
      `${it.line_code} · 计划 ${fmtNum(it.plan_qty)} ${uom} · 承诺交期 ${String(it.due_date || '').slice(5)}`,
    ];
    if (isShortage) details.push(`齐套状态：${kitStr}`);
    if (it.secondary_conflict_names?.length) details.push(`共享模具/技师撞模：${it.secondary_conflict_names.join('、')}`);
    if (isQms) details.push(`质检隔离 ${fmtNum(Number(it.qms_quarantined_qty || 0))}（放行前禁投料）`);

    const primaryCat: DecisionRow['category'] = rowCats[0] || 'delivery';
    const prefix = primaryCat === 'shortage' ? 'kit' : primaryCat === 'delivery' ? 'del' : 'con';
    const targetPath = primaryCat === 'shortage'
      ? `/inventory?tab=materials&sku=${encodeURIComponent(it.sku_id || '')}`
      : primaryCat === 'constraint' && isQms
        ? '/inventory?tab=qms'
        : `/aps?mo=${encodeURIComponent(it.mo_id)}&line=${encodeURIComponent(it.line_code)}`;
    const actionLabel = primaryCat === 'shortage'
      ? '查齐套解锁'
      : primaryCat === 'delivery'
        ? '甘特图救火'
        : isQms
          ? '去质检放行'
          : '查硬约束';
    next.push({
      id: `${prefix}-${it.mo_id}`,
      moId: it.mo_id,
      skuId: it.sku_id,
      lineCode: it.line_code,
      category: primaryCat,
      categories: rowCats.length ? rowCats : [primaryCat],
      severity: isShortage || isDelayed || isQms ? 'high' : 'medium',
      title: `${it.mo_id} · ${it.sku_name}（${tags.join(' / ')}）`,
      detail: details.join(' · '),
      amountKind: '涉险销售',
      salesImpactYuan: rev,
      targetPath,
      actionLabel,
      branchKind: primaryCat === 'delivery' ? 'forecast_adjust' : 'safety_stock_change',
      branchPayload: primaryCat === 'delivery'
        ? { factory, delta_pct: 0, line_code: it.line_code }
        : { factory, sku_id: it.sku_id, mo_id: it.mo_id },
    });
  });

  cockpitAlerts.forEach((al, idx) => {
    // 已存在逐单缺料/质检明细时，不再混入汇总行 ALT-MAT，防止件数与金额重复计算
    if (al.id === 'ALT-MAT' && hasItemizedMatOrQms) return;
    const rawLv = String(al.level || al.severity || '').toLowerCase();
    const isHigh = rawLv === '高' || rawLv === 'high' || rawLv === 'critical' || rawLv === 'red';
    const baseRoute = al.target_route || al.action_path || '/sop';
    const targetPath = al.target_query ? `${baseRoute}?${al.target_query}` : baseRoute;
    const isInvSummary = al.id === 'ALT-INV';
    const isCapSummary = al.id === 'ALT-CAP';
    next.push({
      id: `al-${al.id ?? idx}`,
      alertId: al.id,
      category: 'alert',
      categories: ['alert'],
      severity: isHigh ? 'high' : 'medium',
      title: al.title || '经营预警',
      detail: (al.detail || al.summary || '').trim(),
      amountKind: isInvSummary ? '资金占用' : '涉险销售',
      salesImpactYuan: Number(al.risk_sales_yuan ?? al.impact_yuan ?? al.impact_cash ?? (al.impact_wan ? Number(al.impact_wan) * 10000 : 0)) || 0,
      targetPath,
      actionLabel: '定位核查',
      branchKind: isInvSummary ? 'near_expiry_scan' : isCapSummary ? 'forecast_adjust' : 'safety_stock_change',
      branchPayload: isCapSummary
        ? { factory, delta_pct: 0, alert_id: al.id }
        : { factory, alert_id: al.id },
    });
  });

  const sevRank = (v: DecisionRow['severity']) => (v === 'high' ? 0 : v === 'medium' ? 1 : 2);
  next.sort((a, b) => sevRank(a.severity) - sevRank(b.severity) || (b.salesImpactYuan - a.salesImpactYuan));
  return next;
}

export function countDecisionCategories(rows: DecisionRow[]): Record<'all' | DecisionRow['category'], number> {
  const counts: Record<'all' | DecisionRow['category'], number> = {
    all: rows.length,
    delivery: 0,
    shortage: 0,
    breakdown: 0,
    constraint: 0,
    alert: 0,
  };
  for (const r of rows) {
    const uniq = new Set(r.categories?.length ? r.categories : [r.category]);
    uniq.forEach((c) => {
      counts[c] += 1;
    });
  }
  return counts;
}
