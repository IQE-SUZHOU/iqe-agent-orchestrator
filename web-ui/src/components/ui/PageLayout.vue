<script setup lang="ts">
/**
 * 页面骨架（规范 §3.3 §4.1 §4.2）。
 * 外壳约定：只有 .page-scroll 滚动；页头与底部槽位固定；内容列在主区可用宽度内居中。
 * A 型：内容列 680，页头横贯主列并带 1px 底线。
 * B 型：内容列 1336，页头与内容列同宽（标题左对齐、主按钮右对齐）。
 */
withDefaults(defineProps<{ type: "A" | "B"; /** A 型是否需要底部槽位（Composer） */ foot?: boolean }>(), {
  foot: false,
});
</script>

<template>
  <section class="page" :data-type="type">
    <header class="page-head">
      <div class="head-inner">
        <slot name="head" />
      </div>
    </header>

    <div class="page-scroll">
      <div class="scroll-inner">
        <slot />
      </div>
    </div>

    <footer v-if="foot" class="page-foot">
      <div class="foot-inner">
        <slot name="foot" />
      </div>
    </footer>
  </section>
</template>

<style scoped>
.page {
  display: flex;
  flex-direction: column;
  height: 100%;
  min-height: 0;
}

.page[data-type="A"] {
  --col-max: var(--col-session);
  --col-gutter: 16px;
}
.page[data-type="B"] {
  --col-max: var(--col-feature);
  --col-gutter: 64px;
}
@media (max-width: 767px) {
  .page[data-type="B"] {
    --col-gutter: 16px;
  }
}


/* A 型页头横贯主列，底线只横贯主列（§8.1 #2） */
.page-head {
  flex: none;
}
.head-inner {
  width: 100%;
}
.page[data-type="A"] .head-inner {
  padding-inline: 20px;
  padding-top: 16px; /* 标题不再贴视口顶，基线约落在距顶 45 */
  border-bottom: 1px solid var(--border);
}
.page[data-type="B"] .head-inner {
  max-width: calc(var(--col-max) + 2 * var(--col-gutter));
  margin-inline: auto;
  padding-inline: var(--col-gutter);
  padding-top: 22px; /* §4.2 标题基线距顶 ≈45 */
}

.page-scroll {
  flex: 1 1 auto;
  min-height: 0;
  overflow-y: auto;
  overflow-x: hidden;
}
.scroll-inner {
  max-width: calc(var(--col-max) + 2 * var(--col-gutter));
  margin-inline: auto;
  padding-inline: var(--col-gutter);
  padding-bottom: var(--sp-40);
  min-height: 100%; /* 让页面内容（如空态）能在内容区内垂直居中 */
}

.page-foot {
  flex: none;
}
.foot-inner {
  max-width: calc(var(--col-max) + 2 * var(--col-gutter));
  margin-inline: auto;
  padding-inline: var(--col-gutter);
  padding-top: var(--sp-16);
  padding-bottom: var(--sp-32); /* §8.1 #9 状态行距视口底 ≈32 */
}
</style>
