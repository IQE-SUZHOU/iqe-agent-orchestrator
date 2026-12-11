/**
 * 与 orchestrator FastAPI 的 JSON 契约（/api/*）。
 * 字段命名与后端 db.py / app.py 返回一致（snake_case），时间为 ISO8601 字符串。
 */

export interface Progress {
  gen?: number;
  cursor?: number;
  finished_at?: string | null;
  degraded?: boolean;
  workflow_key?: string | null;
  plan_source?: string | null;
  review_loop_seq?: number;
  jump_count?: number;
  plan_steps?: { id: string; stage: string; mode?: string; max_attempts?: number }[];
  step_status?: Record<string, string>;
  attempts?: Record<string, number>;
  [k: string]: unknown;
}

/** 唯一一级 task：一行 = 一个 jenkins job 级任务。taskid 三段式
 *  `task_<32位时间戳>_<16位下发随机>_<0|16位job随机>`（真源 orchestrator/src/iqe_orchestrator/common/ids.py）。
 *  第 2 段是「下发给 monitor 的触发」段——触发 id 本身不在 tasks 表占行，归档在 scans.dispatch_task_ids；
 *  monitor 只回 1 个 job 时第 3 段固定 `0`，回多个 job 时每个 task 各带一个新随机段。
 *  GET /api/tasks 就是这个台账。
 *  表里没有「这一批几条、闭环几条」那类聚合列：批次数字来自 GET /api/dispatches。 */
export interface TaskRow {
  task_id: string;
  /** 它来自哪次下发（legacy 形状的行是 null） */
  dispatch_task_id?: string | null;
  run_id?: string | null;
  scan_id?: string | null;
  /** jenkins | mock */
  source?: string | null;
  job?: string | null;
  build?: number | null;
  /** 这次下发的 pipeline（007 把原 pipeline 级 task 的这两列搬到了 job 行） */
  pipeline: string | null;
  pipeline_url?: string | null;
  signal?: string | null;
  signature?: string | null;
  status: string;
  blocked_reason?: string | null;
  plan_id?: string | null;
  plan_source?: string | null;
  workflow_key?: string | null;
  scenario_hint?: string | null;
  priority?: number | null;
  payload?: Record<string, unknown>;
  task_report?: Record<string, unknown> | null;
  /** 生效的工作流版本（006 落库列） */
  workflow_version?: number | null;
  workflow_sha256?: string | null;
  nodes_version?: string | null;
  /** 续跑游标 */
  cursor?: number | null;
  created_at: string;
  updated_at?: string | null;
  progress?: Progress;
  /** GET /api/tasks 附带：这条任务的 stage 运行次数与最后活动时间 */
  stage_count?: number;
  last_at?: string | null;
}

/** GET /api/dispatches 的行：一次下发（一个 pipeline 一次 monitor 触发）的批次聚合。
 *  `trigger_rand` 是 taskid 的第 2 段（16 位下发随机，也就是**下发 id 的最后一段**；
 *  job 级 task 在它后面还多一段），可直接拿去 GET /api/trigger/{rand16} 反查整批。 */
export interface DispatchRow {
  trigger_rand: string;
  dispatch_task_id: string | null;
  dispatch_count?: number;
  task_count: number;
  closed_count: number;
  first_at?: string | null;
  last_at?: string | null;
}

/** scans.counts / inspection_execs.counts 的已知键（取消二级之后）。
 *  计划触发的那一轮还带 `plan_id`（字符串），所以取用时自己收窄。 */
export interface ScanCounts {
  dispatches?: number;
  observed?: number;
  promoted?: number;
  suppressed?: number;
  tasks_created?: number;
  errors_promoted?: number;
  observed_only?: number;
  [k: string]: number | string | null | undefined;
}

export interface Scan {
  scan_id: string;
  run_id?: string | null;
  scenario: string;
  status: string;
  counts?: ScanCounts;
  error?: Record<string, unknown> | null;
  started_at?: string;
  finished_at?: string | null;
  /** 这一轮的下发（触发）id 清单：007 补的列，老数据可能是空数组 */
  dispatch_task_ids?: string[];
}

/** 巡检计划（inspection_plans 表）。策略决定「什么时候把 JSON 任务推到 Monitor 订阅的队列」：
 *  once / at / interval / daily / cron —— 与后端 STRATEGIES 一致，前端自己列会骗人。 */
export const INSPECTION_STRATEGIES = ["once", "at", "interval", "daily", "cron"] as const;
export type InspectionStrategy = (typeof INSPECTION_STRATEGIES)[number];

/** watch 会话状态（inspection_plans.watch_state）：盯一个构建的循环进度。 */
export interface InspectionWatchState {
  build: number;
  round: number;
  session: string;
  started_at?: string;
  dispatch_task_id?: string;
}

/** GET /api/inspections 的行。`strategy_text` 是后端算好的人话（含时区），前端不自己拼。 */
export interface InspectionPlan {
  plan_id: string;
  name: string;
  pipelines: InspectionPipelineItem[];
  /** 计划里有 watch 条目（带 build）时为 true：这一类计划会循环复查同一构建 */
  watched?: boolean;
  /** 进行中的 watch 会话；没跑过或已收口为 null */
  watch_state?: InspectionWatchState | null;
  strategy: string;
  params: Record<string, unknown>;
  strategy_text: string;
  lookback: string;
  scenario?: string | null;
  enabled: boolean;
  /** 循环类计划才有；once / at 跑完是 null（不会再自动跑） */
  next_run_at: string | null;
  last_run_at: string | null;
  last_scan_id?: string | null;
  last_error?: Record<string, unknown> | null;
  run_count: number;
  created_at?: string | null;
}

export interface InspectionPlanList {
  items: InspectionPlan[];
  strategies: string[];
  inspection_tick_s: number;
  scheduler_enabled: boolean;
}

export interface InspectionPlanBody {
  name: string;
  pipelines: InspectionPipelineItem[];
  strategy: InspectionStrategy | string;
  params?: Record<string, unknown>;
  lookback?: string;
  scenario?: string | null;
  enabled?: boolean;
}

/** 一轮巡检的台账（inspection_execs）。`scan_id` 指向 scans 表里那一轮。 */
export interface InspectionExec {
  exec_id: string;
  plan_id: string;
  scan_id: string;
  fire_reason: string; // schedule | manual
  pipelines: InspectionPipelineItem[];
  /** 这一轮是盯构建（watch）复查，不是窗口扫描 */
  watched?: boolean;
  status: string;
  counts?: ScanCounts | null;
  error?: Record<string, unknown> | null;
  started_at: string;
  finished_at?: string | null;
}

/** 巡检条目（下发 agent 的形状）：``{url, build?, env_id?}``，url 必填。
 *  - ``build`` 缺省/None = 窗口扫描；正整数 = watch 盯这个构建号；"auto" = watch 盯最新构建；
 *  - watch 条目（build 非空）一个计划里最多 1 条，且不能与扫描条目混在同一条计划里。 */
export interface InspectionPipelineItem {
  /** Jenkins job 基址（…/job/a/job/b/）；构建地址就是 {url}{build}/ */
  url: string;
  build?: number | "auto" | null;
  /** 引用 jenkins_envs；下发时编排层实时解析成凭据注入命令，计划本身不存 token */
  env_id?: string | null;
}

/** Jenkins 环境实体（jenkins_envs 表）。token 永不回显，has_token 表示是否已配。 */
export interface JenkinsEnv {
  env_id: string;
  name: string;
  base_url: string;
  user: string;
  has_token: boolean;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface JenkinsEnvBody {
  name: string;
  base_url: string;
  user?: string;
  /** 更新时留空 = 保留原 token */
  token?: string;
}

/** POST /api/jenkins/envs/{id}/test 回执 */
export interface JenkinsEnvTestResult {
  ok: boolean;
  jobs: number;
  names: string[];
  error?: string | null;
}

/** GET /api/jenkins/status：配了没、连得上没。读不到照实说，不拿夹具冒充。 */
export interface JenkinsStatus {
  configured: boolean;
  reachable: boolean;
  jobs: number;
  jenkins_version?: string | null;
  server: string;
  detail?: string | null;
  error?: { code?: string; detail?: string } | null;
}

/** GET /api/jenkins/pipelines：未配置/拉取失败也回 200，原因原样带回来（选择器要能显示）。 */
export interface JenkinsPipelines {
  configured: boolean;
  env_id?: string | null;
  message?: string | null;
  items: { name: string; url?: string | null; color?: string | null }[];
  count?: number;
  error?: string | null;
}

/** GET /api/jenkins/builds：triager 刷新构建号。坏地址/拉取失败也回 200（ok=false + error），
 *  前端展示提示但仍允许用户手填构建号。builds 已按号倒序，[0] 即最新。 */
export interface JenkinsBuilds {
  ok: boolean;
  url?: string;
  builds: { number: number; building: boolean; result?: string | null }[];
  error?: string | null;
}

export interface WorkflowStep {
  id: string;
  stage: string;
  mode: string;
  on?: string[] | null;
  timeout_s?: number | null;
  max_attempts?: number | null;
}

export interface Workflow {
  key: string;
  title?: string | null;
  enabled: boolean;
  priority: number;
  match: Record<string, unknown>;
  steps: WorkflowStep[];
  source?: string | null;
  version?: number | null;
}

export interface PlanRow {
  plan_id: string;
  task_id?: string | null;
  workflow_key?: string | null;
  source: string;
  degraded: boolean;
  rationale?: string | null;
  model?: string | null;
  validator?: string | null;
  yaml_sha256?: string | null;
  file_path?: string | null;
  plan?: { key?: string; steps?: WorkflowStep[] };
  steps?: WorkflowStep[];
  created_at?: string;
}

export interface StageRun {
  id?: number;
  task_id?: string | null;
  scan_id?: string | null;
  run_id?: string | null;
  step_id?: string | null;
  stage: string;
  mode?: string | null;
  attempt: number;
  status: string;
  idempotency_key?: string | null;
  latency_ms?: number | null;
  error?: { code?: string; detail?: string } | null;
  output?: Record<string, unknown> | null;
  started_at?: string | null;
  finished_at?: string | null;
}

export interface EvidenceItem {
  id: number;
  task_id: string;
  scan_id?: string | null;
  stage: string;
  kind: string;
  uri?: string | null;
  meta?: Record<string, unknown> | null;
  excerpt?: string | null;
  created_at: string;
}

export interface Ticket {
  id?: number;
  external_key?: string | null;
  ticket_status?: string | null;
  ticket_priority?: string | null;
  assignee_team?: string | null;
  backend?: string | null;
  url?: string | null;
  duplicate_of?: string | null;
  [k: string]: unknown;
}

export interface ReviewCheck {
  id: string;
  name: string;
  pass: boolean;
}

export interface Review {
  id?: number;
  gate?: string | null;
  verdict: string;
  reason_code?: string | null;
  loop_seq?: number | null;
  requested_info?: string[] | null;
  checks?: ReviewCheck[] | null;
  [k: string]: unknown;
}

export interface Remediation {
  id?: number;
  change_type?: string | null;
  risk?: string | null;
  target?: string | null;
  diff_summary?: string | null;
  work_item_key?: string | null;
  fixed?: boolean | null;
  [k: string]: unknown;
}

export interface Verification {
  id?: number;
  mode: string; // verify | evidence
  reproducible?: boolean | null;
  fix_verified?: boolean | null;
  [k: string]: unknown;
}

export interface Regression {
  id?: number;
  mode: string; // check | bisect
  is_regression?: boolean | null;
  guilty_commit?: string | null;
  [k: string]: unknown;
}

export interface KbEntry {
  id?: number;
  kind: string;
  component?: string | null;
  summary?: string | null;
  signature?: string | null;
  [k: string]: unknown;
}

/** GET /api/tasks/{id}/detail 聚合响应（详情页一次请求取全部区块） */
export interface TaskDetail {
  task: TaskRow;
  plan: PlanRow | null;
  plan_yaml: string | null;
  trace: StageRun[];
  evidence: EvidenceItem[];
  tickets: Ticket[];
  reviews: Review[];
  remediations: Remediation[];
  verifications: Verification[];
  regressions: Regression[];
  kb_entries: KbEntry[];
}

export interface Stats {
  tasks: { status: string; signal: string; plan_source: string | null; n: number }[];
  stages: { stage: string; status: string; n: number; avg_ms: number | null }[];
  tickets: { ticket_status: string; n: number }[];
  reviews: { gate: string; verdict: string; n: number }[];
  remediations: { change_type: string; n: number }[];
  regressions: { mode: string; is_regression: boolean; n: number }[];
  kb_entries: { kind: string; n: number }[];
  plans: { source: string; degraded: boolean; n: number }[];
  counters?: string;
}

/** GET /api/bigscreen/snapshot 的一个 agent 运行态（后端 bigscreen_hub.agent_rows()）。
 *  字段口径，别自己发挥：
 *  - `consumers` / `queue_depth` / `reply_depth` 是 RabbitMQ 现值，broker 不可达时为 null；
 *  - `done_n` / `late_n` / `blocked_n` / `avg_ms` 来自 stage_runs 按 **stage** 聚合，
 *    同一个 stage 的多个 mode（reviewer.gate1/2/3）共用同一份数字；avg_ms 只统计 done 行；
 *  - `rate_per_min` 是编排层内存里近 60 秒的派发计数（重启清零）；
 *  - `status` 是编排层状态灯：idle / processing / blocked / error；
 *  - `progress` 目前没有真值来源，后端给 null（不要用 0 冒充）。 */
export interface SnapshotAgent {
  mode_key: string;
  /** stage 名（agent 字段就是 stage） */
  agent: string;
  mode: string;
  label?: string | null;
  order?: string | null;
  lane?: string | null;
  queue: string;
  queue_depth?: number | null;
  unacked?: number | null;
  consumers?: number | null;
  reply_queue: string;
  reply_depth?: number | null;
  reply_consumers?: number | null;
  dispatch_total?: number | null;
  rate_per_min?: number | null;
  avg_ms?: number | null;
  done_n: number;
  late_n: number;
  blocked_n: number;
  dlq_total?: number | null;
  status: string;
  progress?: string | number | null;
  started_at?: number | null;
  /** 这个 agent 最近接住的那条 task，以及它来自哪次下发（legacy 形状给 null） */
  task_id?: string | null;
  dispatch_task_id?: string | null;
  last_decision?: string | null;
}

/** GET /api/bigscreen/snapshot：3D 大屏的一帧，也是工作台上半页便签墙的数据源。 */
export interface BigscreenSnapshot {
  type?: string;
  /** 服务端采集时刻（ms） */
  ts?: number;
  topology_version?: string | null;
  agents: SnapshotAgent[];
  /** 与 /api/totals 同一批计数（大屏那份只挑了 7 个键） */
  totals?: Partial<Totals> | null;
  /** 已收口任务从创建到最后一次更新的平均时长 */
  e2e_avg_ms?: number | null;
  e2e_n?: number | null;
  broker_reachable?: boolean;
  broker?: Record<string, unknown> | null;
  /** 画布联动：生效发布版本 + 每节点近 24h 流转（null/缺省 = 没有生效画布） */
  workflow?: BigscreenWorkflow | null;
}

/** snapshot.workflow（doc 03 画布联动帧） */
export interface BigscreenWorkflow {
  version: number;
  title: string | null;
  sha: string;
  published_at: string | null;
  takeover: boolean;
  running_tasks: number;
  nodes: {
    id: string;
    mode: string;
    x: number | null;
    y: number | null;
    done24: number;
    blocked24: number;
    late24: number;
    inflight: number;
    avg_ms: number | null;
  }[];
  edges: { from: string; to: string; kind: "forward" | "jump"; branch?: string }[];
}

/** 首页 KPI 计数（GET /api/totals）。
 *  取消二级之后只有一张任务表：`cases` 与 `tasks` 同值（大屏 wire 契约遗留的别名），
 *  旧「二级条数」那一键已不存在，用到可选键的地方都要能接受 undefined。 */
export interface Totals {
  tasks: number;
  stage_runs: number;
  plans: number;
  evidence: number;
  dlq: number;
  /** 大屏 wire 契约遗留的别名：与 tasks 同值，新代码读 tasks */
  cases?: number;
  /** 已收口任务从创建到最后一次更新的平均时长 */
  e2e_avg_ms?: number | null;
  e2e_n?: number | null;
}

export interface ScenarioInfo {
  feed_scenarios: string[];
  agent_scenarios: Record<string, string[]>;
  plans: string[];
  note?: string;
}

export interface ScanResult {
  scan_id: string;
  status: string;
  counts?: ScanCounts;
  /** 本次下发给 monitor 的触发 id：每个 pipeline 一个，不在 tasks 表占行 */
  dispatch_task_ids?: string[];
  /** 由这些下发派生出的 task 清单（单 job 后缀 _0，多 job 后缀 _<16位随机>） */
  tasks?: string[];
  error?: Record<string, unknown>;
}

/** GET /api/scans/{scan_id}：一次巡检批次 + 它的下发批次 + 这批 task */
export interface ScanDetail {
  scan: Scan & { dispatch_task_ids?: string[] };
  dispatch_task_ids: string[];
  trigger_rands: (string | null)[];
  tasks: TaskRow[];
  count: number;
}

/** GET /api/trigger/{rand16} 的一行：反查只需要这几列，没有 progress / pipeline。
 *  要整批完整台账行，拿返回的 dispatch_task_id 再走 GET /api/tasks?dispatch_task_id=… */
export interface TriggerTaskRow {
  task_id: string;
  dispatch_task_id?: string | null;
  job?: string | null;
  build?: number | null;
  signal?: string | null;
  status: string;
  scan_id?: string | null;
}

/** GET /api/trigger/{rand16}：只记得下发 id 最后 16 位时，反查当时的下发与它派生的 task */
export interface TriggerLookup {
  trigger_rand: string;
  dispatch_task_id: string | null;
  task_count: number;
  items: TriggerTaskRow[];
}

export interface DailyResult {
  status?: string;
  day?: string;
  [k: string]: unknown;
}

export interface HealthStatus {
  status: string;
  svc?: string;
  started_at?: string;
  plan_mode?: string;
  scheduler_enabled?: boolean;
  workflows?: number;
}

/** GET /api/daily-report 的行（daily_reports 表；tasks 列存的是 task_id 字符串数组） */
export interface DailyReport {
  day: string;
  report_md: string;
  metrics: Record<string, unknown>;
  tasks: string[];
  published_at: string | null;
}

/** GET /api/config 的只读配置快照 */
export interface AppConfig {
  plan_mode: string;
  /** 旧的「全局定时扫描」间隔；0 = 已停用，巡检改由计划驱动（巡检页） */
  scan_interval_s: number;
  /** 巡检计划到期检查的间隔（秒）：决定「到点后最多晚多久」 */
  inspection_tick_s: number;
  jenkins_configured: boolean;
  repro_enabled: boolean;
  ticket_autocreate: boolean;
  /** 这个实例是哪一版、哪一次构建（设置 → 关于）。老版本后端没这段，所以可选。 */
  build?: BuildFingerprint | null;
}

/** GET /api/config 的 build 段：构建指纹。取不到的字段是 null，界面照实写。
 *
 * version 由人手动维护（仓库根 VERSION 文件，`make version-set V=x.y.z`）；
 * build_number 不另立台账——它就是那次构建的镜像 tag 去掉 `v<version>-` 之后那一段，
 * 于是 tag = `v<version>-<build_number>`，拿构建号去 Harbor 按 tag 搜就能定位那次构建
 * （仓库里有 tools/find_image_by_build.py 专门干这件事）。
 * origin 说的是这份指纹从哪来：镜像内指纹 / 环境变量指认 / 本机源码（源码态没有构建号）。 */
export interface BuildFingerprint {
  version: string;
  build_number: string | null;
  /** 由 version + build_number 拼出来的完整 tag；没有构建号时是 null。 */
  tag: string | null;
  git_sha: string | null;
  built_at: string | null;
  /** 构建时记录的完整镜像引用（registry/repo:tag）；老镜像或源码态是 null。 */
  image: string | null;
  origin: "image" | "env" | "source" | string;
  /** 指纹文件读坏了（不是没读到）：界面该报异常，而不是显示空。 */
  fingerprint_broken?: boolean;
}

/** GET /api/dlq 的行 */
export interface DlqItem {
  id: number;
  stage: string | null;
  idempotency_key: string | null;
  task_id: string | null;
  reason: string | null;
  body: string | null;
  created_at: string | null;
}

/** POST /api/ops/inject 请求/响应（故障注入演练） */
export interface InjectRequest {
  kind: "bad_command" | "duplicate_command";
  stage?: string;
  mode?: string;
  task_id?: string | null;
  step_id?: string;
  attempt?: number;
  publish_times?: number;
}

export interface InjectResult {
  idempotency_key: string;
  task_id: string;
  published: number;
  evidence_rows: number;
  dlq_rows: number;
}

/* ------------------------------------------------------------------ Agent 契约 / 编排草稿 */

/** 契约字段的来源（与后端 agents_catalog.SOURCE_LABELS 对齐） */
export type FieldSource =
  | "state"
  | "observation"
  | "latest_output"
  | "db_evidence_count"
  | "const"
  | "builtin_today"
  | "scheduler"
  | "unused"
  | "agent";

/** 一个默认字段：类型/必填/枚举来自 stage-contracts，source 来自 nodes.json 的下发声明 */
export interface AgentField {
  name: string;
  type: string;
  required: boolean;
  nullable: boolean;
  source: FieldSource;
  source_label: string;
  source_key?: string;
  enum?: unknown[];
  const?: unknown;
  items?: Record<string, unknown>;
}

/** GET /api/agents/contracts 的一项（12 个 agent，按图上编号） */
export interface AgentContractItem {
  order: string;
  key: string;
  mode_key: string;
  agent: string;
  mode: string;
  name: string;
  label: string;
  role: string;
  icon: string;
  lane: "entry" | "shared" | "internal" | "external" | "output";
  summary: string;
  duties: string[];
  source: string;
  input: Record<string, unknown>;
  output: Record<string, unknown>;
  sample_input: Record<string, unknown>;
  sample_output: Record<string, unknown>;
  custom_input: Record<string, unknown> | null;
  custom_output: Record<string, unknown> | null;
  required_input: string[];
  required_output: string[];
  fields: { input: AgentField[]; output: AgentField[] };
  contract: { version: string | null; digest: string | null; level?: string | null };
  source_kind: "default" | "custom";
  updated_at: string | null;
}

export interface AgentContractsResponse {
  version: string | null;
  count: number;
  items: AgentContractItem[];
  config_kind: string;
  /** config_revisions = 可写；none = 没连库，页面只读 */
  storage: "config_revisions" | "none";
}

export interface AgentContractSaveResult {
  ok: boolean;
  mode_key: string;
  direction: "input" | "output";
  updated_at: string;
  version: string;
  sha256: string;
  /** 保存门不拦的业务偏离（硬校验只有两段式 + orchestrator.task_id） */
  advisory_warnings?: { path: string; message: string }[];
}

export interface AgentContractValidateResult {
  ok: boolean;
  errors: { path: string; message: string }[];
  advisory_warnings?: { path: string; message: string }[];
}

/** GET /api/workflows/modes：画布 palette 的一项 */
export interface WorkflowMode {
  mode_key: string;
  agent: string;
  mode: string;
  name: string;
  label: string;
  role: string;
  order: string;
  icon: string;
  lane: string;
  summary: string;
  duties: string[];
  output_fields: { name: string; type: string; enum?: unknown[] }[];
  branch_hints: { field: string; op: string; value: string }[];
  required_input: string[];
}

/** 画布草稿（GET/PUT /api/workflows/drafts/{key}；default 为内置只读流程） */
export interface WorkflowDraft {
  key: string;
  title: string;
  version: number;
  source: "builtin" | "db";
  nodes: {
    id: string;
    mode: string;
    x: number;
    y: number;
    branches: {
      id: string;
      field: string;
      op: string;
      value: string;
      fallback: boolean;
      /** 发布编译时的可选项（编辑器暂未开放拖回炉线，语义在 API 层可用） */
      set_status?: string;
      max_loops?: number;
    }[];
  }[];
  edges: { id: string; from: string; branch: string; to: string; kind?: "forward" | "jump" }[];
  saved_at?: string | null;
  notes?: string[];
}

/** 已发布的画布版本（workflow_revisions 一行） */
export interface WorkflowVersion {
  key: string;
  version: number;
  status: "published" | "retired" | "draft";
  active: boolean;
  title: string | null;
  sha256: string;
  note: string | null;
  step_count: number | null;
}

/** 当前画布接管状态（GET /api/workflows/active） */
export interface WorkflowActive {
  takeover: boolean;
  key: string;
  version: number | null;
  sha256: string | null;
  title: string | null;
  step_count: number | null;
  published_at: string | null;
}

export interface WorkflowModesResponse {
  version: string | null;
  count: number;
  items: WorkflowMode[];
  default_flow: WorkflowDraft;
}

/**
 * 「点我试试」：给单个 agent 投一条自定义模拟数据。
 * 契约见 web-ui/docs/debug-send-api.md —— 后端已实现（app.py 的 api_mock_send）：
 * 校验失败 422、总线未接 503；页面仍区分「回执」与「没接入」两种空态，不伪造结果。
 */
export interface MockSendRequest {
  /** 模式短名（scan / classify / gate1…），不是 monitor.scan 这种全名 */
  mode: string;
  /** 页面编辑的模拟输入 */
  input: Record<string, unknown>;
  /** 省略则由后端生成（建议以 mock- 开头，方便在台账里认出来） */
  task_id?: string;
  scenario?: string;
  /** true = 跳过服务端 advisory 业务对照（硬类——mode 归属/契约可用性——不受豁免） */
  skip_validation?: boolean;
}

/** 发送回执（接口实现后按此形状返回） */
export interface MockSendResult {
  task_id: string;
  idempotency_key: string;
  mode: string;
  stage: string;
  published: number;
  /** 这条 task 产出的证据行数：> 0 说明 agent 真的处理了 */
  evidence_rows: number;
  /** > 0 说明消息被 agent 硬拒收进了 DLQ（v3 硬类：mode 归属 / orchestrator 回显不一致 / 坏形状） */
  dlq_rows: number;
  dlq_reason?: string | null;
  /** 422（硬校验）时才出现：不通过就不会投 */
  contract_errors?: { path: string; message: string }[];
  /** v3：200 已投递，但业务区与 hint 契约不完全对齐——只提示，不拦截（agent 侧计同样的数） */
  advisory_warnings?: { path: string; message: string }[];
  stage_runs?: { stage: string; mode: string; status: string; detail?: string | null }[];
}

/**
 * Event Bus：一行 = 一个 mode 进程（拆分后 12 个），每个进程有一对队列——
 * 命令队列 q.agent.<mode_key> 与回程队列 q.reply.<mode_key>。
 * 两条队列的声明参数同源（TTL / 死信指向同一个 mode 配置），配置按 mode 下发。
 * 后端 GET /api/bus/topology 已实现：broker 实时态 + 仓库/覆盖文件配置一起回。
 */
export interface BusAgentDto {
  stage: string;
  mode: string;
  mode_key: string;
  /** 命令队列（= cmd_queue，兼容旧字段名） */
  queue: string;
  cmd_queue: string;
  /** 回程队列，与命令队列同参数源 */
  reply_queue: string;
  exchange: string;
  reply_exchange: string;
  binding_key: string;
  reply_binding_key: string;
  prefetch: number;
  message_ttl_ms: number;
  dlq_exchange: string;
  dlq_binding_key: string;
  account: string;
  http_port?: number;
  modes?: string[];
  all_modes?: string[];
  /** —— broker 实时态（agent 没起来时这些退回配置值 / 0，consumers=0 即是信号） —— */
  queue_exists?: boolean;
  reply_queue_exists?: boolean;
  state?: string;
  messages?: number;
  messages_unacknowledged?: number;
  consumers?: number;
  binding_keys?: string[];
  reply_messages?: number;
  reply_consumers?: number;
}

/** GET /api/bus/topology 的响应（broker 实时 + 配置源合并） */
export interface BusTopologyResponse {
  vhost: string;
  exchanges: { name: string; type: string; writers: string; consumed_by: string }[];
  agents: BusAgentDto[];
  shared_queues: {
    name: string;
    bound_to: string;
    binding_key: string;
    ttl_ms: number | null;
    max_length: number | null;
  }[];
  /** 这批值的出处（broker 实时读取 / 仓库默认值 / 覆盖文件），页面按它标注来源 */
  source?: string;
  /** 信封 TTL（消息体内字段，与队列 TTL 独立，只读展示） */
  envelope_ttl_ms?: number;
  /** 配置里应有、但 broker 上没找到的队列名 */
  queues_missing?: string[];
}

/** PUT /api/bus/agents/{key} 的请求体（key 写 "stage.mode" 只改一条边界；裸 stage 改该 stage 全部 mode） */
export interface BusUpdateRequest {
  queue: string;
  exchange: string;
  binding_key: string;
  prefetch: number;
  message_ttl_ms: number;
  dlq_exchange: string;
  dlq_binding_key: string;
  account: string;
  /** 给运维留的一句话：为什么改 */
  note?: string;
}

/** 下发回执：关键在「要不要重启 / 要不要重建队列」，这决定改完是否真的生效 */
export interface BusUpdateResult {
  stage: string;
  /** 请求里的 key（stage 或 stage.mode） */
  key: string;
  /** key 精确到单 mode 时回 mode 名 */
  mode?: string | null;
  /** 实际触达的 mode_key 列表 */
  targets?: string[];
  changed: string[];
  restart_required: boolean;
  /** true = 改了队列声明参数，必须先删旧队列（RabbitMQ 队列参数不可变） */
  requires_queue_recreate: boolean;
  broker_error?: string | null;
  /** noop = 无字段变化；其余值说明写到了哪一层（config / broker） */
  applied?: string;
  dry_run?: boolean;
  /** 给运维的补充说明（哪些边界没动、为什么要重建等） */
  notes?: string[];
  config_path?: string;
}

/** GET /api/bus/queues 的单条队列运行状况（大屏别名 queue/unacked 也在里面） */
export interface BusQueueItem {
  name: string;
  queue: string;
  /** 后端归类：agent_cmd / agent_reply / agent_cfg / audit / dlq / legacy_stage / stale_mode / legacy_orch */
  category?: string;
  /** 该不该存在（按 .plans/bus-queues.json 台账判定）；false = 环境遗留 */
  expected?: boolean;
  note?: string;
  state?: string;
  durable?: boolean;
  messages: number;
  messages_ready?: number;
  messages_unacknowledged?: number;
  unacked?: number | null;
  consumers?: number;
  consumer_users?: string[];
  prefetch?: number | null;
  arguments?: Record<string, unknown>;
  bindings?: { exchange: string; routing_key: string }[];
  memory_bytes?: number;
  deliver?: number;
  ack?: number;
  redeliver?: number;
  publish_rate?: number | null;
  deliver_rate?: number | null;
}

/** broker 身份：「不同机器数字不同」全靠它自证读的是哪一个 RabbitMQ */
export interface BusBrokerDto {
  /** 节点名是唯一的硬身份；4.x 的 overview 不带 node，后端会退到 cluster_name */
  node: string | null;
  identity_source?: string;
  cluster_name?: string | null;
  node_names?: string[];
  /** /api/nodes 需要 monitoring 标签，业务账号读到 unauthorized 是正常降级不是故障 */
  nodes_error?: string | null;
  mgmt_url?: string;
  mgmt_host?: string;
  amqp_host?: string;
  same_host_as_amqp?: boolean;
  vhost?: string;
  account?: string;
  account_tags?: string[];
  rabbitmq_version?: string | null;
}

/** GET /api/bus/queues 的分组计数：expected=台账该有的条数，unexpected=环境遗留 */
export interface BusQueuesCounts {
  total: number;
  expected: number;
  expected_total: number;
  missing: string[];
  unexpected?: string[];
  by_category?: Record<string, number>;
  consistency?: string;
}

/** GET /api/bus/queues?prefix= 的响应 */
export interface BusQueuesResponse {
  vhost: string;
  collected_at: number;
  config_source?: string;
  broker?: BusBrokerDto;
  counts?: BusQueuesCounts;
  items: BusQueueItem[];
}

/** GET /api/bus/queues/{queue}/peek 的响应（编排层内存环形缓冲，不是 broker 现值） */
export interface BusPeekResponse {
  queue: string;
  source: string;
  collected_at: number;
  broker_reachable?: boolean;
  total: number;
  items: Record<string, unknown>[];
}

/** GET /api/bus/changes 的响应（bus_config_changes 台账，PG 没连时 storage=none） */
export interface BusChangesResponse {
  items: {
    id?: number;
    created_at?: string;
    stage: string;
    changed?: string[] | string;
    before?: Record<string, unknown>;
    after?: Record<string, unknown>;
    note?: string | null;
    actor?: string | null;
    applied?: string | null;
    detail?: string | null;
  }[];
  storage: string;
  note?: string;
}

/** 评审断点行（GET /api/review-breakpoints）：per-task per-step，主键 (task_id, step_id)，
 *  后端在设点时校验 step 必须在该任务的 plan_steps 里且未完成。 */
export interface ReviewBreakpoint {
  task_id: string;
  step_id: string;
  created_at: string;
}

/** 评审暂停台账行（GET /api/review-pauses）。pause_id = {task_id}#{gen}:{step_id}:{attempt}，
 *  含 # —— 拼进 URL 路径必须 encodeURIComponent。status: waiting → resuming → done；
 *  decision 在 claim 时落库且不可变（同 decision 重试允许，不同 decision 409）。 */
export interface ReviewPause {
  pause_id: string;
  task_id: string;
  gen: number;
  step_id: string;
  attempt: number;
  mode: string;
  agent_output: Record<string, unknown>;
  status: string;
  decision: Record<string, unknown> | null;
  created_at: string;
  decided_at?: string | null;
}

/** 效能三口径（GET /api/review-pauses/stats，doc 16 §5.3）。hit_rate 分母 0（全新库）为 null；
 *  recovery 由每次启动扫描落库（migrations/011）SUM 聚合，持久累计不随重启归零。 */
export interface ReviewPauseStats {
  hit_rate: number | null;
  hit_rate_factors: { placed: number; hits: number } | null;
  latency_seconds: { p50: number | null; p90: number | null; samples: number };
  recovery: { scanned: number; resumed: number; success_rate: number | null };
}

/** 某 task 的暂停台账行（GET /api/tasks/{task_id}/pauses，A5 交叉视图）= 台账行 + 交叉字段。
 *  checkpoint_id 来自快照历史的 interrupt 载荷，无匹配快照时为 null（如 checkpointer 已清理）。 */
export interface TaskPause extends ReviewPause {
  checkpoint_id: string | null;
  checkpoint_thread_id?: string | null;
}

/** 按 task 聚合的暂停台账计数（GET /api/review-pauses/counts）。latest_created_at 为 ISO 串。 */
export interface PauseTaskCount {
  task_id: string;
  waiting: number;
  done: number;
  latest_created_at: string;
}

/* ------------------------------ LLM 配置（模型分区的「模型配置」） ------------------------------
 *
 * 与后端 schemas/llm-config.schema.json 对齐：一代配置 = { defaults, agents, meta }。
 * defaults 对全体 agent 生效，agents 里按 mode_key（stage.mode）覆盖同名字段。
 * api_key 原文只出现在 GET /api/llm/config 与总线消息里（内网信任域），其余读法一律打码。 */
export interface LlmProfile {
  enabled?: boolean;
  provider?: "openai-compatible" | "ollama" | "mock";
  base_url?: string;
  model?: string;
  api_key?: string;
  temperature?: number;
  max_tokens?: number;
  timeout_s?: number;
}

export interface LlmConfigDoc {
  meta?: { version?: string; sha?: string };
  /** 默认那一份的完整快照：给了 models 时由发布路径按 models[active] 重写 */
  defaults: LlmProfile;
  /** 可配置的多份 LLM（设置页里增删改）；整份文档全量下发，用哪份由各消费方决定 */
  models?: Record<string, LlmProfile>;
  /** 默认用 models 里的哪一份（给了 models 就必须有，且必须命中） */
  active?: string;
  /** 按 mode_key 的覆盖项：保留透传，界面不再维护 */
  agents?: Record<string, LlmProfile>;
}

/** GET /api/llm/config：最新发布的一代；一代都没发布过时 published=false、doc=null。 */
export interface LlmConfigResponse {
  published: boolean;
  version: string | null;
  sha: string | null;
  published_at: string | null;
  actor: string | null;
  note: string | null;
  doc: LlmConfigDoc | null;
  degraded: boolean;
  /** 带 ?agent=<mode_key> 时才有：为该 agent 解析好的生效配置 */
  effective?: LlmProfile & { source?: string; version?: string; sha?: string };
}

/** POST /api/llm/config 与 /rollback：发布回执。noop=true 表示内容没变、未发新世代。 */
export interface LlmPublishResult {
  version: string;
  sha: string;
  noop: boolean;
  materialized: string | null;
  mq: Record<string, string>;
}

/** POST /api/llm/config/probe 的逐份结果：探的是**请求里这份草稿**，不是已发布那一代。 */
export interface LlmProbeRow {
  name: string;
  /** ok=可用；warn=探不到或答得含糊（不是坏）；fail=明确不行 */
  level: "ok" | "warn" | "fail";
  /** 失败/警告发生在哪一步：配置 / 清单 / 模型名 / 真跑 */
  stage: string;
  reason: string;
  model: string;
  base_url: string;
  upstream_host: string;
  enabled: boolean;
  /** 上游 /v1/models 给出的真实模型 id（探不到就是 null） */
  served: string[] | null;
  /** 真跑一小口的用时；没跑或没跑成是 null */
  latency_ms: number | null;
}

/** POST /api/llm/config/probe：只读探测，不产生新世代。 */
export interface LlmProbeResult {
  probed: number;
  deep: boolean;
  results: LlmProbeRow[];
  summary: { ok: number; warn: number; fail: number };
  /** 草稿形状不合法的原因（对发布是真拦，对探针只是提示） */
  doc_errors: string[];
  active: string | null;
  checked_at: string;
  note: string;
}

/** GET /api/llm/config/history：发布历史（新→旧），doc 为打码版。 */
export interface LlmConfigHistoryItem {
  version: string;
  sha: string;
  status: string | null;
  note: string | null;
  actor: string | null;
  created_at: string | null;
  published_at: string | null;
  doc: LlmConfigDoc | null;
}

export interface LlmConfigHistory {
  kind: string;
  count: number;
  items: LlmConfigHistoryItem[];
}

/** GET /api/llm/gateway/status：模型网关自述。upstreams 只露 host:port，永不含 api_key。 */
export interface LlmGatewayUpstream {
  name: string;
  enabled: boolean;
  active: boolean;
  model: string;
  host: string;
}

/** 谁在用网关：自报的客户端名（DSH 的 provider 头里写死 dsh）+ 用过哪一代 + 时间。 */
export interface LlmGatewayConsumer {
  client: string;
  peer: string;
  version: string;
  model: string;
  seen_at: number;
  seen_iso: string;
  hits: number;
}

export interface LlmGatewayStatus {
  ok: boolean;
  published: boolean;
  reason?: string;
  version?: string;
  sha?: string;
  published_at?: string | null;
  actor?: string | null;
  alias?: string;
  active?: string | null;
  pool?: string[];
  upstreams?: LlmGatewayUpstream[];
  consumers: LlmGatewayConsumer[];
}
