import { canBrowseSkills, canMaintainSkills, canRunSkills, type UserRole } from '../lib/role';
import type { SkillSummary } from '../lib/types';
import { tokens } from '../theme/tokens';
import SkillAdminActions from './SkillAdminActions';

/**
 * src/components/SkillRunPanel.tsx
 *
 * 企业技能页签（Web 端）。
 *
 * 红线 3 / ui-spec 硬验收第 2 条：**普通员工视野下技能执行面控件必须物理不存在**
 * （DOM 不存在，非 CSS 隐藏）。本组件落实方式：
 *   1. 角色判定走纯函数（src/lib/role.ts），不散落 if/else；
 *   2. 执行类能力 `canRunSkills()` 恒为 false —— Web 端永不渲染执行入口；
 *   3. 管理员维护区由 `canMaintainSkills(role)` 条件渲染，普通员工 DOM 中不存在；
 *   4. 员工视图文件本身不含任何执行面词汇（静态可核验）。
 */

export interface SkillRunPanelProps {
  role: UserRole;
  skills: SkillSummary[];
}

export function SkillRunPanel({ role, skills }: SkillRunPanelProps) {
  if (!canBrowseSkills(role)) {
    return null;
  }

  const empty = !skills || skills.length === 0;
  // Web 端技能执行面恒为关闭（canRunSkills 恒 false）；此标记供 DOM 级断言/样式兜底读取。
  const webSkillExecEnabled = canRunSkills(role);

  return (
    <section
      className="flex flex-col gap-2"
      data-testid="skill-panel"
      data-web-skill-exec-enabled={webSkillExecEnabled ? 'true' : 'false'}
    >
      {empty ? (
        <p className="text-sm" style={{ color: tokens.colors.textMuted }} data-testid="skill-empty">
          企业技能库暂无内容。
        </p>
      ) : (
        <ul className="flex flex-col gap-2" data-testid="skill-list">
          {skills.map((skill) => (
            <li
              key={skill.skill_id}
              className="rounded border p-2"
              style={{ borderColor: tokens.colors.border, backgroundColor: tokens.colors.bgCanvas }}
            >
              <div className="flex items-center justify-between gap-2">
                <span className="text-sm font-medium" style={{ color: tokens.colors.textMain }}>
                  {skill.name}
                </span>
                <span className="text-xs" style={{ color: tokens.colors.textMuted }}>
                  {skill.version}
                </span>
              </div>
              <p className="mt-1 text-xs" style={{ color: tokens.colors.textMuted }}>
                {skill.description}
              </p>
              <div className="mt-2 flex items-center gap-2">
                <button
                  type="button"
                  className="rounded border px-2 py-0.5 text-xs"
                  style={{
                    color: tokens.colors.primary,
                    borderColor: tokens.colors.primary,
                    backgroundColor: tokens.colors.bgCanvas,
                  }}
                  data-testid={`skill-browse-${skill.skill_id}`}
                >
                  查看
                </button>
                <button
                  type="button"
                  className="rounded border px-2 py-0.5 text-xs"
                  style={{
                    color: tokens.colors.textMuted,
                    borderColor: tokens.colors.border,
                    backgroundColor: tokens.colors.bgCanvas,
                  }}
                  data-testid={`skill-download-${skill.skill_id}`}
                >
                  下载
                </button>
                <span className="text-xs" style={{ color: tokens.colors.textMuted }}>
                  技能执行仅限桌面端本地沙箱
                </span>
              </div>
            </li>
          ))}
        </ul>
      )}

      {canMaintainSkills(role) ? <SkillAdminActions /> : null}
    </section>
  );
}

export default SkillRunPanel;
