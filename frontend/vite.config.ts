import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// 与 Dockerfile.web 的 3000 端口对齐；M1 仅静态空壳，不代理后端。
export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000,
  },
});
