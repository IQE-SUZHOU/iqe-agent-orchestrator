<script setup lang="ts">
import { useRoute } from "vue-router";
import PageLayout from "../components/ui/PageLayout.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import { t } from "../i18n";

/** 404（A 型）：不画插画，只说明去哪。 */
const route = useRoute();
</script>

<template>
  <PageLayout type="A">
    <template #head>
      <div class="head-row">
        <h1 class="title">{{ t("notfound.title") }}</h1>
      </div>
    </template>

    <EmptyState
      :title="t('notfound.emptyTitle')"
      :hint="t('notfound.hint', { path: String(route.fullPath) })"
    >
      <template #action>
        <RouterLink to="/" class="btn-secondary">{{ t("notfound.backHome") }}</RouterLink>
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
