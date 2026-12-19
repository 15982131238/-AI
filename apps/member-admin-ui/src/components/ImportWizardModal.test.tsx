/*
 * ImportWizardModal 组件静态渲染测试（react-dom/server 的 renderToStaticMarkup，
 * 与 ops-dashboard-ui 同形态，node 环境无 DOM 依赖，数据 100% 脱敏合成）。
 * 证明导入预检表格角色列只渲染中文角色名：映射缺失一律兜底「未知角色」，
 * 任何用户可见形态不出现原始角色键（ui-spec §6-8 零技术术语 / §6-10）。
 */
import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import type { ImportPreviewResult, RoleOption } from '../lib/api';
import { previewImport } from '../lib/api';
import ImportWizardModal, {
  ImportPreviewTable,
  UNKNOWN_ROLE_LABEL,
  roleLabelOf,
} from './ImportWizardModal';

// 隔离请求出入口层：静态渲染不触发预检请求，mock 仅提供合成预检行数据源。
vi.mock('../lib/api', async () => {
  const actual = await vi.importActual<typeof import('../lib/api')>('../lib/api');
  const syntheticPreview: ImportPreviewResult = {
    total: 3,
    passed: 2,
    failed: 1,
    confirmToken: 'synthetic-confirm-token-0001',
    rows: [
      {
        line: 1,
        username: 'zhangsan01',
        displayName: '张三',
        deptName: '路线一所',
        role: 'admin',
        verdict: 'passed',
        reason: null,
      },
      {
        line: 2,
        username: 'lisi02',
        displayName: '李四',
        deptName: '桥隧所',
        role: 'readonly',
        verdict: 'passed',
        reason: null,
      },
      {
        line: 3,
        username: 'wangwu03',
        displayName: '王五',
        deptName: '院本部',
        role: 'mystery',
        verdict: 'failed',
        reason: '第 3 行：部门不存在',
      },
    ],
  };
  return { ...actual, previewImport: vi.fn(() => syntheticPreview) };
});

const ROLES: RoleOption[] = [
  { key: 'admin', label: '管理员' },
  { key: 'member', label: '普通成员' },
  { key: 'readonly', label: '只读成员' },
];

async function syntheticPreviewFromMock(): Promise<ImportPreviewResult> {
  // mock 的预检函数不消费文件内容，直接取其返回的合成预检行
  return previewImport({} as File);
}

describe('导入预检表格角色列', () => {
  it('已知角色键渲染中文名，原始角色键不出现在任何用户可见形态', async () => {
    const preview = await syntheticPreviewFromMock();
    const html = renderToStaticMarkup(<ImportPreviewTable preview={preview} roles={ROLES} />);
    expect(html).toContain('管理员');
    expect(html).toContain('只读成员');
    expect(html).toContain('预检结论');
    expect(html).toContain('第 3 行：部门不存在');
    for (const rawKey of ['admin', 'readonly', 'mystery']) {
      expect(html, `可见面不得出现原始角色键「${rawKey}」`).not.toContain(rawKey);
    }
  });

  it('映射缺失的行兜底显示「未知角色」，不透出原始键', async () => {
    const preview = await syntheticPreviewFromMock();
    const html = renderToStaticMarkup(<ImportPreviewTable preview={preview} roles={ROLES} />);
    expect(html).toContain(UNKNOWN_ROLE_LABEL);
    expect(html).not.toContain('mystery');
  });
});

describe('角色键到中文名映射（纯函数）', () => {
  it('已知键返回映射 label，缺失键与空映射一律兜底「未知角色」', () => {
    expect(roleLabelOf('admin', ROLES)).toBe('管理员');
    expect(roleLabelOf('member', ROLES)).toBe('普通成员');
    expect(roleLabelOf('readonly', ROLES)).toBe('只读成员');
    expect(roleLabelOf('mystery', ROLES)).toBe(UNKNOWN_ROLE_LABEL);
    expect(roleLabelOf('admin', [])).toBe(UNKNOWN_ROLE_LABEL);
    expect(UNKNOWN_ROLE_LABEL).toBe('未知角色');
  });
});

describe('导入向导整体（mock 请求层后的静态渲染）', () => {
  it('初始步为中文向导界面，不出现原始角色键', () => {
    const html = renderToStaticMarkup(
      <ImportWizardModal roles={ROLES} onClose={() => {}} onAuthFailure={() => {}} onFinished={() => {}} />,
    );
    expect(html).toContain('批量导入成员');
    expect(html).toContain('第 1 步 下载模板');
    expect(html).not.toContain('admin');
    expect(html).not.toContain('readonly');
  });
});
