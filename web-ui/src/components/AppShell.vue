<script setup lang="ts">
import SideNav from "./SideNav.vue";
import SettingsDialog from "./SettingsDialog.vue";
import { closeSettings, settingsOpen } from "../stores/settings";

/** 应用外壳（规范 §3.1 §3.3）：左轨/侧栏 + 主区。主区自身不滚动，滚动权归 PageLayout 的内容区。
 *  设置弹层挂这层：浮在当前页之上，关闭后原页面原样还在（Harness 形态）。 */
</script>

<template>
  <div class="shell">
    <SideNav />
    <main class="main">
      <RouterView />
    </main>
    <SettingsDialog v-if="settingsOpen" @close="closeSettings" />
  </div>
</template>

<style scoped>
.shell {
  display: flex;
  height: 100%;
  min-height: 0;
  background: var(--bg);
}
.main {
  flex: 1 1 auto;
  min-width: 0;
  height: 100%;
  overflow: hidden;
}
</style>
