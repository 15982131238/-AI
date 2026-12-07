/**
 * src/theme/tokens.ts —— 蓝白色板 TS 侧常量（对齐副本）
 *
 * 单一真源 = apps/jty-tokens.css（M-7 共享令牌，Phase 1D 契约 K1）。
 * 本文件为 TS / 内联样式 / 图表配色使用的对齐副本：键名与取值必须与共享令牌逐字一致，
 * CSS 变量名统一引用 K1 契约的 12 个规范名（cssVarMap），严禁在此之外的文件散落硬编码色值。
 *
 * 报错红 danger 仅用于「暂时无法加载」等报错态，克制使用；
 * 同步绿 success 仅用于同步成功状态点，克制使用（看板当前无同步态，保留以与真源对齐）。
 */

export const tokens = {
  colors: {
    /** 主色：主按钮、链接、图表主序列、选中态 */
    primary: '#155EEF',
    /** 主色悬停 */
    primaryHover: '#0E49C6',
    /** 主色浅底：选中背景、提示标签底 */
    primarySoft: '#EBF2FF',
    /** 辅助品牌蓝：图表第二数据序列 */
    primaryAlt: '#1A73E8',
    /** 深海蓝：顶栏（K1 契约变量名 --jty-nav-deep） */
    navDeep: '#0D3B8E',
    /** 纯白画布（K1 契约变量名 --jty-bg-canvas） */
    bgCanvas: '#FFFFFF',
    /** 冰浅蓝辅助底（K1 契约变量名 --jty-bg-subtle） */
    bgSubtle: '#F4F7FC',
    /** 边框灰 */
    border: '#E2E8F0',
    /** 主文字 */
    textMain: '#0F172A',
    /** 次文字（K1 契约变量名 --jty-text-muted） */
    textMuted: '#475569',
    /** 仅限报错态，克制使用 */
    danger: '#D93025',
    /** 仅限同步成功状态点，克制使用（K1 契约变量名 --jty-success） */
    success: '#1E8E3E',
  },
  /** 顶栏高度（ui-spec：56px） */
  headerHeight: 56,
} as const;

export type JtyColors = typeof tokens.colors;

/** 供内联样式 / Tailwind 复用的 CSS 变量映射（值 = K1 契约 12 个规范变量名，真源 apps/jty-tokens.css） */
export const cssVarMap: Record<keyof JtyColors, string> = {
  primary: '--jty-primary',
  primaryHover: '--jty-primary-hover',
  primarySoft: '--jty-primary-soft',
  primaryAlt: '--jty-primary-alt',
  navDeep: '--jty-nav-deep',
  bgCanvas: '--jty-bg-canvas',
  bgSubtle: '--jty-bg-subtle',
  border: '--jty-border',
  textMain: '--jty-text-main',
  textMuted: '--jty-text-muted',
  danger: '--jty-danger',
  success: '--jty-success',
};
