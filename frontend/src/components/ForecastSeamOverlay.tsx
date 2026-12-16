import type { ReactElement } from 'react';

export interface SeamShapeProps {
  x?: number;
  y?: number;
  width?: number;
  height?: number;
}

/**
 * Recharts ReferenceArea 自定义背景渲染器：
 * 传入 x1=firstForecast.axis, x2=lastForecast.axis，
 * Recharts 给出的 x 为 W50 柱体中心、width 为 W50 中心到末尾预测周中心的距离。
 * 通过 step = width / max(1, futureCount - 1) 精确推算 W49|W50 柱间中缝 seamX = x - step / 2，
 * 使浅蓝预测背景严格从中缝开始、绝不劈开 W50 柱体。
 */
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
    let seamX: number;
    let rectW: number;
    if (opts.hasBars) {
      // scaleBand 下 ReferenceArea(x1=W50, x2=W_end) 的 x 即 W49|W50 柱间中缝，width 精确覆盖至末尾预测周右沿
      seamX = x;
      rectW = Math.max(0, width);
    } else {
      // scalePoint 下 x 为 W50 点中心，width 为 (futureCount-1)*step，回退半个步长即精确中缝
      const steps = Math.max(1, opts.futureCount - 1);
      const step = width > 0 ? width / steps : 64;
      seamX = x - step / 2;
      rectW = Math.max(0, width + step / 2);
    }

    return (
      <g className="v3-forecast-seam-bg" data-seam-x={seamX.toFixed(1)}>
        <rect
          x={seamX}
          y={y}
          width={rectW}
          height={height}
          fill="#EFF6FF"
          fillOpacity={1}
        />
        {opts.label && rectW > 120 && (
          <text
            x={seamX + rectW - 10}
            y={y + 16}
            textAnchor="end"
            fill="#2563eb"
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

/**
 * Recharts ReferenceArea 自定义前景分界线渲染器（配合 isFront）：
 * 在完全相同的柱间中缝 seamX 处绘制橙色虚线与「今日（预测起点）」胶囊，
 * 既不劈开任何柱体，也不与右侧数据点或事件标注重叠。
 */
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
    let seamX: number;
    if (opts.hasBars) {
      seamX = x;
    } else {
      const steps = Math.max(1, opts.futureCount - 1);
      const step = width > 0 ? width / steps : 64;
      seamX = x - step / 2;
    }
    const labelText = opts.badgeText || '今日（预测起点）';
    const badgeW = labelText.length > 7 ? 112 : 92;
    const badgeY = y + (opts.badgeOffsetY ?? -24);

    return (
      <g pointerEvents="none" className="v3-forecast-seam-divider" data-divider-x={seamX.toFixed(1)}>
        <line
          x1={seamX}
          y1={y}
          x2={seamX}
          y2={y + height}
          stroke="#f97316"
          strokeWidth={1.8}
          strokeDasharray="4 4"
        />
        <rect
          x={seamX - badgeW / 2}
          y={badgeY}
          width={badgeW}
          height={20}
          rx={10}
          fill="#f97316"
        />
        <text
          x={seamX}
          y={badgeY + 13.5}
          textAnchor="middle"
          fill="#ffffff"
          fontSize={10.5}
          fontWeight={700}
        >
          {labelText}
        </text>
      </g>
    );
  };
}
