<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { ApiError, api } from "../api/client";
import type {
  BusAgentDto,
  BusChangesResponse,
  BusQueuesResponse,
  BusTopologyResponse,
} from "../api/types";
import { clearAllDrafts, fmtMs, readDrafts, type BusDrafts } from "../utils/busDrafts";
import BusQueueDialog from "../components/BusQueueDialog.vue";
import EmptyState from "../components/ui/EmptyState.vue";
import PageHeader from "../components/ui/PageHeader.vue";
import PageLayout from "../components/ui/PageLayout.vue";
import SectionHeader from "../components/ui/SectionHeader.vue";

/**
 * Event Bus：Agent 队列列表。
 *
 * 一行 = 一个 mode 进程（拆分后 12 个），每行两条可点击的队列——
 * 命令队列 q.agent.<mode_key>（编排层 → agent）与回程队列 q.reply.<mode_key>
 * （agent → 编排层）。点任何一条弹出层：看双队列实时态与最近消息、编辑运行参数
 * （prefetch / 队列 TTL / 死信指向）、下发 PUT /api/bus/agents/<mode_key>。
 *
 * 数据全部来自后端（都已实现）：
 *   GET /api/bus/topology  12 行配置 + broker 实时态
 *   GET /api/bus/queues    broker 身份 + 该有/遗留计数（页顶自证横幅）
 *   GET /api/bus/queues/{q}/peek  弹层里的最近消息
 *   PUT /api/bus/agents/{key}     弹层里的下发
 *   GET /api/bus/changes          页底改动台账
 * broker 不可达时后端 502/503 → 页面显示错误横幅，不再退回本机镜像。
 */

const live = ref<BusTopologyResponse | null>(null);
const queues = ref<BusQueuesResponse | null>(null);
const queuesError = ref("");
const loading = ref(true);
const liveError = ref("");
const changes = ref<BusChangesResponse | null>(null);
const drafts = ref<BusDrafts>(readDrafts());
const dlg = ref<{ modeKey: string; focus: "cmd" | "reply" } | null>(null);

async function load() {
  loading.value = true;
  liveError.value = "";
  try {
    live.value = await api.busTopology();
  } catch (e) {
    liveError.value =
      e instanceof ApiError ? `GET /api/bus/topology → HTTP ${e.status}：${e.message}` : String(e);
  } finally {
    loading.value = false;
  }
  api
    .busChanges(20)
    .then((r) => (changes.value = r))
    .catch(() => (changes.value = null));
  // 自证横幅：读的是哪个 broker、该有多少条队列。失败只降级这一条横幅，不影响列表。
  api
    .busQueues()
    .then((r) => {
      queues.value = r;
      queuesError.value = "";
    })
    .catch((e) => {
      queues.value = null;
      queuesError.value =
        e instanceof ApiError ? `GET /api/bus/queues → HTTP ${e.status}` : String(e);
    });
}
onMounted(load);

/** 按 stage 分组（保持 topology 返回的流水线顺序） */
const groups = computed(() => {
  const out: { stage: string; rows: BusAgentDto[] }[] = [];
  for (const r of live.value?.agents ?? []) {
    const g = out.find((x) => x.stage === r.stage);
    if (g) g.rows.push(r);
    else out.push({ stage: r.stage, rows: [r] });
  }
  return out;
});

const dlgRow = computed(
  () => live.value?.agents.find((a) => a.mode_key === dlg.value?.modeKey) ?? null,
);

const draftCount = computed(() => Object.keys(drafts.value).length);

/** 台账里各类队列该有几条（缺了这条就退回「共 N 条」的粗口径） */
const EXPECTED_BY_CATEGORY: Record<string, number> = {
  agent_cmd: 12,
  agent_reply: 12,
  dlq: 1,
  audit: 2,
};
const brokerIdText = computed(() => {
  const b = queues.value?.broker;
  if (!b) return "";
  const bits = [b.node || "节点名未知"];
  if (b.identity_source === "cluster_name") bits.push("（按集群名识别）");
  if (b.rabbitmq_version) bits.push(`RabbitMQ ${b.rabbitmq_version}`);
  if (b.mgmt_url) bits.push(b.mgmt_url);
  if (b.account) bits.push(`账号 ${b.account}`);
  return bits.join(" · ");
});
const brokerWarn = computed(() => {
  const b = queues.value?.broker;
  return b && b.same_host_as_amqp === false ? "⚠ 管理口与 AMQP 不同主机" : "";
});
const queueCountText = computed(() => {
  const c = queues.value?.counts;
  if (!c) return queues.value ? `共 ${queues.value.items.length} 条` : "";
  return `队列 ${c.expected}/${c.expected_total ?? EXPECTED_BY_CATEGORY.agent_cmd * 2} 该有 · 共 ${c.total} 条`;
});
const staleText = computed(() => {
  const c = queues.value?.counts;
  if (!c?.unexpected?.length) return "";
  return `遗留 ${c.unexpected.length} 条：${c.unexpected.join("、")}`;
});

function openDlg(row: BusAgentDto, focus: "cmd" | "reply") {
  dlg.value = { modeKey: row.mode_key, focus };
}
function onDraftChanged() {
  drafts.value = readDrafts();
}
function dropAllDrafts() {
  clearAllDrafts();
  drafts.value = {};
}

function stateOf(row: BusAgentDto): { label: string; cls: string } {
  if (row.consumers && row.consumers > 0) return { label: "在消费", cls: "ok" };
  if (row.queue_exists === false) return { label: "队列缺失", cls: "bad" };
  return { label: "无消费者", cls: "dim" };
}

function fmtTime(iso?: string) {
  if (!iso) return "-";
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? iso : d.toLocaleString("zh-CN", { hour12: false });
}
</script>

<template>
  <PageLayout type="B">
    <template #head>
      <PageHeader
        title="Event Bus"
        subtitle="Agent 队列列表：每个 agent 进程一对队列（收命令 / 回结果），点队列弹出层配置"
      />
    </template>

    <div v-if="liveError" class="banner err-banner">
      <span>{{ liveError }}</span>
      <button class="btn-mini" type="button" @click="load">重试</button>
    </div>

    <div v-if="loading && !live" class="aux loading-line">读取拓扑中…</div>

    <template v-else-if="live">
      <!-- 概览条 -->
      <div class="overview">
        <span class="ov"><i>vhost</i><b class="mono">{{ live.vhost }}</b></span>
        <span class="ov"><i>mode 进程</i><b class="tnum">{{ live.agents.length }}</b></span>
        <span class="ov">
          <i>信封 TTL（只读）</i><b class="tnum">{{ fmtMs(live.envelope_ttl_ms ?? 0) }}</b>
        </span>
        <span v-if="live.queues_missing?.length" class="ov miss">
          <i>broker 上缺失</i><b>{{ live.queues_missing.join("、") }}</b>
        </span>
        <span v-if="draftCount" class="ov draft">
          <i>本机草稿</i><b>{{ draftCount }} 个 mode</b>
          <button class="btn-mini" type="button" @click="dropAllDrafts">清空</button>
        </span>
        <button class="btn-mini refresh" type="button" @click="load">刷新</button>
      </div>
      <p v-if="live.source" class="source aux">{{ live.source }}</p>

      <!-- broker 自证横幅：数字对不上时先看这里——两台机器读数不同，多半是读的根本不是同一个 broker -->
      <div v-if="queues?.broker" class="broker-banner">
        <span class="mono">{{ brokerIdText }}</span>
        <span class="tnum">{{ queueCountText }}</span>
        <span v-if="queues.counts?.missing?.length" class="miss">
          缺失：{{ queues.counts.missing.join("、") }}
        </span>
        <span v-else-if="staleText" class="stale" :title="staleText">
          {{ staleText.split("：")[0] }}（旧进程残留，跑 tools/migrate_bus_to_modes.py --apply 清）
        </span>
        <span v-if="brokerWarn" class="warn">{{ brokerWarn }}</span>
      </div>
      <p v-else-if="queuesError" class="source aux dim">{{ queuesError }}（自证横幅不可用，列表仍来自 topology）</p>

      <!-- Agent 队列列表 -->
      <section class="block">
        <SectionHeader title="Agent 队列" :count="live.agents.length" />
        <div v-for="g in groups" :key="g.stage" class="stage-group">
          <div class="stage-head">
            <span class="stage-name mono">{{ g.stage }}</span>
            <span class="aux">{{ g.rows.length }} 个 mode</span>
          </div>
          <div v-for="row in g.rows" :key="row.mode_key" class="agent-row">
            <div class="who">
              <div class="name-line">
                <span class="mode mono">{{ row.mode_key }}</span>
                <span v-if="drafts[row.mode_key]" class="dot" title="有未下发的草稿"></span>
                <span class="state" :class="stateOf(row).cls">{{ stateOf(row).label }}</span>
              </div>
              <div class="aux meta-line">
                账号 <code class="mono">{{ row.account }}</code> · :{{ row.http_port ?? "-" }} ·
                队列TTL {{ fmtMs(drafts[row.mode_key]?.message_ttl_ms ?? row.message_ttl_ms) }} ·
                预取 {{ drafts[row.mode_key]?.prefetch ?? row.prefetch }}
              </div>
            </div>
            <div class="queues">
              <button class="qbtn" type="button" @click="openDlg(row, 'cmd')">
                <span class="qside">命令队列 · 收</span>
                <span class="qname mono">{{ row.cmd_queue || row.queue }}</span>
                <span class="qstat tnum">
                  积压 {{ row.messages ?? 0 }} · 消费者 {{ row.consumers ?? 0 }}
                  <em v-if="row.queue_exists === false" class="miss">不存在</em>
                </span>
              </button>
              <button class="qbtn" type="button" @click="openDlg(row, 'reply')">
                <span class="qside">回程队列 · 发</span>
                <span class="qname mono">{{ row.reply_queue }}</span>
                <span class="qstat tnum">
                  积压 {{ row.reply_messages ?? 0 }} · 消费者 {{ row.reply_consumers ?? 0 }}
                  <em v-if="row.reply_queue_exists === false" class="miss">不存在</em>
                </span>
              </button>
            </div>
          </div>
        </div>
      </section>

      <!-- 交换机与共享队列（只读） -->
      <section class="block">
        <SectionHeader title="交换机与共享队列（只读）" />
        <table class="spec-table">
          <thead>
            <tr><th>交换机</th><th>类型</th><th>谁能写</th><th>谁在消费</th></tr>
          </thead>
          <tbody>
            <tr v-for="ex in live.exchanges" :key="ex.name">
              <td class="mono">{{ ex.name }}</td>
              <td>{{ ex.type }}</td>
              <td class="aux">{{ ex.writers }}</td>
              <td class="aux">{{ ex.consumed_by }}</td>
            </tr>
          </tbody>
        </table>
        <table class="spec-table shared">
          <thead>
            <tr><th>共享队列</th><th>绑到</th><th>绑定键</th><th>TTL</th><th>长度上限</th></tr>
          </thead>
          <tbody>
            <tr v-for="q in live.shared_queues" :key="q.name">
              <td class="mono">{{ q.name }}</td>
              <td class="mono">{{ q.bound_to }}</td>
              <td class="mono">{{ q.binding_key }}</td>
              <td class="tnum">{{ q.ttl_ms == null ? "不限" : fmtMs(q.ttl_ms) }}</td>
              <td class="tnum">{{ q.max_length ?? "不限" }}</td>
            </tr>
          </tbody>
        </table>
      </section>

      <!-- 改动台账 -->
      <section class="block">
        <SectionHeader title="改动台账" :count="changes?.items.length" />
        <p v-if="!changes" class="aux">台账不可用（GET /api/bus/changes 没读到）。</p>
        <p v-else-if="changes.storage !== 'bus_config_changes'" class="aux">{{ changes.note }}</p>
        <EmptyState v-else-if="!changes.items.length" title="还没有下发过任何改动。" />
        <table v-else class="spec-table changes">
          <thead>
            <tr><th>时间</th><th>对象</th><th>字段</th><th>生效方式</th><th>备注</th></tr>
          </thead>
          <tbody>
            <tr v-for="(c, i) in changes.items" :key="c.id ?? i">
              <td class="tnum">{{ fmtTime(c.created_at) }}</td>
              <td class="mono">{{ c.stage }}</td>
              <td class="aux">{{ Array.isArray(c.changed) ? c.changed.join(" / ") : c.changed ?? "-" }}</td>
              <td>{{ c.applied ?? "-" }}</td>
              <td class="aux note-cell">{{ c.note ?? "-" }}</td>
            </tr>
          </tbody>
        </table>
      </section>
    </template>

    <EmptyState v-else title="读不到拓扑" hint="检查 orchestrator 与 RabbitMQ 管理口是否在运行。" />

    <BusQueueDialog
      v-if="dlg && dlgRow"
      :row="dlgRow"
      :focus="dlg.focus"
      @close="dlg = null"
      @changed="onDraftChanged"
    />
  </PageLayout>
</template>

<style scoped>
.banner {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-16);
  padding: var(--sp-12) var(--sp-16);
  border-radius: var(--r-tile);
  font-size: var(--fs-aux);
  margin-bottom: var(--sp-16);
}
.err-banner {
  background: rgba(220, 76, 76, 0.08);
  color: var(--danger);
  border: 1px solid rgba(220, 76, 76, 0.25);
}
.broker-banner {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: var(--sp-16);
  margin-top: var(--sp-8);
  padding: var(--sp-8) var(--sp-16);
  border: 1px dashed var(--border-subtle);
  border-radius: var(--r-tile);
  font-size: var(--fs-aux);
  color: var(--text-secondary, inherit);
}
.broker-banner .miss {
  color: var(--danger);
}
.broker-banner .stale {
  color: var(--warn, #b58a2e);
  max-width: 46ch;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.broker-banner .warn {
  color: var(--danger);
}
.broker-banner .dim {
  color: var(--text-tertiary, inherit);
}
.loading-line {
  padding: var(--sp-24) 0;
}
.overview {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-20);
  padding: var(--sp-12) var(--sp-16);
  border: 1px solid var(--border-subtle);
  border-radius: var(--r-tile);
  background: var(--elev-card);
  font-size: var(--fs-aux);
}
.ov {
  display: flex;
  align-items: baseline;
  gap: var(--sp-8);
}
.ov i {
  font-style: normal;
  color: var(--text-secondary);
}
.ov b {
  font-weight: 600;
}
.ov.miss b {
  color: var(--danger);
}
.ov.draft b {
  color: var(--accent-strong);
}
.refresh {
  margin-left: auto;
}
.btn-mini {
  border: 1px solid var(--border);
  background: transparent;
  border-radius: var(--r-btn);
  padding: 2px var(--sp-10);
  font-size: var(--fs-min);
  color: var(--text);
  cursor: pointer;
}
.btn-mini:hover {
  border-color: var(--accent);
  color: var(--accent);
}
.source {
  margin: var(--sp-8) 0 0;
  word-break: break-all;
}
.block {
  margin-top: var(--sp-28);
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
  grid-template-columns: minmax(240px, 1fr) minmax(0, 1.6fr);
  gap: var(--sp-16);
  align-items: center;
  padding: var(--sp-12) 0;
  border-bottom: 1px solid var(--border-subtle);
}
.agent-row:hover {
  background: var(--surface-subtle);
}
.who .name-line {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
}
.mode {
  font-size: var(--fs-body);
  font-weight: 600;
}
.dot {
  width: 7px;
  height: 7px;
  border-radius: 50%;
  background: var(--accent);
}
.state {
  font-size: var(--fs-min);
  padding: 1px var(--sp-8);
  border-radius: var(--r-pill);
}
.state.ok {
  color: var(--accent-strong);
  background: var(--accent-bg);
}
.state.bad {
  color: var(--danger);
  background: rgba(220, 76, 76, 0.08);
}
.state.dim {
  color: var(--text-secondary);
  background: var(--elev-selected);
}
.meta-line {
  margin-top: var(--sp-4);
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
.qside {
  font-size: var(--fs-min);
  color: var(--text-secondary);
}
.qname {
  font-size: var(--fs-aux);
  word-break: break-all;
}
.qstat {
  font-size: var(--fs-min);
  color: var(--text-secondary);
}
.qstat .miss {
  font-style: normal;
  color: var(--danger);
  margin-left: var(--sp-6, 6px);
}
.spec-table {
  width: 100%;
  border-collapse: collapse;
  font-size: var(--fs-aux);
  margin-top: var(--sp-8);
}
.spec-table th {
  text-align: left;
  color: var(--text-secondary);
  font-weight: 500;
  padding: var(--sp-6, 6px) var(--sp-12) var(--sp-6, 6px) 0;
  border-bottom: 1px solid var(--border);
}
.spec-table td {
  padding: var(--sp-6, 6px) var(--sp-12) var(--sp-6, 6px) 0;
  border-bottom: 1px solid var(--border-subtle);
  word-break: break-all;
}
.spec-table.shared,
.spec-table.changes {
  margin-top: var(--sp-20);
}
.note-cell {
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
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
