import type { CSSProperties } from 'react';
import { tryToPercentRect } from '../lib/bbox';
import type { NormalizedBBoxTuple } from '../lib/types';
import { tokens } from '../theme/tokens';

/**
 * src/components/BboxOverlay.tsx
 *
 * 在「页面容器」上按契约 C9 叠加 PDF 红框溯源标记。
 * 坐标来源 = `toPercentRect(bbox)`（归一化 0–1000 → 百分比 0–100），
 * 红框色恒为色板 danger（#D93025），克制使用。
 *
 * Fail-Closed：bbox 非法时 **不渲染任何红框**，只在容器内给出错误提示，
 * 绝不静默产出错误坐标。
 */

export interface BboxOverlayProps {
  /** 归一化 0–1000 整数 bbox；为 null 表示无命中 */
  bbox: NormalizedBBoxTuple | null;
  /** 红框旁标注（如页码/角标序号） */
  label?: string;
  /** 容器附加类名 */
  className?: string;
}

export function BboxOverlay({ bbox, label, className }: BboxOverlayProps) {
  if (!bbox) {
    return null;
  }

  const result = tryToPercentRect(bbox);
  if (!result.ok) {
    return (
      <div
        className={`pointer-events-none absolute inset-0 ${className ?? ''}`.trim()}
        data-testid="bbox-overlay-invalid"
      >
        <span
          className="absolute left-2 top-2 rounded border px-1 py-0.5 text-xs"
          style={{ color: tokens.colors.danger, borderColor: tokens.colors.danger }}
        >
          红框定位失败（{result.code}）
        </span>
      </div>
    );
  }

  const { left, top, width, height } = result.rect;
  const rectStyle: CSSProperties = {
    left: `${left}%`,
    top: `${top}%`,
    width: `${width}%`,
    height: `${height}%`,
    borderColor: tokens.colors.danger,
  };

  return (
    <div
      className={`pointer-events-none absolute inset-0 ${className ?? ''}`.trim()}
      data-testid="bbox-overlay"
    >
      <div
        className="absolute rounded-sm border-2"
        style={rectStyle}
        data-testid="bbox-rect"
      />
      {label ? (
        <span
          className="absolute rounded-sm border px-1 py-0.5 text-xs"
          style={{
            left: `${left}%`,
            top: `${Math.max(0, top - 20)}%`,
            color: tokens.colors.danger,
            borderColor: tokens.colors.danger,
            backgroundColor: tokens.colors.bgCanvas,
          }}
          data-testid="bbox-label"
        >
          {label}
        </span>
      ) : null}
    </div>
  );
}

export default BboxOverlay;
