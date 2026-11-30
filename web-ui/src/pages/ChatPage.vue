<script setup lang="ts">
import { computed, nextTick, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import Icon from "../components/ui/Icon.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import TabsBar from "../components/ui/TabsBar.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import { useChat } from "../stores/chat";
import { fmtTime } from "../utils/format";
import { renderMarkdown } from "../utils/markdown";
import * as runtime from "../stores/runtime";

/** A 型会话页（规范 §4.1 §5.9 §8.1）：首页预留给聊天。
 *  后端未接入时走 mock 适配器（本地演练），状态行明确标注。 */
const router = useRouter();
const chat = useChat();

const TABS = [
  { key: "chat", label: "对话" },
  { key: "trace", label: "会话轨迹" },
];
const tab = ref("chat");

const draft = ref("");
const tail = ref<HTMLElement | null>(null);
const area = ref<HTMLTextAreaElement | null>(null);

const messages = computed(() => chat.active.value?.messages ?? []);
const renderCache = new Map<string, string>();
function md(text: string): string {
  let html = renderCache.get(text);
  if (html === undefined) {
    html = renderMarkdown(text);
    renderCache.set(text, html);
  }
  return html;
}

/** 页头运行态：/readyz 通过只说明「服务就绪」，聊天通道是另一件事。
 *  两者分开表述，避免「后端就绪」与「后端未接入」同屏矛盾。 */
const runtimeNote = computed(() => {
  if (runtime.ready.value === false) return runtime.healthNote.value ?? "服务未连接";
  if (runtime.ready.value === null) return "运行态读取中";
  const channel = chat.adapter.live ? "聊天通道已接入" : "服务就绪 · 聊天未接入";
  return `${channel} · plan_mode=${runtime.planMode.value ?? "?"}`;
});

const statusLine = computed(() =>
  [
    chat.adapter.live ? "聊天通道：/api/chat" : `聊天通道：${chat.adapter.label}（未接入后端）`,
    "Enter 发送",
    "Shift+Enter 换行",
  ].join(" · "),
);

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
  if (!chat.active.value) chat.newSession();
});
</script>

<template>
  <PageLayout type="A" foot>
    <template #head>
      <div class="chat-head">
        <div class="row">
          <h1 class="title">助手</h1>
          <p class="runtime tnum">{{ runtimeNote }}</p>
        </div>
        <TabsBar v-model:active="tab" :items="TABS" />
      </div>
    </template>

    <div v-if="tab === 'chat'" class="chat-body" :data-empty="!messages.length">
      <EmptyState v-if="!messages.length" title="问我关于 Case、编排计划或异常线索的事">
        <template #action>
          <button
            type="button"
            class="btn-secondary"
            @click="draft = '最近哪些 Case 被 blocked？'; area?.focus()"
          >
            试试这个提问
          </button>
        </template>
      </EmptyState>

      <article v-for="m in messages" :key="m.id" class="msg">
        <p class="msg-who">
          <span>{{ m.role === "user" ? "你" : "助手" }}</span>
          <span class="msg-time tnum">{{ fmtTime(m.created_at, "hms") }}</span>
        </p>
        <div v-if="m.text" class="md-body" @click="onBodyClick" v-html="md(m.text)" />
        <p v-if="m.streaming" class="streaming">正在生成…</p>
        <p v-if="m.error" class="err">{{ m.error }}</p>
      </article>

      <div ref="tail" class="tail" aria-hidden="true" />
    </div>

    <div v-else class="chat-body">
      <EmptyState
        title="会话轨迹需要后端 /api/chat"
        hint="预留契约已定义（web-ui/docs/chat-contract.md）：每条命令、每次重放都会在这里按时间线还原。"
      />
    </div>

    <template #foot>
      <div class="composer">
        <textarea
          ref="area"
          v-model="draft"
          class="area"
          rows="3"
          placeholder="描述要排查的问题，或粘贴异常线索…"
          aria-label="输入消息"
          @keydown="onKeydown"
        />
        <div class="tools">
          <button type="button" class="btn-round" aria-label="新建会话" @click="newChat">
            <Icon name="plus" :size="16" />
          </button>
          <span class="tool-text">上下文：本地会话</span>
          <span class="tool-text">模型：{{ chat.adapter.live ? "服务端配置" : "本地模拟" }}</span>
          <button
            type="button"
            class="btn-send"
            :data-ready="draft.trim().length > 0 && !chat.sending.value"
            aria-label="发送"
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
.tail {
  height: 1px;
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
