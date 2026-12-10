# LLM 配置贯通：IQE 发布 → DSH 使用 → 两侧界面同步

状态：**设计定稿（待实施）** · 分支 `feature/jsd_openHarness` · 2026-12-08
目标：IQE 在设置页里配的模型（模型池 + 默认那一份）成为 DSH 的模型配置，**IQE 改完发布，DSH 不重启就用上**，并且两侧界面都能看见「现在用的是哪一代、哪一份」。

---

## 1. 已查实的事实（设计的地基）

### 1.1 IQE 侧现状

| 事实 | 证据 |
|---|---|
| 四个端点已存在：`GET/POST /api/llm/config`、`GET /api/llm/config/history`、`POST /api/llm/config/rollback` | `orchestrator/src/iqe_orchestrator/app.py:1578/1604/1621/1648` |
| `GET` 没发布过时回 **200** + `published=false`/`doc=null`（注释明确：事实不是错误） | `app.py:1581-1585` |
| `GET` 的 `doc` 里 **api_key 是原值**（`llm_publish.current()` 直接给存回来的 doc，没打码） | `app.py:1586-1597`、`llm_publish.py:46-48` |
| `history` 与 `GET /api/config` 的 `llm` 摘要**打码** | `app.py:1643`（`llmc.mask_doc`）、`app.py:1675` |
| 未提交增量已经加了模型池：schema 新增 `models`/`active`，`validate_doc()` 把 **`models[active]` 展开重写 `defaults`**（客户端传什么都不算），并新增 `model_names()/active_model()/resolve_model()`，`mask_doc()` 覆盖 `models`，`status()` 带池名单与 active | `common/llm_config.py` 未提交 hunk；测试 `test_models_pool_derives_defaults_from_active` 等 |
| 总线：12 条 `q.cfg.<mode_key>`，`x-max-length=1` + drop-head，整份文档全量下发 | `bus_config.py` / `tools/migrate_bus_to_modes.py` |
| **agent 侧完全不消费 `models` 池**：`agents/src/iqe_agents/**` 里没有任何 `resolve_model`/`model_names`/读 `doc["models"]` | grep 全仓，仅 schema 文件命中 |

### 1.2 前端侧现状（未提交，`web-ui/`）

- 新文件：`SettingsModelsPanel.vue`(620 行)、`ModelProfileCard.vue`(540 行)、`modelsDraft.ts`(16 行)；改动：`api/client.ts`(+4 封装)、`api/types.ts`(+5 interface)、`SettingsDialog.vue`、`i18n/dicts/settings.ts`(+72 key)。
- 面板只做两件事：`onMounted → GET /api/llm/config`；点「发布」→ `POST /api/llm/config`，body `{doc:{defaults: {...models[active]}, models, active, agents 透传}, note}`；`noop` → 提示「内容无变化」；失败 → 直接显示 `ApiError.message`（取响应体 `detail` 字符串）。
- `GET /api/llm/config/history` 与 `/rollback` **有封装但没有界面入口**。
- **api_key 的关键行为**：卡片里 `apiKey = ref("")`（第 89 行）——**从不回显真实密钥**；提交时（第 174-177 行）没输入就回传 `props.initial.api_key`（也就是 GET 里拿到的那个值）；列表行用 `hasKey()` 显示「已存密钥/未存」两个状态；文案 `settings.models.fieldApiKeyKeep = 留空表示保持现有密钥（显示为 ***）`、`fieldApiKeyHint = 页面与发布历史里一律打码为 ***`。
- 前端请求**不带任何鉴权头**（同源 cookie 域），也没有超时。

### 1.3 DSH 侧模型配置的真实机制（实测 + 读源码）

| 通道 | 能否运行时改 provider/模型 | 证据 |
|---|---|---|
| `settings.yaml` | ❌ 启动时注册，改了必须重启 | 技能 `dsh-ai-model-config`；`llm-pi-ai` 在启动装配里注册路由 |
| `cordis.patch.yml` 里写 `providers:`（我们三档 profile 就是这么配的） | 装载时生效；**改文件不会自动热生效** | 实测：克隆一路 provider + 把 `agent-default-model.provider` 指过去，90 s 内 `/health.provider` 不变、pid 不变、stdout 0 字节 |
| `ctx.settings.update` / `ctx.configEditor.edit`（DSH 自己的运行时写通道） | ❌ 对**带 `!!js` 的行**必拒：`$.providers.local-jsd-flash-next.baseURL expected string but got [object Object]`（先校验后 `resolveConfig`，`dsh-settings:503-508`、`dsh-config-editor:82-83`） | 2026-12-10 实测，见 §7 |
| `dsh-hmr` 文件监听 | 代码里确实监听 `profile.patchPath` 与 `join(profile.home, "cordis.patch.yml")`，且带 `appReady` 前置与 `readProfileManifest` 判定 | `dsh-hmr/lib/index.js:340-376`；但**我们的助手档实测没触发 reload** |
| DSH GUI 的模型设置（运行时通道） | ✅ 走 `cosmokit.volatile.write` + `remote.llm`/`remote.settings`/`remote.credentials` → `loader/volatile-update` → `llm-pi-ai` 的 `ensureRegistrationFacts()` → **`registration.replace(routes)`** | `dsh-llm-pi-ai/lib/index.js:2614-2631`、`dsh-client-ui-settings-models/lib/client.js` |
| `agent-default-model` 插件的 `provider`/`model` | ✅ 两个字段都是 `.volatile()` | `dsh-agent-default-model/lib/index.js:21-24` |

**由此得出两条硬约束**：

1. IQE 不能靠「写 DSH 的配置文件」实现热加载——文件监听在这套部署里不可靠。
2. 要让 DSH 侧真正免重启地跟着 IQE 走，必须让 **DSH 的 provider 定义本身不随模型池变化**，把「用哪份模型」的决定权移到 IQE 的请求处理里。

---

## 2. 设计决定

### 2.1 主路：IQE 内建 OpenAI 兼容「模型网关」，DSH 只配一路静态 provider（P0）

```
DSH (provider iqe-llm, model iqe-active, 一次配好不再改)
      │  POST {IQE}/api/llm/gateway/v1/chat/completions
      ▼
IQE 网关 ──读当前 published 那一代──► 选 models[active]（或 body.model 指定的池内名字）
      │  注入 api_key、改写 model 字段为真实模型名、按需改 baseURL
      ▼
真实推理端点（Strata / ollama / 第三方）  ──流式原样回传──► DSH
```

为什么这样能达成「DSH 热加载」：DSH 侧的 provider/模型列表**恒定**（`iqe-llm` / `iqe-active`），DSH 不需要知道池里有几份；IQE 每次请求现读现路由。IQE 设置页点「发布」的下一秒，DSH 的下一次请求就走到新模型 —— 免重启、免改文件、免 RPC 握手，语义上就是热加载。

网关契约（新增）：

| 端点 | 语义 |
|---|---|
| `GET /api/llm/gateway/v1/models` | 列出当前代可用模型：固定 `iqe-active`，加上池内名字（`models` 的 key，原样含中文）；每个带 `owned_by: "iqe:<version>"` 让 DSH 侧一眼看出用的是哪一代 |
| `POST /api/llm/gateway/v1/chat/completions` | OpenAI 兼容。`model` 取 `iqe-active` 或池内某个名字；`stream` 支持 SSE 直通（**不缓冲、不压缩**）；上游失败 → `502`，超时 → `504`，未发布过 → `503`，`model` 不在池里 → `400` |
| `GET /api/llm/gateway/status` | 网关自述：当前 `version/sha/active`、上游端点（**host 打码**）、各消费方 `last_seen`（见 2.4） |

安全边界：网关**只在 loopback/内网**可达（沿用现有 webserver 绑定与 token 口径），api_key **永不出现在响应里**，只出现在 IQE→上游的请求头里；网关的 upstream host 在状态端点里打码成 `host:port` 不含 path 与 key。

### 2.2 api_key 口径：「留空=保持」哨兵（已实施）＋「读法打码」（需要一道内网门槛，未实施）

> 实施时发现一条硬约束：`common/llm_config.py:350` 里 **agent 的 HTTP 兜底退路就是 `GET /api/llm/config`**，而且它的注释写明了「agent 不拿到原值就没法调端点」。所以把这条 GET 直接改成打码，会静默打断 agent 的第二条腿（总线断了就没人拿得到密钥）。打码这件事必须配一道内网门槛（例如 `?include_key=1` 要求 `x-iqe-internal-token`，没配 token 就 503 fail-closed），属于 P1；本轮**只做哨兵继承**，它已经让 UI 的「留空保持」承诺成立。

现状是 `GET` 给原值，而前端明确不回显、且会把拿到的值原样回传。**统一改成**：

- `GET /api/llm/config` 的 `doc` 也走 `mask_doc()` → `api_key` 恒为 `***`（有值）或 `""`（没有）。前端已经兼容：`hasKey()` 判 `***` 为真 → placeholder 显示 `********`；`buildProfile()` 会把 `***` 回传。
- 后端把 `api_key == "***"` 与「省略 `api_key`」都当成**哨兵 = 继承上一代里同名的那份 key**（在 `llm_publish.publish()` 里做，紧挨 noop 指纹计算之前，所以「只改温度不改 key」仍然是 `noop=false` 但 key 不被擦掉）。
- 因此明文密钥**只存在于 PG 的 `config_revisions.doc` 与总线消息里**（内网信任域），HTTP 读法一律打码。这条同时把 `fieldApiKeyHint` 的承诺兑现。

需要单独拍一下的点：如果某份模型确实要把 key 换掉，UI 输入新值即可（不是哨兵）；要把 key **清空**，UI 需要一个显式动作（加一个 `settings.models.fieldApiKeyClear` + 后端接受哨兵 `"-"`）。→ 列入待确认项 Q1。

### 2.3 池变化的两种代价要讲清楚（P1）

| 场景 | DSH 侧要不要动 |
|---|---|
| 改 active（默认哪一份）、改某份的 base_url/model/key/参数 | **不用动**，网关现读现路由 |
| 池里**新增/改名**一份模型，且希望 DSH 侧能指名选它 | DSH 的 provider `models` 数组是静态声明 → 需要一次 `sync-dsh-models` 脚本写 profile + 按 `dsh-restart` 技能安全重启一次（脚本必须复用 `restart-dsh.sh`，不许自己 `pkill`） |
| 池里删一份 | 同上；删之前网关把仍在指名用它请求的消费方记为 `stale-consumer` 并在状态端点里亮出来 |

### 2.4 「两侧界面同步」怎么落地（P1）

- 网关给每次请求记账：消费方标识取 `X-IQE-Client`（DSH profile 里在 provider `headers` 写死 `X-IQE-Client: dsh`），加来源 host，记 `last_seen_at / last_version / last_model`。
- 内存环形 + 落库一张小表 `llm_consumers(client, host, last_version, last_model, last_seen_at)`（迁移 008）。
- 暴露两处：`GET /api/llm/gateway/status` 给排障；`GET /api/config` 的 `llm` 摘要里加 `consumers: [{client:"dsh", version:"llm-…", seen:"…"}]` → IQE 设置页「模型」分区底部一行「DSH 正在用 `llm-0007` / `deepseek`，3 秒前」，直接回答"web 界面同步可用"。

### 2.5 agent 侧的 `models` 池消费（P2，本期只做「不骗人」）

`agents` 侧现在完全不读 `models`（§1.1），而 schema 描述里写着「各消费方自己决定用哪一份」。本期做两件小事：把 `runtime.py` 里 agent 选模型的入口改成显式调用 `resolve_model()`（默认仍取 active，配了 `IQE_LLM_MODEL` 环境变量就按名字挑），并把「我只认 `defaults`」写进 schema 描述与文档，不再暗示已经实现。

---

## 3. 实施计划

| 阶段 | 内容 | 门禁/测试 |
|---|---|---|
| **P0-1** IQE 网关 | 新文件 `orchestrator/src/iqe_orchestrator/llm_gateway.py`：`/api/llm/gateway/v1/models`、`/api/llm/gateway/v1/chat/completions`（流式直通，`httpx.AsyncClient`，沿用 `chat_api._client()` 那类测试接缝）、`/api/llm/gateway/status`；`app.py` 里 `include_router` | `orchestrator/tests/test_llm_gateway.py`：假上游（httpx 替身）锁住 ①active 路由 ②按名字选 ③`stream=true` 分块透传不缓冲 ④未发布 503 ⑤池外 model 400 ⑥上游 4xx/5xx 映射 ⑦超时 504 ⑧响应里不出现 api_key |
| **P0-2** key 哨兵 | `llm_publish.publish()` 里继承上一代 key；`mask_doc` 用于 GET | `test_llm_publish.py` 增：只改温度不擦 key、`"***"` 被继承、显式新值覆盖、省略字段继承 |
| **P0-3** DSH 侧接入 | `openHarness/profiles/webfetch-{min,http,webapi}/cordis.patch.yml` 增 provider `iqe-llm`（`baseURL` 吃 `IQE_ORCH_HOST`，`headers` 带 `X-IQE-Client: dsh`，`models: [iqe-active]`）；保留本机 Strata 那一路作为兜底 | 隔离验收脚本新增第 7 步：scratch 实例 `agent-default-model` 指向 `iqe-llm/iqe-active` → `/v1/chat/completions` 真出话（真打模型） |
| **P0-4** 免重启证明 | 在 IQE 里发布新一代（池里两份模型都指同一台 Strata、不同名字）→ 切 active → **同一个 DSH 进程**下一次请求走新名字（网关状态端点 + 响应 `model` 字段为证） | 一条 E2E 脚本 `openHarness/scripts/test-llm-hotreload.sh`，单路串行、真打模型，失败即 exit 1 |
| **P1** 消费方可见 | 迁移 008 `llm_consumers` 表、记账、`/api/config.llm.consumers`、IQE 设置页那一行（`SettingsModelsPanel.vue` 底部） | 契约测试钉「后端字段 / 前端类型 / 文档」三处（照 `openHarness/tests/guard.test.mjs` 那套跨语言守卫的做法） |
| **P1** 池同步脚本 | `openHarness/scripts/sync-dsh-models.mjs`：读 IQE → 生成 `providers:` 片段 → 写 DSH profile → 提示走 `restart-dsh.sh` | 干跑（`--dry-run`）只打印 diff |
| **P2** agent 消费池 | `runtime.py` 显式 `resolve_model()`；schema 描述改成实话 | `agents/tests/test_runtime_llm.py` 扩展 |
| 文档 | `docs/api/README.md` §14 补网关三条 + api_key 口径改「一律打码」；`docs/api/CHANGELOG.md` 未发布块加条目；`docs/architecture/07-通信契约总表.md` 补 3 行 HTTP + 1 行 PG；`openHarness/skills/iqe-orchestrator-api/SKILL.md` 补 §2.1 读放行 / §2.11 网关写档位 | 四步文档流程 + `make api-audit`（**不许跑 `api-audit-update`**）；`make test / lint / gen-check / typecheck`；前端 `npm run typecheck && npm run i18n-check` |

---

## 4. 需要你拍板的问题

| # | 问题 | 我的推荐 |
|---|---|---|
| Q1 | 清空某个模型的 key 要不要给显式入口 | 给：哨兵 `"-"` + 前端「清除密钥」小按钮 |
| Q2 | DSH 走网关后，本机 Strata 那一路还留不留 | 留作兜底（IQE 挂了 DSH 还能用），但默认模型指向 `iqe-llm` |
| Q3 | 历史/回滚要不要在本期补 UI 入口（后端已有，前端有封装没界面） | 本期补最简版：历史列表 + 一键回滚（放在模型分区右上角「历史」抽屉） |
| Q4 | 网关要不要允许 `model` 指名池外模型（直通任意 base_url） | 不允许，只认池内名字（否则网关变成 SSRF 跳板） |
| Q5 | 消费方记账落库还是只放内存 | 落库（迁移 008）；内存那份只作快速路径 |

## 5. 明确不做

- 不去驱动 DSH 的 WS RPC（`cosmokit.volatile.write`）替 GUI 改 provider：协议与鉴权成本高，且与「IQE 是配置真源」的定位重复。
- 不依赖 cordis 文件监听做热加载（§1.3 实测不可靠）；`sync-dsh-models` 明确要走重启。
- 不动主 worktree `code/` 的实例、不重启 `:3399`/`:3401`、不动 `~/.dsh/profiles` 现网档位（实验一律在 scratch HOME + 备用端口）。
- 不跑 `make api-audit-update`；不自动推分支。

---

## 6. 实施结果（2026-12-08）

| 计划 | 状态 | 证据 |
|---|---|---|
| P0-1 模型网关 | ✅ 落地 | `orchestrator/src/iqe_orchestrator/llm_gateway.py`（3 个端点）＋ `orchestrator/tests/test_llm_gateway.py`（13 条：active 路由、指名选、调用方参数优先、池外 400、停用/没配端点 409、上游 5xx→502 带 `upstream_status`、不可达 502、超时 504、未发布 503、流式逐字节透传、流式上游早失败回干净 JSON、模型列表 `owned_by=iqe:<version>`、状态与消费方记账、**任何响应不含 api_key**、`upstream_url` 补 `/v1`） |
| P0-2 api_key 哨兵 | ✅ 落地（打码读法见 §2.2 的门槛，未做） | `inherit_keys()` 落进两份镜像 `common/llm_config.py`；`llm_publish.publish()` 把继承排在指纹之前；`tests/unit/test_common_llm_config.py` +5 条、`orchestrator/tests/test_llm_publish.py` +1 条（真密钥不被 `***` 擦掉、只改温度仍产生新一代、继承后同内容重发仍 `noop`） |
| P0-3 DSH 接入 | ✅ 落地 | 三档 `cordis.patch.yml` 新增 provider `iqe-llm`（`X-IQE-Client: dsh` ＋ 必需的 `Authorization`）；`DSH_LLM_PROVIDER` / `DSH_LLM_MODEL` 一个旋钮决定助手用哪一路。三档 `--dump-config` 各 98 行插件 / 0 警告 / 0 stderr |
| P0-4 免重启证明 | ✅ 跑通 | `openHarness/scripts/test-llm-hotreload.sh`：同一个 pid `2950912`，网关日志 `iqe-active → 本机 Qwen（2026-12-08.1）` 变 `→ 第二份（2026-12-08.2）`，两轮真问答都正常，消费方记账 `dsh|2026-12-08.1` |
| P1 消费方可见 | ✅ 内存版（落库版未做） | `gateway/status` 的 `consumers`；IQE 设置页「模型」分区多一行现状（`api.llmGatewayStatus()` ＋ 三把 i18n key，typecheck 与 i18n-check 通过） |
| P1 池同步脚本 | ⏳ 未做 | 只有「池里新增/改名一份且希望 DSH 指名选它」才需要；届时要走 `dsh-restart` 技能，不许自己 `pkill` |
| P2 agent 消费池 | ⏳ 未做 | `agents/**` 至今不读 `models`（本轮未动），schema 描述仍在暗示——留给下一轮 |

### 6.1 实施中抓出来的两个真问题

1. **改 DSH 档位文件不会热生效**（§1.3 的实验）。所以「IQE 写 DSH 的 `cordis.patch.yml`」这条路在设计上被否掉，
   实现走网关。顺带一条排障知识：DSH 的日志不在 stdout（scratch 实例 stdout 0 字节），要看
   `.dsh/sessions/<会话>/session.v4.jsonl.zstd` 里的 `assistant/attempt`。
2. **provider 缺凭据来源 = 助手回空话，而且不报错**。首轮 E2E 里 DSH 挂在 `iqe-llm` 上、`/health` 与 `/v1/models`
   都正常，但每次回答是空内容 + 0 token；会话记录里躺着 `No API key for provider: iqe-llm`。
   已锁成 `openHarness/scripts/check-provider-auth.py`，并接进 `oh-selfcontained-check.sh` 的 2.5 步。

### 6.2 门禁现状（诚实版）

`make test` 855 通过 / 49 忽略；`make lint` All checks passed；`make gen-check` ok；
`node --test openHarness/tests/guard.test.mjs` 13 通过；`oh-selfcontained-check.sh` 六步全绿（含 gzip 档）；
前端 `typecheck` 与 `i18n-check` 通过（词典 1127 键 zh/en 成对）。
`make api-audit`：新增的三条网关端点已从「UNDOC（文档没登记）」变成有登记，但仍报 `🆕 ADDED 路径新增`——
它是与 `docs/api/openapi.snapshot.json` 比对的产物，**这条在 HEAD 上就已经存在**（`/api/chat`、`/api/llm/config` 那四条同样在列），
要消掉需要 `make api-audit-update` 刷新基线，而按仓库纪律那一步要等前端确认吸收后才做。

---

## 7. 补充（2026-12-10）：池里新增/撤掉一份模型，也免重启了

§2.3 当时写的代价是「池里新增/改名一份模型，DSH 侧要能指名选它，得重启助手」。这条已经消掉了：
插件 `openHarness/profiles/webfetch-webapi/model-catalog-sync.mjs` 轮询网关 `/v1/models`，把新池写进
**运行中的** `llm-pi-ai` 那一行（`Entry.evaluate` 解 `!!js` → 只换 `providers.iqe-llm.models` → `row.update`）。
实测与全部细节、代价、诊断口径在 [openHarness/README.md §14.6.2](../openHarness/README.md)；
端到端证明是 `openHarness/scripts/test-model-catalog-sync.sh`（6 项全过）。

这里只留对**设计**有影响的一条：§1.3 那两条硬约束仍然成立——文件监听不可靠、IQE 不去写 DSH 的配置文件。
新增的是第三条：**DSH 的运行时写通道不能用在那种带 `!!js` 的行上**。所以 §2.1 的「provider 定义本身不随
模型池变化」这条要补一句：清单仍然可以从 IQE 现读，但**搬运它的插件不能拿那份表达式去重解析**，
必须先把它求成值（用 loader 自己的 `Entry.evaluate`），否则四条运行时通道全断在同一处校验上。
