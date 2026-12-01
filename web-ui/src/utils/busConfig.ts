/**
 * Event Bus 配置的本机层：草稿存储、与仓库默认值的差异、本机校验。
 *
 * 为什么要本机校验而不是「先存上去再说」：这套参数里有一半写错以后，故障现象离原因很远——
 * 队列名改了 → agent 声明队列时被 broker 按权限拒（403）；绑定键前缀改了 → 命令永远收不到，
 * 在队列里熬到 TTL 才进 DLQ；队列 TTL / 死信交换机改了 → RabbitMQ 队列参数不可变，
 * 重新声明直接 406 PRECONDITION_FAILED。这些都该在提交前就摆在脸上。
 */

import {
  BUS_AGENTS,
  ENVELOPE_TTL_MS,
  accountPermissions,
  type BusAgent,
} from "../data/bus-topology";

const STORE_KEY = "iqe.bus.config.v1";

/** 界面上允许编辑的字段（其余字段属于代码或部署清单，改这里没用） */
export type BusEditableField =
  | "queue"
  | "exchange"
  | "bindingKey"
  | "prefetch"
  | "messageTtlMs"
  | "dlqExchange"
  | "dlqBindingKey"
  | "account";

export interface FieldDef {
  field: BusEditableField;
  label: string;
  kind: "text" | "number";
  /** 输入框下方的一行说明 */
  hint: string;
  /** 这项改动要靠什么才生效 */
  apply: "reload" | "redeclare" | "broker";
}

export const BUS_FIELDS: FieldDef[] = [
  {
    field: "queue",
    label: "队列名",
    kind: "text",
    hint: "agent 独占队列。账号的 configure 权限只覆盖 q.agent.<stage>，改名会被 broker 拒。",
    apply: "redeclare",
  },
  {
    field: "exchange",
    label: "命令交换机",
    kind: "text",
    hint: "星型拓扑：只有编排层能写 ci.cmd，agent 队列绑在它上面。",
    apply: "redeclare",
  },
  {
    field: "bindingKey",
    label: "绑定键",
    kind: "text",
    hint: "命令的 routing key 是 ci.cmd.<stage>.<mode>，前缀对不上就永远收不到。",
    apply: "reload",
  },
  {
    field: "prefetch",
    label: "预取（并发度）",
    kind: "number",
    hint: "channel.set_qos：同时处理几条。慢剧本（复现 45s）靠它不卡住整条队列。",
    apply: "reload",
  },
  {
    field: "messageTtlMs",
    label: "队列消息 TTL（毫秒）",
    kind: "number",
    hint: `在队列里熬过这个时长会被投进死信。信封另有 TTL ${ENVELOPE_TTL_MS} 毫秒，两者独立。`,
    apply: "redeclare",
  },
  {
    field: "dlqExchange",
    label: "死信交换机",
    kind: "text",
    hint: "队列声明时引用，必须已存在；agent 账号没有声明交换机的权限。",
    apply: "redeclare",
  },
  {
    field: "dlqBindingKey",
    label: "死信路由键",
    kind: "text",
    hint: "q.dlq 绑的是 ci.dlq.#，换前缀等于死信没人收。",
    apply: "redeclare",
  },
  {
    field: "account",
    label: "broker 账号",
    kind: "text",
    hint: "权限矩阵按 stage 生成（setup_broker.py）。改名等于没有 read 权限。",
    apply: "broker",
  },
];

export interface BusIssue {
  field: string;
  message: string;
  level: "error" | "warn";
}

export interface BusDiff {
  field: BusEditableField;
  label: string;
  before: string | number;
  after: string | number;
}

type Drafts = Record<string, Partial<BusAgent>>;

export function readDrafts(): Drafts {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as Drafts;
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function writeDrafts(d: Drafts) {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(d));
  } catch {
    // 隐私模式 / 配额满：界面照常工作，只是刷新后草稿没了
  }
}

export function draftFor(stage: string): Partial<BusAgent> {
  return readDrafts()[stage] ?? {};
}

export function saveDraft(stage: string, patch: Partial<BusAgent>) {
  const all = readDrafts();
  all[stage] = { ...all[stage], ...patch };
  writeDrafts(all);
}

export function resetDraft(stage: string) {
  const all = readDrafts();
  delete all[stage];
  writeDrafts(all);
}

export function clearDrafts() {
  writeDrafts({});
}

export function defaultFor(stage: string): BusAgent {
  const found = BUS_AGENTS.find((a) => a.stage === stage);
  return found ?? BUS_AGENTS[0];
}

/** 仓库默认 + 本机草稿 = 页面上正在编辑的那份 */
export function mergedFor(stage: string): BusAgent {
  return { ...defaultFor(stage), ...draftFor(stage) };
}

/** 与给定基准（仓库默认或后端下发的现值）逐字段比对 */
export function diffAgainst(cfg: BusAgent, base: BusAgent): BusDiff[] {
  const out: BusDiff[] = [];
  for (const f of BUS_FIELDS) {
    const before = base[f.field];
    const after = cfg[f.field];
    if (before !== after) {
      out.push({
        field: f.field,
        label: f.label,
        before: before as string | number,
        after: after as string | number,
      });
    }
  }
  return out;
}

export function diffFor(stage: string): BusDiff[] {
  return diffAgainst(mergedFor(stage), defaultFor(stage));
}

export function editedStages(): string[] {
  return BUS_AGENTS.map((a) => a.stage).filter((s) => diffFor(s).length > 0);
}

/** 单个 agent 的自检：规则全部来自 bus.py 与 setup_broker.py 的实际约束 */
export function validateBusConfig(cfg: BusAgent): BusIssue[] {
  const issues: BusIssue[] = [];
  const perm = accountPermissions(cfg.stage);

  if (cfg.queue !== `q.agent.${cfg.stage}`) {
    issues.push({
      field: "queue",
      level: "error",
      message: `账号 ${cfg.account} 的 configure 权限是 ${perm.configure}，声明别的队列会被 broker 拒（403）。`,
    });
  }
  if (!cfg.queue.startsWith("q.")) {
    issues.push({ field: "queue", level: "warn", message: "队列名约定以 q. 开头，运行状态页与文档都按这个前缀读。" });
  }
  if (cfg.exchange !== "ci.cmd") {
    issues.push({
      field: "exchange",
      level: "error",
      message: "命令只从 ci.cmd 下发；绑到别的交换机等于这个 agent 不再接收命令。",
    });
  }
  const rkPrefix = `ci.cmd.${cfg.stage}.`;
  if (!cfg.bindingKey.startsWith(rkPrefix)) {
    issues.push({
      field: "bindingKey",
      level: "error",
      message: `命令 routing key 形如 ${rkPrefix}<mode>，前缀不是 ${rkPrefix} 就一条都收不到。`,
    });
  } else if (!cfg.bindingKey.endsWith("#")) {
    issues.push({
      field: "bindingKey",
      level: "warn",
      message: "不带 # 只收特定 mode，其余 mode 的命令会在队列里熬到 TTL 然后进 DLQ。",
    });
  }
  const pf = Number(cfg.prefetch);
  if (!Number.isFinite(pf) || pf < 1) {
    issues.push({ field: "prefetch", level: "error", message: "prefetch 至少 1；0 或不合法等于不消费。" });
  } else if (!Number.isInteger(pf)) {
    issues.push({ field: "prefetch", level: "error", message: "prefetch 必须是整数。" });
  } else if (pf > 16) {
    issues.push({
      field: "prefetch",
      level: "warn",
      message: "并发超过 16 时，慢剧本会同时抢数据库与 broker，演示环境通常不需要。",
    });
  }
  const ttl = Number(cfg.messageTtlMs);
  if (!Number.isFinite(ttl) || ttl < 1000) {
    issues.push({ field: "messageTtlMs", level: "error", message: "TTL 必须是毫秒级的正数。" });
  } else if (ttl < 60_000) {
    issues.push({
      field: "messageTtlMs",
      level: "warn",
      message: "小于 1 分钟：agent 稍微排队，命令就直接进 DLQ。",
    });
  } else if (ttl > 86_400_000) {
    issues.push({ field: "messageTtlMs", level: "warn", message: "大于 1 天：过期命令会在队列里滞留很久才被判定。" });
  }
  if (cfg.dlqExchange !== "ci.dlx") {
    issues.push({
      field: "dlqExchange",
      level: "error",
      message: "队列声明会引用死信交换机；agent 账号无权声明新交换机，不存在的名字直接声明失败。",
    });
  }
  if (!cfg.dlqBindingKey.startsWith("ci.dlq.")) {
    issues.push({
      field: "dlqBindingKey",
      level: "warn",
      message: "q.dlq 绑 ci.dlq.#，换前缀后死信进 DLQ 表的路径会断。",
    });
  }
  if (cfg.account !== `ci_agent_${cfg.stage}`) {
    issues.push({
      field: "account",
      level: "warn",
      message: `权限矩阵按 stage 生成（read 只给了 ${perm.read}）；换名字要先重跑 setup_broker.py。`,
    });
  }
  return issues;
}

/** 跨 agent 的冲突：同一份草稿集里互相打架的配置 */
export function findCrossIssues(list: BusAgent[]): BusIssue[] {
  const issues: BusIssue[] = [];
  const byQueue = new Map<string, string[]>();
  const byAccount = new Map<string, string[]>();
  for (const a of list) {
    byQueue.set(a.queue, [...(byQueue.get(a.queue) ?? []), a.stage]);
    byAccount.set(a.account, [...(byAccount.get(a.account) ?? []), a.stage]);
  }
  for (const [queue, stages] of byQueue) {
    if (stages.length > 1) {
      issues.push({
        field: "queue",
        level: "error",
        message: `${queue} 被 ${stages.join(" 与 ")} 同时占用：两个 agent 会抢同一条队列。`,
      });
    }
  }
  for (const [account, stages] of byAccount) {
    if (stages.length > 1) {
      issues.push({
        field: "account",
        level: "error",
        message: `${account} 被 ${stages.join(" 与 ")} 共用：账号 read 权限只覆盖自己那条队列。`,
      });
    }
  }
  return issues;
}

/** 改动生效条件说明（页面折叠块用，避免「改了没生效」这种查半天的坑） */
export const APPLY_NOTES: { apply: FieldDef["apply"]; text: string }[] = [
  {
    apply: "reload",
    text: "绑定键与 prefetch 属于运行期：重启该 agent 进程即可（绑定可以在不删队列的情况下增删）。",
  },
  {
    apply: "redeclare",
    text:
      "队列名 / TTL / 死信参数属于队列声明：RabbitMQ 的队列参数不可变，改这些要先删旧队列再声明，" +
      "否则声明请求直接 406 PRECONDITION_FAILED（channel 异常，agent 起不来）。",
  },
  {
    apply: "broker",
    text: "账号与权限属于 broker 侧：改完要重跑 python -m iqe_orchestrator.tools.setup_broker（可先 --dry-run 看结构）。",
  },
];

export function fmtMs(ms: number): string {
  if (!Number.isFinite(ms)) return "—";
  if (ms % 86_400_000 === 0) return `${ms / 86_400_000} 天`;
  if (ms % 3_600_000 === 0) return `${ms / 3_600_000} 小时`;
  if (ms % 60_000 === 0) return `${ms / 60_000} 分钟`;
  return `${ms} 毫秒`;
}
