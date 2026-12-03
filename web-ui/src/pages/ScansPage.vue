<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useMessage } from "naive-ui";
import Icon from "../components/ui/Icon.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";
import ListItem from "../components/ui/ListItem.vue";
import StatusTag from "../components/ui/StatusTag.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import { api } from "../api/client";
import type {
  InspectionExec,
  InspectionPlan,
  InspectionPipelineItem,
  InspectionStrategy,
  JenkinsEnv,
  JenkinsEnvTestResult,
  JenkinsStatus,
  JenkinsPipelines,
  Scan,
  ScanResult,
  TaskRow,
} from "../api/types";
import { fmtTime, statusTone, textOf } from "../utils/format";

/** B 型功能列表页（规范 §4.2 §5.2–§5.8 §8.2）：巡检计划。
 *
 *  这一页管的是「什么时候把哪几条 pipeline 的巡检任务下发给 Monitor」：
 *  计划 = 选中的 pipeline + 一个策略（一次 / 指定时刻 / 固定间隔 / 每天 / cron）。
 *  到点后编排层把 JSON 命令发到 Monitor 订阅的队列，Monitor 去 Jenkins 取真数据。
 *  页内唯一黑色主按钮 = 表单里的「保存计划」（§8.2 #4）。
 *
 *  诚实约定：Jenkins 连不上就把原因原样显示出来，计划照建但那一轮会 blocked；
 *  「一次性巡检」走夹具，来源在文案里写死是 mock-jenkins，不冒充真值。 */
const message = useMessage();

const EXEC_LIMIT = 12;
const LOOKBACKS = ["15m", "1h", "6h", "24h"];
/** 与后端 STRATEGIES 对齐；文案是人话，不是策略名 */
const STRATEGY_LABELS: { value: InspectionStrategy; label: string }[] = [
  { value: "once", label: "跑一次" },
  { value: "at", label: "指定时刻" },
  { value: "interval", label: "固定间隔" },
  { value: "daily", label: "每天" },
  { value: "cron", label: "cron" },
];
/** 间隔只给常用档：太密的计划会把 Jenkins 和 Monitor 一起打爆（后端 30 秒起） */
const INTERVALS = [
  { label: "5 分钟", value: 300 },
  { label: "15 分钟", value: 900 },
  { label: "1 小时", value: 3600 },
  { label: "6 小时", value: 21600 },
  { label: "24 小时", value: 86400 },
];

type TileTone = "neutral" | "accent" | "success" | "warning" | "danger";
/** 状态点色归 StatusTag（§2.1）；图标块只取 §5.5 的五档 tone。 */
function tileTone(v: string | null | undefined): TileTone {
  const t = statusTone(v);
  if (t === "running") return "accent";
  if (t === "muted") return "neutral";
  return t;
}

/* ── 数据源三层：Jenkins 环境 → pipeline → 地址（环境实体存库，见 jenkins_env_api） ── */
const jenkins = ref<JenkinsStatus | null>(null);
const envs = ref<JenkinsEnv[]>([]);
/* 计划表单与一次性巡检各选各的环境、各拉各的 pipeline 清单，互不干扰 */
const pipelines = ref<JenkinsPipelines | null>(null); // 计划表单（按 fEnvId 拉）
const manualPipelinesList = ref<JenkinsPipelines | null>(null); // 一次性区（按 manualEnvId 拉）
const pipelineQuery = ref("");

const envOf = (id: string | null): JenkinsEnv | undefined =>
  envs.value.find((e) => e.env_id === id) ?? undefined;
const envLabel = (id: string | null): string => envOf(id)?.name ?? id ?? "";

/** 人类可读的 pipeline 名（新对象形状取 name，旧字符串原样） */
function pipeLabel(x: string | InspectionPipelineItem): string {
  return typeof x === "string" ? x : x.name;
}

/** 已选 pipeline 的完整地址展示（不另存字段，保存形状不变） */
function pipelineAddress(name: string): string {
  if (/^https?:\/\//i.test(name)) return name;
  const env = envOf(fEnvId.value);
  if (!env) return name;
  const segs = name.split("/").filter((x) => x && x.toLowerCase() !== "job");
  return `${env.base_url}/job/${segs.join("/job/")}`;
}

const pipelineChoices = computed(() => {
  const all = pipelines.value?.items ?? [];
  const q = pipelineQuery.value.trim().toLowerCase();
  const hit = q ? all.filter((p) => p.name.toLowerCase().includes(q)) : all;
  return hit.slice(0, 40);
});

/** 浏览器时区：计划里的 09:30 到底按哪个时区判定，必须写在脸上而不是让用户猜。 */
const browserTz =
  (typeof Intl !== "undefined" && Intl.DateTimeFormat().resolvedOptions().timeZone) || "";

/* ── 表单状态 ── */
const formOpen = ref(false);
const editingId = ref<string | null>(null); // null = 新建
const saving = ref(false);

const fName = ref("");
const fEnvId = ref<string | null>(null); // 不选 = 旧形状（纯名字/手填 URL）
const newEnvOpen = ref(false);
const ne = ref({ name: "", base_url: "", user: "", token: "" });
const neSaving = ref(false);
const envTesting = ref(false);
const envTest = ref<JenkinsEnvTestResult | null>(null);
const fPipelines = ref<string[]>([]);
const fManual = ref("");
const fStrategy = ref<InspectionStrategy>("interval");
const fInterval = ref(3600);
const fDailyAt = ref("09:30");
const fAt = ref("");
const fCron = ref("30 9 * * 1-5");
const fLookback = ref("24h");
const fEnabled = ref(true);

const selectedPipelines = computed(() => {
  const manual = fManual.value
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
  return Array.from(new Set([...fPipelines.value, ...manual]));
});

function togglePipeline(name: string) {
  const i = fPipelines.value.indexOf(name);
  if (i >= 0) fPipelines.value.splice(i, 1);
  else fPipelines.value.push(name);
}

function dropPipeline(name: string) {
  fPipelines.value = fPipelines.value.filter((p) => p !== name);
  const keep = fManual.value
    .split(",")
    .map((s) => s.trim())
    .filter((s) => s && s !== name);
  fManual.value = keep.join(", ");
}

function openCreate() {
  editingId.value = null;
  fName.value = "";
  fEnvId.value = null;
  newEnvOpen.value = false;
  ne.value = { name: "", base_url: "", user: "", token: "" };
  envTest.value = null;
  fPipelines.value = [];
  fManual.value = "";
  fStrategy.value = "interval";
  fInterval.value = 3600;
  fDailyAt.value = "09:30";
  fAt.value = "";
  fCron.value = "30 9 * * 1-5";
  fLookback.value = "24h";
  fEnabled.value = true;
  formOpen.value = true;
}

function openEdit(p: InspectionPlan) {
  editingId.value = p.plan_id;
  fName.value = p.name;
  // pipelines 兼容三种历史形状：字符串（旧）、{name,url} 手填、{env_id,name,url} 新对象
  fEnvId.value = null;
  const names: string[] = [];
  const manuals: string[] = [];
  for (const it of p.pipelines) {
    if (typeof it === "string") manuals.push(it);
    else if (it.env_id) {
      fEnvId.value = fEnvId.value ?? it.env_id;
      names.push(it.name);
    } else manuals.push(it.url || it.name);
  }
  fPipelines.value = names;
  fManual.value = manuals.join(", ");
  fStrategy.value = (STRATEGY_LABELS.some((s) => s.value === p.strategy)
    ? p.strategy
    : "interval") as InspectionStrategy;
  const params = p.params ?? {};
  fInterval.value = Number(params.interval_s ?? 3600) || 3600;
  fDailyAt.value = String(params.daily_at ?? "09:30");
  fAt.value = String(params.at ?? "").replace(/[+Z].*$/, "");
  fCron.value = String(params.cron ?? "30 9 * * 1-5");
  fLookback.value = p.lookback || "24h";
  fEnabled.value = p.enabled;
  formOpen.value = true;
}

function closeForm() {
  formOpen.value = false;
  editingId.value = null;
}

function buildParams(): Record<string, unknown> {
  // 时刻类策略把浏览器时区写进 params：后端存什么就按什么判定，UI 上也显示回来
  const tz = browserTz ? { tz: browserTz } : {};
  if (fStrategy.value === "interval") return { interval_s: fInterval.value };
  if (fStrategy.value === "daily") return { daily_at: fDailyAt.value, ...tz };
  if (fStrategy.value === "cron") return { cron: fCron.value.trim(), ...tz };
  if (fStrategy.value === "at") return { at: fAt.value, ...tz };
  return {};
}

/* ── 计划列表 / 执行台账 / 最近扫描 ── */
const plans = ref<InspectionPlan[]>([]);
const execs = ref<InspectionExec[]>([]);
const scans = ref<Scan[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);
const runningIds = ref<Set<string>>(new Set());
const tickS = ref(15);
const schedulerEnabled = ref(true);

const planName = (planId: string): string =>
  plans.value.find((p) => p.plan_id === planId)?.name ?? planId;

function planEnvText(p: InspectionPlan): string {
  const ids = Array.from(
    new Set(p.pipelines.map((x) => (typeof x === "string" ? null : x.env_id)).filter(Boolean)),
  ) as string[];
  return ids.length ? ids.map(envLabel).join(" / ") : "全局配置";
}

function planDesc(p: InspectionPlan): string {
  const parts = [`环境 ${planEnvText(p)}`, p.strategy_text, pipelineSummary(p) || "没选 pipeline", `回看 ${p.lookback}`];
  parts.push(p.enabled ? (p.next_run_at ? `下次 ${fmtTime(p.next_run_at, "md")}` : "不会自动再跑") : "已停用");
  parts.push(`已跑 ${p.run_count} 轮`);
  const err = p.last_error as { code?: string; detail?: string } | null;
  if (err?.code) parts.push(`上一轮 ${err.code}`);
  return parts.join(" · ");
}

const COUNT_LABELS: Record<string, string> = {
  tasks: "task",
  observed: "观察",
  promoted: "立案",
  suppressed: "抑制",
  subtasks_created: "建子任务",
  errors_promoted: "错误立案",
  observed_only: "仅观察",
};

/** 台账里的计数说人话；没有计数就写「-」，不写 0（0 会被读成「这一轮很干净」）。 */
function countsText(c: Record<string, number> | null | undefined): string {
  if (!c) return "-";
  const parts = Object.entries(c)
    .filter(([k]) => k !== "plan_id")
    .map(([k, v]) => (Number.isNaN(Number(v)) ? `${COUNT_LABELS[k] ?? k}` : `${COUNT_LABELS[k] ?? k} ${v}`));
  return parts.length ? parts.join(" · ") : "-";
}

function execDesc(e: InspectionExec): string {
  const parts = [
    e.fire_reason === "manual" ? "人工触发" : "按策略到点",
    `${e.pipelines.length} 条 pipeline`,
    countsText(e.counts),
    fmtTime(e.started_at, "md"),
  ];
  const err = e.error as { code?: string; detail?: string } | null;
  if (err?.code) parts.push(`${err.code}: ${String(err.detail ?? "").slice(0, 90)}`);
  return parts.join(" · ");
}

function pipelineSummary(p: InspectionPlan): string {
  const names = p.pipelines.slice(0, 3).map(pipeLabel).join(" · ");
  const more = p.pipelines.length > 3 ? ` 等 ${p.pipelines.length} 条` : "";
  return names + more;
}

/* ── 扫描台账：点行展开该轮 task 拆分（懒加载） ── */
const expandedScanId = ref<string | null>(null);
const scanTasks = ref<TaskRow[]>([]);
const scanTasksLoading = ref(false);

async function toggleScan(scanId: string) {
  if (expandedScanId.value === scanId) {
    expandedScanId.value = null;
    scanTasks.value = [];
    return;
  }
  expandedScanId.value = scanId;
  scanTasksLoading.value = true;
  scanTasks.value = [];
  try {
    const res = await api.tasks({ scan_id: scanId, limit: 100 });
    scanTasks.value = res.items;
  } catch (e) {
    message.error((e as Error).message);
  } finally {
    scanTasksLoading.value = false;
  }
}

let seq = 0;
async function loadAll(): Promise<void> {
  const mine = ++seq;
  loading.value = true;
  try {
    const [ins, ex, sc, jk] = await Promise.all([
      api.inspections(50),
      api.inspectionExecutions(EXEC_LIMIT),
      api.scans(8),
      api.jenkinsStatus(),
    ]);
    if (mine !== seq) return;
    plans.value = ins.items;
    tickS.value = ins.inspection_tick_s;
    schedulerEnabled.value = ins.scheduler_enabled;
    execs.value = ex.items;
    scans.value = sc.items;
    jenkins.value = jk;
    error.value = null;
  } catch (e) {
    if (mine !== seq) return;
    error.value = (e as Error).message;
    message.error(error.value);
  } finally {
    if (mine === seq) loading.value = false;
  }
}

async function loadPipelines(): Promise<void> {
  try {
    pipelines.value = await api.jenkinsPipelines(300, fEnvId.value);
  } catch (e) {
    pipelines.value = null;
    message.error((e as Error).message);
  }
}

async function loadManualPipelines(): Promise<void> {
  try {
    manualPipelinesList.value = await api.jenkinsPipelines(300, manualEnvId.value);
  } catch (e) {
    manualPipelinesList.value = null;
    message.error((e as Error).message);
  }
}

async function loadEnvs(): Promise<void> {
  try {
    envs.value = (await api.jenkinsEnvs()).items;
  } catch (e) {
    envs.value = []; // 环境列表读不到不弹错：一次性/计划还能退回旧形状
    void e;
  }
}

async function createEnv() {
  if (neSaving.value) return;
  neSaving.value = true;
  try {
    const created = await api.createJenkinsEnv({
      name: ne.value.name.trim(),
      base_url: ne.value.base_url.trim(),
      user: ne.value.user.trim(),
      token: ne.value.token,
    });
    message.success(`环境「${created.name}」已建 · token ${created.has_token ? "已存" : "未配"}`);
    await loadEnvs();
    fEnvId.value = created.env_id; // 建完即选中，pipeline 列表随之按它刷新
    newEnvOpen.value = false;
    ne.value = { name: "", base_url: "", user: "", token: "" };
  } catch (e) {
    message.error((e as Error).message); // 409 同名 / 422 地址不合法都是后端的人话
  } finally {
    neSaving.value = false;
  }
}

async function testEnv() {
  if (!fEnvId.value || envTesting.value) return;
  envTesting.value = true;
  envTest.value = null;
  try {
    envTest.value = await api.testJenkinsEnv(fEnvId.value);
  } catch (e) {
    envTest.value = { ok: false, jobs: 0, names: [], error: (e as Error).message };
  } finally {
    envTesting.value = false;
  }
}

// 换环境 = pipeline 清单换源；手填的选中项也清掉跨环境的旧名字
watch(fEnvId, () => {
  envTest.value = null;
  fPipelines.value = [];
  void loadPipelines();
});

/** 保存形状：选了环境的条目存 {env_id,name,url:null}（下发时实时解析凭据）；
 *  手填的完整 URL 存 {name,url}；都没选环境的名字存 {name}。 */
const selectedPipelineItems = computed<InspectionPipelineItem[]>(() => {
  const out: InspectionPipelineItem[] = [];
  const seen = new Set<string>();
  const push = (item: InspectionPipelineItem) => {
    const key = `${item.env_id ?? ""}|${item.url ?? ""}|${item.name}`;
    if (!seen.has(key) && item.name) {
      seen.add(key);
      out.push(item);
    }
  };
  for (const name of fPipelines.value) {
    push(fEnvId.value ? { env_id: fEnvId.value, name, url: null } : { name });
  }
  for (const raw of fManual.value.split(",")) {
    const s = raw.trim();
    if (!s) continue;
    if (/^https?:\/\//i.test(s)) push({ name: s, url: s });
    else push(fEnvId.value ? { env_id: fEnvId.value, name: s, url: null } : { name: s });
  }
  return out;
});

async function savePlan() {
  if (saving.value) return;
  saving.value = true;
  const body = {
    name: fName.value.trim(),
    pipelines: selectedPipelineItems.value,
    strategy: fStrategy.value,
    params: buildParams(),
    lookback: fLookback.value,
    enabled: fEnabled.value,
  };
  try {
    if (editingId.value) {
      const updated = await api.updateInspection(editingId.value, body);
      message.success(`计划「${updated.name}」已更新 · ${updated.strategy_text}`);
    } else {
      const created = await api.createInspection(body);
      message.success(`计划「${created.name}」已建 · ${created.strategy_text}`);
    }
    closeForm();
    await loadAll(); // 只刷新本页数据（不取 totals）
  } catch (e) {
    // 422 的 detail 就是后端说的人话（策略不合法、pipeline 没选、时刻已过）
    message.error((e as Error).message);
  } finally {
    saving.value = false;
  }
}

async function runNow(p: InspectionPlan) {
  if (runningIds.value.has(p.plan_id)) return;
  runningIds.value.add(p.plan_id);
  try {
    const r: ScanResult = await api.runInspection(p.plan_id, false);
    const err = r.error as { code?: string; detail?: string } | null;
    if (r.status === "done") {
      message.success(`${p.name}：${r.status} · ${countsText(r.counts)}`);
    } else {
      message.error(`${p.name}：${r.status} · ${err?.code ?? ""} ${String(err?.detail ?? "").slice(0, 120)}`);
    }
    await loadAll();
  } catch (e) {
    message.error((e as Error).message);
  } finally {
    runningIds.value.delete(p.plan_id);
  }
}

async function toggleEnabled(p: InspectionPlan) {
  try {
    const updated = await api.updateInspection(p.plan_id, { enabled: !p.enabled });
    message.success(`「${updated.name}」${updated.enabled ? "已启用" : "已停用"}`);
    await loadAll();
  } catch (e) {
    message.error((e as Error).message);
  }
}

async function removePlan(p: InspectionPlan) {
  if (!window.confirm(`删除巡检计划「${p.name}」？执行台账会留下。`)) return;
  try {
    await api.deleteInspection(p.plan_id);
    message.success(`已删除「${p.name}」`);
    if (editingId.value === p.plan_id) closeForm();
    await loadAll();
  } catch (e) {
    message.error((e as Error).message);
  }
}

/* ── 一次性巡检（不建计划）：环境 → pipeline 多选 → 手填 URL，每个 pipeline 一个 task ── */
const manualEnvId = ref<string | null>(null);
const manualPipelines = ref<string[]>([]);
const manualPipelineQuery = ref("");
watch(manualEnvId, () => {
  manualPipelines.value = [];
  void loadManualPipelines();
});
const manualUrls = ref("");
const manualLookback = ref("24h");
const manualRunning = ref(false);

const manualPipelineChoices = computed(() => {
  const all = manualPipelinesList.value?.items ?? [];
  const q = manualPipelineQuery.value.trim().toLowerCase();
  const hit = q ? all.filter((p) => p.name.toLowerCase().includes(q)) : all;
  return hit.slice(0, 40);
});

function toggleManualPipeline(name: string) {
  const i = manualPipelines.value.indexOf(name);
  if (i >= 0) manualPipelines.value.splice(i, 1);
  else manualPipelines.value.push(name);
}

/** 选中（带 env_id 时凭据由编排层注入）+ 手填行（URL 自动识别）合并成 pipelines 参数 */
const manualPipelinePayload = computed<InspectionPipelineItem[]>(() => {
  const out: InspectionPipelineItem[] = [];
  for (const name of manualPipelines.value) {
    out.push(manualEnvId.value ? { env_id: manualEnvId.value, name, url: null } : { name });
  }
  for (const line of manualUrls.value.split("\n")) {
    const s = line.trim();
    if (!s) continue;
    // 完整 URL 就带 url 字段；名字选了环境按该环境拼，否则交给编排层/全局配置
    if (/^https?:\/\//i.test(s)) out.push({ name: s, url: s });
    else out.push(manualEnvId.value ? { env_id: manualEnvId.value, name: s, url: null } : { name: s });
  }
  return out;
});

async function runOnce() {
  if (manualRunning.value) return;
  manualRunning.value = true;
  try {
    const pipelinesArg = manualPipelinePayload.value;
    const r = await api.runScan({
      lookback: manualLookback.value,
      pipelines: pipelinesArg.length ? pipelinesArg : undefined,
      wait: true,
    });
    const split = r.tasks?.length ? ` · 拆 ${r.tasks.length} 个 task / ${r.subtasks?.length ?? 0} 个子任务` : "";
    message.success(`一轮扫描 ${r.scan_id} · ${r.status} · ${countsText(r.counts)}${split}`);
    await loadAll();
  } catch (e) {
    message.error((e as Error).message);
  } finally {
    manualRunning.value = false;
  }
}

let timer: number | undefined;
onMounted(() => {
  void loadAll();
  void loadEnvs().then(() => void loadPipelines());
  void loadManualPipelines();
  // 计划页要能看见「下次执行」在往前走：轻量轮询，不引入 WebSocket
  timer = window.setInterval(() => void loadAll(), 20000);
});
onBeforeUnmount(() => {
  if (timer) window.clearInterval(timer);
});
</script>

<template>
  <PageLayout type="B">
    <PageHeader
      title="巡检"
      subtitle="选 pipeline、定策略；到点把 JSON 任务下发给 Monitor"
      :hint="`编排层每 ${tickS} 秒查一次有没有计划到点（INSPECTION_TICK_S）`"
    >
      <template #actions>
        <button class="btn-icon" type="button" @click="loadAll" :disabled="loading">
          <Icon name="refresh" :size="18" label="刷新" />
        </button>
        <button class="btn-secondary" type="button" @click="formOpen ? closeForm() : openCreate()">
          <Icon name="plus" :size="16" />
          {{ formOpen ? "收起表单" : "新建巡检计划" }}
        </button>
      </template>
    </PageHeader>

    <!-- 数据源状态：这一行决定「巡检读到的是 Jenkins 真值还是夹具」 -->
    <p class="source-line">
      <template v-if="!jenkins">读取 Jenkins 状态中…</template>
      <template v-else-if="jenkins.configured && jenkins.reachable">
        Jenkins 已连上 · {{ jenkins.jobs }} 条 pipeline 可读 · {{ jenkins.server }}
        <span v-if="jenkins.jenkins_version" class="muted">（{{ jenkins.jenkins_version }}）</span>
      </template>
      <template v-else-if="!jenkins.configured">
        <Icon name="warning" :size="14" /> Jenkins 未配置（JENKINS_URL 为空）：计划照样能建，但到点那一轮
        Monitor 会明确回 blocked，不会拿夹具冒充真值
      </template>
      <template v-else>
        <Icon name="warning" :size="14" /> Jenkins 连不上：{{ jenkins.error?.code ?? "unreachable" }} ·
        {{ jenkins.detail ?? textOf(jenkins.error) }}
      </template>
    </p>

    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="!schedulerEnabled" class="err-hint">
      调度器没开（SCHEDULER_ENABLED=false）：计划会存下来，但到点不会自动下发，只能手动「立即跑一轮」。
    </p>

    <!-- 新建 / 编辑表单：无底色，只用留白分组（§2.4） -->
    <section v-if="formOpen" class="form">
      <SectionHeader :title="editingId ? '编辑巡检计划' : '新建巡检计划'" />

      <div class="field">
        <span class="field-label">计划名</span>
        <input v-model="fName" class="input" placeholder="例如：SUT 每日巡检" maxlength="80" />
      </div>

      <!-- ① Jenkins 环境：下拉选已有 + 内联新建子表单 + 连通性测试（三层的第一层） -->
      <div class="field column">
        <span class="field-label">Jenkins 环境</span>
        <div class="env-picker">
          <select v-model="fEnvId" class="input env-select">
            <option :value="null">不指定（用编排层 JENKINS_URL 环境变量 / 或手填地址）</option>
            <option v-for="e in envs" :key="e.env_id" :value="e.env_id">
              {{ e.name }} · {{ e.base_url }}{{ e.has_token ? "" : "（未配 token）" }}
            </option>
          </select>
          <button class="btn-secondary" type="button" :disabled="!fEnvId || envTesting" @click="testEnv">
            {{ envTesting ? "测试中…" : "测试连接" }}
          </button>
          <button class="link-btn" type="button" @click="newEnvOpen = !newEnvOpen">
            <Icon name="plus" :size="14" /> 新建环境
          </button>
        </div>
        <p v-if="envTest" :class="['env-test-result', envTest.ok ? 'ok' : 'bad']">
          <Icon :name="envTest.ok ? 'check' : 'warning'" :size="13" />
          {{ envTest.ok ? `连通 · 读到 ${envTest.jobs} 条 pipeline` : (envTest.error ?? "连不上") }}
        </p>
        <div v-if="newEnvOpen" class="env-new">
          <div class="env-new-grid">
            <input v-model="ne.name" class="input" placeholder="环境名（如：内网 Jenkins）" maxlength="40" />
            <input v-model="ne.base_url" class="input" placeholder="地址 http://host:port（勿含账号密码）" />
            <input v-model="ne.user" class="input" placeholder="user（Jenkins 用户名）" />
            <input v-model="ne.token" class="input" type="password" placeholder="token（API Token / 密码）" autocomplete="new-password" />
          </div>
          <div class="env-new-foot">
            <span class="field-note">token 存库、永不回显；编辑留空即保留原值。</span>
            <button class="btn-primary sm" type="button" :disabled="neSaving" @click="createEnv">
              {{ neSaving ? "创建中…" : "创建并选中" }}
            </button>
          </div>
        </div>
      </div>

      <div class="field column">
        <span class="field-label">② 巡检哪些 pipeline{{ fEnvId ? "（该环境下）" : "" }}</span>
        <input v-model="pipelineQuery" class="input jobs" placeholder="搜索 pipeline 名（从 Jenkins 读来的）" />
        <div v-if="pipelines?.configured && pipelines.items.length" class="chips">
          <button
            v-for="p in pipelineChoices"
            :key="p.name"
            class="chip"
            type="button"
            :aria-pressed="fPipelines.includes(p.name)"
            @click="togglePipeline(p.name)"
          >
            {{ p.name }}
          </button>
          <span v-if="!pipelineChoices.length" class="field-note">没有匹配的，换个关键词</span>
        </div>
        <p v-else class="field-note">
          <Icon name="warning" :size="13" />
          {{
            pipelines
              ? `读不到 pipeline 列表：${pipelines.error ?? pipelines.message ?? "未配置 Jenkins"}`
              : "读取 pipeline 列表…"
          }}
          —— 也可以直接写全名（Jenkins 上的路径，例如 CI_Infra/deploy-linux-os）
        </p>
        <div v-if="selectedPipelines.length" class="chips">
          <button
            v-for="name in selectedPipelines"
            :key="name"
            class="chip picked"
            type="button"
            @click="dropPipeline(name)"
          >
            {{ name }} <Icon name="close" :size="13" label="移除" />
          </button>
        </div>
        <input v-model="fManual" class="input jobs" placeholder="或手填完整 URL / 全名，逗号分隔" />
        <span class="field-note">最多 20 条。选了环境写路径名即可（下发时自动带该环境凭据）；不选环境可手填完整 URL。</span>
        <!-- ③ 地址：每条已选 pipeline 展示将下发的完整地址 -->
        <div v-if="selectedPipelines.length" class="addr-preview">
          <span class="field-label">③ 下发地址</span>
          <ul class="addr-list">
            <li v-for="name in selectedPipelines" :key="name" class="mono">{{ pipelineAddress(name) }}</li>
          </ul>
        </div>
      </div>

      <div class="field">
        <span class="field-label">策略</span>
        <div class="chips">
          <button
            v-for="s in STRATEGY_LABELS"
            :key="s.value"
            class="chip"
            type="button"
            :aria-pressed="fStrategy === s.value"
            @click="fStrategy = s.value"
          >
            {{ s.label }}
          </button>
        </div>
      </div>

      <div v-if="fStrategy === 'interval'" class="field">
        <span class="field-label">间隔</span>
        <div class="chips">
          <button
            v-for="it in INTERVALS"
            :key="it.value"
            class="chip"
            type="button"
            :aria-pressed="fInterval === it.value"
            @click="fInterval = it.value"
          >
            {{ it.label }}
          </button>
        </div>
        <input v-model.number="fInterval" class="input num" type="number" min="30" max="2592000" />
        <span class="field-note">秒（30 秒起，30 天内）</span>
      </div>

      <div v-if="fStrategy === 'daily'" class="field">
        <span class="field-label">每天</span>
        <input v-model="fDailyAt" class="input num" type="time" />
        <span class="field-note">按 {{ browserTz || "浏览器" }} 时刻判定</span>
      </div>

      <div v-if="fStrategy === 'at'" class="field">
        <span class="field-label">时刻</span>
        <input v-model="fAt" class="input wide" type="datetime-local" />
        <span class="field-note">按 {{ browserTz || "浏览器" }} 时刻判定；跑完就不再自动跑</span>
      </div>

      <div v-if="fStrategy === 'cron'" class="field">
        <span class="field-label">cron</span>
        <input v-model="fCron" class="input wide" placeholder="分 时 日 月 周" />
        <span class="field-note">
          五段，按 {{ browserTz || "浏览器" }} 判定；周日写 0 或 7。例：30 9 * * 1-5
        </span>
      </div>

      <div v-if="fStrategy === 'once'" class="field">
        <span class="field-note">「跑一次」没有额外参数：保存后点「立即跑一轮」，跑完这条就不会再自动跑。</span>
      </div>

      <div class="field">
        <span class="field-label">回看窗口</span>
        <div class="chips">
          <button
            v-for="lb in LOOKBACKS"
            :key="lb"
            class="chip"
            type="button"
            :aria-pressed="fLookback === lb"
            @click="fLookback = lb"
          >
            {{ lb }}
          </button>
        </div>
        <span class="field-note">只处理这个窗口内的构建（最多 168h）</span>
      </div>

      <div class="field">
        <span class="field-label">自动巡检</span>
        <button class="chip" type="button" :aria-pressed="fEnabled" @click="fEnabled = !fEnabled">
          {{ fEnabled ? "启用" : "停用" }}
        </button>
        <span class="field-note">停用只是不再自动下发，计划与台账都留着</span>
      </div>

      <div class="field">
        <button class="btn-primary" type="button" @click="savePlan" :disabled="saving">
          {{ saving ? "保存中…" : editingId ? "保存修改" : "保存计划" }}
        </button>
        <button class="btn-secondary" type="button" @click="closeForm">取消</button>
      </div>
    </section>

    <!-- 计划列表 -->
    <SectionHeader title="巡检计划" :count="plans.length" />
    <div v-if="loading && !plans.length" class="list">
      <div v-for="i in 3" :key="i" class="skeleton row-skeleton" />
    </div>
    <EmptyState
      v-else-if="!plans.length"
      title="还没有巡检计划"
      hint="建一条：选几条 pipeline，定个策略（跑一次 / 指定时刻 / 固定间隔 / 每天 / cron），到点编排层就把 JSON 任务发到 Monitor 的队列。"
    >
      <template #action>
        <button class="btn-secondary" type="button" @click="openCreate">新建巡检计划</button>
      </template>
    </EmptyState>
    <div v-else class="list">
      <ListItem
        v-for="p in plans"
        :key="p.plan_id"
        :title="p.name"
        :description="planDesc(p)"
        icon="scans"
        :tone="tileTone(p.enabled ? (p.last_error ? 'blocked' : 'done') : 'skipped')"
      >
        <template #badge>
          <StatusTag :value="p.enabled ? 'ready' : 'skipped'" :label="p.enabled ? '启用' : '停用'" />
        </template>
        <template #control>
          <span class="row-actions">
            <button
              class="row-btn"
              type="button"
              :disabled="runningIds.has(p.plan_id)"
              @click="runNow(p)"
            >
              <Icon name="replay" :size="14" />
              {{ runningIds.has(p.plan_id) ? "下发中…" : "立即跑一轮" }}
            </button>
            <button class="row-btn" type="button" @click="toggleEnabled(p)">
              {{ p.enabled ? "停用" : "启用" }}
            </button>
            <button class="row-btn" type="button" @click="openEdit(p)">编辑</button>
            <button class="row-btn danger" type="button" @click="removePlan(p)">删除</button>
          </span>
        </template>
      </ListItem>
      <p class="field-note">
        「立即跑一轮」是人工补一轮，不会把计划自己的下次时刻挪走；按点跑的是策略。
      </p>
    </div>

    <!-- 执行台账 -->
    <SectionHeader title="最近执行" :count="execs.length" />
    <EmptyState v-if="!execs.length" title="还没有巡检执行记录" hint="计划到点或被手动跑一轮以后，这里会出现台账。" />
    <div v-else class="list">
      <ListItem
        v-for="e in execs"
        :key="e.exec_id"
        :title="`${planName(e.plan_id)} · ${e.scan_id}`"
        :description="execDesc(e)"
        :tile-text="e.status"
        :tone="tileTone(e.status)"
      >
        <template #control>
          <StatusTag :value="e.status" />
        </template>
      </ListItem>
      <p class="field-note">
        每条 pipeline 的名字与数量都记在台账里（计划后来被改也不影响这轮的历史）；
        scan_id 对应扫描台账那一轮。
      </p>
    </div>

    <!-- 扫描台账（含夹具那类）：点行展开该轮的 task 拆分明细 -->
    <SectionHeader title="扫描台账" :count="scans.length" />
    <EmptyState v-if="!scans.length" title="还没有扫描记录" hint="巡检计划跑一轮，或下面手动跑一轮，都会留下记录。" />
    <div v-else class="list">
      <template v-for="s in scans" :key="s.scan_id">
        <ListItem
          :title="s.scan_id"
          :description="[s.scenario, s.status, countsText(s.counts), fmtTime(s.started_at, 'md')].join(' · ')"
          :tile-text="s.status"
          :tone="tileTone(s.status)"
          @click="toggleScan(s.scan_id)"
        >
          <template #control>
            <span class="scan-expand" aria-hidden="true">{{ expandedScanId === s.scan_id ? "收起" : "拆分" }}</span>
            <StatusTag :value="s.status" />
          </template>
        </ListItem>
        <div v-if="expandedScanId === s.scan_id" class="scan-tasks">
          <p v-if="scanTasksLoading" class="field-note">读取 task 拆分…</p>
          <template v-else-if="scanTasks.length">
            <p v-for="t in scanTasks" :key="t.task_id" class="scan-task mono">
              <StatusTag :value="t.status" />
              <span class="scan-task-pipeline">{{ t.pipeline }}</span>
              <span class="scan-task-meta">
                {{ t.source }} · 子任务 {{ t.subtask_closed ?? 0 }}/{{ t.subtask_count ?? 0 }}
              </span>
              <span class="scan-task-id">{{ t.task_id }}</span>
            </p>
            <p class="field-note">每个 pipeline 一个 task；subtask 明细在「任务」页点开这条 task 看。</p>
          </template>
          <p v-else class="field-note">这一轮没有拆出 task（可能被 blocked 在数据源检查）。</p>
        </div>
      </template>
    </div>

    <!-- 一次性巡检：选 pipeline 或手填 URL，每个 pipeline 拆一个 task -->
    <section class="form manual">
      <SectionHeader title="一次性巡检（不建计划）" />
      <p class="field-note">
        每个 pipeline 拆一个 task 进 Monitor 队列；只选/填 pipeline 不选场景时，读的是演示夹具
        （观测会标 <code>mock-jenkins</code>），<strong>不是 Jenkins 真值</strong>。要看真值就建一条巡检计划。
      </p>
      <div class="field column">
        <span class="field-label">Jenkins 环境</span>
        <select v-model="manualEnvId" class="input env-select">
          <option :value="null">不指定（用编排层 JENKINS_URL 环境变量 / 或手填地址）</option>
          <option v-for="e in envs" :key="e.env_id" :value="e.env_id">
            {{ e.name }} · {{ e.base_url }}{{ e.has_token ? "" : "（未配 token）" }}
          </option>
        </select>
      </div>
      <div class="field column">
        <span class="field-label">从 Jenkins 拉取</span>
        <input v-model="manualPipelineQuery" class="input jobs" placeholder="搜索 pipeline 名" />
        <div v-if="manualPipelinesList?.configured && manualPipelinesList.items.length" class="chips">
          <button
            v-for="p in manualPipelineChoices"
            :key="p.name"
            class="chip"
            type="button"
            :aria-pressed="manualPipelines.includes(p.name)"
            @click="toggleManualPipeline(p.name)"
          >
            {{ p.name }}
          </button>
          <span v-if="!manualPipelineChoices.length" class="field-note">没有匹配的，换个关键词</span>
        </div>
        <p v-else class="field-note">
          <Icon name="warning" :size="13" />
          {{
            manualPipelinesList
              ? `拉取不了 pipeline 列表：${manualPipelinesList.error ?? manualPipelinesList.message ?? "未配置 Jenkins"}`
              : "读取 pipeline 列表…"
          }}
          —— 选个环境，或直接在下面手填 URL
        </p>
        <div v-if="manualPipelines.length" class="chips">
          <button
            v-for="name in manualPipelines"
            :key="name"
            class="chip picked"
            type="button"
            @click="toggleManualPipeline(name)"
          >
            {{ name }} <Icon name="close" :size="13" label="移除" />
          </button>
        </div>
      </div>
      <div class="field column">
        <label class="field-label" for="manual-urls">手填 pipeline URL</label>
        <textarea
          id="manual-urls"
          v-model="manualUrls"
          class="input jobs urls"
          rows="3"
          placeholder="每行一条：完整 Jenkins pipeline URL 或名字，不校验合法性，请求失败会明确回 blocked"
        />
      </div>
      <div class="field">
        <span class="field-label">回看窗口</span>
        <div class="chips">
          <button
            v-for="lb in LOOKBACKS"
            :key="lb"
            class="chip"
            type="button"
            :aria-pressed="manualLookback === lb"
            @click="manualLookback = lb"
          >
            {{ lb }}
          </button>
        </div>
        <button class="btn-secondary" type="button" @click="runOnce" :disabled="manualRunning">
          {{ manualRunning ? "巡检中…" : "手动跑一轮" }}
        </button>
      </div>
    </section>
  </PageLayout>
</template>

<style scoped>
/* 数据源状态行：14 灰一行话，不画块（§2.4） */
.source-line {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  flex-wrap: wrap;
  font-size: var(--fs-secondary);
  color: var(--text-secondary);
}
.source-line .muted {
  color: var(--text-muted);
}

.err {
  font-size: var(--fs-body);
  color: var(--danger);
}
.err-hint {
  margin-top: var(--sp-8);
  font-size: var(--fs-secondary);
  color: var(--text-secondary);
}

/* 表单：无底色，只用留白分组 */
.form {
  display: flex;
  flex-direction: column;
  gap: var(--sp-16);
  margin-top: var(--sp-24);
}
.form.manual {
  margin-top: var(--sp-24);
}
.field {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-8);
}
.field.column {
  flex-direction: column;
  align-items: stretch;
}
.field-label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  min-width: 96px;
}
.chips {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-8);
}
.field-note {
  display: flex;
  align-items: center;
  gap: var(--sp-6);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.field-note code {
  font-family: var(--font-mono);
}
.jobs {
  width: min(420px, 100%);
}
.wide {
  width: min(320px, 100%);
}
.num {
  width: 140px;
}
.picked {
  background: var(--surface-selected);
  color: var(--text);
  border-color: var(--border);
}

/* 行内动作：不用图标块，小按钮一排（§5.8 同族描边） */
.row-actions {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-8);
}
.row-btn {
  height: 30px;
  padding: 0 10px;
  border: 1px solid var(--border-field);
  border-radius: var(--r-btn);
  background: var(--bg);
  color: var(--text-secondary);
  font-size: var(--fs-aux);
  display: inline-flex;
  align-items: center;
  gap: var(--sp-4);
  transition: background var(--t-hover), color var(--t-hover);
}
.row-btn:hover {
  background: var(--surface-subtle);
  color: var(--text);
}
.row-btn:disabled {
  color: var(--text-faint);
  border-color: var(--border-subtle);
}
.row-btn.danger:hover {
  color: var(--danger);
}

.row-skeleton {
  height: var(--row-h);
  border-radius: var(--r-nav);
}

/* 一次性巡检的手填 URL 多行框 */
.urls {
  width: min(560px, 100%);
  resize: vertical;
  font-family: var(--font-mono);
  font-size: var(--fs-secondary);
  line-height: 1.5;
}

/* 扫描台账行右侧的展开提示 */
.scan-expand {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  margin-right: var(--sp-8);
}

/* task 拆分明细：缩进小行，不画卡片 */
.scan-tasks {
  display: flex;
  flex-direction: column;
  gap: var(--sp-6);
  padding: var(--sp-8) var(--sp-16) var(--sp-12);
  border-left: 2px solid var(--border-subtle);
  margin: calc(var(--sp-8) * -1) 0 var(--sp-8) var(--sp-16);
}
.scan-task {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  font-size: var(--fs-secondary);
  color: var(--text-secondary);
}
.scan-task-pipeline {
  color: var(--text);
  font-weight: 600;
}
.scan-task-meta {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.scan-task-id {
  margin-left: auto;
  font-size: var(--fs-aux);
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* ── Jenkins 环境三段式（环境 → pipeline → 地址）── */
.env-picker {
  display: flex;
  align-items: center;
  gap: var(--sp-10, 10px);
}
.env-select {
  flex: 1;
  min-width: 0;
}
.link-btn {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  border: 0;
  background: none;
  padding: 0;
  color: var(--accent, #4c8dff);
  font: inherit;
  cursor: pointer;
  white-space: nowrap;
}
.link-btn:hover { text-decoration: underline; }
.env-test-result {
  display: flex;
  align-items: center;
  gap: 5px;
  margin: 4px 0 0;
}
.env-test-result.ok { color: var(--success, #2e9e5b); }
.env-test-result.bad { color: var(--danger, #d64545); }
.env-new {
  margin-top: var(--sp-10, 10px);
  padding: var(--sp-12, 12px) var(--sp-14, 14px);
  border: 1px solid var(--border, rgba(0, 0, 0, 0.12));
  border-radius: 12px;
}
.env-new-grid {
  display: grid;
  grid-template-columns: 1fr 1.4fr;
  gap: var(--sp-10, 10px);
}
.env-new-foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-10, 10px);
  margin-top: var(--sp-10, 10px);
}
.btn-primary.sm {
  padding: 6px 14px;
  font-size: var(--fs-aux, 13px);
}
.addr-preview { margin-top: var(--sp-10, 10px); }
.addr-list {
  margin: 4px 0 0;
  padding-left: 0;
  list-style: none;
  font-size: var(--fs-aux, 13px);
  color: var(--text-secondary, #6b7280);
  word-break: break-all;
}
.addr-list li { line-height: 1.7; }
.addr-list li::before { content: "↳ "; }
</style>
