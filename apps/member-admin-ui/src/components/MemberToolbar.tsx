/*
 * 成员列表工具栏：关键词搜索、角色与状态筛选、刷新、新建成员、批量导入。
 */
import type { RoleOption, StatusOption } from '../lib/api';

interface MemberToolbarProps {
  keyword: string;
  role: string;
  status: string;
  roles: RoleOption[];
  statuses: StatusOption[];
  onKeywordChange: (value: string) => void;
  onRoleChange: (value: string) => void;
  onStatusChange: (value: string) => void;
  onRefresh: () => void;
  onCreate: () => void;
  onOpenImport: () => void;
}

const CONTROL_CLASS =
  'rounded-card border border-border bg-bg-canvas px-3 py-2 text-sm text-text-main focus:outline-none focus:ring-2 focus:ring-primary';

export default function MemberToolbar({
  keyword,
  role,
  status,
  roles,
  statuses,
  onKeywordChange,
  onRoleChange,
  onStatusChange,
  onRefresh,
  onCreate,
  onOpenImport,
}: MemberToolbarProps) {
  return (
    <div className="flex flex-wrap items-center gap-2 border-b border-border px-4 py-3">
      <input
        type="text"
        value={keyword}
        onChange={(event) => onKeywordChange(event.target.value)}
        placeholder="搜索用户名或姓名"
        aria-label="搜索成员"
        className={`${CONTROL_CLASS} w-56`}
      />
      <select
        value={role}
        onChange={(event) => onRoleChange(event.target.value)}
        aria-label="按角色筛选"
        className={CONTROL_CLASS}
      >
        <option value="">全部角色</option>
        {roles.map((item) => (
          <option key={item.key} value={item.key}>
            {item.label}
          </option>
        ))}
      </select>
      <select
        value={status}
        onChange={(event) => onStatusChange(event.target.value)}
        aria-label="按状态筛选"
        className={CONTROL_CLASS}
      >
        <option value="">全部状态</option>
        {statuses.map((item) => (
          <option key={item.key} value={item.key}>
            {item.label}
          </option>
        ))}
      </select>
      <button
        type="button"
        onClick={onRefresh}
        className="rounded-card border border-border px-3 py-2 text-sm text-text-main hover:bg-bg-subtle"
      >
        刷新
      </button>
      <div className="ml-auto flex gap-2">
        <button
          type="button"
          onClick={onOpenImport}
          className="rounded-card border border-primary px-4 py-2 text-sm text-primary hover:bg-primary-soft"
        >
          批量导入
        </button>
        <button
          type="button"
          onClick={onCreate}
          className="rounded-card bg-primary px-4 py-2 text-sm text-bg-canvas hover:bg-primary-hover"
        >
          新建成员
        </button>
      </div>
    </div>
  );
}
