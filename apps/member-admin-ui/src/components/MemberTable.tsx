/*
 * 成员列表表格（ui-spec §4-C 九列），手机号仅显示后端脱敏值；
 * 系统超级管理员行的危险操作物理禁用并给出中文说明。
 */
import type { MemberItem } from '../lib/api';
import { formatShortDateTime, statusActionLabel } from '../lib/format';

interface MemberTableProps {
  items: MemberItem[];
  loading: boolean;
  onEdit: (item: MemberItem) => void;
  onResetPassword: (item: MemberItem) => void;
  onToggleStatus: (item: MemberItem) => void;
}

const LINK_CLASS = 'text-primary hover:underline';
const LINK_DISABLED_CLASS = 'cursor-not-allowed text-text-muted';

export default function MemberTable({
  items,
  loading,
  onEdit,
  onResetPassword,
  onToggleStatus,
}: MemberTableProps) {
  if (loading && items.length === 0) {
    return (
      <div className="flex flex-1 items-center justify-center text-sm text-text-muted">正在加载…</div>
    );
  }
  if (items.length === 0) {
    return (
      <div className="flex flex-1 items-center justify-center text-sm text-text-muted">
        未找到符合条件的成员
      </div>
    );
  }
  return (
    <div className="min-h-0 flex-1 overflow-y-auto">
      <table className="w-full min-w-[900px] border-collapse text-sm">
        <thead>
          <tr className="bg-bg-subtle text-left text-text-muted">
            <th className="border-b border-border px-3 py-2 font-medium">用户名</th>
            <th className="border-b border-border px-3 py-2 font-medium">姓名</th>
            <th className="border-b border-border px-3 py-2 font-medium">部门</th>
            <th className="border-b border-border px-3 py-2 font-medium">角色</th>
            <th className="border-b border-border px-3 py-2 font-medium">邮箱</th>
            <th className="border-b border-border px-3 py-2 font-medium">手机号</th>
            <th className="border-b border-border px-3 py-2 font-medium">状态</th>
            <th className="border-b border-border px-3 py-2 font-medium">最近登录</th>
            <th className="border-b border-border px-3 py-2 font-medium">操作</th>
          </tr>
        </thead>
        <tbody>
          {items.map((item) => (
            <tr key={item.id} className="bg-bg-canvas hover:bg-bg-subtle">
              <td className="border-b border-border px-3 py-2 text-text-main">{item.username}</td>
              <td className="border-b border-border px-3 py-2 text-text-main">{item.displayName}</td>
              <td className="border-b border-border px-3 py-2 text-text-main">
                {item.deptName.length > 0 ? item.deptName : '—'}
              </td>
              <td className="border-b border-border px-3 py-2 text-text-main">{item.roleLabel}</td>
              <td className="border-b border-border px-3 py-2 text-text-muted">
                {item.email.length > 0 ? item.email : '—'}
              </td>
              <td className="border-b border-border px-3 py-2 text-text-muted">{item.phoneMasked}</td>
              <td className="border-b border-border px-3 py-2">
                <span className="rounded-card border border-border px-2 py-0.5 text-text-main">
                  {item.statusLabel}
                </span>
              </td>
              <td className="border-b border-border px-3 py-2 text-text-muted">
                {formatShortDateTime(item.lastLoginAt)}
              </td>
              <td className="border-b border-border px-3 py-2">
                <div className="flex gap-3">
                  <button type="button" onClick={() => onEdit(item)} className={LINK_CLASS}>
                    编辑
                  </button>
                  <button type="button" onClick={() => onResetPassword(item)} className={LINK_CLASS}>
                    重置密码
                  </button>
                  <button
                    type="button"
                    disabled={item.isSystemAdmin}
                    title={item.isSystemAdmin ? '系统超级管理员受保护，不可停用' : undefined}
                    onClick={() => onToggleStatus(item)}
                    className={item.isSystemAdmin ? LINK_DISABLED_CLASS : LINK_CLASS}
                  >
                    {statusActionLabel(item.status)}
                  </button>
                </div>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
