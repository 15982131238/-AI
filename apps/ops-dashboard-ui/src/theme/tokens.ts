/**
 * src/theme/tokens.ts —— 蓝白色板 TS 侧常量（对齐副本）
 *
 * 单一真源 = apps/jty-tokens.css（M-7 共享令牌，K7 契约逐字锁定）。
 * 本文件为 TS/内联样式使用的对齐副本：键名与取值必须与共享令牌逐字一致，
 * CSS 变量名统一引用 K7 契约名（cssVarMap），严禁在此之外的文件散落硬编码色值。
 *
 * 红框/报错色 danger 与同步绿点 syncGreen 仅克制使用（错误提示 / 数据正常加载状态点）。
 */

export const tokens = {
  colors: {
    /** 主色：主按钮、链接、图表主序列 */
    primary: '#155EEF',
    /** 主色悬停 */
    primaryHover: '#0E49C6',
    /** 深海蓝：顶栏（K7 契约变量名 --jty-topbar） */
    navDeep: '#0D3B8E',
    /** 纯白画布（K7 契约变量名 --jty-canvas） */
    bgCanvas: '#FFFFFF',
    /** 冰浅蓝辅助底（K7 契约变量名 --jty-bg-ice） */
    bgSubtle: '#F4F7FC',
    /** 边框灰 */
    border: '#E2E8F0',
    /** 主文字 */
    textMain: '#0F172A',
    /** 次文字（K7 契约变量名 --jty-text-sub） */
    textMuted: '#475569',
    /** 仅限报错态，克制使用 */
    danger: '#D93025',
    /** 仅限数据加载正常状态点，克制使用（K7 契约变量名 --jty-sync-green） */
    success: '#1E8E3E',
  },
  /** 顶栏高度（ui-spec：56px） */
  headerHeight: 56,
} as const;

export type JtyColors = typeof tokens.colors;

/** 供内联样式复用的 CSS 变量映射（值 = K7 契约变量名，真源 apps/jty-tokens.css） */
export const cssVarMap: Record<keyof JtyColors, string> = {
  primary: '--jty-primary',
  primaryHover: '--jty-primary-hover',
  navDeep: '--jty-topbar',
  bgCanvas: '--jty-canvas',
  bgSubtle: '--jty-bg-ice',
  border: '--jty-border',
  textMain: '--jty-text-main',
  textMuted: '--jty-text-sub',
  danger: '--jty-danger',
  success: '--jty-sync-green',
};
