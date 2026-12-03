import { computed, ref, watch } from "vue";
import { chatAdapter, type ChatContext } from "../api/chat";
import { t } from "../i18n";

export type ChatStatus = "running" | "unread" | "done";

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  text: string;
  created_at: string;
  streaming?: boolean;
  error?: string;
}

export interface ChatSession {
  id: string;
  title: string;
  created_at: string;
  updated_at: string;
  subtask_id?: string | null;
  messages: ChatMessage[];
  /** 还没发过第一条消息（标题还是默认值）；老数据没这个字段，见 isUntitled */
  untitled?: boolean;
}

/** 老版本存进 localStorage 的默认标题，两种语言都要认，否则切过语言的旧会话永远改不了名。 */
const LEGACY_UNTITLED = ["新会话", "New session"]; // i18n-allow 匹配的是历史数据，不是界面文案

function isUntitled(s: ChatSession): boolean {
  return s.untitled === true || LEGACY_UNTITLED.includes(s.title);
}

const STORE_KEY = "iqe.chat.sessions.v1";
const MAX_SESSIONS = 50;

const uid = (n: number) =>
  `${Date.now().toString(36)}${Math.random().toString(36).slice(2, 2 + n)}`;

function load(): ChatSession[] {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (!raw) return [];
    const parsed = JSON.parse(raw) as ChatSession[];
    return Array.isArray(parsed) ? parsed.slice(0, MAX_SESSIONS) : [];
  } catch {
    return [];
  }
}

/* 模块级单例：侧栏会话树与聊天页共享同一份状态。 */
const sessions = ref<ChatSession[]>(load());
const activeId = ref<string | null>(sessions.value[0]?.id ?? null);
const sending = ref(false);

watch(
  sessions,
  (v) => {
    try {
      localStorage.setItem(STORE_KEY, JSON.stringify(v.slice(0, MAX_SESSIONS)));
    } catch {
      /* 隐私模式 / 配额不足：会话只在内存里，不阻塞页面 */
    }
  },
  { deep: true },
);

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

function newSession(subtaskId?: string | null): ChatSession {
  const now = new Date().toISOString();
  const s: ChatSession = {
    id: uid(8),
    title: t("chat.newTitle"),
    untitled: true,
    created_at: now,
    updated_at: now,
    subtask_id: subtaskId ?? null,
    messages: [],
  };
  sessions.value = [s, ...sessions.value].slice(0, MAX_SESSIONS);
  activeId.value = s.id;
  return s;
}

function select(id: string) {
  activeId.value = id;
}

function remove(id: string) {
  sessions.value = sessions.value.filter((s) => s.id !== id);
  if (activeId.value === id) activeId.value = sessions.value[0]?.id ?? null;
}

function ensureSession(): ChatSession {
  return active.value ?? newSession();
}

async function send(input: string, subtaskId?: string | null): Promise<void> {
  const text = input.trim();
  if (!text || sending.value) return;
  const s = ensureSession();
  const now = new Date().toISOString();
  const userMsg: ChatMessage = { id: uid(6), role: "user", text, created_at: now };
  const reply: ChatMessage = {
    id: uid(6),
    role: "assistant",
    text: "",
    created_at: now,
    streaming: true,
  };
  s.messages = [...s.messages, userMsg, reply];
  if (isUntitled(s)) {
    s.title = text.slice(0, 28);
    s.untitled = false;
  }
  s.updated_at = now;
  sending.value = true;

  const ctx: ChatContext = { sessionId: s.id, subtaskId: subtaskId ?? s.subtask_id ?? null };
  try {
    for await (const delta of chatAdapter.send(text, ctx)) {
      if (delta.text) reply.text += delta.text;
      if (delta.error) reply.error = delta.error;
      s.updated_at = new Date().toISOString();
    }
  } catch (e) {
    reply.error = (e as Error).message;
  } finally {
    reply.streaming = false;
    s.updated_at = new Date().toISOString();
    sending.value = false;
  }
}

export function useChat() {
  return {
    sessions,
    sorted,
    active,
    activeId,
    sending,
    statusOf,
    adapter: chatAdapter,
    newSession,
    select,
    remove,
    send,
  };
}
