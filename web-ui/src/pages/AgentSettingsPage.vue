<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import { useDialog, useMessage } from "naive-ui";
import Icon from "../components/ui/Icon.vue";
import { ApiError, api } from "../api/client";
import type { AgentContractItem } from "../api/types";
import {
  AGENT_CONTRACTS,
  type AgentContract,
  type AgentContractField,
  type ContractDirection,
} from "../data/agent-contracts";
import { checkJson, formatJson, type CheckLevel } from "../utils/jsonCheck";

/**
 * Agent 契约设置（沿用原生设置面板的弹层范式：白卡 + 左分区 + 右侧行/编辑区）。
 *
 * 左栏 12 个 agent，右侧为该模式的「输入格式 / 输出格式」两份 JSON。
 *
 * 数据来自 ``GET /api/agents/contracts``：字段表由后端从 stage-contracts.json +
 * nodes.json 合出来（类型/必填/来源），样例取 demos/ 的真实下发形态。后端没起时
 * 退回 data/agent-contracts.ts 的本地样例，页面照常可读（只是存不到服务端）。
 */

/** v2：key 从自造名（triage.route…）换成后端真实 mode，旧档不再复用 */
const STORE_KEY = "iqe.agent.contracts.v2";

const AGENTS = ref<AgentContract[]>(AGENT_CONTRACTS);
/** 服务端存储能力：config_revisions = 可写；none = 没连库 */
const storage = ref<"config_revisions" | "none">("none");
/** 是否已连上编排层（决定头部文案与保存提示） */
const connected = ref(false);
const saving = ref(false);
/** 用户在拉取回来之前已经编辑过的格子：重灌样例时不要冲掉 */
const edited = new Set<string>();
const TABS: { dir: ContractDirection; label: string }[] = [
  { dir: "input", label: "输入格式" },
  { dir: "output", label: "输出格式" },
];

const cellId = (key: string, dir: ContractDirection) => `${key}:${dir}`;

function defaultText(agent: AgentContract, dir: ContractDirection): string {
  return JSON.stringify(dir === "input" ? agent.input : agent.output, null, 2);
}

function requiredOf(agent: AgentContract, dir: ContractDirection): string[] {
  return dir === "input" ? agent.requiredInput : agent.requiredOutput;
}

/** 读本机存档；形状不合法就当作空（不让脏数据把整页打挂）。 */
function readStore(): Record<string, string> {
  try {
    const raw = localStorage.getItem(STORE_KEY);
    if (!raw) return {};
    const parsed = JSON.parse(raw) as unknown;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) return {};
    const out: Record<string, string> = {};
    for (const [k, v] of Object.entries(parsed as Record<string, unknown>)) {
      if (typeof v === "string") out[k] = v;
    }
    return out;
  } catch {
    return {};
  }
}

const message = useMessage();
const dialog = useDialog();

const activeKey = ref(AGENTS.value[0].key);
const dir = ref<ContractDirection>("input");
const saved = ref<Record<string, string>>(readStore());
const texts = reactive<Record<string, string>>({});
const editor = ref<HTMLTextAreaElement | null>(null);
const gutter = ref<HTMLElement | null>(null);

/** 用某份契约清单填充编辑器：本机存档优先，其次 demos 默认样例。 */
function seedTexts(list: AgentContract[], onlyMissing = false) {
  for (const a of list) {
    for (const t of TABS) {
      const id = cellId(a.key, t.dir);
      if (onlyMissing && edited.has(id)) continue;
      texts[id] = saved.value[id] ?? defaultText(a, t.dir);
    }
  }
}
seedTexts(AGENTS.value);

/** 后端 GET /api/agents/contracts 的项 → 页面形状（字段与本地兜底样例一致）。 */
function fromApi(items: AgentContractItem[]): AgentContract[] {
  return items.map((it) => ({
    key: it.key,
    label: it.label,
    agent: it.agent,
    mode: it.mode,
    icon: it.icon as AgentContract["icon"],
    summary: it.summary,
    source: it.source,
    input: it.input,
    output: it.output,
    requiredInput: it.required_input ?? [],
    requiredOutput: it.required_output ?? [],
    sampleInput: it.sample_input,
    sampleOutput: it.sample_output,
    order: it.order,
    name: it.name,
    role: it.role,
    lane: it.lane,
    duties: it.duties,
    fields: it.fields,
    contract: it.contract,
    sourceKind: it.source_kind,
    updatedAt: it.updated_at,
  }));
}

/** demos 原始样例（「恢复默认」回到这里，而不是回到已定制内容）。 */
function sampleText(agent: AgentContract, dir: ContractDirection): string {
  const sample = dir === "input" ? agent.sampleInput : agent.sampleOutput;
  return JSON.stringify(sample ?? (dir === "input" ? agent.input : agent.output), null, 2);
}

/** 保存成功后把基线同步成服务端现值，dirty 才会重新变 false。 */
function setContent(agent: AgentContract, direction: ContractDirection, content: Record<string, unknown>) {
  if (direction === "input") agent.input = content;
  else agent.output = content;
  agent.sourceKind = "custom";
  agent.updatedAt = new Date().toISOString();
}

/** 拉取 12 个 agent 的默认字段；拿不到就留在本机样例（只读降级）。 */
async function loadContracts() {
  try {
    const res = await api.agentContracts();
    const list = fromApi(res.items ?? []);
    if (!list.length) return;
    connected.value = true;
    storage.value = res.storage ?? "none";
    AGENTS.value = list;
    if (!list.some((a) => a.key === activeKey.value)) activeKey.value = list[0].key;
    // 服务端是唯一真源：清掉旧本机存档，再按服务端内容重灌（已手改的格子保留）
    saved.value = {};
    persist();
    seedTexts(list, true);
  } catch (e) {
    connected.value = false;
    storage.value = "none";
    message.warning(`未连上编排层，先用本机样例：${e instanceof ApiError ? e.message : String(e)}`);
  }
}

/** 图上英文职能名较长，芯片里截一下，完整值放 title。 */
const roleShort = computed(() => {
  const r = active.value.role ?? "";
  return r.length > 26 ? `${r.slice(0, 26)}…` : r;
});

const LANE_LABELS: Record<string, string> = {
  entry: "入口泳道",
  shared: "共用泳道",
  internal: "内修路径",
  external: "外派路径",
  output: "收口泳道",
};

function enumText(v: unknown[] | undefined): string {
  return (v ?? []).slice(0, 6).map((x) => String(x)).join(" / ");
}

const active = computed(
  () => AGENTS.value.find((a) => a.key === activeKey.value) ?? AGENTS.value[0] ?? AGENT_CONTRACTS[0],
);

/** 当前模式的默认字段表（后端给；本地兜底时为空） */
const activeFields = computed<AgentContractField[]>(() => {
  const both = active.value.fields;
  if (!both) return [];
  return (dir.value === "input" ? both.input : both.output) ?? [];
});
const currentId = computed(() => cellId(active.value.key, dir.value));
const text = computed({
  get: () => texts[currentId.value] ?? "",
  set: (v: string) => {
    texts[currentId.value] = v;
    edited.add(currentId.value);
  },
});
const check = computed(() => checkJson(text.value, requiredOf(active.value, dir.value)));
const base = computed(() => saved.value[currentId.value] ?? defaultText(active.value, dir.value));
const dirty = computed(() => text.value !== base.value);
const lineCount = computed(() => Math.max(1, text.value.split("\n").length));

/** 每个模式取「输入/输出」两侧最严重的一档，给导航打点。 */
const levels = computed<Record<string, CheckLevel>>(() => {
  const out: Record<string, CheckLevel> = {};
  for (const a of AGENTS.value) {
    let level: CheckLevel = "ok";
    for (const t of TABS) {
      const c = checkJson(texts[cellId(a.key, t.dir)] ?? "", requiredOf(a, t.dir));
      if (c.level === "error") {
        level = "error";
        break;
      }
      if (c.level === "warn") level = "warn";
    }
    out[a.key] = level;
  }
  return out;
});
const issueCount = computed(() => Object.values(levels.value).filter((l) => l !== "ok").length);

watch(currentId, async () => {
  await nextTick();
  if (editor.value) {
    editor.value.scrollTop = 0;
    editor.value.scrollLeft = 0;
  }
  if (gutter.value) gutter.value.scrollTop = 0;
});

function persist() {
  try {
    localStorage.setItem(STORE_KEY, JSON.stringify(saved.value));
  } catch {
    /* 隐私模式下写不进去，忽略即可 */
  }
}

function syncScroll(e: Event) {
  const el = e.target as HTMLTextAreaElement;
  if (gutter.value) gutter.value.scrollTop = el.scrollTop;
}

/** Tab 缩进两格：JSON 手改时比跳焦点有用。 */
function onKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "s") {
    e.preventDefault();
    save();
    return;
  }
  if (e.key !== "Tab") return;
  e.preventDefault();
  const el = e.target as HTMLTextAreaElement;
  el.setRangeText("  ", el.selectionStart, el.selectionEnd, "end");
  el.dispatchEvent(new Event("input"));
}

async function save() {
  if (check.value.level === "error") {
    message.error("JSON 有语法错误，先修正再保存");
    gotoIssue();
    return;
  }
  const agent = active.value;
  const direction = dir.value;
  // 后端没连库（或压根没连上）时退回本机存档，至少不丢改动
  if (!connected.value || storage.value !== "config_revisions") {
    saved.value = { ...saved.value, [currentId.value]: text.value };
    persist();
    message.warning(connected.value ? "后端没连库，改动只存在本机" : "未连上编排层，改动只存在本机");
    return;
  }
  let content: Record<string, unknown>;
  try {
    content = JSON.parse(text.value) as Record<string, unknown>;
  } catch {
    message.error("JSON 有语法错误，先修正再保存");
    gotoIssue();
    return;
  }
  saving.value = true;
  try {
    const res = await api.saveAgentContract(agent.key, direction, content);
    setContent(agent, direction, content);
    saved.value = { ...saved.value, [currentId.value]: text.value };
    persist();
    edited.delete(currentId.value);
    message.success(`已写入服务端 · ${res.version} · ${res.sha256.slice(0, 8)}`);
  } catch (e) {
    if (e instanceof ApiError && e.status === 422) message.error(`字段校验未通过：${e.message}`);
    else if (e instanceof ApiError && e.status === 503) message.error("后端没连库，暂时存不了");
    else message.error(`保存失败：${e instanceof ApiError ? e.message : String(e)}`);
  } finally {
    saving.value = false;
  }
}

function format() {
  const out = formatJson(text.value);
  if (out === null) {
    message.error("JSON 有语法错误，无法格式化");
    gotoIssue();
    return;
  }
  text.value = out;
  message.success("已格式化为 2 空格缩进");
}

/** 只丢当前这一份的修改：回到 demos 样例，按保存才写回服务端。 */
function restore() {
  texts[currentId.value] = sampleText(active.value, dir.value);
  edited.add(currentId.value);
  message.info("已恢复为 demos 默认样例，保存后生效");
}

function resetAll() {
  dialog.warning({
    title: "恢复全部默认",
    content: "将清空本机保存的所有修改（12 个模式 × 输入/输出共 24 份），确定吗？",
    positiveText: "恢复",
    negativeText: "取消",
    onPositiveClick: () => {
      saved.value = {};
      persist();
      for (const a of AGENTS.value) {
        for (const t of TABS) {
          texts[cellId(a.key, t.dir)] = sampleText(a, t.dir);
          edited.add(cellId(a.key, t.dir));
        }
      }
      message.success("已恢复全部默认样例，逐个保存后写回服务端");
    },
  });
}

/** 全量校验：通过就报数，不通过跳到第一处。 */
function validateAll() {
  const bad: { key: string; dir: ContractDirection }[] = [];
  for (const a of AGENTS.value) {
    for (const t of TABS) {
      const c = checkJson(texts[cellId(a.key, t.dir)] ?? "", requiredOf(a, t.dir));
      if (c.level !== "ok") bad.push({ key: a.key, dir: t.dir });
    }
  }
  if (!bad.length) {
    message.success(`24 份契约全部通过校验（${AGENTS.value.length} 个模式 × 2）`);
    return;
  }
  const first = bad[0];
  const target = AGENTS.value.find((a) => a.key === first.key);
  activeKey.value = first.key;
  dir.value = first.dir;
  dlgOpen.value = true;
  message.warning(`发现 ${bad.length} 处问题，已跳到第一处：${target?.label ?? first.key}`);
  nextTick(gotoIssue);
}

/** 语法错误时把光标送到出错位置。 */
function gotoIssue() {
  const c = check.value;
  const el = editor.value;
  if (!el || c.level !== "error" || !c.line) return;
  const lines = text.value.split("\n");
  let offset = 0;
  for (let i = 0; i < c.line - 1 && i < lines.length; i += 1) offset += lines[i].length + 1;
  const pos = offset + Math.max(0, c.column - 1);
  el.focus();
  el.setSelectionRange(pos, pos);
  el.scrollTop = Math.max(0, (c.line - 1) * 20 - el.clientHeight / 2);
  syncScroll({ target: el } as unknown as Event);
}

onMounted(loadContracts);

// ---------- 配置弹层（版式对齐 Event Bus 页：列表 → 点队列 → 弹层） ----------
const dlgOpen = ref(false);

function openDlg(key: string, d: ContractDirection) {
  activeKey.value = key;
  dir.value = d;
  dlgOpen.value = true;
}

function onDlgKeydown(e: KeyboardEvent) {
  if (e.key === "Escape" && dlgOpen.value) dlgOpen.value = false;
}
onMounted(() => window.addEventListener("keydown", onDlgKeydown));
onBeforeUnmount(() => window.removeEventListener("keydown", onDlgKeydown));
</script>

<template>
  <div class="agents-page">
    <section class="card" aria-label="Agent 契约设置">
      <header class="card-head">
        <div class="head-title">
          <h1 class="card-title">Agent 设置</h1>
          <p class="card-sub">
            12 个 agent 契约列表：每个 agent 两份可编辑格式（输入 / 输出），点格式弹出层编辑 ·
            <code>GET/PUT /api/agents/contracts</code>
          </p>
        </div>
        <div class="head-actions">
          <span
            class="tag"
            :data-level="connected && storage === 'config_revisions' ? 'ok' : 'warn'"
            :title="connected ? '配置世代表 config_revisions' : '未连上 orchestrator'"
          >
            {{ connected ? (storage === "config_revisions" ? "已连后端 · 可写" : "已连后端 · 未连库") : "本机模式" }}
          </span>
          <span class="tag" :data-level="issueCount ? 'warn' : 'ok'">
            {{ issueCount ? `${issueCount} 个模式待修` : "全部合法" }}
          </span>
          <button type="button" class="btn-secondary" @click="validateAll">
            <Icon name="check" :size="15" />
            全部校验
          </button>
          <button type="button" class="btn-secondary" @click="resetAll">恢复全部默认</button>
        </div>
      </header>

      <div class="card-body list">
        <div v-for="a in AGENTS" :key="a.key" class="agent-row">
          <div class="who">
            <div class="name-line">
              <Icon :name="a.icon" :size="16" />
              <span v-if="a.order" class="order mono">{{ a.order }}</span>
              <span class="label">{{ a.label }}</span>
              <code class="mode mono">{{ a.key }}</code>
              <span
                v-if="levels[a.key] !== 'ok'"
                class="state"
                :data-level="levels[a.key]"
                :title="levels[a.key] === 'error' ? 'JSON 语法错误' : '缺少契约字段'"
              ></span>
            </div>
            <p class="summary aux">{{ a.summary }}</p>
          </div>
          <div class="queues">
            <button type="button" class="qbtn" @click="openDlg(a.key, 'input')">
              <span class="qside">输入格式 · 收</span>
              <span class="qname mono">{{ requiredOf(a, "input").slice(0, 3).join(" / ") || "无必填字段" }}</span>
              <span class="qstat tnum">
                必填 {{ requiredOf(a, "input").length }} · demos/{{ a.source }}
                <template v-if="a.sourceKind === 'custom'"> · 已定制</template>
              </span>
            </button>
            <button type="button" class="qbtn" @click="openDlg(a.key, 'output')">
              <span class="qside">输出格式 · 发</span>
              <span class="qname mono">{{ requiredOf(a, "output").slice(0, 3).join(" / ") || "无必填字段" }}</span>
              <span class="qstat tnum">
                必填 {{ requiredOf(a, "output").length }}
                <template v-if="a.sourceKind === 'custom'"> · 已定制</template>
              </span>
            </button>
          </div>
        </div>
      </div>
    </section>

    <!-- 契约编辑弹层：版式对齐 Event Bus 的队列配置弹层 -->
    <div v-if="dlgOpen" class="overlay" @click.self="dlgOpen = false">
      <section class="dlg-card" role="dialog" aria-modal="true" :aria-label="`编辑 ${active.key} 的契约`">
        <div class="panel">
          <div class="panel-head">
            <div class="panel-title">
              <h2>
                <span v-if="active.order" class="h2-order mono">{{ active.order }}</span>
                {{ active.label }}
                <button type="button" class="x" aria-label="关闭" @click="dlgOpen = false">×</button>
              </h2>
              <p class="desc">{{ active.summary }}</p>
              <ul v-if="active.duties?.length" class="duties">
                <li v-for="d in active.duties" :key="d">{{ d }}</li>
              </ul>
            </div>
            <div class="tags">
              <span class="tag mono">{{ active.key }}</span>
              <span v-if="active.role" class="tag" :title="active.role">{{ roleShort }}</span>
              <span v-if="active.lane" class="tag">{{ LANE_LABELS[active.lane] ?? active.lane }}</span>
              <span v-if="active.contract?.version" class="tag mono" title="契约账本版本">
                {{ active.contract.version }}
              </span>
            </div>
          </div>

          <div class="tabs" role="tablist" aria-label="格式方向">
            <button
              v-for="t in TABS"
              :key="t.dir"
              type="button"
              role="tab"
              class="tab"
              :data-active="dir === t.dir"
              :aria-selected="dir === t.dir"
              @click="dir = t.dir"
            >
              {{ t.label }}
              <span class="tab-count tnum">{{ requiredOf(active, t.dir).length }}</span>
            </button>
            <span class="tabs-note">
              样例 demos/{{ active.source }}<template v-if="active.sourceKind === 'custom'"> · 已定制</template>
            </span>
          </div>

          <div v-if="activeFields.length" class="fields" aria-label="默认字段">
            <span class="fields-title">默认字段 {{ activeFields.length }}</span>
            <span
              v-for="f in activeFields"
              :key="f.name"
              class="field"
              :data-source="f.source"
              :data-required="f.required ? 'true' : undefined"
              :title="`${f.source_label}${f.source_key ? ' · ' + f.source_key : ''}${f.required ? ' · 必填' : ''}`"
            >
              <span class="field-name mono">{{ f.name }}</span>
              <span class="field-type">{{ f.type }}</span>
              <span v-if="f.enum?.length" class="field-enum mono">{{ enumText(f.enum) }}</span>
            </span>
          </div>
          <p v-else class="fields-empty">
            本机兜底样例没有字段表：连上编排层后，这里按 stage-contracts.json + nodes.json 显示默认字段。
          </p>

          <div class="editor" :data-level="check.level">
            <div ref="gutter" class="gutter" aria-hidden="true">
              <span v-for="n in lineCount" :key="n">{{ n }}</span>
            </div>
            <textarea
              ref="editor"
              v-model="text"
              class="code"
              spellcheck="false"
              autocapitalize="off"
              autocomplete="off"
              wrap="off"
              aria-label="JSON 内容"
              @scroll="syncScroll"
              @keydown="onKeydown"
            />
          </div>

          <div class="status" :data-level="check.level" aria-live="polite">
            <Icon :name="check.level === 'ok' ? 'check' : 'warning'" :size="15" />
            <span class="msg">{{ check.message }}</span>
            <button
              v-if="check.level === 'error' && check.line"
              type="button"
              class="loc"
              title="跳到出错位置"
              @click="gotoIssue"
            >
              {{ check.line }}:{{ check.column }}
            </button>
          </div>

          <div class="panel-foot">
            <span class="hint">⌘/Ctrl + S 保存 · Tab 缩进两格 · Esc 关闭</span>
            <span class="spacer" />
            <span v-if="dirty" class="hint dirty">未保存</span>
            <button type="button" class="btn-secondary" @click="format">格式化</button>
            <button type="button" class="btn-secondary" @click="restore">恢复默认</button>
            <button
              type="button"
              class="btn-primary"
              :disabled="!dirty || check.level === 'error' || saving"
              @click="save"
            >
              {{ saving ? "保存中…" : "保存" }}
            </button>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.agents-page {
  height: 100%;
  min-height: 0;
  box-sizing: border-box;
  display: flex;
  justify-content: center;
  padding: var(--sp-32) var(--sp-24);
  background: var(--surface-rail);
}

.card {
  width: 100%;
  max-width: 1240px;
  height: 100%;
  min-height: 0;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--bg);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-tile);
  box-shadow: var(--elev-card);
}

/* ---- 头部 ---- */
.card-head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-16);
  padding: var(--sp-16) var(--sp-20) var(--sp-16) var(--sp-28);
}
.head-title {
  min-width: 0;
}
.card-title {
  font-size: var(--fs-block);
  font-weight: 600;
  line-height: 1.3;
  color: var(--text);
}
.card-sub {
  margin-top: var(--sp-2);
  font-size: var(--fs-aux);
  color: var(--text-muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.card-sub code {
  font-family: var(--font-mono);
  font-size: var(--fs-min);
  color: var(--text-secondary);
}
.head-actions {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--sp-8);
}
.close {
  width: 32px;
  height: 32px;
  border: none;
  border-radius: var(--r-rail-hover);
  background: transparent;
  color: var(--text-muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: color var(--t-hover), background var(--t-hover);
}
.close:hover {
  color: var(--text);
  background: var(--surface-hover-rail);
}

/* ---- 主体 ---- */
.card-body {
  flex: 1 1 auto;
  min-height: 0;
  display: flex;
}

.nav {
  flex: none;
  width: 260px;
  padding: var(--sp-4) var(--sp-16) var(--sp-20);
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: var(--sp-2);
}
.nav-item {
  display: flex;
  align-items: center;
  gap: var(--sp-12);
  min-height: 52px;
  padding: var(--sp-6) var(--sp-12);
  border: none;
  border-radius: var(--r-nav);
  background: transparent;
  color: var(--text-secondary);
  text-align: left;
  transition: background var(--t-hover), color var(--t-hover);
}
.nav-item:hover {
  background: var(--surface-hover-rail);
}
.nav-item[data-active="true"] {
  background: var(--surface-selected);
  color: var(--text);
}
.nav-item[data-active="true"] .nav-mode {
  color: var(--text-secondary);
}
.nav-text {
  flex: 1 1 auto;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 1px;
}
.nav-label {
  font-size: var(--fs-secondary);
  line-height: 1.3;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.nav-order {
  display: inline-block;
  min-width: 22px;
  margin-right: var(--sp-6);
  color: var(--text-faint);
}
.nav-mode {
  font-size: var(--fs-min);
  line-height: 1.3;
  color: var(--text-muted);
}
.state {
  flex: none;
  width: 6px;
  height: 6px;
  border-radius: var(--r-pill);
  background: var(--status-orange);
}
.state[data-level="error"] {
  background: var(--status-danger);
}

/* ---- 右侧编辑区 ---- */
.panel {
  flex: 1 1 auto;
  min-width: 0;
  min-height: 0;
  display: flex;
  flex-direction: column;
  padding: var(--sp-4) var(--sp-32) var(--sp-24) var(--sp-28);
}

.panel-head {
  flex: none;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: var(--sp-16);
}
.panel-title {
  min-width: 0;
}
.panel-title h2 {
  font-size: var(--fs-section);
  font-weight: 600;
  line-height: 1.35;
  color: var(--text);
}
.h2-order {
  margin-right: var(--sp-6);
  font-size: var(--fs-aux);
  color: var(--text-muted);
}
.duties {
  margin-top: var(--sp-6);
  padding-left: var(--sp-14);
  font-size: var(--fs-min);
  line-height: 1.6;
  color: var(--text-muted);
  list-style: disc;
}
.desc {
  margin-top: var(--sp-4);
  max-width: 64ch;
  font-size: var(--fs-aux);
  line-height: 1.5;
  color: var(--text-muted);
}
.tags {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  justify-content: flex-end;
  align-items: center;
  gap: var(--sp-6);
  max-width: 46%;
}
.tag {
  display: inline-flex;
  align-items: center;
  height: 24px;
  padding: 0 var(--sp-8);
  border-radius: var(--r-pill);
  background: var(--surface-round);
  color: var(--text-secondary);
  font-size: var(--fs-min);
  white-space: nowrap;
}
.tag[data-level="warn"] {
  background: rgba(184, 114, 31, 0.1);
  color: var(--warning);
}
.tag[data-level="ok"] {
  background: rgba(47, 158, 111, 0.1);
  color: var(--success);
}

/* 分段控件：灰底轨道 + 白色选中块（不用阴影，全站唯一阴影留给 focus） */
.tabs {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  margin: var(--sp-16) 0 var(--sp-12);
  padding: var(--sp-4);
  background: var(--surface-round);
  border-radius: var(--r-btn);
}
.tab {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-6);
  height: 30px;
  padding: 0 var(--sp-14);
  border: none;
  border-radius: var(--r-rail-hover);
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--fs-secondary);
  transition: background var(--t-hover), color var(--t-hover);
}
.tab:hover {
  color: var(--text);
}
.tab[data-active="true"] {
  background: var(--bg);
  color: var(--text);
  font-weight: 500;
}
.tab-count {
  font-size: var(--fs-min);
  color: var(--text-muted);
}
.tab[data-active="true"] .tab-count {
  color: var(--text-secondary);
}
.tabs-note {
  margin-left: auto;
  padding-right: var(--sp-8);
  font-family: var(--font-mono);
  font-size: var(--fs-min);
  color: var(--text-muted);
}

/* ---- 默认字段条 ---- */
.fields {
  flex: none;
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: var(--sp-6);
  max-height: 88px;
  margin-bottom: var(--sp-12);
  overflow-y: auto;
}
.fields-title {
  margin-right: var(--sp-2);
  font-size: var(--fs-min);
  color: var(--text-muted);
}
.field {
  display: inline-flex;
  align-items: center;
  gap: var(--sp-6);
  height: 24px;
  padding: 0 var(--sp-8);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-pill);
  background: var(--surface-subtle);
  font-size: var(--fs-min);
  color: var(--text-secondary);
  white-space: nowrap;
}
.field-name {
  color: var(--text);
}
.field-type {
  color: var(--text-muted);
}
.field-enum {
  color: var(--text-faint);
}
/* 必填用 * 标记，不额外加颜色块，避免 24 个字段看花 */
.field[data-required="true"] .field-name::after {
  content: " *";
  color: var(--danger);
}
.fields-empty {
  flex: none;
  margin-bottom: var(--sp-12);
  font-size: var(--fs-min);
  color: var(--text-muted);
}

/* 编辑器：行号槽 + 文本域，行高对齐才能同步滚动 */
.editor {
  --code-line: 20px;
  flex: 1 1 auto;
  min-height: 200px;
  display: flex;
  overflow: hidden;
  background: var(--surface-subtle);
  border: 1px solid var(--border-field);
  border-radius: var(--r-btn);
  transition: border-color var(--t-field);
}
.editor:focus-within {
  border-color: var(--text-faint);
  box-shadow: var(--focus-ring);
}
.editor[data-level="error"] {
  border-color: rgba(207, 74, 74, 0.55);
}
.gutter {
  flex: none;
  padding: var(--sp-12) var(--sp-10) var(--sp-12) var(--sp-14);
  overflow: hidden;
  text-align: right;
  font-family: var(--font-mono);
  font-size: var(--fs-aux);
  line-height: var(--code-line);
  color: var(--text-faint);
  user-select: none;
}
.gutter span {
  display: block;
}
/* 文本域是复合控件的内层：焦点指示由外层 .editor:focus-within 的描边 + 焦点环给出
   （AGENTS.md 规则 12 的唯一例外写法），所以这里允许 outline: none。 */
.code {
  flex: 1 1 auto;
  min-width: 0;
  padding: var(--sp-12) var(--sp-14) var(--sp-12) var(--sp-2);
  border: none;
  outline: none;
  background: transparent;
  resize: none;
  font-family: var(--font-mono);
  font-size: var(--fs-aux);
  line-height: var(--code-line);
  color: var(--text);
  tab-size: 2;
  white-space: pre;
  overflow: auto;
}

/* ---- 状态行 ---- */
.status {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  margin-top: var(--sp-10);
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}
.status[data-level="warn"] {
  color: var(--warning);
}
.status[data-level="error"] {
  color: var(--danger);
}
.status .msg {
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.loc {
  flex: none;
  padding: 0 var(--sp-6);
  border: none;
  border-radius: var(--r-code);
  background: transparent;
  font-family: var(--font-mono);
  font-size: var(--fs-min);
  color: inherit;
  text-decoration: underline;
}

/* ---- 底栏 ---- */
.panel-foot {
  flex: none;
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  margin-top: var(--sp-16);
}
.hint {
  font-size: var(--fs-min);
  color: var(--text-muted);
}
.dirty {
  color: var(--warning);
}
.spacer {
  flex: 1 1 auto;
}

/* ---- 窄窗口：分区转横排 ---- */
@media (max-width: 900px) {
  .agents-page {
    padding: var(--sp-16) var(--sp-12);
  }
  .card-head {
    flex-wrap: wrap;
    padding: var(--sp-12) var(--sp-16);
  }
  .card-body {
    flex-direction: column;
  }
  .nav {
    width: auto;
    flex-direction: row;
    gap: var(--sp-4);
    padding: var(--sp-8) var(--sp-16);
    overflow-x: auto;
    border-bottom: 1px solid var(--border-subtle);
  }
  .nav-item {
    min-height: 40px;
    flex: none;
  }
  .nav-text {
    flex-direction: row;
    align-items: baseline;
    gap: var(--sp-6);
  }
  .nav-mode {
    display: none;
  }
  .panel {
    padding: var(--sp-12) var(--sp-16) var(--sp-16);
  }
  .tags {
    flex-wrap: wrap;
  }
  .tabs-note {
    display: none;
  }
}

/* ---- 列表 + 弹层（版式对齐 Event Bus 页） ---- */
.card-body.list {
  display: block;
  padding-top: var(--sp-8);
}
.agent-row {
  display: grid;
  grid-template-columns: minmax(240px, 1fr) minmax(0, 1.5fr);
  gap: var(--sp-16);
  align-items: center;
  padding: var(--sp-12) 0;
  border-bottom: 1px solid var(--border-subtle);
}
.agent-row:last-child {
  border-bottom: none;
}
.agent-row .name-line {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
}
.agent-row .order {
  color: var(--text-secondary);
  font-size: var(--fs-aux);
}
.agent-row .label {
  font-size: var(--fs-body);
  font-weight: 600;
}
.agent-row .mode {
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}
.agent-row .state {
  width: 7px;
  height: 7px;
  border-radius: 50%;
}
.agent-row .state[data-level="warn"] {
  background: #d99a2b;
}
.agent-row .state[data-level="error"] {
  background: var(--danger);
}
.agent-row .summary {
  margin: var(--sp-4) 0 0;
}
.queues {
  display: grid;
  grid-template-columns: 1fr 1fr;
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
  width: 100%;
  max-width: 980px;
  max-height: calc(100vh - 64px);
  overflow: auto;
  background: var(--bg);
  border-radius: 20px;
  box-shadow: 0 24px 64px rgba(0, 0, 0, 0.22), 0 2px 8px rgba(0, 0, 0, 0.08);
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
.dlg-card .panel {
  border: none;
  box-shadow: none;
  border-radius: 0;
  background: transparent;
}
.dlg-card .x {
  border: none;
  background: transparent;
  font-size: 22px;
  line-height: 1;
  color: var(--text-secondary);
  cursor: pointer;
  padding: var(--sp-2) var(--sp-8);
  border-radius: var(--r-btn);
  vertical-align: middle;
  margin-left: var(--sp-8);
}
.dlg-card .x:hover {
  background: var(--elev-selected);
  color: var(--text);
}
</style>
