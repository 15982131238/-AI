import type { Config } from 'tailwindcss';
import { tokens } from './src/theme/tokens';

// 色板单一真源：apps/jty-tokens.css（Phase 1D 契约 K1，恰 12 个规范变量）；
// TS 侧经 src/theme/tokens.ts 对齐副本引用，严禁在组件里散落硬编码 hex。
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        primary: tokens.colors.primary,
        'primary-hover': tokens.colors.primaryHover,
        'primary-soft': tokens.colors.primarySoft,
        'primary-alt': tokens.colors.primaryAlt,
        'nav-deep': tokens.colors.navDeep,
        'bg-canvas': tokens.colors.bgCanvas,
        'bg-subtle': tokens.colors.bgSubtle,
        border: tokens.colors.border,
        'text-main': tokens.colors.textMain,
        'text-muted': tokens.colors.textMuted,
        danger: tokens.colors.danger,
        success: tokens.colors.success,
      },
      borderRadius: {
        card: '8px',
      },
    },
  },
  plugins: [],
} satisfies Config;
