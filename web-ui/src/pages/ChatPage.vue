<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { useRouter } from "vue-router";
import Icon from "../components/ui/Icon.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import TabsBar from "../components/ui/TabsBar.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import { useChat, type ChatMessage } from "../stores/chat";
import { useChatModels, DEFAULT_MODEL_ALIAS, type ChatModelOption } from "../stores/chatModels";
import type { ChatTraceStep, ChatUsage } from "../api/chat";
import { fmtTime } from "../utils/format";
import { renderMarkdown } from "../utils/markdown";
import * as runtime from "../stores/runtime";
import { t } from "../i18n";

/** A 型会话页（规范 §4.1 §5.9 §8.1）：首页预留给聊天。
 *  缺省走真后端（httpAdapter，SSE 流式）；`VITE_CHAT_BACKEND=mock` 才是本地演练。
 *  页面挂载时探测 /api/chat/health，未启用就在状态行里说明白并退回本地演练。
 *  布局仍然是单列 + Composer：接入后端不改布局（契约 §7）。
 *
 *  只有两处参照 DeepSeek Harness 的对话页：
 *  1. 用户说的话右对齐（浅强调底气泡），助手回答保持左侧开放排版；
 *  2. Composer 右侧的模型选择器 —— 选哪一份由「设置 → 模型」已发布的模型池决定。 */
const router = useRouter();
const chat = useChat();
const {
  options: modelOptions,
  activeModelName,
  loaded: modelsLoaded,
  error: modelsError,
  loadChatModels,
} = useChatModels();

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

/* ---------------- 模型选择（数据来自已发布的模型池） ---------------- */

const modelMenu = ref(false);
const modelWrap = ref<HTMLElement | null>(null);

/** 本会话点名的那一份；空 = 跟随默认那一份（网关别名 iqe-active）。 */
const sessionModel = computed(() => chat.active.value?.model ?? null);
/** 菜单里打勾的那一项：没点名就是别名项。 */
const currentModel = computed(() => sessionModel.value ?? DEFAULT_MODEL_ALIAS);
/** 触发器上显示的名字：点名了就显示点名的那份，否则显示当前默认那份的真名。 */
const modelLabel = computed(
  () => sessionModel.value ?? activeModelName.value ?? t("chat.modelDefault"),
);

/** 会话点名的那一份还在不在池里：设置页换一代配置、把那份停用、或把它删掉，都会让它掉出去。
 *  掉出去之后每一轮都会失败（助手回「助手没有声明模型「X」」），所以要在门口就说得清，
 *  而不是让用户对着一条看不懂的红色错误猜是不是模型的问题。
 *  这里**不自动换一份**：契约的口径是"不静默换"——静默回退会让用户以为还在用自己选的那份。
 *  模型池没读到时不算失效（读不到 ≠ 池里没有），那种情况由菜单里的读取失败说明。 */
const modelStale = computed(
  () =>
    modelsLoaded.value &&
    !!sessionModel.value &&
    !modelOptions.value.some((o) => o.name === sessionModel.value && o.enabled),
);

function toggleModelMenu() {
  // 门按「正在看的那个会话」算：别的会话在跑不该锁这里的模型选择
  if (chat.busyNow.value) return;
  modelMenu.value = !modelMenu.value;
  // 每次打开都顺手刷新：设置页刚发布完，这里立刻能看到新池子
  if (modelMenu.value) void loadChatModels();
}

/** 菜单每条的第二行：「跟随默认」那条写它会落到哪一份，池内那条写上游模型串。
 *  两条副标题必须能区分——都写成同一个模型串的话，这一行等于没有信息。 */
function subOf(opt: ChatModelOption): string {
  if (opt.fallback) {
    return opt.defaultName
      ? t("chat.modelFollowSub", { name: opt.defaultName })
      : t("chat.modelMenuTitle");
  }
  return opt.upstream || "—";
}

function pickModel(opt: ChatModelOption) {
  if (!opt.enabled || chat.busyNow.value) return;
  // 别名项存成 null：以后设置页换默认，这个会话跟着换
  chat.setModel(opt.fallback ? null : opt.name);
  modelMenu.value = false;
}

function onDocPointerDown(e: MouseEvent) {
  if (!modelMenu.value) return;
  if (modelWrap.value?.contains(e.target as Node)) return;
  modelMenu.value = false;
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

/* ---------------- 思考块、安静期进度、断流取回 ---------------- */

const recoveringId = ref<string | null>(null);

/** 折叠块的标题：把「这一轮动过几次手」直接写在上面，用户不必点开就知道深浅。 */
function thinkTitle(m: ChatMessage): string {
  const steps = m.trace?.length ?? 0;
  return steps > 0 ? t("chat.thinkTitle", { steps }) : t("chat.thinkTitleNoTools");
}

/** 安静期那句话。数据来自中继的状态帧：没有状态帧就退回原来的「正在思考…」，不编进度。
 *  只有 `: ping` 的安静期在界面上和断流长得一模一样——这一句就是来补这个区别的。 */
/** 排队时长换算成秒给界面看：毫秒数在状态帧里是事实，在界面上要说成人话。 */
function queuedSeconds(m: ChatMessage): number {
  return Math.round((m.queuedMs ?? 0) / 1000);
}

function progressLine(m: ChatMessage): string {
  const p = m.progress;
  if (!p) return "";
  const elapsed = Math.round(p.elapsed_s ?? p.quiet_s ?? 0);
  if (p.last_tool) return t("chat.progressRunning", { tool: p.last_tool, elapsed });
  const thoughts = p.reasoning_chars ?? 0;
  if (thoughts > 0) return t("chat.progressThinking", { elapsed, thoughts });
  return t("chat.progressWaiting", { elapsed });
}

/** 取回断流那一轮在服务端跑出来的结果：比「重发一遍确认」安全，也顺手把看着像失败的
 *  那条红字换回事实。成功与否都由 store 写进 hint，界面上看得见到底取没取到。 */
async function recover(m: ChatMessage): Promise<void> {
  const session = chat.active.value;
  if (!session || recoveringId.value) return;
  recoveringId.value = m.id;
  try {
    await chat.recoverTurn(session.id, m.id);
  } finally {
    recoveringId.value = null;
  }
}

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
  // 探不到具体模型名时不编一个名字出来：说清它跟着「设置 → 模型」的已发布默认走
  return t("chat.assistantOn", { model: chat.assistantModel.value ?? t("chat.modelDefault") });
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
  // 别的会话在跑要说出来：这一页的输入框没被锁、能发能停，是因为槽按会话算。
  // 不说，用户只能自己猜「那个会话为什么还在转」。
  const others = Object.keys(chat.busy.value).length - (chat.busyNow.value ? 1 : 0);
  if (others > 0) parts.push(t("chat.otherRunning", { n: others }));
  return parts.join(" · ");
});

async function submit() {
  const text = draft.value.trim();
  // 只挡这个会话自己那一轮：同一个会话串行走，别的会话照发
  if (!text || chat.busyNow.value) return;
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
  // 模型清单同样挂载就取：触发器上要显示「现在用的是哪一份」，不能等用户点开菜单才填
  void loadChatModels();
  if (!chat.active.value) chat.newSession();
  document.addEventListener("pointerdown", onDocPointerDown);
});

onBeforeUnmount(() => {
  document.removeEventListener("pointerdown", onDocPointerDown);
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

      <article v-for="m in messages" :key="m.id" class="msg" :data-role="m.role">
        <p class="msg-who">
          <span>{{ m.role === "user" ? t("chat.you") : t("nav.chat") }}</span>
          <span class="msg-time tnum">{{ fmtTime(m.created_at, "hms") }}</span>
        </p>
        <p v-if="m.contextReset" class="ctx-reset">{{ t("chat.contextReset") }}</p>
        <!-- 思考块：reasoning 帧与这一轮的外部调用折叠在这里，**不进正文**——
             推理不是结论，混进正文会让用户把猜测当事实。 -->
        <details v-if="m.reasoning || (m.trace && m.trace.length)" class="think">
          <summary>{{ thinkTitle(m) }}</summary>
          <ul v-if="m.trace && m.trace.length" class="think-tools">
            <li v-for="(s, i) in m.trace" :key="`${m.id}-think-${i}`" class="mono">
              {{ s.name || t("chat.traceUnnamed") }}
            </li>
          </ul>
          <pre v-if="m.reasoning" class="think-text">{{ m.reasoning }}</pre>
        </details>
        <div v-if="m.text" class="md-body" @click="onBodyClick" v-html="md(m)" />
        <!-- 排过队要在界面上说出来：「等了 14 秒才开口、前面有 2 轮」是一次正常排队，
             不是卡死；不说的话用户只能对着安静期猜。 -->
        <p v-if="m.queuedMs" class="queued-note">
          {{ t("chat.queuedNote", { s: queuedSeconds(m), n: m.aheadTurns ?? 0 }) }}
        </p>
        <!-- 安静期不许看起来像卡死：状态帧到了就说清「在等什么、等了多久」 -->
        <p v-if="m.streaming" class="streaming">{{ progressLine(m) || t("chat.streaming") }}</p>
        <p v-if="m.error && !m.interrupted" class="err">{{ m.error }}</p>
        <p v-else-if="m.interrupted" class="interrupted">{{ m.error || t("chat.aborted") }}</p>
        <p v-if="m.hint" class="hint">{{ m.hint }}</p>
        <!-- 浏览器原话只给排障看：那是「连接断了」这一类，不是「助手算错了」 -->
        <p v-if="m.browserDetail" class="browser-detail mono">
          {{ t("chat.browserSaid", { msg: m.browserDetail }) }}
        </p>
        <p v-if="m.recoverable" class="msg-actions">
          <button type="button" class="btn-secondary" :disabled="recoveringId === m.id" @click="recover(m)">
            {{ recoveringId === m.id ? t("chat.recovering") : t("chat.recover") }}
          </button>
        </p>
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

          <div ref="modelWrap" class="model-pick">
            <button
              type="button"
              class="model-btn"
              :disabled="chat.busyNow.value"
              :aria-expanded="modelMenu"
              :aria-label="t('chat.modelPickerAria')"
              :data-stale="modelStale"
              @click="toggleModelMenu"
            >
              <Icon name="layers" :size="14" />
              <span class="model-name">{{ modelLabel }}</span>
              <span v-if="modelStale" class="model-stale">{{ t("chat.modelStaleTag") }}</span>
              <Icon name="chevronDown" :size="14" />
            </button>

            <div v-if="modelMenu" class="model-menu" role="listbox">
              <p class="menu-head">{{ t("chat.modelMenuTitle") }}</p>
              <button
                v-for="opt in modelOptions"
                :key="opt.name"
                type="button"
                class="menu-item"
                role="option"
                :aria-selected="currentModel === opt.name"
                :data-current="currentModel === opt.name"
                :disabled="!opt.enabled || chat.busyNow.value"
                @click="pickModel(opt)"
              >
                <span class="menu-label">
                  <span class="menu-name">{{ opt.fallback ? t("chat.modelDefault") : opt.name }}</span>
                  <span class="menu-sub mono">{{ subOf(opt) }}</span>
                </span>
                <span class="menu-tags">
                  <span v-if="opt.active" class="tag">{{ t("chat.modelActive") }}</span>
                  <span v-if="!opt.enabled" class="tag" data-off="true">
                    {{ t("chat.modelDisabled") }}
                  </span>
                  <Icon v-if="currentModel === opt.name" name="check" :size="14" />
                </span>
              </button>
              <p v-if="modelsError" class="menu-foot err-text">{{ modelsError }}</p>
              <p v-else-if="modelStale" class="menu-foot err-text">
                {{ t("chat.modelStaleHint", { name: sessionModel ?? "" }) }}
              </p>
              <p v-else-if="!modelsLoaded" class="menu-foot">{{ t("chat.modelsLoading") }}</p>
              <p v-else class="menu-foot">{{ t("chat.modelSwitchHint") }}</p>
            </div>
          </div>

          <!-- 停止只作用**当前这个会话**那一轮：后台还在跑的会话要切回去才停得掉 -->
          <button
            v-if="chat.busyNow.value"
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
            :data-ready="draft.trim().length > 0 && !chat.busyNow.value"
            :aria-label="t('chat.sendAria')"
            :disabled="!draft.trim() || chat.busyNow.value"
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
.msg {
  display: flex;
  flex-direction: column;
  min-width: 0;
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
/* 用户说的话靠右，用浅强调底气泡包起来（参照 DeepSeek Harness 的对话页）：
   只有这一侧有气泡，助手回答仍是左侧开放排版——两边形状不同，
   一眼就能分出「我说的」和「它答的」，比给两边都加气泡更省视觉噪音。 */
.msg[data-role="user"] {
  align-items: flex-end;
}
.msg[data-role="user"] .msg-who {
  justify-content: flex-end;
  gap: var(--sp-8);
}
.msg[data-role="user"] .md-body {
  max-width: 82%;
  padding: 10px 14px;
  border-radius: 18px;
  background: var(--accent-bg);
  line-height: 1.65;
  overflow-wrap: anywhere;
}
/* 气泡里的段间距按气泡收紧：正文那套 24px 是给整页阅读的 */
.msg[data-role="user"] .md-body :deep(> * + *) {
  margin-top: var(--sp-8);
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
/* 思考块：折叠在正文上方，默认收起。思考链不是结论，不该抢正文的位置。 */
.think {
  margin-bottom: var(--sp-8);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-field);
  padding: var(--sp-8) var(--sp-14);
  background: var(--surface-subtle);
}
.think summary {
  font-size: var(--fs-aux);
  color: var(--text-muted);
  cursor: pointer;
}
.think-tools {
  list-style: none;
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-8);
  margin: var(--sp-8) 0 0;
  padding: 0;
  font-size: var(--fs-min);
  color: var(--text-secondary);
}
/* 思考原文用 pre + 等宽：模型写的换行与列表就是它的意思，不该被当正文二次加工 */
.think-text {
  margin: var(--sp-8) 0 0;
  padding: 0;
  font-family: var(--font-mono);
  font-size: var(--fs-min);
  line-height: 1.6;
  color: var(--text-secondary);
  white-space: pre-wrap;
  word-break: break-word;
}
/* 「接下来该怎么办」：跟在错误后面的是行动指引，不是第二句错误，所以不用 --danger */
.hint {
  font-size: var(--fs-secondary);
  color: var(--text-secondary);
  margin-top: var(--sp-8);
}
/* 排队那一行：事实小字，不是状态结论。安静期与「排了 14 秒才开口」是两件事，各说各的。 */
.queued-note {
  font-size: var(--fs-secondary);
  color: var(--text-muted);
  margin-top: var(--sp-8);
}
/* 浏览器/传输层的原话：给排障看的一行小字，不承担界面结论 */
.browser-detail {
  font-family: var(--font-mono);
  font-size: var(--fs-min);
  color: var(--text-faint);
  margin-top: var(--sp-8);
  word-break: break-word;
}
.msg-actions {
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
.tools .model-pick {
  margin-left: auto;
}
.tools .btn-send {
  margin-left: 0;
}
/* 停止钮复用发送钮的尺寸与位置（工具区不因为接入后端而变样），
   但底色换成中性灰：它是「取消这一轮」，不是第二个主操作。 */
.tools .btn-send[data-stop="true"] {
  background: var(--surface-selected);
  color: var(--text);
}

/* ── 模型选择：触发器一枚 pill，菜单往上弹（Composer 贴底，往下弹会被切掉） ── */
.model-pick {
  position: relative;
  min-width: 0;
}
.model-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 300px;
  height: 28px;
  padding: 0 10px;
  border: 1px solid var(--border-field);
  border-radius: var(--r-pill);
  background: var(--bg);
  color: var(--text-secondary);
  font-size: var(--fs-aux);
  transition: background var(--t-hover), color var(--t-hover);
}
.model-btn:hover:not(:disabled) {
  background: var(--surface-subtle);
  color: var(--text);
}
.model-btn:disabled {
  color: var(--text-faint);
}
.model-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
/* 会话点名的那一份掉出池子：pill 直接变红并打标——这一轮注定失败，
   不该让用户自己从一条流内错误里猜出"是模型没了"。 */
.model-btn[data-stale="true"] {
  border-color: var(--danger);
  color: var(--danger);
}
.model-stale {
  flex: none;
  font-size: var(--fs-min);
  letter-spacing: 0.02em;
}
.model-menu {
  position: absolute;
  right: 0;
  bottom: calc(100% + 8px);
  z-index: 20;
  width: 340px;
  max-width: 80vw;
  max-height: 380px;
  overflow-y: auto;
  padding: 6px;
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  box-shadow: var(--elev-float);
}
.menu-head {
  padding: 6px 10px;
  font-size: var(--fs-min);
  color: var(--text-muted);
}
.menu-item {
  display: flex;
  align-items: center;
  gap: 10px;
  width: 100%;
  padding: 8px 10px;
  border: none;
  border-radius: var(--r-code);
  background: none;
  text-align: left;
}
.menu-item:hover:not(:disabled) {
  background: var(--surface-subtle);
}
.menu-item[data-current="true"] {
  background: var(--surface-selected);
}
.menu-item:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
.menu-label {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.menu-name {
  font-size: var(--fs-body);
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.menu-sub {
  font-size: var(--fs-min);
  color: var(--text-muted);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.menu-tags {
  flex: none;
  margin-left: auto;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.tag {
  display: inline-flex;
  align-items: center;
  height: 18px;
  padding: 0 6px;
  border-radius: var(--r-pill);
  background: var(--surface-round);
  color: var(--text-muted);
  font-size: var(--fs-min);
}
.tag[data-off="true"] {
  color: var(--danger);
}
.menu-foot {
  margin-top: 4px;
  padding: 8px 10px 4px;
  border-top: 1px solid var(--border-subtle);
  font-size: var(--fs-min);
  color: var(--text-muted);
  line-height: 1.6;
}
.menu-foot.err-text {
  color: var(--danger);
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
