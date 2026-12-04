import type { StageRun, TaskRow, WorkflowMode } from "../api/types";

/** task 的 workflow 阶段链推导（纯逻辑，不碰文案、不碰 DOM）。
 *
 *  数据来源与优先级（用户口径：「刚开始不确定就默认流程，到了具体阶段再更新」）：
 *  1. 任务自己的 `progress.plan_steps` + `progress.step_status` + `attempts`
 *     —— 这是编排层实际下发的链条与逐步状态，最权威，也是「这条走到第几步」的唯一口径；
 *  2. 拿不到（任务还没被编排接住）时退回**默认流程**：
 *     由 `GET /api/workflows/modes` 的 12 个 mode 按 `order` 排出规范阶段序；
 *  3. 连 modes 也没读到 → 空链，页面显式说「暂无阶段数据」，不编造。
 *
 *  一条下发可以派生多条任务，所以还有一层「批次聚合」：把同一次下发的多条任务的链并成一条阶段轨。
 *  阶段名（monitor / triage …）是后端原始值，本文件与界面都原样显示，不翻译。 */

export type StageState = "done" | "running" | "failed" | "pending";

export interface StageCell {
  /** 单条任务的链内是 step id；批次聚合后是 stage 名 */
  key: string;
  stage: string;
  mode?: string | null;
  state: StageState;
  /** 覆盖到这一步的任务数（单条任务的链恒为 1） */
  covered: number;
  /** 其中已完成这一步的任务数 */
  doneCount: number;
  /** 已知尝试次数之和 */
  attempts: number;
}

export interface TaskStageView {
  stages: StageCell[];
  /** actual = 由这批任务的实际计划聚合；default = 还没开始，按默认流程占位；empty = 无数据可推 */
  source: "actual" | "default" | "empty";
  /** 这批任务里出现过的 workflow_key（后端没在批次级给，只能从任务行聚合） */
  workflowKeys: string[];
  /** 参与聚合的任务条数 */
  taskCount: number;
}

/* ── 状态归一：后端 step_status 的取值不在契约里写死，按已知集合归类 ── */

const DONE_WORDS = new Set(["done", "closed", "completed", "success", "ok", "skipped"]);
const FAILED_WORDS = new Set(["failed", "error", "blocked", "rejected", "timeout", "expired"]);
const RUNNING_WORDS = new Set([
  "running",
  "in_progress",
  "dispatched",
  "started",
  "executing",
  "retrying",
]);
const PENDING_WORDS = new Set(["pending", "queued", "waiting", "scheduled", "planned", "created"]);

export function stepState(status: string | undefined | null): StageState {
  const s = String(status ?? "").toLowerCase();
  if (DONE_WORDS.has(s)) return "done";
  if (FAILED_WORDS.has(s)) return "failed";
  if (RUNNING_WORDS.has(s)) return "running";
  if (PENDING_WORDS.has(s)) return "pending";
  // 后端加了没见过的状态词：宁可标「进行中」让人去看，不要谎报成未执行
  return s ? "running" : "pending";
}

/* ── taskid 排序：task_<数字时间戳>_<rand16>，内嵌创建时刻 ── */

/** 取 taskid 里那段数字时间戳；拿不到就返回空串。 */
export function taskIdTime(taskId: string): string {
  const m = /^task_(\d{8,})_/.exec(taskId ?? "");
  return m ? m[1] : "";
}

/** 数字串比较（长度可能超过 JS 安全整数，所以不走 Number）。 */
function compareNumericStrings(a: string, b: string): number {
  const sa = a.replace(/^0+/, "") || "0";
  const sb = b.replace(/^0+/, "") || "0";
  if (sa.length !== sb.length) return sa.length - sb.length;
  return sa < sb ? -1 : sa > sb ? 1 : 0;
}

/** 按 taskid 内嵌时间倒序（最新在前）；同刻按 created_at，再按 taskid 本身兜底。 */
export function sortTasksByTimeDesc(items: TaskRow[]): TaskRow[] {
  return [...items].sort((a, b) => {
    const byId = compareNumericStrings(taskIdTime(b.task_id), taskIdTime(a.task_id));
    if (byId !== 0) return byId;
    const at = String(b.created_at ?? "");
    const bt = String(a.created_at ?? "");
    if (at !== bt) return at < bt ? -1 : 1;
    return a.task_id < b.task_id ? 1 : a.task_id > b.task_id ? -1 : 0;
  });
}

/* ── 默认流程：12 个 mode 按 order 排，取阶段首次出现顺序 ── */

export function defaultStages(modes: Pick<WorkflowMode, "agent" | "mode" | "order">[]): StageCell[] {
  const sorted = [...(modes ?? [])].sort((a, b) => {
    const oa = Number(a.order);
    const ob = Number(b.order);
    if (Number.isFinite(oa) && Number.isFinite(ob) && oa !== ob) return oa - ob;
    return String(a.order) < String(b.order) ? -1 : 1;
  });
  const out: StageCell[] = [];
  for (const m of sorted) {
    const stage = m.agent;
    if (!stage) continue;
    if (out.some((c) => c.stage === stage)) continue; // 同一阶段多个 mode（reviewer 的 gate1/2/3）只占一格
    out.push({ key: stage, stage, mode: null, state: "pending", covered: 0, doneCount: 0, attempts: 0 });
  }
  return out;
}

/** 首选的默认流程：`GET /api/workflows/modes` 返回体里的 `default_flow`
 *  （后端自带的 key="default" 编排）。节点按画布 x 从左到右即流程顺序，
 *  同一阶段的多个节点（reviewer 的 gate1/2/3）只占一格，和聚合轴保持一致。 */
export function defaultStagesFromFlow(
  flow: { nodes?: { mode?: string; x?: number }[] } | null | undefined,
): StageCell[] {
  const nodes = [...(flow?.nodes ?? [])].sort(
    (a, b) => (Number(a?.x ?? 0) || 0) - (Number(b?.x ?? 0) || 0),
  );
  const out: StageCell[] = [];
  for (const n of nodes) {
    const stage = String(n?.mode ?? "").split(".")[0];
    if (!stage) continue;
    if (out.some((c) => c.stage === stage)) continue;
    out.push({ key: stage, stage, mode: null, state: "pending", covered: 0, doneCount: 0, attempts: 0 });
  }
  return out;
}

/** modes 也读不到时的兜底：用 /api/workflows 的 mode_rules 键序（后端的规范阶段序）。 */
export function defaultStagesFromRules(rules: Record<string, string[]> | undefined | null): StageCell[] {
  return Object.keys(rules ?? {}).map((stage) => ({
    key: stage,
    stage,
    mode: null,
    state: "pending" as StageState,
    covered: 0,
    doneCount: 0,
    attempts: 0,
  }));
}

/* ── 任务自己的真实阶段链（步骤级进度就存在 progress 里） ── */

export function taskStages(row: TaskRow): StageCell[] {
  const p = (row.progress ?? {}) as {
    plan_steps?: { id: string; stage: string; mode?: string }[];
    step_status?: Record<string, string>;
    attempts?: Record<string, number>;
    completed?: string[];
  };
  const steps = p.plan_steps ?? [];
  if (!steps.length) return [];
  const status = p.step_status ?? {};
  const attempts = p.attempts ?? {};
  const completed = new Set(p.completed ?? []);
  return steps.map((s) => {
    const raw = status[s.id];
    let state = stepState(raw);
    // completed[] 是编排层的收口口径：step_status 缺该步时以它为准
    if (state === "pending" && completed.has(s.id)) state = "done";
    return {
      key: s.id,
      stage: s.stage,
      mode: s.mode ?? null,
      state,
      covered: 1,
      doneCount: state === "done" ? 1 : 0,
      attempts: Number(attempts[s.id] ?? (state === "pending" ? 0 : 1)) || 0,
    };
  });
}

/** 这条任务走到第几步：已闭环步骤 / 计划步骤。没有计划步骤就没有百分比，不编造。 */
export function taskProgressPct(row: TaskRow | null | undefined): number | null {
  if (!row) return null;
  const chain = taskStages(row);
  if (!chain.length) return null;
  const done = chain.filter((c) => c.state === "done").length;
  return Math.min(100, Math.round((done / chain.length) * 100));
}

/* ── 批次聚合：一次下发派生的多条任务，各自计划可能不同 ── */

export function dispatchStages(
  rows: TaskRow[],
  fallback: StageCell[],
): TaskStageView {
  const chains = rows.map(taskStages);
  const workflowKeys = [
    ...new Set(rows.map((s) => s.workflow_key).filter((k): k is string => Boolean(k))),
  ];
  const known = chains.filter((c) => c.length);
  if (!known.length) {
    return {
      stages: fallback.map((c) => ({ ...c })),
      source: fallback.length ? "default" : "empty",
      workflowKeys,
      taskCount: rows.length,
    };
  }

  // 阶段轴：按各链首次出现顺序合并（reviewer 出现三次也归一格，次数走 attempts）
  const order: string[] = [];
  for (const chain of known) {
    for (const c of chain) if (!order.includes(c.stage)) order.push(c.stage);
  }

  const stages = order.map((stage) => {
    let covered = 0;
    let doneCount = 0;
    let failed = 0;
    let running = 0;
    let attempts = 0;
    let mode: string | null = null;
    for (const chain of known) {
      const hit = chain.filter((c) => c.stage === stage);
      if (!hit.length) continue;
      covered += 1;
      attempts += hit.reduce((n, c) => n + c.attempts, 0);
      if (!mode) mode = hit[0].mode ?? null;
      const states = hit.map((c) => c.state);
      if (states.includes("failed")) failed += 1;
      else if (states.includes("running")) running += 1;
      else if (states.every((x) => x === "done")) doneCount += 1;
    }
    // 完成 = 覆盖到这一步的任务全完成；受阻 = 有任务在这一步挂了；
    // 进行中 = 真有任务卡在这一步，或这一步已有运行记录但还没全收口；
    // 未执行 = 一次都没跑过（哪怕链条里有它）——不能把「还没轮到」说成「在跑」。
    const state: StageState = failed
      ? "failed"
      : covered > 0 && doneCount === covered
        ? "done"
        : running > 0 || attempts > 0
          ? "running"
          : "pending";
    return { key: stage, stage, mode, state, covered, doneCount, attempts };
  });

  return { stages, source: "actual", workflowKeys, taskCount: rows.length };
}

/** 阶段轨上方那句「这是哪条流程」——键与参数，给 StageRail 和页面共用，别写两份。 */
export function flowNote(v: {
  source: TaskStageView["source"];
  workflowKeys: string[];
}): { key: string; params?: Record<string, string | number> } {
  if (v.source === "actual")
    return v.workflowKeys.length === 1
      ? { key: "tasks.flowActual", params: { key: v.workflowKeys[0] } }
      : { key: "tasks.flowMulti", params: { n: v.workflowKeys.length } };
  if (v.source === "default") return { key: "tasks.flowDefault" };
  return { key: "tasks.flowEmpty" };
}

/* ── 阶段详情：某任务某一步的运行记录与输入输出 ── */

/** 该步的运行记录：先按 step_id 命中，退到按 stage 命中（legacy 数据 step_id 可能为空）。 */
export function stageRuns(detail: { trace?: StageRun[] } | null, cell: StageCell): StageRun[] {
  const trace = detail?.trace ?? [];
  const byStep = trace.filter((r) => r.step_id && r.step_id === cell.key);
  const rows = byStep.length ? byStep : trace.filter((r) => r.stage === cell.stage);
  return [...rows].sort((a, b) => String(a.started_at ?? "").localeCompare(String(b.started_at ?? "")));
}

export interface StageInput {
  /** prev_output = 上一步的输出（链路里它就是本步输入）；payload = 任务原始入参 */
  kind: "prev_output" | "payload" | "none";
  value: unknown;
  /** 上一步是哪一步（stage 名，原样） */
  fromStage?: string;
}

/** 后端 trace 不带逐阶段入参（已记进 docs/backend-gaps-tasks.md），
 *  前端能给的最接近的答案：上一步输出 → 没有则这条任务自己的原始 payload。 */
export function stageInput(
  detail: { trace?: StageRun[]; task?: TaskRow } | null,
  cell: StageCell,
  runs: StageRun[],
): StageInput {
  const trace = detail?.trace ?? [];
  const firstStart = runs.length ? String(runs[0].started_at ?? "") : "";
  const earlier = trace
    .filter((r) => r.stage !== cell.stage && (!firstStart || String(r.started_at ?? "") <= firstStart))
    .filter((r) => r.output && Object.keys(r.output).length)
    .sort((a, b) => String(b.started_at ?? "").localeCompare(String(a.started_at ?? "")));
  if (earlier.length) {
    return { kind: "prev_output", value: earlier[0].output, fromStage: earlier[0].stage };
  }
  const payload = detail?.task?.payload;
  if (payload && Object.keys(payload).length) return { kind: "payload", value: payload };
  return { kind: "none", value: null };
}

/** 该步最终输出：取最后一次有 output 的运行。 */
export function stageOutput(runs: StageRun[]): Record<string, unknown> | null {
  for (let i = runs.length - 1; i >= 0; i -= 1) {
    const o = runs[i].output;
    if (o && Object.keys(o).length) return o;
  }
  return null;
}

/** 同一次下发里挑一条最能说明这一步的任务：该阶段正在跑的 > 受阻的 > 最新完成的。 */
export function pickBatchRepresentative(
  rows: TaskRow[],
  stage: string,
): TaskRow | null {
  const hit = rows.filter((t) => taskStages(t).some((c) => c.stage === stage));
  if (!hit.length) return rows[0] ?? null;
  const rank = (t: TaskRow): number => {
    const c = taskStages(t).find((x) => x.stage === stage);
    if (!c) return 9;
    return c.state === "running" ? 0 : c.state === "failed" ? 1 : c.state === "done" ? 2 : 3;
  };
  return [...hit].sort((a, b) => {
    const d = rank(a) - rank(b);
    if (d !== 0) return d;
    return String(b.updated_at ?? b.created_at).localeCompare(String(a.updated_at ?? a.created_at));
  })[0];
}
