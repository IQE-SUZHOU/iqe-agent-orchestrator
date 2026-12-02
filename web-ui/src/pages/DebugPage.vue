<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useMessage } from "naive-ui";
import { ApiError, api } from "../api/client";
import type { AgentContractItem, MockSendRequest, MockSendResult } from "../api/types";
import { AGENT_CONTRACTS } from "../data/agent-contracts";
import { formatJson } from "../utils/jsonCheck";
import {
  clearHistory,
  generateMockInput,
  pushHistory,
  readHistory,
  validateMockInput,
  type MockField,
  type SendRecord,
} from "../utils/mockGen";
import EmptyState from "../components/ui/EmptyState.vue";
import Icon from "../components/ui/Icon.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";
import StatusTag from "../components/ui/StatusTag.vue";

/**
 * 「点我试试」——Agent 模拟投递列表（版式对齐 Event Bus 页）。
 *
 * 一行 = 一个 mode，点「模拟投递」弹出层：按契约造输入 → 本机预校验 →
 * `POST /api/dev/agents/{stage}/send` 真投 → 回执（subtask / evidence / DLQ）。
 * 发送通道与契约接口都已在后端实现（app.py api_mock_send）；
 * 后端没起时模式清单退回 data/agent-contracts.ts 本地样例，页面照常可读。
 */

const AGENT_ORDER = [
  "monitor",
  "triage",
  "reviewer",
  "remediation",
  "reproduction",
  "regression",
  "ticketing",
  "reporting",
];
const AGENT_LABELS: Record<string, string> = {
  monitor: "监视",
  triage: "分类",
  reviewer: "评审",
  remediation: "修复",
  reproduction: "复现",
  regression: "回归",
  ticketing: "建单",
  reporting: "报告",
};

interface ModeRow {
  modeKey: string;
  agent: string;
  mode: string;
  label: string;
  order: string;
  summary: string;
  fieldsIn: MockField[];
  requiredIn: string[];
  /** 后端 demos 样例（有内容才用；本地兜底样例没有 fields，只能用它） */
  sampleIn: Record<string, unknown> | null;
}

function fromApi(items: AgentContractItem[]): ModeRow[] {
  return items.map((it) => ({
    modeKey: it.mode_key,
    agent: it.agent,
    mode: it.mode,
    label: it.label,
    order: it.order,
    summary: it.summary,
    fieldsIn: it.fields?.input ?? [],
    requiredIn: it.required_input ?? [],
    sampleIn: it.sample_input && Object.keys(it.sample_input).length ? it.sample_input : null,
  }));
}

function fromLocal(): ModeRow[] {
  return AGENT_CONTRACTS.map((c) => ({
    modeKey: c.key,
    agent: c.agent,
    mode: c.mode,
    label: c.label,
    order: c.order ?? "",
    summary: c.summary,
    fieldsIn: (c.fields?.input ?? []) as MockField[],
    requiredIn: c.requiredInput ?? [],
    sampleIn:
      c.sampleInput && Object.keys(c.sampleInput).length
        ? c.sampleInput
        : c.input && Object.keys(c.input).length
          ? c.input
          : null,
  }));
}

const message = useMessage();
const modes = ref<ModeRow[]>(fromLocal());
/** 模式清单是真从后端拿的，还是退回本地样例（决定文案，不决定能不能编数据） */
const connected = ref(false);

/** 主列表按 agent 分组（保持流水线顺序） */
const groups = computed(() => {
  const seen = new Set(modes.value.map((m) => m.agent));
  const ordered = AGENT_ORDER.filter((a) => seen.has(a));
  const extra = [...seen].filter((a) => !AGENT_ORDER.includes(a));
  return [...ordered, ...extra].map((agent) => ({
    agent,
    label: AGENT_LABELS[agent] ?? agent,
    rows: modes.value.filter((m) => m.agent === agent),
  }));
});

const activeKey = ref("");
const current = computed<ModeRow | null>(
  () => modes.value.find((m) => m.modeKey === activeKey.value) ?? null,
);

const text = ref("");
/** 当前编辑器里的内容是哪来的：本机生成 / 后端样例 / 本地样例 / 已手工编辑 */
const sourceLabel = ref("本机按契约字段生成");
/** 用户改过编辑器内容后，后台拉到的新契约不覆盖它 */
const dirty = ref(false);
const includeOptional = ref(false);
const skipValidation = ref(false);
const sending = ref(false);
const result = ref<MockSendResult | null>(null);
const outcome = ref<{ value: string; label: string; detail: string } | null>(null);
const history = ref<SendRecord[]>(readHistory());

function fallbackLabel(): string {
  return connected.value ? "后端下发的默认输入" : "本地兜底样例（后端未连接）";
}

function defaultsFor(row: ModeRow): string {
  if (row.fieldsIn.length) {
    // 该模式一个必填字段都没有时，只填必填会得到空对象——直接带上可选字段才有得可编
    const noRequired = row.fieldsIn.every((f) => !f.required);
    const includeAll = includeOptional.value || noRequired;
    sourceLabel.value = noRequired && !includeOptional.value
      ? "本机按契约字段生成（该模式无必填字段，已含可选字段）"
      : "本机按契约字段生成";
    return JSON.stringify(generateMockInput(row.fieldsIn, includeAll), null, 2);
  }
  sourceLabel.value = fallbackLabel();
  return JSON.stringify(row.sampleIn ?? {}, null, 2);
}

function pickMode(row: ModeRow) {
  activeKey.value = row.modeKey;
  text.value = defaultsFor(row);
  dirty.value = false;
  result.value = null;
  outcome.value = null;
}

// ---------- 投递弹层（列表 → 点一行 → 弹层编辑并发送） ----------
const dlgOpen = ref(false);

function openDlg(row: ModeRow) {
  pickMode(row);
  dlgOpen.value = true;
}

function onDlgKeydown(e: KeyboardEvent) {
  if (e.key === "Escape" && dlgOpen.value) dlgOpen.value = false;
}
onMounted(() => window.addEventListener("keydown", onDlgKeydown));
onBeforeUnmount(() => window.removeEventListener("keydown", onDlgKeydown));

async function load() {
  try {
    const res = await api.agentContracts();
    modes.value = fromApi(res.items);
    connected.value = true;
    // 首屏在拉取完成前用的是本地兜底样例，拿到真契约后重灌一次，别让来源标注停留在错的上面
    const keep = modes.value.find((m) => m.modeKey === activeKey.value);
    if (keep && !dirty.value) pickMode(keep);
  } catch {
    connected.value = false;
  }
}
onMounted(load);

const parsed = computed<{ data: Record<string, unknown> | null; message: string }>(() => {
  try {
    const v = JSON.parse(text.value) as unknown;
    if (!v || typeof v !== "object" || Array.isArray(v))
      return { data: null, message: "输入必须是 JSON 对象" };
    return { data: v as Record<string, unknown>, message: "" };
  } catch (e) {
    return { data: null, message: `JSON 语法有误：${(e as Error).message}` };
  }
});

const issues = computed(() =>
  parsed.value.data && current.value ? validateMockInput(parsed.value.data, current.value.fieldsIn) : [],
);
const hardIssues = computed(() => issues.value.filter((i) => i.level === "error"));
const softIssues = computed(() => issues.value.filter((i) => i.level === "warn"));

const body = computed<MockSendRequest>(() => ({
  mode: current.value?.mode ?? "",
  input: parsed.value.data ?? {},
  ...(skipValidation.value ? { skip_validation: true } : {}),
}));

const endpoint = computed(() => `/api/dev/agents/${current.value?.agent ?? "stage"}/send`);
const requestPreview = computed(() => `POST ${endpoint.value}\n\n${JSON.stringify(body.value, null, 2)}`);
const curlPreview = computed(
  () =>
    `curl -s -X POST http://127.0.0.1:8080${endpoint.value} \\\n  -H 'content-type: application/json' \\\n  -d '${JSON.stringify(body.value)}'`,
);

function regenerate() {
  if (!current.value) return;
  text.value = defaultsFor(current.value);
  dirty.value = false;
  const noRequired = current.value.fieldsIn.length > 0 && current.value.fieldsIn.every((f) => !f.required);
  message.info(
    includeOptional.value || noRequired ? "已按全部契约字段重新生成" : "已按必填字段重新生成",
  );
}

function useSample() {
  if (!current.value?.sampleIn) {
    message.warning("这个模式没有可用的样例输入");
    return;
  }
  sourceLabel.value = fallbackLabel();
  text.value = JSON.stringify(current.value.sampleIn, null, 2);
  dirty.value = false;
}

function onEdit() {
  sourceLabel.value = "已手工编辑（本机）";
  dirty.value = true;
}

function toggleOptional() {
  includeOptional.value = !includeOptional.value;
  // 没改过内容时直接反映到编辑器，免得开关和正文对不上
  if (!dirty.value && current.value) text.value = defaultsFor(current.value);
}

function format() {
  const out = formatJson(text.value);
  if (out === null) {
    message.error("JSON 语法有误，无法格式化");
    return;
  }
  text.value = out;
}

async function copy(what: string, note: string) {
  try {
    await navigator.clipboard.writeText(what);
    message.success(note);
  } catch {
    message.error("复制失败，请手动选中复制");
  }
}

function record(mode: ModeRow, o: SendRecord["outcome"], subtaskId: string, note: string) {
  history.value = pushHistory({
    at: Date.now(),
    agent: mode.agent,
    mode_key: mode.modeKey,
    subtask_id: subtaskId,
    outcome: o,
    note,
  });
}

async function send() {
  const row = current.value;
  if (!row) return;
  if (!parsed.value.data) {
    message.error(parsed.value.message);
    return;
  }
  if (hardIssues.value.length && !skipValidation.value) {
    outcome.value = {
      value: "blocked",
      label: "本机校验没通过，没有发出",
      detail: hardIssues.value.map((i) => `${i.field}：${i.message}`).join("；"),
    };
    result.value = null;
    message.error(`${hardIssues.value.length} 个字段不符合契约`);
    return;
  }

  sending.value = true;
  result.value = null;
  try {
    const r = await api.mockSend(row.agent, body.value);
    result.value = r;
    if (r.dlq_rows > 0) {
      outcome.value = {
        value: "blocked",
        label: "投出去了，但被 agent 拒收进 DLQ",
        detail: r.dlq_reason ?? "DLQ 没给出原因",
      };
      record(row, "rejected", r.subtask_id, r.dlq_reason ?? "contract_violation");
    } else if (r.evidence_rows > 0) {
      outcome.value = {
        value: "ok",
        label: `投出去了，agent 产出 ${r.evidence_rows} 条证据`,
        detail: `subtask ${r.subtask_id} · 幂等键 ${r.idempotency_key}`,
      };
      record(row, "sent", r.subtask_id, `evidence_rows=${r.evidence_rows}`);
    } else {
      outcome.value = {
        value: "pending",
        label: "投出去了，但这轮没看到产出",
        detail: `subtask ${r.subtask_id} · 去任务台账搜这个 subtask_id 看后续`,
      };
      record(row, "empty", r.subtask_id, "evidence_rows=0");
    }
  } catch (e) {
    result.value = null;
    if (e instanceof ApiError && (e.status === 404 || e.status === 405)) {
      outcome.value = {
        value: "pending",
        label: "接口未接入（404）",
        detail: `${endpoint.value} 还不存在；契约见 web-ui/docs/debug-send-api.md`,
      };
      record(row, "no_endpoint", "", "404 not implemented");
    } else if (e instanceof ApiError && (e.status === 400 || e.status === 422)) {
      outcome.value = { value: "blocked", label: "服务端拒绝", detail: e.message };
      record(row, "failed", "", `HTTP ${e.status}`);
    } else {
      outcome.value = {
        value: "failed",
        label: "发送失败",
        detail: e instanceof Error ? e.message : String(e),
      };
      record(row, "failed", "", e instanceof Error ? e.message : "unknown");
    }
  } finally {
    sending.value = false;
  }
}

/** 今天真的能跑的动作：走现有故障注入接口（payload 后端写死，已知会被契约拒收） */
const injecting = ref(false);
const injectNote = ref("");
async function injectNow() {
  const row = current.value;
  if (!row) return;
  injecting.value = true;
  injectNote.value = "";
  try {
    const r = await api.inject({ kind: "duplicate_command", stage: row.agent, mode: row.modeKey, publish_times: 1 });
    injectNote.value =
      `已投 1 条（subtask ${r.subtask_id}）：evidence_rows=${r.evidence_rows} dlq_rows=${r.dlq_rows}。` +
      (r.dlq_rows
        ? " 这条被拒是预期的——inject 的 input 由后端写死，不满足该模式的 required_input。"
        : "");
    record(row, r.dlq_rows ? "rejected" : "sent", r.subtask_id, "via /api/ops/inject");
  } catch (e) {
    injectNote.value = e instanceof Error ? e.message : String(e);
  } finally {
    injecting.value = false;
  }
}

function wipeHistory() {
  clearHistory();
  history.value = [];
}

const OUTCOME_TEXT: Record<SendRecord["outcome"], string> = {
  sent: "产出证据",
  rejected: "被拒进 DLQ",
  empty: "无产出",
  no_endpoint: "接口未接入",
  failed: "失败",
};
</script>

<template>
  <PageLayout type="B">
    <template #head>
      <PageHeader
        title="点我试试"
        subtitle="Agent 模拟投递列表：一行一个模式，点开弹出层编数据、真投、看回执"
        hint="模式清单与字段表来自 GET /api/agents/contracts；投递走 POST /api/dev/agents/{stage}/send，会真发命令并等结果。"
      />
    </template>

    <div class="debug">
      <!-- Agent 投递列表：按 agent 分组，一行一个 mode -->
      <section class="block">
        <SectionHeader title="可投的模式" :count="modes.length" />
        <p v-if="!connected" class="aux">
          未连上编排层：下面是本地兜底样例的清单，弹层仍可比对字段，发送会明确报错。
        </p>
        <div v-for="g in groups" :key="g.agent" class="stage-group">
          <div class="stage-head">
            <span class="stage-name mono">{{ g.agent }}</span>
            <span class="aux">{{ g.label }} · {{ g.rows.length }} 个模式</span>
          </div>
          <div v-for="m in g.rows" :key="m.modeKey" class="agent-row">
            <div class="who">
              <div class="name-line">
                <span class="mode mono">{{ m.modeKey }}</span>
                <span class="label aux">{{ m.label }}</span>
              </div>
              <p class="summary aux">{{ m.summary }}</p>
            </div>
            <div class="queues">
              <button type="button" class="qbtn" @click="openDlg(m)">
                <span class="qside">模拟投递 · 一发一回</span>
                <span class="qname mono">q.agent.{{ m.modeKey }}</span>
                <span class="qstat tnum">
                  必填 {{ m.requiredIn.length ? m.requiredIn.slice(0, 3).join(" / ") + (m.requiredIn.length > 3 ? " …" : "") : "无" }}
                </span>
              </button>
            </div>
          </div>
        </div>
        <EmptyState v-if="!modes.length" title="没有可投的模式" hint="契约接口与本地样例都空？" />
      </section>

      <!-- 本机发送记录：这台机器的点击史，不是服务端台账 -->
      <section class="block">
        <div class="card">
          <SectionHeader title="本机发送记录" :count="history.length" />
          <p class="lead">存在这台机器的 localStorage 里，不是服务端台账。</p>
          <div v-if="history.length" class="kv">
            <div v-for="(h, i) in history" :key="`${h.at}-${i}`" class="kv-row">
              <span class="k">
                {{ new Date(h.at).toLocaleString("zh-CN", { hour12: false }) }} ·
                <code class="mono">{{ h.mode_key }}</code>
              </span>
              <span class="v">
                {{ OUTCOME_TEXT[h.outcome] }}
                <span v-if="h.subtask_id" class="mono aux">{{ h.subtask_id }}</span>
              </span>
            </div>
          </div>
          <div class="btn-row">
            <button type="button" class="btn-secondary" :disabled="!history.length" @click="wipeHistory">清空</button>
          </div>
        </div>
      </section>
    </div>

    <!-- 投递弹层：编辑输入 → 发送 → 回执 -->
    <div v-if="dlgOpen && current" class="overlay" @click.self="dlgOpen = false">
      <section class="dlg-card" role="dialog" aria-modal="true" :aria-label="`向 ${current.modeKey} 投递模拟数据`">
        <div class="card">
          <div class="card-head">
            <div class="card-title">
              <span class="t18">{{ current.label }}</span>
              <code class="mono t14">{{ current.modeKey }}</code>
              <button type="button" class="x" aria-label="关闭" @click="dlgOpen = false">×</button>
            </div>
            <div class="card-actions">
              <button type="button" class="chip" :aria-pressed="includeOptional" @click="toggleOptional">
                含可选字段
              </button>
              <button type="button" class="chip" :aria-pressed="skipValidation" @click="skipValidation = !skipValidation">
                跳过契约校验
              </button>
            </div>
          </div>
          <p class="lead">{{ current.summary }}</p>

          <div class="editor">
            <div class="editor-bar">
              <span class="aux">模拟输入（JSON）</span>
              <span class="aux">来源：{{ sourceLabel }}</span>
              <button type="button" class="btn-secondary" @click="regenerate">按契约生成</button>
              <button type="button" class="btn-secondary" @click="useSample">用样例输入</button>
              <button type="button" class="btn-secondary" @click="format">格式化</button>
            </div>
            <textarea
              v-model="text"
              class="code mono"
              rows="12"
              spellcheck="false"
              aria-label="模拟输入 JSON"
              @input="onEdit"
            />
            <div class="check">
              <div v-for="i in issues" :key="`${i.field}-${i.message}`" class="issue" :data-level="i.level">
                <code class="mono">{{ i.field }}</code>
                <span>{{ i.message }}</span>
              </div>
              <span v-if="!issues.length" class="aux">本机预校验：字段齐、类型对。</span>
            </div>
          </div>

          <div class="send-row">
            <button type="button" class="btn-primary" :disabled="sending || !current" @click="send">
              <Icon name="send" :size="18" />
              {{ sending ? "发送中…" : `发送到 ${current.agent}` }}
            </button>
            <span v-if="softIssues.length" class="aux">{{ softIssues.length }} 个字段契约里没有，可能被拒</span>
          </div>
        </div>

        <div class="card">
          <SectionHeader title="发送回执" />
          <div v-if="outcome" class="outcome">
            <StatusTag :value="outcome.value" :label="outcome.label" />
            <p class="detail">{{ outcome.detail }}</p>
            <div class="kv">
              <div v-if="result" class="kv-row">
                <span class="k">subtask_id / 幂等键</span>
                <span class="v mono">{{ result.subtask_id }} · {{ result.idempotency_key }}</span>
              </div>
              <div v-if="result" class="kv-row">
                <span class="k">published / evidence / dlq</span>
                <span class="v tnum">{{ result.published }} / {{ result.evidence_rows }} / {{ result.dlq_rows }}</span>
              </div>
              <div v-if="result?.stage_runs?.length" class="kv-row">
                <span class="k">stage_runs</span>
                <span class="v mono">
                  {{ result.stage_runs.map((r) => `${r.stage}.${r.mode}=${r.status}`).join(" · ") }}
                </span>
              </div>
            </div>
            <div v-if="result?.dlq_reason" class="reason mono">{{ result.dlq_reason }}</div>
          </div>
          <EmptyState v-else title="还没投过" hint="改好上面的输入，点「发送」。" />
        </div>

        <details class="fold">
          <summary>请求预览 / curl · 已知会被拒的 inject 演练</summary>
          <div class="fold-body">
            <pre class="pre mono">{{ requestPreview }}</pre>
            <div class="btn-row">
              <button type="button" class="btn-secondary" @click="copy(requestPreview, '已复制请求')">复制请求</button>
              <button type="button" class="btn-secondary" @click="copy(curlPreview, '已复制 curl')">复制 curl</button>
            </div>
            <p class="lead">
              <code class="mono">/api/ops/inject</code> 会真的往
              <code class="mono">{{ current.agent }}</code> 的队列投一条后端写死的坏消息——
              适合看 DLQ 与台账路径，不适合验 agent 的正常产出（实测 <code class="mono">dlq_rows=1</code>，
              原因是 payload.mode 要短名）。
            </p>
            <div class="btn-row">
              <button type="button" class="btn-secondary" :disabled="injecting" @click="injectNow">
                {{ injecting ? "投送中…" : "投一条（已知会被拒）" }}
              </button>
            </div>
            <p v-if="injectNote" class="detail mono">{{ injectNote }}</p>
          </div>
        </details>
      </section>
    </div>
  </PageLayout>
</template>

<style scoped>
.debug {
  display: block;
}
@media (max-width: 1180px) {
  .debug {
    grid-template-columns: minmax(0, 1fr);
  }
}

.picker {
  display: flex;
  flex-direction: column;
  gap: var(--sp-20);
}
.modes .list-item[data-active="true"] {
  background: var(--surface-selected);
  box-shadow: var(--elev-selected);
}

.card {
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-btn);
  background: var(--bg);
  box-shadow: var(--elev-card);
  padding: var(--sp-20) var(--sp-22);
}
.workbench {
  display: flex;
  flex-direction: column;
  gap: var(--sp-24);
  min-width: 0;
}

.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-16);
  flex-wrap: wrap;
}
.card-title {
  display: flex;
  align-items: baseline;
  gap: var(--sp-12);
  min-width: 0;
}
.card-actions {
  display: flex;
  gap: var(--sp-8);
}
.t18 {
  font-size: var(--fs-block);
  font-weight: 600;
  color: var(--text);
}
.t14 {
  font-size: var(--fs-secondary);
  color: var(--text-muted);
}
.aux {
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.lead {
  margin-top: var(--sp-12);
  font-size: var(--fs-secondary);
  line-height: 1.7;
  color: var(--text-secondary);
}

/* 复合输入控件：焦点指示由本层的 accent 描边 + 焦点环给出，内层文本域因此不叠第二层 outline */
.editor {
  margin-top: var(--sp-16);
  border: 1px solid var(--border-field);
  border-radius: var(--r-btn);
  padding: var(--sp-12) var(--sp-14) var(--sp-14);
  transition: border-color var(--t-field);
}
.editor:focus-within {
  border-color: var(--accent);
  box-shadow: var(--focus-ring);
}
.editor-bar {
  display: flex;
  align-items: center;
  gap: var(--sp-12);
  flex-wrap: wrap;
  margin-bottom: var(--sp-12);
}
.editor-bar .btn-secondary {
  height: 32px;
  padding: 0 12px;
  font-size: var(--fs-aux);
}
.code {
  /* 文本域是复合控件的内层：焦点指示由外层 .editor:focus-within 的描边 + 焦点环给出
     （AGENTS.md 规则 12 的唯一例外写法），所以这里允许 outline: none。 */
  width: 100%;
  border: none;
  outline: none;
  background: transparent;
  color: var(--text);
  font-size: var(--fs-secondary);
  line-height: 1.7;
  resize: vertical;
  min-height: 200px;
}
.check {
  margin-top: var(--sp-12);
  display: flex;
  flex-direction: column;
  gap: var(--sp-6);
}
.issue {
  display: flex;
  align-items: baseline;
  gap: var(--sp-8);
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}
.issue code {
  color: var(--text);
}
.issue[data-level="error"] span {
  color: var(--danger);
}

.send-row {
  margin-top: var(--sp-20);
  display: flex;
  align-items: center;
  gap: var(--sp-16);
  flex-wrap: wrap;
}

.outcome {
  margin-top: var(--sp-16);
  display: flex;
  flex-direction: column;
  gap: var(--sp-12);
}
.detail {
  font-size: var(--fs-secondary);
  line-height: 1.7;
  color: var(--text-secondary);
  word-break: break-word;
}
.reason {
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-secondary);
  background: var(--surface-subtle);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-code);
  padding: var(--sp-12);
  white-space: pre-wrap;
  word-break: break-word;
}

.pre {
  margin-top: var(--sp-16);
  font-size: var(--fs-aux);
  line-height: 1.7;
  color: var(--text);
  background: var(--surface-subtle);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-code);
  padding: var(--sp-14);
  white-space: pre-wrap;
  word-break: break-word;
}
.btn-row {
  margin-top: var(--sp-16);
  display: flex;
  gap: var(--sp-8);
  flex-wrap: wrap;
}
.fold {
  margin-top: var(--sp-16);
}
.fold .lead {
  margin-top: 0;
}

.gap .lead {
  margin-top: var(--sp-12);
}

/* ---- 列表 + 弹层（版式对齐 Event Bus 页） ---- */
.block {
  margin-bottom: var(--sp-28);
}
.stage-group {
  margin-top: var(--sp-12);
}
.stage-head {
  display: flex;
  align-items: baseline;
  gap: var(--sp-10);
  padding: var(--sp-6, 6px) 0;
  border-bottom: 1px solid var(--border);
}
.stage-name {
  font-size: var(--fs-block);
  font-weight: 600;
}
.agent-row {
  display: grid;
  grid-template-columns: minmax(240px, 1fr) minmax(0, 1.2fr);
  gap: var(--sp-16);
  align-items: center;
  padding: var(--sp-12) 0;
  border-bottom: 1px solid var(--border-subtle);
}
.agent-row:hover {
  background: var(--elev-selected);
}
.agent-row .name-line {
  display: flex;
  align-items: baseline;
  gap: var(--sp-10);
}
.agent-row .mode {
  font-size: var(--fs-body);
  font-weight: 600;
}
.agent-row .summary {
  margin: var(--sp-4) 0 0;
}
.queues {
  display: grid;
  grid-template-columns: 1fr;
  gap: var(--sp-10);
}
.qbtn {
  display: flex;
  flex-direction: column;
  align-items: flex-start;
  gap: 3px;
  text-align: left;
  border: 1px solid var(--border);
  border-radius: var(--r-tile);
  background: var(--bg);
  padding: var(--sp-10) var(--sp-12);
  cursor: pointer;
  transition: border-color 0.12s ease, box-shadow 0.12s ease;
}
.qbtn:hover {
  border-color: var(--accent);
  box-shadow: 0 0 0 2px var(--accent-weak);
}
.qbtn .qside {
  font-size: var(--fs-min);
  color: var(--text-secondary);
}
.qbtn .qname {
  font-size: var(--fs-aux);
  word-break: break-all;
}
.qbtn .qstat {
  font-size: var(--fs-min);
  color: var(--text-secondary);
  font-variant-numeric: tabular-nums;
}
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
.dlg-card {
  display: flex;
  flex-direction: column;
  gap: var(--sp-16);
  width: 100%;
  max-width: 860px;
  max-height: calc(100vh - 64px);
  overflow: auto;
  padding: var(--sp-8);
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
.dlg-card .card-title .x {
  border: none;
  background: transparent;
  font-size: 22px;
  line-height: 1;
  color: var(--text-secondary);
  cursor: pointer;
  padding: var(--sp-2) var(--sp-8);
  border-radius: var(--r-btn);
  margin-left: var(--sp-8);
}
.dlg-card .card-title .x:hover {
  background: var(--elev-selected);
  color: var(--text);
}
</style>
