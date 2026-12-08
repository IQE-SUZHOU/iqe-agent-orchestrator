# 聊天页接口契约（前端预留）

**状态：前端已实现，后端未接入。** 首页 `/` 预留给聊天，本页当前走 mock 适配器（本地演练），
状态行必须显示 `后端未接入`。这个文件定义前后端将来怎么接上——改聊天行为先改这里。

---

## 1. 前端侧既有边界

```
src/api/chat.ts        ChatAdapter / ChatDelta / ChatContext —— 唯一的后端边界
src/stores/chat.ts     会话与消息状态（模块级单例 + localStorage）
src/pages/ChatPage.vue A 型页面 + Composer（规范 §4.1 §5.9）
```

页面**只依赖 `ChatAdapter`**，不知道 mock 还是 http。切后端只需要环境变量：

```bash
VITE_CHAT_BACKEND=http npm run build     # 用 httpAdapter（SSE）
# 缺省（不设或 =mock）→ mockAdapter
```

---

## 2. 适配器签名（当前实现）

```ts
export interface ChatContext {
  sessionId: string;
  caseId?: string | null;   // 把某个 Case 带进对话
}

export interface ChatDelta {
  text?: string;            // 增量正文（Markdown）
  done?: boolean;           // 本轮结束
  error?: string;           // 错误语义见 §5
}

export interface ChatAdapter {
  readonly id: "mock" | "http";
  readonly label: string;   // 状态行文案：「本地演练」/「后端 /api/chat」
  readonly live: boolean;   // false → 状态行显示「后端未接入」
  send(input: string, ctx: ChatContext, signal?: AbortSignal): AsyncIterable<ChatDelta>;
}
```

约定：

1. `send` 返回**异步迭代器**，前端 `for await` 逐块追加到当前 assistant 消息（流式渲染）。
2. 必须最终 yield 一次 `{ done: true }`（前端据此关掉「正在生成…」）。
3. `signal.aborted` 时尽快停止并 `yield { done: true }`（第二期接「停止生成」按钮）。
4. 一次 `send` 期间前端禁止重复提交（`sending` 锁）。

---

## 3. 会话与消息模型（`stores/chat.ts`）

```ts
ChatMessage { id; role: "user" | "assistant"; text; created_at; streaming?; error? }
ChatSession { id; title; created_at; updated_at; case_id?; messages: ChatMessage[] }
```

- 持久化：`localStorage` 键 `iqe.chat.sessions.v1`，**上限 50 个会话**；写入失败（隐私模式/配额）只降级为内存态，不报错。
- 会话标题：首条用户消息前 28 字。
- 状态（侧栏 8px 状态点）：`running`（有消息正在流式，蓝） / `unread`（最后一条是用户发的，橙＝待回应） / `done`（最后一条是助手，绿）。
- 会话状态是**前端本地概念**，后端接入后应换成服务端会话 id（见 §4 的 `session_id` 语义）。

---

## 4. 待实现的后端接口（第一期最小集）

### `POST /api/chat`

请求：

```json
{ "session_id": "mq3x9k2a", "message": "最近哪些 Case 被 blocked？", "case_id": null }
```

响应：`Content-Type: text/event-stream`，每条事件一行 `data:`，事件间空行分隔：

```
data: {"text":"我查了最近 24h 的"}

data: {"text":"Case 台账…"}

data: [DONE]
```

- 结束事件也允许 `data: {"done":true}`；`[DONE]` 与 `{"done":true}` 都视为结束。
- 错误：HTTP 4xx/5xx（普通 JSON `{"detail": "..."}`）**或**流内 `data: {"error":"..."}`；两者都允许。
- 鉴权：与现有 `/api/*` 一致（当前无鉴权，若后续加 token 走同源 cookie，不改契约）。

### 后续可加（不在第一期）

| 接口 | 用途 |
| --- | --- |
| `GET /api/chat/sessions` | 服务端会话列表（替换 localStorage 持久化） |
| `GET /api/chat/sessions/{id}/events` | 「会话轨迹」Tab：把每次工具调用/重放按时间线还原 |
| `POST /api/chat/sessions/{id}/cancel` | 停止生成 |

---

## 5. 错误语义（UI 表现）

| 情况 | 适配器 yield | 页面表现 |
| --- | --- | --- |
| 网络不可达 / 后端没起 | `{ error, done: true }` | 助手气泡下方红字 `--danger`，会话仍保留用户输入 |
| 4xx（参数/权限） | `{ error: "HTTP 400 …", done: true }` | 同上 |
| 流内单条事件解析失败 | `{ error: "无法解析事件：…" }`（不结束流） | 红字，流继续 |
| 正常结束 | `{ done: true }` | 「正在生成…」消失，状态点转绿 |

原则：**不许静默吞错**。mock 阶段的错误也只可能来自适配器自身。

---

## 6. mock 适配器的边界（不许越界）

- 回复由 `draftReply()` 规则生成：命中关键词就给出**内部页面链接**（`/tasks` `/plans` `/scans` `/reports` `/ops` `/settings` `/dashboard`），否则给能力清单。
- 每块 24 字符、间隔 18ms，模拟流式；**不声称**任何数据来自后端。
- 每条回复第一行固定声明：`（本地演练：这个回复由前端 mock 适配器生成，**未接入模型与后端 /api/chat**。）`
- mock 不许调 `/api/*` 取真数据来「扮演」模型结论；要展示真实数据请去对应功能页。
- 正文里的内部链接由 `ChatPage.onBodyClick` 拦截并 `router.push`（避免整页刷新）；外链放行。

---

## 7. 接线验收清单（后端真实现时逐条勾）

1. `VITE_CHAT_BACKEND=http` 构建，状态行变成 `后端 /api/chat · 后端 /api/chat`，不再出现「后端未接入」。
2. 提问后正文逐块出现（不是整段一次性出现）。
3. `make ui-check` 增加 `POST /api/chat` 契约断言（返回 event-stream、结束事件存在）。
4. 「会话轨迹」Tab 从占位换成真实时间线。
5. 会话持久化迁移到服务端后，删除 `localStorage` 写入路径并在 `AGENTS.md` §7 标注。
6. 聊天页仍是 A 型 680 列 + Composer（规范 §5.9）：不许因为接入后端就改布局。
