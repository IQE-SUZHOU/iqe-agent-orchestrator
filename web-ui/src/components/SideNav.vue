<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from "vue";
import { RouterLink, useRoute, useRouter } from "vue-router";
import Icon from "./ui/Icon.vue";
import { isUntitled, useChat } from "../stores/chat";
import { openSettings, settingsOpen } from "../stores/settings";
import { relTime } from "../utils/format";
import { featureShown } from "../featureFlags";
import { t } from "../i18n";
import type { IconName } from "./icons";

/**
 * 左侧栏（规范 §3.1 §3.2 §5.1 §6.2）：同一组件的两种宽度。
 * 折叠态 = 56/72 图标轨（分组靠留白，不画分割线）；展开态 = 390 全功能侧栏。
 * ≥1024 默认展开可手动折叠；<1024 强制折叠并隐藏展开按钮。
 * 展开/折叠只做宽度过渡（180ms），文字 opacity 淡入淡出，无横向位移。
 */
interface NavItem {
  key: string;
  /** 存文案键而非文案本身：常量在模块顶层求值，直接写 t() 会导致切语言后不变。 */
  labelKey: string;
  icon: IconName;
  to: string;
}

const ALL_GROUPS: NavItem[][] = [
  [{ key: "chat", labelKey: "nav.chat", icon: "chat", to: "/" }],
  [
    { key: "dashboard", labelKey: "nav.dashboard", icon: "dashboard", to: "/dashboard" },
    { key: "tasks", labelKey: "nav.tasks", icon: "tasks", to: "/tasks" },
    { key: "checkpoints", labelKey: "nav.checkpoints", icon: "pause", to: "/checkpoints" },
    // 计划：现由 featureFlags.ts 下线，登记留着，恢复开关即回到侧栏
    { key: "plans", labelKey: "nav.plans", icon: "plans", to: "/plans" },
  ],
  [
    { key: "scans", labelKey: "nav.scans", icon: "scans", to: "/scans" },
    { key: "reports", labelKey: "nav.reports", icon: "report", to: "/reports" },
    { key: "ops", labelKey: "nav.ops", icon: "ops", to: "/ops" },
    { key: "workflows", labelKey: "nav.workflows", icon: "flow", to: "/workflows" },
    { key: "agents", labelKey: "nav.agents", icon: "layers", to: "/agents" },
    // 调试：给单个 agent 投模拟数据（发送接口待补，页面已把缺口写清楚）
    { key: "debug", labelKey: "nav.debug", icon: "flask", to: "/debug" },
    // Event Bus：每个 agent 对接消息队列的参数（读写接口待补，现值取自本机镜像）
    { key: "bus", labelKey: "nav.bus", icon: "inbox", to: "/bus" },
  ],
];
const SETTINGS: NavItem = {
  key: "settings",
  labelKey: "nav.settings",
  icon: "settings",
  to: "/settings",
};
/** 已下线的功能不进侧栏；整组被清空就不留空白分组。 */
const GROUPS: NavItem[][] = ALL_GROUPS.map((g) => g.filter((i) => featureShown(i.key))).filter(
  (g) => g.length,
);
const NAV = GROUPS.flat();

const route = useRoute();
const router = useRouter();
const { sorted, activeId, statusOf, select, newSession } = useChat();

const WIDE_QUERY = "(min-width: 1024px)";
const expanded = ref(readExpanded());
const canExpand = ref(true);
let mq: MediaQueryList | null = null;

function readExpanded(): boolean {
  try {
    const saved = localStorage.getItem("iqe.ui.sidebar");
    if (saved !== null) return saved === "1";
  } catch {
    /* ignore */
  }
  return window.innerWidth >= 1024;
}

function syncMedia(e: MediaQueryList | MediaQueryListEvent) {
  canExpand.value = e.matches;
  if (!e.matches) expanded.value = false; // §6.2：<1024 强制折叠
}

/** 设置页可以直接切换侧栏形态（写 localStorage 后派发这个事件）。 */
function onSidebarRequest(e: Event) {
  const detail = (e as CustomEvent).detail;
  if (typeof detail === "boolean") expanded.value = detail && canExpand.value;
}

onMounted(() => {
  mq = window.matchMedia(WIDE_QUERY);
  mq.addEventListener("change", syncMedia);
  syncMedia(mq);
  window.addEventListener("iqe:sidebar", onSidebarRequest);
});
onBeforeUnmount(() => {
  mq?.removeEventListener("change", syncMedia);
  window.removeEventListener("iqe:sidebar", onSidebarRequest);
});

watch(expanded, (v) => {
  try {
    localStorage.setItem("iqe.ui.sidebar", v ? "1" : "0");
  } catch {
    /* ignore */
  }
});

function toggleSidebar() {
  expanded.value = !expanded.value;
}

function isActive(item: NavItem): boolean {
  return item.to === "/" ? route.path === "/" : route.path.startsWith(item.to);
}

/* ---- 会话树 ---- */
type SessionFilter = "all" | "unread" | "done";
/** 存键，模板里 t()，切语言才跟得上。 */
const FILTER_LABEL: Record<SessionFilter, string> = {
  all: "nav.filterAll",
  unread: "nav.filterUnread",
  done: "nav.filterDone",
};
const searchOpen = ref(false);
const search = ref("");
const filter = ref<SessionFilter>("all");
const showAll = ref(false);
const TREE_LIMIT = 8;

const filtered = computed(() =>
  sorted.value.filter((s) => {
    if (search.value && !s.title.toLowerCase().includes(search.value.toLowerCase())) return false;
    const st = statusOf(s);
    if (filter.value === "unread") return st === "unread" || st === "running";
    if (filter.value === "done") return st === "done";
    return true;
  }),
);
const visible = computed(() =>
  showAll.value ? filtered.value : filtered.value.slice(0, TREE_LIMIT),
);
const hiddenCount = computed(() => Math.max(0, filtered.value.length - visible.value.length));

function cycleFilter() {
  filter.value = filter.value === "all" ? "unread" : filter.value === "unread" ? "done" : "all";
}

function startSession() {
  newSession();
  if (route.path !== "/") router.push("/");
}

function openSession(id: string) {
  select(id);
  if (route.path !== "/") router.push("/");
}
</script>

<template>
  <aside id="sidenav" class="sidenav" :data-expanded="expanded" :aria-label="t('nav.sidenavAria')">
    <!-- 折叠态：图标轨 -->
    <div v-if="!expanded" class="rail">
      <button
        v-if="canExpand"
        type="button"
        class="rail-item"
        :aria-label="t('nav.expandSidebar')"
        aria-controls="sidenav"
        aria-expanded="false"
        @click="toggleSidebar"
      >
        <Icon name="panelLeft" :size="20" />
      </button>

      <nav class="rail-nav" :aria-label="t('nav.funcNavAria')">
        <div v-for="(group, gi) in GROUPS" :key="gi" class="rail-group">
          <RouterLink
            v-for="item in group"
            :key="item.key"
            :to="item.to"
            class="rail-item"
            :data-active="isActive(item)"
            :aria-label="t(item.labelKey)"
            :aria-current="isActive(item) ? 'page' : undefined"
          >
            <Icon :name="item.icon" :size="20" />
          </RouterLink>
        </div>
      </nav>

      <button
        type="button"
        class="rail-item rail-settings"
        :data-active="settingsOpen"
        :aria-label="t(SETTINGS.labelKey)"
        aria-haspopup="dialog"
        @click="openSettings"
      >
        <Icon :name="SETTINGS.icon" :size="20" />
      </button>
    </div>

    <!-- 展开态：390 全功能侧栏 -->
    <div v-else class="sidebar">
      <div class="brand">
        <Icon name="logo" :size="22" />
        <span class="brand-name">{{ t("nav.brand") }}</span>
        <span class="brand-badge">ORCHESTRATOR</span>
        <button
          v-if="canExpand"
          type="button"
          class="collapse"
          :aria-label="t('nav.collapseSidebar')"
          aria-controls="sidenav"
          aria-expanded="true"
          @click="toggleSidebar"
        >
          <Icon name="panelLeft" :size="18" />
        </button>
      </div>

      <button type="button" class="new-session" @click="startSession">
        <Icon name="plus" :size="16" />
        <span>{{ t("nav.newSession") }}</span>
      </button>

      <nav class="nav" :aria-label="t('nav.funcNavAria')">
        <RouterLink
          v-for="item in NAV"
          :key="item.key"
          :to="item.to"
          class="nav-item"
          :data-active="isActive(item)"
          :aria-current="isActive(item) ? 'page' : undefined"
        >
          <Icon :name="item.icon" :size="17" />
          <span class="nav-label">{{ t(item.labelKey) }}</span>
        </RouterLink>
      </nav>

      <div class="group-head">
        <span class="group-title">{{ t("nav.sessions") }}</span>
        <span class="group-tools">
          <button
            type="button"
            class="tool"
            :aria-pressed="searchOpen"
            :aria-label="t('nav.searchSession')"
            @click="searchOpen = !searchOpen"
          >
            <Icon name="search" :size="16" />
          </button>
          <button
            type="button"
            class="tool"
            :aria-label="t(FILTER_LABEL[filter])"
            :title="t(FILTER_LABEL[filter])"
            @click="cycleFilter"
          >
            <Icon name="filter" :size="16" />
          </button>
          <button type="button" class="tool" :aria-label="t('nav.newSession')" @click="startSession">
            <Icon name="plus" :size="16" />
          </button>
        </span>
      </div>

      <input
        v-if="searchOpen"
        v-model="search"
        class="input tree-search"
        type="search"
        :placeholder="t('nav.searchPlaceholder')"
        :aria-label="t('nav.searchPlaceholder')"
      />

      <!-- 树区是侧栏内唯一滚动容器（§3.2 规则 2） -->
      <div class="tree">
        <button
          v-for="s in visible"
          :key="s.id"
          type="button"
          class="session"
          :data-active="s.id === activeId"
          @click="openSession(s.id)"
        >
          <span
            class="dot"
            :data-status="statusOf(s)"
            :title="
              statusOf(s) === 'unread'
                ? t('nav.statusUnread')
                : statusOf(s) === 'running'
                  ? t('nav.statusRunning')
                  : t('nav.statusDone')
            "
          />
          <span class="session-title">{{ isUntitled(s) ? t("chat.newTitle") : s.title }}</span>
          <span class="session-time tnum">{{ relTime(s.updated_at) }}</span>
        </button>

        <p v-if="!filtered.length" class="tree-empty">{{ t("nav.treeEmpty") }}</p>

        <button v-if="hiddenCount" type="button" class="more" @click="showAll = true">
          {{ t("nav.showMore", { n: hiddenCount }) }}
        </button>
        <button
          v-else-if="showAll && filtered.length > TREE_LIMIT"
          type="button"
          class="more"
          @click="showAll = false"
        >
          {{ t("nav.collapseList") }}
        </button>
      </div>

      <button
        type="button"
        class="nav-item sidebar-settings"
        :data-active="settingsOpen"
        aria-haspopup="dialog"
        @click="openSettings"
      >
        <Icon :name="SETTINGS.icon" :size="17" />
        <span class="nav-label">{{ t(SETTINGS.labelKey) }}</span>
      </button>
    </div>
  </aside>
</template>

<style scoped>
.sidenav {
  flex: none;
  width: var(--rail-w);
  background: var(--surface-rail);
  border-right: 1px solid var(--border-rail);
  height: 100%;
  display: flex;
  overflow: hidden; /* 子项溢出不得污染主区，展开/折叠过渡期间也不会漏内容 */
  transition: width var(--t-tab);
}
/* 展开态宽度：tokens 的 --sidebar-w（390）必须在这里落地，
   否则展开态 DOM 会被压进 56/72 的轨里（文字逐字竖排、品牌块溢出到主区）。 */
.sidenav[data-expanded="true"] {
  width: var(--sidebar-w);
}

/* ---------------- 折叠态图标轨 ---------------- */
.rail {
  --rail-gutter: 12px;
  flex: 1;
  min-height: 0;
  display: flex;
  flex-direction: column;
  gap: 8px; /* 与 .rail-nav/.rail-group 同节奏：命中区 40 + 8 = 视觉间距 28 */
  padding: 20px var(--rail-gutter) 16px; /* 首图标距顶 20，设置贴底 16 */
}
@media (max-width: 1279px) {
  .rail {
    --rail-gutter: 8px; /* 56 − 2×8 = 40，命中区刚好占满 */
  }
}
@media (max-width: 767px) {
  .rail {
    --rail-gutter: 4px; /* 48 − 2×4 = 40 */
  }
}
.rail-nav {
  flex: 1;
  display: flex;
  flex-direction: column;
  gap: 8px; /* 命中区 40；图标间距按命中区取（规范 §3.1 的 28 是图标视觉间距） */
}
.rail-group {
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.rail-item {
  border: none; /* 入口是 <button>：清 UA 默认边框/底色/字体，观感与 <a> 一致 */
  background: transparent;
  font: inherit;
  cursor: pointer;
  position: relative;
  width: var(--rail-hit);
  margin-inline: auto;
  display: flex;
  align-items: center;
  justify-content: center;
  height: var(--rail-hit);
  border-radius: var(--r-rail-hover);
  color: var(--text-muted);
  text-decoration: none;
  transition: color var(--t-hover), background var(--t-hover);
}
.rail-item:hover {
  background: var(--surface-hover-rail);
  color: var(--text);
}
.rail-item[data-active="true"] {
  color: var(--text);
}
.rail-item[data-active="true"]::before {
  content: "";
  position: absolute;
  left: calc(-1 * var(--rail-gutter) - (var(--rail-w) - 2 * var(--rail-gutter) - var(--rail-hit)) / 2);
  top: 10px;
  bottom: 10px;
  width: 2px;
  border-radius: 2px;
  background: var(--accent);
}
/* 设置固定在左轨左下角：不参与上方导航的弹性分配，也不随内容滚动 */
.rail-settings {
  margin-top: auto;
  flex: none;
}

/* ---------------- 展开态侧栏 ---------------- */
.sidebar {
  flex: none;
  width: var(--sidebar-w); /* 固定 390：过渡期间不重排文字，超出部分由 .sidenav 裁掉 */
  height: 100%;
  min-height: 0;
  overflow: hidden; /* 侧栏自身不滚动，滚动只发生在 .tree */
  display: flex;
  flex-direction: column;
  padding: 0 16px 8px; /* 左右内距 16，Settings 贴底 8 */
}
.brand {
  display: flex;
  align-items: center;
  gap: 10px;
  height: 72px;
  flex: none;
}
.brand-name {
  font-size: var(--fs-brand);
  font-weight: 700;
  letter-spacing: -0.01em;
  color: var(--text);
  white-space: nowrap;
}
.brand-badge {
  background: var(--action-primary);
  color: var(--text-inverse);
  font-family: var(--font-mono);
  font-size: var(--fs-badge);
  font-weight: 600;
  letter-spacing: 0.08em;
  line-height: 1.4;
  border-radius: 3px;
  padding: 2px 5px;
}
.collapse {
  margin-left: auto;
  width: 40px; /* 命中区 40，图标 18 */
  height: 40px;
  border: none;
  border-radius: var(--r-rail-hover);
  background: transparent;
  color: var(--text-muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: color var(--t-hover), background var(--t-hover);
}
.collapse:hover {
  color: var(--text);
  background: var(--surface-hover-rail);
}

.new-session {
  height: 40px;
  width: 100%;
  border: 1px solid var(--border);
  border-radius: var(--r-nav);
  background: var(--bg);
  color: var(--text);
  font-size: var(--fs-body);
  font-weight: 500;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: var(--sp-6);
  margin-bottom: var(--sp-12);
  flex: none;
  transition: background var(--t-hover);
}
.new-session:hover {
  background: var(--surface-subtle);
}

.nav {
  display: flex;
  flex-direction: column;
  gap: 2px;
  flex: none;
}
.nav-item {
  border: none; /* 同上：设置入口是 <button>，其余是 RouterLink(<a>)，共用这套类 */
  background: transparent;
  font: inherit;
  text-align: left;
  cursor: pointer;
  width: 100%;
  display: flex;
  align-items: center;
  gap: 10px;
  height: 40px;
  border-radius: var(--r-rail-hover);
  padding-inline: 8px;
  color: var(--text-secondary);
  text-decoration: none;
  transition: background var(--t-hover), color var(--t-hover);
}
.nav-item :deep(svg) {
  color: var(--text-muted);
  transition: color var(--t-hover);
}
.nav-item:hover {
  background: var(--surface-selected);
}
/* 当前项只转近黑，不加蓝色、不加填充（§8.3 #4） */
.nav-item[data-active="true"] {
  color: var(--text);
}
.nav-item[data-active="true"] :deep(svg) {
  color: var(--text);
}
.nav-label {
  font-size: var(--fs-body);
  line-height: 1.4;
  opacity: 1;
}

.group-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  height: 28px;
  margin-top: var(--sp-12);
  flex: none;
}
.group-title {
  font-size: var(--fs-aux);
  font-weight: 500;
  letter-spacing: 0.01em;
  color: var(--text-muted);
}
.group-tools {
  display: inline-flex;
  align-items: center;
  gap: 12px;
}
.tool {
  width: 24px;
  height: 24px;
  border: none;
  background: transparent;
  color: var(--text-muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  border-radius: var(--r-rail-hover);
  transition: color var(--t-hover);
}
.tool:hover,
.tool[aria-pressed="true"] {
  color: var(--text);
}

.tree-search {
  width: 100%;
  margin-bottom: var(--sp-8);
  flex: none;
}

.tree {
  flex: 1 1 0; /* 只吃剩余空间：会话再多也不撑高侧栏、不把设置顶出底部 */
  min-height: 0;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 2px; /* 行 38 + 节距 40 */
}
.session {
  display: flex;
  align-items: center;
  gap: var(--sp-8);
  height: 38px;
  border: none;
  border-radius: var(--r-rail-hover);
  background: transparent;
  padding-inline: 8px;
  text-align: left;
  transition: background var(--t-hover);
}
.session:hover {
  background: var(--surface-selected);
}
.session[data-active="true"] {
  background: var(--surface-selected);
}
.dot {
  width: 7px;
  height: 7px;
  border-radius: var(--r-pill);
  background: var(--status-green);
  flex: none;
}
.dot[data-status="unread"] {
  background: var(--status-orange);
}
.dot[data-status="running"] {
  background: var(--status-blue);
}
.session-title {
  flex: 1 1 auto;
  min-width: 0;
  font-size: var(--fs-secondary);
  color: var(--text);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.session-time {
  flex: none;
  width: 44px;
  text-align: right;
  font-size: var(--fs-min);
  color: var(--text-muted);
}
.tree-empty {
  padding: var(--sp-16) 8px;
  font-size: var(--fs-secondary);
  color: var(--text-muted);
}
.more {
  height: 30px;
  border: none;
  background: transparent;
  padding-left: 48px; /* 与会话标题左对齐 */
  text-align: left;
  font-size: var(--fs-min);
  color: var(--text-muted);
  flex: none;
}
.more:hover {
  color: var(--text);
}

/* 设置是底部固定槽位：margin-top:auto 把它钉在侧栏左下角，
   会话树再长也只在自己区域内滚动，不会把设置挤出视口。 */
.sidebar-settings {
  margin-top: auto;
  flex: none;
}
</style>
