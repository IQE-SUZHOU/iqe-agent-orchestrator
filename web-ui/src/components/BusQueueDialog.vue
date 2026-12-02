<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { ApiError, api } from "../api/client";
import type { BusAgentDto, BusUpdateResult } from "../api/types";
import { clearDraft, draftFor, fmtMs, saveDraft, type BusDraft } from "../utils/busDrafts";

/**
 * 队列配置弹层：点列表里任何一条队列（命令 / 回程）打开，配置的是这个 mode。
 *
 * 为什么两条队列共用一个表单：命令队列与回程队列的声明参数同源（同一个 mode 的
 * TTL / 死信指向），后端下发时也是成对重建的——分开编辑只会造出
 * 「命令队列 TTL 5 分钟、回程还是 1 小时」这种难查组合。
 * 队列名 / 交换机 / 绑定键 / 账号在拆分后就是合同本身，页面只读；
 * 可改的是 prefetch、队列 TTL、死信交换机与路由键。
 */
const props = defineProps<{
  row: BusAgentDto;
  focus: "cmd" | "reply";
}>();
const emit = defineEmits<{
  (e: "close"): void;
  (e: "changed"): void;
}>();

interface DraftForm {
  prefetch: number;
  message_ttl_ms: number;
  dlq_exchange: string;
  dlq_binding_key: string;
  note: string;
}

const base: DraftForm = {
  prefetch: props.row.prefetch,
  message_ttl_ms: props.row.message_ttl_ms,
  dlq_exchange: props.row.dlq_exchange,
  dlq_binding_key: props.row.dlq_binding_key,
  note: "",
};

const draft = draftFor(props.row.mode_key);
const form = ref<DraftForm>({
  prefetch: draft.prefetch ?? base.prefetch,
  message_ttl_ms: draft.message_ttl_ms ?? base.message_ttl_ms,
  dlq_exchange: draft.dlq_exchange ?? base.dlq_exchange,
  dlq_binding_key: draft.dlq_binding_key ?? base.dlq_binding_key,
  note: draft.note ?? "",
});

const dirty = computed(
  () =>
    form.value.prefetch !== base.prefetch ||
    form.value.message_ttl_ms !== base.message_ttl_ms ||
    form.value.dlq_exchange !== base.dlq_exchange ||
    form.value.dlq_binding_key !== base.dlq_binding_key,
);

const changedFields = computed(() => {
  const out: string[] = [];
  if (form.value.prefetch !== base.prefetch) out.push("prefetch");
  if (form.value.message_ttl_ms !== base.message_ttl_ms) out.push("message_ttl_ms");
  if (form.value.dlq_exchange !== base.dlq_exchange) out.push("dlq_exchange");
  if (form.value.dlq_binding_key !== base.dlq_binding_key) out.push("dlq_binding_key");
  return out;
});

/** 本机先把明显错的拦下——这些参数错配的故障现象离原因很远，别指望下发后才发现 */
const localErrors = computed(() => {
  const errs: { path: string; message: string }[] = [];
  const f = form.value;
  if (!Number.isInteger(f.prefetch) || f.prefetch < 1 || f.prefetch > 256)
    errs.push({ path: "prefetch", message: "预取得是 1 ~ 256 的整数" });
  if (!Number.isInteger(f.message_ttl_ms) || f.message_ttl_ms < 1000 || f.message_ttl_ms > 604800000)
    errs.push({ path: "message_ttl_ms", message: "队列 TTL 得是 1 秒 ~ 7 天之间的整数毫秒" });
  if (!f.dlq_exchange.trim()) errs.push({ path: "dlq_exchange", message: "死信交换机不能为空" });
  if (!f.dlq_binding_key.trim()) errs.push({ path: "dlq_binding_key", message: "死信路由键不能为空" });
  return errs;
});

const serverErrors = ref<{ path: string; message: string }[]>([]);
const result = ref<BusUpdateResult | null>(null);
const saving = ref(false);
const saveError = ref("");

function onField<K extends keyof DraftForm>(key: K, ev: Event) {
  const raw = (ev.target as HTMLInputElement).value;
  form.value[key] = (key === "prefetch" || key === "message_ttl_ms" ? Number(raw) : raw) as DraftForm[K];
  const patch: BusDraft = { [key]: form.value[key] } as BusDraft;
  saveDraft(props.row.mode_key, patch);
  emit("changed");
  result.value = null;
}

function resetOne() {
  clearDraft(props.row.mode_key);
  form.value = { ...base };
  result.value = null;
  serverErrors.value = [];
  emit("changed");
}

async function submit() {
  if (localErrors.value.length) return;
  saving.value = true;
  saveError.value = "";
  serverErrors.value = [];
  result.value = null;
  try {
    const r = await api.busUpdate(props.row.mode_key, {
      queue: props.row.queue,
      exchange: props.row.exchange,
      binding_key: props.row.binding_key,
      prefetch: form.value.prefetch,
      message_ttl_ms: form.value.message_ttl_ms,
      dlq_exchange: form.value.dlq_exchange,
      dlq_binding_key: form.value.dlq_binding_key,
      account: props.row.account,
      note: form.value.note || `${props.row.mode_key}：Event Bus 页面下发`,
    });
    result.value = r;
    clearDraft(props.row.mode_key);
    emit("changed");
    emit("close");
  } catch (e) {
    if (e instanceof ApiError) {
      const ce = (e.payload as { contract_errors?: { path: string; message: string }[] } | undefined)
        ?.contract_errors;
      if (ce?.length) serverErrors.value = ce;
      else saveError.value = `${e.status === 404 || e.status === 405 ? "接口未接入" : `HTTP ${e.status}`}：${e.message}`;
    } else {
      saveError.value = e instanceof Error ? e.message : String(e);
    }
  } finally {
    saving.value = false;
  }
}

// ---------- 最近消息 peek（编排层内存环形缓冲，明说不是 broker 现值） ----------
interface PeekItem {
  ts?: number;
  kind?: string;
  subtask_id?: string;
  mode?: string;
  routing_key?: string;
  status?: string;
}
const peekOpen = ref(false);
const peekLoading = ref(false);
const peekError = ref("");
const peekItems = ref<PeekItem[]>([]);
const peekSource = ref("");

async function togglePeek() {
  peekOpen.value = !peekOpen.value;
  if (!peekOpen.value || peekItems.value.length || peekLoading.value) return;
  peekLoading.value = true;
  peekError.value = "";
  try {
    const r = await api.busQueuePeek(focusQueue.value.name, 10);
    peekItems.value = r.items as PeekItem[];
    peekSource.value = r.source;
  } catch (e) {
    peekError.value = e instanceof ApiError ? `HTTP ${e.status}：${e.message}` : String(e);
  } finally {
    peekLoading.value = false;
  }
}

function fmtTs(ts?: number) {
  if (!ts) return "-";
  return new Date(ts).toLocaleTimeString("zh-CN", { hour12: false });
}

// ---------- 弹层外壳 ----------
const queues = computed(() => [
  {
    side: "cmd" as const,
    label: "命令队列",
    dir: "编排层 → agent",
    name: props.row.cmd_queue || props.row.queue,
    exchange: props.row.exchange,
    binding: props.row.binding_key,
    exists: props.row.queue_exists,
    messages: props.row.messages ?? 0,
    consumers: props.row.consumers ?? 0,
  },
  {
    side: "reply" as const,
    label: "回程队列",
    dir: "agent → 编排层",
    name: props.row.reply_queue,
    exchange: props.row.reply_exchange,
    binding: props.row.reply_binding_key,
    exists: props.row.reply_queue_exists,
    messages: props.row.reply_messages ?? 0,
    consumers: props.row.reply_consumers ?? 0,
  },
]);
const focusQueue = computed(() => queues.value.find((q) => q.side === props.focus) ?? queues.value[0]);

function close() {
  emit("close");
}
function onKeydown(e: KeyboardEvent) {
  if (e.key === "Escape") close();
}
onMounted(() => window.addEventListener("keydown", onKeydown));
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown));
</script>

<template>
  <div class="overlay" @click.self="close">
    <section class="card" role="dialog" aria-modal="true" :aria-label="`配置 ${row.mode_key} 的队列`">
      <header class="head">
        <div class="titles">
          <h2 class="mono">{{ row.mode_key }}</h2>
          <p class="aux">
            {{ row.stage }} / {{ row.mode }} · HTTP :{{ row.http_port ?? "-" }} ·
            账号 <code class="mono">{{ row.account }}</code>
          </p>
        </div>
        <button class="x" type="button" aria-label="关闭" @click="close">×</button>
      </header>

      <div class="body">
        <!-- 双队列：点进来的那条高亮 -->
        <div class="pair">
          <div
            v-for="q in queues"
            :key="q.side"
            class="qcard"
            :class="{ focused: q.side === focus, missing: q.exists === false }"
          >
            <div class="qhead">
              <span class="qlabel">{{ q.label }}</span>
              <span class="qdir aux">{{ q.dir }}</span>
            </div>
            <code class="mono qname">{{ q.name }}</code>
            <div class="qmeta tnum">
              <span>积压 <b>{{ q.messages }}</b></span>
              <span>消费者 <b>{{ q.consumers }}</b></span>
              <span v-if="q.exists === false" class="miss">队列不存在</span>
            </div>
            <div class="qbind aux mono">{{ q.exchange }} ← {{ q.binding }}</div>
            <button class="peek-btn" type="button" @click="q.side === focus ? togglePeek() : null">
              {{ q.side === focus ? (peekOpen ? "收起最近消息" : "查看最近消息") : "点击左/右侧卡片切换队列" }}
            </button>
          </div>
        </div>
        <p class="same-src aux">
          两条队列的 TTL 与死信指向<strong>同源</strong>：在这里改一处，命令与回程两条队列一起重建生效。
        </p>

        <div v-if="peekOpen" class="peek">
          <div class="peek-head">
            <span class="sec-title">最近消息（{{ focusQueue.name }}）</span>
            <span v-if="peekSource" class="aux">来源 {{ peekSource }}，编排层内存缓冲，非 broker 现值</span>
          </div>
          <p v-if="peekLoading" class="aux">读取中…</p>
          <p v-else-if="peekError" class="err">{{ peekError }}</p>
          <p v-else-if="!peekItems.length" class="aux">环形缓冲里没有这个队列的消息（agent 还没跑过或进程重启过）。</p>
          <table v-else class="peek-table">
            <thead>
              <tr><th>时间</th><th>类型</th><th>子任务</th><th>路由键</th><th>状态</th></tr>
            </thead>
            <tbody>
              <tr v-for="(it, i) in peekItems" :key="i">
                <td class="tnum">{{ fmtTs(it.ts) }}</td>
                <td>{{ it.kind === "command" ? "命令" : it.kind === "result" ? "结果" : it.kind ?? "-" }}</td>
                <td class="mono id">{{ it.subtask_id ?? "-" }}</td>
                <td class="mono">{{ it.routing_key ?? "-" }}</td>
                <td>{{ it.status ?? "-" }}</td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- 只读合同 -->
        <div class="section">
          <span class="sec-title">拓扑合同（拆分后冻结，改这里请走配置文件）</span>
          <div class="frozen">
            <div class="frow"><span class="k">命令队列名</span><code class="mono">{{ row.cmd_queue }}</code></div>
            <div class="frow"><span class="k">回程队列名</span><code class="mono">{{ row.reply_queue }}</code></div>
            <div class="frow"><span class="k">命令交换机 / 键</span><code class="mono">{{ row.exchange }} · {{ row.binding_key }}</code></div>
            <div class="frow"><span class="k">回程交换机 / 键</span><code class="mono">{{ row.reply_exchange }} · {{ row.reply_binding_key }}</code></div>
            <div class="frow"><span class="k">broker 账号</span><code class="mono">{{ row.account }}</code></div>
          </div>
        </div>

        <!-- 可编辑 -->
        <div class="section">
          <span class="sec-title">运行参数</span>
          <label class="field">
            <span class="k">预取（并发度）</span>
            <input type="number" min="1" max="256" step="1" :value="form.prefetch" @change="onField('prefetch', $event)" />
            <span class="hint">channel.set_qos：同时处理几条。改后要重启该 agent。</span>
          </label>
          <label class="field">
            <span class="k">队列消息 TTL（毫秒）</span>
            <input type="number" min="1000" step="1000" :value="form.message_ttl_ms" @change="onField('message_ttl_ms', $event)" />
            <span class="hint">当前 {{ fmtMs(row.message_ttl_ms) }}；熬过这个时长进死信。它与信封 TTL 是两回事，后者在消息体里、页面改不动。</span>
          </label>
          <label class="field">
            <span class="k">死信交换机</span>
            <input type="text" :value="form.dlq_exchange" @change="onField('dlq_exchange', $event)" />
            <span class="hint">队列声明时引用，必须已存在。</span>
          </label>
          <label class="field">
            <span class="k">死信路由键</span>
            <input type="text" :value="form.dlq_binding_key" @change="onField('dlq_binding_key', $event)" />
            <span class="hint">q.dlq 绑的是 ci.dlq.#，换前缀等于死信没人收。</span>
          </label>
          <label class="field">
            <span class="k">改动备注</span>
            <input type="text" placeholder="为什么改（写进配置台账）" :value="form.note" @change="onField('note', $event)" />
            <span class="hint">留空则自动生成一条。</span>
          </label>
        </div>

        <!-- 校验与回执 -->
        <div v-if="localErrors.length || serverErrors.length || saveError || result" class="section verdict">
          <div v-for="(er, i) in localErrors" :key="`l${i}`" class="err">✕ {{ er.path }}：{{ er.message }}</div>
          <div v-for="(er, i) in serverErrors" :key="`s${i}`" class="err">✕ 服务端拒绝 {{ er.path }}：{{ er.message }}</div>
          <div v-if="saveError" class="err">✕ {{ saveError }}</div>
          <div v-if="result" class="ok-box">
            <p class="ok">✓ 已下发 {{ row.mode_key }}：{{ result.changed.join(" / ") || "无字段变化" }}</p>
            <p v-if="result.restart_required" class="warn-line">重启该 agent 进程后新参数才被用上。</p>
            <p v-if="result.requires_queue_recreate" class="warn-line">
              改了队列声明参数：要先删旧队列（setup_broker 重建）才落到 broker。
            </p>
            <p v-if="result.broker_error" class="err">broker：{{ result.broker_error }}</p>
            <ul v-if="result.notes?.length" class="notes">
              <li v-for="(n, i) in result.notes" :key="i" class="aux">{{ n }}</li>
            </ul>
          </div>
        </div>
      </div>

      <footer class="foot">
        <span class="aux foot-hint">
          {{ dirty ? `草稿未下发：${changedFields.join(" / ")}` : "表单与现值一致" }}
        </span>
        <div class="foot-btns">
          <button class="btn ghost" type="button" :disabled="!dirty && !form.note" @click="resetOne">恢复现值</button>
          <button class="btn primary" type="button" :disabled="!dirty || !!localErrors.length || saving" @click="submit">
            {{ saving ? "下发中…" : "下发改动" }}
          </button>
        </div>
      </footer>
    </section>
  </div>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 60;
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--sp-32) var(--sp-24);
  background: rgba(15, 17, 21, 0.35);
  backdrop-filter: blur(8px);
  animation: overlay-in 0.16s ease-out;
}
.card {
  display: flex;
  flex-direction: column;
  width: 100%;
  max-width: 780px;
  max-height: calc(100vh - 64px);
  background: var(--bg);
  border-radius: 20px;
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.22), 0 2px 8px rgba(0, 0, 0, 0.08);
  overflow: hidden;
  animation: card-in 0.2s cubic-bezier(0.2, 0.8, 0.3, 1);
}
@keyframes overlay-in {
  from { opacity: 0; }
  to { opacity: 1; }
}
@keyframes card-in {
  from { opacity: 0; transform: translateY(10px) scale(0.98); }
  to { opacity: 1; transform: none; }
}
.head {
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  padding: var(--sp-20) var(--sp-24) var(--sp-12);
}
.titles h2 {
  margin: 0;
  font-size: var(--fs-section);
  font-weight: 600;
}
.titles .aux {
  margin: var(--sp-4) 0 0;
}
.x {
  border: none;
  background: transparent;
  font-size: 22px;
  line-height: 1;
  color: var(--text-secondary);
  cursor: pointer;
  padding: var(--sp-4) var(--sp-8);
  border-radius: var(--r-btn);
}
.x:hover {
  background: var(--elev-selected);
  color: var(--text);
}
.body {
  flex: 1;
  overflow: auto;
  padding: 0 var(--sp-24) var(--sp-16);
}
.pair {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-12);
}
.qcard {
  border: 1px solid var(--border);
  border-radius: var(--r-tile);
  padding: var(--sp-12) var(--sp-14);
  display: flex;
  flex-direction: column;
  gap: var(--sp-6, 6px);
}
.qcard.focused {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent-weak);
}
.qcard.missing {
  border-style: dashed;
}
.qhead {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
}
.qlabel {
  font-size: var(--fs-body);
  font-weight: 600;
}
.qname {
  font-size: var(--fs-aux);
  word-break: break-all;
}
.qmeta {
  display: flex;
  gap: var(--sp-12);
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}
.qmeta b {
  color: var(--text);
}
.qmeta .miss {
  color: var(--danger);
}
.qbind {
  word-break: break-all;
}
.peek-btn {
  align-self: flex-start;
  border: none;
  background: transparent;
  color: var(--accent);
  font-size: var(--fs-aux);
  cursor: pointer;
  padding: 0;
}
.peek-btn:hover {
  text-decoration: underline;
}
.same-src {
  margin: var(--sp-10) 0 0;
}
.peek {
  margin-top: var(--sp-12);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-tile);
  padding: var(--sp-12) var(--sp-14);
}
.peek-head {
  display: flex;
  align-items: baseline;
  gap: var(--sp-12);
  margin-bottom: var(--sp-8);
  flex-wrap: wrap;
}
.peek-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-aux);
}
.peek-table th {
  text-align: left;
  color: var(--text-secondary);
  font-weight: 500;
  padding: var(--sp-4) var(--sp-8) var(--sp-4) 0;
  border-bottom: 1px solid var(--border-subtle);
}
.peek-table td {
  padding: var(--sp-4) var(--sp-8) var(--sp-4) 0;
  border-bottom: 1px solid var(--border-subtle);
}
.peek-table .id {
  max-width: 200px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.section {
  margin-top: var(--sp-20);
  display: flex;
  flex-direction: column;
  gap: var(--sp-10);
}
.sec-title {
  font-size: var(--fs-row);
  font-weight: 600;
}
.frozen {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: var(--sp-6, 6px) var(--sp-20);
}
.frow {
  display: flex;
  justify-content: space-between;
  gap: var(--sp-12);
  font-size: var(--fs-aux);
  padding: var(--sp-4) 0;
  border-bottom: 1px dashed var(--border-subtle);
}
.frow .k {
  color: var(--text-secondary);
  white-space: nowrap;
}
.frow code {
  word-break: break-all;
  text-align: right;
}
.field {
  display: grid;
  grid-template-columns: 180px 1fr;
  grid-template-rows: auto auto;
  column-gap: var(--sp-16);
  align-items: center;
}
.field .k {
  font-size: var(--fs-body);
}
.field input {
  grid-column: 2;
  height: 34px;
  padding: 0 var(--sp-10);
  border: 1px solid var(--border-field);
  border-radius: var(--r-field);
  background: var(--bg);
  color: var(--text);
  font: inherit;
  font-size: var(--fs-aux);
}
.field input:focus {
  outline: none;
  border-color: var(--accent);
  box-shadow: 0 0 0 3px var(--accent-weak);
}
.field .hint {
  grid-column: 2;
  font-size: var(--fs-min);
  color: var(--text-secondary);
  margin-top: var(--sp-4);
}
.verdict .err {
  color: var(--danger);
  font-size: var(--fs-aux);
}
.ok-box .ok {
  margin: 0;
  color: var(--accent-strong);
  font-size: var(--fs-body);
  font-weight: 600;
}
.warn-line {
  margin: var(--sp-4) 0 0;
  font-size: var(--fs-aux);
  color: var(--text);
}
.notes {
  margin: var(--sp-6, 6px) 0 0;
  padding-left: var(--sp-20);
}
.foot {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-16);
  padding: var(--sp-14) var(--sp-24);
  border-top: 1px solid var(--border-subtle);
}
.foot-btns {
  display: flex;
  gap: var(--sp-10);
}
.btn {
  height: 34px;
  padding: 0 var(--sp-16);
  border-radius: var(--r-btn);
  font-size: var(--fs-body);
  cursor: pointer;
}
.btn.ghost {
  border: 1px solid var(--border);
  background: transparent;
  color: var(--text);
}
.btn.ghost:disabled {
  color: var(--text-secondary);
  cursor: default;
}
.btn.primary {
  border: none;
  background: var(--action-primary);
  color: #fff;
}
.btn.primary:disabled {
  background: var(--action-disabled);
  cursor: default;
}
.mono {
  font-family: var(--font-mono);
}
.tnum {
  font-variant-numeric: tabular-nums;
}
.aux {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}
</style>
