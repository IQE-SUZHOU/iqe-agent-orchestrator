# 聊天页接口契约

**状态：前端已接线。** 首页 `/` 是聊天页，缺省走真后端 `POST /api/chat`（SSE 流式）；
页面挂载时还会探测 `GET /api/chat/health`，探测明确失败就在状态行写明「助手未启用」并退回本地演练。
这个文件定义前后端怎么接上——改聊天行为先改这里。

---

## 1. 前端侧既有边界

```
src/api/chat.ts        ChatAdapter / ChatDelta / ChatContext + 助手探测 —— 唯一的后端边界
src/stores/chat.ts     会话与消息状态（模块级单例 + localStorage 节流落盘）
src/pages/ChatPage.vue A 型页面 + Composer（规范 §4.1 §5.9）
```

页面**只依赖 `ChatAdapter`**，不知道 mock 还是 http；也不许在页面里直接 `fetch("/api/chat")`。

开关有两层，各管各的事：

```bash
VITE_CHAT_BACKEND=mock npm run build   # 只有显式 mock 才是本地演练
# 缺省（不设）→ httpAdapter（真后端）
```

- **构建期**：缺省必须是真后端。`dist` 是构建期产物（镜像里 `npm run build` 烧进去），
  缺省若是 mock，线上想启用助手就得重打镜像。
- **运行时**：`GET /api/chat/health` 探测结果决定实际用哪个适配器（见 §4.2）。
  探测明确失败 → 退回 mock 并在状态行显示「助手未启用：原因」；探测还没回来 → 显示「检测中」。
  **不许静默假装成功**，也不许把「还没探测出来」写成「未启用」。

---

## 2. 适配器签名（当前实现）

```ts
export interface ChatContext {
  sessionId: string;
  taskId?: string | null;   // 把某个任务带进对话；wire 上的字段名是 subtask_id（见 §4.1）
  model?: string | null;    // 本轮用哪一份模型：模型池里的名字；空 = 跟随默认（iqe-active）
}

export interface ChatTraceStep { kind?: string; name: string; at?: string }  // at 已归一成 ISO
export interface ChatUsage { input_tokens?: number; output_tokens?: number; total_tokens?: number; elapsed_ms?: number }
export interface ChatMeta {
  provider?: string; model?: string; new_session?: boolean;
  queued_ms?: number;     // 助手槽满时这一轮排过队：等了多久（没排队就不会出现）
  ahead_turns?: number;   // 排到它之前已有多少轮在跑或先排队
}

/** 安静期的一口事实（中继与 `: ping` 同时发的状态帧）。只有数字与工具名：话由界面按语言说。 */
export interface ChatProgress {
  elapsed_s?: number; quiet_s?: number; chars?: number; reasoning_chars?: number;
  tools?: number; last_tool?: string | null;
}

export interface ChatDelta {
  text?: string;            // 增量正文（Markdown）
  reasoning?: string;       // 思考增量：默认不渲染成正文
  trace?: ChatTraceStep | ChatTraceStep[];  // 外部调用，按到达顺序存进当前 assistant 消息
  usage?: ChatUsage;        // 本轮 token 用量与耗时
  meta?: ChatMeta;          // 本轮模型身份 / 服务端上下文是否重开
  stopped?: boolean;        // 本轮被停掉（不是故障）
  done?: boolean;           // 本轮结束
  error?: string;           // 错误语义见 §5
  progress?: ChatProgress;    // 安静期进度（中继的状态帧）：只在流式期间有意义
  hint?: string;              // 跟在 error 后面的一句「接下来该怎么办」
  recoverable?: boolean;      // 这一轮的结果可以从服务端台账取回
  detail?: string;            // 浏览器/传输层原话：给排障看，不当界面结论
}

export interface ChatAdapter {
  readonly id: "mock" | "http";
  readonly label: string;   // 状态行文案：「本地演练」/「后端 /api/chat」
  readonly live: boolean;   // false → 状态行显示未接入后端
  send(input: string, ctx: ChatContext, signal?: AbortSignal): AsyncIterable<ChatDelta>;
}
```

约定：

1. `send` 返回**异步迭代器**，前端 `for await` 逐块追加到当前 assistant 消息（流式渲染）。
2. 必须最终 yield 一次 `{ done: true }`（前端据此关掉「正在生成…」）。
3. `signal.aborted` 时尽快停止并 `yield { stopped: true, error: "已停止生成…", done: true }`；
   **不许**把主动 abort 报成网络错误。前端据此在消息上标「已中断」并保留已收到的正文。
4. 一次 `send` 期间前端禁止重复提交（`sending` 锁）；`stop()` 只 abort 当前请求。
5. **向后兼容**：帧里出现 `ChatDelta` 没登记的键，解析时忽略，不许报错、不许中断这一轮。
   后端加字段不需要前端先改；前端要消费新字段才加类型。

---

## 3. 会话与消息模型（`stores/chat.ts`）

```ts
ChatMessage {
  id; role: "user" | "assistant"; text; created_at; streaming?; error?;
  reasoning?: string;        // 思考增量：只累加存档，当前不吃进正文（页面没有思考块时不要假装渲染了）
  trace?: ChatTraceStep[];   // 本轮外部调用（会话轨迹 Tab 按它渲染）
  model?: string;            // 本轮实际模型（meta 帧）
  interrupted?: boolean;     // 本轮被停止：正文保留 + 明确标注
  contextReset?: boolean;    // 服务端上下文重开过（meta.new_session 且此前有历史消息）
  usage?: ChatUsage;         // 本轮用量
  progress?: ChatProgress;     // 安静期进度；本轮收尾清掉（留下来就是过期的「正在跑」）
  hint?: string;               // 「接下来该怎么办」，不是第二句错误
  recoverable?: boolean;       // 给不给「取回这一轮结果」按钮
  recovered?: boolean;         // 已取回：不再给按钮，红字换成事实
  queuedMs?: number;           // 这一轮排过队：等了多久（来自 meta.queued_ms）
  aheadTurns?: number;         // 前面有几轮（来自 meta.ahead_turns）
  browserDetail?: string;      // 浏览器原话（Firefox 的 "Error in input stream" 这类）
}
ChatSession { id; title; created_at; updated_at; task_id?; model?: string | null; messages: ChatMessage[] }

- `session.model`：这个会话点名的那一份（模型池里的名字）；空 = 跟随默认那一份。
  选择会记到 `localStorage["iqe.chat.model.v1"]`，新会话沿用它；发请求时进 `ChatContext.model`。
```

- 持久化：`localStorage` 键 `iqe.chat.sessions.v1`，**上限 50 个会话**；写入失败（隐私模式/配额）只降级为内存态，不报错。
- **落盘是节流的**（约 300 ms 合并一次）：流式期间每个 token 都会改 `sessions`，
  逐 token 做一次「最多 50 个会话」的全量 `JSON.stringify` 是同步大活，主线程被它抢走就会掉帧。
  一轮结束、删除会话、聊天页卸载前各补写一次，所以最多丢 300 ms 的增量。
- 会话标题：首条用户消息前 28 字。
- 状态（侧栏 8px 状态点）：`running`（有消息正在流式，蓝） / `unread`（最后一条是用户发的，橙＝待回应） / `done`（最后一条是助手，绿）。
- 会话状态是**前端本地概念**，后端接入后应换成服务端会话 id（见 §4.1 的 `session_id` 语义）。

---

### 3.1 会话各自一条槽（切换会话互不影响）

`stores/chat.ts` 里的门按会话记账：`busy: Record<sessionId, { aborting }>` 加 `aborts: Map<sessionId, AbortController>`。
为什么不能是一个全局 `sending`：会话在服务端本来就各自一个 agent（各自的上下文），界面上一旦只有一个
「正在发送」，B 在跑就会锁掉 A 的输入框，A 的「停止」还会去断 B 那一轮。

| 事实 | 界面表现 |
|---|---|
| `busyNow` = **当前在看**的那个会话在跑 | 输入框与发送钮 disable、「停止」钮出现——只看这一条 |
| `sending` = 任意会话在跑 | 状态行加「另有 N 个会话正在跑」；侧栏对应那行圆点是 running |
| `stop(sessionId?)` | 不传就是停当前这一轮，别的会话照跑。侧栏**不给**每条会话一个停止钮：停错会话比不停更难发现 |
| 同一会话第二条提问 | 挡住：助手那边同一会话必然排队串行（两条提问进同一个 agent 会让答案错配） |
| 删一个正在跑的会话 | 先 abort 它那一轮再删：不许继续往一个已经不在列表里的对象上追加正文 |
| 正在跑时换模型 | 挡住：换模型在助手那边等于重开这个会话（旧 agent 被 dispose、`meta.new_session: true`），流到一半换等于把上下文抽掉 |
| 刚发布的那一份，第一句就点名 | 助手可能先撞一次「不认」再**现问一次编排层网关**并就地重跑这一句：于是这一轮会有**两条 `meta`**（正文仍只有一份，不是重复回答）。没有现问过网关就失败的情况才会看到「助手没有声明模型…」那句，它现在会说清楚网关当时发布的是哪几份 |
| 落盘时 `streaming: true` 被原样读回 | 落成「这一页刷新时那条流断了」并给出「取回这一轮结果」；不许留一条没人听的流和一个永远转着的圆点 |

排队那一侧：助手排到之后在 `meta` 里带 `queued_ms` / `ahead_turns`，存进 `ChatMessage.queuedMs / aheadTurns`，
气泡下面一行小字「这一轮排了 14 秒才开口（前面有 2 轮）」。**安静期与排队是两件事**：
前者靠 `status` 帧说「还在等、已等多久」，后者是已经排到之后才知道的事实。

## 4. 后端接口

### 4.1 `POST /api/chat`

请求：

```json
{ "session_id": "mq3x9k2a", "message": "最近哪些任务被 blocked？", "subtask_id": null, "model": "本机 Qwen（低温精简）" }
```

| 字段 | 必填 | 约束 | 语义 |
| --- | --- | --- | --- |
| `message` | ✅ | 1–4000 字符 | 问题原文。超长直接 422，不会静默截断 |
| `session_id` | ❌ | ≤64 字符 | 页面会话 id；送 `null` 让助手新建一个，新 id 在首帧 `meta` 里回来 |
| `subtask_id` | ❌ | ≤64 字符 | 本轮问题绑定的任务 id，**只作为上下文拼进问题文本**，后端不据此改任何数据 |
| `model` | ❌ | ≤128 字符 | 本轮用哪一份模型：`GET /api/llm/config` 里 `models` 的某个键，或 `iqe-active`（默认那一份）。缺省 = 不指定，服务端走启动配置。**名字必须在助手侧已声明**，否则这一轮报「助手没有声明模型 X」，不会静默换一份 |

命名换代说明：这个字段以前叫 `case_id`（编排层把 Case 改名为 Task/Subtask 之后，代码早已发的是
`subtask_id`，文档滞后至今）。现在**只认 `subtask_id`**，`case_id` 不再出现在请求里；
前端模型里那个字段仍叫 `taskId`（对齐 `api/types.ts`），由适配器映射成 `subtask_id`。

响应：`Content-Type: text/event-stream`，每条事件一行 `data:`，事件间空行分隔，结束用 `data: [DONE]`。
服务端在等待时还会吐注释行（`: ping`）——它不是帧，见下面「注释行不是帧」。

#### 帧类型

| 帧 | 含义 | 前端行为 |
| --- | --- | --- |
| `data: {"meta":{"provider":"local-jsd-flash-next","model":"qwen3.8-flash-next-iq3_xxs","new_session":true}}` | 本轮模型身份；`new_session: true` = 服务端上下文重开 | 记到当前 assistant 消息；若该会话此前已有历史消息，气泡顶部显示「服务端上下文已重置…」 |
| `data: {"meta":{…,"queued_ms":14000,"ahead_turns":2}}` | 这一轮排过队（助手槽满） | 存进 `queuedMs/aheadTurns`，气泡下面一行小字说等了多久、前面有几轮；没排队就没有这两个键，不许凭空造 |
| `data: {"text":"正文增量"}` | 正文增量（Markdown） | 逐块追加并渲染 |
| `data: {"reasoning":"思考增量"}` | 思考增量（可选） | 累加到 `ChatMessage.reasoning`，渲染成正文上方的**折叠思考块**（`<details>`），**不进正文**：思考链不是结论 |
| `data: {"trace":{"kind":"tool","name":"web_fetch","at":1733385600}}` | 一次外部调用 | 按顺序存进当前 assistant 消息 →「会话轨迹」Tab |
| `data: {"usage":{"input_tokens":123,"output_tokens":45,"total_tokens":168,"elapsed_ms":8123}}` | 本轮用量与耗时 | 存进消息，轨迹 Tab 那轮末尾显示（有则显示） |
| `data: {"status":{"elapsed_s":42.3,"quiet_s":5.0,"chars":0,"reasoning_chars":1200,"tools":2,"last_tool":"web_fetch"}}` | 安静期进度事实（与 `: ping` 同时发） | 写进 `ChatMessage.progress`，把「正在生成…」换成「正在跑 web_fetch…已 42 秒」这类一句话；本轮收尾清掉 |
| `data: {"error":"可读的错误文案"}` | 流内错误 | 助手气泡下方红字（`--danger`），这一轮可以继续 |
| `data: {"done":true}` 或 `data: [DONE]` | 本轮结束 | 关掉「正在生成…」，状态点转绿 |

- `trace.at` 给 epoch 即可（秒或毫秒都行，适配器按 `1e11` 阈值归一成 ISO）。
- 一次 `trace` 帧给单个对象或数组都接受。
- **扩展字段向后兼容原则**：以上之外的任何键（例如以后加 `{"citation":…}`）前端必须忽略而不是报错；
  不认识的新帧类型同样只许忽略。前端只消费自己登记过的键。
- 结束事件也允许 `data: {"done":true}`；`[DONE]` 与 `{"done":true}` 都视为结束。
- **注释行不是帧**：上游一段没东西时，服务端会补一行 `: ping`（节拍由 `DSH_KEEPALIVE_S` 控制，默认 5 秒，`0` 关掉）。
  SSE 的注释行不承载数据，前端解析只处理 `data:` 开头的行——`api/chat.ts` 现在就是这么写的，所以**前端无需动作**；
  但它也不许把注释行当成「解析失败」弹一条红字。页面想的话可以据此把「正在生成…」说成「服务端还在取数」。
- **安静期要有能读的一口**：只有 `: ping` 的安静期在界面上和断流一模一样（线上就是这么被读成失败的）。所以中继在补注释帧的同时补一帧 `status`；界面那句话由 `chat.progress*` 这几个键说，后端只给数字与工具名。`DSH_KEEPALIVE_S=0` 时两者一起关。
- **断流文案不许是浏览器原话**：Firefox 报 `TypeError: Error in input stream`、Chrome 报 `network error`，说的都是「我这边连接断了」。原样甩给用户会遮住最要紧的一句：这一轮在服务端往往还在跑、**已经发生的写也不会撤回**。所以界面说「浏览器把这一条流断了」+ 一句「先别重发『确认』」，原话只进 `browserDetail` 那行小字给排障看。
- **断流以后可以取回，不必重问**：中继在页面先挂后后台陪跑最多 `DSH_CHAT_DRAIN_S` 秒把这一轮读完并落 `chat_turns` 台账；页面给「取回这一轮结果」按钮（`GET /api/chat/turns`）。取回只补不覆盖，`partial=true` 必须显示成不完整。
- **界面报「流中断」时先看服务端那一行**：中继每一轮都落一行 `助手转发完成：… 结果=… 存档=…`。`结果=客户端先挂` = 断在浏览器/网络这一跳（页面关了、点了停止、浏览器自己掐流），`结果=助手不可达` / `上游报错` = 断在助手服务那一跳。过去这一条完全静默，只能靠猜。
- 错误：HTTP 4xx/5xx（普通 JSON `{"detail": "..."}`）**或**流内 `data: {"error":"..."}`；两者都允许。
- 鉴权：与现有 `/api/*` 一致（当前无鉴权，若后续加 token 走同源 cookie，不改契约）。

### 4.2 `GET /api/chat/health`（运行时开关）

```
200 {"ok":true,"provider":"local-jsd-flash-next","model":"qwen3.8-flash-next-iq3_xxs","upstream_ok":true}
503 {"ok":false,"error":"助手未启用：未配置助手服务地址"}
404 / 405   # 这份构建的后端根本没有这个路由
```

前端 `probeAssistant()`（聊天页挂载时调用一次，4 秒 `AbortController` 超时）据此决定：

| 探测结果 | 用的适配器 | 状态行 |
| --- | --- | --- |
| `ok: true` | httpAdapter | `助手已启用：{model}` |
| `ok: false` / 503 / 404 / 405 / 超时 / 网络不通 | mockAdapter（退回本地演练） | `助手未启用：{原因}（退回本地演练）` |
| 还没探测完 | httpAdapter | `助手状态：检测中…` |

页头那行分开说：`/readyz` 通过只叫「服务就绪」，聊天通道接入与否是另一件事。

### 4.3 `GET /api/chat/turns`（断流以后把那一轮取回来）

```
GET /api/chat/turns?session_id=<页面会话 id>&limit=5   # 1..50，默认 10，新的在前
200 {"ok":true,"turns":[{"question","answer","reasoning","tools":[…],"usage":{…},"outcome","error","partial","elapsed_s",…}]}
503 {"ok":false,"error":"聊天台账没启用：编排层没有可用的库"}
```

`fetchTurns()` 在台账取不到时返回 `null`（不是空数组）：界面据此说「取不回」，不能说成「服务端什么都没跑」——这两件事必须分开，跟 §4.2 里「还没探测」与「明确未启用」不能混是同一条原则。

### 后续可加（不在第一期）

| 接口 | 用途 |
| --- | --- |
| `GET /api/chat/sessions` | 服务端会话列表（替换 localStorage 持久化） |
| `GET /api/chat/sessions/{id}/events` | 跨轮/跨重启的历史轨迹回放（当前轨迹只在本次会话历史里） |
| `POST /api/chat/sessions/{id}/cancel` | 服务端侧停止生成（当前只有前端 abort） |

---

## 5. 错误语义（UI 表现）

| 情况 | 适配器 yield | 页面表现 |
| --- | --- | --- |
| 网络不可达 / 后端没起 | `{ error, done: true }` | 助手气泡下方红字 `--danger`，会话仍保留用户输入 |
| 4xx（参数/权限） | `{ error: "HTTP 400 …", done: true }` | 同上 |
| 助手未启用（探测失败） | 不发请求：适配器退回 mock | 状态行 `助手未启用：{原因}（退回本地演练）`，回复第一行仍是本地演练声明 |
| 用户点「停止生成」 | `{ stopped: true, error: "已停止生成（此前收到的正文保留）", done: true }` | 灰字「已停止生成…」，**已收到的正文保留**，消息标 `interrupted`，不用红字 |
| 流内单条事件解析失败 | `{ error: "无法解析事件：…" }`（不结束流） | 红字，流继续 |
| 浏览器把流掐了（`reader.read()` 抛非 abort 错） | `{ error, hint, recoverable: true, detail, done: true }` | 红字「浏览器把这一条流断了」+ 灰字「先别重发『确认』」+ 一行浏览器原话 + 「取回这一轮结果」按钮 |
| 取回时台账不可用 / 没有记录 | 写进 `msg.hint`，按钮消失 | 明确说「取不回」，不装作「没有结果」 |
| 正常结束 | `{ done: true }` | 「正在生成…」消失，状态点转绿 |

原则：**不许静默吞错，也不许把主动停止说成故障**。mock 阶段的错误也只可能来自适配器自身。

---

## 6. mock 适配器的边界（不许越界）

mock 只允许在两种情况下出现：构建期显式 `VITE_CHAT_BACKEND=mock`，或运行时探测明确失败（此时状态行必须写「助手未启用」）。

- 回复由 `draftReply()` 规则生成：命中关键词就给出**内部页面链接**（`/tasks` `/plans` `/scans` `/reports` `/ops` `/settings` `/dashboard`），否则给能力清单。
- 每块 24 字符、间隔 18ms，模拟流式；**不声称**任何数据来自后端。
- 每条回复第一行固定声明：`（本地演练：这个回复由前端 mock 适配器生成，**未接入模型与后端 /api/chat**。）`
- mock 不许调 `/api/*` 取真数据来「扮演」模型结论；要展示真实数据请去对应功能页。
- 正文里的内部链接由 `ChatPage.onBodyClick` 拦截并 `router.push`（避免整页刷新）；外链放行。

---

## 7. 接线验收清单（逐条勾）

1. [ ] 缺省构建（不设 `VITE_CHAT_BACKEND`）即走 httpAdapter：状态行显示 `助手已启用：{model}`，不出现「本地演练」。
2. [ ] `VITE_CHAT_BACKEND=mock` 构建：状态行显示 `助手通道：本地演练（构建时固定）`，回复第一行仍是本地演练声明。
3. [ ] 提问后正文逐块出现（不是整段一次性出现）——若整段才出现，多半是写消息时绕过了 reactive 句柄（见 `stores/chat.ts` 注释）。
4. [ ] 后端未配置助手服务时（503）：状态行写明「助手未启用：未配置助手服务地址（退回本地演练）」，页面退回本地演练而不是转圈或红字报错。
5. [ ] 后端没有 `/api/chat/health` 路由（404/405）时同样是「助手未启用」，不是「网络错误」。
6. [ ] 探测超过 4 秒未回：状态行显示超时原因并退回本地演练（不许无限期「检测中」）。
7. [ ] 「停止」按钮能立刻断流：发送中按钮变成停止钮，点击后 fetch 被 abort、`streaming` 落回 false、已收到正文保留、消息显示「已停止生成…」而不是网络错误红字。
8. [ ] `trace` 帧按到达顺序进「会话轨迹」Tab：序号 + 工具名 + `hh:mm:ss`，且 Tab 按当前选中会话渲染（切会话立刻换内容）。
9. [ ] 轨迹 Tab 显示该轮的 model 名与 usage（后端给了才显示）；没有 trace 数据的轮次显示「这一轮没有外部调用」，而不是「需要后端 /api/chat」。
10. [ ] `meta.new_session: true` 且该会话此前有历史消息 → 该气泡顶部有灰色小字「服务端上下文已重置（此前的结论只存在于本条会话历史里）」。
11. [ ] 流式期间不逐 token 落盘：状态行/正文不卡顿（localStorage 写入约每 300 ms 一次，一轮结束与页面卸载前各补一次）。
12. [x] `POST /api/chat` 请求体是 `{session_id, message, subtask_id}`（不再有 `case_id`）。断言落在三处：
    `tests/unit/test_chat_api.py`（帧序、结束事件、错误语义）、`tests/contract/test_chat_contract.py`（前端送的键与文档字段对后端成立）、
    `openHarness/deploy/verify-exposure.sh` 第 8 节（对着在跑的编排层真发一问：验事件流、验收尾、验流里没有 token）。
    `make ui-check` 查的是编排层自己的契约，这一族不在它的作用域里。
13. [ ] 帧里塞一个前端不认识的键（如 `{"citation":"x"}`）：界面不报错、正文照常流完。
14. [ ] 所有新增文案 zh/en 成对（`npm run i18n-check` 全绿），界面里没有硬编码中文。
15. [ ] 聊天页仍是 A 型 680 列 + Composer（规范 §5.9）：不许因为接入后端就改布局。
16. [ ] 会话持久化迁移到服务端后，删除 `localStorage` 写入路径并在 `AGENTS.md` §7 标注。

17. [ ] 两个会话同时在跑：各自一条流、各自收自己的字；A 会话的「停止」不断 B 会话那一轮（状态行写出「另有 N 个会话正在跑」）。
18. [ ] 同一会话连问两轮：第二轮正文仍是逐块出现（不是整段补一帧），且 `meta.new_session: false`（上下文没被拆）。
19. [ ] 助手排队：气泡上有「排了 N 秒才开口（前面有 M 轮）」；排队期间安静期的状态帧仍在说「还在等」。
20. [ ] 刷新页面后：此前正在流的那一条变成「这一页刷新时那条流断了」并带「取回这一轮结果」按钮，侧栏圆点不再常驻 running。
