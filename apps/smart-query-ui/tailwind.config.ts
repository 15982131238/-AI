import type { Config } from 'tailwindcss';

// 色板单一真源：apps/jty-tokens.css（派单 K1 契约）。
// 此处仅把 Tailwind 色名映射到共享令牌 CSS 变量，严禁出现色板外 hex，
// 也严禁使用透明度修饰符（CSS 变量色值不支持 alpha 通道语法）。
export default {
  content: ['./index.html', './src/**/*.{ts,tsx}'],
  theme: {
    extend: {
      colors: {
        primary: 'var(--jty-primary)',
        'primary-hover': 'var(--jty-primary-hover)',
        'primary-soft': 'var(--jty-primary-soft)',
        'nav-deep': 'var(--jty-nav-deep)',
        'bg-canvas': 'var(--jty-bg-canvas)',
        'bg-subtle': 'var(--jty-bg-subtle)',
        border: 'var(--jty-border)',
        'text-main': 'var(--jty-text-main)',
        'text-muted': 'var(--jty-text-muted)',
        danger: 'var(--jty-danger)',
        success: 'var(--jty-success)',
      },
      borderRadius: {
        card: '4px',
      },
    },
  },
  plugins: [],
} satisfies Config;
