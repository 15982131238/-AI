import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 同域统一入口下的路径前缀，与 deploy/nginx 约定保持一致（Nginx 侧路径在部署阶段落地）。
export default defineConfig({
  plugins: [react()],
  base: '/apps/kb-drawer/',
  server: {
    host: '127.0.0.1',
    port: 5183,
    strictPort: false,
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
  },
});
