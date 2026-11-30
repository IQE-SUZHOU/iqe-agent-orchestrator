<script setup lang="ts">
import { useRoute } from "vue-router";
import PageLayout from "../components/ui/PageLayout.vue";
import EmptyState from "../components/ui/EmptyState.vue";

/** 404（A 型）：不画插画，只说明去哪。 */
const route = useRoute();
</script>

<template>
  <PageLayout type="A">
    <template #head>
      <div class="head-row">
        <h1 class="title">页面不存在</h1>
      </div>
    </template>

    <EmptyState
      title="这个地址没有对应的页面"
      :hint="`未匹配到路由 ${String(route.fullPath)}。左侧栏是全部功能入口。`"
    >
      <template #action>
        <RouterLink to="/" class="btn-secondary">回到助手首页</RouterLink>
      </template>
    </EmptyState>
  </PageLayout>
</template>

<style scoped>
.head-row {
  height: 40px;
  display: flex;
  align-items: baseline;
}
.title {
  font-size: var(--fs-row);
  font-weight: 600;
  color: var(--text);
}
</style>
