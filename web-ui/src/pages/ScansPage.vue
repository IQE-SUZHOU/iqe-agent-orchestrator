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
  JenkinsBuilds,
    Scan,
    ScanCounts,
  ScanResult,
  TaskRow,
} from "../api/types";
import { fmtTime, statusTone, textOf } from "../utils/format";
import { taskProgressPct } from "../utils/stageChain";
import { t } from "../i18n";

/** B 型功能列表页（规范 §4.2 §5.2–§5.8 §8.2）：巡检计划。
 *
 *  这一页管的是「什么时候把哪几条 pipeline 的巡检任务下发给 Monitor」：
 *  计划 = 若干条目 {url, build?} + 一个策略（一次 / 指定时刻 / 固定间隔 / 每天 / cron）。
 *  到点后编排层把 JSON 命令发到 Monitor 订阅的队列，Monitor 去 Jenkins 取真数据。
 *  条目里 build 为空 = 窗口扫描；build 是数字或 auto = 盯一个构建（watch）：
 *  每轮问一次 building，还在跑就按策略继续，跑完自动停计划（watch 计划只能一条地址）。
 *  页内唯一黑色主按钮 = 表单里的「保存计划」（§8.2 #4）。
 *
 *  诚实约定：Jenkins 连不上就把原因原样显示出来，计划照建但那一轮会 blocked；
 *  「一次性巡检」同样读 Jenkins 真值，url 必须有，拼不出地址就挡住不下发。 */
const message = useMessage();

const EXEC_LIMIT = 12;
const LOOKBACKS = ["15m", "1h", "6h", "24h", "7d"];
/** 与后端 STRATEGIES 对齐；文案是人话，不是策略名。常量只存键，模板里 t()，
 *  否则语言切换不会重算（规范 §3 坑 1）。 */
const STRATEGY_LABELS: { value: InspectionStrategy; labelKey: string }[] = [
  { value: "once", labelKey: "scans.strategyOnce" },
  { value: "at", labelKey: "scans.strategyAt" },
  { value: "interval", labelKey: "scans.strategyInterval" },
  { value: "daily", labelKey: "scans.strategyDaily" },
  { value: "cron", labelKey: "scans.strategyCron" },
];
/** 间隔只给常用档：太密的计划会把 Jenkins 和 Monitor 一起打爆（后端 30 秒起） */
const INTERVALS = [
  { labelKey: "scans.interval5m", value: 300 },
  { labelKey: "scans.interval15m", value: 900 },
  { labelKey: "scans.interval1h", value: 3600 },
  { labelKey: "scans.interval6h", value: 21600 },
  { labelKey: "scans.interval24h", value: 86400 },
];

type TileTone = "neutral" | "accent" | "success" | "warning" | "danger";
/** 状态点色归 StatusTag（§2.1）；图标块只取 §5.5 的五档 tone。 */
function tileTone(v: string | null | undefined): TileTone {
  const tone = statusTone(v);
  if (tone === "running") return "accent";
  if (tone === "muted") return "neutral";
  return tone;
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

/** 与后端 jenkins_url.job_path_from_url 同逻辑：…/job/a/job/b/ → "a/b"，取不到就退回原串。 */
function jobPathFromUrl(url: string | null | undefined): string {
  if (!url) return "";
  const segs = url.split("/");
  const out: string[] = [];
  for (let i = 0; i < segs.length - 1; i += 1) {
    if (segs[i] === "job") out.push(decodeURIComponent(segs[i + 1]));
  }
  if (out.length) return out.join("/");
  const tail = url.replace(/\/+$/, "").split("/").pop() ?? "";
  if (!tail || tail === "api" || tail === "json" || /^\d+$/.test(tail)) return url;
  return tail;
}

/** 条目的展示名：job 路径 + watch 目标（#123 / auto）。 */
function pipeLabel(x: InspectionPipelineItem): string {
  // 旧实验数据可能缺 url：退回展示 name，绝不让一行脏数据砸掉整页
  const base = jobPathFromUrl(x.url) || (x as { name?: string }).name || "—";
  if (x.build === "auto") return `${base} · ${t("scans.watchTargetAuto")}`;
  if (typeof x.build === "number") return `${base} #${x.build}`;
  return base;
}

/** 已选条目的完整下发地址：手填 URL 原样；选了环境优先用 Jenkins 清单里的 url，其次按环境拼。
 *  拼不出（没环境又没 URL）返回 ""，界面标红、保存挡住——url 是硬要求，不静默兜底。 */
function resolveUrl(name: string, envId: string | null, list: JenkinsPipelines | null): string {
  const s = name.trim();
  if (!s) return "";
  if (/^https?:\/\//i.test(s)) return s;
  const hit = (list?.items ?? []).find((p) => p.name === s);
  if (hit?.url) return hit.url;
  const env = envOf(envId);
  if (env) {
    const segs = s.split("/").filter((x) => x && x.toLowerCase() !== "job");
    if (segs.length) return `${env.base_url}/job/${segs.join("/job/")}`;
  }
  return "";
}

function pipelineAddress(name: string): string {
  return resolveUrl(name, fEnvId.value, pipelines.value);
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
/** 没点过「保存」就不亮必填红字：刚打开的表单不该看起来像出错了 */
const submitAttempted = ref(false);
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
/** 每条已选地址的构建号输入（键 = 选中的名字/URL）：空=窗口扫描，数字/auto=盯构建 */
const fBuild = ref<Record<string, string>>({});
const fStrategy = ref<InspectionStrategy>("interval");
const fInterval = ref(3600);
const fDailyAt = ref("09:30");
const fAt = ref("");
const fCron = ref("30 9 * * 1-5");
const fLookback = ref("24h");
const fEnabled = ref(true);
/** 计划类型（分类只影响表单形态，后端仍按 build 有无分流）：
 *  classic=传统巡检（窗口扫描，可多条）；triager=盯构建（1 条地址 + 必填构建号）。 */
const fKind = ref<"classic" | "triager">("classic");

watch(fKind, (k) => {
  // 切回传统：清掉构建号输入，避免带着没看见的 watch 值保存
  if (k === "classic") fBuild.value = {};
});

/* triager 专用：手填一个 job 地址 + 构建号（可下拉选、允许直接输入）+ 刷新按钮。
 * 刷新 = 拿填的地址调 GET /api/jenkins/builds，倒序拉最近构建，默认展示最新一个。 */
const fTriagerUrl = ref("");
const fTriagerBuild = ref("");
const triagerBuilds = ref<JenkinsBuilds["builds"]>([]);
const buildsLoading = ref(false);
const buildsNote = ref<{ ok: boolean; text: string } | null>(null);
const buildListOpen = ref(false);

/** 构建号下拉里每个选项的说明：正在跑就标 running，否则显示上次结果。 */
function buildStatusText(b: JenkinsBuilds["builds"][number]): string {
  if (b.building) return t("scans.buildsStatusRunning");
  return b.result ?? "—";
}
function pickBuild(b: JenkinsBuilds["builds"][number]) {
  fTriagerBuild.value = String(b.number);
  buildListOpen.value = false;
}
// 地址一改，之前拉到的构建列表就是别的 job 的了：作废，逼一次刷新
watch(fTriagerUrl, () => {
  triagerBuilds.value = [];
  buildListOpen.value = false;
  buildsNote.value = null;
});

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
  fBuild.value = {};
  fStrategy.value = "interval";
  fInterval.value = 3600;
  fDailyAt.value = "09:30";
  fAt.value = "";
  fCron.value = "30 9 * * 1-5";
  fLookback.value = "24h";
  fEnabled.value = true;
  fKind.value = "classic";
  fTriagerUrl.value = "";
  fTriagerBuild.value = "";
  triagerBuilds.value = [];
  buildsNote.value = null;
  submitAttempted.value = false;
  buildListOpen.value = false;
  formOpen.value = true;
}

function openEdit(p: InspectionPlan) {
  editingId.value = p.plan_id;
  fName.value = p.name;
  fEnvId.value = null;
  if (p.watched) {
    // triager（盯构建）：一条地址 + 构建号回填到简化输入，不进芯片多选
    fKind.value = "triager";
    const it = p.pipelines[0];
    fTriagerUrl.value = it?.url ?? "";
    fTriagerBuild.value = it && it.build != null ? String(it.build) : "";
    fPipelines.value = [];
    fManual.value = "";
    fBuild.value = {};
    triagerBuilds.value = [];
    buildsNote.value = null;
  } else {
    // 传统：条目 {url, env_id?}——带环境的还原成芯片名（重新按环境解析地址），手填 URL 进手填框
    fKind.value = "classic";
    const names: string[] = [];
    const manuals: string[] = [];
    for (const it of p.pipelines) {
      const url = it.url ?? "";
      if (it.env_id) {
        fEnvId.value = fEnvId.value ?? it.env_id;
        names.push(jobPathFromUrl(url));
      } else {
        manuals.push(url);
      }
    }
    fPipelines.value = names;
    fManual.value = manuals.join(", ");
    fBuild.value = {};
  }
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
  submitAttempted.value = false;
  buildListOpen.value = false;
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
  const ids = Array.from(new Set(p.pipelines.map((x) => x.env_id).filter(Boolean))) as string[];
  return ids.length ? ids.map(envLabel).join(" / ") : t("scans.globalConfig");
}

/** watch 摘要：盯的目标（会话里的号优先，其次计划里的 #N / 最新）+ 轮次 / 停没停。 */
function watchSummary(p: InspectionPlan): string {
  const entry = p.pipelines.find((x) => x.build != null);
  const ws = p.watch_state ?? null;
  const target =
    ws?.build != null
      ? `#${ws.build}`
      : entry?.build === "auto"
        ? t("scans.watchTargetAuto")
        : entry?.build != null
          ? `#${entry.build}`
          : "?";
  if (!p.enabled) return t("scans.sumWatchStopped", { target });
  if (ws) return t("scans.sumWatchRunning", { target, round: ws.round });
  return t("scans.sumWatchPending", { target });
}

function planDesc(p: InspectionPlan): string {
  const parts = [
    t("scans.sumEnv", { env: planEnvText(p) }),
    p.strategy_text,
    pipelineSummary(p) || t("scans.sumNoPipelines"),
    t("scans.sumLookback", { lookback: p.lookback }),
  ];
  if (p.watched) parts.push(watchSummary(p));
  parts.push(
    p.enabled
      ? p.next_run_at
        ? t("scans.sumNext", { time: fmtTime(p.next_run_at, "md") })
        : t("scans.sumNoAutoRun")
      : t("common.disabled"),
  );
  parts.push(t("scans.sumRuns", { n: p.run_count }));
  const err = p.last_error as { code?: string; detail?: string } | null;
  if (err?.code) parts.push(t("scans.sumLastRun", { code: err.code }));
  return parts.join(" · ");
}

const COUNT_LABELS: Record<string, string> = {
  tasks: "scans.countTasks",
  observed: "scans.countObserved",
  promoted: "scans.countPromoted",
  suppressed: "scans.countSuppressed",
  tasks_created: "scans.tasksCreated",
  errors_promoted: "scans.countErrorsPromoted",
  observed_only: "scans.countObservedOnly",
  round: "scans.countRound",
  build: "scans.countBuild",
  build_resolved: "scans.countBuildResolved",
  building: "scans.countBuilding",
  result: "scans.countResult",
};

/** 台账里的计数说人话；没有计数就写「-」，不写 0（0 会被读成「这一轮很干净」）。
 *  watch 轮还带 round/build/building/result：布尔翻成是/否，字符串（SUCCESS 等）原样带上。 */
function countsText(c: ScanCounts | null | undefined): string {
  if (!c) return "-";
  const parts = Object.entries(c)
    .filter(([k]) => k !== "plan_id")
    .map(([k, v]) => {
      const label = COUNT_LABELS[k] ? t(COUNT_LABELS[k]) : k;
      if (typeof v === "boolean") return `${label} ${v ? t("scans.countYes") : t("scans.countNo")}`;
      if (v === null || v === undefined || v === "") return label;
      return `${label} ${v}`;
    });
  return parts.length ? parts.join(" · ") : "-";
}

function execDesc(e: InspectionExec): string {
  const parts = [
    e.fire_reason === "manual" ? t("scans.execManual") : t("scans.execScheduled"),
    e.watched ? t("scans.execWatched") : t("scans.execPipelineCount", { n: e.pipelines.length }),
    countsText(e.counts),
    fmtTime(e.started_at, "md"),
  ];
  const err = e.error as { code?: string; detail?: string } | null;
  if (err?.code) parts.push(`${err.code}: ${String(err.detail ?? "").slice(0, 90)}`);
  return parts.join(" · ");
}

function pipelineSummary(p: InspectionPlan): string {
  const names = p.pipelines.slice(0, 3).map(pipeLabel).join(" · ");
  const more =
    p.pipelines.length > 3 ? t("scans.moreCount", { n: p.pipelines.length }) : "";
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
    message.success(
      t("scans.envCreatedMsg", {
        name: created.name,
        state: created.has_token ? t("scans.tokenSaved") : t("scans.tokenNotConfigured"),
      }),
    );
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

/** 保存形状：条目 {url, build?, env_id?}，url 必须有。两类表单分别产出：
 *  传统 = 芯片/手填多条地址，全部 build=null（窗口扫描）；
 *  triager = 单个手填地址 + 必填构建号（数字或 auto）。
 *  后端仍按 build 有无分流（parse_plan_entry 兜底 422）。 */
function buildTriagerItem(
  raw: string,
  token: string,
  problems: string[],
): InspectionPipelineItem | null {
  const url = raw.trim();
  if (!/^https?:\/\//i.test(url)) {
    problems.push(t("scans.urlRequired"));
    return null;
  }
  const bt = token.trim();
  if (!bt) {
    problems.push(t("scans.triagerNeedBuild"));
    return null;
  }
  let build: number | "auto";
  if (/^auto$/i.test(bt)) build = "auto";
  else if (/^\d+$/.test(bt) && Number(bt) >= 1) build = Number(bt);
  else {
    problems.push(t("scans.badBuildToken", { name: url, token: bt }));
    return null;
  }
  return { url, build };
}

const planEntryDraft = computed<{ items: InspectionPipelineItem[]; problems: string[] }>(() => {
  const problems: string[] = [];
  const items: InspectionPipelineItem[] = [];

  if (fKind.value === "triager") {
    const it = buildTriagerItem(fTriagerUrl.value, fTriagerBuild.value, problems);
    if (it) items.push(it);
    return { items, problems: Array.from(new Set(problems)) };
  }

  const seen = new Set<string>();
  for (const name of selectedPipelines.value) {
    const url = resolveUrl(name, fEnvId.value, pipelines.value);
    if (!url) {
      problems.push(t("scans.unresolvedUrl", { name }));
      continue;
    }
    if (seen.has(url)) continue;
    seen.add(url);
    const item: InspectionPipelineItem = { url, build: null };
    if (fEnvId.value) item.env_id = fEnvId.value;
    items.push(item);
  }
  return { items, problems: Array.from(new Set(problems)) };
});

/** triager 刷新：拿用户填的地址去拉最近构建，成功就把最新一个填进构建号。 */
async function refreshTriagerBuilds() {
  if (buildsLoading.value) return;
  const url = fTriagerUrl.value.trim();
  if (!/^https?:\/\//i.test(url)) {
    buildsNote.value = { ok: false, text: t("scans.urlRequired") };
    return;
  }
  buildsLoading.value = true;
  try {
    const r = await api.jenkinsBuilds(url, fEnvId.value);
    triagerBuilds.value = r.builds ?? [];
    if (!r.ok) {
      buildsNote.value = { ok: false, text: r.error ?? t("scans.buildsErr") };
    } else if (!triagerBuilds.value.length) {
      buildsNote.value = { ok: false, text: t("scans.buildsEmpty") };
    } else {
      const latest = triagerBuilds.value[0];
      fTriagerBuild.value = String(latest.number);
      buildsNote.value = { ok: true, text: t("scans.buildsOk", { n: triagerBuilds.value.length }) };
      // 拉到列表就直接展开菜单：用户的下一步动作就是挑号
      buildListOpen.value = true;
    }
  } catch (e) {
    triagerBuilds.value = [];
    buildsNote.value = { ok: false, text: (e as Error).message };
  } finally {
    buildsLoading.value = false;
  }
}

async function savePlan() {
  if (saving.value) return;
  const draft = planEntryDraft.value;
  if (draft.problems.length) {
    submitAttempted.value = true;
    message.error(draft.problems[0]);
    return;
  }
  saving.value = true;
  const body = {
    name: fName.value.trim(),
    pipelines: draft.items,
    strategy: fStrategy.value,
    params: buildParams(),
    lookback: fLookback.value,
    enabled: fEnabled.value,
  };
  try {
    if (editingId.value) {
      const updated = await api.updateInspection(editingId.value, body);
      message.success(
        t("scans.planUpdatedMsg", { name: updated.name, strategy: updated.strategy_text }),
      );
    } else {
      const created = await api.createInspection(body);
      message.success(
        t("scans.planCreatedMsg", { name: created.name, strategy: created.strategy_text }),
      );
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
    if (r.status === "done" || r.status === "watching") {
      // watching = 盯构建计划复查了一轮，job 还在跑：下一轮已按策略排上
      message.success(
        r.status === "watching"
          ? t("scans.runWatching", { name: p.name, counts: countsText(r.counts) })
          : t("scans.runDone", { name: p.name, status: r.status, counts: countsText(r.counts) }),
      );
    } else {
      message.error(
        t("scans.runFailed", {
          name: p.name,
          status: r.status,
          code: err?.code ?? "",
          detail: String(err?.detail ?? "").slice(0, 120),
        }),
      );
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
    message.success(
      updated.enabled
        ? t("scans.planEnabledMsg", { name: updated.name })
        : t("scans.planDisabledMsg", { name: updated.name }),
    );
    await loadAll();
  } catch (e) {
    message.error((e as Error).message);
  }
}

async function removePlan(p: InspectionPlan) {
  if (!window.confirm(t("scans.deleteConfirm", { name: p.name }))) return;
  try {
    await api.deleteInspection(p.plan_id);
    message.success(t("scans.deletedMsg", { name: p.name }));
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

/** 一次性巡检同样只收 {url, env_id?}（不带 build）：手填 URL 原样，名字按环境/清单解析；
 *  拼不出地址的条目不静默丢——列出来挡住下发。 */
const manualSelection = computed<{ items: InspectionPipelineItem[]; unresolved: string[] }>(() => {
  const items: InspectionPipelineItem[] = [];
  const unresolved: string[] = [];
  const seen = new Set<string>();
  const push = (raw: string) => {
    const s = raw.trim();
    if (!s) return;
    const url = resolveUrl(s, manualEnvId.value, manualPipelinesList.value);
    if (!url) {
      unresolved.push(s);
      return;
    }
    if (seen.has(url)) return;
    seen.add(url);
    const item: InspectionPipelineItem = { url, build: null };
    if (manualEnvId.value) item.env_id = manualEnvId.value;
    items.push(item);
  };
  manualPipelines.value.forEach(push);
  manualUrls.value.split("\n").forEach(push);
  return { items, unresolved };
});

async function runOnce() {
  if (manualRunning.value) return;
  const sel = manualSelection.value;
  if (sel.unresolved.length) {
    message.error(t("scans.unresolvedUrl", { name: sel.unresolved.join(", ") }));
    return;
  }
  manualRunning.value = true;
  try {
    const r = await api.runScan({
      lookback: manualLookback.value,
      pipelines: sel.items.length ? sel.items : undefined,
      wait: true,
    });
    const split = r.tasks?.length
      ? t("scans.scanSplit", { tasks: r.tasks.length })
      : "";
    // 空观测告警（2026-12-11 根因回归）：固定失败构建滑出 lookback 窗口后，每次手动
    // run 都是 observed=0 / tasks_created=0 而 scan 照样 done——静默成功会让人以为
    // 「点了没生效」。必须显式警告并给出可执行动作（调大窗口 / 确认有新失败构建）。
    if ((r.counts?.observed ?? 0) === 0) {
      message.warning(
        t("scans.scanEmptyWarning", {
          scanId: r.scan_id,
          counts: countsText(r.counts),
          lookback: manualLookback.value,
        }) + split,
      );
    } else {
      message.success(
        t("scans.scanRoundMsg", { scanId: r.scan_id, status: r.status, counts: countsText(r.counts) }) +
          split,
      );
    }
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
      :title="t('scans.title')"
      :subtitle="t('scans.subtitle')"
      :hint="t('scans.tickHint', { n: tickS })"
    >
      <template #actions>
        <button class="btn-icon" type="button" @click="loadAll" :disabled="loading">
          <Icon name="refresh" :size="18" :label="t('common.refresh')" />
        </button>
        <button class="btn-secondary" type="button" @click="formOpen ? closeForm() : openCreate()">
          <Icon name="plus" :size="16" />
          {{ formOpen ? t("scans.collapseForm") : t("scans.newPlan") }}
        </button>
      </template>
    </PageHeader>

    <!-- 数据源状态：这一行决定「巡检读到的是 Jenkins 真值还是夹具」 -->
    <p class="source-line">
      <template v-if="!jenkins">{{ t("scans.jenkinsReading") }}</template>
      <template v-else-if="jenkins.configured && jenkins.reachable">
        {{ t("scans.jenkinsConnected", { jobs: jenkins.jobs, server: jenkins.server }) }}
        <span v-if="jenkins.jenkins_version" class="muted">· {{ jenkins.jenkins_version }}</span>
      </template>
      <template v-else-if="!jenkins.configured">
        <Icon name="warning" :size="14" /> {{ t("scans.jenkinsNotConfigured") }}
      </template>
      <template v-else>
        <Icon name="warning" :size="14" />
        {{ t("scans.jenkinsUnreachable", { code: jenkins.error?.code ?? "unreachable" }) }} ·
        {{ jenkins.detail ?? textOf(jenkins.error) }}
      </template>
    </p>

    <p v-if="error" class="err">{{ error }}</p>
    <p v-if="!schedulerEnabled" class="err-hint">
      {{ t("scans.schedulerOff") }}
    </p>

    <!-- 新建 / 编辑：弹出层（点遮罩或「取消」关闭），页面其余部分不动 -->
    <div v-if="formOpen" class="modal-mask" @click.self="closeForm">
    <section class="form modal" role="dialog" aria-modal="true"
      :aria-label="editingId ? t('scans.editPlan') : t('scans.newPlan')">
      <header class="modal-head">
        <SectionHeader :title="editingId ? t('scans.editPlan') : t('scans.newPlan')" />
        <button class="icon-btn" type="button" :aria-label="t('common.close')" @click="closeForm">
          <Icon name="close" :size="16" />
        </button>
      </header>

      <div class="field">
        <span class="field-label">{{ t("scans.name") }}</span>
        <input v-model="fName" class="input" :placeholder="t('scans.namePlaceholder')" maxlength="80" />
      </div>

      <!-- 计划分类：传统（窗口扫描，可多条）/ triager（盯一个构建，自动停） -->
      <div class="field column">
        <span class="field-label">{{ t("scans.planKind") }}</span>
        <div class="chips">
          <button
            class="chip"
            type="button"
            :aria-pressed="fKind === 'classic'"
            @click="fKind = 'classic'"
          >
            {{ t("scans.kindClassic") }}
          </button>
          <button
            class="chip"
            type="button"
            :aria-pressed="fKind === 'triager'"
            @click="fKind = 'triager'"
          >
            {{ t("scans.kindTriager") }}
          </button>
        </div>
        <span class="field-note">
          {{ fKind === "classic" ? t("scans.kindClassicNote") : t("scans.kindTriagerNote") }}
        </span>
      </div>

      <!-- ① Jenkins 环境 + ② pipeline 多选：仅传统巡检（triager 用下面的一行式简化区） -->
      <template v-if="fKind === 'classic'">
      <!-- ① Jenkins 环境：下拉选已有 + 内联新建子表单 + 连通性测试（三层的第一层） -->
      <div class="field column">
        <span class="field-label">{{ t("scans.jenkinsEnv") }}</span>
        <div class="env-picker">
          <select v-model="fEnvId" class="input env-select">
            <option :value="null">{{ t("scans.envNotSpecified") }}</option>
            <option v-for="e in envs" :key="e.env_id" :value="e.env_id">
              {{ e.name }} · {{ e.base_url }}{{ e.has_token ? "" : t("scans.tokenMissing") }}
            </option>
          </select>
          <button class="btn-secondary" type="button" :disabled="!fEnvId || envTesting" @click="testEnv">
            {{ envTesting ? t("scans.testing") : t("scans.testConnection") }}
          </button>
          <button class="link-btn" type="button" @click="newEnvOpen = !newEnvOpen">
            <Icon name="plus" :size="14" /> {{ t("scans.newEnv") }}
          </button>
        </div>
        <p v-if="envTest" :class="['env-test-result', envTest.ok ? 'ok' : 'bad']">
          <Icon :name="envTest.ok ? 'check' : 'warning'" :size="13" />
          {{ envTest.ok ? t("scans.envTestOk", { n: envTest.jobs }) : (envTest.error ?? t("scans.envTestFail")) }}
        </p>
        <div v-if="newEnvOpen" class="env-new">
          <div class="env-new-grid">
            <input v-model="ne.name" class="input" :placeholder="t('scans.newEnvNamePlaceholder')" maxlength="40" />
            <input v-model="ne.base_url" class="input" :placeholder="t('scans.newEnvUrlPlaceholder')" />
            <input v-model="ne.user" class="input" :placeholder="t('scans.newEnvUserPlaceholder')" />
            <input v-model="ne.token" class="input" type="password" :placeholder="t('scans.newEnvTokenPlaceholder')" autocomplete="new-password" />
          </div>
          <div class="env-new-foot">
            <span class="field-note">{{ t("scans.tokenNote") }}</span>
            <button class="btn-primary sm" type="button" :disabled="neSaving" @click="createEnv">
              {{ neSaving ? t("scans.envCreating") : t("scans.createAndSelect") }}
            </button>
          </div>
        </div>
      </div>

      <div class="field column">
        <span class="field-label">{{ t("scans.fieldPipelines") }}{{ fEnvId ? t("scans.inThisEnv") : "" }}</span>
        <input v-model="pipelineQuery" class="input jobs" :placeholder="t('scans.searchPipelinePlaceholder')" />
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
          <span v-if="!pipelineChoices.length" class="field-note">{{ t("scans.noMatch") }}</span>
        </div>
        <p v-else class="field-note">
          <Icon name="warning" :size="13" />
          {{
            pipelines
              ? t("scans.pipelinesLoadFailed", {
                  err: pipelines.error ?? pipelines.message ?? t("scans.jenkinsNotConfiguredShort"),
                })
              : t("scans.pipelinesLoading")
          }}
          {{ t("scans.fullnameHint") }}
        </p>
        <div v-if="selectedPipelines.length" class="chips">
          <button
            v-for="name in selectedPipelines"
            :key="name"
            class="chip picked"
            type="button"
            @click="dropPipeline(name)"
          >
            {{ name }} <Icon name="close" :size="13" :label="t('scans.remove')" />
          </button>
        </div>
        <input v-model="fManual" class="input jobs" :placeholder="t('scans.manualPipelinePlaceholder')" />
        <span class="field-note">{{ t("scans.pipelineMaxNote") }}</span>
        <!-- ③ 地址 + 构建号：每条已选展示将下发的完整地址；填了构建号就变成「盯这个构建」 -->
        <div v-if="selectedPipelines.length" class="addr-preview">
          <span class="field-label">{{ t("scans.dispatchAddresses") }}</span>
          <ul class="addr-list">
            <li v-for="name in selectedPipelines" :key="name" class="addr-row">
              <span class="addr mono" :class="{ bad: !pipelineAddress(name) }">
                {{ pipelineAddress(name) || t("scans.unresolvedShort") }}
              </span>
            </li>
          </ul>
          <p v-if="submitAttempted && planEntryDraft.problems.length" class="build-err">
            {{ planEntryDraft.problems.join(", ") }}
          </p>
        </div>
      </div>
      </template>

      <!-- triager：一个地址输入框 + 构建号（输入框带下拉、允许直接输入）+ 刷新按钮 -->
      <div v-if="fKind === 'triager'" class="field column">
        <span class="field-label">{{ t("scans.triagerUrl") }}</span>
        <input v-model="fTriagerUrl" class="input wide" :placeholder="t('scans.triagerUrlPlaceholder')" />
        <div class="build-pick">
          <div class="build-combo" @focusoutside="buildListOpen = false">
            <input
              v-model="fTriagerBuild"
              class="input build"
              :placeholder="t('scans.triagerBuildPlaceholder')"
              maxlength="12"
              autocomplete="off"
              :aria-expanded="buildListOpen"
              @click="triagerBuilds.length ? (buildListOpen = true) : null"
              @keydown.esc="buildListOpen = false"
            />
            <button
              class="caret-btn"
              type="button"
              :disabled="!triagerBuilds.length"
              :aria-label="t('scans.buildsPickAria')"
              @click="buildListOpen = !buildListOpen"
            >
              <Icon name="chevronDown" :size="14" />
            </button>
            <ul v-if="buildListOpen && triagerBuilds.length" class="build-menu" role="listbox">
              <li v-for="b in triagerBuilds" :key="b.number">
                <button
                  type="button"
                  class="build-opt"
                  :class="{ on: fTriagerBuild === String(b.number) }"
                  @click="pickBuild(b)"
                >
                  <span class="mono">#{{ b.number }}</span>
                  <span class="bstat" :class="{ run: b.building, fail: b.result === 'FAILURE' || b.result === 'ABORTED', ok: b.result === 'SUCCESS' }">
                    {{ buildStatusText(b) }}
                  </span>
                </button>
              </li>
            </ul>
          </div>
          <button class="btn-secondary" type="button" :disabled="buildsLoading" @click="refreshTriagerBuilds">
            {{ buildsLoading ? t("scans.buildsLoading") : t("scans.buildsRefresh") }}
          </button>
        </div>
        <p v-if="buildsNote" :class="buildsNote.ok ? 'field-note' : 'build-err'">
          {{ buildsNote.text }}
        </p>
        <p v-if="submitAttempted && planEntryDraft.problems.length" class="build-err">
          {{ planEntryDraft.problems.join(", ") }}
        </p>
      </div>

      <div class="field">
        <span class="field-label">{{ t("scans.strategy") }}</span>
        <div class="chips">
          <button
            v-for="s in STRATEGY_LABELS"
            :key="s.value"
            class="chip"
            type="button"
            :aria-pressed="fStrategy === s.value"
            @click="fStrategy = s.value"
          >
            {{ t(s.labelKey) }}
          </button>
        </div>
      </div>

      <div v-if="fStrategy === 'interval'" class="field">
        <span class="field-label">{{ t("scans.interval") }}</span>
        <div class="chips">
          <button
            v-for="it in INTERVALS"
            :key="it.value"
            class="chip"
            type="button"
            :aria-pressed="fInterval === it.value"
            @click="fInterval = it.value"
          >
            {{ t(it.labelKey) }}
          </button>
        </div>
        <input v-model.number="fInterval" class="input num" type="number" min="30" max="2592000" />
        <span class="field-note">{{ t("scans.intervalNote") }}</span>
      </div>

      <div v-if="fStrategy === 'daily'" class="field">
        <span class="field-label">{{ t("scans.strategyDaily") }}</span>
        <input v-model="fDailyAt" class="input num" type="time" />
        <span class="field-note">{{ t("scans.judgeDaily", { tz: browserTz || t("scans.byBrowser") }) }}</span>
      </div>

      <div v-if="fStrategy === 'at'" class="field">
        <span class="field-label">{{ t("scans.atTime") }}</span>
        <input v-model="fAt" class="input wide" type="datetime-local" />
        <span class="field-note">{{ t("scans.judgeOnce", { tz: browserTz || t("scans.byBrowser") }) }}</span>
      </div>

      <div v-if="fStrategy === 'cron'" class="field">
        <span class="field-label">cron</span>
        <input v-model="fCron" class="input wide" :placeholder="t('scans.cronFieldsPlaceholder')" />
        <span class="field-note">
          {{ t("scans.judgeCron", { tz: browserTz || t("scans.byBrowser") }) }}
        </span>
      </div>

      <div v-if="fStrategy === 'once'" class="field">
        <span class="field-note">{{ t("scans.onceNote") }}</span>
      </div>

      <div v-if="fKind === 'classic'" class="field">
        <span class="field-label">{{ t("scans.lookback") }}</span>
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
        <span class="field-note">{{ t("scans.lookbackNote") }}</span>
      </div>

      <div class="field">
        <span class="field-label">{{ t("scans.autoInspect") }}</span>
        <button class="chip" type="button" :aria-pressed="fEnabled" @click="fEnabled = !fEnabled">
          {{ fEnabled ? t("scans.stateEnabled") : t("scans.stateDisabled") }}
        </button>
        <span class="field-note">{{ t("scans.toggleNote") }}</span>
      </div>

      <div class="field">
        <button class="btn-primary" type="button" @click="savePlan" :disabled="saving">
          {{ saving ? t("common.saving") : editingId ? t("scans.saveChanges") : t("scans.savePlan") }}
        </button>
        <button class="btn-secondary" type="button" @click="closeForm">{{ t("common.cancel") }}</button>
      </div>
    </section>
    </div>

    <!-- 计划列表 -->
    <SectionHeader :title="t('scans.plansSection')" :count="plans.length" />
    <div v-if="loading && !plans.length" class="list">
      <div v-for="i in 3" :key="i" class="skeleton row-skeleton" />
    </div>
    <EmptyState
      v-else-if="!plans.length"
      :title="t('scans.plansEmptyTitle')"
      :hint="t('scans.plansEmptyHint')"
    >
      <template #action>
        <button class="btn-secondary" type="button" @click="openCreate">{{ t("scans.newPlan") }}</button>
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
          <span class="badge-group">
            <StatusTag :value="p.enabled ? 'ready' : 'skipped'" :label="p.enabled ? t('scans.stateEnabled') : t('scans.stateDisabled')" />
            <StatusTag
              v-if="p.watched"
              :value="p.enabled && p.watch_state ? 'running' : p.enabled ? 'ready' : 'skipped'"
              :label="watchSummary(p)"
            />
          </span>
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
              {{ runningIds.has(p.plan_id) ? t("scans.dispatching") : t("scans.runNow") }}
            </button>
            <button class="row-btn" type="button" @click="toggleEnabled(p)">
              {{ p.enabled ? t("scans.actionDisable") : t("scans.actionEnable") }}
            </button>
            <button class="row-btn" type="button" @click="openEdit(p)">{{ t("common.edit") }}</button>
            <button class="row-btn danger" type="button" @click="removePlan(p)">{{ t("common.delete") }}</button>
          </span>
        </template>
      </ListItem>
      <p class="field-note">
        {{ t("scans.runNowNote") }}
      </p>
    </div>

    <!-- 执行台账 -->
    <SectionHeader :title="t('scans.recentExecs')" :count="execs.length" />
    <EmptyState v-if="!execs.length" :title="t('scans.execsEmptyTitle')" :hint="t('scans.execsEmptyHint')" />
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
        {{ t("scans.execLedgerNote") }}
      </p>
    </div>

    <!-- 扫描台账（含夹具那类）：点行展开该轮的 task 拆分明细 -->
    <SectionHeader :title="t('scans.scanLedger')" :count="scans.length" />
    <EmptyState v-if="!scans.length" :title="t('scans.scansEmptyTitle')" :hint="t('scans.scansEmptyHint')" />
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
            <span class="scan-expand" aria-hidden="true">{{ expandedScanId === s.scan_id ? t("scans.collapse") : t("scans.breakdown") }}</span>
            <StatusTag :value="s.status" />
          </template>
        </ListItem>
        <div v-if="expandedScanId === s.scan_id" class="scan-tasks">
          <p v-if="scanTasksLoading" class="field-note">{{ t("scans.breakdownLoading") }}</p>
          <template v-else-if="scanTasks.length">
            <p v-for="task in scanTasks" :key="task.task_id" class="scan-task mono">
              <StatusTag :value="task.status" />
              <span class="scan-task-pipeline">{{ task.pipeline }}</span>
              <span class="scan-task-meta">
                {{ task.source }} · {{ t("scans.taskProgress", { pct: taskProgressPct(task) ?? 0 }) }}
              </span>
              <span class="scan-task-id">{{ task.task_id }}</span>
            </p>
            <p class="field-note">{{ t("scans.taskSplitNote") }}</p>
          </template>
          <p v-else class="field-note">{{ t("scans.noTaskNote") }}</p>
        </div>
      </template>
    </div>

    <!-- 一次性巡检：选 pipeline 或手填 URL，每个 pipeline 拆一个 task -->
    <section class="form manual">
      <SectionHeader :title="t('scans.oneOffTitle')" />
      <p class="field-note">{{ t("scans.oneOffNote") }}</p>
      <div class="field column">
        <span class="field-label">{{ t("scans.jenkinsEnv") }}</span>
        <select v-model="manualEnvId" class="input env-select">
          <option :value="null">{{ t("scans.envNotSpecified") }}</option>
          <option v-for="e in envs" :key="e.env_id" :value="e.env_id">
            {{ e.name }} · {{ e.base_url }}{{ e.has_token ? "" : t("scans.tokenMissing") }}
          </option>
        </select>
      </div>
      <div class="field column">
        <span class="field-label">{{ t("scans.pullFromJenkins") }}</span>
        <input v-model="manualPipelineQuery" class="input jobs" :placeholder="t('scans.searchPipelineShortPlaceholder')" />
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
          <span v-if="!manualPipelineChoices.length" class="field-note">{{ t("scans.noMatch") }}</span>
        </div>
        <p v-else class="field-note">
          <Icon name="warning" :size="13" />
          {{
            manualPipelinesList
              ? t("scans.pipelinesFetchFailed", {
                  err:
                    manualPipelinesList.error ??
                    manualPipelinesList.message ??
                    t("scans.jenkinsNotConfiguredShort"),
                })
              : t("scans.pipelinesLoading")
          }}
          {{ t("scans.pickEnvOrManual") }}
        </p>
        <div v-if="manualPipelines.length" class="chips">
          <button
            v-for="name in manualPipelines"
            :key="name"
            class="chip picked"
            type="button"
            @click="toggleManualPipeline(name)"
          >
            {{ name }} <Icon name="close" :size="13" :label="t('scans.remove')" />
          </button>
        </div>
      </div>
      <div class="field column">
        <label class="field-label" for="manual-urls">{{ t("scans.manualUrlsLabel") }}</label>
        <textarea
          id="manual-urls"
          v-model="manualUrls"
          class="input jobs urls"
          rows="3"
          :placeholder="t('scans.manualUrlsPlaceholder')"
        />
      </div>
      <div class="field">
        <span class="field-label">{{ t("scans.lookback") }}</span>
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
          {{ manualRunning ? t("scans.inspecting") : t("scans.manualRun") }}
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
/* 新建 / 编辑弹层：遮罩 + 卡片（同 BusQueueDialog 口径） */
.modal-mask {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: flex-start;
  justify-content: center;
  padding: var(--sp-32) var(--sp-24);
  background: rgba(15, 17, 21, 0.35);
  backdrop-filter: blur(8px);
}
.form.modal {
  margin-top: 0;
  width: min(760px, 94vw);
  max-height: 90vh;
  overflow: auto;
  padding: var(--sp-24);
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 14px;
  box-shadow: 0 18px 48px rgba(0, 0, 0, 0.28);
}
.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-12);
}
.icon-btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  width: 28px;
  height: 28px;
  border: none;
  border-radius: 8px;
  background: transparent;
  color: var(--text-secondary, inherit);
  cursor: pointer;
}
.icon-btn:hover {
  background: var(--surface-selected);
}
.build-pick {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
}
/* 构建号自绘 combobox：输入框可手填，箭头/刷新后弹菜单可挑号（datalist 会把候选
 * 按当前值过滤掉，选中最新号后其他号就再也点不出来，所以不用原生 datalist） */
.build-combo {
  position: relative;
  display: flex;
  align-items: center;
}
.build-combo .input.build {
  padding-right: 34px;
}
.caret-btn {
  position: absolute;
  right: 4px;
  display: flex;
  align-items: center;
  justify-content: center;
  width: 26px;
  height: 26px;
  border: none;
  border-radius: 7px;
  background: transparent;
  color: var(--text-muted, #6b7280);
  cursor: pointer;
}
.caret-btn:hover:not(:disabled) {
  background: var(--surface-hover-rail, #eef0f2);
}
.caret-btn:disabled {
  opacity: 0.4;
  cursor: default;
}
.build-menu {
  position: absolute;
  top: calc(100% + 6px);
  left: 0;
  z-index: 20;
  width: 240px;
  max-height: 260px;
  overflow: auto;
  margin: 0;
  padding: 4px;
  list-style: none;
  background: var(--bg, #fff);
  border: 1px solid var(--border);
  border-radius: 10px;
  box-shadow: 0 12px 32px rgba(15, 17, 21, 0.18);
}
.build-opt {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-8);
  width: 100%;
  padding: var(--sp-6, 6px) var(--sp-10, 10px);
  border: none;
  border-radius: 7px;
  background: transparent;
  font-size: inherit;
  text-align: left;
  cursor: pointer;
}
.build-opt:hover {
  background: var(--surface-hover-rail, #eef0f2);
}
.build-opt.on {
  background: var(--accent-bg, #ecf1fc);
}
.build-opt .bstat {
  font-size: 12px;
  color: var(--text-muted, #6b7280);
}
.build-opt .bstat.run {
  color: var(--accent-strong, #2f63d9);
}
.build-opt .bstat.fail {
  color: var(--danger, #cf4a4a);
}
.build-opt .bstat.ok {
  color: #1a7f37;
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
/* 地址行：↳ 地址 …… [构建号输入]；拼不出地址标红（url 是硬要求） */
.addr-row {
  display: flex;
  align-items: center;
  gap: var(--sp-8, 8px);
}
.addr-row::before { content: "↳ "; }
.addr { flex: 1; min-width: 0; }
.addr.bad { color: var(--danger, #d64545); }
.build {
  width: 150px;
  flex: none;
  font-family: var(--font-mono);
  font-size: var(--fs-aux, 13px);
}
.build-err {
  margin: 4px 0 0;
  font-size: var(--fs-aux, 13px);
  color: var(--danger, #d64545);
  word-break: break-all;
}
.badge-group {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-6, 6px);
  flex-wrap: wrap;
  justify-content: flex-end;
}
</style>
