/**
 * src/lib/quote.ts —— 契约 C3：引用 quote 长度硬上限（纯函数，无副作用）
 *
 * C3 契约（消费方 = 本分支；服务端分支 A 同口径产出 ≤300 字符 quote）：
 *   - quote 长度上限 **300 字符**，双方口径一致（都 ≤300 字符，不计省略标记）；
 *   - 超长必须截断并加省略标记，且 **不得破坏代理对（emoji / 组合字符）**。
 *
 * 计数口径：按 **Unicode 码点**（code point）计数，而不是 UTF-16 code unit。
 *   - `String.prototype.slice` 按 UTF-16 code unit 切分，会把 emoji（代理对）切成半个乱码；
 *     因此这里使用 `Array.from(text)`（按码点展开）后再截断。
 *   - 组合字符（如带音标的拉丁字母）由基础字符 + 组合符号组成，码点级截断不会打乱序列顺序，
 *     最多丢失尾部组合符号，不会产生非法码点。
 *
 * 输出长度保证：返回字符串的码点数 **恒 ≤ max**（省略标记计入长度），
 * 因此渲染到 DOM 的文本长度不会超过 300 字符。
 */

/** quote 长度硬上限（契约 C3） */
export const QUOTE_MAX_LENGTH = 300;
/** 截断省略标记 */
export const QUOTE_ELLIPSIS = '…';

/** 统计码点数（代理对计 1） */
export function countCodePoints(text: string): number {
  return Array.from(text).length;
}

/**
 * 截断 quote 至 `max` 字符（码点口径），超长时以省略标记收尾。
 *
 * @param text 原始引用文本
 * @param max  最大码点数，默认 300（契约 C3 硬上限）
 */
export function truncateQuote(text: string, max: number = QUOTE_MAX_LENGTH): string {
  if (typeof text !== 'string') {
    return '';
  }
  const limit = Math.max(1, Math.trunc(max));
  const codePoints = Array.from(text);
  if (codePoints.length <= limit) {
    return text;
  }
  return codePoints.slice(0, limit - 1).join('') + QUOTE_ELLIPSIS;
}

/** 是否超长（供 UI 决定是否显示"已截断"提示） */
export function isQuoteTruncated(text: string, max: number = QUOTE_MAX_LENGTH): boolean {
  return countCodePoints(text) > Math.max(1, Math.trunc(max));
}
