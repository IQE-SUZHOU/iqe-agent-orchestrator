<script setup lang="ts">
import { computed, h, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  NAlert,
  NButton,
  NCard,
  NCollapse,
  NCollapseItem,
  NDataTable,
  NEl,
  NEmpty,
  NGrid,
  NGridItem,
  NSpace,
  NSpin,
  useDialog,
  useMessage,
  type DataTableColumns,
} from "naive-ui";
import { api } from "@/api/client";
import type { CaseDetail, EvidenceItem, StageRun } from "@/api/types";
import StatusTag from "@/components/StatusTag.vue";
import StepChain from "@/components/StepChain.vue";
import { fmtTime, outputSummary } from "@/utils/format";

const route = useRoute();
const router = useRouter();
const message = useMessage();
const dialog = useDialog();

const caseId = computed(() => String(route.params.id ?? ""));
const detail = ref<CaseDetail | null>(null);
const loading = ref(true);
const error = ref("");

async function load() {
  loading.value = true;
  try {
    detail.value = await api.caseDetail(caseId.value);
    error.value = "";
  } catch (e) {
    error.value = (e as Error).message;
  } finally {
    loading.value = false;
  }
}

function replay() {
  dialog.warning({
    title: "重跑此 Case",
    content: "将以当前封存计划重放该 Case（生成新一轮 attempt）。确认？",
    positiveText: "重跑",
    negativeText: "取消",
    onPositiveClick: async () => {
      try {
        const d = await api.replay(caseId.value);
        message.success(`replay gen=${d.gen ?? "?"}`);
        await load();
      } catch (e) {
        message.error(`replay 失败：${(e as Error).message}`);
      }
    },
  });
}

const traceCols: DataTableColumns<StageRun> = [
  {
    title: "Stage",
    key: "stage",
    render: (r) => [h("span", r.stage), r.scan_id ? h("div", { class: "muted small" }, "scan") : null],
  },
  { title: "Step", key: "step_id", render: (r) => h("span", { class: "small" }, r.step_id ?? "-") },
  { title: "Att", key: "attempt", width: 50 },
  { title: "状态", key: "status", render: (r) => h(StatusTag, { value: r.status }) },
  {
    title: "耗时",
    key: "latency_ms",
    render: (r) => h("span", { class: "small" }, r.latency_ms != null ? `${r.latency_ms} ms` : "-"),
  },
  {
    title: "关键输出",
    key: "output",
    render: (r) => {
      const s = outputSummary(r);
      return r.error
        ? h("span", { class: "small", style: "color:#e05c5c" }, s)
        : h("span", { class: "small" }, s);
    },
  },
];

function evidenceList(items: EvidenceItem[]) {
  return items.map((e) => ({
    title: `${e.stage} · ${e.kind}`,
    meta: `${e.uri ?? "-"} · ${fmtTime(e.created_at, "hms")}`,
    body: e.excerpt ?? "",
  }));
}

const evidenceCards = computed(() => evidenceList(detail.value?.evidence ?? []));

onMounted(load);
</script>

<template>
  <NSpin :show="loading">
    <NAlert v-if="error" type="error" :title="`Case ${caseId} 加载失败`">{{ error }}</NAlert>

    <template v-else-if="detail">
      <NCard size="small">
        <div class="head">
          <div>
            <b class="mono">{{ detail.case.case_id }}</b>
            <StatusTag :value="detail.case.signal" style="margin-left: 8px" />
            <StatusTag :value="detail.case.status" style="margin-left: 4px" />
            <StatusTag
              v-if="detail.case.progress?.review_loop_seq"
              value="closed_rejected"
              style="margin-left: 4px"
              :tooltip="`回炉 ${detail.case.progress.review_loop_seq} 轮`"
            />
            <div class="muted small">
              {{ detail.case.job }}<template v-if="detail.case.build"> #{{ detail.case.build }}</template>
              · 签名 {{ detail.case.signature ?? "-" }}
              <template v-if="detail.case.scenario_hint"> · Agent 剧本 {{ detail.case.scenario_hint }}</template>
            </div>
            <div v-if="detail.case.blocked_reason" class="small" style="color: #e05c5c">
              blocked：{{ detail.case.blocked_reason }}
            </div>
          </div>
          <NSpace>
            <NButton size="small" type="primary" @click="replay">重跑此 Case</NButton>
            <NButton
              size="small"
              tag="a"
              :href="api.planUrl(detail.case.case_id)"
              target="_blank"
            >
              下载 plan.yaml
            </NButton>
            <NButton size="small" @click="router.push('/')">返回</NButton>
          </NSpace>
        </div>
      </NCard>

      <h2>
        编排计划（{{ detail.case.progress?.plan_source ?? detail.case.plan_source ?? "未封存" }}
        <template v-if="detail.case.progress?.workflow_key">
          · workflow={{ detail.case.progress.workflow_key }}</template
        >
        <template v-if="detail.case.progress?.degraded"> · degraded 安全网</template>）
      </h2>
      <NCard size="small">
        <StepChain :progress="detail.case.progress" :steps="detail.plan?.steps ?? detail.plan?.plan?.steps" />
        <div v-if="detail.plan" class="muted small" style="margin-top: 8px">
          plan_id={{ detail.plan.plan_id }} · validator={{ detail.plan.validator ?? "-" }} ·
          sha256={{ (detail.plan.yaml_sha256 ?? "").slice(0, 12) }} · 文件 {{ detail.plan.file_path ?? "-" }}
        </div>
        <div v-if="detail.plan" class="muted small">
          rationale：{{ detail.plan.rationale ?? "-" }} · model={{ detail.plan.model ?? "-" }}
        </div>
      </NCard>

      <NGrid cols="1 m:2" :x-gap="14" :y-gap="14">
        <NGridItem>
          <h2>执行轨迹（stage_runs，同一 correlation_id）</h2>
          <NDataTable
            :columns="traceCols"
            :data="detail.trace"
            size="small"
            :row-key="(r: StageRun) => r.id ?? `${r.stage}-${r.step_id}-${r.attempt}`"
          />

          <h2>复核结论</h2>
          <NEmpty v-if="!detail.reviews.length" description="无复核记录" size="small" />
          <NCard
            v-for="(rv, i) in detail.reviews"
            :key="i"
            size="small"
            style="margin-bottom: 8px"
            title-prefix=""
            :title="`${rv.gate ?? '复核'} · ${rv.verdict}`"
          >
            <div class="muted small">
              {{ rv.reason_code ?? "-" }} · 回炉计数 {{ rv.loop_seq ?? 0 }}
            </div>
            <div v-if="rv.requested_info?.length" class="muted small">
              要求补充：{{ rv.requested_info.join("；") }}
            </div>
            <NSpace v-if="rv.checks?.length" :size="4" style="margin-top: 4px">
              <StatusTag
                v-for="c in rv.checks"
                :key="c.id"
                :value="c.pass ? 'done' : 'blocked'"
                :tooltip="`${c.id}.${c.name}`"
              >
                {{ c.id }}.{{ c.name }}
              </StatusTag>
            </NSpace>
          </NCard>

          <h2>修复 / 验证 / 回归</h2>
          <NEl
            v-if="!detail.remediations.length && !detail.verifications.length && !detail.regressions.length"
            class="muted small"
          >
            无修复/验证/回归记录
          </NEl>
          <NCard v-for="(fx, i) in detail.remediations" :key="`fx${i}`" size="small" style="margin-bottom: 8px">
            <b>4a 修复 · {{ fx.change_type }}</b>（{{ fx.risk }}）
            <div class="small">{{ fx.target }} · {{ fx.diff_summary }}</div>
            <div class="muted small">work_item={{ fx.work_item_key ?? "-" }} · fixed={{ fx.fixed }}</div>
          </NCard>
          <NCard v-for="(v, i) in detail.verifications" :key="`v${i}`" size="small" style="margin-bottom: 8px">
            <b>{{ v.mode === "verify" ? "5a 验证" : "4b 取证" }}</b>
            · reproducible={{ v.reproducible }}
            <template v-if="v.fix_verified !== null && v.fix_verified !== undefined">
              · fix_verified={{ v.fix_verified }}</template
            >
          </NCard>
          <NCard v-for="(g, i) in detail.regressions" :key="`g${i}`" size="small" style="margin-bottom: 8px">
            <b>{{ g.mode === "check" ? "5b 回归判定" : "6c 二分定位" }}</b>
            · is_regression={{ g.is_regression }} · guilty={{ g.guilty_commit ?? "-" }}
          </NCard>

          <h2>工单</h2>
          <NEl v-if="!detail.tickets.length" class="muted small">无工单</NEl>
          <NCard v-for="(tk, i) in detail.tickets" :key="`tk${i}`" size="small" style="margin-bottom: 8px">
            <b>{{ tk.external_key ?? "-" }}</b> · {{ tk.ticket_status }} · {{ tk.ticket_priority }} ·
            {{ tk.assignee_team }}
            <div class="muted small">
              {{ tk.backend }} · {{ tk.url ?? ""
              }}<template v-if="tk.duplicate_of"> · 重复于 {{ tk.duplicate_of }}</template>
            </div>
          </NCard>

          <h2>知识库回写</h2>
          <NEl v-if="!detail.kb_entries.length" class="muted small">未回写</NEl>
          <NCard v-for="(k, i) in detail.kb_entries" :key="`kb${i}`" size="small" style="margin-bottom: 8px">
            <b>{{ k.kind }} · {{ k.component }}</b>
            <div class="small">{{ k.summary }}</div>
            <div class="muted small">signature={{ k.signature ?? "-" }}</div>
          </NCard>
        </NGridItem>

        <NGridItem>
          <h2>证据链（{{ detail.evidence.length }} 条）</h2>
          <NEl v-if="!evidenceCards.length" class="muted small">无证据</NEl>
          <NCard
            v-for="(e, i) in evidenceCards"
            :key="i"
            size="small"
            style="margin-bottom: 8px"
            :title="e.title"
            title-style="font-size:13px"
          >
            <div class="muted small">{{ e.meta }}</div>
            <pre class="excerpt">{{ e.body }}</pre>
          </NCard>

          <NCollapse style="margin-top: 14px">
            <NCollapseItem title="计划原文（封存 YAML）" name="yaml">
              <pre>{{ detail.plan_yaml ?? "（无）" }}</pre>
            </NCollapseItem>
            <NCollapseItem title="Case 载荷（Monitor 观测）" name="payload">
              <pre>{{ JSON.stringify(detail.case.payload ?? {}, null, 1).slice(0, 2500) }}</pre>
            </NCollapseItem>
          </NCollapse>
        </NGridItem>
      </NGrid>
    </template>
  </NSpin>
</template>

<style scoped>
.head {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 12px;
  flex-wrap: wrap;
}
.mono {
  font-family: ui-monospace, Menlo, monospace;
}
.muted {
  color: #8ba0b0;
}
.small {
  font-size: 12.5px;
}
pre {
  background: #10161c;
  border: 1px solid #26313a;
  border-radius: 8px;
  padding: 10px;
  overflow: auto;
  font-size: 12.5px;
  white-space: pre-wrap;
  max-height: 420px;
}
pre.excerpt {
  max-height: 150px;
  margin: 6px 0 0;
}
</style>
