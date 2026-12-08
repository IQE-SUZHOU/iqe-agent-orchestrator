import { readFile, stat } from "node:fs/promises";
import type { IncomingMessage, ServerResponse } from "node:http";
import { extname, join, normalize, resolve } from "node:path";
import { fileURLToPath, URL } from "node:url";
import { defineConfig, type Plugin, type PreviewServer, type ViteDevServer } from "vite";
import vue from "@vitejs/plugin-vue";

/** 大屏（仓库根 `bigscreen3d/`）挂在 IQE 同源子路径 `/bigscreen3d/`：
 *  dev(:5173) 与 preview(:4173) 由下面的中间件直出，生产由 orchestrator `web.py` 挂载。
 *  这样前端只有一个入口（IQE），大屏只从设置页那个入口跳过去。 */
const BIGSCREEN_MOUNT = "/bigscreen3d";
const BIGSCREEN_DIR = resolve(fileURLToPath(new URL(".", import.meta.url)), "../bigscreen3d");

const BIGSCREEN_MIME: Record<string, string> = {
  ".html": "text/html; charset=utf-8",
  ".js": "text/javascript; charset=utf-8",
  ".css": "text/css; charset=utf-8",
  ".json": "application/json; charset=utf-8",
  ".svg": "image/svg+xml",
  ".png": "image/png",
  ".ico": "image/x-icon",
  ".md": "text/markdown; charset=utf-8",
};

type Req = IncomingMessage;
type Res = ServerResponse;
type Next = (err?: unknown) => void;

function serveBigscreen(): Plugin {
  const handler = async (req: Req, res: Res, next: Next): Promise<void> => {
    const url = String(req.url ?? "").split("?")[0];
    if (url !== BIGSCREEN_MOUNT && !url.startsWith(`${BIGSCREEN_MOUNT}/`)) {
      next();
      return;
    }
    if (url === BIGSCREEN_MOUNT) {
      // 相对资源（css/style.css、js/main.js）要有尾斜杠才能解析对
      res.statusCode = 302;
      res.setHeader("Location", `${BIGSCREEN_MOUNT}/`);
      res.end();
      return;
    }
    const rel = normalize(url.slice(BIGSCREEN_MOUNT.length).replace(/^\/+/, "") || "index.html");
    const target = resolve(BIGSCREEN_DIR, rel);
    if (target !== BIGSCREEN_DIR && !target.startsWith(BIGSCREEN_DIR + "/")) {
      res.statusCode = 403;
      res.end("forbidden");
      return;
    }
    try {
      if ((await stat(target)).isDirectory()) {
        res.statusCode = 302;
        res.setHeader("Location", `${BIGSCREEN_MOUNT}/`);
        res.end();
        return;
      }
      const body = await readFile(target);
      res.statusCode = 200;
      res.setHeader("Content-Type", BIGSCREEN_MIME[extname(target)] ?? "application/octet-stream");
      res.end(body.toString("utf8"));
    } catch {
      // 刻意不回落到 SPA 壳：大屏打不开就该看见 404，不该被 IQE 的 HTML 骗过去
      res.statusCode = 404;
      res.setHeader("Content-Type", "text/plain; charset=utf-8");
      res.end(`bigscreen3d 里没有这个文件：${rel || "/"}（目录 ${BIGSCREEN_DIR}）`);
    }
  };
  return {
    name: "iqe-serve-bigscreen3d",
    // middlewares.use() 返回 server 本身（链式调用），这里必须丢掉返回值，
    // 否则 vite 的 hook 类型（void | () => void）不认。
    configureServer: (server: ViteDevServer): void => {
      server.middlewares.use(handler);
    },
    configurePreviewServer: (server: PreviewServer): void => {
      server.middlewares.use(handler);
    },
  };
}

// 后端（orchestrator，本机 :8080）的代理前缀。dev 与 preview 共用同一份，
// 免得出现「dev 能连、preview 连不上」这种只在一边存在的问题。
// 换后端地址：BACKEND_ORIGIN=http://127.0.0.1:8081 npm run dev
const BACKEND = process.env.BACKEND_ORIGIN ?? "http://127.0.0.1:8080";

type ProxyEntry = { target: string; changeOrigin: boolean; ws?: boolean };

const PROXY: Record<string, ProxyEntry> = {
  "/api": { target: BACKEND, changeOrigin: true },
  "/healthz": { target: BACKEND, changeOrigin: true },
  "/readyz": { target: BACKEND, changeOrigin: true },
  "/metrics": { target: BACKEND, changeOrigin: true },
  // 大屏实时通道 WS /ws/bigscreen。**ws: true 才会真的做协议升级**，
  // 有了它前端才能连同源 ws://127.0.0.1:5173/ws/bigscreen，不必硬编码 :8080。
  "/ws": { target: BACKEND, changeOrigin: true, ws: true },
};

// 开发模式：SPA 跑在 :5173，/api 与 /healthz 等代理到本机 orchestrator（:8080）。
// 生产模式：`npm run build` 产出 dist/，由 orchestrator FastAPI 直接托管（同源，无需代理）。
export default defineConfig({
  base: "/ui/",
  plugins: [vue(), serveBigscreen()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  server: {
    port: 5173,
    proxy: PROXY,
  },
  // 大屏挂在 preview 上也得有同样的代理，否则 /ws 只在 dev 通
  preview: {
    proxy: PROXY,
  },
  build: {
    outDir: "dist",
    sourcemap: false,
  },
});
