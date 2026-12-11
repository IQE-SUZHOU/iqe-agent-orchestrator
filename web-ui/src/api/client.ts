import type * as T from "./types";
import { t } from "../i18n";

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
    /** 后端随错误返回的附加结构（如 422 的 contract_errors 逐字段清单），没有则为 undefined */
    public payload?: Record<string, unknown>,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(path, {
      headers: { "content-type": "application/json" },
      ...init,
    });
  } catch (e) {
    throw new ApiError(0, t("api.netError", { msg: (e as Error).message }));
  }
  if (!res.ok) {
    let detail = "";
    let payload: Record<string, unknown> | undefined;
    try {
      const body = await res.json();
      if (body && typeof body === "object") payload = body as Record<string, unknown>;
      detail = typeof body?.detail === "string" ? body.detail : JSON.stringify(body);
    } catch {
      detail = await res.text().catch(() => "");
    }
    throw new ApiError(res.status, detail || `HTTP ${res.status}`, payload);
  }
  const ct = res.headers.get("content-type") || "";
  if (ct.includes("application/json")) return (await res.json()) as T;
  return (await res.text()) as unknown as T;
}

const q = (params: Record<string, string | number | undefined | null>): string => {
  const usp = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") usp.set(k, String(v));
  }
  const s = usp.toString();
  return s ? `?${s}` : "";
};

export const api = {
  healthz: () => request<T.HealthStatus>("/healthz"),
  readyz: () => request<T.HealthStatus>("/readyz"),
  counters: () => request<string>("/api/counters"),

  scenarios: () => request<T.ScenarioInfo>("/api/scenarios"),
  totals: () => request<T.Totals>("/api/totals"),
  stats: () => request<T.Stats>("/api/stats"),

  /**
   * 大屏一帧（GET /api/bigscreen/snapshot）：12 个 agent 的运行态 + 台账 KPI + 全链路均值。
   * 队列字段是 RabbitMQ 现值，stage 统计来自 stage_runs 聚合；编排层重启后内存态计数清零。
   */
  bigscreenSnapshot: () => request<T.BigscreenSnapshot>("/api/bigscreen/snapshot"),

  scans: (limit = 8) => request<{ items: T.Scan[] }>(`/api/scans${q({ limit })}`),
  runScan: (body: {
    scenario?: string;
    lookback?: string;
    /** 巡检条目 [{url, env_id?}]（扫描条目不带 build）；url 必填，一条一个扫描 */
    pipelines?: T.InspectionPipelineItem[];
    wait?: boolean;
  }) => request<T.ScanResult>("/api/scan", { method: "POST", body: JSON.stringify(body) }),

  /* 巡检计划：到点由编排层把 JSON 任务推到 Monitor 订阅的队列（ci.cmd.monitor.scan）。 */
  inspections: (limit = 50) => request<T.InspectionPlanList>(`/api/inspections${q({ limit })}`),
  createInspection: (body: T.InspectionPlanBody) =>
    request<T.InspectionPlan>("/api/inspections", { method: "POST", body: JSON.stringify(body) }),
  updateInspection: (planId: string, body: Partial<T.InspectionPlanBody>) =>
    request<T.InspectionPlan>(`/api/inspections/${encodeURIComponent(planId)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  deleteInspection: (planId: string) =>
    request<{ deleted: string }>(`/api/inspections/${encodeURIComponent(planId)}`, { method: "DELETE" }),
  /** 人工立刻跑一轮：不挪计划自己的下次时刻。wait=true 会等任务跑完，慢。 */
  runInspection: (planId: string, wait = false) =>
    request<T.ScanResult>(
      `/api/inspections/${encodeURIComponent(planId)}/run${wait ? "?wait=true" : ""}`,
      { method: "POST" },
    ),
  inspectionExecs: (planId: string, limit = 10) =>
    request<{ items: T.InspectionExec[] }>(
      `/api/inspections/${encodeURIComponent(planId)}/execs${q({ limit })}`,
    ),
  inspectionExecutions: (limit = 20) =>
    request<{ items: T.InspectionExec[] }>(`/api/inspection-executions${q({ limit })}`),
  jenkinsStatus: () => request<T.JenkinsStatus>("/api/jenkins/status"),
  /** 带 env_id 时用该环境的库内凭据拉 job 树；不带保持旧行为（全局 env 凭据） */
  jenkinsPipelines: (limit = 300, envId?: string | null) =>
    request<T.JenkinsPipelines>(`/api/jenkins/pipelines${q({ limit, env_id: envId ?? undefined })}`),
  /** triager 刷新构建号：手填 job 地址 → 最近构建倒序；失败也回 200（ok=false） */
  jenkinsBuilds: (url: string, envId?: string | null) =>
    request<T.JenkinsBuilds>(`/api/jenkins/builds${q({ url, env_id: envId ?? undefined })}`),

  /* Jenkins 环境（巡检三层的第一层，见 orchestrator jenkins_env_api.py）。 */
  jenkinsEnvs: () => request<{ items: T.JenkinsEnv[] }>("/api/jenkins/envs"),
  createJenkinsEnv: (body: T.JenkinsEnvBody) =>
    request<T.JenkinsEnv>("/api/jenkins/envs", { method: "POST", body: JSON.stringify(body) }),
  updateJenkinsEnv: (envId: string, body: Partial<T.JenkinsEnvBody>) =>
    request<T.JenkinsEnv>(`/api/jenkins/envs/${encodeURIComponent(envId)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),
  deleteJenkinsEnv: (envId: string) =>
    request<{ deleted: string }>(`/api/jenkins/envs/${encodeURIComponent(envId)}`, { method: "DELETE" }),
  /** 连通性测试：拉 job 树数 job（新建环境子表单里实时用） */
  testJenkinsEnv: (envId: string) =>
    request<T.JenkinsEnvTestResult>(`/api/jenkins/envs/${encodeURIComponent(envId)}/test`, { method: "POST" }),

  triggerDaily: (day?: string) =>
    request<T.DailyResult>("/api/report/daily", { method: "POST", body: JSON.stringify({ day }) }),

  /** 唯一 task 台账（GET /api/tasks）：tasks 表只有一级，一行就是一条任务 */
  tasks: (f: {
    status?: string;
    signal?: string;
    plan_source?: string;
    scan_id?: string;
    dispatch_task_id?: string;
    limit?: number;
  } = {}) => request<{ items: T.TaskRow[]; count: number }>(`/api/tasks${q(f)}`),
  /** 单条 task（GET /api/tasks/{id}）：行 + progress + plan/trace/evidence（没有二级清单） */
  task: (id: string) =>
    request<{
      task: T.TaskRow;
      dispatch_task_id: string | null;
      trigger_rand: string | null;
      plan: T.PlanRow | null;
      trace: T.StageRun[];
      evidence: T.EvidenceItem[];
    }>(`/api/tasks/${encodeURIComponent(id)}`),
  /** 详情页一次取全区块（GET /api/tasks/{id}/detail） */
  taskDetail: (id: string) =>
    request<T.TaskDetail>(`/api/tasks/${encodeURIComponent(id)}/detail`),
  /** 下发批次台账（GET /api/dispatches）：一次 monitor 触发派生了哪些 task */
  dispatches: (limit = 50) => request<{ items: T.DispatchRow[]; count: number }>(`/api/dispatches${q({ limit })}`),
  /** 只记得 taskid 最后 16 位时的反查（GET /api/trigger/{rand16}） */
  triggerRand: (rand16: string) =>
    request<T.TriggerLookup>(`/api/trigger/${encodeURIComponent(rand16)}`),
  /** 一次巡检批次（GET /api/scans/{scan_id}）：scan 行 + 它的下发批次 + 这批 task */
  scanDetail: (scanId: string) => request<T.ScanDetail>(`/api/scans/${encodeURIComponent(scanId)}`),
  replay: (id: string) =>
    request<{ ok: boolean; gen?: number }>(`/api/tasks/${encodeURIComponent(id)}/replay`, {
      method: "POST",
    }),
  planUrl: (id: string) => `/api/tasks/${encodeURIComponent(id)}/plan.yaml`,

  plans: (limit = 60) => request<{ items: T.PlanRow[] }>(`/api/plans${q({ limit })}`),
  workflows: () =>
    request<{
      items: T.Workflow[];
      registry_dir: string;
      mode_rules: Record<string, string[]>;
      path_matrix: unknown;
    }>("/api/workflows"),

  /** 12 个 agent 的契约（GET /api/agents/contracts）：默认字段 + demos 样例 + 定制 */
  agentContracts: () => request<T.AgentContractsResponse>("/api/agents/contracts"),
  saveAgentContract: (
    modeKey: string,
    direction: "input" | "output",
    content: Record<string, unknown>,
    note?: string,
  ) =>
    request<T.AgentContractSaveResult>(
      `/api/agents/contracts/${encodeURIComponent(modeKey)}/${direction}`,
      { method: "PUT", body: JSON.stringify({ content, note }) },
    ),
  validateAgentContract: (body: {
    mode_key: string;
    direction: "input" | "output";
    content: Record<string, unknown>;
  }) =>
    request<T.AgentContractValidateResult>("/api/agents/contracts/validate", {
      method: "POST",
      body: JSON.stringify(body),
    }),

  /** 编排画布的数据源：12 个 mode + 内置默认流程 */
  workflowModes: () => request<T.WorkflowModesResponse>("/api/workflows/modes"),
  /** key 默认 "draft"：PUT 的 `default` 是内置只读流程，会被后端 403 */
  workflowDraft: (key = "draft") =>
    request<T.WorkflowDraft>(`/api/workflows/drafts/${encodeURIComponent(key)}`),
  saveWorkflowDraft: (key: string, body: { nodes: unknown[]; edges: unknown[]; title?: string }) =>
    request<{ ok: boolean; key: string; sha256: string; draft: T.WorkflowDraft }>(
      `/api/workflows/drafts/${encodeURIComponent(key)}`,
      { method: "PUT", body: JSON.stringify(body) },
    ),

  /** 发布草稿为新版本并立即接管执行（此后新任务钉住这一版） */
  publishWorkflowDraft: (key: string, note?: string) =>
    request<{ ok: boolean; version: number; version_name: string; sha256: string; step_count: number; active: boolean }>(
      `/api/workflows/drafts/${encodeURIComponent(key)}/publish`,
      { method: "POST", body: JSON.stringify({ note }) },
    ),
  workflowVersions: () =>
    request<{ key: string; takeover: boolean; items: T.WorkflowVersion[] }>("/api/workflows/versions"),
  activateWorkflowVersion: (version: number) =>
    request<{ ok: boolean; version: number }>(`/api/workflows/versions/${version}/activate`, {
      method: "POST",
      body: "{}",
    }),
  deactivateWorkflow: () =>
    request<{ ok: boolean; retired_version: number }>("/api/workflows/deactivate", {
      method: "POST",
      body: "{}",
    }),
  /** 当前接管状态（画布徽标；WorkflowPage 与大屏共用） */
  workflowActive: () => request<T.WorkflowActive>("/api/workflows/active"),

  dlq: (limit = 20) => request<{ items: T.DlqItem[] }>(`/api/dlq${q({ limit })}`),

  /** 只读配置快照（GET /api/config） */
  config: () => request<T.AppConfig>("/api/config"),

  /** 某天日报（GET /api/daily-report?day=YYYY-MM-DD）；缺该天返回 404 → ApiError */
  dailyReport: (day?: string) => request<T.DailyReport>(`/api/daily-report${q({ day })}`),

  /** 故障注入演练（POST /api/ops/inject）：真的往总线发命令，用来验证幂等与 DLQ */
  inject: (body: T.InjectRequest) =>
    request<T.InjectResult>("/api/ops/inject", { method: "POST", body: JSON.stringify(body) }),

  /**
   * 「点我试试」发送通道（POST /api/dev/agents/{stage}/send）。
   * 后端已实现（v3 口径）：硬校验不过 422 带 contract_errors（mode 归属/契约可用性，
   * 不往 DLQ 灌垃圾）；业务字段按需填写——200 投出后 advisory 偏差在回执
   * ``advisory_warnings`` 里回显。总线/库没连上回 503。语义见 web-ui/docs/debug-send-api.md。
   */
  mockSend: (stage: string, body: T.MockSendRequest) =>
    request<T.MockSendResult>(`/api/dev/agents/${encodeURIComponent(stage)}/send`, {
      method: "POST",
      body: JSON.stringify(body),
    }),

  /**
   * Event Bus 现值（GET /api/bus/topology）：12 个 mode 的双队列配置 + broker 实时态。
   * broker 不可达时后端回 502/503，页面显示错误横幅并提供重试，不再退回本机镜像。
   */
  busTopology: () => request<T.BusTopologyResponse>("/api/bus/topology"),

  /**
   * 下发某个 mode 的队列配置（PUT /api/bus/agents/{key}）。
   * key 写 "stage.mode" 只改那一条边界；裸 stage 会一次改该 stage 名下全部 mode。
   * 422 时响应带 contract_errors（页面按字段显示，不吞掉）。
   */
  busUpdate: (key: string, body: T.BusUpdateRequest) =>
    request<T.BusUpdateResult>(`/api/bus/agents/${encodeURIComponent(key)}`, {
      method: "PUT",
      body: JSON.stringify(body),
    }),

  /** 每条队列的运行状况（GET /api/bus/queues）：积压 / 未 ack / 消费者 / 绑定 */
  busQueues: (prefix?: string) =>
    request<T.BusQueuesResponse>(`/api/bus/queues${q({ prefix })}`),

  /** 队列最近消息摘要（GET /api/bus/queues/{queue}/peek，编排层内存环形缓冲） */
  busQueuePeek: (queue: string, limit = 10) =>
    request<T.BusPeekResponse>(
      `/api/bus/queues/${encodeURIComponent(queue)}/peek?limit=${limit}`,
    ),

  /** Event Bus 改动台账（GET /api/bus/changes） */
  busChanges: (limit = 20, stage?: string) =>
    request<T.BusChangesResponse>(
      `/api/bus/changes?limit=${limit}${stage ? `&stage=${encodeURIComponent(stage)}` : ""}`,
    ),

  /* 评审暂停（review-pauses）：断点 per-task per-step；pause_id 含 #，路径里必须 encodeURIComponent。
     设断点可能 409（任务已闭环 / 步骤已完成）、422（step 不在 plan_steps 里），错误信息直接透出。 */
  reviewBreakpoints: (taskId?: string) =>
    request<{ items: T.ReviewBreakpoint[] }>(`/api/review-breakpoints${q({ task_id: taskId })}`),
  addReviewBreakpoint: (taskId: string, stepId: string) =>
    request<{ ok: boolean }>("/api/review-breakpoints", {
      method: "POST",
      body: JSON.stringify({ task_id: taskId, step_id: stepId }),
    }),
  deleteReviewBreakpoint: (taskId: string, stepId: string) =>
    request<{ ok: boolean }>(
      `/api/review-breakpoints/${encodeURIComponent(taskId)}/${encodeURIComponent(stepId)}`,
      { method: "DELETE" },
    ),
  reviewPauses: (status?: string, limit = 50) =>
    request<{ items: T.ReviewPause[] }>(`/api/review-pauses${q({ status, limit })}`),
  /** 某 task 的暂停台账全量回放（GET /api/tasks/{id}/pauses，A5 交叉视图，旧→新，含历史 gen）。
     「全部」tab 的数据源：全局列表有 limit 截断（台账 >200 行时老任务记录跌出窗口），
     按任务回放必须走这里，不许用全局列表客户端过滤兜。 */
  taskPauses: (taskId: string) =>
    request<{ count: number; items: T.TaskPause[] }>(
      `/api/tasks/${encodeURIComponent(taskId)}/pauses`,
    ),
  /** 按 task 聚合台账（GET /api/review-pauses/counts）：任务下拉「暂停×N」徽标数据源 */
  reviewPauseCounts: () => request<{ items: T.PauseTaskCount[] }>("/api/review-pauses/counts"),
  /** 效能三口径（doc 16 §5.3）：检查点页副标题行内联 KPI 的数据源；无 404 分支 */
  reviewPauseStats: () => request<T.ReviewPauseStats>("/api/review-pauses/stats"),
  resumeReview: (
    pauseId: string,
    body: {
      action: "confirm" | "override" | "reject";
      actor: string;
      reason?: string;
      output?: Record<string, unknown>;
    },
  ) =>
    request<{ status: string; pause_id: string }>(
      `/api/review-pauses/${encodeURIComponent(pauseId)}/resume`,
      { method: "POST", body: JSON.stringify(body) },
    ),
  /* LLM 配置世代（模型分区「模型配置」）：GET 永远给最新发布代（api_key 为原值，内网信任域）。 */
  llmConfig: () => request<T.LlmConfigResponse>("/api/llm/config"),
  /** 发布一代：校验 → 落库 → 物化 → 换指针 → 逐 agent 总线通知；422 时 detail 是校验原因 */
  llmPublish: (body: { doc: T.LlmConfigDoc; note?: string; actor?: string }) =>
    request<T.LlmPublishResult>("/api/llm/config", { method: "POST", body: JSON.stringify(body) }),
  /** 发布前探连通性：探的是**传进去这份草稿**（不是已发布那一代）。服务端只读——
   *  不落库、不换指针、不推总线。上游不服务你写的那个 model 名会被判 fail 并给出真实 id。 */
  llmProbe: (body: { doc: T.LlmConfigDoc; deep?: boolean }) =>
    request<T.LlmProbeResult>("/api/llm/config/probe", { method: "POST", body: JSON.stringify(body) }),
  llmConfigHistory: (limit = 20) =>
    request<T.LlmConfigHistory>(`/api/llm/config/history${q({ limit })}`),
  /** 回滚 = 把历史那版内容作为新世代重新发布（走全部门，不就地翻指针） */
  llmRollback: (version: string, actor = "ops") =>
    request<T.LlmPublishResult>("/api/llm/config/rollback", {
      method: "POST",
      body: JSON.stringify({ version, actor }),
    }),
  /** 模型网关自述：现在挂在哪一代、默认是哪份、谁在用（永不含 api_key）。
   *  这一条是「IQE 改了 → DSH 用的是不是同一代」的唯一直接证据。 */
  llmGatewayStatus: () => request<T.LlmGatewayStatus>("/api/llm/gateway/status"),
};
