/*
 * 成员管理独立页面（ui-spec §4-C）：
 * 顶栏 + 左侧部门树（220px 冰蓝底）+ 右侧筛选工具栏 / 成员表格 / 分页条，
 * 叠加新建/编辑、初始密码、确认操作、批量导入三步向导四类对话框。
 * 401/403 统一转无权访问页；业务错误以统一中文提示条呈现。
 */
import { useCallback, useEffect, useRef, useState } from 'react';
import TopBar from './components/TopBar';
import DeptTree from './components/DeptTree';
import MemberToolbar from './components/MemberToolbar';
import MemberTable from './components/MemberTable';
import PaginationBar from './components/PaginationBar';
import MemberFormModal from './components/MemberFormModal';
import PasswordModal from './components/PasswordModal';
import ConfirmDialog from './components/ConfirmDialog';
import ImportWizardModal from './components/ImportWizardModal';
import NoticeBanner, { type NoticeKind } from './components/NoticeBanner';
import {
  ApiError,
  fetchMeta,
  listMembers,
  resetMemberPassword,
  setMemberStatus,
  type CreatedMember,
  type MemberItem,
  type MemberMeta,
} from './lib/api';

const PAGE_SIZE = 20;

interface BannerState {
  kind: NoticeKind;
  text: string;
}

type FormState = { mode: 'create' } | { mode: 'edit'; member: MemberItem } | null;

interface PasswordViewState {
  username: string;
  password: string;
}

interface ConfirmState {
  title: string;
  description: string;
  confirmLabel: string;
  busyLabel: string;
  run: () => Promise<void>;
}

export default function App() {
  const [denied, setDenied] = useState(false);
  const [meta, setMeta] = useState<MemberMeta | null>(null);
  const [items, setItems] = useState<MemberItem[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [deptId, setDeptId] = useState<number | null>(null);
  const [role, setRole] = useState('');
  const [status, setStatus] = useState('');
  const [keywordInput, setKeywordInput] = useState('');
  const [keyword, setKeyword] = useState('');
  const [loading, setLoading] = useState(false);
  const [banner, setBanner] = useState<BannerState | null>(null);
  const [formState, setFormState] = useState<FormState>(null);
  const [passwordView, setPasswordView] = useState<PasswordViewState | null>(null);
  const [confirmState, setConfirmState] = useState<ConfirmState | null>(null);
  const [importOpen, setImportOpen] = useState(false);
  const loadSequence = useRef(0);

  const applyError = useCallback((error: unknown): void => {
    if (error instanceof ApiError && error.kind === 'denied') {
      setDenied(true);
      return;
    }
    const text = error instanceof ApiError ? error.message : '操作失败，请稍后重试';
    setBanner({ kind: 'error', text });
  }, []);

  const load = useCallback(async (): Promise<void> => {
    if (meta === null) {
      return;
    }
    const sequence = loadSequence.current + 1;
    loadSequence.current = sequence;
    setLoading(true);
    try {
      const result = await listMembers({ keyword, role, status, deptId, page, pageSize: PAGE_SIZE });
      if (loadSequence.current === sequence) {
        setItems(result.items);
        setTotal(result.total);
      }
    } catch (error) {
      if (loadSequence.current === sequence) {
        applyError(error);
      }
    } finally {
      if (loadSequence.current === sequence) {
        setLoading(false);
      }
    }
  }, [applyError, deptId, keyword, meta, page, role, status]);

  useEffect(() => {
    let cancelled = false;
    void (async () => {
      try {
        const next = await fetchMeta();
        if (!cancelled) {
          setMeta(next);
        }
      } catch (error) {
        if (!cancelled) {
          applyError(error);
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [applyError]);

  // 关键词输入防抖后进入实际筛选
  useEffect(() => {
    const timer = window.setTimeout(() => {
      setKeyword(keywordInput.trim());
      setPage(1);
    }, 400);
    return () => {
      window.clearTimeout(timer);
    };
  }, [keywordInput]);

  useEffect(() => {
    void load();
  }, [load]);

  function handleDeptSelect(next: number | null): void {
    setDeptId(next);
    setPage(1);
  }

  function handleCreated(created: CreatedMember): void {
    setFormState(null);
    setPasswordView({ username: created.username, password: created.initialPassword });
    setBanner({ kind: 'info', text: '成员创建成功，初始密码仅展示一次' });
    void load();
  }

  function handleSaved(): void {
    setFormState(null);
    setBanner({ kind: 'info', text: '修改已保存' });
    void load();
  }

  function handleEdit(item: MemberItem): void {
    setFormState({ mode: 'edit', member: item });
  }

  function handleToggleStatus(item: MemberItem): void {
    const disabling = item.status === 'active';
    setConfirmState({
      title: disabling ? '停用成员' : '启用成员',
      description: disabling
        ? `停用后「${item.displayName}」将无法登录平台，确定继续吗？`
        : `启用后「${item.displayName}」可重新登录平台，确定继续吗？`,
      confirmLabel: disabling ? '确定停用' : '确定启用',
      busyLabel: '正在处理…',
      run: async () => {
        await setMemberStatus(item.id, disabling ? 'disabled' : 'active');
        setConfirmState(null);
        setBanner({ kind: 'info', text: disabling ? '已停用该成员' : '已启用该成员' });
        await load();
      },
    });
  }

  function handleResetPassword(item: MemberItem): void {
    setConfirmState({
      title: '重置密码',
      description: `重置后「${item.displayName}」的现有密码将立即失效，并生成仅显示一次的初始密码。确定继续吗？`,
      confirmLabel: '确定重置',
      busyLabel: '正在重置…',
      run: async () => {
        const created = await resetMemberPassword(item.id);
        setConfirmState(null);
        setPasswordView({ username: created.username, password: created.initialPassword });
      },
    });
  }

  function handleImportFinished(createdCount: number): void {
    setImportOpen(false);
    setBanner({ kind: 'info', text: `成功导入 ${createdCount} 名成员` });
    void load();
  }

  if (denied) {
    return (
      <div className="flex h-full flex-col">
        <TopBar />
        <main className="flex flex-1 items-center justify-center bg-bg-canvas">
          <div className="text-center">
            <p className="text-lg text-text-main">无权访问</p>
            <p className="mt-2 text-sm text-text-muted">您没有权限查看此页面，请联系管理员开通</p>
            <a href="/" className="mt-4 inline-block text-sm text-primary hover:underline">
              返回工作台
            </a>
          </div>
        </main>
      </div>
    );
  }

  return (
    <div className="flex h-full flex-col bg-bg-canvas">
      <TopBar />
      {banner !== null ? (
        <div className="px-5 pt-3">
          <NoticeBanner kind={banner.kind} text={banner.text} onClose={() => setBanner(null)} />
        </div>
      ) : null}
      <div className="flex min-h-0 flex-1">
        <aside className="w-[220px] shrink-0 overflow-y-auto border-r border-border bg-bg-subtle">
          <DeptTree
            departments={meta?.departments ?? []}
            selectedId={deptId}
            onSelect={handleDeptSelect}
          />
        </aside>
        <main className="flex min-w-0 flex-1 flex-col">
          <MemberToolbar
            keyword={keywordInput}
            role={role}
            status={status}
            roles={meta?.roles ?? []}
            statuses={meta?.statuses ?? []}
            onKeywordChange={setKeywordInput}
            onRoleChange={(value) => {
              setRole(value);
              setPage(1);
            }}
            onStatusChange={(value) => {
              setStatus(value);
              setPage(1);
            }}
            onRefresh={() => {
              void load();
            }}
            onCreate={() => setFormState({ mode: 'create' })}
            onOpenImport={() => {
              // 角色中文名依赖成员元信息：尚未加载完成（含加载失败）时不打开导入向导，
              // 按统一中文提示条告知，避免预检表格拿不到角色映射。
              if (meta === null) {
                setBanner({ kind: 'error', text: '成员信息尚未加载完成，请稍后重试' });
                return;
              }
              setImportOpen(true);
            }}
          />
          {meta === null ? (
            <div className="flex flex-1 items-center justify-center text-sm text-text-muted">
              正在加载…
            </div>
          ) : (
            <MemberTable
              items={items}
              loading={loading}
              onEdit={handleEdit}
              onResetPassword={handleResetPassword}
              onToggleStatus={handleToggleStatus}
            />
          )}
          <PaginationBar total={total} page={page} pageSize={PAGE_SIZE} onPageChange={setPage} />
        </main>
      </div>

      {formState !== null ? (
        <MemberFormModal
          mode={formState.mode}
          member={formState.mode === 'edit' ? formState.member : null}
          roles={meta?.roles ?? []}
          departments={meta?.departments ?? []}
          onClose={() => setFormState(null)}
          onDenied={() => setDenied(true)}
          onCreated={handleCreated}
          onSaved={handleSaved}
        />
      ) : null}

      {passwordView !== null ? (
        <PasswordModal
          username={passwordView.username}
          password={passwordView.password}
          onClose={() => setPasswordView(null)}
        />
      ) : null}

      {confirmState !== null ? (
        <ConfirmDialog
          title={confirmState.title}
          description={confirmState.description}
          confirmLabel={confirmState.confirmLabel}
          busyLabel={confirmState.busyLabel}
          onConfirm={confirmState.run}
          onClose={() => setConfirmState(null)}
          onDenied={() => setDenied(true)}
        />
      ) : null}

      {importOpen && meta !== null ? (
        <ImportWizardModal
          roles={meta.roles}
          onClose={() => setImportOpen(false)}
          onDenied={() => setDenied(true)}
          onFinished={handleImportFinished}
        />
      ) : null}
    </div>
  );
}
