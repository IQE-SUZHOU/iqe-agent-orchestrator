<script setup lang="ts">
/** 开关（规范 §5.7）：48×26，白圆 22，内距 2；关 `--border` / 开 `--accent`；role="switch" + aria-checked。
 *  可选 tip：hover/focus 时在开关**下方**弹自制气泡（不用原生 title，样式差、延迟不可控）；
 *  页头开关贴视口右缘，center 对齐会探出屏幕，故提供 tipAlign="end"（气泡右缘贴开关右缘，向左展开）。 */
const props = withDefaults(
  defineProps<{
    checked: boolean;
    disabled?: boolean;
    /** 纯图标/无文字控件必须有可访问名（§6.3） */
    label: string;
    /** 悬浮说明文案（有值才显示气泡） */
    tip?: string;
    /** 气泡水平对齐：center 居中（默认）/ end 右缘对齐（页头右缘开关用） */
    tipAlign?: "center" | "end";
  }>(),
  { disabled: false, tip: undefined, tipAlign: "center" },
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
    :data-tip="tip ?? ''"
    :data-tip-align="tipAlign"
    :disabled="disabled"
    @click="toggle"
  >
    <span class="knob" />
  </button>
</template>

<style scoped>
.switch {
  position: relative;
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
/* 自制气泡（与检查点页 .link-glyph::after 同范式）：白底 1px 描边，挂在开关正下方。
   只有 tip 有值才出现（空字符串仍会撑出空白气泡，必须 :not([data-tip=""]) 拦住）；
   页头开关贴视口右缘，center 对齐会探出屏幕——data-tip-align="end" 时右缘贴齐向左展开。 */
.switch::after {
  content: attr(data-tip);
  position: absolute;
  top: calc(100% + 8px);
  padding: 5px 10px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  font-size: var(--fs-min);
  line-height: 1.5;
  color: var(--text);
  text-align: left;
  /* pre-line：文案里的 \n 渲染成真换行（On / Off 两句各占一行），其余照常自动折行 */
  white-space: pre-line;
  width: max-content;
  max-width: 280px;
  opacity: 0;
  pointer-events: none;
  transition: opacity var(--t-hover);
  z-index: 40;
}
.switch[data-tip-align="center"]::after {
  left: 50%;
  transform: translateX(-50%);
}
.switch[data-tip-align="end"]::after {
  right: 0;
}
.switch[data-tip]:not([data-tip=""]):hover::after,
.switch[data-tip]:not([data-tip=""]):focus-visible::after {
  opacity: 1;
}
</style>
