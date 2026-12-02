import { ref } from "vue";

/** 设置弹层的全局开关（Harness 形态）：SideNav 入口与 /settings 深链共用这一个状态，
 *  弹层本体挂在 AppShell 上——所以它浮在当前页之上，关闭后原页面原样还在。 */
export const settingsOpen = ref(false);

export function openSettings(): void {
  settingsOpen.value = true;
}

export function closeSettings(): void {
  settingsOpen.value = false;
}
