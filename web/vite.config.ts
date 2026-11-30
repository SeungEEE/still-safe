import { defineConfig } from "vite";

export default defineConfig({
  // 빌드 결과를 어느 주소 아래에 두어도 열리도록 상대 경로로 만든다
  base: "./",
  server: {
    host: true, // 같은 와이파이의 휴대폰에서도 개발 서버에 접속 가능
    port: 5173,
  },
});
