import type { ReactElement } from 'react';

export interface SeamShapeProps {
  x?: number;
  y?: number;
  width?: number;
  height?: number;
}

/**
 * 计算「四点重合」的预测起点 X 坐标（对标 Power BI / SAP IBP）：
 * 支持两种 ReferenceArea 传参方式：
 * 1) anchorAtStart=true（推荐）：x1=lastHist.axis, x2=lastForecast.axis，
 *    即使只有 1 个未来预测点（如全年按月聚合时的 2026-12），width 仍严格等于真实跨度，
 *    零硬编码回退、100% 像素级重合。
 * 2) 默认兼容模式：x1=firstForecast.axis, x2=lastForecast.axis。
 */
function resolveAnchorX(
  x: number,
  width: number,
  futureCount: number,
  hasBars: boolean,
  anchorAtStart?: boolean,
): { anchorX: number; rectW: number } {
  if (anchorAtStart) {
    if (hasBars) {
      // scaleBand 下 x1=lastHist, x2=lastForecast 覆盖 (1 + futureCount) 个柱槽，分隔线落在 lastHist 右边缘
      const totalBands = Math.max(2, futureCount + 1);
      const bandW = width > 0 ? width / totalBands : 48;
      const anchorX = x + bandW;
      return { anchorX, rectW: Math.max(0, width - bandW) };
    }
    // scalePoint 下 x 直接就是 lastHist 点中心，width 直接是到 lastForecast 的精确像素距离
    return { anchorX: x, rectW: Math.max(0, width) };
  }

  if (hasBars) {
    const bandW = width > 0 ? width / Math.max(1, futureCount) : 64;
    const anchorX = x - bandW / 2;
    return { anchorX, rectW: Math.max(0, width + bandW / 2) };
  }
  const steps = Math.max(1, futureCount - 1);
  const step = width > 0 ? width / steps : 64;
  const anchorX = x - step;
  return { anchorX, rectW: Math.max(0, width + step) };
}

export function renderForecastZoneBg(opts: {
  futureCount: number;
  hasBars: boolean;
  label?: string;
  anchorAtStart?: boolean;
}) {
  return (props: SeamShapeProps): ReactElement => {
    const x = Number(props.x ?? 0);
    const y = Number(props.y ?? 0);
    const width = Number(props.width ?? 0);
    const height = Number(props.height ?? 0);
    if (!Number.isFinite(x) || !Number.isFinite(height) || height <= 0) {
      return <g />;
    }
    const { anchorX, rectW } = resolveAnchorX(x, width, opts.futureCount, opts.hasBars, opts.anchorAtStart);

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
        {opts.label && rectW > 130 && (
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
  anchorAtStart?: boolean;
  minBadgeX?: number;
}) {
  return (props: SeamShapeProps): ReactElement => {
    const x = Number(props.x ?? 0);
    const y = Number(props.y ?? 0);
    const width = Number(props.width ?? 0);
    const height = Number(props.height ?? 0);
    if (!Number.isFinite(x) || !Number.isFinite(height) || height <= 0) {
      return <g />;
    }
    const { anchorX } = resolveAnchorX(x, width, opts.futureCount, Boolean(opts.hasBars), opts.anchorAtStart);
    const rawLabel = opts.badgeText || '今日';
    const labelText = rawLabel.includes('今日') ? '今日' : rawLabel;
    const badgeW = Math.max(44, labelText.length * 14 + 18);
    const badgeY = y + (opts.badgeOffsetY ?? -22);
    // 防止「今日」徽章在极左场景下与 Y 轴刻度文字（如 18万）碰撞
    const safeMinX = (opts.minBadgeX ?? 72) + badgeW / 2;
    const badgeCenterX = Math.max(safeMinX, anchorX);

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
          x={badgeCenterX - badgeW / 2}
          y={badgeY}
          width={badgeW}
          height={19}
          rx={9.5}
          fill="#ffffff"
          stroke="#cbd5e1"
          strokeWidth={1}
        />
        <text
          x={badgeCenterX}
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
