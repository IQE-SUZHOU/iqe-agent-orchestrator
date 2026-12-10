/** 侧栏与全站导航文案。一个键两句话，缺一种语言写不出来。 */
const dict = {
  "nav.brand": { zh: "IQE 控制台", en: "IQE Console" },
  "nav.chat": { zh: "助手", en: "Assistant" },
  "nav.dashboard": { zh: "工作台", en: "Workbench" },
  "nav.tasks": { zh: "任务", en: "Tasks" },
  "nav.checkpoints": { zh: "检查点与暂停", en: "Checkpoints & pauses" },
  "nav.plans": { zh: "计划", en: "Plans" },
  "nav.scans": { zh: "巡检", en: "Inspections" },
  "nav.reports": { zh: "日报", en: "Daily report" },
  "nav.ops": { zh: "运行状态", en: "Runtime" },
  "nav.workflows": { zh: "Workflow 编排", en: "Workflow orchestration" },
  "nav.agents": { zh: "Agent 设置", en: "Agent settings" },
  "nav.debug": { zh: "点我试试", en: "Try it out" },
  "nav.bus": { zh: "Event Bus", en: "Event Bus" },
  "nav.settings": { zh: "设置", en: "Settings" },

  "nav.sidenavAria": { zh: "导航侧栏", en: "Navigation sidebar" },
  "nav.funcNavAria": { zh: "功能导航", en: "Feature navigation" },
  "nav.expandSidebar": { zh: "展开侧栏", en: "Expand sidebar" },
  "nav.collapseSidebar": { zh: "收起侧栏", en: "Collapse sidebar" },

  "nav.sessions": { zh: "会话", en: "Sessions" },
  "nav.searchSession": { zh: "搜索会话", en: "Search sessions" },
  "nav.searchPlaceholder": { zh: "搜索会话标题", en: "Search session titles" },
  "nav.newSession": { zh: "新建会话", en: "New session" },
  "nav.filterAll": { zh: "全部会话", en: "All sessions" },
  "nav.filterUnread": { zh: "只看待回应", en: "Awaiting reply only" },
  "nav.filterDone": { zh: "只看已完成", en: "Completed only" },
  "nav.statusUnread": { zh: "待回应", en: "Awaiting reply" },
  "nav.statusRunning": { zh: "进行中", en: "In progress" },
  "nav.statusDone": { zh: "已完成", en: "Completed" },
  "nav.treeEmpty": { zh: "还没有会话", en: "No sessions yet" },
  "nav.showMore": { zh: "显示另外 {n} 个会话", en: "Show {n} more sessions" },
  "nav.collapseList": { zh: "收起会话列表", en: "Collapse session list" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
