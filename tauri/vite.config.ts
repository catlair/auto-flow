import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";
import { fileURLToPath, URL } from "node:url";

// Tauri 2 期望 dev server 固定 1420；产物进 dist（对应 tauri.conf.json 的 frontendDist）。
export default defineConfig({
  plugins: [vue()],
  clearScreen: false,
  server: {
    port: 1420,
    strictPort: true,
    host: "localhost",
    hmr: { protocol: "ws", host: "localhost", port: 1421 },
    watch: { ignored: ["**/src-tauri/**"] },
  },
  build: {
    target: "es2021",
    outDir: "dist",
    emptyOutDir: true,
    rollupOptions: {
      // 两个页面：主窗（index.html）+ 置顶日志窗（log.html）。
      // 日志窗必须单独一个入口，不能"同一个 SPA 靠 query 切视图"——那样它会把
      // Pinia + TDesign + 画布库整包加载一遍，而它常年浮在最上层，加载慢或卡一下
      // 就直接表现为"日志不走了"，恰好毁掉它存在的意义（运行卡住时还能看）。
      input: {
        main: fileURLToPath(new URL("./index.html", import.meta.url)),
        log: fileURLToPath(new URL("./log.html", import.meta.url)),
      },
    },
  },
  resolve: {
    alias: { "@": fileURLToPath(new URL("./src", import.meta.url)) },
  },
});
