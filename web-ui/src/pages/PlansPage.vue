<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useMessage } from "naive-ui";
import Icon from "../components/ui/Icon.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";
import ListItem from "../components/ui/ListItem.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import SpecSwitch from "../components/ui/SpecSwitch.vue";
import { api } from "../api/client";
import type { PlanRow, Workflow } from "../api/types";
import { fmtTime, stepChainSummary, textOf } from "../utils/format";
import { t } from "../i18n";

/** B 型功能页（规范 §4.2）：计划 = 注册表（规则） + 已封存计划（结果）。 */
const message = useMessage();

const workflows = ref<Workflow[]>([]);
const registryDir = ref("");
const modeRules = ref<Record<string, string[]>>({});
const pathMatrix = ref<unknown>(null);
const plans = ref<PlanRow[]>([]);
const loading = ref(false);
const auto = ref(false);

let timer: number | undefined;

async function load() {
  loading.value = true;
  try {
    const [w, p] = await Promise.all([api.workflows(), api.plans(60)]);
    workflows.value = w.items;
    registryDir.value = w.registry_dir;
    modeRules.value = w.mode_rules;
    pathMatrix.value = w.path_matrix;
    plans.value = p.items;
  } catch (e) {
    message.error((e as Error).message);
  } finally {
    loading.value = false;
  }
}

const ruleRows = computed(() =>
  Object.entries(modeRules.value).map(([stage, modes]) => ({
    stage,
    modes: modes.join(" · "),
  })),
);

const matrixText = computed(() => {
  try {
    return JSON.stringify(pathMatrix.value ?? {}, null, 2);
  } catch {
    return t("plans.unserializable");
  }
});

function startAuto() {
  stopAuto();
  timer = window.setInterval(() => {
    if (document.hidden) return;
    void load();
  }, 6000);
}
function stopAuto() {
  if (timer !== undefined) {
    window.clearInterval(timer);
    timer = undefined;
  }
}
function onAutoChange(on: boolean) {
  auto.value = on;
  if (on) void startAuto();
  else stopAuto();
}

onMounted(() => {
  void load();
});
onBeforeUnmount(stopAuto);
</script>

<template>
  <PageLayout type="B">
    <template #head>
      <PageHeader
        :title="t('plans.title')"
        :subtitle="t('plans.subtitle')"
        :hint="t('plans.hint')"
      >
        <template #actions>
          <label class="auto">
            <span>{{ t("common.autoRefresh") }}</span>
            <SpecSwitch
              :checked="auto"
              :label="t('plans.autoRefreshLabel')"
              @update:checked="onAutoChange"
            />
          </label>
          <button type="button" class="btn-icon" :aria-label="t('common.refresh')" @click="load">
            <Icon name="refresh" :size="18" />
          </button>
        </template>
      </PageHeader>
    </template>

    <SectionHeader :title="t('plans.registry')" :count="workflows.length" />
    <div class="list">
      <ListItem
        v-for="w in workflows"
        :key="w.key"
        icon="plans"
        tone="neutral"
        :title="w.key"
        :description="`${stepChainSummary(w.steps)} · ${textOf(w.match, 90)} · v${w.version ?? 1}`"
      >
        <template #badge>
          <span v-if="!w.enabled" class="pill">{{ t("common.disabled") }}</span>
        </template>
        <template #control>
          <span class="tnum muted">P{{ w.priority }}</span>
        </template>
      </ListItem>
    </div>
    <EmptyState
      v-if="!workflows.length"
      :title="t('plans.registryEmpty')"
      :hint="t('plans.registryDirHint', { dir: registryDir })"
    />
    <p v-else class="note">{{ t("plans.registryDirLabel") }} <span class="mono">{{ registryDir }}</span></p>

    <SectionHeader :title="t('plans.sealed')" :count="plans.length" />
    <div class="list">
      <ListItem
        v-for="p in plans"
        :key="p.plan_id"
        :to="p.subtask_id ? `/subtasks/${p.subtask_id}` : undefined"
        icon="file"
        :tone="p.degraded ? 'warning' : 'neutral'"
        :title="p.plan_id"
        :description="`${p.subtask_id ?? '-'} · ${p.source} · ${stepChainSummary(p.steps)} · ${fmtTime(p.created_at, 'md')}`"
      >
        <template #badge>
          <span v-if="p.degraded" class="pill">degraded</span>
        </template>
        <template #control>
          <span class="tnum muted">{{ t("plans.steps", { n: p.steps?.length ?? 0 }) }}</span>
        </template>
      </ListItem>
    </div>
    <EmptyState v-if="!plans.length" :title="t('plans.plansEmpty')" />

    <SectionHeader :title="t('plans.modeAuthority')" />
    <div class="kv">
      <div v-for="row in ruleRows" :key="row.stage" class="kv-row">
        <span class="k">{{ row.stage }}</span>
        <span class="v">{{ row.modes }}</span>
      </div>
    </div>

    <details class="fold expand">
      <summary>
        <Icon name="layers" :size="18" />
        {{ t("plans.matrix") }}
      </summary>
      <div class="fold-body">
        <pre class="code">{{ matrixText }}</pre>
      </div>
    </details>
  </PageLayout>
</template>

<style scoped>
.auto {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-8);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.muted {
  color: var(--text-muted);
  font-size: var(--fs-aux);
}
.note {
  margin-top: var(--sp-14);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.expand {
  margin-top: var(--sp-40);
}
.code {
  margin: 0;
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  padding: var(--sp-14) var(--sp-16);
  font-family: var(--font-mono);
  font-size: var(--fs-secondary);
  line-height: 1.5;
  color: var(--text);
  white-space: pre-wrap;
  overflow-x: auto;
  background: var(--bg);
}
</style>
