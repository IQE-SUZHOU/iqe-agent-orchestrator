/** Workflow 编排页（DAG 画布）与节点卡片的界面文案。
 *  一个键两句话，缺一种语言写不出来。写法见 docs/i18n-guide.md。
 *
 *  不翻译的东西：mode code（reviewer.gate1）、agent 契约的 label / summary
 *  （src/data/agent-contracts.ts 是后端契约镜像）、stage 名、JSON 字段名。 */
const dict = {
  /* ---- 页头 ---- */
  "workflow.sub": {
    zh: "拖入 12 个 agent 组成 DAG，分支条件取各模式的输出参数",
    en: "Drag the 12 agents in to build a DAG; branch conditions come from each mode's output parameters",
  },
  "workflow.errorsCount": { zh: "{n} 处错误", en: "{n} errors" },
  "workflow.warnsCount": { zh: "{n} 处提示", en: "{n} warnings" },
  "workflow.checkPassed": { zh: "校验通过", en: "Validation passed" },
  "workflow.countNodesEdges": { zh: "{nodes} 节点 · {edges} 连线", en: "{nodes} nodes · {edges} edges" },
  "workflow.autoLayout": { zh: "自动布局", en: "Auto layout" },
  "workflow.export": { zh: "导出", en: "Export" },
  "workflow.clear": { zh: "清空", en: "Clear" },
  "workflow.saveDraft": { zh: "保存草稿", en: "Save draft" },
  "workflow.dirty": { zh: "有未保存改动", en: "Unsaved changes" },
  "workflow.savedServer": { zh: "已存服务端", en: "Saved to server" },
  "workflow.savedLocal": { zh: "草稿已存本机", en: "Draft saved locally" },

  /* ---- 发布与版本（画布接管执行） ---- */
  "workflow.publishDraft": { zh: "发布", en: "Publish" },
  "workflow.publishing": { zh: "发布中…", en: "Publishing…" },
  "workflow.publishConfirmTitle": { zh: "发布画布为新版本？", en: "Publish the canvas as a new version?" },
  "workflow.publishConfirmBody": {
    zh: "发布即生效：之后新建的任务都按这一版 DAG 执行；进行中的任务仍跑完它们各自钉住的版本。可用「版本」面板回滚或撤下接管。",
    en: "Publishing takes effect immediately: tasks created after this point follow this DAG version; running tasks finish on their own pinned version. Use the Versions panel to roll back or deactivate.",
  },
  "workflow.publishGo": { zh: "确认发布", en: "Publish now" },
  "workflow.publishedMsg": { zh: "已发布 {name}（{steps} 步），立即生效", en: "Published {name} ({steps} steps), now active" },
  "workflow.publishFailed": { zh: "发布失败：{msg}", en: "Publish failed: {msg}" },
  "workflow.publishNeedsServer": {
    zh: "草稿只存在本机，连上服务端后再发布",
    en: "The draft is saved only locally; connect to the server before publishing",
  },
  "workflow.versionsBtn": { zh: "版本", en: "Versions" },
  "workflow.versionsTitle": { zh: "画布版本（发布即生效，可回滚）", en: "Canvas versions (publish takes effect immediately; rollback available)" },
  "workflow.activeBadge": { zh: "生效画布 v{v}", en: "Active canvas v{v}" },
  "workflow.noActive": { zh: "无生效画布（走内置链路）", en: "No active canvas (built-in chain)" },
  "workflow.verEmpty": { zh: "还没有发布过版本", en: "No published versions yet" },
  "workflow.verActive": { zh: "生效中", en: "Active" },
  "workflow.verActivate": { zh: "设为生效", en: "Activate" },
  "workflow.verDeactivate": { zh: "撤下接管", en: "Deactivate" },
  "workflow.verActivated": { zh: "已切换生效版本 v{v}", en: "Switched active version to v{v}" },
  "workflow.verDeactivated": { zh: "已撤下 v{v} 的接管，新任务回落内置链路", en: "Deactivated v{v}; new tasks fall back to the built-in chain" },
  "workflow.verFailed": { zh: "操作失败：{msg}", en: "Operation failed: {msg}" },

  /* ---- 左侧 Agent 目录 ---- */
  "workflow.paletteAria": { zh: "Agent 列表", en: "Agent list" },
  "workflow.searchPlaceholder": { zh: "搜索模式或名称", en: "Search mode or name" },
  "workflow.searchAria": { zh: "搜索 Agent", en: "Search agents" },
  "workflow.dragToAdd": { zh: "拖到画布或点击加入：{key}", en: "Drag to the canvas or click to add: {key}" },
  "workflow.paletteEmpty": { zh: "没有匹配的模式", en: "No matching modes" },
  "workflow.paletteHint": {
    zh: "拖入画布或点击加入；节点右侧圆点是分支输出口，拖到目标节点即成边。",
    en: "Drag onto the canvas or click to add; the dot on a node's right edge is a branch output port — drag it onto a target node to make an edge.",
  },

  /* ---- 画布 ---- */
  "workflow.stageAria": { zh: "编排画布", en: "Orchestration canvas" },
  "workflow.stageEmpty": { zh: "从左侧拖入 Agent 开始编排", en: "Drag an agent in from the left to start orchestrating" },
  "workflow.zoomAria": { zh: "画布缩放", en: "Canvas zoom" },
  "workflow.zoomOut": { zh: "缩小", en: "Zoom out" },
  "workflow.zoomIn": { zh: "放大", en: "Zoom in" },
  "workflow.zoomFit": { zh: "适应", en: "Fit" },
  "workflow.dockAria": { zh: "编排提示与校验", en: "Orchestration hints and validation" },
  "workflow.dockHint": {
    zh: "拖空白或节点正文平移（中键 / 空格+拖拽亦可） · 滚轮以光标为锚缩放，Shift+滚轮滚动 · 拖节点标题移动 · 右圆点拉线到目标节点 · 点节点编辑分支 · ⌘/Ctrl + S 保存",
    en: "Drag empty space or a node body to pan (middle button / space+drag work too) · the wheel zooms anchored at the cursor, Shift+wheel scrolls · drag a node title to move it · drag the right dot onto a target node · click a node to edit its branches · ⌘/Ctrl + S to save",
  },

  /* ---- 校验面板 ---- */
  "workflow.validationTitle": { zh: "编排校验", en: "Orchestration checks" },
  "workflow.issueCounts": { zh: "{errors} 错误 · {warns} 提示", en: "{errors} errors · {warns} warnings" },
  "workflow.allChecksPass": {
    zh: "无环、无重复分支、上游参数齐备",
    en: "No cycles, no duplicate branches, upstream parameters all provided",
  },
  "workflow.listSep": { zh: "、", en: ", " },

  /* ---- 校验条目（动态拼接的那几句） ---- */
  "workflow.issueCycle": { zh: "存在环：{nodes}", en: "Cycle detected: {nodes}" },
  "workflow.issueDuplicateBranch": { zh: "重复分支条件：{branch}", en: "Duplicate branch condition: {branch}" },
  "workflow.issueMultiRoot": { zh: "{n} 个无入边起点：{nodes}", en: "{n} start nodes with no incoming edge: {nodes}" },
  "workflow.issueUnreachable": { zh: "从起点不可达", en: "Unreachable from the start nodes" },
  "workflow.issueUpstreamMissing": { zh: "上游未提供：{fields}", en: "Not provided upstream: {fields}" },

  /* ---- 入参来源标记 ---- */
  "workflow.toneUpstream": { zh: "上游", en: "upstream" },
  "workflow.toneInjected": { zh: "编排注入", en: "injected by orchestrator" },
  "workflow.toneMissing": { zh: "缺失", en: "missing" },
  "workflow.toneNoIncoming": { zh: "无入边", en: "no incoming edge" },

  /* ---- 连线与布局的提示 ---- */
  "workflow.connectSelf": { zh: "不能连到自身", en: "A node cannot connect to itself" },
  "workflow.connectExists": { zh: "这两个节点之间已有连线", en: "These two nodes are already connected" },
  "workflow.connectCycle": { zh: "会形成环，已阻止这次连接", en: "This would create a cycle, so the connection was blocked" },
  "workflow.layoutCycleError": { zh: "存在环，先解除循环再自动布局", en: "There is a cycle — break the loop before auto layout" },
  "workflow.layoutDone": { zh: "已按拓扑分层重排", en: "Rearranged into topological layers" },

  /* ---- 清空确认 ---- */
  "workflow.clearTitle": { zh: "清空画布", en: "Clear the canvas" },
  "workflow.clearContent": {
    zh: "会删除全部节点与连线（本机草稿也会被覆盖），确定吗？",
    en: "This deletes every node and edge (the local draft gets overwritten too). Are you sure?",
  },
  "workflow.clearedMsg": { zh: "画布已清空", en: "Canvas cleared" },

  /* ---- 保存草稿 ---- */
  "workflow.savedServerMsg": { zh: "草稿已保存到服务端 · {sha}", en: "Draft saved to the server · {sha}" },
  "workflow.serverValidationFailed": { zh: "服务端校验未通过：{msg}", en: "Server validation failed: {msg}" },
  "workflow.savedLocalMsg": { zh: "后端没连库，草稿先存本机", en: "The backend has no database connection, so the draft was saved on this machine" },
  "workflow.saveFailed": { zh: "保存失败：{msg}", en: "Save failed: {msg}" },
  "workflow.offlineTemplateMsg": {
    zh: "未连上编排层，用离线模板：{msg}",
    en: "Cannot reach the orchestration layer, using the offline template: {msg}",
  },

  /* ---- 右侧属性面板（节点） ---- */
  "workflow.inspectorAria": { zh: "属性与校验", en: "Properties and validation" },
  "workflow.paramsAria": { zh: "参数", en: "Parameters" },
  "workflow.tabInput": { zh: "输入参数", en: "Input parameters" },
  "workflow.tabOutput": { zh: "输出参数", en: "Output parameters" },
  "workflow.addBranchBtn": { zh: "+ 分支", en: "+ Branch" },
  "workflow.paramsNote": {
    zh: "点「+ 分支」用该输出参数建条件端口，再拖端口连线。",
    en: "Click “+ Branch” to create a conditional port from this output parameter, then drag the port to connect.",
  },
  "workflow.branchesTitle": { zh: "分支（按输出参数）", en: "Branches (by output parameter)" },
  "workflow.fallbackLabel": { zh: "默认（不比较参数）", en: "Default (no parameter comparison)" },
  "workflow.branchFieldAria": { zh: "分支参数", en: "Branch parameter" },
  "workflow.branchOpAria": { zh: "比较方式", en: "Comparison" },
  "workflow.valuePlaceholder": { zh: "值", en: "Value" },
  "workflow.valueAria": { zh: "比较值", en: "Comparison value" },
  "workflow.removeBranchAria": { zh: "删除分支", en: "Delete branch" },
  "workflow.addParamBranch": { zh: "+ 参数分支", en: "+ Parameter branch" },
  "workflow.addFallbackBranch": { zh: "+ 默认分支", en: "+ Default branch" },
  "workflow.removeNode": { zh: "删除节点", en: "Delete node" },

  /* ---- 右侧属性面板（连线） ---- */
  "workflow.edgeTitle": { zh: "连线", en: "Edge" },
  "workflow.edgeDirection": { zh: "走向", en: "Direction" },
  "workflow.edgeCondition": { zh: "条件：", en: "Condition:" },
  "workflow.branchGone": { zh: "源节点上已没有这条分支", en: "This branch no longer exists on the source node" },
  "workflow.edgeConditionNote": {
    zh: "条件在源节点的「分支」里改，改完这条线自动跟着走。",
    en: "Change the condition in the source node's “Branches”; this edge follows it automatically.",
  },
  "workflow.removeEdge": { zh: "删除连线", en: "Delete edge" },

  /* ---- 节点卡片（components/workflow/FlowNode.vue） ---- */
  "workflow.noBranches": { zh: "未配置分支", en: "No branches configured" },
  "workflow.portAria": { zh: "从分支 {branch} 拉线", en: "Drag a connection from branch {branch}" },
  "workflow.portDragTitle": { zh: "拖到目标节点：{branch}", en: "Drag onto a target node: {branch}" },

  /* ---- 分支文案的显示层译文 ----
   *  branchLabel() 与 BRANCH_OPS 在 src/data/workflow.ts（后端契约镜像，不许改），
   *  其中「默认 / 存在 / 包含」是界面文案，只能在显示层补英文；zh 保持与原函数逐字一致。 */
  "workflow.branchFallback": { zh: "默认", en: "Default" },
  "workflow.opExists": { zh: "存在", en: "exists" },
  "workflow.opContains": { zh: "包含", en: "contains" },
} satisfies Record<string, { zh: string; en: string }>;

export default dict;
