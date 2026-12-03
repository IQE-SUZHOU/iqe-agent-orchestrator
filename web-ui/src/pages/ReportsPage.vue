<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useMessage } from "naive-ui";
import Icon from "../components/ui/Icon.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import TabsBar from "../components/ui/TabsBar.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import ListItem from "../components/ui/ListItem.vue";
import { ApiError, api } from "../api/client";
import type { DailyReport } from "../api/types";
import { fmtTime, textOf } from "../utils/format";
import { renderMarkdown } from "../utils/markdown";
import { t } from "../i18n";

/** A 型长文页（规范 §4.1 §5.10）：日报正文按 Markdown 排版，数据按键值行。 */
const message = useMessage();
// 标签文案存键，切语言时重算
const TABS = computed(() => [
  { key: "md", label: t("reports.tabBody") },
  { key: "data", label: t("reports.tabData") },
]);
const tab = ref("md");

function todayStr(): string {
  const d = new Date();
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

const day = ref(todayStr());
const report = ref<DailyReport | null>(null);
const loading = ref(false);
const generating = ref(false);
const missing = ref<string | null>(null);

const bodyHtml = computed(() => renderMarkdown(report.value?.report_md));
const metricRows = computed(() =>
  Object.entries(report.value?.metrics ?? {}).map(([k, v]) => ({
    k,
    v: Array.isArray(v) ? t("reports.metricCount", { n: v.length }) : textOf(v, 80),
  })),
);

async function load() {
  loading.value = true;
  missing.value = null;
  try {
    report.value = await api.dailyReport(day.value);
  } catch (e) {
    report.value = null;
    if (e instanceof ApiError && e.status === 404) {
      missing.value = day.value;
    } else {
      message.error((e as Error).message);
    }
  } finally {
    loading.value = false;
  }
}

function shiftDay(delta: number) {
  const [y, m, d] = day.value.split("-").map(Number);
  const dt = new Date(y, m - 1, d + delta);
  const pad = (n: number) => String(n).padStart(2, "0");
  day.value = `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}`;
  void load();
}

async function generate() {
  if (generating.value) return;
  generating.value = true;
  try {
    const res = await api.triggerDaily(day.value);
    message.success(t("reports.generatedOk", { day: day.value, status: res.status ?? "ok" }));
    await load();
  } catch (e) {
    message.error(t("reports.generateFailed", { msg: (e as Error).message }));
  } finally {
    generating.value = false;
  }
}

onMounted(load);
</script>

<template>
  <PageLayout type="A">
    <template #head>
      <div class="head-row">
        <h1 class="title">{{ t("reports.title") }}</h1>
        <div class="controls">
          <button type="button" class="btn-icon" :aria-label="t('reports.prevDay')" @click="shiftDay(-1)">
            <Icon name="chevronRight" :size="18" class="flip" />
          </button>
          <input v-model="day" class="input tnum" type="date" :aria-label="t('reports.dateLabel')" @change="load" />
          <button type="button" class="btn-icon" :aria-label="t('reports.nextDay')" @click="shiftDay(1)">
            <Icon name="chevronRight" :size="18" />
          </button>
          <button
            type="button"
            class="btn-secondary"
            :disabled="generating"
            @click="generate"
          >
            {{ generating ? t("reports.generating") : t("reports.generateDay") }}
          </button>
        </div>
      </div>
      <TabsBar v-model:active="tab" :items="TABS" />
    </template>

    <div v-if="loading" class="loading" aria-live="polite">
      <div class="skeleton line-80" />
      <div class="skeleton line-full" />
      <div class="skeleton line-full" />
      <div class="skeleton line-60" />
    </div>

    <EmptyState
      v-else-if="missing"
      :title="t('reports.missingTitle', { day: missing })"
      :hint="t('reports.missingHint')"
    >
      <template #action>
        <button type="button" class="btn-secondary" :disabled="generating" @click="generate">
          {{ t("reports.generateFor", { day: missing }) }}
        </button>
      </template>
    </EmptyState>

    <template v-else-if="report">
      <p class="meta tnum">
        {{ t("reports.metaLine", { day: report.day, time: fmtTime(report.published_at) }) }}
      </p>

      <div v-if="tab === 'md'" class="md-body" v-html="bodyHtml" />

      <template v-else>
        <div class="kv">
          <div v-for="row in metricRows" :key="row.k" class="kv-row">
            <span class="k">{{ row.k }}</span>
            <span class="v">{{ row.v }}</span>
          </div>
        </div>

        <p v-if="report.subtasks.length" class="sub">{{ t("reports.subtasksTitle") }}</p>
        <div class="list">
          <ListItem
            v-for="cid in report.subtasks"
            :key="cid"
            :to="`/subtasks/${cid}`"
            icon="flask"
            :title="cid"
            :description="t('reports.subtaskDesc')"
          />
        </div>
        <EmptyState v-if="!report.subtasks.length" :title="t('reports.noSubtasks')" />
      </template>
    </template>
  </PageLayout>
</template>

<style scoped>
.head-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-16);
  min-height: 40px;
}
.title {
  font-size: var(--fs-row);
  font-weight: 600;
  color: var(--text);
}
.controls {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
}
.controls .input {
  width: 150px;
}
.flip {
  transform: rotate(180deg);
}

.meta {
  margin-top: var(--sp-16);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.sub {
  margin-top: var(--sp-26);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

.loading {
  display: flex;
  flex-direction: column;
  gap: var(--sp-14);
  padding-top: var(--sp-26);
}
.line-80 {
  height: 22px;
  width: 40%;
}
.line-full {
  height: 14px;
  width: 100%;
}
.line-60 {
  height: 14px;
  width: 60%;
}
</style>
