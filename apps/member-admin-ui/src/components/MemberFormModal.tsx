/*
 * 新建 / 编辑成员对话框。编辑态用户名只读（后端契约：不可改用户名）；
 * 系统超级管理员的角色选择禁用并给出中文说明（保护规则）。
 */
import { useState } from 'react';
import type { ReactNode } from 'react';
import {
  ApiError,
  authErrorKind,
  createMember,
  updateMember,
  type AuthFailureKind,
  type CreatedMember,
  type DeptNode,
  type MemberItem,
  type RoleOption,
} from '../lib/api';
import BaseModal from './BaseModal';

interface MemberFormModalProps {
  mode: 'create' | 'edit';
  member: MemberItem | null;
  roles: RoleOption[];
  departments: DeptNode[];
  onClose: () => void;
  onAuthFailure: (kind: AuthFailureKind) => void;
  onCreated: (created: CreatedMember) => void;
  onSaved: () => void;
}

const CONTROL_CLASS =
  'rounded-card border border-border bg-bg-canvas px-3 py-2 text-sm text-text-main focus:outline-none focus:ring-2 focus:ring-primary disabled:bg-bg-subtle disabled:text-text-muted';

export default function MemberFormModal({
  mode,
  member,
  roles,
  departments,
  onClose,
  onAuthFailure,
  onCreated,
  onSaved,
}: MemberFormModalProps) {
  const isCreate = mode === 'create';
  const [username, setUsername] = useState(member?.username ?? '');
  const [displayName, setDisplayName] = useState(member?.displayName ?? '');
  const [deptValue, setDeptValue] = useState(member?.deptId === null || member?.deptId === undefined ? '' : String(member.deptId));
  const [roleValue, setRoleValue] = useState(member?.role ?? '');
  const [email, setEmail] = useState(member?.email ?? '');
  const [phone, setPhone] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorText, setErrorText] = useState('');

  const systemAdmin = member?.isSystemAdmin === true;

  function describeError(error: unknown): void {
    const kind = authErrorKind(error);
    if (kind !== null) {
      onAuthFailure(kind);
      return;
    }
    setErrorText(error instanceof ApiError ? error.message : '操作失败，请稍后重试');
  }

  async function handleSubmit(): Promise<void> {
    setErrorText('');
    if (isCreate) {
      if (username.trim().length === 0 || displayName.trim().length === 0) {
        setErrorText('请填写用户名与姓名');
        return;
      }
      if (deptValue.length === 0 || roleValue.length === 0) {
        setErrorText('请选择部门与角色');
        return;
      }
    }
    setSubmitting(true);
    try {
      if (isCreate) {
        const created = await createMember({
          username: username.trim(),
          displayName: displayName.trim(),
          deptId: Number(deptValue),
          role: roleValue,
          email: email.trim(),
          phone: phone.trim(),
        });
        onCreated(created);
      } else if (member !== null) {
        // 编辑态不提交手机号（列表只见脱敏值，留空提交会误清原号码）
        await updateMember(member.id, {
          displayName: displayName.trim(),
          deptId: deptValue.length > 0 ? Number(deptValue) : null,
          ...(systemAdmin ? {} : { role: roleValue }),
          email: email.trim(),
        });
        onSaved();
      }
    } catch (error) {
      describeError(error);
    } finally {
      setSubmitting(false);
    }
  }

  const footer: ReactNode = (
    <>
      <button
        type="button"
        onClick={onClose}
        className="rounded-card border border-border px-4 py-2 text-sm text-text-main hover:bg-bg-subtle"
      >
        取消
      </button>
      <button
        type="button"
        disabled={submitting}
        onClick={() => {
          void handleSubmit();
        }}
        className="rounded-card bg-primary px-4 py-2 text-sm text-bg-canvas hover:bg-primary-hover disabled:cursor-not-allowed disabled:text-bg-canvas disabled:opacity-60"
      >
        {submitting ? '正在保存…' : isCreate ? '创建成员' : '保存修改'}
      </button>
    </>
  );

  return (
    <BaseModal title={isCreate ? '新建成员' : '编辑成员'} onClose={onClose} footer={footer}>
      <div className="grid gap-3">
        <label className="grid gap-1 text-sm text-text-main">
          用户名
          <input
            type="text"
            value={username}
            disabled={!isCreate}
            onChange={(event) => setUsername(event.target.value)}
            className={`${CONTROL_CLASS} ${isCreate ? '' : 'cursor-not-allowed'}`}
          />
        </label>
        {isCreate ? null : <p className="text-sm text-text-muted">用户名创建后不可修改</p>}
        <label className="grid gap-1 text-sm text-text-main">
          姓名
          <input
            type="text"
            value={displayName}
            onChange={(event) => setDisplayName(event.target.value)}
            className={CONTROL_CLASS}
          />
        </label>
        <label className="grid gap-1 text-sm text-text-main">
          部门
          <select
            value={deptValue}
            onChange={(event) => setDeptValue(event.target.value)}
            className={CONTROL_CLASS}
          >
            <option value="">请选择部门</option>
            {departments.map((dept) => (
              <option key={dept.id} value={String(dept.id)}>
                {dept.name}
              </option>
            ))}
          </select>
        </label>
        <label className="grid gap-1 text-sm text-text-main">
          角色
          <select
            value={roleValue}
            disabled={systemAdmin}
            onChange={(event) => setRoleValue(event.target.value)}
            className={CONTROL_CLASS}
          >
            <option value="">请选择角色</option>
            {roles.map((role) => (
              <option key={role.key} value={role.key}>
                {role.label}
              </option>
            ))}
          </select>
        </label>
        {systemAdmin ? (
          <p className="text-sm text-text-muted">系统超级管理员的角色不可在此修改</p>
        ) : null}
        <label className="grid gap-1 text-sm text-text-main">
          邮箱
          <input
            type="text"
            value={email}
            onChange={(event) => setEmail(event.target.value)}
            className={CONTROL_CLASS}
          />
        </label>
        {isCreate ? (
          <label className="grid gap-1 text-sm text-text-main">
            手机号
            <input
              type="text"
              value={phone}
              onChange={(event) => setPhone(event.target.value)}
              className={CONTROL_CLASS}
            />
          </label>
        ) : null}
        {errorText.length > 0 ? (
          <div className="rounded-card border border-danger px-3 py-2 text-sm text-danger">{errorText}</div>
        ) : null}
      </div>
    </BaseModal>
  );
}
