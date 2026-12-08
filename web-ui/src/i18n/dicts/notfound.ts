/** 404 页文案。 */
const dict = {
  "notfound.title": { zh: "页面不存在", en: "Page not found" },
  "notfound.emptyTitle": { zh: "这个地址没有对应的页面", en: "No page matches this address" },
  "notfound.hint": {
    zh: "未匹配到路由 {path}。左侧栏是全部功能入口。",
    en: "No route matched {path}. The left sidebar lists every entry point.",
  },
  "notfound.backHome": { zh: "回到助手首页", en: "Back to the assistant home" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
