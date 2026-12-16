import { defineConfig } from 'vitest/config';

// 纯逻辑单测（node 环境）：只测请求契约、状态流转与展示格式化等纯函数；
// 组件测试采用 react-dom/server 的 renderToStaticMarkup 静态渲染（无 DOM 依赖，
// 与 member-admin-ui / ops-dashboard-ui 同形态），行为流转由纯 reducer 单测覆盖。
export default defineConfig({
  test: {
    environment: 'node',
    include: ['src/**/*.test.ts', 'src/**/*.test.tsx'],
  },
});
