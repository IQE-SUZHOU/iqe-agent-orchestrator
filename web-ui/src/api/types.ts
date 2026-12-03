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

/** pipeline 级巡检任务：taskid = task_<ts32>_<rand16>，每个 pipeline 一条（GET /api/tasks）。 */
export interface TaskRow {
  task_id: string;
  scan_id?: string | null;
  pipeline: string;
  pipeline_url?: string | null;
  /** jenkins | mock */
  source: string;
  status: string;
  counts?: Record<string, number> | null;
  error?: Record<string, unknown> | null;
  created_at: string;
  updated_at?: string | null;
  /** 后端聚合附带：该 task 下 subtask 总数与完成数 */
  subtask_count?: number;
  subtask_closed?: number;
}

/** job 级分诊任务（原 Case）：subtaskid = <taskid>_<rand16>，与所属 task 天然关联。 */
export interface SubtaskRow {
  subtask_id: string;
  task_id?: string | null;
  run_id?: string | null;
  scan_id?: string | null;
  source?: string | null;
  job?: string | null;
  build?: number | null;
  signal?: string | null;
  signature?: string | null;
  status: string;
  blocked_reason?: string | null;
  plan_source?: string | null;
  workflow_key?: string | null;
  scenario_hint?: string | null;
  payload?: Record<string, unknown>;
  created_at: string;
  updated_at?: string | null;
  progress?: Progress;
}

export interface Scan {
  scan_id: string;
  run_id?: string | null;
  scenario: string;
  status: string;
  counts?: Record<string, number>;
  error?: Record<string, unknown> | null;
  started_at?: string;
  finished_at?: string | null;
}

/** 巡检计划（inspection_plans 表）。策略决定「什么时候把 JSON 任务推到 Monitor 订阅的队列」：
 *  once / at / interval / daily / cron —— 与后端 STRATEGIES 一致，前端自己列会骗人。 */
export const INSPECTION_STRATEGIES = ["once", "at", "interval", "daily", "cron"] as const;
export type InspectionStrategy = (typeof INSPECTION_STRATEGIES)[number];

/** GET /api/inspections 的行。`strategy_text` 是后端算好的人话（含时区），前端不自己拼。 */
export interface InspectionPlan {
  plan_id: string;
  name: string;
  pipelines: (string | InspectionPipelineItem)[];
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
  pipelines: (string | InspectionPipelineItem)[];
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
  pipelines: string[];
  status: string;
  counts?: Record<string, number> | null;
  error?: Record<string, unknown> | null;
  started_at: string;
  finished_at?: string | null;
}

/** 巡检计划 pipelines 的新条目形状（三层：环境 → pipeline → 地址）；旧计划是纯字符串数组，读取兼容。 */
export interface InspectionPipelineItem {
  /** 引用 jenkins_envs；下发时编排层实时解析成凭据注入命令，计划本身不存 token */
  env_id?: string | null;
  name: string;
  url?: string | null;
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
  subtask_id?: string | null;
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
  subtask_id?: string | null;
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
  subtask_id: string;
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

/** GET /api/subtasks/{id}/detail 聚合响应（详情页一次请求取全部区块） */
export interface SubtaskDetail {
  subtask: SubtaskRow;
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
  subtasks: { status: string; signal: string; plan_source: string | null; n: number }[];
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
  subtask_id?: string | null;
  task_id?: string | null;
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
  /** 已收口子任务从创建到最后一次更新的平均时长 */
  e2e_avg_ms?: number | null;
  e2e_n?: number | null;
  broker_reachable?: boolean;
  broker?: Record<string, unknown> | null;
}

/** 兼容旧首页 KPI 形状。
 *  实测 GET /api/totals 本机返回 9 个键（2026-12-03），但 docs/bigscreen-api.md 只写了 5 个，
 *  所以多出来的四个按「可能有」声明，用到它们的地方都要能接受 undefined。
 *  `cases` 与 `subtasks` 同值（大屏 wire 契约遗留），新代码读 subtasks / tasks。 */
export interface Totals {
  subtasks: number;
  stage_runs: number;
  plans: number;
  evidence: number;
  dlq: number;
  cases?: number;
  tasks?: number;
  /** 已收口子任务从创建到最后一次更新的平均时长 */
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
  counts?: Record<string, number>;
  /** 拆分出的 task 清单（每个 pipeline 一条命令 → 一个 taskid） */
  tasks?: string[];
  /** 提升生成的 subtask 清单（subtaskid = <taskid>_<rand16>） */
  subtasks?: string[];
  error?: Record<string, unknown>;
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

/** GET /api/daily-report 的行（daily_reports 表；subtasks 列存的是 subtask_id 字符串数组） */
export interface DailyReport {
  day: string;
  report_md: string;
  metrics: Record<string, unknown>;
  subtasks: string[];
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
}

/** GET /api/dlq 的行 */
export interface DlqItem {
  id: number;
  stage: string | null;
  idempotency_key: string | null;
  subtask_id: string | null;
  reason: string | null;
  body: string | null;
  created_at: string | null;
}

/** POST /api/ops/inject 请求/响应（故障注入演练） */
export interface InjectRequest {
  kind: "bad_command" | "duplicate_command";
  stage?: string;
  mode?: string;
  subtask_id?: string | null;
  step_id?: string;
  attempt?: number;
  publish_times?: number;
}

export interface InjectResult {
  idempotency_key: string;
  subtask_id: string;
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
}

export interface AgentContractValidateResult {
  ok: boolean;
  errors: { path: string; message: string }[];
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
    branches: { id: string; field: string; op: string; value: string; fallback: boolean }[];
  }[];
  edges: { id: string; from: string; branch: string; to: string }[];
  saved_at?: string | null;
  notes?: string[];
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
  subtask_id?: string;
  scenario?: string;
  /** true = 跳过服务端契约校验直接投，用来演练 DLQ 路径 */
  skip_validation?: boolean;
}

/** 发送回执（接口实现后按此形状返回） */
export interface MockSendResult {
  subtask_id: string;
  idempotency_key: string;
  mode: string;
  stage: string;
  published: number;
  /** 该子任务产出的证据行数：> 0 说明 agent 真的处理了 */
  evidence_rows: number;
  /** > 0 说明消息被 agent 拒收进了 DLQ */
  dlq_rows: number;
  dlq_reason?: string | null;
  /** 本机预校验/服务端校验不通过时返回；不通过就不会投 */
  contract_errors?: { path: string; message: string }[];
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
  /** 后端归类：agent_cmd / agent_reply / audit / dlq / legacy_stage / stale_mode / legacy_orch */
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
