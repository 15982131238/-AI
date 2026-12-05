import { describe, expect, it } from 'vitest';
import { buildListQuery, mapMemberItem, mapPreviewRow, mapStatusToError } from './api';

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

  it('401 与 403 统一为无权访问', () => {
    expect(mapStatusToError(401, null).kind).toBe('denied');
    expect(mapStatusToError(403, null).kind).toBe('denied');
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
