<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useMessage } from "naive-ui";
import { ApiError, api } from "../api/client";
import type { BusAgentDto, BusTopologyResponse, BusUpdateRequest, BusUpdateResult } from "../api/types";
import {
  BUS_AGENTS,
  BUS_EXCHANGES,
  BUS_SHARED_QUEUES,
  BUS_SOURCE_NOTE,
  BUS_VHOST,
  ENVELOPE_TTL_MS,
  accountPermissions,
  type BusAgent,
  type BusExchange,
  type BusSharedQueue,
} from "../data/bus-topology";
import {
  APPLY_NOTES,
  BUS_FIELDS,
  clearDrafts,
  diffAgainst,
  findCrossIssues,
  fmtMs,
  readDrafts,
  resetDraft,
  saveDraft,
  validateBusConfig,
  type BusEditableField,
  type FieldDef,
} from "../utils/busConfig";
import EmptyState from "../components/ui/EmptyState.vue";
import Icon from "../components/ui/Icon.vue";
import ListItem from "../components/ui/ListItem.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";
import StatusTag from "../components/ui/StatusTag.vue";

/**
 * Event Bus 配置页：每个 agent 对接消息队列的参数——队列名、绑定键、并发度、队列 TTL、
 * 死信交换机与路由键、broker 账号。
 *
 * 现状（页面上写着，不装）：
 *   - 读：`GET /api/bus/topology` **后端还没实现**，现在必然 404 → 本页退回 `src/data/bus-topology.ts`
 *     这份本机镜像（抄自 `common/bus.py` / `tools/setup_broker.py` / `scripts/run_local.sh`），
 *     并在每张卡上标来源。
 *   - 写：`PUT /api/bus/agents/{stage}` 同样未实现 → 「下发」必然 404，改动只存本机草稿，
 *     并把完整请求预览与 curl 给出来，接口补齐后本页一行都不用改。
 *   契约与生效条件见 web-ui/docs/event-bus-api.md，缺口记在 docs/backend-api-gaps.md §12。
 */

const live = ref<BusTopologyResponse | null>(null);
const connected = ref(false);
const liveError = ref("");
const drafts = ref<Record<string, Partial<BusAgent>>>(readDrafts());
const activeStage = ref("monitor");
const skipLocalCheck = ref(false);
const saving = ref(false);
const result = ref<BusUpdateResult | null>(null);
const outcome = ref<{ value: string; label: string; detail: string } | null>(null);

const message = useMessage();

function fromDto(d: BusAgentDto, base: BusAgent): BusAgent {
  return {
    stage: d.stage,
    label: base.label,
    queue: d.queue,
    exchange: d.exchange,
    bindingKey: d.binding_key,
    prefetch: d.prefetch,
    messageTtlMs: d.message_ttl_ms,
    dlqExchange: d.dlq_exchange,
    dlqBindingKey: d.dlq_binding_key,
    account: d.account,
    httpPort: d.http_port ?? base.httpPort,
    modes: d.modes ?? base.modes,
  };
}

/** 基准值：后端有现值就用后端的，没有就用本机镜像 */
const baseAgents = computed<BusAgent[]>(() =>
  live.value
    ? live.value.agents.map(
        (d) => fromDto(d, BUS_AGENTS.find((a) => a.stage === d.stage) ?? BUS_AGENTS[0]),
      )
    : BUS_AGENTS,
);

const rows = computed(
  () =>
    baseAgents.value.map((base, i) => {
      const cfg: BusAgent = { ...base, ...drafts.value[base.stage] };
      return { index: i + 1, base, cfg, diff: diffAgainst(cfg, base) };
    }),
);

const current = computed(
  () => rows.value.find((r) => r.cfg.stage === activeStage.value) ?? rows.value[0],
);

const exchanges = computed<BusExchange[]>(() => {
  if (!live.value) return BUS_EXCHANGES;
  return live.value.exchanges.map((e) => ({
    name: e.name,
    type: e.type as BusExchange["type"],
    writers: e.writers,
    consumedBy: e.consumed_by,
  }));
});

const sharedQueues = computed<BusSharedQueue[]>(() => {
  if (!live.value) return BUS_SHARED_QUEUES;
  return live.value.shared_queues.map((q) => ({
    name: q.name,
    boundTo: q.bound_to,
    bindingKey: q.binding_key,
    ttlMs: q.ttl_ms,
    maxLength: q.max_length,
    note: "",
  }));
});

const perms = computed(() => accountPermissions(current.value?.cfg.stage ?? "monitor"));
const issues = computed(() => (current.value ? validateBusConfig(current.value.cfg) : []));
const hardIssues = computed(() => issues.value.filter((i) => i.level === "error"));
const softIssues = computed(() => issues.value.filter((i) => i.level === "warn"));
const crossIssues = computed(() => findCrossIssues(rows.value.map((r) => r.cfg)));
const editedRows = computed(() => rows.value.filter((r) => r.diff.length));

const sourceNote = computed(() =>
  connected.value ? "来源：后端下发的现值（GET /api/bus/topology）" : `来源：本机镜像（${BUS_SOURCE_NOTE}）`,
);

async function load() {
  try {
    const res = await api.busTopology();
    live.value = res;
    connected.value = true;
    liveError.value = "";
  } catch (e) {
    connected.value = false;
    liveError.value =
      e instanceof ApiError
        ? `GET /api/bus/topology → HTTP ${e.status}`
        : e instanceof Error
          ? e.message
          : String(e);
  }
}
onMounted(load);

function pick(stage: string) {
  if (stage === activeStage.value) return;
  activeStage.value = stage;
  result.value = null;
  outcome.value = null;
}

function isChanged(field: BusEditableField): boolean {
  const row = current.value;
  return !!row && row.cfg[field] !== row.base[field];
}

function onField(f: FieldDef, ev: Event) {
  const row = current.value;
  if (!row) return;
  const raw = (ev.target as HTMLInputElement).value;
  const patch: Partial<BusAgent> = {};
  (patch as Record<string, unknown>)[f.field] = f.kind === "number" ? Number(raw) : raw;
  saveDraft(row.cfg.stage, patch);
  drafts.value = readDrafts();
}

function resetOne() {
  const row = current.value;
  if (!row) return;
  resetDraft(row.cfg.stage);
  drafts.value = readDrafts();
  result.value = null;
  outcome.value = null;
  message.info(`已把 ${row.cfg.stage} 恢复成仓库默认值`);
}

function resetAll() {
  clearDrafts();
  drafts.value = {};
  result.value = null;
  outcome.value = null;
  message.info("已清空全部本机草稿");
}

const endpoint = computed(() => `/api/bus/agents/${current.value?.cfg.stage ?? ""}`);

const body = computed<BusUpdateRequest>(() => {
  const c = current.value?.cfg;
  return {
    queue: c?.queue ?? "",
    exchange: c?.exchange ?? "",
    binding_key: c?.bindingKey ?? "",
    prefetch: Number(c?.prefetch ?? 1),
    message_ttl_ms: Number(c?.messageTtlMs ?? 0),
    dlq_exchange: c?.dlqExchange ?? "",
    dlq_binding_key: c?.dlqBindingKey ?? "",
    account: c?.account ?? "",
    note: c ? `${c.stage}：本机 Event Bus 配置页下发` : undefined,
  };
});

const requestPreview = computed(() => `PUT ${endpoint.value}\n${JSON.stringify(body.value, null, 2)}`);

const curlPreview = computed(
  () =>
    `curl -X PUT 'http://127.0.0.1:8080${endpoint.value}' \\\n` +
    `  -H 'content-type: application/json' \\\n` +
    `  -d '${JSON.stringify(body.value)}'`,
);

async function save() {
  const row = current.value;
  if (!row) return;
  if (hardIssues.value.length && !skipLocalCheck.value) {
    outcome.value = {
      value: "blocked",
      label: "本机校验没过，没有发出请求",
      detail: `${hardIssues.value.length} 个错误。想演练服务端拒绝，打开「跳过本机校验」再下发。`,
    };
    return;
  }
  saving.value = true;
  result.value = null;
  try {
    const r = await api.busUpdate(row.cfg.stage, body.value);
    result.value = r;
    outcome.value = r.requires_queue_recreate
      ? {
          value: "pending",
          label: "已下发，但要先重建队列才生效",
          detail: `改动 ${r.changed.join(" / ") || "无"}。RabbitMQ 队列参数不可变，删旧队列前 agent 仍按旧参数跑。`,
        }
      : {
          value: "ok",
          label: r.restart_required ? "已下发，重启该 agent 后生效" : "已下发并生效",
          detail: `改动 ${r.changed.join(" / ") || "无"}${r.broker_error ? ` · broker: ${r.broker_error}` : ""}`,
        };
  } catch (e) {
    if (e instanceof ApiError && (e.status === 404 || e.status === 405)) {
      outcome.value = {
        value: "pending",
        label: "接口未接入（404）",
        detail: `${endpoint.value} 还不存在；改动已存本机草稿，契约见 web-ui/docs/event-bus-api.md`,
      };
    } else if (e instanceof ApiError && (e.status === 400 || e.status === 422)) {
      outcome.value = { value: "blocked", label: "服务端拒绝", detail: e.message };
    } else {
      outcome.value = {
        value: "failed",
        label: "下发失败",
        detail: e instanceof Error ? e.message : String(e),
      };
    }
  } finally {
    saving.value = false;
  }
}

async function copy(text: string, okMsg: string) {
  try {
    await navigator.clipboard.writeText(text);
    message.success(okMsg);
  } catch {
    message.warning("浏览器拒绝写剪贴板，请手动选中复制");
  }
}

const setupDryRun =
  "python -m iqe_orchestrator.tools.setup_broker --dry-run";
const setupVerify = "python -m iqe_orchestrator.tools.setup_broker --verify";
</script>

<template>
  <PageLayout type="B">
    <template #head>
      <PageHeader
        title="Event Bus"
        subtitle="每个 agent 对接消息队列的配置：队列、绑定键、并发度、队列 TTL、死信与账号"
        hint="读接口与写接口都还没实现：现在展示的是仓库现有配置的本机镜像，改动只存本机草稿。"
      />
    </template>

    <div class="bus">
      <!-- 左：8 个 agent 的队列 -->
      <section class="picker">
        <SectionHeader title="Agent 队列" :count="rows.length" />
        <div class="list agents">
          <ListItem
            v-for="r in rows"
            :key="r.cfg.stage"
            :tile-text="String(r.index)"
            :title="`${r.cfg.label} · ${r.cfg.stage}`"
            :description="`${r.cfg.queue} · prefetch ${r.cfg.prefetch} · ${r.cfg.bindingKey}`"
            interactive
            :data-active="r.cfg.stage === current?.cfg.stage"
            @click="pick(r.cfg.stage)"
          >
            <template #control>
              <span v-if="r.diff.length" class="pill">本机已改 {{ r.diff.length }}</span>
              <span v-else class="pill" data-disabled="true">仓库默认</span>
            </template>
          </ListItem>
        </div>

        <SectionHeader title="跨 agent 冲突" :count="crossIssues.length" />
        <div v-if="crossIssues.length" class="check">
          <div v-for="i in crossIssues" :key="`${i.field}-${i.message}`" class="issue" :data-level="i.level">
            <code class="mono">{{ i.field }}</code>
            <span>{{ i.message }}</span>
          </div>
        </div>
        <p v-else class="aux">8 条队列与 8 个账号互不重复，星型拓扑没有被打破。</p>
      </section>

      <!-- 右：编辑 / 校验 / 下发 -->
      <section class="workbench">
        <div class="card">
          <div class="card-head">
            <div class="card-title">
              <span class="t18">{{ current?.cfg.label ?? "—" }}</span>
              <code class="mono t14">{{ current?.cfg.stage ?? "—" }}</code>
            </div>
            <div class="card-actions">
              <button
                type="button"
                class="chip"
                :aria-pressed="skipLocalCheck"
                @click="skipLocalCheck = !skipLocalCheck"
              >
                跳过本机校验
              </button>
              <button type="button" class="btn-secondary" :disabled="!current?.diff.length" @click="resetOne">
                恢复默认
              </button>
            </div>
          </div>

          <p class="lead">
            现在编辑的是{{ current?.diff.length ? "本机改过的值" : "仓库现有配置" }}；改动自动存在这台机器的
            localStorage 里，刷新不丢，但只有接口补齐才会真的写进 broker。
          </p>

          <p class="src">
            {{ sourceNote }}
            <template v-if="!connected">（{{ liveError || "未发起" }}）</template>
          </p>

          <div class="fields">
            <label v-for="f in BUS_FIELDS" :key="f.field" class="field" :data-changed="isChanged(f.field)">
              <span class="f-label">
                {{ f.label }}
                <span v-if="isChanged(f.field)" class="f-mark">已改</span>
              </span>
              <input
                class="input"
                :class="f.kind === 'text' ? 'mono' : 'tnum'"
                :type="f.kind === 'number' ? 'number' : 'text'"
                :min="f.kind === 'number' ? 1 : undefined"
                spellcheck="false"
                :value="String(current?.cfg[f.field] ?? '')"
                :aria-label="f.label"
                @input="onField(f, $event)"
              />
              <span class="f-hint">{{ f.hint }}</span>
            </label>
          </div>

          <div class="check">
            <div v-for="i in issues" :key="`${i.field}-${i.message}`" class="issue" :data-level="i.level">
              <code class="mono">{{ i.field }}</code>
              <span>{{ i.message }}</span>
            </div>
            <span v-if="!issues.length" class="aux">本机校验：队列、绑定键、并发度、死信与账号权限互相对得上。</span>
          </div>

          <div class="save-row">
            <button type="button" class="btn-primary" :disabled="saving || !current" @click="save">
              <Icon name="send" :size="18" />
              {{ saving ? "下发中…" : `下发到 ${current?.cfg.stage ?? ""}` }}
            </button>
            <span class="pill" data-disabled="true">下发接口未接入</span>
            <span v-if="softIssues.length" class="aux">{{ softIssues.length }} 个告警，能下发但值得看一眼</span>
          </div>

          <div class="kv readonly">
            <div class="kv-row">
              <span class="k">AMQP_URL 模板</span>
              <span class="v mono">amqp://{{ current?.cfg.account }}:&lt;口令&gt;@&lt;broker&gt;:5672/{{ BUS_VHOST }}</span>
            </div>
            <div class="kv-row">
              <span class="k">该 agent 的模式</span>
              <span class="v mono">{{ current?.cfg.modes.join(" · ") }}</span>
            </div>
            <div class="kv-row">
              <span class="k">账号 configure 权限</span>
              <span class="v mono">{{ perms.configure }}</span>
            </div>
            <div class="kv-row">
              <span class="k">账号 write 权限</span>
              <span class="v mono">{{ perms.write }}</span>
            </div>
            <div class="kv-row">
              <span class="k">账号 read 权限</span>
              <span class="v mono">{{ perms.read }}</span>
            </div>
            <div class="kv-row">
              <span class="k">HTTP 探活端口（只读）</span>
              <span class="v tnum">{{ current?.cfg.httpPort }}</span>
            </div>
            <div class="kv-row">
              <span class="k">信封 TTL（只读，与队列 TTL 无关）</span>
              <span class="v tnum">{{ ENVELOPE_TTL_MS }} 毫秒</span>
            </div>
          </div>
        </div>

        <div class="card">
          <SectionHeader title="与现有配置的差" :count="current?.diff.length ?? 0" />
          <div v-if="current?.diff.length" class="kv">
            <div v-for="d in current.diff" :key="d.field" class="kv-row">
              <span class="k">{{ d.label }}</span>
              <span class="v mono">{{ d.before }} → {{ d.after }}</span>
            </div>
          </div>
          <EmptyState
            v-else
            title="没有改动"
            hint="上面显示的就是仓库里现有的配置：队列、绑定键与并发度都取自 bus.py 的 AGENT_QUEUES。"
          />
        </div>

        <div class="card">
          <SectionHeader title="下发回执" />
          <div v-if="outcome" class="outcome">
            <StatusTag :value="outcome.value" :label="outcome.label" />
            <p class="detail">{{ outcome.detail }}</p>
            <div v-if="result" class="kv">
              <div class="kv-row">
                <span class="k">changed</span>
                <span class="v mono">{{ result.changed.join(" · ") || "无" }}</span>
              </div>
              <div class="kv-row">
                <span class="k">restart_required / recreate</span>
                <span class="v tnum">{{ result.restart_required }} / {{ result.requires_queue_recreate }}</span>
              </div>
            </div>
            <div v-if="result?.broker_error" class="reason mono">{{ result.broker_error }}</div>
          </div>
          <EmptyState v-else title="还没下发过" hint="改上面任意一项，再点「下发」。" />
        </div>

        <div class="card">
          <SectionHeader title="请求预览" />
          <p class="lead">接口补齐后本页照原样工作；现在可以把下面这份请求贴进终端，或者拿它去核对后端实现。</p>
          <pre class="pre mono">{{ requestPreview }}</pre>
          <div class="btn-row">
            <button type="button" class="btn-secondary" @click="copy(requestPreview, '已复制请求')">复制请求</button>
            <button type="button" class="btn-secondary" @click="copy(curlPreview, '已复制 curl')">复制 curl</button>
          </div>
          <details class="fold">
            <summary>改完怎么才真的生效（三类字段三种代价）</summary>
            <div class="fold-body">
              <div class="kv">
                <div v-for="n in APPLY_NOTES" :key="n.apply" class="kv-row">
                  <span class="k">
                    {{ n.apply === "reload" ? "绑定键 / 并发度" : n.apply === "redeclare" ? "队列名 / TTL / 死信参数" : "账号与权限" }}
                  </span>
                  <span class="v">{{ n.text }}</span>
                </div>
              </div>
              <p class="lead">
                本机现在就能跑的是这两条（走 broker 管理 API，口令在 deploy/secrets.env，页面发不出去，只能复制）：
              </p>
              <pre class="pre mono">{{ setupDryRun }}
{{ setupVerify }}</pre>
              <div class="btn-row">
                <button type="button" class="btn-secondary" @click="copy(setupDryRun, '已复制 dry-run 命令')">复制 dry-run</button>
                <button type="button" class="btn-secondary" @click="copy(setupVerify, '已复制 verify 命令')">复制 verify</button>
              </div>
            </div>
          </details>
        </div>

        <div class="card gap">
          <SectionHeader title="缺的接口（待补）" />
          <p class="lead">
            本页读写两条通道后端都还没实现。现在读到的每个字都来自本机镜像
            <code class="mono">src/data/bus-topology.ts</code>，本机草稿存在
            <code class="mono">localStorage["iqe.bus.config.v1"]</code>——两者都不等于 broker 现值。
          </p>
          <div class="kv">
            <div class="kv-row">
              <span class="k">读现值</span>
              <span class="v mono">GET /api/bus/topology —— 未实现（{{ liveError || "未发起" }}）</span>
            </div>
            <div class="kv-row">
              <span class="k">写配置</span>
              <span class="v mono">PUT /api/bus/agents/{stage} —— 未实现</span>
            </div>
            <div class="kv-row">
              <span class="k">还想要</span>
              <span class="v mono">GET /api/bus/queues（队列深度 / 消费者数 / 未确认数）</span>
            </div>
          </div>
          <p class="lead">
            请求/响应形状、校验语义与生效条件写在
            <code class="mono">web-ui/docs/event-bus-api.md</code>，缺口同时记在
            <code class="mono">web-ui/docs/backend-api-gaps.md</code> §12。接口就绪后请给
            <code class="mono">tools/api_contract_check.py</code> 加断言，让 <code class="mono">make ui-check</code> 覆盖它。
          </p>
        </div>

        <div class="card">
          <SectionHeader title="本机草稿" :count="editedRows.length" />
          <div v-if="editedRows.length" class="kv">
            <div v-for="r in editedRows" :key="r.cfg.stage" class="kv-row">
              <span class="k">{{ r.cfg.label }} · {{ r.cfg.stage }}</span>
              <span class="v mono">{{ r.diff.map((d) => d.label).join(" / ") }}</span>
            </div>
          </div>
          <p v-else class="aux">没有任何 agent 被本机改过。</p>
          <div class="btn-row">
            <button type="button" class="btn-secondary" :disabled="!editedRows.length" @click="resetAll">清空全部草稿</button>
          </div>
        </div>
      </section>

      <!-- 跨两列：broker 侧只读拓扑 -->
      <section class="card span">
        <SectionHeader title="交换机与共享队列（只读）" />
        <p class="lead">
          星型拓扑的强约束写在 broker 权限上，不是代码约定：只有编排层（账号 <code class="mono">ci_orch</code>）
          能写 <code class="mono">ci.cmd</code>，agent 账号 <code class="mono">write</code> 只有
          <code class="mono">ci.result</code>，物理上无法命令别的 agent。vhost：<code class="mono">{{ BUS_VHOST }}</code>。
        </p>
        <table class="spec-table">
          <thead>
            <tr>
              <th>交换机</th>
              <th>类型</th>
              <th>谁能写</th>
              <th>谁在消费</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="e in exchanges" :key="e.name">
              <td class="mono">{{ e.name }}</td>
              <td>{{ e.type }}</td>
              <td>{{ e.writers }}</td>
              <td class="mono">{{ e.consumedBy }}</td>
            </tr>
          </tbody>
        </table>
        <table class="spec-table queues">
          <thead>
            <tr>
              <th>队列</th>
              <th>绑到</th>
              <th>绑定键</th>
              <th>TTL</th>
              <th>上限</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="q in sharedQueues" :key="q.name">
              <td class="mono">{{ q.name }}</td>
              <td class="mono">{{ q.boundTo }}</td>
              <td class="mono">{{ q.bindingKey }}</td>
              <td class="tnum">{{ q.ttlMs === null ? "不设" : fmtMs(q.ttlMs) }}</td>
              <td class="tnum">{{ q.maxLength === null ? "不设" : q.maxLength }}</td>
            </tr>
          </tbody>
        </table>
        <p class="aux">
          agent 队列（<code class="mono">q.agent.*</code>）的 TTL 统一
          {{ fmtMs(current?.cfg.messageTtlMs ?? 3_600_000) }}，死信走
          <code class="mono">ci.dlx</code> → <code class="mono">q.dlq</code>；运行状态页的 DLQ 表读的是库里的副本。
        </p>
      </section>
    </div>
  </PageLayout>
</template>

<style scoped>
.bus {
  display: grid;
  grid-template-columns: minmax(320px, 420px) minmax(0, 1fr);
  gap: var(--sp-32);
  align-items: start;
}
@media (max-width: 1180px) {
  .bus {
    grid-template-columns: minmax(0, 1fr);
  }
}

.picker {
  display: flex;
  flex-direction: column;
  gap: var(--sp-20);
}
.agents .list-item[data-active="true"] {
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
.span {
  grid-column: 1 / -1;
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
  flex-wrap: wrap;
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
.src {
  margin-top: var(--sp-12);
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}
.lead {
  margin-top: var(--sp-12);
  font-size: var(--fs-secondary);
  line-height: 1.7;
  color: var(--text-secondary);
}

/* 字段表单：每行 标签 + 输入 + 说明，输入沿用全局 .input（焦点环由全局 :focus-visible 给） */
.fields {
  margin-top: var(--sp-16);
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(280px, 1fr));
  gap: var(--sp-16) var(--sp-22);
}
.field {
  display: flex;
  flex-direction: column;
  gap: var(--sp-6);
  min-width: 0;
}
.f-label {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  font-size: var(--fs-secondary);
  font-weight: 600;
  color: var(--text);
}
.f-mark {
  font-size: var(--fs-min);
  font-weight: 500;
  color: var(--accent);
}
.field[data-changed="true"] .input {
  border-color: var(--accent);
}
.f-hint {
  font-size: var(--fs-aux);
  line-height: 1.6;
  color: var(--text-muted);
}

.check {
  margin-top: var(--sp-16);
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

.save-row {
  margin-top: var(--sp-20);
  display: flex;
  align-items: center;
  gap: var(--sp-16);
  flex-wrap: wrap;
}

.readonly {
  margin-top: var(--sp-20);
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
  margin-top: var(--sp-12);
}
.gap .lead {
  margin-top: var(--sp-12);
}

.queues {
  margin-top: var(--sp-20);
}
</style>
