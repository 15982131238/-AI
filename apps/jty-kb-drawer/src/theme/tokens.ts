/**
 * src/theme/tokens.ts —— 蓝白色板常量（单一事实来源）
 *
 * 依据：CLAUDE.md 第 3 节 / docs/ui-spec.md 第 1 节。
 * 严禁在组件内散落硬编码色值；所有颜色必须引用本文件的常量。
 * 红框/报错色 danger 与同步绿点 success 仅克制使用。
 *
 * 色板（白名单，验收脚本 scripts/assert_kb_drawer_ui.py 按同一集合校验）：
 *   主蓝 #155EEF / hover #0E49C6 / 深海蓝顶栏 #0D3B8E / 纯白 #FFFFFF /
 *   冰蓝辅助底 #F4F7FC / 边框 #E2E8F0 / 主文 #0F172A / 次文 #475569 /
 *   红框报错 #D93025 / 同步绿点 #1E8E3E
 */

export const tokens = {
  colors: {
    /** 主色：主按钮、链接、选中态 */
    primary: '#155EEF',
    /** 主色悬停 */
    primaryHover: '#0E49C6',
    /** 深海蓝：顶栏品牌区与核心激活态 */
    navDeep: '#0D3B8E',
    /** 纯白：主对话画布、文档阅读画布 */
    bgCanvas: '#FFFFFF',
    /** 冰浅蓝：左侧导航、右侧抽屉、辅助底 */
    bgSubtle: '#F4F7FC',
    /** 边框灰：功能分区描边 */
    border: '#E2E8F0',
    /** 主文字 */
    textMain: '#0F172A',
    /** 次文字 */
    textMuted: '#475569',
    /** 仅限 PDF 红框溯源与报错态 */
    danger: '#D93025',
    /** 仅限同步成功绿点 */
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

/** 供 Tailwind / 内联样式复用的 CSS 变量映射（与 index.css 中的 :root 保持一致） */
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
