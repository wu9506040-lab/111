import type { ReactElement } from 'react';

export interface SeamShapeProps {
  x?: number;
  y?: number;
  width?: number;
  height?: number;
}

/**
 * 计算「四点重合」的预测起点 X 坐标（对标 Power BI / SAP IBP）：
 * 历史实线终点、未来预测虚线起点、置信带 0 宽尖端与浅蓝未来背景左沿，
 * 四者严格重合在最后一个历史数据点（如 W49）的中心坐标上，彻底消除“半格错位”观感。
 */
function resolveAnchorX(x: number, width: number, futureCount: number, hasBars: boolean): { anchorX: number; rectW: number } {
  if (hasBars) {
    // scaleBand 下 ReferenceArea(x1=W50, x2=W_end) 的 width 覆盖 futureCount 个柱槽
    const bandW = width > 0 ? width / Math.max(1, futureCount) : 64;
    const anchorX = x - bandW / 2;
    return { anchorX, rectW: Math.max(0, width + bandW / 2) };
  }
  // scalePoint 下 x 为 W50 点中心，width 为 (futureCount - 1) * step，回退 1 个 step 即 W49 点中心
  const steps = Math.max(1, futureCount - 1);
  const step = width > 0 ? width / steps : 64;
  const anchorX = x - step;
  return { anchorX, rectW: Math.max(0, width + step) };
}

export function renderForecastZoneBg(opts: {
  futureCount: number;
  hasBars: boolean;
  label?: string;
}) {
  return (props: SeamShapeProps): ReactElement => {
    const x = Number(props.x ?? 0);
    const y = Number(props.y ?? 0);
    const width = Number(props.width ?? 0);
    const height = Number(props.height ?? 0);
    if (!Number.isFinite(x) || !Number.isFinite(height) || height <= 0) {
      return <g />;
    }
    const { anchorX, rectW } = resolveAnchorX(x, width, opts.futureCount, opts.hasBars);

    return (
      <g className="v3-forecast-seam-bg" data-seam-x={anchorX.toFixed(1)}>
        <rect
          x={anchorX}
          y={y}
          width={rectW}
          height={height}
          fill="#F1F5FE"
          fillOpacity={0.78}
        />
        {opts.label && rectW > 120 && (
          <text
            x={anchorX + rectW - 10}
            y={y + 16}
            textAnchor="end"
            fill="#64748b"
            fontSize={10.5}
            fontWeight={600}
          >
            {opts.label}
          </text>
        )}
      </g>
    );
  };
}

export function renderForecastSeamDivider(opts: {
  futureCount: number;
  hasBars?: boolean;
  badgeText?: string;
  badgeOffsetY?: number;
}) {
  return (props: SeamShapeProps): ReactElement => {
    const x = Number(props.x ?? 0);
    const y = Number(props.y ?? 0);
    const width = Number(props.width ?? 0);
    const height = Number(props.height ?? 0);
    if (!Number.isFinite(x) || !Number.isFinite(height) || height <= 0) {
      return <g />;
    }
    const { anchorX } = resolveAnchorX(x, width, opts.futureCount, Boolean(opts.hasBars));
    const rawLabel = opts.badgeText || '今日';
    const labelText = rawLabel.includes('今日') ? '今日' : rawLabel;
    const badgeW = Math.max(44, labelText.length * 14 + 18);
    const badgeY = y + (opts.badgeOffsetY ?? -22);

    return (
      <g pointerEvents="none" className="v3-forecast-seam-divider" data-divider-x={anchorX.toFixed(1)}>
        <line
          x1={anchorX}
          y1={y}
          x2={anchorX}
          y2={y + height}
          stroke="#94a3b8"
          strokeWidth={1.2}
          strokeDasharray="3 3"
        />
        <rect
          x={anchorX - badgeW / 2}
          y={badgeY}
          width={badgeW}
          height={19}
          rx={9.5}
          fill="#ffffff"
          stroke="#cbd5e1"
          strokeWidth={1}
        />
        <text
          x={anchorX}
          y={badgeY + 13}
          textAnchor="middle"
          fill="#475569"
          fontSize={10.5}
          fontWeight={600}
        >
          {labelText}
        </text>
      </g>
    );
  };
}
