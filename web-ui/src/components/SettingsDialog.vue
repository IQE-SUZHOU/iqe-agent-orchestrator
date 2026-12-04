<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useMessage } from "naive-ui";
import Icon from "../components/ui/Icon.vue";
import SettingsRow from "../components/ui/SettingsRow.vue";
import SpecSwitch from "../components/ui/SpecSwitch.vue";
import StatusTag from "../components/ui/StatusTag.vue";
import { api } from "../api/client";
import { assistantEnabled, assistantError, assistantModel } from "../api/chat";
import type { AppConfig } from "../api/types";
import type { IconName } from "../components/icons";
import * as runtime from "../stores/runtime";
import { LANG_OPTIONS, lang, setLang, t } from "../i18n";
import { fmtTime } from "../utils/format";

/** 设置弹层（显示形态参考 DeepSeek Harness 的 Settings）：遮罩 + 居中圆角大卡，
 *  左侧分区导航、右侧「标签 / 说明 / 控件」行。× / 点遮罩 / ESC 都关闭。
 *  运行配置由环境变量决定，弹层只呈现快照，不改后端行为。 */
type SectionKey = "general" | "runtime" | "models" | "endpoints" | "about";
/** 「大屏」不是分区，是和「接口入口」同级的一项跳转，所以 key 单独允许。 */
type NavKey = SectionKey | "bigscreen";

/** 大屏 = 同源子路径 `/bigscreen3d/`（dev 由 vite 中间件直出，生产由 orchestrator 挂载），
 *  根路径与默认入口始终是 IQE；只有点这里才会跳过去。需要指向别处用 `VITE_BIGSCREEN_URL` 覆盖。 */
const BIGSCREEN_URL = String(import.meta.env.VITE_BIGSCREEN_URL ?? "").trim() || "/bigscreen3d/";

/** 聊天通道的状态读的是聊天页那次探测的结果（`probeAssistant()` 只在聊天页挂载时跑一次，
 *  这里不重复探测）：三种取值各有说法，"还没探过"不等于"未启用"。
 *  `degraded` 是有意的色调：助手不可用时页面真的退回本地演练，那是一种降级而不是错误。 */
const chatChannelState = computed(() =>
  assistantEnabled.value === true ? "ok" : assistantEnabled.value === false ? "degraded" : "pending",
);
const chatChannelLabel = computed(() => {
  if (assistantEnabled.value === true) return t("settings.chatChannelOn", { model: assistantModel.value ?? "" });
  if (assistantEnabled.value === false) return t("settings.chatChannelOff", { reason: assistantError.value ?? "" });
  return t("settings.chatChannelProbing");
});

/** 这里一律存键，不存文案：常量在模块顶层求值，直接调 t() 会导致切换语言后不跟着变。 */
const SECTIONS: { key: NavKey; labelKey: string; icon: IconName; href?: string }[] = [
  { key: "general", labelKey: "settings.section.general", icon: "settings" },
  { key: "runtime", labelKey: "settings.section.runtime", icon: "gauge" },
  { key: "models", labelKey: "settings.section.models", icon: "sparkles" },
  { key: "endpoints", labelKey: "settings.section.endpoints", icon: "link" },
  { key: "bigscreen", labelKey: "settings.section.bigscreen", icon: "external", href: BIGSCREEN_URL },
  { key: "about", labelKey: "settings.section.about", icon: "info" },
];

/** 外观：深色 token 已预留，切换器第二期接入，当前固定浅色。 */
const APPEARANCE = [
  { key: "light", labelKey: "settings.appearanceLight" },
  { key: "dark", labelKey: "settings.appearanceDark" },
  { key: "system", labelKey: "settings.appearanceSystem" },
];

/** path 是接口路径（契约），noteKey 才是界面文案。 */
const LINKS = [
  { path: "/api/tasks", noteKey: "settings.link.tasks" },
  { path: "/api/tasks/{id}/detail", noteKey: "settings.link.taskDetail" },
  { path: "/api/dispatches", noteKey: "settings.link.dispatches" },
  { path: "/api/trigger/{rand16}", noteKey: "settings.link.trigger" },
  { path: "/api/jenkins/pipelines", noteKey: "settings.link.pipelines" },
  { path: "/api/stats", noteKey: "settings.link.stats" },
  { path: "/api/totals", noteKey: "settings.link.totals" },
  { path: "/api/plans", noteKey: "settings.link.plans" },
  { path: "/api/workflows", noteKey: "settings.link.workflows" },
  { path: "/api/scans", noteKey: "settings.link.scans" },
  { path: "/api/dlq", noteKey: "settings.link.dlq" },
  { path: "/api/config", noteKey: "settings.link.config" },
  { path: "/api/counters", noteKey: "settings.link.counters" },
  { path: "/api/daily-report", noteKey: "settings.link.dailyReport" },
  { path: "/openapi.json", noteKey: "settings.link.openapi" },
  { path: "/docs", noteKey: "settings.link.swagger" },
  { path: "/metrics", noteKey: "settings.link.metrics" },
];

/** 「关于」尾部的静态事实。托管方式 / 本期实施计划这类不放在界面上（要看去仓库文档）。 */
const ABOUT = [
  { kKey: "settings.about.frontendStack", vKey: "settings.about.frontendStackValue" },
  { kKey: "settings.about.designSpec", vKey: "settings.about.designSpecValue" },
];

const emit = defineEmits<{ (e: "close"): void }>();
const message = useMessage();

const section = ref<SectionKey>("general");

/** 「大屏」是跳转项，不进分区；其余按分区切换。 */
function pickSection(key: NavKey): void {
  if (key === "bigscreen") return;
  section.value = key;
}
const config = ref<AppConfig | null>(null);
const sidebarOpen = ref(readSidebarPref());

/** 与 SideNav 的 readExpanded 保持一致：有存档按存档，否则按窗口宽度。 */
function readSidebarPref(): boolean {
  try {
    const saved = localStorage.getItem("iqe.ui.sidebar");
    if (saved !== null) return saved === "1";
  } catch {
    /* ignore */
  }
  return window.innerWidth >= 1024;
}

function setSidebar(open: boolean) {
  sidebarOpen.value = open;
  try {
    localStorage.setItem("iqe.ui.sidebar", open ? "1" : "0");
  } catch {
    /* ignore */
  }
  window.dispatchEvent(new CustomEvent("iqe:sidebar", { detail: open }));
}

const health = computed(() =>
  runtime.ready.value === null ? "unknown" : runtime.ready.value ? "ok" : "error",
);

function boolText(v: boolean | null): string {
  return v === null ? t("common.na") : v ? t("common.on") : t("common.off");
}

const runtimeRows = computed(() => [
  {
    k: "plan_mode",
    v: runtime.planMode.value ?? t("common.na"),
    noteKey: "settings.row.plan_mode",
  },
  {
    k: "scan_interval_s",
    v:
      runtime.scanIntervalS.value === null
        ? t("common.na")
        : runtime.scanIntervalS.value > 0
          ? `${runtime.scanIntervalS.value}s`
          : t("settings.row.scan_seconds_off"),
    noteKey: "settings.row.scan_seconds_note",
  },
  {
    k: "inspection_tick_s",
    v:
      runtime.inspectionTickS.value === null
        ? t("common.na")
        : `${runtime.inspectionTickS.value}s`,
    noteKey: "settings.row.inspection_note",
  },
  {
    k: "jenkins_configured",
    v: boolText(runtime.jenkinsConfigured.value),
    noteKey: "settings.row.jenkins_note",
  },
  { k: "repro_enabled", v: boolText(runtime.reproEnabled.value), noteKey: "settings.row.repro_enabled" },
  {
    k: "ticket_autocreate",
    v: boolText(runtime.ticketAutocreate.value),
    noteKey: "settings.row.ticket_autocreate",
  },
  { k: "started_at", v: fmtTime(runtime.startedAt.value), noteKey: "settings.row.started_at" },
  {
    k: "workflows",
    v: runtime.workflowCount.value ?? t("common.na"),
    noteKey: "settings.row.workflows",
  },
]);

/** 构建指纹来源的文案键（写成字面量表，i18n 自检能扫到）。 */
const BUILD_ORIGIN_KEYS: Record<string, string> = {
  image: "settings.about.buildOriginImage",
  env: "settings.about.buildOriginEnv",
  source: "settings.about.buildOriginSource",
};

/** 「关于」顶部的构建指纹：值全是事实数据（版本号 / 构建号 / sha / 时间），中英同一串。 */
const buildRows = computed(() => {
  const b = config.value?.build;
  if (!b) return [] as { k: string; label: string; v: string }[];
  const rows = [
    { k: "version", label: t("settings.about.version"), v: b.version },
    {
      k: "build_number",
      label: t("settings.about.buildNumber"),
      v: b.build_number ?? t("settings.about.buildNumberNone"),
    },
    { k: "tag", label: t("settings.about.buildTag"), v: b.tag ?? t("common.na") },
    { k: "git_sha", label: t("settings.about.gitSha"), v: b.git_sha ?? t("common.na") },
    { k: "built_at", label: t("settings.about.builtAt"), v: b.built_at ?? t("common.na") },
    {
      k: "origin",
      label: t("settings.about.buildOrigin"),
      v: t(BUILD_ORIGIN_KEYS[b.origin] ?? "settings.about.buildOriginUnknown"),
    },
  ];
  // 完整镜像引用（含 registry 前缀）不在界面上展示：太长，而且 Harbor / docker inspect 里都有。
  // 接口照旧返回 build.image，需要的人从 /api/config 取。
  if (b.fingerprint_broken) {
    rows.push({ k: "broken", label: t("settings.about.buildBroken"), v: t("settings.about.buildBrokenValue") });
  }
  return rows;
});

/** 与原生「Open configuration file」同义：导出只读配置快照。 */
async function downloadConfig() {
  try {
    const snapshot = config.value ?? (await api.config());
    config.value = snapshot;
    const blob = new Blob([JSON.stringify(snapshot, null, 2)], { type: "application/json" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = "iqe-config.json";
    a.click();
    URL.revokeObjectURL(url);
  } catch (e) {
    message.error((e as Error).message);
  }
}

function close() {
  emit("close");
}

/** ESC = 点 ×（Harness 惯例）。挂在 window 上：弹层存续期间它是键盘操作的归属者。 */
function onKeydown(e: KeyboardEvent) {
  if (e.key === "Escape") close();
}

onMounted(() => window.addEventListener("keydown", onKeydown));
onBeforeUnmount(() => window.removeEventListener("keydown", onKeydown));

onMounted(async () => {
  await runtime.refreshRuntime();
  try {
    config.value = await api.config();
  } catch (e) {
    message.error((e as Error).message);
  }
});
</script>

<template>
  <div class="overlay" @click.self="close">
    <section class="card" role="dialog" aria-modal="true" :aria-label="t('settings.dialogAria')">
      <header class="card-head">
        <h1 class="card-title">{{ t("settings.dialogAria") }}</h1>
        <div class="head-actions">
          <button type="button" class="btn-secondary" @click="downloadConfig">
            <Icon name="download" :size="15" />
            {{ t("settings.openConfig") }}
          </button>
          <button
            type="button"
            class="close"
            :aria-label="t('settings.close')"
            :title="t('common.close')"
            @click="close"
          >
            <Icon name="close" :size="18" />
          </button>
        </div>
      </header>

      <div class="card-body">
        <nav class="nav" :aria-label="t('settings.sectionsAria')">
          <template v-for="s in SECTIONS" :key="s.key">
            <a
              v-if="s.href"
              class="nav-item"
              :href="s.href"
              target="_blank"
              rel="noreferrer"
              :title="t('settings.openBigscreen', { href: s.href })"
            >
              <Icon :name="s.icon" :size="18" />
              <span>{{ t(s.labelKey) }}</span>
              <span class="nav-ext" aria-hidden="true">↗</span>
            </a>
            <button
              v-else
              type="button"
              class="nav-item"
              :data-active="section === s.key"
              :aria-current="section === s.key ? 'true' : undefined"
              @click="pickSection(s.key)"
            >
              <Icon :name="s.icon" :size="18" />
              <span>{{ t(s.labelKey) }}</span>
            </button>
          </template>
        </nav>

        <div class="panel">
          <!-- 常规 -->
          <template v-if="section === 'general'">
            <SettingsRow
              :label="t('settings.sidebarLabel')"
              :desc="t('settings.sidebarDesc')"
            >
              <SpecSwitch
                :checked="sidebarOpen"
                :label="t('settings.sidebarLabel')"
                @update:checked="setSidebar"
              />
            </SettingsRow>

            <!-- 语言：点一下即生效（i18n 是响应式的，无需刷新），并写入 localStorage -->
            <SettingsRow :label="t('settings.languageLabel')" :desc="t('settings.languageDesc')" stacked>
              <div class="options" role="radiogroup" :aria-label="t('settings.languageLabel')">
                <button
                  v-for="o in LANG_OPTIONS"
                  :key="o.key"
                  type="button"
                  role="radio"
                  class="option"
                  :data-active="o.key === lang"
                  :aria-checked="o.key === lang"
                  :title="t(o.noteKey)"
                  @click="setLang(o.key)"
                >
                  <span class="option-label">{{ o.label }}</span>
                </button>
              </div>
            </SettingsRow>

            <SettingsRow
              :label="t('settings.appearanceLabel')"
              :desc="t('settings.appearanceDesc')"
              stacked
            >
              <div class="options" role="radiogroup" :aria-label="t('settings.appearanceLabel')">
                <button
                  v-for="o in APPEARANCE"
                  :key="o.key"
                  type="button"
                  role="radio"
                  class="option"
                  :data-active="o.key === 'light'"
                  :aria-checked="o.key === 'light'"
                  :disabled="o.key !== 'light'"
                  :title="o.key === 'light' ? t('settings.currentAppearance') : t('settings.phase2Title')"
                >
                  <span class="option-label">{{ t(o.labelKey) }}</span>
                  <span v-if="o.key !== 'light'" class="option-tag">{{ t("settings.phase2Tag") }}</span>
                </button>
              </div>
            </SettingsRow>

            <SettingsRow :label="t('settings.themeImplLabel')" :desc="t('settings.themeImplDesc')">
              <span class="val">{{ t("settings.themeImplValue") }}</span>
            </SettingsRow>
          </template>

          <!-- 编排运行态 -->
          <template v-else-if="section === 'runtime'">
            <SettingsRow
              label="healthz / readyz"
              :desc="runtime.healthNote.value ?? t('settings.runtimeDesc')"
            >
              <StatusTag :value="health" />
            </SettingsRow>
            <SettingsRow
              v-for="row in runtimeRows"
              :key="row.k"
              :label="row.k"
              :desc="t(row.noteKey)"
              mono
            >
              <span class="val tnum">{{ row.v }}</span>
            </SettingsRow>
          </template>

          <!-- 模型 -->
          <template v-else-if="section === 'models'">
            <SettingsRow
              :label="t('settings.chatChannelLabel')"
              :desc="t('settings.chatChannelDesc')"
            >
              <StatusTag :value="chatChannelState" :label="chatChannelLabel" />
            </SettingsRow>
            <SettingsRow :label="t('settings.defaultModelLabel')" :desc="t('settings.defaultModelDesc')">
              <span class="val">{{ t("settings.defaultModelValue") }}</span>
            </SettingsRow>
            <SettingsRow :label="t('settings.contextLabel')" :desc="t('settings.contextDesc')">
              <span class="val">{{ t("settings.contextValue") }}</span>
            </SettingsRow>
          </template>

          <!-- 接口入口 -->
          <template v-else-if="section === 'endpoints'">
            <SettingsRow
              v-for="l in LINKS"
              :key="l.path"
              :label="l.path"
              :desc="t(l.noteKey)"
              mono
            >
              <a
                class="open-link"
                :href="l.path"
                target="_blank"
                rel="noreferrer"
                :aria-label="t('common.openPath', { path: l.path })"
              >
                <Icon name="external" :size="16" />
              </a>
            </SettingsRow>
          </template>

          <!-- 关于 -->
          <template v-else>
            <SettingsRow v-for="row in buildRows" :key="row.k" :label="row.label" mono>
              <span class="val mono">{{ row.v }}</span>
            </SettingsRow>
            <SettingsRow v-for="row in ABOUT" :key="row.kKey" :label="t(row.kKey)">
              <span class="val">{{ t(row.vKey) }}</span>
            </SettingsRow>
          </template>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  z-index: 60; /* 盖过侧栏/主区一切内容；组件内最高 z 是 3（WorkflowPage），留足空档 */
  display: flex;
  align-items: center;
  justify-content: center;
  padding: var(--sp-32) var(--sp-24);
  box-sizing: border-box;
  background: rgba(15, 17, 21, 0.35);
  backdrop-filter: blur(8px);
  -webkit-backdrop-filter: blur(8px);
  animation: overlay-in 0.16s ease-out;
}
@keyframes overlay-in {
  from {
    opacity: 0;
  }
  to {
    opacity: 1;
  }
}

.card {
  width: 100%;
  max-width: 1116px;
  /* 定高：分区内容多少都不改变弹层尺寸，避免切换分区时整卡伸缩跳动
     （panel 内部滚动，与原生设置窗口行为一致） */
  height: calc(100vh - 64px);
  min-height: 420px;
  display: flex;
  flex-direction: column;
  overflow: hidden;
  background: var(--bg);
  border: 1px solid var(--border-subtle);
  border-radius: 20px;
  box-shadow:
    0 24px 64px rgba(0, 0, 0, 0.22),
    0 2px 8px rgba(0, 0, 0, 0.08);
  animation: card-in 0.2s cubic-bezier(0.2, 0.8, 0.3, 1);
}
@keyframes card-in {
  from {
    opacity: 0;
    transform: translateY(12px) scale(0.985);
  }
  to {
    opacity: 1;
    transform: none;
  }
}

/* ---- 头部：标题左、动作右（原生 Settings 同序） ---- */
.card-head {
  flex: none;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-16);
  padding: var(--sp-16) var(--sp-20) var(--sp-16) var(--sp-28);
}
.card-title {
  font-size: var(--fs-block);
  font-weight: 600;
  line-height: 1.3;
  color: var(--text);
}
.head-actions {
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

/* ---- 主体：左分区 + 右行列表 ---- */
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
  height: 44px;
  padding: 0 var(--sp-12);
  border: none;
  border-radius: var(--r-nav);
  background: transparent;
  color: var(--text-secondary);
  font-size: var(--fs-body);
  text-align: left;
  text-decoration: none;
  transition: background var(--t-hover), color var(--t-hover);
}
.nav-item:hover {
  background: var(--surface-hover-rail);
}
.nav-item[data-active="true"] {
  background: var(--surface-selected);
  color: var(--text);
}
.nav-item[data-active="true"] .icon {
  color: var(--text);
}
/* 跳转项（大屏）：文字与分区一致，用强调色图标 + ↗ 表示「离开本页到新标签」 */
.nav-ext {
  margin-left: auto;
  font-size: var(--fs-aux);
  color: var(--text-secondary);
}

.panel {
  flex: 1 1 auto;
  min-width: 0;
  overflow-y: auto;
  padding: var(--sp-4) var(--sp-32) var(--sp-28) var(--sp-28);
}

.val {
  font-size: var(--fs-secondary);
  color: var(--text);
}

/* ---- 外观：三张选项卡（原生 Light / Dark / System） ---- */
.options {
  width: 100%; /* 网格作为 flex 子项默认按内容收缩，必须显式拉满整行 */
  display: grid;
  grid-template-columns: repeat(3, minmax(0, 1fr));
  gap: var(--sp-12);
}
.option {
  height: 88px;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: center;
  gap: var(--sp-6);
  border: 1px solid var(--border);
  border-radius: var(--r-btn);
  background: var(--bg);
  color: var(--text-secondary);
  font-size: var(--fs-secondary);
  transition: background var(--t-hover), border-color var(--t-hover), color var(--t-hover);
}
.option:hover:not(:disabled) {
  border-color: var(--text-faint);
}
.option[data-active="true"] {
  background: var(--surface-round);
  border-color: var(--text-faint);
  color: var(--text);
}
.option:disabled {
  opacity: 0.45;
  cursor: not-allowed;
}
.option-tag {
  font-size: var(--fs-min);
  color: var(--text-muted);
}

.open-link {
  width: 32px;
  height: 32px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--r-rail-hover);
  color: var(--text-muted);
  transition: color var(--t-hover), background var(--t-hover);
}
.open-link:hover {
  color: var(--text);
  background: var(--surface-hover-rail);
}

/* ---- 窄窗口：分区转横排，行内控件下移 ---- */
@media (max-width: 900px) {
  .overlay {
    padding: var(--sp-16) var(--sp-12);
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
    height: 36px;
    flex: none;
  }
  .nav-ext {
    margin-left: 0;
  }
  .panel {
    padding: var(--sp-4) var(--sp-20) var(--sp-20);
  }
}
@media (max-width: 560px) {
  .options {
    grid-template-columns: 1fr;
  }
  .option {
    height: 64px;
  }
}
</style>