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

export interface CaseRow {
  case_id: string;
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
  case_id?: string | null;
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
  case_id?: string | null;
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
  case_id: string;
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

/** GET /api/cases/{id}/detail 聚合响应（详情页一次请求取全部区块） */
export interface CaseDetail {
  case: CaseRow;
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
  cases: { status: string; signal: string; plan_source: string | null; n: number }[];
  stages: { stage: string; status: string; n: number; avg_ms: number | null }[];
  tickets: { ticket_status: string; n: number }[];
  reviews: { gate: string; verdict: string; n: number }[];
  remediations: { change_type: string; n: number }[];
  regressions: { mode: string; is_regression: boolean; n: number }[];
  kb_entries: { kind: string; n: number }[];
  plans: { source: string; degraded: boolean; n: number }[];
  counters?: string;
}

/** 兼容旧首页 KPI 形状 */
export interface Totals {
  cases: number;
  stage_runs: number;
  plans: number;
  evidence: number;
  dlq: number;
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
  cases?: CaseRow[];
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

/** GET /api/daily-report 的行（daily_reports 表；cases 列存的是 case_id 字符串数组） */
export interface DailyReport {
  day: string;
  report_md: string;
  metrics: Record<string, unknown>;
  cases: string[];
  published_at: string | null;
}

/** GET /api/config 的只读配置快照 */
export interface AppConfig {
  plan_mode: string;
  scan_interval_s: number;
  repro_enabled: boolean;
  ticket_autocreate: boolean;
}

/** GET /api/dlq 的行 */
export interface DlqItem {
  id: number;
  stage: string | null;
  idempotency_key: string | null;
  case_id: string | null;
  reason: string | null;
  body: string | null;
  created_at: string | null;
}

/** POST /api/ops/inject 请求/响应（故障注入演练） */
export interface InjectRequest {
  kind: "bad_command" | "duplicate_command";
  stage?: string;
  mode?: string;
  case_id?: string | null;
  step_id?: string;
  attempt?: number;
  publish_times?: number;
}

export interface InjectResult {
  idempotency_key: string;
  case_id: string;
  published: number;
  evidence_rows: number;
  dlq_rows: number;
}
