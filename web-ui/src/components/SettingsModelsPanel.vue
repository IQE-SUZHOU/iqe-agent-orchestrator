<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
import { useDialog, useMessage } from "naive-ui";
import Icon from "./ui/Icon.vue";
import ModelProfileCard from "./ModelProfileCard.vue";
import { modelsDraft, type ModelsDraft } from "./modelsDraft";
import { ApiError, api } from "../api/client";
import type {
  LlmConfigDoc,
  LlmConfigResponse,
  LlmGatewayStatus,
  LlmProbeResult,
  LlmProfile,
} from "../api/types";
import { t } from "../i18n";

/** 「模型」分区里的模型配置：可以在服务端配多份 LLM，其中一份是默认。
 *
 *  下发口径：**整份列表一次下发**。增删改都只改草稿（modelsDraft），
 *  点「发布」才把当前所有模型的完整列表（models 池 + active + 派生的 defaults）
 *  整份推给编排层：落库 + 物化 llm/current.json + 逐 mode 推给所有 agent，
 *  用哪份由各消费方自己决定 —— 没有「只发某一份」的路径。
 *
 *  交互照 DeepSeek Harness 的 Models 面板：一行一份模型（名字 + 状态点 + 编辑/删除），
 *  新增与编辑都在列表里就地展开一张卡（ModelProfileCard），同一时刻只开一张；
 *  发布按钮在「已发布 llm-…」标签左边，有未发布改动时才可点。
 *
 *  兼容老文档：只有 defaults 没有 models 时，画一张「默认配置」卡；编辑它就会落成模型池。
 *  agents 覆盖项不归这里管，发布时原样透传，别替别人删配置。 */

const message = useMessage();
const dialog = useDialog();

const config = ref<LlmConfigResponse | null>(null);
const loading = ref(true);
const loadError = ref("");
/** 模型网关现状：这一份的存在理由是「IQE 与 DSH 用的是不是同一代」在这里看得见。 */
const gateway = ref<LlmGatewayStatus | null>(null);
const publishing = ref(false);

const FALLBACK_PROFILE: LlmProfile = {
  enabled: true,
  provider: "openai-compatible",
  base_url: "",
  model: "",
  api_key: "",
  temperature: 0.2,
  max_tokens: 1024,
  timeout_s: 30,
};

const doc = computed<LlmConfigDoc>(() => config.value?.doc ?? { defaults: {} });

function merge(base: LlmProfile | undefined): LlmProfile {
  return { ...FALLBACK_PROFILE, ...(base || {}) };
}

/** 键序无关的稳定串：草稿与已发布内容比较得准（避免只是字段顺序变了就算「有改动」）。 */
function stable(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map(stable).join(",")}]`;
  if (value && typeof value === "object") {
    const obj = value as Record<string, unknown>;
    return `{${Object.keys(obj)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${stable(obj[k])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value ?? null);
}

/* ------------------------------- 草稿 ------------------------------- */
const draft = computed<ModelsDraft>(() => modelsDraft.value ?? { models: {}, active: "", note: "" });

/** 第一次进面板时从「已发布那一代」播种；已经有草稿就保留（切分区回来不丢改动）。 */
function seedDraft() {
  if (modelsDraft.value) return;
  const models = { ...(doc.value.models ?? {}) };
  const names = Object.keys(models);
  const active =
    doc.value.active && names.includes(doc.value.active) ? doc.value.active : (names[0] ?? "");
  modelsDraft.value = { models, active, note: "" };
}

const dirty = computed(() => {
  const published = { models: doc.value.models ?? {}, active: doc.value.active ?? "" };
  const editing = { models: draft.value.models, active: draft.value.active };
  return stable(published) !== stable(editing);
});

const draftDoc = computed<LlmConfigDoc>(() => {
  const next: LlmConfigDoc = {
    defaults: { ...(draft.value.models[draft.value.active] ?? {}) },
    models: draft.value.models,
    active: draft.value.active,
  };
  if (doc.value.agents && Object.keys(doc.value.agents).length) next.agents = doc.value.agents;
  return next;
});

interface Row {
  name: string;
  profile: LlmProfile;
  active: boolean;
  /** 老文档只有 defaults：这张卡是合成的，编辑并发布后就会变成真模型 */
  legacy: boolean;
}

const modelNames = computed(() => Object.keys(draft.value.models));

const rows = computed<Row[]>(() => {
  const models = draft.value.models;
  const names = Object.keys(models);
  if (!names.length) {
    return [{ name: t("settings.models.legacyName"), profile: merge(doc.value.defaults), active: true, legacy: true }];
  }
  const active = draft.value.active && names.includes(draft.value.active) ? draft.value.active : names[0];
  return names.map((n) => ({ name: n, profile: merge(models[n]), active: n === active, legacy: false }));
});

const activeName = computed(() => rows.value.find((r) => r.active)?.name ?? "");

const publishedTag = computed(() => {
  const c = config.value;
  if (!c?.published) return t("settings.models.notPublishedTag");
  return t("settings.models.publishedTag", { version: c.version ?? "" });
});

const canPublish = computed(() => dirty.value && Object.keys(draft.value.models).length > 0);

function summary(profile: LlmProfile): string {
  const model = (profile.model ?? "").trim();
  if (!model) return t("settings.models.summaryEmpty");
  return [profile.provider, model].filter(Boolean).join(" · ");
}

function hasKey(profile: LlmProfile): boolean {
  return Boolean((profile.api_key ?? "").trim());
}

/** 「DSH 那侧现在用哪一代」的一行话。没有消费方也照实说，不装作一切正常。 */
const gatewayLine = computed(() => {
  const g = gateway.value;
  if (!g) return "";
  if (!g.ok) return t("settings.models.gatewayUnpublished");
  const used = (g.consumers ?? []).filter((c) => c.client && c.client !== "anonymous");
  const who = used[0];
  const active = g.active || "—";
  if (!who) return t("settings.models.gatewayNoConsumer", { version: g.version ?? "—", active });
  return t("settings.models.gatewayLine", {
    version: g.version ?? "—",
    active,
    client: who.client,
    model: who.model,
    seen: who.seen_iso ?? "",
  });
});

async function load() {
  loading.value = true;
  loadError.value = "";
  try {
    config.value = await api.llmConfig();
    seedDraft();
    // 网关状态读不到不该把整个面板拖成错误：它只是旁证
    gateway.value = await api.llmGatewayStatus().catch(() => null);
  } catch (e) {
    loadError.value = e instanceof ApiError ? e.message : String(e);
  } finally {
    loading.value = false;
  }
}

/** 发布 = 当前**整份列表**一次下发（没有单份下发的口子）。 */
async function publishDraft() {
  if (publishing.value || !canPublish.value) return;
  const { models, active, note } = draft.value;
  if (!active || !models[active]) {
    message.warning(t("settings.models.keepOne"));
    return;
  }
  publishing.value = true;
  try {
    const next: LlmConfigDoc = { defaults: { ...models[active] }, models, active };
    if (doc.value.agents && Object.keys(doc.value.agents).length) next.agents = doc.value.agents;
    const res = await api.llmPublish({
      doc: next,
      note: note.trim() || `settings models: publish ${Object.keys(models).length} models`,
    });
    modelsDraft.value = null;
    if (res.noop) message.info(t("settings.models.saveNoop"));
    else message.success(t("settings.models.saved", { version: res.version }));
    await load();
  } catch (e) {
    const msg = e instanceof ApiError ? e.message : String(e);
    message.error(t("settings.models.saveFailed", { msg }));
  } finally {
    publishing.value = false;
  }
}

/* ------------------------------- 连通性探针 ------------------------------- */
/** 探的是**当前草稿**（含还没发布的改动），不是已发布那一代：正在改的东西才是要验的东西。
 *  探针在服务端只读——不落库、不换指针、不推总线，所以按多少次都不会多出一个世代。 */
const probing = ref(false);
const probeResult = ref<LlmProbeResult | null>(null);

/** 草稿一改，上一次探测就对不上眼前这份配置了：清掉，不许把旧结论当新的看。 */
watch(draftDoc, () => {
  probeResult.value = null;
});

function probeLevelLabel(level: string): string {
  if (level === "fail") return t("settings.models.probeLevelFail");
  if (level === "warn") return t("settings.models.probeLevelWarn");
  return t("settings.models.probeLevelOk");
}

const probeSummary = computed(() => {
  const r = probeResult.value;
  if (!r) return "";
  return t("settings.models.probeSummary", {
    n: r.probed,
    ok: r.summary.ok,
    warn: r.summary.warn,
    fail: r.summary.fail,
  });
});

const probeWorst = computed(() => {
  const s = probeResult.value?.summary;
  if (!s) return "ok";
  if (s.fail > 0) return "fail";
  if (s.warn > 0) return "warn";
  return "ok";
});

/** 结果上标个时间：草稿一改结果就被清空，所以这里的旧时间只可能来自「同一份草稿」。 */
const probeWhen = computed(() => {
  const raw = probeResult.value?.checked_at;
  if (!raw) return "";
  const d = new Date(raw);
  return Number.isNaN(d.getTime()) ? "" : d.toLocaleString();
});

async function probeDraft() {
  if (probing.value) return;
  probing.value = true;
  probeResult.value = null;
  try {
    const res = await api.llmProbe({ doc: draftDoc.value, deep: true });
    probeResult.value = res;
    const s = res.summary;
    if (s.fail > 0) message.error(t("settings.models.probeHasFail", { n: s.fail }));
    else if (s.warn > 0 || res.doc_errors.length > 0) message.warning(t("settings.models.probeHasWarn", { n: s.warn }));
    else message.success(t("settings.models.probeAllOk", { n: s.ok }));
  } catch (e) {
    const msg = e instanceof ApiError ? e.message : String(e);
    message.error(t("settings.models.probeFailed", { msg }));
  } finally {
    probing.value = false;
  }
}

function discardDraft() {
  if (publishing.value) return;
  modelsDraft.value = null;
  seedDraft();
}

/* ------------------------ 新增 / 编辑（就地展开一张卡） ------------------------ */
const editing = ref<{ mode: "add" | "edit"; name: string | null } | null>(null);
const editInitial = ref<LlmProfile>(FALLBACK_PROFILE);

function isEditing(row: Row): boolean {
  return !row.legacy && editing.value?.mode === "edit" && editing.value.name === row.name;
}

function openAdd() {
  // 新增从空白开始（对齐 DSH 的创建卡）：不克隆当前默认，免得端点和模型被悄悄带进来
  editInitial.value = { ...FALLBACK_PROFILE };
  editing.value = { mode: "add", name: null };
}

function openEdit(row: Row) {
  // 老文档只有 defaults：编辑它就是新增第一份模型，发布后落成模型池
  if (row.legacy) {
    editInitial.value = row.profile;
    editing.value = { mode: "add", name: null };
    return;
  }
  if (isEditing(row)) {
    editing.value = null;
    return;
  }
  editInitial.value = row.profile;
  editing.value = { mode: "edit", name: row.name };
}

/** 卡片只改草稿，不发网络；真正下发留到「发布」。 */
function onCardApply(payload: { models: Record<string, LlmProfile>; active: string; note: string }) {
  modelsDraft.value = { models: payload.models, active: payload.active, note: payload.note };
  editing.value = null;
  message.info(t("settings.models.staged"));
}

/* ------------------------------- 默认与删除 ------------------------------- */
function setActive(row: Row) {
  if (row.active || row.legacy) return;
  modelsDraft.value = { ...draft.value, active: row.name };
}

function confirmDelete(row: Row) {
  if (row.legacy) return;
  if (rows.value.length <= 1) {
    message.warning(t("settings.models.keepOne"));
    return;
  }
  dialog.warning({
    title: t("settings.models.deleteTitle"),
    content: t("settings.models.deleteBody", { name: row.name }),
    positiveText: t("settings.models.deleteOk"),
    negativeText: t("settings.models.deleteCancel"),
    onPositiveClick: () => deleteModel(row),
  });
}

function deleteModel(row: Row) {
  const models = { ...draft.value.models };
  delete models[row.name];
  const rest = Object.keys(models);
  const active =
    row.active || draft.value.active === row.name ? (rest[0] ?? "") : draft.value.active;
  modelsDraft.value = { ...draft.value, models, active };
  if (editing.value?.mode === "edit" && editing.value.name === row.name) editing.value = null;
}

onMounted(load);
</script>

<template>
  <section class="models">
    <div class="head">
      <p class="intro">{{ t("settings.models.intro") }}</p>
      <div class="tags">
        <span v-if="dirty" class="dirty">{{ t("settings.models.dirty") }}</span>
        <button v-if="dirty" class="discard" type="button" :disabled="publishing" @click="discardDraft">
          {{ t("settings.models.discard") }}
        </button>
        <button
          class="probe"
          type="button"
          :title="t('settings.models.probeHint')"
          :disabled="probing || publishing || !rows.length"
          @click="probeDraft"
        >
          {{ probing ? t("settings.models.probing") : t("settings.models.probeNow") }}
        </button>
        <button class="publish" type="button" :disabled="!canPublish || publishing" @click="publishDraft">
          {{ publishing ? t("settings.models.publishing") : t("settings.models.publishNow") }}
        </button>
        <span v-if="config?.degraded" class="pubtag warn">{{ t("settings.models.degradedTag") }}</span>
        <span class="pubtag" :data-on="config?.published === true">{{ publishedTag }}</span>
      </div>
    </div>

    <p v-if="loading" class="hint">{{ t("settings.models.loading") }}</p>
    <p v-else-if="loadError" class="err">✕ {{ t("settings.models.loadFailed", { msg: loadError }) }}</p>

    <template v-else>
      <p v-if="config?.published !== true" class="notice">{{ t("settings.models.notPublishedHint") }}</p>
      <p v-else-if="rows.length" class="notice">
        {{ t("settings.models.countHint", { n: rows.length, name: activeName }) }}
      </p>

      <p v-if="gatewayLine" class="hint">{{ gatewayLine }}</p>

      <div v-if="probeResult" class="probe-box" :data-worst="probeWorst">
        <p class="probe-sum">
          {{ probeSummary }}
          <span v-if="probeWhen" class="probe-when">{{ probeWhen }}</span>
        </p>
        <p v-for="d in probeResult.doc_errors" :key="d" class="probe-doc">
          {{ t("settings.models.probeDocError", { msg: d }) }}
        </p>
        <ul class="probe-list">
          <li v-for="p in probeResult.results" :key="p.name" class="probe-row" :data-level="p.level">
            <span class="lvl">{{ probeLevelLabel(p.level) }}</span>
            <b class="who">{{ p.name }}</b>
            <span v-if="p.stage" class="stage">{{ p.stage }}</span>
            <span class="why">{{ p.reason }}</span>
            <span v-if="p.latency_ms !== null" class="ms">{{ p.latency_ms }} ms</span>
          </li>
        </ul>
        <p class="probe-note">{{ probeResult.note }}</p>
      </div>

      <ul class="cards">
        <li v-for="r in rows" :key="r.name" class="row">
          <div class="card" :data-open="isEditing(r)">
            <div class="info">
              <div class="line1">
                <span class="name">{{ r.name }}</span>
                <span v-if="r.active" class="badge on">{{ t("settings.models.activeBadge") }}</span>
                <span
                  class="dot"
                  :data-on="r.active && config?.published === true && r.profile.enabled !== false"
                  :title="r.profile.enabled !== false ? t('settings.models.enabled') : t('settings.models.disabled')"
                />
                <span
                  class="keydot"
                  :data-on="hasKey(r.profile)"
                  :title="hasKey(r.profile) ? t('settings.models.keyStored') : t('settings.models.keyMissing')"
                  :aria-label="hasKey(r.profile) ? t('settings.models.keyStored') : t('settings.models.keyMissing')"
                  role="img"
                />
              </div>
              <div class="sub mono">{{ summary(r.profile) }}</div>
              <div v-if="r.profile.base_url" class="url mono">{{ r.profile.base_url }}</div>
            </div>
            <div class="ops">
              <button v-if="!r.active && !r.legacy" class="btn" type="button" @click="setActive(r)">
                {{ t("settings.models.activate") }}
              </button>
              <button class="btn" type="button" @click="openEdit(r)">
                {{ isEditing(r) ? t("settings.models.editCancel") : t("settings.models.edit") }}
              </button>
              <button v-if="!r.legacy" class="btn danger" type="button" @click="confirmDelete(r)">
                {{ t("settings.models.delete") }}
              </button>
            </div>
          </div>
          <ModelProfileCard
            v-if="isEditing(r)"
            :key="`edit:${r.name}`"
            mode="edit"
            :name="r.name"
            :initial="editInitial"
            :base-doc="draftDoc"
            :existing-names="modelNames"
            @close="editing = null"
            @apply="onCardApply"
          />
        </li>
      </ul>

      <div class="addwrap">
        <ModelProfileCard
          v-if="editing?.mode === 'add'"
          key="add"
          mode="add"
          :name="null"
          :initial="editInitial"
          :base-doc="draftDoc"
          :existing-names="modelNames"
          @close="editing = null"
          @apply="onCardApply"
        />
        <button v-else class="add" type="button" @click="openAdd">
          <Icon name="plus" :size="16" />
          <span>{{ t("settings.models.addModel") }}</span>
        </button>
      </div>
    </template>
  </section>
</template>

<style scoped>
.models {
  padding: var(--sp-16) 0 var(--sp-8);
}
.head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-16);
  margin-bottom: var(--sp-14);
}
.intro {
  margin: 0;
  font-size: var(--fs-aux);
  line-height: 1.5;
  color: var(--text-muted);
  max-width: 60ch;
}
.tags {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--sp-6);
}
.dirty {
  flex: none;
  font-size: var(--fs-min);
  color: var(--status-orange);
  padding: 2px var(--sp-8);
  border: 1px solid color-mix(in srgb, var(--status-orange) 40%, transparent);
  border-radius: var(--r-pill);
  white-space: nowrap;
}
.publish {
  flex: none;
  height: 28px;
  padding: 0 var(--sp-12);
  border: none;
  border-radius: var(--r-btn);
  background: var(--action-primary);
  color: #fff;
  font-size: var(--fs-aux);
  cursor: pointer;
  transition: opacity var(--t-hover);
}
.publish:hover:not(:disabled) {
  opacity: 0.9;
}
.publish:disabled {
  background: var(--action-disabled);
  cursor: default;
}
.discard {
  flex: none;
  height: 28px;
  padding: 0 var(--sp-8);
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  background: transparent;
  color: var(--text-muted);
  font-size: var(--fs-aux);
  cursor: pointer;
}
.discard:hover:not(:disabled) {
  color: var(--text);
  background: var(--surface-hover-rail);
}
.discard:disabled {
  opacity: 0.5;
  cursor: default;
}
.pubtag {
  flex: none;
  font-size: var(--fs-min);
  color: var(--text-muted);
  padding: 2px var(--sp-8);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-pill);
  white-space: nowrap;
}
.pubtag[data-on="true"] {
  color: var(--accent-strong);
  border-color: var(--accent-weak);
  background: var(--surface-selected);
}
.pubtag.warn {
  color: var(--status-orange);
  border-color: color-mix(in srgb, var(--status-orange) 40%, transparent);
}
.notice {
  margin: 0 0 var(--sp-12);
  font-size: var(--fs-aux);
  line-height: 1.5;
  color: var(--text-muted);
}
.cards {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-10);
}
.row {
  display: flex;
  flex-direction: column;
  gap: var(--sp-8);
}
.card {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-16);
  padding: var(--sp-14) var(--sp-16);
  border: 1px solid var(--border);
  border-radius: var(--r-tile);
  background: var(--bg);
  transition: border-color var(--t-hover);
}
.card:hover {
  border-color: var(--text-faint);
}
.card[data-open="true"] {
  border-color: var(--accent-weak);
}
.info {
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.line1 {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  min-width: 0;
}
.name {
  font-size: var(--fs-body);
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.badge {
  flex: none;
  font-size: var(--fs-min);
  color: var(--text-muted);
  padding: 1px var(--sp-6);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-btn);
}
.badge.on {
  color: var(--accent-strong);
  border-color: var(--accent-weak);
  background: var(--surface-selected);
}
.dot {
  width: 8px;
  height: 8px;
  border-radius: var(--r-pill);
  background: var(--text-faint);
  flex: none;
}
.dot[data-on="true"] {
  background: var(--status-green);
}
/* 密钥状态点：实心绿 = 已配置，空心红 = 缺失（与「启用」点的语义分开） */
.keydot {
  width: 7px;
  height: 7px;
  border-radius: var(--r-pill);
  border: 1px solid var(--status-danger);
  background: transparent;
  flex: none;
}
.keydot[data-on="true"] {
  border-color: var(--status-green);
  background: var(--status-green);
}
.sub {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.url {
  font-size: var(--fs-min);
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.ops {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--sp-6);
}
.btn {
  height: 32px;
  padding: 0 var(--sp-12);
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  background: transparent;
  color: var(--text);
  font-size: var(--fs-secondary);
  cursor: pointer;
  transition: background var(--t-hover), border-color var(--t-hover);
}
.btn:hover:not(:disabled) {
  background: var(--surface-hover-rail);
}
.btn:disabled {
  opacity: 0.5;
  cursor: default;
}
.btn.danger {
  border-color: transparent;
  color: var(--status-danger);
}
.btn.danger:hover {
  background: color-mix(in srgb, var(--status-danger) 10%, transparent);
}
.addwrap {
  margin-top: var(--sp-12);
}
.add {
  width: 100%;
  height: 48px;
  display: flex;
  align-items: center;
  justify-content: center;
  gap: var(--sp-8);
  border: 1px dashed var(--border);
  border-radius: var(--r-tile);
  background: transparent;
  color: var(--text);
  font-size: var(--fs-body);
  cursor: pointer;
  transition: border-color var(--t-hover), background var(--t-hover);
}
.add:hover {
  border-color: var(--text-faint);
  background: var(--surface-hover-rail);
}
.hint {
  margin: var(--sp-8) 0 0;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.err {
  margin: 0;
  font-size: var(--fs-aux);
  color: var(--status-danger);
}
.mono {
  font-family: var(--font-mono);
}
/* 连通性探针：按钮在「发布」左边，结果紧贴模型列表上方——离要改的东西近一点。 */
.probe {
  flex: none;
  height: 28px;
  padding: 0 var(--sp-12);
  border: 1px solid var(--accent-weak);
  border-radius: var(--r-btn);
  background: var(--surface-selected);
  color: var(--accent-strong);
  font-size: var(--fs-aux);
  cursor: pointer;
  transition: background var(--t-hover);
}
.probe:hover:not(:disabled) {
  background: var(--surface-hover-rail);
}
.probe:disabled {
  opacity: 0.5;
  cursor: default;
}
.probe-box {
  margin: var(--sp-12) 0 0;
  padding: var(--sp-10) var(--sp-12);
  border: 1px solid var(--border-subtle);
  border-left: 3px solid var(--status-green);
  border-radius: var(--r-tile);
  background: var(--surface-hover-rail);
}
.probe-box[data-worst="warn"] {
  border-left-color: var(--status-orange);
}
.probe-box[data-worst="fail"] {
  border-left-color: var(--status-danger);
}
.probe-sum {
  margin: 0;
  font-size: var(--fs-aux);
  color: var(--text);
}
.probe-when {
  margin-left: var(--sp-8);
  font-size: var(--fs-min);
  color: var(--text-faint);
}
.probe-doc {
  margin: var(--sp-6) 0 0;
  font-size: var(--fs-aux);
  color: var(--status-orange);
}
.probe-list {
  list-style: none;
  margin: var(--sp-8) 0 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-6);
}
.probe-row {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: var(--sp-8);
  font-size: var(--fs-aux);
}
.probe-row .lvl {
  font-size: var(--fs-min);
  padding: 1px var(--sp-6);
  border-radius: var(--r-pill);
  border: 1px solid var(--border-subtle);
  color: var(--status-green);
}
.probe-row[data-level="warn"] .lvl {
  color: var(--status-orange);
  border-color: color-mix(in srgb, var(--status-orange) 40%, transparent);
}
.probe-row[data-level="fail"] .lvl {
  color: var(--status-danger);
  border-color: color-mix(in srgb, var(--status-danger) 40%, transparent);
}
.probe-row .who {
  color: var(--text);
}
.probe-row .stage {
  font-size: var(--fs-min);
  color: var(--text-faint);
}
.probe-row .why {
  flex: 1 1 40ch;
  color: var(--text-muted);
  line-height: 1.5;
}
.probe-row .ms {
  font-family: var(--font-mono);
  font-size: var(--fs-min);
  color: var(--text-faint);
}
.probe-note {
  margin: var(--sp-8) 0 0;
  font-size: var(--fs-min);
  color: var(--text-faint);
}
@media (max-width: 680px) {
  .card {
    flex-direction: column;
    align-items: stretch;
    gap: var(--sp-10);
  }
  .ops {
    justify-content: flex-end;
    flex-wrap: wrap;
  }
  .head {
    flex-direction: column;
    align-items: flex-start;
  }
}
</style>
