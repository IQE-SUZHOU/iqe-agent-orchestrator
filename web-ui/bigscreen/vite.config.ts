import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

/**
 * 科幻风格 3D 大屏：**独立子应用、独立 URL**（开发 :5174，路径 `/bigscreen/`）。
 *
 * 与主 SPA（`/ui`）完全隔离：不进侧栏、没有 vue-router、不跳转、不共用组件与样式。
 * 只复用同一份 node_modules（vue + vite），产物在 `web-ui/dist-bigscreen/`，
 * 后端挂载方式写在 `../docs/bigscreen-api.md` §6（后端接口待补，见同一份文档）。
 */
export default defineConfig({
  root: fileURLToPath(new URL(".", import.meta.url)),
  base: "/bigscreen/",
  plugins: [vue()],
  resolve: {
    alias: {
      "@bs": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  server: {
    port: 5174,
    proxy: {
      "/api": { target: "http://127.0.0.1:8080", changeOrigin: true },
      "/healthz": { target: "http://127.0.0.1:8080", changeOrigin: true },
      "/readyz": { target: "http://127.0.0.1:8080", changeOrigin: true },
      "/metrics": { target: "http://127.0.0.1:8080", changeOrigin: true },
      // 实时通道：后端尚未实现（文档 §2）。打开 ws 代理后，接口一就绪这里就直通。
      "/ws": { target: "http://127.0.0.1:8080", changeOrigin: true, ws: true },
    },
  },
  build: {
    outDir: "../dist-bigscreen",
    emptyOutDir: true,
    sourcemap: false,
  },
});
