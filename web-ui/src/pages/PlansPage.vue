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
    return "（无法序列化）";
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
        title="计划"
        subtitle="Workflow 注册表（规则命中）与已封存计划（实际执行过的编排）"
        hint="数据来自 GET /api/workflows 与 /api/plans"
      >
        <template #actions>
          <label class="auto">
            <span>自动刷新</span>
            <SpecSwitch
              :checked="auto"
              label="自动刷新计划列表"
              @update:checked="onAutoChange"
            />
          </label>
          <button type="button" class="btn-icon" aria-label="刷新" @click="load">
            <Icon name="refresh" :size="18" />
          </button>
        </template>
      </PageHeader>
    </template>

    <SectionHeader title="Workflow 注册表" :count="workflows.length" />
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
          <span v-if="!w.enabled" class="pill">已停用</span>
        </template>
        <template #control>
          <span class="tnum muted">P{{ w.priority }}</span>
        </template>
      </ListItem>
    </div>
    <EmptyState v-if="!workflows.length" title="注册表里没有启用的 Workflow" :hint="`注册目录：${registryDir}`" />
    <p v-else class="note">注册目录 <span class="mono">{{ registryDir }}</span></p>

    <SectionHeader title="已封存计划" :count="plans.length" />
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
          <span class="tnum muted">{{ p.steps?.length ?? 0 }} 步</span>
        </template>
      </ListItem>
    </div>
    <EmptyState v-if="!plans.length" title="还没有封存过计划" />

    <SectionHeader title="模式权威（stage → 合法 mode）" />
    <div class="kv">
      <div v-for="row in ruleRows" :key="row.stage" class="kv-row">
        <span class="k">{{ row.stage }}</span>
        <span class="v">{{ row.modes }}</span>
      </div>
    </div>

    <details class="fold expand">
      <summary>
        <Icon name="layers" :size="18" />
        路径矩阵 path_matrix（计划校验依据）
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
