import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  authErrorKind,
  buildListQuery,
  confirmImport,
  createMember,
  downloadImportTemplate,
  fetchMeta,
  listMembers,
  mapMemberItem,
  mapPreviewRow,
  mapStatusToError,
  previewImport,
  resetMemberPassword,
  setMemberStatus,
  updateMember,
} from './api';

describe('buildListQuery', () => {
  it('拼接筛选条件与分页参数，并对关键词编码', () => {
    const query = buildListQuery({
      keyword: '张三',
      role: 'member',
      status: 'active',
      deptId: 7,
      page: 2,
      pageSize: 20,
    });
    expect(query).toBe('?keyword=%E5%BC%A0%E4%B8%89&role=member&status=active&dept_id=7&page=2&page_size=20');
  });

  it('空筛选项一律省略，仅保留分页参数', () => {
    const query = buildListQuery({ keyword: '', role: '', status: '', deptId: null, page: 1, pageSize: 20 });
    expect(query).toBe('?page=1&page_size=20');
  });

  it('关键词两端空白被裁剪', () => {
    const query = buildListQuery({ keyword: '  abc  ', role: '', status: '', deptId: null, page: 1, pageSize: 20 });
    expect(query).toBe('?keyword=abc&page=1&page_size=20');
  });
});

const wireRow = {
  id: 12,
  username: 'zhangsan',
  display_name: '张三',
  dept_id: 7,
  dept_name: '路线一所',
  role: 'member',
  role_label: '普通成员',
  email: 'zhangsan@example.com',
  phone_masked: '138****1234',
  status: 'active',
  status_label: '启用',
  is_system_admin: false,
  last_login_at: '2026-11-27T09:12:00',
  created_at: '2026-01-05T10:00:00',
};

describe('mapMemberItem', () => {
  it('线格式映射为驼峰领域模型，手机号仅透传脱敏值', () => {
    expect(mapMemberItem(wireRow)).toEqual({
      id: 12,
      username: 'zhangsan',
      displayName: '张三',
      deptId: 7,
      deptName: '路线一所',
      role: 'member',
      roleLabel: '普通成员',
      email: 'zhangsan@example.com',
      phoneMasked: '138****1234',
      status: 'active',
      statusLabel: '启用',
      isSystemAdmin: false,
      lastLoginAt: '2026-11-27T09:12:00',
      createdAt: '2026-01-05T10:00:00',
    });
  });

  it('未登录时间与空部门原样保留为空形态', () => {
    const item = mapMemberItem({ ...wireRow, last_login_at: null, dept_id: null, dept_name: '' });
    expect(item.lastLoginAt).toBeNull();
    expect(item.deptId).toBeNull();
    expect(item.deptName).toBe('');
  });

  it('空邮箱（后端可空）在映射边界归一为空串，组件层类型保持非空', () => {
    const item = mapMemberItem({ ...wireRow, email: null });
    expect(item.email).toBe('');
  });
});

describe('mapStatusToError', () => {
  it('409 业务错误仅展示后端中文说明与错误码', () => {
    const err = mapStatusToError(409, { detail: { code: 'E_LAST_ADMIN', message: '至少保留一名启用状态的管理员' } });
    expect(err.kind).toBe('business');
    expect(err.code).toBe('E_LAST_ADMIN');
    expect(err.message).toBe('至少保留一名启用状态的管理员');
  });

  it('409 说明缺失或形态不符时回退通用中文，不透出原始报文', () => {
    expect(mapStatusToError(409, null).message).not.toContain('anything-raw');
    expect(mapStatusToError(409, { detail: 'plain english text' }).message).not.toContain('english');
    expect(mapStatusToError(409, { detail: { message: '' } }).message.length).toBeGreaterThan(0);
  });

  it('401（未登录）与 403（无权限）区分为两类鉴权错误', () => {
    expect(mapStatusToError(401, null).kind).toBe('unauthenticated');
    expect(mapStatusToError(403, null).kind).toBe('denied');
    expect(mapStatusToError(401, null).message).not.toBe(mapStatusToError(403, null).message);
  });

  it('422 输入有误映射为统一中文提示', () => {
    const err = mapStatusToError(422, { detail: [{ msg: 'field required' }] });
    expect(err.kind).toBe('business');
    expect(err.message).not.toContain('field required');
  });

  it('其余状态一律服务异常话术，后端英文不透出', () => {
    const err = mapStatusToError(500, { message: 'internal boom' });
    expect(err.kind).toBe('server');
    expect(err.message).toBe('服务暂时不可用，请稍后重试');
  });
});

describe('mapPreviewRow', () => {
  it('通过行保留空说明', () => {
    const row = mapPreviewRow({
      line: 1,
      username: 'lisi',
      display_name: '李四',
      dept_name: '桥隧所',
      role: 'member',
      verdict: 'passed',
      reason: null,
    });
    expect(row.verdict).toBe('passed');
    expect(row.reason).toBeNull();
  });

  it('非 passed 一律按未通过处理，原因原样保留', () => {
    const row = mapPreviewRow({
      line: 7,
      username: 'wangwu',
      display_name: '王五',
      dept_name: '',
      role: '',
      verdict: 'failed',
      reason: '第 7 行：用户名已存在',
    });
    expect(row.verdict).toBe('failed');
    expect(row.reason).toBe('第 7 行：用户名已存在');
  });
});

/**
 * 端点 URL 契约（表驱动）：
 * 每个成员接口函数请求的 URL 必须逐字等于后端路由表
 * （jty-extensions/app/routers/admin_members.py 的装饰器清单：
 *  ROUTER_PREFIX='/v1/admin/members' + 端点路径；网关入口带 /ext-api 前缀）。
 * 后端行号见下表 comment 列，路由一旦调整本表必须同步。
 */
describe('成员接口请求 URL 契约', () => {
  const CASES: {
    name: string;
    /** 后端路由出处（文件:行号 + 装饰器） */
    backend: string;
    expectedUrl: string;
    /** 成功响应体（合成，最小契约形态） */
    responseBody: unknown;
    run: () => Promise<unknown>;
  }[] = [
    {
      name: '成员列表',
      backend: 'admin_members.py:668 @router.get("/members")',
      expectedUrl: '/ext-api/v1/admin/members/members?page=1&page_size=20',
      responseBody: { total: 0, page: 1, page_size: 20, items: [] },
      run: () => listMembers({ keyword: '', role: '', status: '', deptId: null, page: 1, pageSize: 20 }),
    },
    {
      name: '成员元信息',
      backend: 'admin_members.py:706 @router.get("/members/meta")',
      expectedUrl: '/ext-api/v1/admin/members/members/meta',
      responseBody: { roles: [], departments: [], statuses: [] },
      run: () => fetchMeta(),
    },
    {
      name: '新建成员',
      backend: 'admin_members.py:712 @router.post("/members")',
      expectedUrl: '/ext-api/v1/admin/members/members',
      responseBody: { id: 1, username: 'newuser', initial_password: '合成初始口令-0001' },
      run: () =>
        createMember({
          username: 'newuser',
          displayName: '新建成员',
          deptId: 1,
          role: 'member',
          email: '',
          phone: '',
        }),
    },
    {
      name: '修改成员',
      backend: 'admin_members.py:733 @router.patch("/members/{member_id}")',
      expectedUrl: '/ext-api/v1/admin/members/members/7',
      responseBody: { id: 7, updated: ['display_name'] },
      run: () => updateMember(7, { displayName: '改名' }),
    },
    {
      name: '启用停用成员',
      backend: 'admin_members.py:763 @router.post("/members/{member_id}/status")',
      expectedUrl: '/ext-api/v1/admin/members/members/7/status',
      responseBody: { id: 7, status: 'active' },
      run: () => setMemberStatus(7, 'active'),
    },
    {
      name: '重置口令',
      backend: 'admin_members.py:787 @router.post("/members/{member_id}/reset-password")',
      expectedUrl: '/ext-api/v1/admin/members/members/7/reset-password',
      responseBody: { id: 7, username: 'synthetic', initial_password: '合成初始口令-0002' },
      run: () => resetMemberPassword(7),
    },
    {
      name: '下载导入模板',
      backend: 'admin_members.py:808 @router.get("/members/import-template")',
      expectedUrl: '/ext-api/v1/admin/members/members/import-template',
      responseBody: 'username,display_name\n',
      run: () => downloadImportTemplate(),
    },
    {
      name: '导入预检',
      backend: 'admin_members.py:820 @router.post("/members/import-preview")',
      expectedUrl: '/ext-api/v1/admin/members/members/import-preview',
      responseBody: { total: 0, passed: 0, failed: 0, confirm_token: 'SYNTHETIC-TOKEN-0003', rows: [] },
      run: () => previewImport(new File(['username\n'], 'a.csv')),
    },
    {
      name: '确认导入',
      backend: 'admin_members.py:845 @router.post("/members/import")',
      expectedUrl: '/ext-api/v1/admin/members/members/import',
      responseBody: { created: 0, total: 0 },
      run: () => confirmImport('SYNTHETIC-TOKEN-0003'),
    },
  ];

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('每个接口函数请求的 URL 逐字等于后端路由', async () => {
    for (const testCase of CASES) {
      const requested: string[] = [];
      vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
        requested.push(String(input));
        return new Response(JSON.stringify(testCase.responseBody), { status: 200 });
      });
      // 下载模板函数在 node 环境无 DOM：桩一个最小 document，避免测试环境缺失误报
      vi.stubGlobal('document', {
        createElement: () => ({
          href: '',
          download: '',
          click: () => {},
          remove: () => {},
        }),
        body: { appendChild: () => {} },
      });
      await testCase.run();
      expect(requested, `接口「${testCase.name}」的请求 URL（后端 ${testCase.backend}）`).toEqual([
        testCase.expectedUrl,
      ]);
    }
  });
});

describe('authErrorKind', () => {
  it('401 与 403 分别返回 unauthenticated 与 denied，其余类别返回 null', () => {
    expect(authErrorKind(mapStatusToError(401, null))).toBe('unauthenticated');
    expect(authErrorKind(mapStatusToError(403, null))).toBe('denied');
    expect(authErrorKind(mapStatusToError(409, null))).toBeNull();
    expect(authErrorKind(mapStatusToError(500, null))).toBeNull();
    expect(authErrorKind(new Error('普通错误'))).toBeNull();
  });
});
