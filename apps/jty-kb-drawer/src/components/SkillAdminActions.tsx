import { tokens } from '../theme/tokens';

/**
 * src/components/SkillAdminActions.tsx
 *
 * 管理员专属维护区（与员工只读视图分离的独立模块）。
 *
 * 关键约束（CLAUDE.md 红线 3 / docs/ui-spec.md 第 6 节第 2 条）：
 *   - 本模块 **不得** 提供任何「执行技能」入口 —— 企业技能仅限二期桌面端本地沙箱执行，
 *     Web 端永不提供执行面（`canRunSkills()` 恒为 false）；
 *   - 本模块只在管理员角色下由 SkillRunPanel 条件渲染，普通员工 DOM 中不存在。
 */

export interface SkillAdminActionsProps {
  /** 管理员可见的维护动作回调（Web 端仅登记/维护，不执行） */
  onRegister?: () => void;
}

export function SkillAdminActions({ onRegister }: SkillAdminActionsProps) {
  return (
    <div
      className="mt-2 rounded border p-2"
      style={{ borderColor: tokens.colors.border, backgroundColor: tokens.colors.bgCanvas }}
      data-testid="skill-admin-actions"
    >
      <p className="text-xs" style={{ color: tokens.colors.textMuted }}>
        管理员可登记/维护企业技能；技能执行仅限桌面端本地沙箱，Web 端不提供执行入口。
      </p>
      <button
        type="button"
        className="mt-2 rounded border px-3 py-1 text-sm font-medium"
        style={{
          color: tokens.colors.bgCanvas,
          backgroundColor: tokens.colors.primary,
          borderColor: tokens.colors.primary,
        }}
        onClick={() => onRegister?.()}
        data-testid="skill-admin-register"
      >
        上传技能包
      </button>
    </div>
  );
}

export default SkillAdminActions;
