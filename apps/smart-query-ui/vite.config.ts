import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 同域统一入口挂载路径（派单 K2/K3：Nginx location /apps/smart-query/，
// 数据经同域 Nginx 反代到扩展服务，前端只写相对同域路径）。
// 构建产物直接落 deploy/apps-dist/smart-query/（契约 K2；该目录已被 .gitignore 覆盖，
// 产物不入库，仅用于部署托管冒烟）。
export default defineConfig({
  plugins: [react()],
  base: '/apps/smart-query/',
  server: {
    host: '127.0.0.1',
    port: 5188,
    strictPort: false,
  },
  build: {
    outDir: '../../deploy/apps-dist/smart-query',
    emptyOutDir: true,
    sourcemap: false,
  },
});
