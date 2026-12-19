/*
 * src/components/__tests__/MemberTable.test.tsx —— 成员表格静态渲染测试
 *
 * 复现 F1 缺陷：后端契约 MemberRecord.email 可为空（MemberRecord.email: str | None），
 * 线格式原样输出 null；若映射层原样透传，MemberTable 的邮箱列取 .length 即抛错，
 * 整页白屏。本测试经**真实的** mapMemberItem 处理含 email: null 的线格式对象，
 * 断言表格渲染出该行、邮箱列显示「—」、且渲染过程不抛错。
 *
 * 组件静态渲染（react-dom/server 的 renderToStaticMarkup，node 环境无 DOM 依赖）。
 */
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it } from 'vitest';
import { mapMemberItem } from '../../lib/api';
import MemberTable from '../MemberTable';

const noop = (): void => {};

/** 含 email: null 的后端线格式成员记录（合成数据，邮箱留空是合法业务形态）。 */
const WIRE_ROW = {
  id: 31,
  username: 'synthetic_nouser',
  display_name: '合成成员',
  dept_id: 7,
  dept_name: '路线一所',
  role: 'member',
  role_label: '普通成员',
  email: null,
  phone_masked: '138****0000',
  status: 'active',
  status_label: '启用',
  is_system_admin: false,
  last_login_at: null,
  created_at: '2026-01-05T10:00:00',
};

describe('成员表格：邮箱为空的成员行', () => {
  it('经真实映射处理 email 为空的线格式后渲染出该行，邮箱列显示「—」，渲染不抛错', () => {
    const item = mapMemberItem(WIRE_ROW);
    const html = renderToStaticMarkup(
      <MemberTable
        items={[item]}
        loading={false}
        onEdit={noop}
        onResetPassword={noop}
        onToggleStatus={noop}
      />,
    );
    expect(html).toContain('合成成员');
    expect(html).toContain('—');
    expect(html).not.toContain('undefined');
    expect(html).not.toContain('null');
  });
});
