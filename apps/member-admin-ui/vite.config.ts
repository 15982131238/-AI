import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 同域统一入口挂载路径（派单 K3：Nginx location /apps/member-admin/，
// 数据经同域 Nginx 反代到扩展服务，前端只写相对同域路径）。
export default defineConfig({
  plugins: [react()],
  base: '/apps/member-admin/',
  server: {
    host: '127.0.0.1',
    port: 5187,
    strictPort: false,
  },
  build: {
    // 构建产物直接落 deploy/apps-dist/member-admin/（契约 K2；该目录已被
    // .gitignore 覆盖，产物不入库，仅用于部署托管冒烟）。
    outDir: '../../deploy/apps-dist/member-admin',
    emptyOutDir: true,
    sourcemap: false,
  },
});
