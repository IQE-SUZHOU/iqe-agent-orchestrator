import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

// 开发模式：SPA 跑在 :5173，/api 与 /healthz 等代理到本机 orchestrator（:8080）。
// 生产模式：`npm run build` 产出 dist/，由 orchestrator FastAPI 直接托管（同源，无需代理）。
export default defineConfig({
  base: "/ui/",
  plugins: [vue()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": { target: "http://127.0.0.1:8080", changeOrigin: true },
      "/healthz": { target: "http://127.0.0.1:8080", changeOrigin: true },
      "/readyz": { target: "http://127.0.0.1:8080", changeOrigin: true },
      "/metrics": { target: "http://127.0.0.1:8080", changeOrigin: true },
    },
  },
  build: {
    outDir: "dist",
    sourcemap: false,
  },
});
