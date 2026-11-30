<script setup lang="ts">
/** 开关（规范 §5.7）：48×26，白圆 22，内距 2；关 `--border` / 开 `--accent`；role="switch" + aria-checked。 */
const props = withDefaults(
  defineProps<{
    checked: boolean;
    disabled?: boolean;
    /** 纯图标/无文字控件必须有可访问名（§6.3） */
    label: string;
  }>(),
  { disabled: false },
);

const emit = defineEmits<{ "update:checked": [boolean]; change: [boolean] }>();

function toggle() {
  const next = !props.checked;
  emit("update:checked", next);
  emit("change", next);
}
</script>

<template>
  <button
    type="button"
    class="switch"
    role="switch"
    :aria-checked="checked"
    :aria-label="label"
    :disabled="disabled"
    @click="toggle"
  >
    <span class="knob" />
  </button>
</template>

<style scoped>
.switch {
  width: 48px;
  height: 26px;
  padding: 2px;
  border: none;
  border-radius: var(--r-pill);
  background: var(--border);
  display: inline-flex;
  align-items: center;
  flex: none;
  transition: background var(--t-hover), filter var(--t-hover);
}
.switch[aria-checked="true"] {
  background: var(--accent);
}
.switch:hover:not(:disabled) {
  filter: brightness(0.96);
}
.switch:disabled {
  opacity: 0.4;
}
.knob {
  width: 22px;
  height: 22px;
  border-radius: var(--r-pill);
  background: var(--text-inverse);
  transition: transform var(--t-hover);
}
.switch[aria-checked="true"] .knob {
  transform: translateX(22px);
}
</style>
