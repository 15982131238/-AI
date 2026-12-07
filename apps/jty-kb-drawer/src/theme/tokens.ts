/**
 * src/theme/tokens.ts —— 蓝白色板 TS 侧常量（对齐副本）
 *
 * 单一真源 = apps/jty-tokens.css（M-7 共享令牌，自 Phase 1C K7 契约起，Phase 1D 起为 K1 契约）。
 * 本文件为 TS/内联样式使用的对齐副本：键名与取值必须与共享令牌逐字一致，
 * CSS 变量名统一引用 K1 契约规范名（cssVarMap），严禁在组件内散落硬编码色值。
 * 红框/报错色 danger 与同步绿点 success 仅克制使用。
 *
 * 色板（本应用实际使用的 10 色，白名单子集，验收脚本 scripts/assert_kb_drawer_ui.py 按同一集合校验）：
 *   主蓝 #155EEF / hover #0E49C6 / 深海蓝顶栏 #0D3B8E / 纯白 #FFFFFF /
 *   冰蓝辅助底 #F4F7FC / 边框 #E2E8F0 / 主文 #0F172A / 次文 #475569 /
 *   红框报错 #D93025 / 同步绿点 #1E8E3E
 * 共享令牌另含「主色浅底 #EBF2FF」「辅助品牌蓝 #1A73E8」两个变量，本应用暂未使用，故不在此重复定义。
 */

export const tokens = {
  colors: {
    /** 主色：主按钮、链接、选中态 */
    primary: '#155EEF',
    /** 主色悬停 */
    primaryHover: '#0E49C6',
    /** 深海蓝：顶栏品牌区与核心激活态（K1 契约变量名 --jty-nav-deep） */
    navDeep: '#0D3B8E',
    /** 纯白：主对话画布、文档阅读画布（K1 契约变量名 --jty-bg-canvas） */
    bgCanvas: '#FFFFFF',
    /** 冰浅蓝：左侧导航、右侧抽屉、辅助底（K1 契约变量名 --jty-bg-subtle） */
    bgSubtle: '#F4F7FC',
    /** 边框灰：功能分区描边 */
    border: '#E2E8F0',
    /** 主文字 */
    textMain: '#0F172A',
    /** 次文字（K1 契约变量名 --jty-text-muted） */
    textMuted: '#475569',
    /** 仅限 PDF 红框溯源与报错态 */
    danger: '#D93025',
    /** 仅限同步成功绿点（K1 契约变量名 --jty-success） */
    success: '#1E8E3E',
  },
  /** 右侧抽屉宽度（ui-spec：360px） */
  drawerWidth: 360,
  /** 左侧导航宽度（ui-spec：220px） */
  navWidth: 220,
  /** 顶栏高度（ui-spec：56px） */
  headerHeight: 56,
} as const;

export type JtyColors = typeof tokens.colors;

/**
 * 供 Tailwind / 内联样式复用的 CSS 变量映射。
 * 值 = K1 契约规范变量名（真源 apps/jty-tokens.css）；TS 属性名（navDeep/bgCanvas/
 * bgSubtle/textMuted/success 等）为既有组件与 tailwind.config.ts 的稳定接口，保持不变。
 */
export const cssVarMap: Record<keyof JtyColors, string> = {
  primary: '--jty-primary',
  primaryHover: '--jty-primary-hover',
  navDeep: '--jty-nav-deep',
  bgCanvas: '--jty-bg-canvas',
  bgSubtle: '--jty-bg-subtle',
  border: '--jty-border',
  textMain: '--jty-text-main',
  textMuted: '--jty-text-muted',
  danger: '--jty-danger',
  success: '--jty-success',
};
