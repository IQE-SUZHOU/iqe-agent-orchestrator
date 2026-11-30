import { createApp } from "vue";
import App from "./App.vue";
import "./theme.css";

/**
 * 大屏独立入口：没有 router、没有 Naive UI、没有 /ui 的任何组件与样式，
 * 与主 SPA 唯一的共享是同一份 vue 依赖。
 */
createApp(App).mount("#app");
