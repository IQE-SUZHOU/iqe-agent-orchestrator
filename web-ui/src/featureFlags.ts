/**
 * 功能开关：把还没准备好对外暴露的功能**整体下线**，但页面代码与接口调用全部保留。
 *
 * 约定：
 * - 这里只登记「入口 + 路由」两件事，不改页面实现，也不删字典键；
 *   恢复一个功能 = 从 HIDDEN_FEATURES 删掉那一行，侧栏入口和路由同时回来。
 * - 隐藏期间，指向旧路径的站内跳转一律改指仍然在线的页面，别留死链。
 */
export const HIDDEN_FEATURES: readonly string[] = [
  // 计划页（Workflow 注册表 + 已封存计划 + 模式权威 + path matrix）：
  // 侧栏入口与 /plans 路由已下线，PlansPage.vue 原样保留；
  // 站内跳转去向：巡检相关 → /scans（计划列表含 last_error 与下次触发），步骤链相关 → /workflows。
  "plans",
];

/** 该功能是否出现在界面里。未登记在开关内的 key 一律可见。 */
export function featureShown(key: string): boolean {
  return !HIDDEN_FEATURES.includes(key);
}
