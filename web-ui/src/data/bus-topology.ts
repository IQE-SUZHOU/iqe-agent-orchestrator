/**
 * Event Bus 的**现有配置**——一份本机镜像，不是后端返回的数据。
 *
 * 抄自这三处真源，改仓库默认值时请同步这里（页面会把出处写在每张卡上）：
 *   - `orchestrator/src/iqe_orchestrator/common/bus.py`：`AGENT_QUEUES`（队列 / 绑定键 / prefetch）、
 *     `_queue_args`（TTL、死信交换机与路由键）、`declare_topology`（共享队列与绑定）
 *   - `orchestrator/src/iqe_orchestrator/tools/setup_broker.py`：vhost、账号、每个账号的权限矩阵
 *   - `scripts/run_local.sh`：每个 stage 用哪个账号、HTTP 端口是多少
 *
 * 后端接口（`GET /api/bus/topology`）补齐后，本页改成读接口返回值，这份文件只留作兜底。
 */

export interface BusAgent {
  /** 与 `common/bus.py` 的 stage 键一致 */
  stage: string;
  /** 中文名，只用于界面 */
  label: string;
  /** 该 agent 独占的队列 */
  queue: string;
  /** 命令交换机（星型拓扑：只有编排层能写） */
  exchange: string;
  /** 队列绑到命令交换机上用的绑定键 */
  bindingKey: string;
  /** 并发度：`channel.set_qos(prefetch_count=…)` */
  prefetch: number;
  /** 队列参数 `x-message-ttl`（毫秒）：在队列里熬过这个时长直接被丢进死信 */
  messageTtlMs: number;
  /** `x-dead-letter-exchange` */
  dlqExchange: string;
  /** `x-dead-letter-routing-key` */
  dlqBindingKey: string;
  /** broker 账号（权限矩阵按 stage 生成） */
  account: string;
  /** 该 agent 的 HTTP 探活端口（`run_local.sh` 的 ports 表） */
  httpPort: number;
  /** 该 agent 承担的模式（决定 `ci.cmd.<stage>.<mode>` 里的 mode 段） */
  modes: string[];
}

export interface BusExchange {
  name: string;
  type: "topic";
  /** 谁能写：星型拓扑的强约束写在 broker 权限上 */
  writers: string;
  /** 谁在消费（绑到它上面的队列） */
  consumedBy: string;
}

export interface BusSharedQueue {
  name: string;
  boundTo: string;
  bindingKey: string;
  /** 毫秒；null = 不设 TTL */
  ttlMs: number | null;
  /** `x-max-length`；null = 不设上限 */
  maxLength: number | null;
  note: string;
}

export const BUS_VHOST = "ci";

/** 信封层 TTL（`common/config.py` 的 `TTL_MS`），和队列 TTL 是两回事 */
export const ENVELOPE_TTL_MS = 900_000;

export const BUS_EXCHANGES: BusExchange[] = [
  {
    name: "ci.cmd",
    type: "topic",
    writers: "只有编排层（账号 ci_orch）",
    consumedBy: "q.agent.*（8 个）",
  },
  {
    name: "ci.result",
    type: "topic",
    writers: "各 agent（各自的 ci.result.<stage>）",
    consumedBy: "q.orch.results · q.audit.results",
  },
  {
    name: "ci.event",
    type: "topic",
    writers: "编排层与 agent",
    consumedBy: "q.orch.events · q.audit.events",
  },
  {
    name: "ci.dlx",
    type: "topic",
    writers: "broker 死信投递（不是应用）",
    consumedBy: "q.dlq",
  },
];

export const BUS_AGENTS: BusAgent[] = [
  {
    stage: "monitor",
    label: "监视",
    queue: "q.agent.monitor",
    exchange: "ci.cmd",
    bindingKey: "ci.cmd.monitor.#",
    prefetch: 1,
    messageTtlMs: 3_600_000,
    dlqExchange: "ci.dlx",
    dlqBindingKey: "ci.dlq.monitor",
    account: "ci_agent_monitor",
    httpPort: 8101,
    modes: ["monitor.scan"],
  },
  {
    stage: "triage",
    label: "分类",
    queue: "q.agent.triage",
    exchange: "ci.cmd",
    bindingKey: "ci.cmd.triage.#",
    prefetch: 4,
    messageTtlMs: 3_600_000,
    dlqExchange: "ci.dlx",
    dlqBindingKey: "ci.dlq.triage",
    account: "ci_agent_triage",
    httpPort: 8102,
    modes: ["triage.classify"],
  },
  {
    stage: "reviewer",
    label: "评审",
    queue: "q.agent.reviewer",
    exchange: "ci.cmd",
    bindingKey: "ci.cmd.reviewer.#",
    prefetch: 4,
    messageTtlMs: 3_600_000,
    dlqExchange: "ci.dlx",
    dlqBindingKey: "ci.dlq.reviewer",
    account: "ci_agent_reviewer",
    httpPort: 8103,
    modes: ["reviewer.gate1", "reviewer.gate2", "reviewer.gate3"],
  },
  {
    stage: "remediation",
    label: "修复",
    queue: "q.agent.remediation",
    exchange: "ci.cmd",
    bindingKey: "ci.cmd.remediation.#",
    prefetch: 2,
    messageTtlMs: 3_600_000,
    dlqExchange: "ci.dlx",
    dlqBindingKey: "ci.dlq.remediation",
    account: "ci_agent_remediation",
    httpPort: 8104,
    modes: ["remediation.fix"],
  },
  {
    stage: "reproduction",
    label: "复现",
    queue: "q.agent.reproduction",
    exchange: "ci.cmd",
    bindingKey: "ci.cmd.reproduction.#",
    prefetch: 4,
    messageTtlMs: 3_600_000,
    dlqExchange: "ci.dlx",
    dlqBindingKey: "ci.dlq.reproduction",
    account: "ci_agent_reproduction",
    httpPort: 8105,
    modes: ["reproduction.evidence", "reproduction.verify"],
  },
  {
    stage: "regression",
    label: "回归",
    queue: "q.agent.regression",
    exchange: "ci.cmd",
    bindingKey: "ci.cmd.regression.#",
    prefetch: 2,
    messageTtlMs: 3_600_000,
    dlqExchange: "ci.dlx",
    dlqBindingKey: "ci.dlq.regression",
    account: "ci_agent_regression",
    httpPort: 8106,
    modes: ["regression.check", "regression.bisect"],
  },
  {
    stage: "ticketing",
    label: "建单",
    queue: "q.agent.ticketing",
    exchange: "ci.cmd",
    bindingKey: "ci.cmd.ticketing.#",
    prefetch: 2,
    messageTtlMs: 3_600_000,
    dlqExchange: "ci.dlx",
    dlqBindingKey: "ci.dlq.ticketing",
    account: "ci_agent_ticketing",
    httpPort: 8107,
    modes: ["ticketing.create"],
  },
  {
    stage: "reporting",
    label: "报告",
    queue: "q.agent.reporting",
    exchange: "ci.cmd",
    bindingKey: "ci.cmd.reporting.#",
    prefetch: 2,
    messageTtlMs: 3_600_000,
    dlqExchange: "ci.dlx",
    dlqBindingKey: "ci.dlq.reporting",
    account: "ci_agent_reporting",
    httpPort: 8108,
    modes: ["reporting.subtask"],
  },
];

/** 非 agent 队列：拓扑由编排层声明，agent 账号读不到它们 */
export const BUS_SHARED_QUEUES: BusSharedQueue[] = [
  {
    name: "q.orch.results",
    boundTo: "ci.result",
    bindingKey: "ci.result.*",
    ttlMs: 3_600_000,
    maxLength: null,
    note: "编排层消费 agent 结果的地方",
  },
  {
    name: "q.orch.events",
    boundTo: "ci.event",
    bindingKey: "ci.event.#",
    ttlMs: 3_600_000,
    maxLength: null,
    note: "事件流（台账、进度）",
  },
  {
    name: "q.dlq",
    boundTo: "ci.dlx",
    bindingKey: "ci.dlq.#",
    ttlMs: null,
    maxLength: null,
    note: "死信落这里，运行状态页的 DLQ 表读的是库里的副本",
  },
  {
    name: "q.audit.results",
    boundTo: "ci.result",
    bindingKey: "ci.result.*",
    ttlMs: 7 * 86_400_000,
    maxLength: 50_000,
    note: "审计镜像，留 7 天",
  },
  {
    name: "q.audit.events",
    boundTo: "ci.event",
    bindingKey: "ci.event.#",
    ttlMs: 30 * 86_400_000,
    maxLength: 50_000,
    note: "审计镜像，留 30 天",
  },
];

/** 每个 agent 账号在 broker 上的权限（setup_broker.py 的权限矩阵，界面只读展示） */
export function accountPermissions(stage: string): { configure: string; write: string; read: string } {
  return {
    configure: `^(q\\.agent\\.${stage}|ci\\.result)$`,
    write: "^ci\\.result$",
    read: `^q\\.agent\\.${stage}$`,
  };
}

export const BUS_SOURCE_NOTE =
  "orchestrator/src/iqe_orchestrator/common/bus.py · tools/setup_broker.py · scripts/run_local.sh";
