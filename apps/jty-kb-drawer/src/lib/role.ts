/**
 * src/lib/role.ts —— 角色判定纯函数（红线 3 / ui-spec 硬验收第 2 条的判定基础）
 *
 * 普通员工视野下，企业技能的「执行面」控件必须 **物理不存在**（DOM 不存在，非 CSS 隐藏）。
 * 本模块把"谁能做什么"收敛成纯函数，便于单测与静态断言复用。
 */

export type UserRole = 'employee' | 'leader' | 'admin';

/** 管理员：可维护（上传/登记）企业技能 */
export function canMaintainSkills(role: UserRole): boolean {
  return role === 'admin';
}

/**
 * 能否在 Web 端执行企业技能。
 * 一律 false —— 企业技能仅限二期桌面端本地沙箱执行，Web 端永不提供执行入口。
 */
export function canRunSkills(_role: UserRole): boolean {
  return false;
}

/** 能否浏览/下载企业技能（全员可） */
export function canBrowseSkills(_role: UserRole): boolean {
  return true;
}

/** 领导专属安全问数入口可见性（仅院领导/分管领导） */
export function canSeeLeaderQuery(role: UserRole): boolean {
  return role === 'leader' || role === 'admin';
}

/** 运营审计看板入口可见性（仅管理员） */
export function canSeeOpsDashboard(role: UserRole): boolean {
  return role === 'admin';
}
