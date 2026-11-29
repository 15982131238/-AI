/**
 * src/lib/api.ts —— 数据 API 薄封装（原生 fetch，K3 契约）
 *
 * 红线 4（双前端铁律）：apps/* 统一原生 fetch 自写薄封装，严禁引入 client 端
 * （状态库 + ~/api/*）或 platform 端（状态库 + @/controllers/API/*）的混用形态，
 * 亦不引入任何第三方请求库；E05 断言按词级扫描，本文件注释亦不出现禁词字面量。
 *
 * K3：看板经同域 Nginx 调 GET /ext-api/v1/audit/views/{view_name}，
 * view_name ∈ 4 个只读审计视图白名单；响应 {columns, rows, truncated}。
 */

import type { AuditViewName, AuditViewResponse, AuditViewRow } from './types';

/** K3 审计视图 API 路径（同域相对路径，由 Nginx 反代至 jty-extensions） */
export const AUDIT_VIEWS_BASE_PATH = '/ext-api/v1/audit/views/';

/** 拉取失败（网络 / HTTP 状态 / 响应形态不符契约） */
export class AuditViewFetchError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'AuditViewFetchError';
  }
}

/** K3 响应外壳运行时校验（Fail-Closed：形态不符即报错，不渲染脏数据） */
export function isAuditViewResponse(value: unknown): value is AuditViewResponse {
  if (typeof value !== 'object' || value === null) {
    return false;
  }
  const record = value as Record<string, unknown>;
  if (!Array.isArray(record.columns) || !record.columns.every((c) => typeof c === 'string')) {
    return false;
  }
  if (typeof record.truncated !== 'boolean') {
    return false;
  }
  if (!Array.isArray(record.rows)) {
    return false;
  }
  return record.rows.every((row) => {
    if (typeof row !== 'object' || row === null) {
      return false;
    }
    const cells = Object.values(row as Record<string, unknown>);
    return cells.every(
      (cell) =>
        cell === null
        || typeof cell === 'string'
        || typeof cell === 'number'
        || typeof cell === 'boolean',
    );
  });
}

/** 拉取一个只读审计视图（同域 Cookie 免登，K3/红线 6：只读视图，无写接口） */
export async function fetchAuditView(
  viewName: AuditViewName,
  signal?: AbortSignal,
): Promise<AuditViewResponse> {
  let resp: Response;
  try {
    resp = await fetch(AUDIT_VIEWS_BASE_PATH + encodeURIComponent(viewName), {
      method: 'GET',
      headers: { Accept: 'application/json' },
      credentials: 'same-origin',
      signal,
    });
  } catch (cause) {
    throw new AuditViewFetchError(`视图 ${viewName} 网络请求失败：${String(cause)}`);
  }
  if (!resp.ok) {
    throw new AuditViewFetchError(`视图 ${viewName} 拉取失败：HTTP ${resp.status}`);
  }
  let payload: unknown;
  try {
    payload = await resp.json();
  } catch {
    throw new AuditViewFetchError(`视图 ${viewName} 响应不是合法 JSON`);
  }
  if (!isAuditViewResponse(payload)) {
    throw new AuditViewFetchError(`视图 ${viewName} 响应形态不符 K3 契约（应含 columns/rows/truncated）`);
  }
  return payload;
}

/** 行取数：期望列名依次尝试，取第一个数值型单元格（字符串数字兼容），否则 null */
export function pickNumber(row: AuditViewRow, keys: readonly string[]): number | null {
  for (const key of keys) {
    const cell = row[key];
    if (typeof cell === 'number' && Number.isFinite(cell)) {
      return cell;
    }
    if (typeof cell === 'string' && cell.trim() !== '' && Number.isFinite(Number(cell))) {
      return Number(cell);
    }
  }
  return null;
}

/** 行取数：期望列名依次尝试，取第一个非空字符串型单元格，否则 null */
export function pickText(row: AuditViewRow, keys: readonly string[]): string | null {
  for (const key of keys) {
    const cell = row[key];
    if (typeof cell === 'string' && cell.trim() !== '') {
      return cell;
    }
    if (typeof cell === 'number' || typeof cell === 'boolean') {
      return String(cell);
    }
  }
  return null;
}
