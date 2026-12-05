/*
 * src/lib/deptTree.ts —— 部门扁平数组 → 树结构的纯函数。
 */
import type { DeptNode } from './api';

export interface DeptBranch {
  node: DeptNode;
  children: DeptBranch[];
}

/** 组装部门树；父节点缺失的节点不渲染（不悬挂）。 */
export function buildDeptTree(departments: DeptNode[]): DeptBranch[] {
  const childrenByParent = new Map<number, DeptNode[]>();
  const roots: DeptNode[] = [];
  for (const dept of departments) {
    if (dept.parentId === null) {
      roots.push(dept);
      continue;
    }
    const bucket = childrenByParent.get(dept.parentId);
    if (bucket === undefined) {
      childrenByParent.set(dept.parentId, [dept]);
    } else {
      bucket.push(dept);
    }
  }
  const attach = (nodes: DeptNode[]): DeptBranch[] =>
    nodes.map((node) => ({ node, children: attach(childrenByParent.get(node.id) ?? []) }));
  return attach(roots);
}
