import { useMemo } from 'react';
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from 'recharts';
import { calcNiceDomain, formatQtyAxis } from '../../utils/chartScale';

export interface SopOverviewPoint {
  week: string;
  demand: number;
  capacity: number;
  prebuild: number;
}

interface Props {
  data: SopOverviewPoint[];
  onSelectWeek?: (week: string) => void;
}

/**
 * Compact 180px weekly S&OP Demand vs Effective Capacity vs Prebuild overview chart (Wave 65 / #144).
 * Gives planners a 3-second visual funnel on `/sop` default tab before drilling into weekly rows.
 */
export function SopOverviewChart({ data, onSelectWeek }: Props) {
  const { domain, ticks } = useMemo(() => {
    let maxVal = 0;
    for (const d of data) {
      maxVal = Math.max(maxVal, d.demand || 0, d.capacity || 0, d.prebuild || 0);
    }
    return calcNiceDomain(maxVal, { tickCount: 5, includeZero: true });
  }, [data]);

  if (!data.length) return null;

  return (
    <div className="card v3-overview-chart-card" style={{ padding: '10px 14px', marginBottom: 10 }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 6 }}>
        <div style={{ display: 'flex', alignItems: 'baseline', gap: 8 }}>
          <span style={{ fontWeight: 700, fontSize: 13, color: '#0f172a' }}>周度产销平衡与备库水位概览</span>
          <span style={{ fontSize: 11, color: '#64748b' }}>单位：箱/周 · 点击柱体可快速定位周次</span>
        </div>
      </div>
      <div style={{ width: '100%', height: 180 }}>
        <ResponsiveContainer width="100%" height="100%">
          <ComposedChart
            data={data}
            margin={{ top: 8, right: 14, left: 4, bottom: 2 }}
            onClick={(state) => {
              const label = state?.activeLabel;
              if (label && onSelectWeek) onSelectWeek(String(label));
            }}
          >
            <CartesianGrid strokeDasharray="3 3" stroke="#e2e8f0" vertical={false} />
            <XAxis dataKey="week" tick={{ fontSize: 11, fill: '#475569' }} />
            <YAxis
              width={56}
              domain={domain}
              ticks={ticks}
              tickFormatter={formatQtyAxis}
              tick={{ fontSize: 11, fill: '#475569' }}
            />
            <Tooltip
              formatter={(value: unknown, name: unknown) => [
                `${Math.round(Number(value) || 0).toLocaleString()} 箱`,
                String(name || ''),
              ]}
            />
            <Legend wrapperStyle={{ fontSize: 11 }} />
            <Bar dataKey="demand" name="周需求量" fill="#3b82f6" radius={[3, 3, 0, 0]} maxBarSize={24} />
            <Bar dataKey="prebuild" name="建议提前备库" fill="#f59e0b" radius={[3, 3, 0, 0]} maxBarSize={18} />
            <Line
              type="monotone"
              dataKey="capacity"
              name="有效产能上限"
              stroke="#dc2626"
              strokeWidth={2}
              dot={{ r: 2.5 }}
            />
          </ComposedChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}
