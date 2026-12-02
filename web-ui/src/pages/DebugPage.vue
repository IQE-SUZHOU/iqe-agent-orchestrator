<script setup lang="ts">
import { computed, onMounted, ref, watch } from "vue";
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
import ListItem from "../components/ui/ListItem.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";
import StatusTag from "../components/ui/StatusTag.vue";
import TabsBar from "../components/ui/TabsBar.vue";

/**
 * 「点我试试」——调试页：按 agent 列出可投的模式，给单个 agent 投一条自己编的模拟数据。
 *
 * 现状（诚实起见写在页面上）：发送通道 `POST /api/dev/agents/{stage}/send` **后端还没实现**，
 * 所以现在「发送」必然拿 404。本页照常做完三件事：按契约造模拟输入 → 本机预校验 → 给出完整
 * 请求预览（含 curl），接口补齐后一行都不用改。契约与待办见 web-ui/docs/debug-send-api.md。
 *
 * 模式清单来自 `GET /api/agents/contracts`（后端没起时退回 data/agent-contracts.ts 本地样例）。
 * 默认输入是本机按契约字段推出来的，不是后端样本——每一栏都标了来源。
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

const tabs = computed(() => {
  const seen = new Set(modes.value.map((m) => m.agent));
  const ordered = AGENT_ORDER.filter((a) => seen.has(a));
  const extra = [...seen].filter((a) => !AGENT_ORDER.includes(a));
  return [...ordered, ...extra].map((agent) => ({
    key: agent,
    label: AGENT_LABELS[agent] ?? agent,
  }));
});

const activeAgent = ref(tabs.value[0]?.key ?? "monitor");
const agentModes = computed(() => modes.value.filter((m) => m.agent === activeAgent.value));
const activeKey = ref("");
const current = computed<ModeRow | null>(
  () => agentModes.value.find((m) => m.modeKey === activeKey.value) ?? agentModes.value[0] ?? null,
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

watch(
  agentModes,
  (list) => {
    if (!list.length) return;
    if (!list.some((m) => m.modeKey === activeKey.value)) pickMode(list[0]);
  },
  { immediate: true },
);

async function load() {
  try {
    const res = await api.agentContracts();
    modes.value = fromApi(res.items);
    connected.value = true;
    // 首屏在拉取完成前用的是本地兜底样例，拿到真契约后重灌一次，别让来源标注停留在错的上面
    const keep = agentModes.value.find((m) => m.modeKey === activeKey.value) ?? agentModes.value[0];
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
        subtitle="按 agent 挑一个模式，造一条模拟数据投给它，看它接不接、接了产出什么"
        hint="模式清单与字段表来自 GET /api/agents/contracts；模拟输入由本机按契约生成，不是后端样本。"
      />
    </template>

    <div class="debug">
      <!-- 左：agent → 可投模式 -->
      <section class="picker">
        <TabsBar v-model:active="activeAgent" :items="tabs" />
        <SectionHeader title="可投的模式" :count="agentModes.length" />
        <div class="list modes">
          <ListItem
            v-for="m in agentModes"
            :key="m.modeKey"
            :tile-text="m.order || m.mode"
            :title="m.label"
            :description="`${m.modeKey} · 必填 ${m.requiredIn.length ? m.requiredIn.join(' / ') : '无'}`"
            interactive
            :data-active="m.modeKey === current?.modeKey"
            @click="pickMode(m)"
          >
            <template #control>
              <button
                type="button"
                class="btn-secondary"
                :disabled="sending"
                @click.stop="pickMode(m); send()"
              >
                快发
              </button>
            </template>
          </ListItem>
        </div>
        <EmptyState v-if="!agentModes.length" title="这个 agent 没有可投的模式" hint="契约里没有它的模式？" />
      </section>

      <!-- 右：编辑 / 发送 / 回执 -->
      <section class="workbench">
        <div class="card">
          <div class="card-head">
            <div class="card-title">
              <span class="t18">{{ current?.label ?? "—" }}</span>
              <code class="mono t14">{{ current?.modeKey ?? "—" }}</code>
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
          <p class="lead">{{ current?.summary }}</p>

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
              {{ sending ? "发送中…" : `发送到 ${current?.agent ?? ""}` }}
            </button>
            <span class="pill" data-disabled="true">发送接口未接入</span>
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
          <EmptyState v-else title="还没投过" hint="左边选模式，或直接改右边的输入再发。" />
        </div>

        <div class="card">
          <SectionHeader title="请求预览" />
          <p class="lead">
            接口补齐后本页照原样工作；现在可以先照着下面这份请求自己投一次，或者把 curl 贴进终端。
          </p>
          <pre class="pre mono">{{ requestPreview }}</pre>
          <div class="btn-row">
            <button type="button" class="btn-secondary" @click="copy(requestPreview, '已复制请求')">复制请求</button>
            <button type="button" class="btn-secondary" @click="copy(curlPreview, '已复制 curl')">复制 curl</button>
          </div>
          <details class="fold">
            <summary>今天真的能跑的动作：走现有 /api/ops/inject</summary>
            <div class="fold-body">
              <p class="lead">
                它会真的往 <code class="mono">{{ current?.agent }}</code> 的队列投一条命令，但 input 由后端写死、
                不满足该模式的必填字段——实测 monitor 与 triage 各投一条都是
                <code class="mono">dlq_rows=1</code>，原因原文是
                <code class="mono">contract_violation: 'scan' was expected</code>（payload.mode 要短名）。
                这条路径只适合看 DLQ 与台账，不适合验 agent 的正常产出。
              </p>
              <div class="btn-row">
                <button type="button" class="btn-secondary" :disabled="injecting" @click="injectNow">
                  {{ injecting ? "投送中…" : "投一条（已知会被拒）" }}
                </button>
              </div>
              <p v-if="injectNote" class="detail mono">{{ injectNote }}</p>
            </div>
          </details>
        </div>

        <div class="card gap">
          <SectionHeader title="缺的接口（待补）" />
          <p class="lead">
            发送通道 <code class="mono">POST /api/dev/agents/&#123;stage&#125;/send</code> 后端尚未实现，
            现在必然 404。契约、请求/响应形状、与 <code class="mono">/api/ops/inject</code> 的分工写在
            <code class="mono">web-ui/docs/debug-send-api.md</code>，缺口同时记在
            <code class="mono">web-ui/docs/backend-api-gaps.md</code>。补齐后请给
            <code class="mono">tools/api_contract_check.py</code> 加断言，让 make ui-check 覆盖它。
          </p>
        </div>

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
  </PageLayout>
</template>

<style scoped>
.debug {
  display: grid;
  grid-template-columns: minmax(320px, 420px) minmax(0, 1fr);
  gap: var(--sp-32);
  align-items: start;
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
</style>
