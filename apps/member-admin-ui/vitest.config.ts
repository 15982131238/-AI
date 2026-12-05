import { defineConfig } from 'vitest/config';

// 纯逻辑单测（node 环境）：只测请求参数拼装、字段映射与展示格式化等纯函数，
// 不做 DOM 级组件渲染测试。
export default defineConfig({
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts'],
  },
});
