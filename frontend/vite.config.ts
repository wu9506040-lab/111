import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 与 Dockerfile.web 的 3000 端口对齐；/v1 反向代理到后端 8000，前端直接调真实 API。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
    proxy: {
      '/v1': 'http://127.0.0.1:8000',
    },
  },
});
