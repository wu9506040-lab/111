import React from 'react';
import { fmtNum } from '../../api/client';
import { ChartTooltipCard, type TooltipRow } from '../ChartUtils';
import type { InventoryAlert, ProjectionPoint } from './sopTypes';

export interface ChartTooltipProps {
  active?: boolean;
  payload?: { name?: string; value?: number; color?: string; payload?: ProjectionPoint }[];
  label?: string;
  unitLabel?: string;
}

export const ProjectionTooltip = React.memo(function ProjectionTooltip({
  active,
  payload,
  label,
  unitLabel = '箱',
}: ChartTooltipProps) {
  if (!active || !payload || !payload.length) return null;
  const pt = payload[0]?.payload;
  const rows: TooltipRow[] = [
    ...(pt?.beg_no != null ? [{ label: '期初可用(不干预)', value: `${fmtNum(pt.beg_no, 0)} ${unitLabel}`, color: '#64748b' }] : []),
    ...(pt?.inflow_no != null ? [{ label: '+ 当周到货/已排产', value: `+${fmtNum(pt.inflow_no, 0)} ${unitLabel}`, color: '#2563eb' }] : []),
    ...(pt?.demand != null ? [{ label: '− 当周预测消耗', value: `−${fmtNum(pt.demand, 0)} ${unitLabel}`, color: '#7c3aed' }] : []),
    {
      label: '不干预期末结余',
      value: `${fmtNum(pt?.no_action ?? 0, 0)} ${unitLabel}`,
      color: (pt?.no_action ?? 0) < 0 ? '#dc2626' : '#ef4444',
      bold: true,
    },
    ...(pt && pt.no_action < 0
      ? [{ label: '累计断货缺口深度', value: `缺 ${fmtNum(Math.abs(pt.no_action), 0)} ${unitLabel}`, color: '#dc2626', bold: true }]
      : []),
    ...(pt?.inflow_yes != null && pt?.inflow_no != null && Math.round(pt.inflow_yes - pt.inflow_no) !== 0
      ? [{
          label: pt.inflow_yes > pt.inflow_no ? '+ 方案新增调拨/补产' : '− 方案压减补给',
          value: `${pt.inflow_yes > pt.inflow_no ? '+' : ''}${fmtNum(pt.inflow_yes - pt.inflow_no, 0)} ${unitLabel}`,
          color: '#059669',
        }]
      : []),
    {
      label: '采纳方案后期末',
      value: `${fmtNum(pt?.with_plan ?? 0, 0)} ${unitLabel}`,
      color: '#059669',
      bold: true,
    },
    {
      label: '安全库存线',
      value: `${fmtNum(pt?.safety_line ?? 0, 0)} ${unitLabel}`,
      color: '#64748b',
    },
  ];
  return (
    <ChartTooltipCard
      title={`${pt?.week_start ? `${pt.week_start.slice(0, 4)}年${pt.week_start.slice(5, 7)}月${pt.week_start.slice(8, 10)}日` : (label || '')}${label ? `（${String(label).replace(/\s*\([^)]*\)/, '')}）` : ''} · PAB 逐周滚动台账`}
      badge={pt && pt.no_action < 0 ? '不干预将断货' : undefined}
      badgeTone="risk"
      rows={rows}
      note="公式：期末结余 = 期初可用 + 已排产/在途到货 − 周预测需求（红区代表断货欠量）"
    />
  );
});

export const SEVERITY_LABEL: Record<InventoryAlert['severity'], string> = {
  shortage: '缺货断档',
  expiry: '临期 <1/3',
  overstock: '积压超储',
};

export const SEVERITY_PILL: Record<InventoryAlert['severity'], string> = {
  shortage: 'pill pill-risk',
  expiry: 'pill pill-warn',
  overstock: 'pill pill-info',
};
