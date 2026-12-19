/*
 * src/lib/api.ts —— 成员管理前端唯一请求出入口（派单 K2 契约）。
 *
 * 纪律：
 * - 原生 fetch，同域携带 cookie；严禁引入第三方状态库与请求封装库（红线 4）；
 * - 技术路径与后端线格式字段名只允许出现在本文件；组件层一律使用映射后
 *   的驼峰领域模型与中文文案，用户可见面零技术术语（ui-spec §6-8）；
 * - 后端英文报文一律不透出：409 业务错误仅取 detail 中的人工中文说明，
 *   其余状态一律映射为固定中文话术（401 与 403 区分为两类鉴权错误，
 *   分别转「登录已失效」页与「无权访问」页）。
 */

const BASE = '/ext-api/v1/admin/members';

/* ---------------------------------------------------------------------------
 * 领域模型（组件层只允许消费以下类型）
 * ------------------------------------------------------------------------- */

export interface MemberItem {
  id: number;
  username: string;
  displayName: string;
  deptId: number | null;
  deptName: string;
  role: string;
  roleLabel: string;
  email: string;
  phoneMasked: string;
  status: string;
  statusLabel: string;
  isSystemAdmin: boolean;
  lastLoginAt: string | null;
  createdAt: string;
}

export interface RoleOption {
  key: string;
  label: string;
}

export interface StatusOption {
  key: string;
  label: string;
}

export interface DeptNode {
  id: number;
  name: string;
  parentId: number | null;
}

export interface MemberMeta {
  roles: RoleOption[];
  departments: DeptNode[];
  statuses: StatusOption[];
}

export interface MemberListQuery {
  keyword: string;
  role: string;
  status: string;
  deptId: number | null;
  page: number;
  pageSize: number;
}

export interface MemberListResult {
  total: number;
  page: number;
  pageSize: number;
  items: MemberItem[];
}

export interface MemberDraft {
  username: string;
  displayName: string;
  deptId: number | null;
  role: string;
  email: string;
  phone: string;
}

export interface MemberUpdate {
  displayName?: string;
  deptId?: number | null;
  role?: string;
  email?: string;
  phone?: string;
}

export interface CreatedMember {
  id: number;
  username: string;
  initialPassword: string;
}

export type ImportVerdict = 'passed' | 'failed';

export interface ImportPreviewRow {
  line: number;
  username: string;
  displayName: string;
  deptName: string;
  role: string;
  verdict: ImportVerdict;
  reason: string | null;
}

export interface ImportPreviewResult {
  total: number;
  passed: number;
  failed: number;
  confirmToken: string;
  rows: ImportPreviewRow[];
}

export interface ImportConfirmResult {
  created: number;
  total: number;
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

/** 401 / 403 两类鉴权错误的种类（组件层据此选择固定中文提示页）。 */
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

const DENIED_MESSAGE = '您没有访问本页面的权限，请联系管理员开通';
const UNAUTHENTICATED_MESSAGE = '登录已失效';
const SERVER_MESSAGE = '服务暂时不可用，请稍后重试';
const NETWORK_MESSAGE = '网络连接异常，请检查网络后重试';
const INVALID_INPUT_MESSAGE = '填写的内容有误，请检查后重试';
const BUSINESS_FALLBACK_MESSAGE = '操作未能完成，请稍后重试';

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
  if (status === 409) {
    const detail = readErrorDetail(body);
    if (detail !== null) {
      return new ApiError('business', detail.message, detail.code);
    }
    return new ApiError('business', BUSINESS_FALLBACK_MESSAGE);
  }
  if (status === 422) {
    return new ApiError('business', INVALID_INPUT_MESSAGE);
  }
  return new ApiError('server', SERVER_MESSAGE);
}

async function parseBody(response: Response): Promise<unknown> {
  try {
    return await response.json();
  } catch {
    return null;
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${BASE}${path}`, {
      credentials: 'include',
      headers: { Accept: 'application/json' },
      ...init,
    });
  } catch {
    throw new ApiError('network', NETWORK_MESSAGE);
  }
  if (!response.ok) {
    throw mapStatusToError(response.status, await parseBody(response));
  }
  return (await parseBody(response)) as T;
}

/* ---------------------------------------------------------------------------
 * 后端线格式（snake_case 字段只允许出现在本层）
 * ------------------------------------------------------------------------- */

interface WireMemberItem {
  id: number;
  username: string;
  display_name: string;
  dept_id: number | null;
  dept_name: string;
  role: string;
  role_label: string;
  /** 后端契约：邮箱可为空（新建时选填、导入模板邮箱列可空）——线格式保留 null。 */
  email: string | null;
  phone_masked: string;
  status: string;
  status_label: string;
  is_system_admin: boolean;
  last_login_at: string | null;
  created_at: string;
}

interface WireListResponse {
  total: number;
  page: number;
  page_size: number;
  items: WireMemberItem[];
}

interface WireMeta {
  roles: { key: string; label: string }[];
  departments: { id: number; name: string; parent_id: number | null }[];
  statuses: { key: string; label: string }[];
}

interface WireCreated {
  id: number;
  username: string;
  initial_password: string;
}

interface WirePreviewRow {
  line: number;
  username: string;
  display_name: string;
  dept_name: string;
  role: string;
  verdict: string;
  reason: string | null;
}

interface WirePreview {
  total: number;
  passed: number;
  failed: number;
  confirm_token: string;
  rows: WirePreviewRow[];
}

/** 线格式 → 领域模型（纯函数，供单测覆盖）。 */
export function mapMemberItem(wire: WireMemberItem): MemberItem {
  return {
    id: wire.id,
    username: wire.username,
    displayName: wire.display_name,
    deptId: wire.dept_id,
    deptName: wire.dept_name,
    role: wire.role,
    roleLabel: wire.role_label,
    // 映射边界归一：后端可空邮箱一律归一为空串，组件层类型保持 string
    email: wire.email ?? '',
    phoneMasked: wire.phone_masked,
    status: wire.status,
    statusLabel: wire.status_label,
    isSystemAdmin: wire.is_system_admin === true,
    lastLoginAt: wire.last_login_at,
    createdAt: wire.created_at,
  };
}

/** 列表查询参数拼装（纯函数，供单测覆盖；空筛选项一律省略）。 */
export function buildListQuery(query: MemberListQuery): string {
  const params = new URLSearchParams();
  const keyword = query.keyword.trim();
  if (keyword.length > 0) {
    params.set('keyword', keyword);
  }
  if (query.role.length > 0) {
    params.set('role', query.role);
  }
  if (query.status.length > 0) {
    params.set('status', query.status);
  }
  if (query.deptId !== null) {
    params.set('dept_id', String(query.deptId));
  }
  params.set('page', String(query.page));
  params.set('page_size', String(query.pageSize));
  const text = params.toString();
  return text.length > 0 ? `?${text}` : '';
}

/* ---------------------------------------------------------------------------
 * 端点封装（派单 K2 契约逐条对应）
 * ------------------------------------------------------------------------- */

export async function listMembers(query: MemberListQuery): Promise<MemberListResult> {
  const wire = await request<WireListResponse>(`/members${buildListQuery(query)}`);
  return {
    total: wire.total,
    page: wire.page,
    pageSize: wire.page_size,
    items: wire.items.map(mapMemberItem),
  };
}

export async function fetchMeta(): Promise<MemberMeta> {
  const wire = await request<WireMeta>('/members/meta');
  return {
    roles: wire.roles.map((item) => ({ key: item.key, label: item.label })),
    departments: wire.departments.map((item) => ({
      id: item.id,
      name: item.name,
      parentId: item.parent_id === null ? null : item.parent_id,
    })),
    statuses: wire.statuses.map((item) => ({ key: item.key, label: item.label })),
  };
}

export async function createMember(draft: MemberDraft): Promise<CreatedMember> {
  const body: Record<string, unknown> = {
    username: draft.username,
    display_name: draft.displayName,
    dept_id: draft.deptId,
    role: draft.role,
  };
  // 邮箱与手机号为可选项：留空时不下发该字段
  if (draft.email.length > 0) {
    body.email = draft.email;
  }
  if (draft.phone.length > 0) {
    body.phone = draft.phone;
  }
  const wire = await request<WireCreated>('/members', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return { id: wire.id, username: wire.username, initialPassword: wire.initial_password };
}

interface WireUpdated {
  id: number;
  updated: string[];
}

export async function updateMember(id: number, changes: MemberUpdate): Promise<WireUpdated> {
  const body: Record<string, unknown> = {};
  if (changes.displayName !== undefined) {
    body.display_name = changes.displayName;
  }
  if (changes.deptId !== undefined) {
    body.dept_id = changes.deptId;
  }
  if (changes.role !== undefined) {
    body.role = changes.role;
  }
  if (changes.email !== undefined) {
    body.email = changes.email;
  }
  if (changes.phone !== undefined) {
    body.phone = changes.phone;
  }
  return request<WireUpdated>(`/members/${id}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
}

export async function setMemberStatus(
  id: number,
  status: 'active' | 'disabled',
): Promise<{ id: number; status: string }> {
  return request<{ id: number; status: string }>(`/members/${id}/status`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ status }),
  });
}

export async function resetMemberPassword(id: number): Promise<CreatedMember> {
  const wire = await request<WireCreated>(`/members/${id}/reset-password`, { method: 'POST' });
  return { id: wire.id, username: wire.username, initialPassword: wire.initial_password };
}

export const IMPORT_TEMPLATE_FILENAME = '成员导入模板.csv';

export async function downloadImportTemplate(): Promise<void> {
  let response: Response;
  try {
    // 后端端点为 /v1/admin/members/members/import-template（ROUTER_PREFIX + 端点装饰器）
    response = await fetch(`${BASE}/members/import-template`, { credentials: 'include' });
  } catch {
    throw new ApiError('network', NETWORK_MESSAGE);
  }
  if (!response.ok) {
    throw mapStatusToError(response.status, null);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = IMPORT_TEMPLATE_FILENAME;
  document.body.appendChild(link);
  link.click();
  link.remove();
  URL.revokeObjectURL(url);
}

/** 预检行映射：非 passed 一律按未通过处理（纯函数，供单测覆盖）。 */
export function mapPreviewRow(wire: WirePreviewRow): ImportPreviewRow {
  return {
    line: wire.line,
    username: wire.username,
    displayName: wire.display_name,
    deptName: wire.dept_name,
    role: wire.role,
    verdict: wire.verdict === 'passed' ? 'passed' : 'failed',
    reason: wire.reason,
  };
}

export async function previewImport(file: File): Promise<ImportPreviewResult> {
  const form = new FormData();
  form.append('file', file);
  const wire = await request<WirePreview>('/members/import-preview', {
    method: 'POST',
    body: form,
  });
  return {
    total: wire.total,
    passed: wire.passed,
    failed: wire.failed,
    confirmToken: wire.confirm_token,
    rows: wire.rows.map(mapPreviewRow),
  };
}

export async function confirmImport(confirmToken: string): Promise<ImportConfirmResult> {
  return request<ImportConfirmResult>('/members/import', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ confirm_token: confirmToken }),
  });
}
