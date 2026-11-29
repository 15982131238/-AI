/**
 * src/lib/bbox.ts —— 契约 C9：PDF 红框溯源坐标换算（纯函数，无副作用）
 *
 * C9 契约（定义方 = 本分支，消费方 = 分支 D）：
 *   - 服务端 bbox 为 **归一化 0–1000 的整数元组** `[x1, y1, x2, y2]`；
 *   - 前端提供 `toPercentRect(bbox)` → `{ left, top, width, height }`（单位 %，0–100），
 *     供绝对定位（position: absolute; left/top/width/height 以 % 表达）。
 *
 * Fail-Closed 原则（红线：禁止静默产出错误坐标）：
 *   任何越界 / 负数 / 非有限数 / 非整数 / 长度错误 / 退化矩形，
 *   一律抛出 `BboxValidationError`（携带明确错误码），绝不返回猜测坐标。
 *   调用方若需"不抛异常"语义，请使用 `tryToPercentRect`（返回 null + 错误码）。
 */

/** 归一化坐标下界 */
export const BBOX_NORMALIZED_MIN = 0;
/** 归一化坐标上界 */
export const BBOX_NORMALIZED_MAX = 1000;
/** 百分比满量程 */
export const PERCENT_FULL_SCALE = 100;

/** 错误码枚举（供调用方分支处理与静态断言使用） */
export type BboxErrorCode =
  | 'BBOX_NOT_ARRAY'
  | 'BBOX_LENGTH_INVALID'
  | 'BBOX_NOT_FINITE'
  | 'BBOX_NOT_INTEGER'
  | 'BBOX_OUT_OF_RANGE'
  | 'BBOX_DEGENERATE';

/** 归一化 bbox 的输入形态 */
export type NormalizedBBox = [number, number, number, number];

/** 百分比矩形输出形态（0–100） */
export interface PercentRect {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** 校验失败时抛出的异常，携带可判定错误码 */
export class BboxValidationError extends Error {
  readonly code: BboxErrorCode;

  constructor(code: BboxErrorCode, message: string) {
    super(`[${code}] ${message}`);
    this.name = 'BboxValidationError';
    this.code = code;
  }
}

/** 是否为有限数（NaN / ±Infinity 一律拒绝） */
function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

/** 校验并归一化入参，失败即抛错（Fail-Closed） */
function assertValidBBox(bbox: unknown): NormalizedBBox {
  if (!Array.isArray(bbox)) {
    throw new BboxValidationError('BBOX_NOT_ARRAY', 'bbox 必须是数组 [x1, y1, x2, y2]');
  }
  if (bbox.length !== 4) {
    throw new BboxValidationError(
      'BBOX_LENGTH_INVALID',
      `bbox 长度必须为 4，实际为 ${bbox.length}`,
    );
  }
  for (const value of bbox) {
    if (!isFiniteNumber(value)) {
      throw new BboxValidationError(
        'BBOX_NOT_FINITE',
        `bbox 含非有限数：${String(value)}`,
      );
    }
  }
  for (const value of bbox) {
    if (!Number.isInteger(value)) {
      throw new BboxValidationError(
        'BBOX_NOT_INTEGER',
        `bbox 必须为整数（归一化 0-${BBOX_NORMALIZED_MAX}），实际含 ${value}`,
      );
    }
  }
  for (const value of bbox) {
    if (value < BBOX_NORMALIZED_MIN || value > BBOX_NORMALIZED_MAX) {
      throw new BboxValidationError(
        'BBOX_OUT_OF_RANGE',
        `bbox 分量必须落在 ${BBOX_NORMALIZED_MIN}-${BBOX_NORMALIZED_MAX}，实际为 ${value}`,
      );
    }
  }
  const [x1, y1, x2, y2] = bbox as NormalizedBBox;
  if (x2 <= x1 || y2 <= y1) {
    throw new BboxValidationError(
      'BBOX_DEGENERATE',
      `bbox 退化（x2 必须大于 x1 且 y2 必须大于 y1）：[${x1}, ${y1}, ${x2}, ${y2}]`,
    );
  }
  return [x1, y1, x2, y2];
}

/**
 * 归一化 bbox（0–1000 整数元组）→ 百分比矩形（0–100 百分比）。
 *
 * @throws {BboxValidationError} 入参不合法（越界 / 负数 / 非有限 / 非整数 / 长度错 / 退化）。
 */
export function toPercentRect(bbox: NormalizedBBox): PercentRect {
  const [x1, y1, x2, y2] = assertValidBBox(bbox);
  const scale = PERCENT_FULL_SCALE / BBOX_NORMALIZED_MAX;
  return {
    left: x1 * scale,
    top: y1 * scale,
    width: (x2 - x1) * scale,
    height: (y2 - y1) * scale,
  };
}

/** 非抛异常版本：返回 null + 明确错误码（供 UI 容错分支使用） */
export function tryToPercentRect(
  bbox: unknown,
): { ok: true; rect: PercentRect } | { ok: false; code: BboxErrorCode; message: string } {
  try {
    return { ok: true, rect: toPercentRect(bbox as NormalizedBBox) };
  } catch (error) {
    if (error instanceof BboxValidationError) {
      return { ok: false, code: error.code, message: error.message };
    }
    return {
      ok: false,
      code: 'BBOX_NOT_ARRAY',
      message: error instanceof Error ? error.message : String(error),
    };
  }
}
