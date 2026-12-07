/*
 * 左侧部门树（ui-spec §4-C：220px 冰蓝底），点击筛选成员列表。
 */
import { useMemo, useState } from 'react';
import type { DeptNode } from '../lib/api';
import { buildDeptTree, type DeptBranch } from '../lib/deptTree';

interface DeptTreeProps {
  departments: DeptNode[];
  selectedId: number | null;
  onSelect: (id: number | null) => void;
}

const DEPTH_PADDING = ['pl-2', 'pl-5', 'pl-8', 'pl-11'];

export default function DeptTree({ departments, selectedId, onSelect }: DeptTreeProps) {
  const tree = useMemo(() => buildDeptTree(departments), [departments]);
  const [collapsedIds, setCollapsedIds] = useState<number[]>([]);

  function toggleCollapsed(id: number): void {
    setCollapsedIds((current) =>
      current.includes(id) ? current.filter((item) => item !== id) : [...current, id],
    );
  }

  const allButtonClass =
    selectedId === null
      ? 'bg-primary-soft text-primary font-medium'
      : 'text-text-main hover:bg-bg-canvas';

  return (
    <nav className="py-2 text-sm" aria-label="按部门筛选">
      <button
        type="button"
        onClick={() => onSelect(null)}
        className={`flex w-full items-center rounded-card py-1.5 pl-2 pr-3 text-left ${allButtonClass}`}
      >
        全部部门
      </button>
      {tree.map((branch) => (
        <BranchRow
          key={branch.node.id}
          branch={branch}
          depth={0}
          selectedId={selectedId}
          collapsedIds={collapsedIds}
          onSelect={onSelect}
          onToggle={toggleCollapsed}
        />
      ))}
    </nav>
  );
}

interface BranchRowProps {
  branch: DeptBranch;
  depth: number;
  selectedId: number | null;
  collapsedIds: number[];
  onSelect: (id: number | null) => void;
  onToggle: (id: number) => void;
}

function BranchRow({
  branch,
  depth,
  selectedId,
  collapsedIds,
  onSelect,
  onToggle,
}: BranchRowProps) {
  const hasChildren = branch.children.length > 0;
  const collapsed = collapsedIds.includes(branch.node.id);
  const padding = DEPTH_PADDING[Math.min(depth, DEPTH_PADDING.length - 1)];
  const buttonClass =
    selectedId === branch.node.id
      ? 'bg-primary-soft text-primary font-medium'
      : 'text-text-main hover:bg-bg-canvas';
  return (
    <div>
      <div className={`flex items-center py-1.5 pr-3 ${padding}`}>
        {hasChildren ? (
          <button
            type="button"
            onClick={() => onToggle(branch.node.id)}
            className="mr-1 w-5 text-text-muted hover:text-primary"
            aria-label={collapsed ? '展开' : '收起'}
          >
            {collapsed ? '▸' : '▾'}
          </button>
        ) : (
          <span className="mr-1 w-5 text-center text-text-muted">·</span>
        )}
        <button
          type="button"
          onClick={() => onSelect(branch.node.id)}
          className={`flex-1 rounded-card px-2 py-1 text-left ${buttonClass}`}
        >
          {branch.node.name}
        </button>
      </div>
      {hasChildren && !collapsed
        ? branch.children.map((child) => (
            <BranchRow
              key={child.node.id}
              branch={child}
              depth={depth + 1}
              selectedId={selectedId}
              collapsedIds={collapsedIds}
              onSelect={onSelect}
              onToggle={onToggle}
            />
          ))
        : null}
    </div>
  );
}
