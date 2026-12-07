import { describe, expect, it } from 'vitest';
import { buildDeptTree } from './deptTree';

const departments = [
  { id: 1, name: '院本部', parentId: null },
  { id: 2, name: '路线一所', parentId: 1 },
  { id: 3, name: '桥隧所', parentId: 1 },
  { id: 4, name: '岩土所', parentId: null },
];

describe('buildDeptTree', () => {
  it('按父节点组装层级', () => {
    const tree = buildDeptTree(departments);
    expect(tree).toHaveLength(2);
    expect(tree[0]?.node.name).toBe('院本部');
    expect(tree[0]?.children.map((branch) => branch.node.name)).toEqual(['路线一所', '桥隧所']);
    expect(tree[1]?.children).toHaveLength(0);
  });

  it('空部门返回空树', () => {
    expect(buildDeptTree([])).toEqual([]);
  });

  it('父节点缺失的节点不渲染（不悬挂）', () => {
    const tree = buildDeptTree([{ id: 9, name: '孤立部门', parentId: 999 }]);
    expect(tree).toEqual([]);
  });
});
