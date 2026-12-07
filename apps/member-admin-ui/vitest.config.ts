import { defineConfig } from 'vitest/config';

// 纯逻辑单测（node 环境）：只测请求参数拼装、字段映射与展示格式化等纯函数；
// 组件测试采用 react-dom/server 的 renderToStaticMarkup 静态渲染（无 DOM 依赖，
// 与 ops-dashboard-ui 同形态），不做交互级组件测试。
export default defineConfig({
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts', 'src/**/*.test.tsx'],
  },
});
