<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useDialog, useMessage } from "naive-ui";
import PageLayout from "../components/ui/PageLayout.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";
import TabsBar from "../components/ui/TabsBar.vue";
import SpecSwitch from "../components/ui/SpecSwitch.vue";
import StatusTag from "../components/ui/StatusTag.vue";
import ListItem from "../components/ui/ListItem.vue";
import Icon from "../components/ui/Icon.vue";
import { api, ApiError } from "../api/client";
import type {
  ReviewBreakpoint,
  ReviewPause,
  ReviewPauseStats,
  TaskPause,
  TaskRow,
} from "../api/types";
import { fmtTime } from "../utils/format";
import { sortTasksByTimeDesc, taskStages, type StageCell } from "../utils/stageChain";
import { t } from "../i18n";

/** 检查点与暂停（review-pauses 分支）：
 *  - 上半：选中任务的阶段链（链 = 编排层 progress.plan_steps，本页不造链），
 *    横线（入边）点击 = 设/拆断点（per-task per-step，已完成步骤后端拒绝，禁点），
 *    线中点常驻 ghost 胶囊钮做发现性引导（hover 转 accent + 白底气泡 tooltip），
 *    首次进入有聚光灯引导（localStorage 记忆，看过不再出现），圆圈只做状态展示；
 *    「等待审核」也挂在入边（暂停发生在该步派发前，不是节点跑完待审）：
 *    实色橙章盖在胶囊钮上 + pill 挂横线下方正中；节点圆圈只反映真实运行状态，
 *    没跑过的步骤不背「等待审核」（2026-12-10 改，回归见 tests/css-regression.mjs）；
 *  - 下半：暂停台账收件箱，waiting 行展开可 confirm / override / reject（写接口，二次确认）；
 *    台账行用 ListItem dense 紧凑态：暂停元信息并入标题行、暂停章与文字同高（2026-12-10 截图反馈）；
 *    「全部」tab 按当前任务过滤，终态任务自动切「全部」回放暂停史；
 *    断点命中即拆后，入边由深灰「×N」历史章标记曾在此暂停（数据 = 台账 done 行）。
 *  断点是一次性的：命中即拆（graph 命中即 delete_breakpoint），同一步再进入不会二次暂停。 */

const REFRESH_MS = 3000;
const ACTOR_KEY = "iqe.ui.reviewActor";
const TOUR_KEY = "iqe.ui.chainTourSeen";
/** 与后端 graph.py TERMINAL_STATUSES 同源：终态任务台账自动切「全部」 */
const TERMINAL_TASK_STATUSES = new Set(["blocked", "closed", "closed_rejected"]);

const tasks = ref<TaskRow[]>([]);
/** 「待复核」收件箱数据源：只拉全局 waiting（上限 200，见下方注释）。 */
const pauses = ref<ReviewPause[]>([]);
/** 「全部」tab / 历史章 / 入边等待章的数据源：选中任务的台账全量回放（A5 端点，旧→新）。
 *  不再用全局列表客户端过滤——台账超 200 行时老任务记录会整段跌出全局窗口（R8 缺陷）。 */
const taskPauses = ref<TaskPause[]>([]);
const bps = ref<ReviewBreakpoint[]>([]);
const stats = ref<ReviewPauseStats | null>(null);
/** 任务 → 台账行数（waiting+done，counts 端点聚合）：下拉「暂停×N」徽标数据源。
 *  辅助信息，拉取失败静默置空，不阻塞主数据。 */
const countsByTask = ref<Map<string, number>>(new Map());
const selectedId = ref("");
const tab = ref<"waiting" | "all">("waiting");
const auto = ref(true);
const busy = ref(false);
const expanded = ref("");
const loadError = ref("");
const overrideDraft = ref<Record<string, string>>({});
const reasonDraft = ref<Record<string, string>>({});

function readActor(): string {
  try {
    return localStorage.getItem(ACTOR_KEY) ?? "";
  } catch {
    return "";
  }
}
const actor = ref(readActor());
function saveActor(): void {
  try {
    localStorage.setItem(ACTOR_KEY, actor.value.trim());
  } catch {
    /* ignore */
  }
}

const dialog = useDialog();
const msg = useMessage();

/** review-pauses API 的错误码 → 本页 i18n 文案。
 *  后端 detail 是稳定错误码（字符串码，或带动态参数的 {code, ...} 对象），
 *  文案在这里按当前界面语言出——detail 里不背中英句子，切语言不再漏翻。 */
const ERR_KEYS: Record<string, string> = {
  review_not_ready: "checkpoints.err.reviewNotReady",
  task_not_advancing: "checkpoints.err.taskNotAdvancing",
  invalid_resume_request: "checkpoints.err.invalidResume",
  reject_no_output: "checkpoints.err.rejectNoOutput",
  override_requires_output: "checkpoints.err.overrideNeedsOutput",
  decision_immutable: "checkpoints.err.decisionImmutable",
  task_not_waiting_review: "checkpoints.err.taskNotWaiting",
  pause_not_waiting: "checkpoints.err.pauseNotWaiting",
};

function errLocal(e: unknown): string {
  if (!(e instanceof ApiError)) return String(e);
  const d = e.payload?.detail;
  if (d && typeof d === "object") {
    const { code, ...params } = d as { code?: string } & Record<string, string>;
    const key = code ? ERR_KEYS[code] : undefined;
    if (key) return t(key, params);
  }
  return e.message;
}

const selectedTask = computed(() => tasks.value.find((x) => x.task_id === selectedId.value) ?? null);
const chain = computed(() => (selectedTask.value ? taskStages(selectedTask.value) : []));
const bpSteps = computed(() => new Set(bps.value.map((b) => b.step_id)));
const waitingCount = computed(() => pauses.value.filter((p) => p.status === "waiting").length);
/** 最老 waiting 行距今时长；与 /metrics 的 review_pauses_oldest_waiting_seconds 同源口径。 */
const oldestWaitLabel = computed(() => {
  const waiting = pauses.value.filter((p) => p.status === "waiting");
  if (!waiting.length) return t("checkpoints.noWait");
  const oldest = Math.min(...waiting.map((p) => new Date(p.created_at).getTime()));
  const secs = Math.max(0, Math.floor((Date.now() - oldest) / 1000));
  if (secs < 60) return `${secs}s`;
  if (secs < 3600) return `${Math.floor(secs / 60)}m`;
  return `${Math.floor(secs / 3600)}h${Math.floor((secs % 3600) / 60)}m`;
});
const displayPauses = computed(() =>
  tab.value === "waiting" ? pauses.value : taskPauses.value,
);

/* —— 效能三口径内联 KPI（副标题行尾，hover 浮口径；效果稿 .run/metric-strip-demo/）—— */
function fmtPct(v: number): string {
  return `${Math.round(v * 100)}%`;
}
function fmtDur(secs: number | null): string {
  if (secs === null) return "-";
  const s = Math.round(secs);
  if (s < 60) return `${s}s`;
  return `${Math.floor(s / 60)}m${String(s % 60).padStart(2, "0")}s`;
}
/** null 指标整枚隐藏：hit_rate（全新库分母 0）、latency（无已裁决样本）、recovery（未扫描） */
const kpis = computed(() => {
  const st = stats.value;
  if (!st) return [];
  const items: { key: string; label: string; val: string; tip: string; ok: boolean }[] = [];
  if (st.hit_rate !== null) {
    items.push({
      key: "hit",
      label: t("checkpoints.kpiHit"),
      val: fmtPct(st.hit_rate),
      tip: t("checkpoints.kpiHitTip", {
        hits: st.hit_rate_factors?.hits ?? "-",
        placed: st.hit_rate_factors?.placed ?? "-",
      }),
      ok: false,
    });
  }
  const lat = st.latency_seconds;
  if (lat.p50 !== null) {
    items.push({
      key: "lat",
      label: t("checkpoints.kpiLatency"),
      val: fmtDur(lat.p50),
      tip: t("checkpoints.kpiLatencyTip", {
        p50: fmtDur(lat.p50),
        p90: fmtDur(lat.p90),
        samples: lat.samples,
      }),
      ok: false,
    });
  }
  const rec = st.recovery;
  if (rec.scanned > 0) {
    items.push({
      key: "rec",
      label: t("checkpoints.kpiRecovery"),
      val: rec.success_rate === null ? t("checkpoints.kpiNA") : fmtPct(rec.success_rate),
      tip: t("checkpoints.kpiRecoveryTip", { resumed: rec.resumed, scanned: rec.scanned }),
      ok: rec.success_rate !== null && rec.success_rate >= 0.9999,
    });
  }
  return items;
});
const tabs = computed(() => [
  { key: "waiting", label: t("checkpoints.tabWaiting") },
  { key: "all", label: t("checkpoints.tabAll") },
]);

function waitingFor(stepId: string): ReviewPause[] {
  return taskPauses.value.filter(
    (p) => p.step_id === stepId && p.status === "waiting",
  );
}

/** 已复核暂停（status=done）按步骤聚合：断点是一次性的、命中即拆，拆完线上无痕——
 *  用持久化的暂停台账回放「哪里停过」，链上入边画深灰「×N」历史章（2026-12-10 用户反馈）。
 *  数据源 = taskPauses（按任务全量），不能用全局窗口列表：台账一大历史章就丢。 */
const histByStep = computed(() => {
  const m = new Map<string, { n: number; latest: ReviewPause }>();
  for (const p of taskPauses.value) {
    if (p.status !== "done") continue;
    const cur = m.get(p.step_id);
    if (cur) {
      cur.n += 1;
      if (p.created_at > cur.latest.created_at) cur.latest = p;
    } else {
      m.set(p.step_id, { n: 1, latest: p });
    }
  }
  return m;
});

/** 该入边显示历史章的次数；断点在设或正在等待时让位（蓝虚线 / 橙章优先） */
function histOf(stepKey: string): number {
  if (bpSteps.value.has(stepKey) || waitingFor(stepKey).length) return 0;
  return histByStep.value.get(stepKey)?.n ?? 0;
}

function histTip(stepKey: string, stage: string): string {
  const h = histByStep.value.get(stepKey);
  if (!h) return "";
  const action = h.latest.decision?.action;
  return t("checkpoints.histTip", {
    n: h.n,
    step: stage,
    time: fmtTime(h.latest.created_at, "md"),
    action: action ? actionLabel(String(action)) : "-",
  });
}

async function loadBps(): Promise<void> {
  if (!selectedId.value) {
    bps.value = [];
    return;
  }
  try {
    bps.value = (await api.reviewBreakpoints(selectedId.value)).items;
  } catch (e) {
    loadError.value = t("checkpoints.loadFailed", { msg: errLocal(e) });
  }
}

/** 选中任务的台账全量回放（A5 交叉视图端点）：失败不白屏，走页头错误行。
 *  竞态守卫：切任务/快速连切时旧响应后到会覆盖新数据、旧任务的 ×N 历史章会短暂
 *  挂到新任务链上（终审 Important 项）——序号只认最新请求 + watch 切换即清空。 */
let taskPausesSeq = 0;
async function loadTaskPauses(): Promise<void> {
  const seq = ++taskPausesSeq;
  if (!selectedId.value) {
    taskPauses.value = [];
    return;
  }
  try {
    const items = (await api.taskPauses(selectedId.value)).items;
    if (seq === taskPausesSeq) taskPauses.value = items;
  } catch (e) {
    if (seq === taskPausesSeq) loadError.value = t("checkpoints.loadFailed", { msg: errLocal(e) });
  }
}

async function loadStats(): Promise<void> {
  try {
    stats.value = await api.reviewPauseStats();
  } catch {
    // 指标条拿不到就整条不显示，不占页头错误行——主功能（链 + 台账）不受影响
    stats.value = null;
  }
}

async function loadCounts(): Promise<void> {
  try {
    const items = (await api.reviewPauseCounts()).items;
    countsByTask.value = new Map(items.map((it) => [it.task_id, it.waiting + it.done]));
  } catch {
    countsByTask.value = new Map();
  }
}

async function load(): Promise<void> {
  try {
    const [tr, pr] = await Promise.all([
      api.tasks({ limit: 50 }),
      // 只拉全局 waiting（待复核收件箱 + 最老等待时长）。按任务回放已改走
      // A5 端点（loadTaskPauses），不再依赖全局窗口——全局列表有 limit 截断，
      // 老任务记录会跌出窗口（R8 缺陷），不许再当回放数据源用。
      api.reviewPauses("waiting", 200),
    ]);
    tasks.value = sortTasksByTimeDesc(tr.items);
    pauses.value = pr.items;
    loadError.value = "";
    if (auto.value) {
      // 粘性跟随（D 缺陷修复）：正看着的任务没进终态就一直保持，切语言/新任务到达
      // 不再把选中跳走。换选仅三种情况：① 无选中；② 当前任务终态；③ 出现 waiting_review
      // 任务（人工复核是最高优先级，粘性让位）。手动选择走 @change → auto=false，不受影响。
      const waiting = tasks.value.find((x) => x.status === "waiting_review");
      if (waiting) {
        if (waiting.task_id !== selectedId.value) selectedId.value = waiting.task_id;
      } else {
        const cur = tasks.value.find((x) => x.task_id === selectedId.value);
        const sticky = Boolean(selectedId.value) && Boolean(cur) && !TERMINAL_TASK_STATUSES.has(cur!.status);
        if (!sticky) {
          const next = tasks.value[0]?.task_id ?? "";
          if (next && next !== selectedId.value) selectedId.value = next;
        }
      }
    }
    await loadBps();
    void loadTaskPauses();
    void loadCounts();
    void loadStats();
  } catch (e) {
    loadError.value = t("checkpoints.loadFailed", { msg: errLocal(e) });
  }
}

watch(selectedId, () => {
  taskPauses.value = []; // 切任务即时清空：旧任务的历史章/等待章不许挂到新任务链上
  void loadBps();
  void loadTaskPauses();
});
watch(tab, () => void load());
/* 任务进终态后自动切「全部」并按当前任务过滤：待复核 tab 对终态任务永远为空，
   会让人误读成「没暂停过」（2026-12-10 用户实测反馈） */
watch(
  () => selectedTask.value?.status,
  (s) => {
    if (s && TERMINAL_TASK_STATUSES.has(s) && tab.value === "waiting") tab.value = "all";
  },
);

let timer: number | undefined;
onMounted(() => {
  void load();
  document.addEventListener("click", onDocClick);
  timer = window.setInterval(() => {
    if (document.hidden || !auto.value) return;
    void load();
  }, REFRESH_MS);
});
onBeforeUnmount(() => {
  window.clearInterval(timer);
  document.removeEventListener("click", onDocClick);
});

async function toggleBp(c: StageCell): Promise<void> {
  if (!selectedId.value || busy.value) return;
  // 已完成的步骤后端会 409（step_already_completed），直接禁点
  if (c.state === "done") return;
  busy.value = true;
  try {
    if (bpSteps.value.has(c.key)) {
      await api.deleteReviewBreakpoint(selectedId.value, c.key);
      msg.success(t("checkpoints.bpRemoved", { step: c.stage }));
    } else {
      await api.addReviewBreakpoint(selectedId.value, c.key);
      msg.success(t("checkpoints.bpAdded", { step: c.stage }));
    }
    await loadBps();
  } catch (e) {
    msg.error(errLocal(e));
  } finally {
    busy.value = false;
  }
}

function onTab(key: string): void {
  tab.value = key === "all" ? "all" : "waiting";
}

function setAuto(v: boolean): void {
  auto.value = v;
  if (v) void load();
}

function toggleExpand(p: ReviewPause): void {
  expanded.value = expanded.value === p.pause_id ? "" : p.pause_id;
}

function pauseTitle(p: ReviewPause): string {
  return `${p.task_id}#${p.gen} · ${p.step_id}`;
}
function pauseDesc(p: ReviewPause): string {
  if (p.decided_at) {
    return t("checkpoints.pauseDescDecided", {
      mode: p.mode,
      attempt: p.attempt,
      pausedAt: fmtTime(p.created_at, "md"),
      decidedAt: fmtTime(p.decided_at, "md"),
    });
  }
  return t("checkpoints.pauseDesc", {
    mode: p.mode,
    attempt: p.attempt,
    time: fmtTime(p.created_at, "md"),
  });
}
function pauseToneValue(status: string): string {
  if (status === "waiting") return "waiting_review";
  if (status === "resuming") return "running";
  if (status === "done") return "passed";
  return status;
}
function pauseStatusLabel(status: string): string {
  if (status === "waiting") return t("checkpoints.stateWaiting");
  if (status === "resuming") return t("checkpoints.stateResuming");
  if (status === "done") return t("checkpoints.stateDone");
  return status;
}
function actionLabel(action: string): string {
  if (action === "confirm") return t("checkpoints.actionConfirm");
  if (action === "override") return t("checkpoints.actionOverride");
  if (action === "reject") return t("checkpoints.actionReject");
  return action;
}
function pauseTagLabel(p: ReviewPause): string {
  const status = pauseStatusLabel(p.status);
  const action = p.decision?.action;
  return action ? `${status} · ${actionLabel(String(action))}` : status;
}
function decidedLine(p: ReviewPause): string {
  const d = p.decision ?? {};
  return t("checkpoints.decidedLine", {
    action: actionLabel(String(d.action ?? "-")),
    actor: String(d.actor ?? "-"),
    time: fmtTime(p.decided_at, "md"),
  });
}
function optionLabel(row: TaskRow): string {
  // 「暂停×N」徽标（C 缺陷修复）：有台账的任务一眼可辨，用户不用再猜哪个任务有暂停史。
  // N = waiting+done 全口径（counts 端点聚合，不受全局列表截断影响）。
  const n = countsByTask.value.get(row.task_id);
  const badge = n ? ` · ${t("checkpoints.taskLedgerBadge", { n })}` : "";
  return `${row.task_id} · ${row.status}${row.job ? ` · ${row.job}` : ""}${badge}`;
}
function jsonText(v: unknown): string {
  return JSON.stringify(v ?? null, null, 2);
}

/* 任务筛选 combobox（方案 A，2026-12-11）：任务多且 id 是超长 ULID，原生 select 装不下
   查找需求——触发钮点开下拉，顶部搜索框按片段过滤（id / 工作流 / 状态）；
   ↑↓ 高亮 + Enter 选中 + Esc 清词/关闭 + 点外部关闭；命中片段在 id 里高亮。
   手动选中停粘性跟随（auto=false，与旧 select @change 同语义）；粘性换选发生时
   selectedId 变化，触发钮文案由 selectedLabel 计算属性自动跟随。 */
const taskPickEl = ref<HTMLElement | null>(null);
const taskQueryEl = ref<HTMLInputElement | null>(null);
const taskOpen = ref(false);
const taskQuery = ref("");
const taskHi = ref(0);

const selectedLabel = computed(() =>
  selectedTask.value ? optionLabel(selectedTask.value) : "",
);
const filteredTasks = computed(() => {
  const q = taskQuery.value.trim().toLowerCase();
  if (!q) return tasks.value;
  return tasks.value.filter((r) =>
    `${r.task_id} ${r.status} ${r.job ?? ""}`.toLowerCase().includes(q),
  );
});

/** 命中片段拆段渲染（不用 v-html：数据来自 API，走模板插值才安全） */
function idSegs(id: string): { text: string; hit: boolean }[] {
  const q = taskQuery.value.trim().toLowerCase();
  const i = q ? id.toLowerCase().indexOf(q) : -1;
  if (!q || i < 0) return [{ text: id, hit: false }];
  const segs: { text: string; hit: boolean }[] = [];
  if (i > 0) segs.push({ text: id.slice(0, i), hit: false });
  segs.push({ text: id.slice(i, i + q.length), hit: true });
  if (i + q.length < id.length) segs.push({ text: id.slice(i + q.length), hit: false });
  return segs;
}

function scrollHiIntoView(): void {
  taskPickEl.value
    ?.querySelector('.task-opt[data-hi="true"]')
    ?.scrollIntoView({ block: "nearest" });
}

function openTasks(): void {
  taskOpen.value = true;
  taskQuery.value = "";
  taskHi.value = Math.max(
    0,
    tasks.value.findIndex((r) => r.task_id === selectedId.value),
  );
  void nextTick(() => {
    taskQueryEl.value?.focus();
    scrollHiIntoView();
  });
}

function closeTasks(): void {
  taskOpen.value = false;
  taskQuery.value = "";
}

function chooseTask(row: TaskRow): void {
  selectedId.value = row.task_id;
  auto.value = false;
  closeTasks();
}

function onTaskKey(e: KeyboardEvent): void {
  const n = filteredTasks.value.length;
  if (e.key === "ArrowDown") {
    e.preventDefault();
    taskHi.value = Math.min(n - 1, taskHi.value + 1);
    void nextTick(scrollHiIntoView);
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    taskHi.value = Math.max(0, taskHi.value - 1);
    void nextTick(scrollHiIntoView);
  } else if (e.key === "Enter") {
    const row = filteredTasks.value[taskHi.value];
    if (row) chooseTask(row);
  } else if (e.key === "Escape") {
    if (taskQuery.value) {
      taskQuery.value = "";
      taskHi.value = 0;
    } else {
      closeTasks();
    }
  }
}

watch(taskQuery, () => {
  taskHi.value = 0;
});

function onDocClick(e: MouseEvent): void {
  if (taskOpen.value && taskPickEl.value && !taskPickEl.value.contains(e.target as Node)) {
    closeTasks();
  }
}

function resume(pause: ReviewPause, action: "confirm" | "override" | "reject"): void {
  if (!actor.value.trim()) {
    msg.error(t("checkpoints.actorMissing"));
    return;
  }
  let output: Record<string, unknown> | undefined;
  if (action === "override") {
    try {
      const parsed: unknown = JSON.parse(overrideDraft.value[pause.pause_id] ?? "");
      if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("shape");
      output = parsed as Record<string, unknown>;
    } catch {
      msg.error(t("checkpoints.jsonBad"));
      return;
    }
  }
  const rejecting = action === "reject";
  dialog.warning({
    title: t(rejecting ? "checkpoints.rejectDialogTitle" : "checkpoints.dialogTitle"),
    content: t(
      rejecting ? "checkpoints.rejectDialogBody" : "checkpoints.dialogBody",
      { pause: pause.pause_id, action },
    ),
    positiveText: t("checkpoints.dialogOk"),
    negativeText: t("checkpoints.dialogCancel"),
    onPositiveClick: async () => {
      try {
        await api.resumeReview(pause.pause_id, {
          action,
          actor: actor.value.trim(),
          reason: reasonDraft.value[pause.pause_id]?.trim() || undefined,
          output,
        });
        saveActor();
        msg.success(t("checkpoints.resumeOk"));
        expanded.value = "";
        await load();
      } catch (e) {
        msg.error(errLocal(e));
      }
    },
  });
}

function linkAria(c: StageCell): string {
  if (c.state === "done") return t("checkpoints.linkDone");
  if (waitingFor(c.key).length) return t("checkpoints.linkWaiting", { step: c.stage });
  return bpSteps.value.has(c.key)
    ? t("checkpoints.linkBpRemove", { step: c.stage })
    : t("checkpoints.linkBpAdd", { step: c.stage });
}

/* 首次进入聚光灯引导（手绘 Driver.js 式，无依赖）：挖窗罩住整条链，
   点任意处关闭并记忆（localStorage），之后不再出现。 */
const chainEl = ref<HTMLElement | null>(null);
const tour = ref(false);
const tourRect = ref({ top: 0, left: 0, width: 0, height: 0 });
const tourCardBelow = ref(true);

function tourSeen(): boolean {
  try {
    return localStorage.getItem(TOUR_KEY) === "1";
  } catch {
    return false;
  }
}

function maybeShowTour(): void {
  if (tourSeen() || tour.value || !chainEl.value) return;
  const r = chainEl.value.getBoundingClientRect();
  tourRect.value = { top: r.top - 8, left: r.left - 8, width: r.width + 16, height: r.height + 16 };
  tourCardBelow.value = r.bottom + 200 < window.innerHeight;
  tour.value = true;
}

function closeTour(): void {
  tour.value = false;
  try {
    localStorage.setItem(TOUR_KEY, "1");
  } catch {
    /* ignore */
  }
}

const tourHoleStyle = computed(() => ({
  top: `${tourRect.value.top}px`,
  left: `${tourRect.value.left}px`,
  width: `${tourRect.value.width}px`,
  height: `${tourRect.value.height}px`,
}));
const tourCardStyle = computed(() =>
  tourCardBelow.value
    ? {
        top: `${tourRect.value.top + tourRect.value.height + 16}px`,
        left: `${tourRect.value.left}px`,
      }
    : {
        top: `${tourRect.value.top - 16}px`,
        left: `${tourRect.value.left}px`,
        transform: "translateY(-100%)",
      },
);

watch(
  () => chain.value.length,
  (n, old) => {
    if (n > 0 && old === 0) void nextTick(() => maybeShowTour());
  },
);
</script>

<template>
  <PageLayout type="B">
    <template #head>
      <PageHeader
        :title="t('checkpoints.title')"
        :subtitle="t('checkpoints.subtitle')"
        :hint="t('checkpoints.hint')"
      >
        <template #subtitle-extra>
          <span v-if="kpis.length" class="kpis">
            <span v-for="k in kpis" :key="k.key" class="kpi" :class="{ ok: k.ok }">
              <span class="k-label">{{ k.label }}</span><span class="k-val">{{ k.val }}</span>
              <span class="kpi-tip">{{ k.tip }}</span>
            </span>
          </span>
        </template>
        <template #actions>
          <SpecSwitch
            :checked="auto"
            :label="t('checkpoints.autoRefresh')"
            :tip="t('checkpoints.autoRefreshTip')"
            tip-align="end"
            @update:checked="setAuto"
          />
          <button
            type="button"
            class="btn-icon"
            :aria-label="t('checkpoints.refresh')"
            @click="load()"
          >
            <Icon name="refresh" :size="18" />
          </button>
        </template>
      </PageHeader>
    </template>

    <p v-if="loadError" class="error-line">{{ loadError }}</p>

    <SectionHeader :title="t('checkpoints.chainTitle')" />
    <p v-if="!tasks.length" class="muted">{{ t("checkpoints.taskNone") }}</p>
    <template v-else>
      <div ref="taskPickEl" class="task-bar">
        <label class="task-label" for="cp-task-trigger">{{ t("checkpoints.taskLabel") }}</label>
        <div class="task-pick">
          <button
            id="cp-task-trigger"
            type="button"
            class="input select-el task-trigger"
            aria-haspopup="listbox"
            aria-controls="cp-task-list"
            :aria-expanded="taskOpen"
            @click="taskOpen ? closeTasks() : openTasks()"
          >
            <span class="task-cur">{{ selectedLabel || t("checkpoints.taskChoose") }}</span>
            <Icon name="chevronDown" :size="14" class="task-caret" />
          </button>
          <div v-if="taskOpen" class="task-pop">
          <div class="task-search">
            <Icon name="search" :size="14" class="task-search-ic" />
            <input
              ref="taskQueryEl"
              v-model="taskQuery"
              class="task-query"
              type="text"
              spellcheck="false"
              :placeholder="t('checkpoints.taskFilterPh')"
              :aria-label="t('checkpoints.taskFilterPh')"
              @keydown="onTaskKey"
            >
          </div>
          <div v-if="!filteredTasks.length" class="task-empty">
            {{ t("checkpoints.taskNoMatch") }}
          </div>
          <div v-else id="cp-task-list" class="task-list" role="listbox">
            <button
              v-for="(row, i) in filteredTasks"
              :key="row.task_id"
              type="button"
              class="task-opt"
              role="option"
              :aria-selected="row.task_id === selectedId"
              :data-hi="i === taskHi"
              :data-cur="row.task_id === selectedId"
              @click="chooseTask(row)"
              @mousemove="taskHi = i"
            >
              <span class="task-opt-id" :title="row.task_id"
                ><template v-for="(seg, si) in idSegs(row.task_id)" :key="si"
                  ><mark v-if="seg.hit" class="task-hit">{{ seg.text }}</mark
                  ><template v-else>{{ seg.text }}</template></template
                ></span
              >
              <span class="task-opt-meta">
                {{ row.status }}<template v-if="row.job"> · {{ row.job }}</template>
              </span>
              <span v-if="countsByTask.get(row.task_id)" class="task-opt-badge">
                {{ t("checkpoints.taskLedgerBadge", { n: countsByTask.get(row.task_id) ?? 0 }) }}
              </span>
            </button>
          </div>
          <p class="task-foot">{{ t("checkpoints.taskHint") }}</p>
          </div>
        </div>
      </div>

      <div v-if="chain.length" ref="chainEl" class="chain">
        <template v-for="c in chain" :key="c.key">
          <!-- 断点设在步骤入边（横线）上：暂停点 = 该步派发前，圆圈只做状态展示；
               等待审核（该步派发前被拦）同样挂在入边，暂停期间设/拆断点都无意义，禁点 -->
          <button
            type="button"
            class="link"
            :data-bp="bpSteps.has(c.key)"
            :data-waiting="waitingFor(c.key).length > 0"
            :disabled="busy || c.state === 'done' || waitingFor(c.key).length > 0"
            :aria-label="linkAria(c)"
            @click="toggleBp(c)"
          >
            <span
              class="link-glyph"
              :data-ghost="!bpSteps.has(c.key) && !waitingFor(c.key).length && !histOf(c.key)"
              :data-hist="histOf(c.key) > 0"
              :data-tip="histOf(c.key) > 0 ? histTip(c.key, c.stage) : linkAria(c)"
            >
              <Icon name="pause" :size="12" />
              <span v-if="histOf(c.key) > 0" class="hist-n">×{{ histOf(c.key) }}</span>
            </span>
            <span v-if="waitingFor(c.key).length" class="wait-pill">
              {{ t("checkpoints.waitingBadge") }}
            </span>
          </button>
          <span class="node" :data-state="c.state">
            <span class="circle"></span>
            <span class="node-name mono">{{ c.stage }}</span>
          </span>
        </template>
      </div>
      <p v-else class="muted">{{ t("checkpoints.chainEmpty") }}</p>
    </template>

    <SectionHeader :title="t('checkpoints.sectionPauses')" :count="waitingCount" />
    <p class="metrics-line">
      {{ t("checkpoints.metricsLine", { n: waitingCount, age: oldestWaitLabel }) }}
    </p>
    <TabsBar :items="tabs" :active="tab" @update:active="onTab" />
    <p v-if="!displayPauses.length" class="muted">
      {{ tab === "all" ? t("checkpoints.emptyPausesTask") : t("checkpoints.emptyPauses") }}
    </p>
    <div v-else class="list">
      <div v-for="p in displayPauses" :key="p.pause_id">
        <ListItem
          icon="pause"
          tone="warning"
          interactive
          dense
          :title="pauseTitle(p)"
          :description="pauseDesc(p)"
          @click="toggleExpand(p)"
        >
          <template #badge>
            <StatusTag :value="pauseToneValue(p.status)" :label="pauseTagLabel(p)" />
          </template>
        </ListItem>

        <div v-if="expanded === p.pause_id" class="pause-detail">
          <p class="detail-label">{{ t("checkpoints.outputLabel") }}</p>
          <pre class="json-view">{{ jsonText(p.agent_output) }}</pre>

          <template v-if="p.status === 'waiting'">
            <div class="form-row">
              <span class="task-label">{{ t("checkpoints.actorLabel") }}</span>
              <input v-model="actor" class="input" type="text" />
            </div>
            <div class="form-row">
              <span class="task-label">{{ t("checkpoints.reasonLabel") }}</span>
              <input v-model="reasonDraft[p.pause_id]" class="input" type="text" />
            </div>
            <p class="detail-label">{{ t("checkpoints.overrideLabel") }}</p>
            <textarea
              v-model="overrideDraft[p.pause_id]"
              class="input code-area"
              rows="6"
            ></textarea>
            <div class="actions-row">
              <button
                type="button"
                class="btn-secondary"
                :disabled="busy"
                @click="resume(p, 'confirm')"
              >
                {{ t("checkpoints.confirmBtn") }}
              </button>
              <button
                type="button"
                class="btn-secondary"
                :disabled="busy"
                @click="resume(p, 'override')"
              >
                {{ t("checkpoints.overrideBtn") }}
              </button>
              <button
                type="button"
                class="btn-secondary btn-danger"
                :disabled="busy"
                @click="resume(p, 'reject')"
              >
                {{ t("checkpoints.rejectBtn") }}
              </button>
            </div>
          </template>
          <template v-else-if="p.decision">
            <p class="muted">{{ decidedLine(p) }}</p>
            <pre class="json-view">{{ jsonText(p.decision) }}</pre>
          </template>
        </div>
      </div>
    </div>
  </PageLayout>

  <!-- 首次进入聚光灯引导：挖窗罩住整条链，气泡放挖窗下方（放不下则上方） -->
  <Teleport to="body">
    <div v-if="tour" class="tour-scrim" @click="closeTour">
      <div class="tour-hole" :style="tourHoleStyle"></div>
      <div class="tour-card" :style="tourCardStyle" @click.stop>
        <p class="tour-title">{{ t("checkpoints.tourTitle") }}</p>
        <p class="tour-text">{{ t("checkpoints.tourBody") }}</p>
        <div class="tour-actions">
          <button type="button" class="btn-secondary" @click="closeTour">
            {{ t("checkpoints.tourOk") }}
          </button>
        </div>
      </div>
    </div>
  </Teleport>
</template>

<style scoped>
.error-line {
  margin-top: var(--sp-12);
  font-size: var(--fs-secondary);
  color: var(--status-danger);
}
.muted {
  font-size: var(--fs-secondary);
  color: var(--text-muted);
}
.task-bar {
  display: flex;
  align-items: center;
  gap: var(--sp-12);
}
/* 触发框 + 浮层的相对定位容器：浮层 absolute 以它为参照，
   宽度 = 触发框宽度（不含左侧「选择任务」标签），左右边缘严格对齐 */
.task-pick {
  position: relative;
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
}
.task-label {
  flex: none;
  font-size: var(--fs-secondary);
  color: var(--text-muted);
}
/* 不设 max-width：选择框必须与下方链条同宽，长任务名才显示得全（2026-12-10 截图反馈） */
.select-el {
  flex: 1 1 auto;
  min-width: 0;
  font-family: var(--font-mono);
}

/* 任务筛选 combobox（方案 A）：触发钮 = .input 基础上的 flex 行；下拉浮层带
   搜索框 + 选项列表 + 快捷键提示脚注。z-index 盖过链条的 tooltip（z 3）。 */
.task-trigger {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  width: 100%;
  cursor: pointer;
  text-align: left;
}
.task-cur {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-size: var(--fs-aux);
  color: var(--text);
}
.task-caret {
  flex: none;
  color: var(--text-muted);
}
.task-pop {
  position: absolute;
  top: 100%;
  left: 0;
  right: 0;
  /* 顶部间隙 = 链条行高的一半：gap 只留 4px 视觉衔接（margin 会在 top:100% 外） */
  margin-top: var(--sp-4);
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  box-shadow: var(--elev-float);
  overflow: hidden;
  z-index: 20;
}
.task-search {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  padding: 0 var(--sp-12);
  border-bottom: 1px solid var(--border);
}
.task-search-ic {
  flex: none;
  color: var(--text-muted);
}
.task-query {
  flex: 1 1 auto;
  min-width: 0;
  height: 36px;
  border: none;
  background: transparent;
  color: var(--text);
  font-family: var(--font-mono);
  font-size: var(--fs-aux);
}
.task-query::placeholder {
  color: var(--text-faint);
  font-family: var(--font-mono);
}
.task-list {
  max-height: 300px;
  overflow-y: auto;
}
.task-opt {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  width: 100%;
  padding: var(--sp-8) var(--sp-12);
  border: none;
  border-bottom: 1px solid var(--border);
  background: var(--bg);
  cursor: pointer;
  text-align: left;
}
.task-opt:last-child {
  border-bottom: none;
}
.task-opt[data-hi="true"] {
  background: var(--surface-subtle);
}
.task-opt[data-cur="true"] {
  background: var(--accent-bg);
  box-shadow: inset 2px 0 0 var(--accent);
}
.task-opt-id {
  flex: 1 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  font-family: var(--font-mono);
  font-size: var(--fs-aux);
  color: var(--text);
}
.task-hit {
  background: var(--accent-bg);
  color: var(--accent-strong);
  border-radius: 2px;
  padding: 0 1px;
}
.task-opt-meta {
  flex: none;
  font-size: var(--fs-min);
  color: var(--text-muted);
}
.task-opt-badge {
  flex: none;
  font-size: var(--fs-min);
  color: var(--accent-strong);
  border: 1px solid var(--border);
  border-radius: var(--r-pill);
  padding: 0 var(--sp-8);
}
.task-empty {
  padding: var(--sp-16) var(--sp-12);
  text-align: center;
  font-size: var(--fs-secondary);
  color: var(--text-muted);
}
.task-foot {
  margin: 0;
  padding: var(--sp-6) var(--sp-12);
  border-top: 1px solid var(--border);
  background: var(--surface-subtle);
  font-size: var(--fs-min);
  color: var(--text-muted);
  text-align: right;
}

/* 圆圈链：圆 34、连线 2px 对齐圆心（线中心 = 34/2 = 17px）；断点设在入边横线上，圆圈只做状态展示。
   node 宽度被步骤名撑大（圆居中、左右留 inset），横线若只连到 node 边缘就碰不到圆——
   用伪元素把线两端各延伸 34px（= 圆直径）钻进相邻圆圈底下，圆圈 z-index 更高把线截在圆边；
   伪元素不占 flex 布局，node 间距不受影响。名字宽度 43~90px（inset 5~28）时 34 恰好覆盖。
   命中区隐形加高：上下各 8px padding 撑大可点范围（WCAG 最小命中目标 24px 量级），
   background-clip: content-box 把底色裁回 2px 视觉线；margin-top 相应 16→8 保线心不动。 */
.chain {
  display: flex;
  align-items: flex-start;
  margin-top: var(--sp-24);
  /* 顶部 32px 给气泡 tooltip 留头、底部 32px 给「等待审核」pill 留尾（pill 绝对定位
     挂在横线下方，不占布局；overflow 裁剪边界是 padding box，不留白就会被裁） */
  padding: var(--sp-32) 0 var(--sp-32);
  overflow-x: auto;
}
.node {
  flex: none;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: var(--sp-6);
}
.link {
  position: relative;
  flex: 1 1 0;
  min-width: 24px;
  /* 全局 box-sizing: border-box，height 18px 含上下 padding：content 恰好 2px，
     background-clip: content-box 才有 2px 的绘制区（写 2px 会被 padding 吃成 0，
     线只剩两端伪元素，hover 变色也画不到中间——已实测踩坑）。 */
  height: 18px;
  margin-top: 8px;
  padding: 8px 0;
  border: none;
  background: var(--text-secondary);
  background-clip: content-box;
  cursor: pointer;
}
.link::before,
.link::after {
  content: '';
  position: absolute;
  top: 8px;
  width: 34px;
  height: 2px;
  background: inherit;
}
.link::before {
  right: 100%;
}
.link::after {
  left: 100%;
}
/* hover 用 background-color（不是 shorthand）：shorthand 会把 background-clip 重置回
   border-box，整条 18px 按钮都会被涂色，变成一根没连到圆的粗黑棒（已实测踩坑）。 */
.link:hover:not(:disabled):not([data-bp="true"]) {
  background-color: var(--accent);
}
.link:disabled {
  cursor: default;
}
.link[data-bp="true"] {
  background-color: transparent;
  background-image: repeating-linear-gradient(90deg, var(--accent) 0 6px, transparent 6px 10px);
}
/* 已完成步骤：全线常驻 pill 保持视觉一致，灰显禁点（text-faint 只用于禁用，合规） */
.link:disabled .link-glyph {
  border-color: var(--border);
  color: var(--text-faint);
}
.link-glyph {
  position: absolute;
  left: 50%;
  top: 50%;
  transform: translate(-50%, -50%);
  display: inline-flex;
  padding: 2px;
  background: var(--bg);
  border: 1px solid var(--accent);
  border-radius: var(--r-pill);
  color: var(--accent);
}
/* ghost 胶囊钮（React Flow「边中点按钮」式）：未设断点时线中点常驻白底描边圆钮，
   hover 转 accent；与已设断点的实色圆章靠描边/虚线区分。 */
.link-glyph[data-ghost="true"] {
  transition: border-color var(--t-hover), color var(--t-hover);
}
.link:hover:not(:disabled) .link-glyph[data-ghost="true"] {
  border-color: var(--accent);
  color: var(--accent);
}
/* 自制气泡 tooltip（替代原生 title）：白底 1px 描边，挂在 glyph 上方。 */
.link-glyph::after {
  content: attr(data-tip);
  position: absolute;
  bottom: calc(100% + 8px);
  left: 50%;
  transform: translateX(-50%);
  padding: 5px 10px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  font-size: var(--fs-min);
  color: var(--text);
  white-space: nowrap;
  opacity: 0;
  pointer-events: none;
  transition: opacity var(--t-hover);
  z-index: 3;
}
.link:hover:not(:disabled) .link-glyph::after,
.link:focus-visible .link-glyph::after {
  opacity: 1;
}
.circle {
  position: relative;
  z-index: 2;
  width: 34px;
  height: 34px;
  border-radius: var(--r-pill);
  border: 1.5px solid var(--border);
  background: var(--bg);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  color: var(--text-muted);
  transition: border-color var(--t-hover), background var(--t-hover), color var(--t-hover);
}
.node-name {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
  white-space: nowrap;
}
/* 「等待审核」pill：挂在等待中那条入边的横线下方正中（绝对定位，不占 flex 布局；
   暂停点在这条入边上，不在节点上——没跑过的节点不背「等待审核」）。
   偏移 40px：从横线正下方退到节点名行之下（节点名收在链顶 32+34+6+~18≈90px），
   挂太近（8px）会压住左右相邻节点名（2026-12-10 实测截图反馈） */
.wait-pill {
  position: absolute;
  left: 50%;
  top: calc(100% + var(--sp-40));
  transform: translateX(-50%);
  font-size: var(--fs-min);
  color: var(--status-orange);
  border: 1px solid var(--border);
  background: var(--bg);
  border-radius: var(--r-pill);
  padding: 1px 8px;
  white-space: nowrap;
}
.node[data-state="done"] .circle {
  background: var(--status-green);
  border-color: var(--status-green);
}
.node[data-state="running"] .circle {
  border-width: 2px;
  border-color: var(--status-blue);
  color: var(--status-blue);
}
.node[data-state="failed"] .circle {
  border-width: 2px;
  border-color: var(--status-danger);
  color: var(--status-danger);
}
/* 等待审核挂在入边：实色橙章盖在胶囊钮上（断点命中即拆后由它接管这条线，
   禁点态由 .link:disabled 兜底）；节点圆圈只反映真实运行状态（pending = 没跑过） */
.link[data-waiting="true"] .link-glyph {
  background: var(--status-orange);
  border-color: var(--status-orange);
  color: var(--text-inverse);
}
/* 历史暂停章（×N）：断点一次性命中即拆后，入边留实底橙章标记「曾在此停过」；
   与等待审核橙章同色同语（2026-12-10 用户反馈：历史暂停也用断点橙），
   选择器带 :disabled 提级，压过灰显规则。 */
.link-glyph[data-hist="true"],
.link:disabled .link-glyph[data-hist="true"] {
  border-color: var(--status-orange);
  background: var(--status-orange);
  color: var(--text-inverse);
}
.hist-n {
  margin-left: 1px;
  font-size: var(--fs-min);
  font-weight: 600;
  line-height: 1;
}
/* 历史章 tooltip 在禁用边上也可见（默认 tooltip 只挂可点边；历史是回看场景，多在禁用边上） */
.link:hover .link-glyph[data-hist="true"]::after {
  opacity: 1;
}

.pause-detail {
  margin-left: var(--sp-24);
  padding: var(--sp-8) var(--sp-16) var(--sp-16);
  border-left: 2px solid var(--border);
}
.detail-label {
  margin-top: var(--sp-16);
  font-size: var(--fs-secondary);
  font-weight: 600;
  color: var(--text);
}
.json-view {
  margin-top: var(--sp-8);
  padding: var(--sp-12);
  max-height: 260px;
  overflow: auto;
  white-space: pre;
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  background: var(--surface-subtle);
  font-family: var(--font-mono);
  font-size: var(--fs-aux);
  color: var(--text);
}
.form-row {
  display: flex;
  align-items: center;
  gap: var(--sp-12);
  margin-top: var(--sp-12);
}
.form-row .input {
  flex: 1 1 auto;
}
.code-area {
  display: block;
  width: 100%;
  min-height: 260px;
  margin-top: var(--sp-8);
  padding: 10px 12px;
  font-family: var(--font-mono);
  font-size: var(--fs-aux);
  resize: vertical;
}
.actions-row {
  display: flex;
  gap: var(--sp-12);
  margin-top: var(--sp-16);
  flex-wrap: wrap;
}
.metrics-line {
  margin: var(--sp-8) 0 0;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

/* 效能三口径内联 KPI：续在副标题句尾，只占一行；hover 浮深色口径气泡（含公式高亮）。
   提示文案里的 \n 用 pre-line 折行；最后一枚气泡右对齐防止溢出视口。
   气泡向下开：指标条在页头副标题行，上方就是视口顶（向上开被裁掉，2026-12-10 截图反馈），
   下方是页面主体，空间充裕。 */
.kpis {
  display: inline-flex;
  align-items: center;
  margin-left: var(--sp-12);
  padding-left: var(--sp-12);
  border-left: 1px solid var(--border);
}
.kpi {
  position: relative;
  padding: 1px 10px;
  border-radius: var(--r-pill);
  cursor: default;
  white-space: nowrap;
}
.kpi:hover {
  background: var(--accent-bg);
}
.kpi .k-label {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.kpi .k-val {
  margin-left: 4px;
  font-family: var(--font-mono);
  font-size: var(--fs-min);
  font-weight: 700;
  color: var(--accent-strong);
}
.kpi.ok .k-val {
  color: var(--status-green);
}
.kpi-tip {
  position: absolute;
  top: calc(100% + 7px);
  left: 50%;
  transform: translateX(-50%);
  padding: 7px 11px;
  background: var(--text);
  color: var(--text-inverse);
  font-size: var(--fs-min);
  line-height: 1.7;
  text-align: left;
  white-space: pre-line;
  /* width:max-content：left:50% 的绝对定位元素 shrink-to-fit 会被父容器剩余空间卡成半宽，
     文字逐字换行；max-content 让气泡按文案自然行宽展开（2026-12-10 截图反馈） */
  width: max-content;
  max-width: 280px;
  border-radius: var(--r-btn);
  opacity: 0;
  pointer-events: none;
  transition: opacity var(--t-hover);
  z-index: 30;
}
.kpi:last-child .kpi-tip {
  left: auto;
  right: 0;
  transform: none;
}
.kpi-tip::after {
  content: '';
  position: absolute;
  bottom: 100%;
  left: 50%;
  transform: translateX(-50%);
  border: 5px solid transparent;
  border-bottom-color: var(--text);
}
.kpi:last-child .kpi-tip::after {
  left: auto;
  right: 14px;
}
.kpi:hover .kpi-tip {
  opacity: 1;
}
.btn-danger {
  border-color: var(--status-danger);
  color: var(--status-danger);
}

/* 首次进入聚光灯引导（手绘 Driver.js 式）：遮罩 = 挖窗 box-shadow，无依赖；
   点任意处关闭并记忆（localStorage），之后不再出现。 */
.tour-scrim {
  position: fixed;
  inset: 0;
  z-index: 60;
}
.tour-hole {
  position: absolute;
  border-radius: var(--r-tile);
  box-shadow: 0 0 0 9999px var(--scrim);
  pointer-events: none;
}
.tour-card {
  position: absolute;
  max-width: 440px;
  padding: var(--sp-16) var(--sp-20);
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  box-shadow: var(--elev-float);
}
.tour-title {
  font-size: var(--fs-row);
  font-weight: 600;
  color: var(--text);
}
.tour-text {
  margin-top: var(--sp-8);
  font-size: var(--fs-secondary);
  color: var(--text-secondary);
}
.tour-actions {
  display: flex;
  justify-content: flex-end;
  margin-top: var(--sp-16);
}
</style>
