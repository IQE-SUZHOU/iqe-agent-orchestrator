<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import Icon from "../components/ui/Icon.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import TabsBar from "../components/ui/TabsBar.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import { useChat, type ChatMessage } from "../stores/chat";
import type { ChatTraceStep, ChatUsage } from "../api/chat";
import { fmtTime } from "../utils/format";
import { renderMarkdown } from "../utils/markdown";
import * as runtime from "../stores/runtime";
import { t } from "../i18n";

/** A 型会话页（规范 §4.1 §5.9 §8.1）：首页预留给聊天。
 *  缺省走真后端（httpAdapter，SSE 流式）；`VITE_CHAT_BACKEND=mock` 才是本地演练。
 *  页面挂载时探测 /api/chat/health，未启用就在状态行里说明白并退回本地演练。
 *  布局仍然是单列 + Composer：接入后端不改布局（契约 §7）。 */
const router = useRouter();
const chat = useChat();

// 标签文案存键，切语言时重算
const TABS = computed(() => [
  { key: "chat", label: t("chat.tabChat") },
  { key: "trace", label: t("chat.tabTrace") },
]);
const tab = ref("chat");

const draft = ref("");
const tail = ref<HTMLElement | null>(null);
const area = ref<HTMLTextAreaElement | null>(null);

const messages = computed(() => chat.active.value?.messages ?? []);
/** 渲染结果按正文缓存（切 Tab / 重渲染不必重新解析 Markdown）。
 *  流式中的消息**不缓存**：每来一块正文就是一个新的前缀字符串，缓存它等于把每个
 *  token 的前缀都存一份，正文越长涨得越快。缓存本身也有上限，超了就整块丢掉重来。 */
const renderCache = new Map<string, string>();
const RENDER_CACHE_MAX = 240;
function md(m: ChatMessage): string {
  if (m.streaming) return renderMarkdown(m.text);
  let html = renderCache.get(m.text);
  if (html === undefined) {
    html = renderMarkdown(m.text);
    if (renderCache.size >= RENDER_CACHE_MAX) renderCache.clear();
    renderCache.set(m.text, html);
  }
  return html;
}

/* ---------------- 会话轨迹 Tab（按当前选中会话渲染） ---------------- */

/** 一轮 = 一次提问 + 该轮收到的 trace 帧 + 后端告诉我们的模型与用量。 */
interface TraceRound {
  id: string;
  question: string;
  at: string;
  steps: ChatTraceStep[];
  metaText: string;
  interrupted: boolean;
}

/** usage 帧的字段都是可选的：后端给几个就拼几个，一个都没有就整行不出现。 */
function usageText(u?: ChatUsage): string {
  if (!u) return "";
  const parts: string[] = [];
  if (typeof u.input_tokens === "number") parts.push(t("chat.usageIn", { n: u.input_tokens }));
  if (typeof u.output_tokens === "number") parts.push(t("chat.usageOut", { n: u.output_tokens }));
  if (typeof u.total_tokens === "number") parts.push(t("chat.usageTotal", { n: u.total_tokens }));
  if (typeof u.elapsed_ms === "number") parts.push(t("chat.usageElapsed", { ms: u.elapsed_ms }));
  return parts.join(" · ");
}

const traceRounds = computed<TraceRound[]>(() => {
  const rounds: TraceRound[] = [];
  let question = "";
  for (const m of messages.value) {
    if (m.role === "user") {
      question = m.text;
      continue;
    }
    const meta: string[] = [];
    if (m.model) meta.push(t("chat.modelLine", { model: m.model }));
    const usage = usageText(m.usage);
    if (usage) meta.push(usage);
    rounds.push({
      id: m.id,
      question,
      at: m.created_at,
      steps: m.trace ?? [],
      metaText: meta.join(" · "),
      interrupted: m.interrupted === true,
    });
  }
  return rounds;
});

/* ---------------- 状态行与页头运行态 ---------------- */

/** 助手通道的三种状态必须分开说：还没探测出来 / 已启用（带 model 名）/ 明确未启用。
 *  把「还没探测」写成「已接入」是静默假装成功，写成「未启用」是假报警。 */
const assistantNote = computed(() => {
  const enabled = chat.assistantEnabled.value;
  if (enabled === false) {
    return chat.assistantError.value
      ? t("chat.assistantOffReason", { msg: chat.assistantError.value })
      : t("chat.assistantOff");
  }
  // 构建期就固定成本地演练（VITE_CHAT_BACKEND=mock），与「探测失败退回演练」不是一回事
  if (chat.adapter.value.id === "mock") {
    return t("chat.assistantMockBuild", { label: chat.adapter.value.label });
  }
  if (enabled === null) return t("chat.assistantProbing");
  return t("chat.assistantOn", { model: chat.assistantModel.value ?? t("chat.modelServer") });
});

/** 页头运行态：/readyz 通过只说明「服务就绪」，聊天通道是另一件事。
 *  两者分开表述，避免「后端就绪」与「聊天未接入」同屏矛盾。 */
const runtimeNote = computed(() => {
  if (runtime.ready.value === false) return runtime.healthNote.value ?? t("chat.statusServiceDown");
  if (runtime.ready.value === null) return t("chat.statusReading");
  let channel: string;
  if (chat.assistantEnabled.value === false) {
    channel = t("chat.channelOffline", { label: chat.adapter.value.label });
  } else if (chat.adapter.value.id === "mock") {
    channel = t("chat.statusReadyNoChat");
  } else if (chat.assistantEnabled.value === null) {
    channel = t("chat.assistantProbing");
  } else {
    channel = t("chat.statusChannelLive");
  }
  return `${channel} · plan_mode=${runtime.planMode.value ?? "?"}`;
});

const statusLine = computed(() => {
  const parts = [assistantNote.value, t("chat.enterToSend"), t("chat.shiftEnter")];
  if (chat.aborting.value) parts.push(t("chat.stopping"));
  return parts.join(" · ");
});

/** Composer 里那行「模型：…」：探测到 model 名就报真名，报不到才退回身份描述。 */
const modelNote = computed(() => {
  const known = chat.adapter.value.id === "http" ? chat.assistantModel.value : null;
  const label = known ?? (chat.adapter.value.live ? t("chat.modelServer") : t("chat.modelLocal"));
  return t("chat.modelLine", { model: label });
});

async function submit() {
  const text = draft.value.trim();
  if (!text || chat.sending.value) return;
  draft.value = "";
  await chat.send(text);
  followScroll();
}

function onKeydown(e: KeyboardEvent) {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    void submit();
  }
}

function newChat() {
  chat.newSession();
  draft.value = "";
  area.value?.focus();
}

/** 正文里的内部链接交给 router（避免整页刷新）。 */
function onBodyClick(e: MouseEvent) {
  const a = (e.target as HTMLElement | null)?.closest?.("a");
  if (!a) return;
  const href = a.getAttribute("href");
  if (!href || href.startsWith("#")) return;
  const url = new URL(href, window.location.origin);
  if (url.origin !== window.location.origin) return; // 外链放行
  const base = router.options.history.base.replace(/\/$/, "");
  const inner = base && url.pathname.startsWith(base)
    ? url.pathname.slice(base.length) || "/"
    : url.pathname;
  e.preventDefault();
  void router.push(inner);
}

function followScroll() {
  void nextTick(() => tail.value?.scrollIntoView({ block: "end" }));
}

watch(
  () => [messages.value.length, messages.value[messages.value.length - 1]?.text.length ?? 0],
  followScroll,
);

onMounted(() => {
  void runtime.refreshRuntime();
  // 助手是否启用要问后端才知道：挂载就问，别等用户按下发送才暴露不通。
  // 构建期已经显式选了本地演练（VITE_CHAT_BACKEND=mock）就不必探测——探测结果不该覆盖用户的构建选择。
  if (chat.adapter.value.id === "http") void chat.probeAssistant();
  if (!chat.active.value) chat.newSession();
});

onBeforeUnmount(() => {
  // 落盘是节流的，离开这一页前补最后一笔
  chat.flushChatSessions();
});
</script>

<template>
  <PageLayout type="A" foot>
    <template #head>
      <div class="chat-head">
        <div class="row">
          <h1 class="title">{{ t("nav.chat") }}</h1>
          <p class="runtime tnum">{{ runtimeNote }}</p>
        </div>
        <TabsBar v-model:active="tab" :items="TABS" />
      </div>
    </template>

    <div v-if="tab === 'chat'" class="chat-body" :data-empty="!messages.length">
      <EmptyState v-if="!messages.length" :title="t('chat.emptyTitle')">
        <template #action>
          <button
            type="button"
            class="btn-secondary"
            @click="draft = t('chat.sampleQuestion'); area?.focus()"
          >
            {{ t("chat.tryThis") }}
          </button>
        </template>
      </EmptyState>

      <article v-for="m in messages" :key="m.id" class="msg">
        <p class="msg-who">
          <span>{{ m.role === "user" ? t("chat.you") : t("nav.chat") }}</span>
          <span class="msg-time tnum">{{ fmtTime(m.created_at, "hms") }}</span>
        </p>
        <p v-if="m.contextReset" class="ctx-reset">{{ t("chat.contextReset") }}</p>
        <div v-if="m.text" class="md-body" @click="onBodyClick" v-html="md(m)" />
        <p v-if="m.streaming" class="streaming">{{ t("chat.streaming") }}</p>
        <p v-if="m.error && !m.interrupted" class="err">{{ m.error }}</p>
        <p v-else-if="m.interrupted" class="interrupted">{{ m.error || t("chat.aborted") }}</p>
      </article>

      <div ref="tail" class="tail" aria-hidden="true" />
    </div>

    <div v-else class="chat-body" :data-empty="!traceRounds.length">
      <EmptyState
        v-if="!traceRounds.length"
        :title="t('chat.traceTitle')"
        :hint="t('chat.traceHint')"
      />

      <section v-for="r in traceRounds" :key="r.id" class="trace-round">
        <p class="trace-q">
          <span class="trace-question">{{ r.question }}</span>
          <span class="trace-time tnum">{{ fmtTime(r.at, "hms") }}</span>
        </p>
        <ol v-if="r.steps.length" class="trace-list">
          <li v-for="(s, i) in r.steps" :key="`${r.id}-${i}`">
            <span class="trace-idx tnum">{{ i + 1 }}</span>
            <span class="trace-name mono">{{ s.name || t("chat.traceUnnamed") }}</span>
            <span class="trace-time tnum">{{ fmtTime(s.at, "hms") }}</span>
          </li>
        </ol>
        <p v-else class="trace-none">{{ t("chat.traceNoCalls") }}</p>
        <p v-if="r.interrupted" class="trace-none">{{ t("chat.aborted") }}</p>
        <p v-if="r.metaText" class="trace-meta tnum">{{ r.metaText }}</p>
      </section>
    </div>

    <template #foot>
      <div class="composer">
        <textarea
          ref="area"
          v-model="draft"
          class="area"
          rows="3"
          :placeholder="t('chat.placeholder')"
          :aria-label="t('chat.inputAria')"
          @keydown="onKeydown"
        />
        <div class="tools">
          <button type="button" class="btn-round" :aria-label="t('nav.newSession')" @click="newChat">
            <Icon name="plus" :size="16" />
          </button>
          <span class="tool-text">{{ t("chat.contextLocal") }}</span>
          <span class="tool-text">{{ modelNote }}</span>
          <button
            v-if="chat.sending.value"
            type="button"
            class="btn-send"
            data-stop="true"
            :aria-label="t('chat.stopAria')"
            :disabled="chat.aborting.value"
            @click="chat.stop()"
          >
            <Icon name="stop" :size="16" />
          </button>
          <button
            v-else
            type="button"
            class="btn-send"
            :data-ready="draft.trim().length > 0 && !chat.sending.value"
            :aria-label="t('chat.sendAria')"
            :disabled="!draft.trim() || chat.sending.value"
            @click="submit"
          >
            <Icon name="send" :size="16" />
          </button>
        </div>
      </div>
      <p class="status-line tnum">{{ statusLine }}</p>
    </template>
  </PageLayout>
</template>

<style scoped>
/* 页头 40 + Tab 40（§4.1） */
.chat-head .row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-16);
  height: 40px;
}
.title {
  font-size: var(--fs-row);
  font-weight: 600;
  line-height: 1.4;
  color: var(--text);
}
.runtime {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}

/* 正文 680，区块间距 40 */
.chat-body {
  padding-top: var(--sp-26);
  min-height: 100%;
}
/* 空态：在「页头~输入框」之间垂直居中，而不是贴在内容区顶部（§6.1 empty） */
.chat-body[data-empty="true"] {
  display: flex;
  align-items: center;
  justify-content: center;
  padding-top: 0;
}
.msg + .msg {
  margin-top: var(--sp-40);
}
.msg-who {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-16);
  font-size: var(--fs-aux);
  color: var(--text-muted);
  margin-bottom: var(--sp-14);
}
.msg .md-body :deep(a) {
  color: var(--accent-strong);
}
.streaming {
  font-size: var(--fs-secondary);
  color: var(--text-muted);
  margin-top: var(--sp-8);
}
.err {
  font-size: var(--fs-secondary);
  color: var(--danger);
  margin-top: var(--sp-8);
}
/* 服务端上下文重置：气泡顶部一行灰小字。它不是故障，所以不占用 --danger。 */
.ctx-reset {
  font-size: var(--fs-min);
  color: var(--text-muted);
  margin-bottom: var(--sp-8);
}
/* 被停掉的一轮：正文保留，语义是「不完整」而不是「出错」，同样不用 --danger。 */
.interrupted {
  font-size: var(--fs-secondary);
  color: var(--text-secondary);
  margin-top: var(--sp-8);
}
.tail {
  height: 1px;
}

/* 会话轨迹 Tab：还是同一根 680 单列，只是把每一轮换成一轮标题 + 时间线行（§4.1） */
.trace-round + .trace-round {
  margin-top: var(--sp-26);
}
.trace-q {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-16);
  font-size: var(--fs-row);
  font-weight: 600;
  color: var(--text);
  margin-bottom: var(--sp-14);
}
.trace-question {
  min-width: 0;
  overflow-wrap: anywhere;
}
.trace-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: var(--sp-8);
}
.trace-list li {
  display: flex;
  align-items: baseline;
  gap: var(--sp-14);
  font-size: var(--fs-body);
  color: var(--text);
}
.trace-idx {
  flex: none;
  min-width: 22px;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.trace-name {
  flex: 1 1 auto;
  min-width: 0;
  overflow-wrap: anywhere;
}
.trace-time {
  flex: none;
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.trace-none {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  margin-top: var(--sp-8);
}
.trace-meta {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  margin-top: var(--sp-14);
}

/* Composer（§5.9）：680 宽 × 约 120 高，圆角 --r-field，1px --border-field。
   输入区是复合控件：焦点指示由 .composer:focus-within 的焦点环给出（全站唯一允许的阴影），
   内层 textarea 不叠加第二层 outline —— 焦点仍然可见，不是取消焦点可见性。 */
.composer {
  border: 1px solid var(--border-field);
  border-radius: var(--r-field);
  padding: 16px 16px 12px;
  background: var(--bg);
  transition: border-color var(--t-field), box-shadow var(--t-field);
}
.composer:focus-within {
  border-color: var(--accent);
  box-shadow: var(--focus-ring);
}
.area {
  width: 100%;
  min-height: 62px;
  max-height: 180px;
  border: none;
  background: none;
  resize: none;
  color: var(--text);
  font-size: var(--fs-body);
  line-height: 1.6;
  outline: none;
}
.area::placeholder {
  color: var(--text-muted);
}
.tools {
  display: flex;
  align-items: center;
  gap: var(--sp-16);
  height: 32px;
}
.tool-text {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.tools .btn-send {
  margin-left: auto;
}
/* 停止钮复用发送钮的尺寸与位置（工具区不因为接入后端而变样），
   但底色换成中性灰：它是「取消这一轮」，不是第二个主操作。 */
.tools .btn-send[data-stop="true"] {
  background: var(--surface-selected);
  color: var(--text);
}

/* 状态行：24 高，12 灰，`·` 分隔，居中 */
.status-line {
  height: 24px;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: var(--fs-min);
  color: var(--text-muted);
}
</style>
