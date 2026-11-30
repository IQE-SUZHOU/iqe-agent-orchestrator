<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useMessage } from "naive-ui";
import Icon from "../components/ui/Icon.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";
import ListItem from "../components/ui/ListItem.vue";
import StatusTag from "../components/ui/StatusTag.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import { api } from "../api/client";
import type { Scan } from "../api/types";
import { fmtTime, statusTone, textOf } from "../utils/format";

/** B 型功能列表页（规范 §4.2 §5.2–§5.8 §8.2）：巡检。
 *  页内唯一黑色主按钮 = 立即扫描（§8.2 #4）；触发表单只用留白分组。 */
const message = useMessage();

const SCAN_LIMIT = 20;
const LOOKBACKS = ["15m", "1h", "6h", "24h"];

type TileTone = "neutral" | "accent" | "success" | "warning" | "danger";
/** 状态点色归 StatusTag（§2.1）；图标块只取 §5.5 的五档 tone。 */
function tileTone(v: string | null | undefined): TileTone {
  const t = statusTone(v);
  if (t === "running") return "accent";
  if (t === "muted") return "neutral";
  return t;
}

const scenarios = ref<string[]>([]);
const agentScenarios = ref<Record<string, string[]>>({});
const scenario = ref("");
const lookback = ref("24h");
const jobsFilter = ref("");

const scans = ref<Scan[]>([]);
const loading = ref(false);
const running = ref(false);
const error = ref<string | null>(null);

const stageRows = computed(() =>
  Object.entries(agentScenarios.value).map(([stage, list]) => ({
    stage,
    scenarios: (list ?? []).join(" · ") || "-",
  })),
);

function scanDesc(s: Scan): string {
  return [s.scenario, s.status, fmtTime(s.started_at, "md"), textOf(s.counts)].join(" · ");
}

/** 逗号分隔 → jobs_filter 数组；空输入表示不过滤。 */
function jobsOf(): string[] {
  return jobsFilter.value
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

let seq = 0;
async function loadScans(): Promise<void> {
  const mine = ++seq;
  loading.value = true;
  try {
    const res = await api.scans(SCAN_LIMIT);
    if (mine !== seq) return;
    scans.value = res.items;
    error.value = null;
  } catch (e) {
    if (mine !== seq) return;
    error.value = (e as Error).message;
    message.error(error.value);
  } finally {
    if (mine === seq) loading.value = false;
  }
}

async function loadScenarios(): Promise<void> {
  try {
    const info = await api.scenarios();
    scenarios.value = info.feed_scenarios ?? [];
    agentScenarios.value = info.agent_scenarios ?? {};
    if (!scenario.value) scenario.value = scenarios.value[0] ?? "";
  } catch (e) {
    message.error((e as Error).message);
  }
}

function pickScenario(name: string) {
  scenario.value = name;
}

function pickLookback(v: string) {
  lookback.value = v;
}

function refreshNow() {
  void Promise.all([loadScans(), loadScenarios()]);
}

async function runScanNow() {
  if (running.value) return;
  running.value = true;
  const jobs = jobsOf();
  try {
    const r = await api.runScan({
      scenario: scenario.value || undefined,
      lookback: lookback.value,
      jobs_filter: jobs.length ? jobs : undefined,
      wait: true,
    });
    message.success(`扫描 ${r.scan_id} · ${r.status} · ${textOf(r.counts)}`);
    await loadScans(); // 只刷新台账（本页不取 totals）
  } catch (e) {
    message.error((e as Error).message);
  } finally {
    running.value = false;
  }
}

onMounted(() => {
  void Promise.all([loadScans(), loadScenarios()]);
});
onBeforeUnmount(() => {
  seq += 1; // 卸载后丢弃在途响应
});
</script>

<template>
  <PageLayout type="B">
    <template #head>
      <PageHeader
        title="巡检"
        subtitle="触发一轮 Monitor 扫描，并查看扫描台账"
        hint="POST /api/scan 会写入 cases 与 scans"
      >
        <template #actions>
          <button type="button" class="btn-icon" aria-label="刷新扫描台账" @click="refreshNow">
            <Icon name="refresh" :size="20" />
          </button>
          <button
            type="button"
            class="btn-primary"
            :disabled="running"
            @click="runScanNow"
          >
            {{ running ? "扫描中…" : "立即扫描" }}
          </button>
        </template>
      </PageHeader>
    </template>

    <p v-if="error" class="err">读取失败：{{ error }}</p>
    <p v-if="error" class="err-hint">已保留上一次读取结果，可稍后重试。</p>

    <SectionHeader title="触发" />
    <div class="form">
      <div class="field">
        <span class="field-label">场景</span>
        <div class="chips" role="group" aria-label="扫描场景">
          <button
            v-for="s in scenarios"
            :key="s"
            type="button"
            class="chip"
            :aria-pressed="scenario === s"
            @click="pickScenario(s)"
          >
            {{ s }}
          </button>
          <span v-if="!scenarios.length" class="field-note">场景列表未取到</span>
        </div>
      </div>

      <div class="field">
        <span class="field-label">回溯窗口</span>
        <div class="chips" role="group" aria-label="回溯窗口">
          <button
            v-for="l in LOOKBACKS"
            :key="l"
            type="button"
            class="chip"
            :aria-pressed="lookback === l"
            @click="pickLookback(l)"
          >
            {{ l }}
          </button>
        </div>
      </div>

      <div class="field">
        <label class="field-label" for="scan-jobs">jobs 过滤</label>
        <input
          id="scan-jobs"
          v-model="jobsFilter"
          class="input jobs"
          type="text"
          placeholder="逗号分隔的 job 名，留空表示不过滤"
          aria-label="jobs 过滤（逗号分隔，可空）"
        />
      </div>
    </div>

    <SectionHeader title="最近扫描" :count="scans.length" />
    <div v-if="loading && !scans.length" class="list" aria-busy="true">
      <div v-for="i in 2" :key="i" class="skeleton sk-row" aria-hidden="true" />
    </div>
    <div v-else-if="scans.length" class="list">
      <ListItem
        v-for="s in scans"
        :key="s.scan_id"
        icon="scans"
        :tone="tileTone(s.status)"
        :title="s.scan_id"
        :description="scanDesc(s)"
      >
        <template #control>
          <StatusTag :value="s.status" />
        </template>
      </ListItem>
    </div>
    <EmptyState v-else title="还没有扫描记录" hint="点右上角「立即扫描」触发一轮 Monitor 巡检。" />

    <SectionHeader title="各 Stage 可用场景" :count="stageRows.length" />
    <div v-if="stageRows.length" class="kv">
      <div v-for="row in stageRows" :key="row.stage" class="kv-row">
        <span class="k">{{ row.stage }}</span>
        <span class="v">{{ row.scenarios }}</span>
      </div>
    </div>
    <p v-else class="none">未取到场景注册表</p>
  </PageLayout>
</template>

<style scoped>
/* 首次读取的骨架（§6.1 loading） */
.sk-row {
  height: var(--row-h);
}

/* 错误文案（§6.1 error） */
.err {
  margin-top: var(--sp-16);
  font-size: var(--fs-body);
  color: var(--danger);
}
.err-hint {
  margin-top: var(--sp-8);
  font-size: var(--fs-secondary);
  color: var(--text-secondary);
}

/* 触发表单：无底色，只用留白分组（§2.4） */
.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-16);
}
.field {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-8);
}
.field-label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  min-width: 76px;
}
.chips {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-8);
}
.field-note {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.jobs {
  width: min(420px, 100%);
}

/* 空分布说明（14 灰，不画块） */
.none {
  font-size: var(--fs-secondary);
  color: var(--text-muted);
}
</style>
