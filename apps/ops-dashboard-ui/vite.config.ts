import { defineConfig } from 'vitest/config';
import react from '@vitejs/plugin-react';

// 同域统一入口下的路径前缀（宪法第 1 节 / K3：Nginx 挂载 /apps/ops-dashboard/，
// 数据经同域 Nginx 反代 GET /ext-api/v1/audit/views/{view_name}）。
// 单元测试（vitest）配置：Node 环境（react-dom/server 静态渲染），只收集 src 下的 *.test.* 文件。
export default defineConfig({
  plugins: [react()],
  base: '/apps/ops-dashboard/',
  server: {
    host: '127.0.0.1',
    port: 5184,
    strictPort: false,
  },
  build: {
    // 构建产物直接落 deploy/apps-dist/ops-dashboard/（契约 K2；该目录已被
    // .gitignore 覆盖，产物不入库，仅用于部署托管冒烟）。
    outDir: '../../deploy/apps-dist/ops-dashboard',
    emptyOutDir: true,
    sourcemap: false,
  },
  test: {
    environment: 'node',
    include: ['src/**/*.test.{ts,tsx}'],
  },
});
