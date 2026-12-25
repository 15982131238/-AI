/*
 * src/lib/api.ts —— 安全问数前端唯一请求出入口（派单 K3 契约）。
 *
 * 纪律：
 * - 原生 fetch，同域携带 cookie；严禁引入第三方状态库与请求封装库（红线 4）；
 * - 只调用 POST /ext-api/v1/smart-query/validate（请求体 {"sql": string}），
 *   不提供自然语言提问入口（契约 K3：不提供自然语言提问入口）；
 * - 技术路径与后端线格式字段名（ok / violations / safe_sql）只允许出现在本文件；
 *   组件层一律消费映射后的领域模型与中文文案，用户可见面零技术术语（ui-spec §6-8）；
 * - 后端英文报文一律不透出：非 2xx 状态一律映射为固定中文话术
 *   （401 与 403 区分为两类：登录已失效 / 无权访问，红线 5）；
 * - 拦截原因为门禁中文说明（形如「E_XXX: 中文原因」），展示前剥离技术前缀码，
 *   只呈现通俗中文原因（stripViolationCode 纯函数，供单测覆盖）。
 */

const BASE = '/ext-api/v1/smart-query';

/* ---------------------------------------------------------------------------
 * 领域模型（组件层只允许消费以下类型）
 * ------------------------------------------------------------------------- */

export interface ValidateResult {
  /** 是否通过安全校验 */
  ok: boolean;
  /** 拦截原因列表（已剥离技术前缀码的通俗中文） */
  reasons: string[];
  /** 改写后的安全语句（未通过时为 null） */
  safeStatement: string | null;
}

/* ---------------------------------------------------------------------------
 * 错误模型：组件层只消费 ApiError.message（中文），永不接触原始报文
 * ------------------------------------------------------------------------- */

/**
 * 错误类别：
 * - `unauthenticated`：401 未登录 / 会话已失效 → 固定「登录已失效」提示页；
 * - `denied`：403 已登录但无权限 → 固定「无权访问」提示页。
 * 两者必须区分（登录过期不得被引导去「联系管理员开通」）。
 */
export type ApiErrorKind = 'unauthenticated' | 'denied' | 'business' | 'server' | 'network';

/** 401 / 403 两类鉴权错误的种类（页面据此选择固定中文提示页）。 */
export type AuthFailureKind = 'unauthenticated' | 'denied';

export class ApiError extends Error {
  readonly kind: ApiErrorKind;

  readonly code: string;

  constructor(kind: ApiErrorKind, message: string, code = '') {
    super(message);
    this.name = 'ApiError';
    this.kind = kind;
    this.code = code;
  }
}

const DENIED_MESSAGE = '您没有使用安全问数的权限，请联系管理员开通';
const UNAUTHENTICATED_MESSAGE = '登录已失效';
const SERVER_MESSAGE = '服务暂时不可用，请稍后重试';
const NETWORK_MESSAGE = '网络连接异常，请检查网络后重试';
const BUSINESS_FALLBACK_MESSAGE = '本次校验未能完成，请稍后重试';

/** 从响应体中尽力读取 detail 对象；形态不符一律返回 null（不透出原文）。 */
function readErrorDetail(body: unknown): { code: string; message: string } | null {
  if (typeof body !== 'object' || body === null) {
    return null;
  }
  const candidate = body as { detail?: unknown };
  if (typeof candidate.detail !== 'object' || candidate.detail === null) {
    return null;
  }
  const detail = candidate.detail as { code?: unknown; message?: unknown };
  const message = typeof detail.message === 'string' && detail.message.length > 0 ? detail.message : '';
  const code = typeof detail.code === 'string' ? detail.code : '';
  if (message.length === 0) {
    return null;
  }
  return { code, message };
}

/**
 * 鉴权类错误判定（纯函数，供单测覆盖）：
 * 401 → `unauthenticated`（登录已失效），403 → `denied`（无权访问）；
 * 其余错误类别一律返回 null（按普通业务/服务错误处理）。
 */
export function authErrorKind(error: unknown): AuthFailureKind | null {
  if (error instanceof ApiError) {
    if (error.kind === 'unauthenticated' || error.kind === 'denied') {
      return error.kind;
    }
  }
  return null;
}

/** 状态码 → 统一中文错误（纯函数，供单测覆盖）。 */
export function mapStatusToError(status: number, body: unknown): ApiError {
  if (status === 401) {
    return new ApiError('unauthenticated', UNAUTHENTICATED_MESSAGE);
  }
  if (status === 403) {
    return new ApiError('denied', DENIED_MESSAGE);
  }
  if (status === 400) {
    const detail = readErrorDetail(body);
    if (detail !== null) {
      return new ApiError('business', detail.message, detail.code);
    }
    return new ApiError('business', BUSINESS_FALLBACK_MESSAGE);
  }
  return new ApiError('server', SERVER_MESSAGE);
}

/* ---------------------------------------------------------------------------
 * 后端线格式（snake_case 字段只允许出现在本层）
 * ------------------------------------------------------------------------- */

interface WireValidateResponse {
  ok: boolean;
  violations: string[];
  safe_sql: string | null;
}

/** 门禁拦截原因的技术前缀码形态（与后端 sql_security_gate 约定一致）。 */
const VIOLATION_CODE_RE = /^E_[A-Z0-9_]+$/;

/** 行首「违规码 + 冒号」前缀形态（仅匹配头部；冒号含全角/半角变体，
 * 允许冒号前后空白；消息内部再出现冒号不影响本匹配）。 */
const LEADING_VIOLATION_CODE_RE = /^E_[A-Z0-9_]+\s*[：:]\s*/;

/**
 * 剥离拦截原因的技术前缀码，只保留通俗中文原因（纯函数，供单测覆盖）：
 * 先按行首「违规码 + 冒号」前缀形态剥离（评审 §7.3：消息内标识符含全角冒号时，
 * 旧「取首个冒号」逻辑会取错分隔位置导致前缀码漏显，故前缀剥离必须优先）；
 * 未命中前缀形态时回退既有冒号逻辑（无前缀码形态原样返回）。
 */
export function stripViolationCode(violation: string): string {
  const trimmed = violation.trim();
  const prefixMatch = LEADING_VIOLATION_CODE_RE.exec(trimmed);
  if (prefixMatch !== null) {
    return trimmed.slice(prefixMatch[0].length).trim();
  }
  const separatorIndex = trimmed.indexOf('：') >= 0 ? trimmed.indexOf('：') : trimmed.indexOf(':');
  if (separatorIndex <= 0) {
    return trimmed;
  }
  const head = trimmed.slice(0, separatorIndex).trim();
  if (VIOLATION_CODE_RE.test(head)) {
    return trimmed.slice(separatorIndex + 1).trim();
  }
  return trimmed;
}

/** 线格式 → 领域模型（纯函数，供单测覆盖）。 */
export function mapValidateResponse(wire: WireValidateResponse): ValidateResult {
  return {
    ok: wire.ok === true,
    reasons: Array.isArray(wire.violations) ? wire.violations.map(stripViolationCode) : [],
    safeStatement: typeof wire.safe_sql === 'string' && wire.safe_sql.length > 0 ? wire.safe_sql : null,
  };
}

/* ---------------------------------------------------------------------------
 * 端点封装（派单 K3 契约逐条对应：唯一端点，请求体恰为 {"sql": string}）
 * ------------------------------------------------------------------------- */

export async function validateQuery(statement: string): Promise<ValidateResult> {
  let response: Response;
  try {
    response = await fetch(`${BASE}/validate`, {
      method: 'POST',
      credentials: 'include',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ sql: statement }),
    });
  } catch {
    throw new ApiError('network', NETWORK_MESSAGE);
  }
  if (!response.ok) {
    throw mapStatusToError(response.status, await parseBody(response));
  }
  return mapValidateResponse((await parseBody(response)) as WireValidateResponse);
}

async function parseBody(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}
