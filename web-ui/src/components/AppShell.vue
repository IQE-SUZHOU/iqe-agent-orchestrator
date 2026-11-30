<script setup lang="ts">
import SideNav from "./SideNav.vue";

/** 应用外壳（规范 §3.1 §3.3）：左轨/侧栏 + 主区。主区自身不滚动，滚动权归 PageLayout 的内容区。 */
</script>

<template>
  <div class="shell">
    <SideNav />
    <main class="main">
      <RouterView />
    </main>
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
