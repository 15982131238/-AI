import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 同域统一入口下的路径前缀（宪法第 1 节 / K3：Nginx 挂载 /apps/ops-dashboard/，
// 数据经同域 Nginx 反代 GET /ext-api/v1/audit/views/{view_name}）。
export default defineConfig({
  plugins: [react()],
  base: '/apps/ops-dashboard/',
  server: {
    host: '127.0.0.1',
    port: 5184,
    strictPort: false,
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
});
