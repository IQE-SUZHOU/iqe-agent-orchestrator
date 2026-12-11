<script setup lang="ts">
import { computed, ref } from "vue";
import SpecSwitch from "./ui/SpecSwitch.vue";
import type { LlmConfigDoc, LlmProfile } from "../api/types";
import { t } from "../i18n";

/** 一份 LLM 的编辑卡（新增 / 编辑共用一张表单）。
 *
 *  交互对齐 DeepSeek Harness 的「Add model provider」：卡片**就地展开**在列表里
 *  （不盖遮罩），字段级内联报错，底部是「取消 / 加入列表」；字段顺序也照它来 ——
 *  唯一标识 → Base URL → 协议 → 密钥 → 模型，温度 / 输出上限 / 超时收进
 *  「模型选项」，与 DSH 把次要字段折叠起来的做法一致。
 *
 *  这里**不发网络**：把改动写回上层草稿（models 池 + active），由面板上的「发布」
 *  一次性把当前整份列表下发 —— 下发永远是整份，不存在只发某一份的路径。
 *
 *  密钥一律不回显：输入框永远从空开始，留空则沿用初值里的真实密钥（GET 返回的是原值），
 *  既避免明文上屏，也不会因为「没重填」把密钥冲成空。 */

const props = defineProps<{
  /** add = 新增一份；edit = 改已有的那一份（可改名） */
  mode: "add" | "edit";
  /** 编辑时为原名；新增时为 null */
  name: string | null;
  /** 表单初值：编辑时是这一份的生效值 */
  initial: LlmProfile;
  /** 当前整份文档快照（在它基础上改模型池后整代发布） */
  baseDoc: LlmConfigDoc;
  /** 已有的模型名（校验重名；编辑时自动排除自己） */
  existingNames: string[];
}>();

const emit = defineEmits<{
  (e: "close"): void;
  (e: "apply", payload: { models: Record<string, LlmProfile>; active: string; note: string }): void;
}>();

/** 协议选项：文案对齐 DSH 的 API 协议清单，只是我们只有这三种端点。 */
const PROTOCOLS = [
  { value: "openai-compatible", label: "OpenAI Chat Completions" },
  { value: "ollama", label: "Ollama" },
  { value: "mock", label: "Mock" },
] as const;

/** DSH 的「内置目录」在我们这里化成三个快捷模板：点一下预填协议 + 端点 + 常用模型。 */
interface Preset {
  key: string;
  labelKey: string;
  nameKey: string;
  provider: LlmProfile["provider"];
  baseUrl: string;
  model: string;
}

const PRESETS: Preset[] = [
  {
    key: "openai",
    labelKey: "settings.models.preset.openai",
    nameKey: "settings.models.preset.openaiName",
    provider: "openai-compatible",
    baseUrl: "https://api.openai.com/v1",
    model: "gpt-4o-mini",
  },
  {
    key: "ollama",
    labelKey: "settings.models.preset.ollama",
    nameKey: "settings.models.preset.ollamaName",
    provider: "ollama",
    baseUrl: "http://127.0.0.1:11434/v1",
    model: "qwen2.5:7b",
  },
  {
    key: "mock",
    labelKey: "settings.models.preset.mock",
    nameKey: "settings.models.preset.mockName",
    provider: "mock",
    baseUrl: "http://mock-llm.local/v1",
    model: "mock-echo",
  },
];

const NAME_MAX = 40;

const name = ref<string>(props.name ?? "");
const enabled = ref<boolean>(props.initial.enabled ?? true);
const provider = ref<LlmProfile["provider"]>(props.initial.provider ?? "openai-compatible");
const baseUrl = ref<string>(props.initial.base_url ?? "");
const model = ref<string>(props.initial.model ?? "");
const apiKey = ref<string>(""); // 从空开始，不回显真实密钥
const temperature = ref<number>(props.initial.temperature ?? 0.2);
const maxTokens = ref<number>(props.initial.max_tokens ?? 1024);
const timeoutS = ref<number>(props.initial.timeout_s ?? 30);
const note = ref<string>("");

const hasExistingKey = computed(() => Boolean((props.initial.api_key ?? "").trim()));

const title = computed(() =>
  props.mode === "add"
    ? t("settings.models.formAdd")
    : t("settings.models.formEdit", { name: props.name ?? "" }),
);

const baseUrlPlaceholder = computed(() => {
  if (provider.value === "ollama") return "http://127.0.0.1:11434/v1";
  if (provider.value === "mock") return "http://mock-llm.local/v1";
  return "https://gateway.example/v1";
});

const modelPlaceholder = computed(() => {
  if (provider.value === "ollama") return "qwen2.5:7b";
  if (provider.value === "mock") return "mock-echo";
  return "gpt-4o-mini";
});

/** 字段级校验（DSH 的做法：错在哪就标在哪）。
 *  空字段不算「错」，只算「还没填」——DSH 的空值给提示、非法值才标红，
 *  一打开就满屏红字反而看不出真正的问题。 */
const nameError = computed(() => {
  const n = name.value.trim();
  if (n.length > NAME_MAX) return t("settings.models.validation.nameTooLong", { max: NAME_MAX });
  const others = props.existingNames.filter((x) => x !== props.name);
  if (n && others.includes(n)) return t("settings.models.validation.nameDuplicate", { name: n });
  return "";
});

const urlError = computed(() => {
  const url = baseUrl.value.trim();
  if (url && !/^https?:\/\//.test(url)) return t("settings.models.validation.baseUrl");
  return "";
});

const canSubmit = computed(
  () =>
    Boolean(name.value.trim()) &&
    Boolean(baseUrl.value.trim()) &&
    Boolean(model.value.trim()) &&
    !nameError.value &&
    !urlError.value,
);

const submitLabel = computed(() =>
  props.mode === "add" ? t("settings.models.create") : t("settings.models.savePublish"),
);

/** 模板名撞上已有模型时自动加序号（「本地 Ollama 2」），否则一进来就卡在重名上。 */
function uniqueName(base: string): string {
  const taken = new Set(props.existingNames.filter(Boolean));
  if (!taken.has(base)) return base;
  for (let i = 2; i < 100; i += 1) {
    const candidate = `${base} ${i}`;
    if (!taken.has(candidate)) return candidate;
  }
  return base;
}

/** 模板是「整套配置」：协议、端点、模型一起换掉，只补名字——与 DSH 选目录里的提供商同义。 */
function applyPreset(p: Preset) {
  provider.value = p.provider;
  baseUrl.value = p.baseUrl;
  model.value = p.model;
  if (!name.value.trim()) name.value = uniqueName(t(p.nameKey));
}

function buildProfile(): LlmProfile {
  const prof: LlmProfile = {
    enabled: enabled.value,
    provider: provider.value,
    base_url: baseUrl.value.trim(),
    model: model.value.trim(),
    temperature: clamp(Number(temperature.value), 0, 2),
    max_tokens: Math.round(clamp(Number(maxTokens.value), 1, 65536)),
    timeout_s: clamp(Number(timeoutS.value), 1, 600),
  };
  const typed = apiKey.value.trim();
  if (typed) prof.api_key = typed;
  else if (hasExistingKey.value) prof.api_key = props.initial.api_key ?? "";
  else prof.api_key = "";
  return prof;
}

function clamp(n: number, lo: number, hi: number): number {
  if (!Number.isFinite(n)) return lo;
  return Math.min(hi, Math.max(lo, n));
}

function submit() {
  if (!canSubmit.value) return;
  const finalName = name.value.trim();
  const models: Record<string, LlmProfile> = { ...(props.baseDoc.models ?? {}) };
  if (props.mode === "edit" && props.name && props.name !== finalName) delete models[props.name];
  models[finalName] = buildProfile();

  // active 跟着走：改名时指向新名字；原来没有 active 就让这一份当默认
  let active = props.baseDoc.active;
  if (props.mode === "edit" && props.baseDoc.active === props.name) active = finalName;
  if (!active || !(active in models)) active = finalName;

  emit("apply", { models, active, note: note.value.trim() });
}

function close() {
  emit("close");
}
</script>

<template>
  <section class="editor" :aria-label="title">
    <header class="ehead">
      <h3 class="etitle">{{ title }}</h3>
      <button class="x" type="button" :aria-label="t('settings.models.close')" :title="t('settings.models.close')" @click="close">
        ×
      </button>
    </header>

    <div class="ebody">
      <div v-if="mode === 'add'" class="presets">
        <span class="presets-label">{{ t("settings.models.presetLabel") }}</span>
        <div class="presets-chips">
          <button v-for="p in PRESETS" :key="p.key" class="chip" type="button" @click="applyPreset(p)">
            {{ t(p.labelKey) }}
          </button>
        </div>
      </div>

      <label class="field">
        <span class="k">{{ t("settings.models.idLabel") }}</span>
        <input
          v-model="name"
          class="ctl mono"
          type="text"
          :maxlength="NAME_MAX"
          :placeholder="t('settings.models.namePlaceholder')"
          autocomplete="off"
          :aria-invalid="Boolean(nameError)"
        />
        <span v-if="nameError" class="err">✕ {{ nameError }}</span>
        <span v-else class="hint">{{ t("settings.models.idHint", { max: NAME_MAX }) }}</span>
      </label>

      <label class="field">
        <span class="k">{{ t("settings.models.fieldBaseUrl") }}</span>
        <input
          v-model="baseUrl"
          class="ctl mono"
          type="text"
          :placeholder="baseUrlPlaceholder"
          :aria-invalid="Boolean(urlError)"
        />
        <span v-if="urlError" class="err">✕ {{ urlError }}</span>
        <span v-else class="hint">{{ t("settings.models.fieldBaseUrlHint") }}</span>
      </label>

      <label class="field">
        <span class="k">{{ t("settings.models.fieldProvider") }}</span>
        <select v-model="provider" class="ctl">
          <option v-for="p in PROTOCOLS" :key="p.value" :value="p.value">{{ p.label }}</option>
        </select>
      </label>

      <label class="field">
        <span class="k">{{ t("settings.models.fieldApiKey") }}</span>
        <input
          v-model="apiKey"
          class="ctl mono"
          type="password"
          autocomplete="new-password"
          :placeholder="hasExistingKey ? '********' : ''"
        />
        <span class="hint">
          <template v-if="hasExistingKey">{{ t("settings.models.keyStored") }}</template>
          <template v-else>{{ t("settings.models.keyOptional") }}</template>
          {{ t("settings.models.fieldApiKeyHint") }}
        </span>
      </label>

      <label class="field">
        <span class="k">{{ t("settings.models.fieldModel") }}</span>
        <input v-model="model" class="ctl mono" type="text" :placeholder="modelPlaceholder" />
      </label>

      <div class="field row-inline">
        <div class="meta">
          <span class="k">{{ t("settings.models.fieldEnabled") }}</span>
          <span class="hint">{{ t("settings.models.fieldEnabledHint") }}</span>
        </div>
        <SpecSwitch
          :checked="enabled"
          :label="t('settings.models.fieldEnabled')"
          @update:checked="enabled = $event"
        />
      </div>

      <details class="advanced">
        <summary>{{ t("settings.models.advanced") }}</summary>
        <div class="advanced-body">
          <div class="grid3">
            <label class="field">
              <span class="k">{{ t("settings.models.fieldTemperature") }}</span>
              <input v-model.number="temperature" class="ctl" type="number" min="0" max="2" step="0.1" />
            </label>
            <label class="field">
              <span class="k">{{ t("settings.models.fieldMaxTokens") }}</span>
              <input v-model.number="maxTokens" class="ctl" type="number" min="1" max="65536" step="1" />
            </label>
            <label class="field">
              <span class="k">{{ t("settings.models.fieldTimeout") }}</span>
              <input v-model.number="timeoutS" class="ctl" type="number" min="1" max="600" step="1" />
            </label>
          </div>
          <p class="hint">{{ t("settings.models.advancedHint") }}</p>
        </div>
      </details>

      <label class="field">
        <span class="k">{{ t("settings.models.noteLabel") }}</span>
        <input v-model="note" class="ctl" type="text" :placeholder="t('settings.models.notePlaceholder')" />
      </label>

      <p v-if="!canSubmit && !nameError && !urlError" class="hint">
        {{ t("settings.models.createHint") }}
      </p>
    </div>

    <footer class="efoot">
      <button class="btn ghost" type="button" @click="close">
        {{ t("settings.models.cancel") }}
      </button>
      <button class="btn primary" type="button" :disabled="!canSubmit" @click="submit">
        {{ submitLabel }}
      </button>
    </footer>
  </section>
</template>

<style scoped>
.editor {
  display: flex;
  flex-direction: column;
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-tile);
  background: var(--bg);
  overflow: hidden;
  animation: editor-in 0.16s ease-out;
}
@keyframes editor-in {
  from {
    opacity: 0;
    transform: translateY(-4px);
  }
  to {
    opacity: 1;
    transform: none;
  }
}
.ehead {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-12);
  padding: var(--sp-12) var(--sp-12) var(--sp-8) var(--sp-16);
}
.etitle {
  margin: 0;
  font-size: var(--fs-body);
  font-weight: 600;
  color: var(--text);
}
.x {
  width: 28px;
  height: 28px;
  border: none;
  border-radius: var(--r-btn);
  background: transparent;
  color: var(--text-secondary);
  font-size: 18px;
  line-height: 1;
  cursor: pointer;
}
.x:hover {
  background: var(--surface-hover-rail);
  color: var(--text);
}
.ebody {
  display: flex;
  flex-direction: column;
  gap: var(--sp-14);
  padding: var(--sp-4) var(--sp-16) var(--sp-16);
}
.presets {
  display: flex;
  flex-direction: column;
  gap: var(--sp-6);
  padding-bottom: var(--sp-12);
  border-bottom: 1px dashed var(--border-subtle);
}
.presets-label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.presets-chips {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-6);
}
.chip {
  height: 28px;
  padding: 0 var(--sp-10);
  border: 1px solid var(--border);
  border-radius: var(--r-pill);
  background: transparent;
  color: var(--text);
  font-size: var(--fs-aux);
  cursor: pointer;
  transition: border-color var(--t-hover), background var(--t-hover);
}
.chip:hover {
  border-color: var(--accent-weak);
  background: var(--surface-selected);
  color: var(--accent-strong);
}
.field {
  display: flex;
  flex-direction: column;
  gap: var(--sp-6);
}
.field.row-inline {
  flex-direction: row;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-16);
}
.field .meta {
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
  min-width: 0;
}
.k {
  font-size: var(--fs-body);
  color: var(--text);
}
.hint {
  font-size: var(--fs-aux);
  line-height: 1.45;
  color: var(--text-muted);
}
.ctl {
  height: 36px;
  padding: 0 var(--sp-10);
  border: 1px solid var(--border-field);
  border-radius: var(--r-field);
  background: var(--bg);
  color: var(--text);
  font: inherit;
  font-size: var(--fs-secondary);
}
.ctl:focus {
  outline: none;
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-weak);
}
.ctl[aria-invalid="true"] {
  border-color: var(--status-danger);
}
.advanced {
  border-top: 1px solid var(--border-subtle);
  padding-top: var(--sp-10);
}
.advanced > summary {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
  cursor: pointer;
  user-select: none;
}
.advanced > summary:hover {
  color: var(--text);
}
.advanced-body {
  display: flex;
  flex-direction: column;
  gap: var(--sp-8);
  padding-top: var(--sp-10);
}
.grid3 {
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--sp-12);
}
.err {
  margin: 0;
  font-size: var(--fs-aux);
  line-height: 1.45;
  color: var(--status-danger);
}
.efoot {
  flex: none;
  display: flex;
  justify-content: flex-end;
  gap: var(--sp-10);
  padding: var(--sp-12) var(--sp-16);
  border-top: 1px solid var(--border-subtle);
  background: var(--surface-hover-rail);
}
.btn {
  height: 34px;
  padding: 0 var(--sp-16);
  border-radius: var(--r-btn);
  font-size: var(--fs-body);
  cursor: pointer;
}
.btn.ghost {
  border: 1px solid var(--border);
  background: transparent;
  color: var(--text);
}
.btn.ghost:hover:not(:disabled) {
  background: var(--surface-hover-rail);
}
.btn.primary {
  border: none;
  background: var(--action-primary);
  color: #fff;
}
.btn.primary:disabled {
  background: var(--action-disabled);
  cursor: default;
}
.btn:disabled {
  opacity: 0.6;
}
.mono {
  font-family: var(--font-mono);
}
@media (max-width: 560px) {
  .grid3 {
    grid-template-columns: 1fr;
  }
}
</style>
