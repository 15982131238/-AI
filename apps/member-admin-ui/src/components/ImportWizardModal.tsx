/*
 * 批量导入三步向导（ui-spec §4-C）：
 * 第 1 步 下载模板 → 第 2 步 上传预检（逐行显示通过/未通过）→ 第 3 步 确认导入。
 * 预检不写入任何数据；存在未通过行时不允许进入确认导入。
 * 角色列只渲染 meta 下发的中文角色名（键→label 映射），映射缺失一律兜底
 * 「未知角色」，任何情况下不得回显原始角色键（ui-spec §6-8 零技术术语）。
 */
import { useRef, useState } from 'react';
import {
  ApiError,
  authErrorKind,
  confirmImport,
  downloadImportTemplate,
  previewImport,
  type AuthFailureKind,
  type ImportConfirmResult,
  type ImportPreviewResult,
  type RoleOption,
} from '../lib/api';
import { verdictLabel } from '../lib/format';
import BaseModal from './BaseModal';

type WizardStep = 'template' | 'preview' | 'confirm';

interface ImportWizardModalProps {
  /** 角色「键→中文名」映射，来自页面已加载的成员元信息；缺失键兜底「未知角色」。 */
  roles: RoleOption[];
  onClose: () => void;
  onAuthFailure: (kind: AuthFailureKind) => void;
  onFinished: (createdCount: number) => void;
}

/** 映射缺失时的兜底文案（用户可见面禁止出现原始角色键）。 */
export const UNKNOWN_ROLE_LABEL = '未知角色';

/** 角色「键→中文名」映射（纯函数）：找不到映射一律兜底，绝不透出原始键。 */
export function roleLabelOf(roleKey: string, roles: RoleOption[]): string {
  const matched = roles.find((option) => option.key === roleKey);
  return matched !== undefined ? matched.label : UNKNOWN_ROLE_LABEL;
}

interface ImportPreviewTableProps {
  preview: ImportPreviewResult;
  roles: RoleOption[];
}

/** 预检结果表（导出供静态渲染测试）：逐行给出通过/未通过与通俗中文说明。 */
export function ImportPreviewTable({ preview, roles }: ImportPreviewTableProps) {
  return (
    <div className="max-h-72 overflow-y-auto rounded-card border border-border">
      <table className="w-full border-collapse text-sm">
        <thead>
          <tr className="bg-bg-subtle text-left text-text-muted">
            <th className="border-b border-border px-3 py-2 font-medium">行号</th>
            <th className="border-b border-border px-3 py-2 font-medium">用户名</th>
            <th className="border-b border-border px-3 py-2 font-medium">姓名</th>
            <th className="border-b border-border px-3 py-2 font-medium">部门</th>
            <th className="border-b border-border px-3 py-2 font-medium">角色</th>
            <th className="border-b border-border px-3 py-2 font-medium">预检结论</th>
            <th className="border-b border-border px-3 py-2 font-medium">说明</th>
          </tr>
        </thead>
        <tbody>
          {preview.rows.map((row) => (
            <tr key={row.line} className="bg-bg-canvas">
              <td className="border-b border-border px-3 py-2 text-text-main">{row.line}</td>
              <td className="border-b border-border px-3 py-2 text-text-main">{row.username}</td>
              <td className="border-b border-border px-3 py-2 text-text-main">{row.displayName}</td>
              <td className="border-b border-border px-3 py-2 text-text-main">{row.deptName}</td>
              <td className="border-b border-border px-3 py-2 text-text-main">
                {roleLabelOf(row.role, roles)}
              </td>
              <td
                className={`border-b border-border px-3 py-2 ${
                  row.verdict === 'passed' ? 'text-text-main' : 'text-danger'
                }`}
              >
                {verdictLabel(row.verdict)}
              </td>
              <td className="border-b border-border px-3 py-2 text-text-muted">
                {row.reason ?? '—'}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

interface WizardStepMeta {
  key: WizardStep;
  label: string;
}

const STEPS: WizardStepMeta[] = [
  { key: 'template', label: '第 1 步 下载模板' },
  { key: 'preview', label: '第 2 步 上传预检' },
  { key: 'confirm', label: '第 3 步 确认导入' },
];

const CONTROL_CLASS =
  'rounded-card border border-border bg-bg-canvas px-4 py-2 text-sm text-text-main hover:bg-bg-subtle';
const PRIMARY_CLASS =
  'rounded-card bg-primary px-4 py-2 text-sm text-bg-canvas hover:bg-primary-hover disabled:cursor-not-allowed disabled:text-bg-canvas disabled:opacity-60';
const OUTLINE_CLASS =
  'rounded-card border border-primary px-4 py-2 text-sm text-primary hover:bg-primary-soft';

export default function ImportWizardModal({ roles, onClose, onAuthFailure, onFinished }: ImportWizardModalProps) {
  const [step, setStep] = useState<WizardStep>('template');
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<ImportPreviewResult | null>(null);
  const [result, setResult] = useState<ImportConfirmResult | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [errorText, setErrorText] = useState('');
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  function describeError(error: unknown): void {
    const kind = authErrorKind(error);
    if (kind !== null) {
      onAuthFailure(kind);
      return;
    }
    setErrorText(error instanceof ApiError ? error.message : '操作失败，请稍后重试');
  }

  async function handleDownload(): Promise<void> {
    setErrorText('');
    setSubmitting(true);
    try {
      await downloadImportTemplate();
    } catch (error) {
      describeError(error);
    } finally {
      setSubmitting(false);
    }
  }

  async function handlePreview(): Promise<void> {
    if (file === null) {
      setErrorText('请先选择按模板准备好的文件');
      return;
    }
    setErrorText('');
    setSubmitting(true);
    try {
      const next = await previewImport(file);
      setPreview(next);
      setStep('preview');
    } catch (error) {
      describeError(error);
    } finally {
      setSubmitting(false);
    }
  }

  function handleRestart(): void {
    setFile(null);
    setPreview(null);
    setErrorText('');
    if (fileInputRef.current !== null) {
      fileInputRef.current.value = '';
    }
    setStep('template');
  }

  async function handleConfirm(): Promise<void> {
    if (preview === null) {
      return;
    }
    setErrorText('');
    setSubmitting(true);
    try {
      const next = await confirmImport(preview.confirmToken);
      setResult(next);
    } catch (error) {
      describeError(error);
    } finally {
      setSubmitting(false);
    }
  }

  const hasFailedRows = preview !== null && preview.failed > 0;

  return (
    <BaseModal title="批量导入成员" onClose={onClose} wide>
      <div className="grid gap-4">
        <div className="flex items-center gap-2 text-sm">
          {STEPS.map((meta, index) => (
            <span
              key={meta.key}
              className={`rounded-card px-2 py-1 ${
                meta.key === step ? 'bg-primary-soft text-primary font-medium' : 'text-text-muted'
              }`}
            >
              {meta.label}
              {index < STEPS.length - 1 ? <span className="ml-2 text-text-muted">→</span> : null}
            </span>
          ))}
        </div>

        {errorText.length > 0 ? (
          <div className="rounded-card border border-danger px-3 py-2 text-sm text-danger">
            {errorText}
          </div>
        ) : null}

        {step === 'template' ? (
          <div className="grid gap-3">
            <p className="text-sm text-text-main">
              按模板格式准备成员名单，模板第一行为表头：用户名,姓名,部门,角色,邮箱,手机号。
              上传后先做逐行预检，预检不会写入任何数据。
            </p>
            <div className="flex flex-wrap items-center gap-2">
              <button type="button" disabled={submitting} onClick={() => { void handleDownload(); }} className={OUTLINE_CLASS}>
                下载模板
              </button>
              <label className={OUTLINE_CLASS}>
                选择文件
                <input
                  ref={fileInputRef}
                  type="file"
                  accept=".csv"
                  className="hidden"
                  onChange={(event) => setFile(event.target.files !== null ? event.target.files[0] : null)}
                />
              </label>
              <span className="text-sm text-text-muted">{file === null ? '未选择文件' : file.name}</span>
              <button type="button" disabled={file === null || submitting} onClick={() => { void handlePreview(); }} className={`${PRIMARY_CLASS} ml-auto`}>
                {submitting ? '正在预检…' : '开始预检'}
              </button>
            </div>
          </div>
        ) : null}

        {step === 'preview' && preview !== null ? (
          <div className="grid gap-3">
            <p className="text-sm text-text-main">
              共 {preview.total} 行：通过 {preview.passed} 行，未通过 {preview.failed} 行。
              {hasFailedRows ? '存在未通过的行，请修正后重新上传，全部通过后才能确认导入。' : ''}
            </p>
            <ImportPreviewTable preview={preview} roles={roles} />
            <div className="flex items-center justify-between">
              <button type="button" onClick={handleRestart} className={CONTROL_CLASS}>
                重新上传
              </button>
              <button
                type="button"
                disabled={hasFailedRows}
                title={hasFailedRows ? '存在未通过的行，不能确认导入' : undefined}
                onClick={() => setStep('confirm')}
                className={PRIMARY_CLASS}
              >
                下一步：确认导入
              </button>
            </div>
          </div>
        ) : null}

        {step === 'confirm' && preview !== null ? (
          result === null ? (
            <div className="grid gap-3">
              <p className="text-sm text-text-main">
                全部 {preview.total} 行均通过预检。确认导入将一次性完成，任一行失败整批都不会写入；
                导入过程中请不要关闭本页。
              </p>
              <div className="flex items-center justify-between">
                <button type="button" onClick={() => setStep('preview')} className={CONTROL_CLASS}>
                  返回上一步
                </button>
                <button
                  type="button"
                  disabled={submitting}
                  onClick={() => {
                    void handleConfirm();
                  }}
                  className={PRIMARY_CLASS}
                >
                  {submitting ? '正在导入…' : `确认导入 ${preview.total} 行`}
                </button>
              </div>
            </div>
          ) : (
            <div className="grid gap-3">
              <p className="text-sm text-text-main">
                成功导入 {result.created} 名成员（共 {result.total} 行）。
              </p>
              <div className="flex justify-end">
                <button type="button" onClick={() => onFinished(result.created)} className={PRIMARY_CLASS}>
                  完成
                </button>
              </div>
            </div>
          )
        ) : null}
      </div>
    </BaseModal>
  );
}
