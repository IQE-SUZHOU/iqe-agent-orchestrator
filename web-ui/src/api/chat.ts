/**
 * 聊天适配器：首页聊天的唯一后端边界（契约全文见 web-ui/docs/chat-contract.md）。
 * 缺省 httpAdapter（真后端），只有 `VITE_CHAT_BACKEND=mock` 才是本地演练。
 * 另有一条运行时开关：页面挂载时探测 `GET /api/chat/health`，探测明确失败就退回 mock，
 * 界面同时显示「助手未启用」——不许静默假装成功。
 */
import { ref } from "vue";
import { t } from "../i18n";

export interface ChatContext {
  sessionId: string;
  /** 可选上下文：把某个任务带进对话。前端模型里叫 taskId（对齐 api/types.ts），
   *  发到后端的字段名是 `subtask_id`（编排层的任务实体是 subtask，见契约 §4 的命名换代说明）。 */
  taskId?: string | null;
  /** 本轮用哪一份模型：取「设置 → 模型」已发布模型池里的名字；
   *  空 = 不指定，由服务端走默认那一份（`iqe-active`）。 */
  model?: string | null;
}

/** 一帧里的外部调用记录。后端只保证 kind/name/at；`at` 在适配器里归一成 ISO，页面直接交给 fmtTime。 */
export interface ChatTraceStep {
  kind?: string;
  name: string;
  at?: string;
}

/** 一轮的 token 用量与耗时（usage 帧）。字段全部可选：后端给多少算多少。 */
export interface ChatUsage {
  input_tokens?: number;
  output_tokens?: number;
  total_tokens?: number;
  elapsed_ms?: number;
}

/** 本轮的模型身份（meta 帧）。`new_session: true` = 服务端把上下文重开了。 */
export interface ChatMeta {
  provider?: string;
  model?: string;
  new_session?: boolean;
  /** 助手槽满时这一轮排过队：等了多久（毫秒）。没排队就不会出现这两个键。 */
  queued_ms?: number;
  /** 排到它之前已有多少轮在跑或先排队。 */
  ahead_turns?: number;
}

/** 安静期的一口事实（中继在保活节拍上补的）。这里只收数字与名字：
 *  「正在做什么」那句话由界面按语言说，后端不替界面写文案。 */
export interface ChatProgress {
  elapsed_s?: number;
  quiet_s?: number;
  chars?: number;
  reasoning_chars?: number;
  tools?: number;
  last_tool?: string | null;
}

/** 一帧 SSE 事件的解析结果。
 *  向后兼容原则：帧里出现这里没登记的键，解析时直接忽略，不许报错、不许中断这一轮。 */
export interface ChatDelta {
  text?: string;
  /** 思考增量。默认不渲染成正文（思考链不是结论，混进正文会让用户把推理当事实）。 */
  reasoning?: string;
  trace?: ChatTraceStep | ChatTraceStep[];
  usage?: ChatUsage;
  meta?: ChatMeta;
  /** 安静期的进度。只在流式期间有意义：这一轮收尾时要清掉，否则界面挂着一条过期的「正在跑」。 */
  progress?: ChatProgress;
  /** 这一轮是被停掉的（用户点「停止」/探测超时），不是故障：界面用「已中断」而不是红字错误。 */
  stopped?: boolean;
  done?: boolean;
  error?: string;
  /** 跟在 error 后面的一句「接下来该怎么办」。 */
  hint?: string;
  /** 这一轮的结果可以从服务端台账取回（界面据此决定要不要给「取回」这个按钮）。 */
  recoverable?: boolean;
  /** 浏览器/传输层自己的原话：收着给排障看，不当成结论显示。 */
  detail?: string;
}

export interface ChatAdapter {
  readonly id: "mock" | "http";
  /** 状态行展示用（如「本地演练」/「后端 /api/chat」） */
  readonly label: string;
  /** false → 状态行显示「后端未接入」 */
  readonly live: boolean;
  send(input: string, ctx: ChatContext, signal?: AbortSignal): AsyncIterable<ChatDelta>;
}

/* ------------------------------ 运行时开关 ------------------------------ */

export interface ChatHealth {
  ok: boolean;
  provider?: string;
  model?: string;
  upstream_ok?: boolean;
  error?: string;
}

/** 助手是否启用：`null` = 还没探测完（界面必须显示「检测中」，不许猜一个答案）。 */
export const assistantEnabled = ref<boolean | null>(null);
/** 探测到的模型名（状态行要带出来，用户才知道自己在对谁说话）。 */
export const assistantModel = ref<string | null>(null);
/** 未启用的原因（后端给的 `error` 或我们判出来的 HTTP/超时），状态行原样显示。 */
export const assistantError = ref<string | null>(null);

/** 4 秒：比一次页面挂载慢一点，比「点了发送才知道不通」快得多。 */
const HEALTH_TIMEOUT_MS = 4000;
let healthInflight: Promise<boolean> | null = null;

/** `signal.aborted` / fetch 抛 AbortError 都是「我们主动断的」，不能报成网络错误。 */
function isAbort(e: unknown): boolean {
  return typeof e === "object" && e !== null && (e as { name?: unknown }).name === "AbortError";
}

/** 探测助手是否启用（页面挂载时调用一次；并发调用共用同一次请求）。 */
export function probeAssistant(): Promise<boolean> {
  if (healthInflight) return healthInflight;
  healthInflight = (async () => {
    const ac = new AbortController();
    const timer = setTimeout(() => ac.abort(), HEALTH_TIMEOUT_MS);
    try {
      const res = await fetch("/api/chat/health", {
        method: "GET",
        headers: { accept: "application/json" },
        signal: ac.signal,
      });
      // 404/405：这份构建的后端连这个路由都没有 = 助手不可能启用，别把它算成「网络错误」。
      if (res.status === 404 || res.status === 405) {
        assistantEnabled.value = false;
        assistantModel.value = null;
        assistantError.value = t("chat.assistantNoRoute");
        return false;
      }
      let body: ChatHealth | null = null;
      try {
        body = (await res.json()) as ChatHealth;
      } catch {
        body = null;
      }
      const ok = res.ok && body?.ok === true;
      assistantEnabled.value = ok;
      assistantModel.value = ok ? (body?.model ?? null) : null;
      assistantError.value = ok
        ? null
        : (body?.error ?? t("chat.assistantHttp", { status: res.status }));
      return ok;
    } catch (e) {
      assistantEnabled.value = false;
      assistantModel.value = null;
      assistantError.value = isAbort(e)
        ? t("chat.assistantTimeout")
        : t("chat.netError", { msg: (e as Error).message });
      return false;
    } finally {
      clearTimeout(timer);
      healthInflight = null;
    }
  })();
  return healthInflight;
}

/* ------------------------------- mock ------------------------------- */

/** kw = 用户输入里的匹配词（中文也得命中），属于数据不是文案 → 标 i18n-allow 豁免审计；
 *  labelKey 才是界面文案。 */
const ROUTES = [
  { kw: ["任务", "case", "用例", "分诊", "列表", "task"], to: "/tasks", labelKey: "nav.tasks" }, // i18n-allow
  // 「计划」页已下线（featureFlags.ts）：计划类问法走巡检页（含计划列表与执行台账），
  // 步骤链/编排类问法走 Workflow 编排页。
  { kw: ["计划", "plan"], to: "/scans", labelKey: "nav.scans" }, // i18n-allow
  { kw: ["workflow", "编排", "步骤", "画布", "dag"], to: "/workflows", labelKey: "nav.workflows" }, // i18n-allow
  { kw: ["扫描", "巡检", "scan", "触发", "inspect"], to: "/scans", labelKey: "nav.scans" }, // i18n-allow
  { kw: ["日报", "报告", "报表", "report"], to: "/reports", labelKey: "nav.reports" }, // i18n-allow
  {
    kw: ["健康", "运行", "dlq", "计数器", "状态", "health", "ops"], // i18n-allow
    to: "/ops",
    labelKey: "nav.ops",
  },
  { kw: ["设置", "配置", "plan_mode", "setting"], to: "/settings", labelKey: "nav.settings" }, // i18n-allow
  {
    kw: ["总览", "工作台", "指标", "统计", "dashboard", "metric"], // i18n-allow
    to: "/dashboard",
    labelKey: "nav.dashboard",
  },
];

function draftReply(input: string, ctx: ChatContext): string {
  const text = input.toLowerCase();
  const hit = ROUTES.find((r) => r.kw.some((k) => text.includes(k)));
  const lines: string[] = [];

  lines.push(t("chat.draftDisclaimer"));
  lines.push("");

  if (hit) {
    lines.push(t("chat.routeHint", { label: t(hit.labelKey), to: hit.to }));
    lines.push("");
  }

  if (ctx.taskId) {
    lines.push(t("chat.taskHint", { id: ctx.taskId }));
    lines.push("");
  }

  lines.push(t("chat.draftIntro"));
  lines.push("");
  lines.push(t("chat.draftPoint1"));
  lines.push(t("chat.draftPoint2"));
  lines.push(t("chat.draftPoint3"));
  lines.push(t("chat.draftPoint4"));
  lines.push("");
  lines.push(t("chat.draftOutro"));

  return lines.join("\n");
}

const mockAdapter: ChatAdapter = {
  id: "mock",
  // getter：状态行每次渲染都重新求值，切换语言立刻跟着变
  get label() {
    return t("chat.adapterMock");
  },
  live: false,
  async *send(input, ctx, signal) {
    const full = draftReply(input, ctx);
    // 按 24 字符切片模拟流式输出
    for (let i = 0; i < full.length; i += 24) {
      if (signal?.aborted) {
        yield { stopped: true, done: true };
        return;
      }
      yield { text: full.slice(i, i + 24) };
      await new Promise((r) => setTimeout(r, 18));
    }
    yield { done: true };
  },
};

/* ------------------------------- http ------------------------------- */

/** 帧里的 `at` 是 epoch，秒和毫秒都可能给（1733385600 是秒）。用阈值判定而不是猜：
 *  1e11 毫秒 = 1973-01，任何合理年代的毫秒时间戳都大于它。 */
function epochToIso(v: number): string | undefined {
  const d = new Date(v < 1e11 ? v * 1000 : v);
  return Number.isNaN(d.getTime()) ? undefined : d.toISOString();
}

function toTraceStep(raw: unknown): ChatTraceStep | null {
  if (typeof raw !== "object" || raw === null) return null;
  const frame = raw as Record<string, unknown>;
  const kind = typeof frame.kind === "string" ? frame.kind : undefined;
  const step: ChatTraceStep = {
    // 名字缺失时退回 kind，两个都没有就留空让界面给「未命名调用」
    name: typeof frame.name === "string" ? frame.name : (kind ?? ""),
  };
  if (kind !== undefined) step.kind = kind;
  if (typeof frame.at === "number") {
    const iso = epochToIso(frame.at);
    if (iso) step.at = iso;
  } else if (typeof frame.at === "string") {
    step.at = frame.at;
  }
  return step;
}

/** 帧 → ChatDelta。只挑认识的键，其余忽略：后端将来加字段不需要前端先改。 */
function parseFrame(payload: string): ChatDelta | null {
  if (!payload || payload === "[DONE]") return { done: true };
  let parsed: unknown;
  try {
    parsed = JSON.parse(payload);
  } catch {
    return null;
  }
  if (typeof parsed !== "object" || parsed === null) return null;
  const frame = parsed as Record<string, unknown>;
  const delta: ChatDelta = {};
  if (typeof frame.text === "string") delta.text = frame.text;
  if (typeof frame.reasoning === "string") delta.reasoning = frame.reasoning;
  if (typeof frame.error === "string") delta.error = frame.error;
  if (frame.done === true) delta.done = true;
  if (typeof frame.usage === "object" && frame.usage !== null) delta.usage = frame.usage as ChatUsage;
  if (typeof frame.meta === "object" && frame.meta !== null) delta.meta = frame.meta as ChatMeta;
  if (typeof frame.status === "object" && frame.status !== null) {
    delta.progress = frame.status as ChatProgress;
  }
  if (frame.trace !== undefined) {
    const rawSteps: unknown[] = Array.isArray(frame.trace) ? frame.trace : [frame.trace];
    const steps = rawSteps.map(toTraceStep).filter((s): s is ChatTraceStep => s !== null);
    if (steps.length === 1) delta.trace = steps[0];
    else if (steps.length > 1) delta.trace = steps;
  }
  return delta;
}

/** 断流怎么说才不骗人。
 *
 * 浏览器掐流的原话不可操作：Firefox 报 `TypeError: Error in input stream`，Chrome 报
 * 「network error」——都是「我这边的连接断了」，不是「助手算错了」。把这句原话直接当错误
 * 文案甩给用户，遮住的恰好是最要紧的一句：这一轮在服务端往往还在跑，**已经发生的写也不会
 * 撤回**，重发一次「确认」在带写操作的轮次里是危险动作。原话收进 detail：排障要看得见，
 * 界面上不该拿它当结论。
 */
function transportBreak(receivedChars: number, e: unknown): ChatDelta {
  const err = e as { message?: unknown } | null;
  return {
    error: t(receivedChars > 0 ? "chat.streamBrokenAfterText" : "chat.streamBroken"),
    hint: t("chat.streamBrokenHint"),
    recoverable: true,
    detail: typeof err?.message === "string" ? err.message : String(e),
    done: true,
  };
}

const httpAdapter: ChatAdapter = {
  id: "http",
  get label() {
    return t("chat.adapterHttp");
  },
  live: true,
  async *send(input, ctx, signal) {
    let res: Response;
    try {
      res = await fetch("/api/chat", {
        method: "POST",
        headers: { "content-type": "application/json", accept: "text/event-stream" },
        body: JSON.stringify({
          session_id: ctx.sessionId,
          message: input,
          subtask_id: ctx.taskId ?? null,
          // 不指定就不发这个键：老后端 `extra="forbid"` 会拒掉多余字段，
          // 而「默认那一份」本来就该由服务端解析，不必前端替它写死。
          ...(ctx.model ? { model: ctx.model } : {}),
        }),
        signal,
      });
    } catch (e) {
      if (signal?.aborted || isAbort(e)) {
        yield { stopped: true, error: t("chat.aborted"), done: true };
        return;
      }
      yield {
        error: t("chat.netError", { msg: (e as Error).message }),
        // 请求已经发出去了：服务端可能照样跑完这一轮。同一条安全提示不能省。
        hint: t("chat.streamBrokenHint"),
        recoverable: true,
        done: true,
      };
      return;
    }
    if (!res.ok || !res.body) {
      yield { error: t("chat.httpError", { status: res.status }), done: true };
      return;
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    // 已经到手多少正文：断流时要据此分清「一个字都没收到」和「收到一半」——
    // 这两件事对用户的下一步完全不同（后者通常不必重问）。
    let receivedChars = 0;
    while (true) {
      // 用户点了「停止」：abort 会让正在等待的 reader.read() 抛 AbortError，
      // 这里先自己判一次，好让「已停止」这条路径不依赖异常控制流。
      if (signal?.aborted) {
        void reader.cancel();
        yield { stopped: true, error: t("chat.aborted"), done: true };
        return;
      }
      let value: Uint8Array | undefined;
      let finished = false;
      try {
        const chunk = await reader.read();
        value = chunk.value;
        finished = chunk.done === true;
      } catch (e) {
        if (signal?.aborted || isAbort(e)) {
          yield { stopped: true, error: t("chat.aborted"), done: true };
        } else {
          yield transportBreak(receivedChars, e);
        }
        return;
      }
      if (finished || !value) break;
      buf += dec.decode(value, { stream: true });
      const events = buf.split("\n\n");
      buf = events.pop() ?? "";
      for (const chunk of events) {
        for (const line of chunk.split("\n")) {
          if (!line.startsWith("data:")) continue;
          const payload = line.slice(5).trim();
          const delta = parseFrame(payload);
          if (delta === null) {
            // 单条解析失败不结束这一轮：正文已经到手，红字提示就够了
            yield { error: t("chat.parseError", { payload: payload.slice(0, 80) }) };
            continue;
          }
          if (delta.text) receivedChars += delta.text.length;
          yield delta;
        }
      }
    }
    buf += dec.decode(); // 冲掉解码器里剩下的半个字符
    // 流结束时尾巴上可能还挂着没有空行收尾的最后一帧，不补这一口就会少一段正文
    for (const line of buf.trim().split("\n")) {
      if (!line.startsWith("data:")) continue;
      const delta = parseFrame(line.slice(5).trim());
      if (delta) {
        if (delta.text) receivedChars += delta.text.length;
        yield delta;
      }
    }
    yield { done: true };
  },
};

/** 构建期选定的适配器。
 *  为什么缺省是真后端而不是 mock：`dist` 是构建期产物（镜像里 `npm run build` 烧进去），
 *  缺省若是 mock，线上想启用助手就得重打镜像。要本地演练必须显式 `VITE_CHAT_BACKEND=mock`。 */
export const chatAdapter: ChatAdapter =
  import.meta.env.VITE_CHAT_BACKEND === "mock" ? mockAdapter : httpAdapter;

/** 运行时真正用的那个适配器：探测明确失败就退回 mock，界面同时显示「助手未启用」。
 *  探测还没回来（null）时用 httpAdapter —— 真不通就让错误出现在这一轮里，不预先假装。 */
export function activeAdapter(): ChatAdapter {
  if (chatAdapter.id === "mock") return mockAdapter;
  return assistantEnabled.value === false ? mockAdapter : httpAdapter;
}

/** 服务端台账里的一轮（`GET /api/chat/turns`），字段与 `chat_turns` 表一一对应。 */
export interface ChatTurnRecord {
  question: string;
  answer: string | null;
  reasoning: string | null;
  tools: string[];
  usage: ChatUsage | Record<string, never>;
  model: string | null;
  provider: string | null;
  outcome: string;
  error: string | null;
  frames: number;
  keepalives: number;
  first_frame_ms: number | null;
  elapsed_s: number | null;
  /** 上游没说完就被截断：这条答案不完整，界面上不许装作完整。 */
  partial: boolean;
  created_at: string;
}

/** 把这一会话在服务端跑过的轮次捞回来。
 *
 * 断流以后这一条是救命用的：浏览器报「流中断」时，那一轮往往已经跑完、写也落了。
 * 「取回」比「重问一遍」安全——重问在带写操作的轮次里可能就是再触发一次。
 * 返回 null 表示台账取不到（没库、表没建、请求失败）：界面据此说「取不回」，
 * 不能说成「服务端什么都没跑」。
 */
export async function fetchTurns(sessionId: string, limit = 5): Promise<ChatTurnRecord[] | null> {
  let res: Response;
  try {
    res = await fetch(`/api/chat/turns?session_id=${encodeURIComponent(sessionId)}&limit=${limit}`);
  } catch {
    return null;
  }
  let body: { ok?: boolean; turns?: unknown };
  try {
    body = (await res.json()) as { ok?: boolean; turns?: unknown };
  } catch {
    return null;
  }
  if (res.status !== 200 || body.ok !== true || !Array.isArray(body.turns)) return null;
  return body.turns as ChatTurnRecord[];
}
