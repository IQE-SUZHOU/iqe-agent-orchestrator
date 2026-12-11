import { computed, ref, watch } from "vue";
import {
  activeAdapter,
  assistantEnabled,
  assistantError,
  assistantModel,
  fetchTurns,
  probeAssistant,
  type ChatContext,
  type ChatProgress,
  type ChatTraceStep,
  type ChatUsage,
} from "../api/chat";
import { t } from "../i18n";

export type ChatStatus = "running" | "unread" | "done";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  created_at: string;
  streaming?: boolean;
  error?: string;
  /** 这一轮的思考链（reasoning 帧）：只进「思考」折叠块，**不进正文**——
   *  推理不是结论，混进正文会让用户把猜测当成事实。 */
  reasoning?: string;
  /** 这一轮的外部调用轨迹：trace 帧按到达顺序存，「会话轨迹」Tab 按它渲染 */
  trace?: ChatTraceStep[];
  /** 这一轮实际用的模型（meta 帧）；空 = 后端没告诉过我们 */
  model?: string;
  /** 这一轮被用户停掉了：正文保留，但必须标明不完整（不是红字故障） */
  interrupted?: boolean;
  /** 安静期的进度（正在跑第几个工具、已等多久）。只在流式期间有意义。 */
  progress?: ChatProgress;
  /** 跟在 error 后面的一句「接下来该怎么办」 */
  hint?: string;
  /** 这一轮的结果可以从服务端台账取回 */
  recoverable?: boolean;
  /** 已经取回过：界面上不再给「取回」按钮 */
  recovered?: boolean;
  /** 浏览器/传输层的原话（Firefox 的 "Error in input stream" 这类）。只给排障看，不当结论。 */
  browserDetail?: string;
  /** 服务端把上下文重开了：此前的结论只存在于本地这份会话历史里 */
  contextReset?: boolean;
  /** 这一轮的 token 用量与耗时（usage 帧） */
  usage?: ChatUsage;
  /** 助手槽满时这一轮排过队：等了多久（毫秒）。界面据此说「排了 14 秒才开口」，
   *  而不是让用户对着一段安静期猜是不是卡死了。 */
  queuedMs?: number;
  /** 排到它之前已有多少轮在跑或先排队 */
  aheadTurns?: number;
}

export interface ChatSession {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  task_id?: string | null;
  /** 本会话选的那一份模型（模型池里的名字）；空 = 跟随服务端默认（`iqe-active`） */
  model?: string | null;
  messages: ChatMessage[];
  /** 还没发过第一条消息（标题还是默认值）；老数据没这个字段，见 isUntitled */
  untitled?: boolean;
}

/** 老版本存进 localStorage 的默认标题，两种语言都要认，否则切过语言的旧会话永远改不了名。 */
const LEGACY_UNTITLED = ["新会话", "New session"]; // i18n-allow 匹配的是历史数据，不是界面文案

export function isUntitled(s: ChatSession): boolean {
  return s.untitled === true || LEGACY_UNTITLED.includes(s.title);
}

const STORE_KEY = "iqe.chat.sessions.v1";
/** 上一次选过的模型：新会话沿用同一个选择，别让用户每开一个会话重挑一次。 */
export const MODEL_KEY = "iqe.chat.model.v1";
const MAX_SESSIONS = 50;

function loadDefaultModel(): string | null {
  try {
    const raw = localStorage.getItem(MODEL_KEY);
    return raw && raw.trim() !== "" ? raw : null;
  } catch {
    return null;
  }
}

function saveDefaultModel(model: string | null): void {
  try {
    if (model && model.trim() !== "") localStorage.setItem(MODEL_KEY, model);
    else localStorage.removeItem(MODEL_KEY);
  } catch {
    /* 隐私模式 / 配额不足：只在内存里生效 */
  }
}

const uid = (n: number) =>
  `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 2 + n)}`;

function load(): ChatSession[] {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as ChatSession[];
    return Array.isArray(parsed) ? markOrphanTurns(parsed.slice(0, MAX_SESSIONS)) : [];
  } catch {
    return [];
  }
}

/**
 * 落盘时正在流的那一条会被原样存成 `streaming: true`，但内存里那条流跟着页面一起没了。
 * 原样读回来，界面上就永远挂着一个「正在跑」的圆点和一条没人听的流：既不能停，也不能重发。
 * 读回来时落成「这一页刷新时断了」——正文还在，并给出「取回这一轮结果」这条路
 * （服务端往往已经跑完，重发一遍才是真危险的动作）。
 */
function markOrphanTurns(list: ChatSession[]): ChatSession[] {
  for (const s of list) {
    for (const m of s.messages) {
      if (!m.streaming) continue;
      m.streaming = false;
      m.progress = undefined;
      m.interrupted = true;
      m.recoverable = true;
      m.hint = t("chat.reloadBroken");
    }
  }
  return list;
}

/* 模块级单例：侧栏会话树与聊天页共享同一份状态。 */
const sessions = ref<ChatSession[]>(load());
const activeId = ref<string | null>(sessions.value[0]?.id ?? null);
/**
 * 每个会话一条槽。
 *
 * 为什么不能是一个全局 `sending` 布尔：会话在服务端本来就是各自一个 session（各自的上下文），
 * 界面上却只有一个「正在发送」——B 会话在跑会把 A 会话的输入框也锁掉，A 的「停止」按钮还会
 * 去断 B 的请求。切换会话本该互不影响，第一个被打断的就是这里。
 * 现在按会话记账：谁能发、谁在跑、谁能停，都看这一条。
 */
const busy = ref<Record<string, { aborting: boolean }>>({});
/** 任何一个会话在跑（状态行、侧栏汇总用）。 */
const sending = computed(() => Object.keys(busy.value).length > 0);
/** **当前在看**的这个会话在跑（输入框与「停止」按钮的门）。 */
const busyNow = computed(() => activeId.value !== null && busy.value[activeId.value] !== undefined);
/** 当前会话的「停止」已按下、这一轮还没收摊：按钮 disable，防连点。 */
const aborting = computed(() => busy.value[activeId.value ?? ""]?.aborting === true);

function isBusy(sessionId: string): boolean {
  return busy.value[sessionId] !== undefined;
}

function markRunning(sessionId: string): void {
  busy.value[sessionId] = { aborting: false };
}

function markStopped(sessionId: string): void {
  delete busy.value[sessionId];
}

/* ── 落盘节流 ─────────────────────────────────────────────────────────────
 * 流式期间每个 token 都会写一次 sessions（正文追加），deep watch 每次都触发一遍
 * `JSON.stringify(最多 50 个会话)`：那是同步的整棵树序列化，主线程被它抢走，
 * 流式正文就会一顿一顿地出现（掉帧）。这里把「每次变化」合并成「最多每 300ms 一次」，
 * 一轮结束、以及聊天页卸载前各补写一次，所以最多丢 300ms 的增量，不会丢结构变化。 */
const FLUSH_MS = 300;
let flushTimer: ReturnType<typeof setTimeout> | null = null;

function flushNow(): void {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(sessions.value.slice(0, MAX_SESSIONS)));
  } catch {
    /* 隐私模式 / 配额不足：会话只在内存里，不阻塞页面 */
  }
}

function scheduleFlush(): void {
  if (flushTimer !== null) return;
  flushTimer = setTimeout(() => {
    flushTimer = null;
    flushNow();
  }, FLUSH_MS);
}

/** 立刻落盘（取消还没到的那一班节流）。 */
export function flushChatSessions(): void {
  if (flushTimer !== null) {
    clearTimeout(flushTimer);
    flushTimer = null;
  }
  flushNow();
}

watch(sessions, scheduleFlush, { deep: true });

function statusOf(s: ChatSession): ChatStatus {
  if (s.messages.some((m) => m.streaming)) return "running";
  const last = s.messages[s.messages.length - 1];
  if (!last) return "unread";
  return last.role === "user" ? "unread" : "done";
}

const sorted = computed(() =>
  [...sessions.value].sort((a, b) => b.updated_at.localeCompare(a.updated_at)),
);

const active = computed(
  () => sessions.value.find((s) => s.id === activeId.value) ?? sessions.value[0] ?? null,
);

/** 当前该用哪个适配器：构建期选的那个，或探测明确失败后退回的本地演练。
 *  computed 而不是常量：探测结果回来时状态行与发送路径要一起换。 */
const adapter = computed(() => activeAdapter());

function newSession(taskId?: string | null): ChatSession {
  const now = new Date().toISOString();
  const s: ChatSession = {
    id: uid(8),
    title: t("chat.newTitle"),
    untitled: true,
    created_at: now,
    updated_at: now,
    task_id: taskId ?? null,
    model: loadDefaultModel(),
    messages: [],
  };
  sessions.value = [s, ...sessions.value].slice(0, MAX_SESSIONS);
  activeId.value = s.id;
  return s;
}

function select(id: string) {
  activeId.value = id;
}

/** 选本会话要用的模型（模型池里的名字；`null` = 跟随服务端默认那一份）。
 *  换模型会让服务端重开上下文（助手那边按模型建 agent），这里的既有一轮不受影响。 */
function setModel(model: string | null) {
  const s = ensureSession();
  // 正在跑的时候不换：换模型在助手那边等于重开这个会话（旧 agent 被 dispose），
  // 流到一半换等于把这一轮的上下文抽掉。要换就等这一轮结束。
  if (isBusy(s.id)) return;
  s.model = model && model.trim() !== "" ? model : null;
  s.updated_at = new Date().toISOString();
  saveDefaultModel(s.model ?? null);
  flushChatSessions();
}

function remove(id: string) {
  // 删一个正在跑的会话：先把它那一轮断掉。否则请求还在跑，正文往一个已经不在列表里的
  // 对象上追加，界面上什么都看不见，槽也白占着。
  aborts.get(id)?.abort();
  aborts.delete(id);
  markStopped(id);
  sessions.value = sessions.value.filter((s) => s.id !== id);
  if (activeId.value === id) activeId.value = sessions.value[0]?.id ?? null;
  // 删除立刻落盘：节流的下一班可能等不到用户刷新页面
  flushChatSessions();
}

function ensureSession(): ChatSession {
  const current = active.value ?? newSession();
  // `newSession()` 给的是 raw 对象（刚塞进数组，还没经过 reactive 包装）。
  // 这里统一改从 reactive 数组里取回来：后面所有写入都要经过代理，否则渲染不会更新。
  return sessions.value.find((x) => x.id === current.id) ?? current;
}

/** 每个会话自己的中止句柄（模块级：`stop()` 与 `send()` 不在同一个调用栈里）。
 *  一个会话一个把手，「停止」才可能只停它自己。 */
const aborts = new Map<string, AbortController>();

async function send(input: string, taskId?: string | null): Promise<void> {
  const text = input.trim();
  const s = ensureSession();
  // 只挡这个会话自己：同一会话串行走（不然服务端会把两条提问合并进同一段对话，答案会错配），
  // 别的会话在跑不该挡这里——它们各自一个 session，各自一条流。
  if (!text || isBusy(s.id)) return;
  const now = new Date().toISOString();
  // 先记下「此前有没有历史」：meta.new_session 只有在这个前提下才需要提示用户
  const hadHistory = s.messages.length > 0;
  const userMsg: ChatMessage = { id: uid(6), role: "user", text, created_at: now };
  const reply: ChatMessage = {
    id: uid(6),
    role: "assistant",
    text: "",
    created_at: now,
    streaming: true,
  };
  s.messages = [...s.messages, userMsg, reply];
  // 通过 reactive 句柄取回这条消息再写它：直接改上面那个 raw 对象不会触发渲染，
  // 流式正文就会攒到最后一次出现（看起来「不是流式」）。
  const live = s.messages[s.messages.length - 1];
  if (isUntitled(s)) {
    s.title = text.slice(0, 28);
    s.untitled = false;
  }
  s.updated_at = now;
  markRunning(s.id);

  const ac = new AbortController();
  aborts.set(s.id, ac);

  const ctx: ChatContext = {
    sessionId: s.id,
    taskId: taskId ?? s.task_id ?? null,
    model: s.model ?? null,
  };
  try {
    for await (const delta of adapter.value.send(text, ctx, ac.signal)) {
      if (delta.text) live.text += delta.text;
      if (delta.reasoning) live.reasoning = (live.reasoning ?? "") + delta.reasoning;
      if (delta.trace) {
        const steps = Array.isArray(delta.trace) ? delta.trace : [delta.trace];
        live.trace = [...(live.trace ?? []), ...steps];
      }
      if (delta.usage) live.usage = delta.usage;
      if (delta.progress) live.progress = delta.progress;
      if (delta.hint) live.hint = delta.hint;
      if (delta.recoverable) live.recoverable = true;
      if (delta.detail) live.browserDetail = delta.detail;
      if (delta.meta) {
        if (typeof delta.meta.model === "string") live.model = delta.meta.model;
        if (delta.meta.new_session === true && hadHistory) live.contextReset = true;
        if (typeof delta.meta.queued_ms === "number") live.queuedMs = delta.meta.queued_ms;
        if (typeof delta.meta.ahead_turns === "number") live.aheadTurns = delta.meta.ahead_turns;
      }
      if (delta.stopped) live.interrupted = true;
      if (delta.error) live.error = delta.error;
      s.updated_at = new Date().toISOString();
      if (ac.signal.aborted) break;
    }
  } catch (e) {
    // 自己 abort 的不算故障：正文保留、标「已中断」
    live.error = ac.signal.aborted ? t("chat.aborted") : (e as Error).message;
  } finally {
    live.streaming = false;
    // 进度只在这一轮流着的时候有意义：留下来就是一条过期的「正在跑」
    live.progress = undefined;
    if (ac.signal.aborted) live.interrupted = true;
    aborts.delete(s.id);
    markStopped(s.id);
    s.updated_at = new Date().toISOString();
    flushChatSessions(); // 一轮结束：立刻落一次盘，不等节流的下一班
  }
}

/** 停止生成：只断**这一个会话**那一轮。已收到的正文与 trace 留在消息里，标 interrupted。
 *  不传 sessionId 就是「停当前正在看的这一轮」。别的会话照跑，不受影响。 */
function stop(sessionId?: string): void {
  const id = sessionId ?? activeId.value;
  if (!id) return;
  const slot = busy.value[id];
  const ac = aborts.get(id);
  if (!ac || !slot || slot.aborting) return;
  slot.aborting = true;
  ac.abort();
}

/** 把断流那一轮在服务端跑出来的结果取回页面。
 *
 * 为什么值得专门做这一件事：浏览器掐流时那一轮往往照样跑完（写也落了），页面上却只剩
 * 一条看着像失败的「流中断」。这时用户最自然的动作是重发一遍「确认」——在带写操作的
 * 轮次里那就是再触发一次。取回是那条路的替代。
 * 只补不覆盖：已经流到的正文不动，缺的补上；取回成功就把红字换成一句「已取回」。
 * 服务端明确取不到时不装作「没有结果」，说的是「取不回」。
 */
async function recoverTurn(sessionId: string, messageId: string): Promise<boolean> {
  const s = sessions.value.find((x) => x.id === sessionId);
  if (!s) return false;
  const msg = s.messages.find((m) => m.id === messageId);
  if (!msg) return false;

  const turns = await fetchTurns(sessionId, 10);
  if (turns === null) {
    msg.hint = t("chat.recoverUnavailable");
    msg.recoverable = false;
    return false;
  }
  // 认「问的是同一句话」的那一条，而不是「最近的一条」：断流以后用户可能又问了一轮，
  // 拿最近那条盖到这一条气泡上，就是把别人的答案塞进这里。
  // 服务端存档的问题可能带任务后缀（绑定子任务时中继会追加一句），所以用前缀判。
  const asked = s.messages.slice(0, s.messages.indexOf(msg)).reverse().find((m) => m.role === "user")?.text ?? "";
  const turn = turns.find((x) => asked !== "" && x.question.startsWith(asked)) ?? (asked === "" ? turns[0] : undefined);
  if (!turn) {
    msg.hint = t("chat.recoverEmpty");
    msg.recoverable = false;
    return false;
  }
  if (!msg.text && turn.answer) msg.text = turn.answer;
  if (!msg.reasoning && turn.reasoning) msg.reasoning = turn.reasoning;
  if (!msg.model && turn.model) msg.model = turn.model;
  if (turn.usage && Object.keys(turn.usage).length > 0) msg.usage = turn.usage as ChatUsage;
  // 服务端把这一轮说完了：那条「流中断」就不该继续挂着当失败
  msg.error = turn.partial || !turn.answer ? turn.error ?? undefined : undefined;
  msg.recovered = true;
  msg.recoverable = false;
  msg.progress = undefined;
  msg.hint = turn.partial ? t("chat.recoveredPartial") : t("chat.recovered");
  s.updated_at = new Date().toISOString();
  flushChatSessions();
  return true;
}

export function useChat() {
  return {
    sessions,
    sorted,
    active,
    activeId,
    busy,
    busyNow,
    isBusy,
    sending,
    aborting,
    statusOf,
    adapter,
    assistantEnabled,
    assistantModel,
    assistantError,
    probeAssistant,
    newSession,
    select,
    setModel,
    remove,
    send,
    stop,
    recoverTurn,
    flushChatSessions,
  };
}
