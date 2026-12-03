import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

export default defineConfig({
  plugins: [react()],
  base: './',   // Pi C 웹 서버의 /3d/ 아래에서도, 개발 서버(/)에서도 열리게 상대 경로
  server: {
    port: 5174,
    host: true,
  },
});
