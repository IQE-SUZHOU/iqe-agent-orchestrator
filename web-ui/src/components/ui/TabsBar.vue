<script setup lang="ts">
/** Tab 栏（规范 §5.3）：高 40，14；激活 `--accent` + 600 + 2px 下划线，
 *  下划线宽 = 文字宽、与 Header 底线重叠。role="tablist" + aria-selected。 */
const props = defineProps<{
  items: { key: string; label: string }[];
  active: string;
}>();

const emit = defineEmits<{ "update:active": [string] }>();

function pick(key: string) {
  if (key !== props.active) emit("update:active", key);
}
</script>

<template>
  <div class="tabs" role="tablist">
    <button
      v-for="it in items"
      :key="it.key"
      type="button"
      role="tab"
      class="tab"
      :data-active="it.key === active"
      :aria-selected="it.key === active"
      @click="pick(it.key)"
    >
      <span class="label">
        {{ it.label }}
        <i class="underline" aria-hidden="true" />
      </span>
    </button>
  </div>
</template>

<style scoped>
.tabs {
  display: flex;
  align-items: flex-end;
  gap: var(--sp-24);
  height: 40px;
}
.tab {
  height: 40px;
  display: flex;
  align-items: flex-end;
  padding: 0;
  border: none;
  background: none;
  font-size: var(--fs-secondary);
  color: var(--text-muted);
  transition: color var(--t-hover);
}
.tab:hover {
  color: var(--text);
}
.tab[data-active="true"] {
  color: var(--accent);
  font-weight: 600;
}
.label {
  position: relative;
  display: inline-block;
  padding-bottom: 10px; /* 文字底距 Header 底线 10（§5.3） */
}
.underline {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0; /* label 的 padding 撑到 Tab 底，线与 Header 底线重叠 */
  height: 2px;
  background: var(--accent);
  transform: scaleX(0);
  transform-origin: left;
  transition: transform var(--t-tab);
}
.tab[data-active="true"] .underline {
  transform: scaleX(1);
}
</style>
