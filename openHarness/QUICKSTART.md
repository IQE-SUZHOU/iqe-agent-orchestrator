# openHarness · 最小化 DSH（只留 `web_fetch` + skills）落地包

一句话：**DSH 不装任何 web 插件**，模型可见工具只有 `skill` 和 `web_fetch` 两个；网站功能靠 **skill 文档**驱动，问数靠 **skill + `web_fetch` 打虚拟主机 `http://db/`**；对外只提供 **HTTP / SSE / WebSocket / OpenAI 兼容** 四种 API，给别的应用的 Web 前端集成。

完整原理与全部实测数据在同目录 [README.md](README.md)（§10 服务通道、**§10.7 不给 DSH 装 web 插件的前端集成**、§11 问数、§12 装配清单、§12.7 精简依赖树、**§12.9 自带 node_modules 的完整独立交付**、§13 复现命令）。本文件只讲"怎么跑起来"。

> **本目录已经是完整独立运行的**：依赖树有两条来路——本机已有 `runtime/`（裁好的 239 个包 / 87 MB），
> 或者 clone 后由 `vendor/` 里的运行时离线包（11.6 MB tar，dsh 0.2.0-rc.2）解出来：`install.sh` 第 0 步
> 会自动做这件事。目标机**只需要 Node ≥ 22**，不需要 npm registry、不需要 `npm i -g @deepseek-ai/dsh`、
> 不需要 `~/.dsh` 里有任何东西。散文件形态的 `runtime/node_modules` 不入库，入库的是那份 tar（见 [vendor/README.md](vendor/README.md)）。

---

## 0. 目录

```
openHarness/
├── install.sh                 # 装配成本机可用的 DSH_HOME（幂等；缺依赖树时先解 vendor/ 的离线包）
├── runtime/                   # ★ 自带运行时：node_modules（239 包 / 87 MB）+ bin/dsh —— 散文件不入库
│   └── bin/dsh                #   自带 CLI 入口：exec node runtime/node_modules/@deepseek-ai/dsh/lib/bin.js（入库）
├── vendor/                    # ★ 运行时离线包入库处：tar + SHA256SUMS + runtime-manifest.json + README
├── README.md                  # 完整研究报告（1200+ 行，含全部实测）
├── QUICKSTART.md              # 本文件
├── profiles/                  # 三档 profile，模型可见工具都是 skill + web_fetch
│   ├── webfetch-min/          #   一次性 CLI：dsh --profile webfetch-min '问题'
│   ├── webfetch-http/         #   + HTTP POST /ask（旧版，等整轮结束再返回）
│   └── webfetch-webapi/       #   + /ask/stream(SSE) /v1/chat/completions /ws ← 推荐
├── skills/                    # 技能文档（模型的"网站说明书"），加站点 = 加一个目录
│   ├── webops-url-protocol/   #   URL 约定：自定义方法/请求头/请求体怎么写
│   ├── harbor-site-ops/       #   Harbor 站点功能：项目、仓库、扫描、复制…
│   └── db-ask-data/           #   问数纪律：先读 schema、只读、写清口径
├── demo-data/ops.db           # 问数用的 SQLite 示例库（profile 里挂成 http://db/ops）
├── scripts/                   # 验收与交付脚本（全是标准库，零依赖）
│   ├── test-webapi.py         #   五步全量断言：/ask → SSE → OpenAI(流/非流) → WS 正反例
│   ├── ws-check.py            #   WS 鉴权矩阵，秒级、不打模型
│   ├── cdp-cors-test.py       #   驱动 headless Chrome 验真实 CORS（两个 Origin 对照）
│   ├── sdk_probe.py/acp_probe.py  # SDK / ACP(stdio) 两种集成通道的探针
│   ├── build-runtime.sh       #   ★ 一条命令重造 runtime/（五步，含自建代码 import 扫描）
│   ├── restore-runtime.sh     #   把 vendor/ 的离线包解回 runtime/（校验和对不上就拒绝）
│   ├── make-lean-tree.sh      #   build-runtime 的第 1 步：按探针裁 node_modules
│   ├── extend-lean-tree.sh    #   往已有树里追加插件包并收敛它的 import 图
│   ├── check-tree-deps.py     #   体检：A 声明缺失 / B 代码引用缺失 / C 可选依赖
│   └── oh-selfcontained-check.sh # ★ 隔离验收：假 PATH 里确认没用到全局 dsh / ~/.dsh
└── web-cors-test/index.html   # 第三方前端自测页（fetch+SSE+WS 三步，结果写 window.__RESULT__）
```

## 1. 三步跑起来（只要 Node ≥ 22，本包自带 CLI 与依赖）

```bash
cd openHarness
./install.sh                      # 缺依赖树时先解 vendor/ 的离线包 → 建 .dsh/ 骨架 → 软链 → 配置自检（不打模型）
./install.sh --probe              # 额外真问一次模型，并打出"模型实际拿到的工具数组"

export DSH_HOME=$(pwd)/.dsh
./runtime/bin/dsh --profile webfetch-min '用 web_fetch 抓取 http://172.31.0.3:7777/api/v2.0/projects?page=1&page_size=3 ，只输出项目名称'
```

自检通过的标志：三档 `--dump-config` 各 98 行、**0 警告**；`--probe` 打印的数组是 `['skill', 'web_fetch']`。

> `install.sh` 会重写 profile 里三处绝对路径（skills 目录、demo 库、workspaceRoot），并把 `profiles/<p>/node_modules` 指向 `runtime/node_modules`。**整个目录搬到任何位置，再跑一次 `./install.sh` 即可**，不用手改。
> 本机若已 `npm i -g @deepseek-ai/dsh`，全局 `dsh --profile …` 一样能用（`install.sh` 检测不到 `runtime/` 时会自动回落到全局依赖树）。

## 2. 起 API 服务（给别的应用的前端用）

```bash
set -a; . .dsh/env.sh; set +a          # install.sh 生成的：skills / workspace / 编排层 host 都由它注入
DSH_HOME=$(pwd)/.dsh nohup ./runtime/bin/dsh --profile webfetch-webapi > /tmp/oh.log 2>&1 &
curl -s -H 'authorization: Bearer svc-demo-token' http://127.0.0.1:3401/health | python3 -m json.tool
```

| 端点 | 用途 |
|---|---|
| `GET /health` | 存活 + 当前 `endpoints` / `allow_origins` / 并发数 |
| `POST /ask` | 一问一答（返回 `answer/session_id/turns/tools/elapsed_ms`） |
| `POST /ask/stream` | SSE 打字机：`meta → reasoning/tool/delta → usage → done` |
| `POST /v1/chat/completions` | **OpenAI 兼容**（支持 `stream`、`stream_options.include_usage`） |
| `GET /v1/models` | OpenAI 的模型列表（模型名就是 `dsh-webops`） |
| `WS /ws` | `hello → ask → meta/reasoning/tool/delta/usage/done` |

换端口 / 换 token / 换模型地址不用改文件：profile 里这些都是 `!!js process.env.X || 缺省值`，改环境变量重启即可。

| 变量 | 缺省 | 管什么 |
|---|---|---|
| `DSH_MODEL_BASE_URL` | `http://172.31.1.15:8091/v1` | 模型服务地址（OpenAI 兼容） |
| `DSH_TOKEN` | 空（逗号分隔可多个） | `/ask`、`/ask/stream` 等端点的 Bearer；空 = 只允许回环 |
| `DSH_BIND_HOST` / `DSH_WEB_PORT` | `127.0.0.1` / `3401` | 监听地址与端口（容器里要绑 `0.0.0.0`） |
| `IQE_ORCH_HOST` | `127.0.0.1:8080` | 助手**唯一**被允许打的编排层 host:port。两套栈并存时盯紧它：`.dsh/env.sh` 一旦写死这个值，启动脚本里的缺省就不再生效，而助手会把模型网关和 `allowHosts` 一起指过去——先 `GET http://<host>/api/llm/gateway/v1/models` 确认那台真有网关（老编排层回 404，`/healthz` 却是好的，容易误判） |
| `DSH_LLM_PROVIDER` / `DSH_LLM_MODEL` | `local-jsd-flash-next` / `qwen3.8-flash-next-iq3_xxs` | 助手用哪一路模型。设成 `iqe-llm` / `iqe-active` 就改走 **IQE 模型网关**：模型池与密钥都在编排层，IQE 发布新一代后**不用重启 DSH** |
| `IQE_GATEWAY_BASE` | 由 `IQE_ORCH_HOST` 拼出 | 显式指定网关地址（非常规端口时用） |
| `IQE_PG_DSN` | 空 | 只读问数通道（`http://db/`）；不给就没有这条通道 |
| `DSH_MAX_WAIT_MS` | `900000` | 一轮最多等多久。**到点或客户端断开都会当场 `cancel` 这一轮并把并发槽还回来**（旧行为是只把错误抛出去、agent 继续跑，于是下一个问的人只能看见「并发已满」）。本机引擎约 17 token/s，一轮带工具调用的长活就是会越过 5 分钟，别把它调回 300000 |
| `DSH_MAX_CONCURRENT` | `2` | 并发轮数（插件自己的缺省）。满了**不赶人**：另两个旋钮管排队 |
| `DSH_MAX_QUEUE` / `DSH_MAX_QUEUE_WAIT_MS` | `8` / `120000` | 同时在等的人数上限 / 一个人最多等多久。等超时会回「助手在跑 n/max 轮」；队满直接回一句「太多人在等」。**同一会话始终串行**：两条提问涌进同一个 agent 会让答案错配，那是比排队更难查的故障 |
| `DSH_IQE_SKILLS` / `DSH_WORKSPACE` | 相对路径 | 技能目录与工作区：别依赖缺省，用 `.dsh/env.sh`。**`DSH_WORKSPACE` 起 HTTP 服务时必须有**，缺了 `/ask` 会回 `session header cwd must be an absolute path`（`/health` 仍然是好的，容易误判成服务正常） |

`compression` 仍然钉在 `none`（SSE 不能被 gzip 中间层重写，README §10.7.5）；`allowOrigins` 缺省是空数组——
**这条线不需要浏览器直连助手**（见下面 §2.1），给了 Origin 白名单反而会诱导出直连。

### 2.1 接到 IQE 编排层（这条线的正式用法）

浏览器**不直连**助手。编排层（`orchestrator/src/iqe_orchestrator/chat_api.py`）在同源提供一个事件流入口，把凭据留在服务端：

```
浏览器 ──POST /api/chat（同源、无凭据）──▶ 编排层 :8080 ──Bearer──▶ 助手 :3401 /ask/stream
                ▲                                                        │
                └────── 帧里带 trace（助手每调一次外部工具一帧）◀────────┘
```

编排层侧要设三条：`DSH_BASE=http://127.0.0.1:3401`、`DSH_TOKEN=<与 tokens 同一个值>`、
`DSH_TIMEOUT_S=300`（可选）；助手侧要设 `IQE_ORCH_HOST=127.0.0.1:8080`（它只被允许打这一个 host）。
**不设 `DSH_BASE` 就是关闭**：`POST /api/chat` 回一帧「助手未启用」，`GET /api/chat/health` 回 503，页面退回本地演练。
排障用两条：上游安静超过 `DSH_KEEPALIVE_S`（默认 5 秒）中继补一行 `: ping` 注释帧；每一轮结束落一行
`助手转发完成：会话=… 结果=… 用时=… 数据帧=… 保活帧=… 首帧=…ms`——界面报「流中断」而日志写着
`结果=客户端先挂`，就是断在浏览器那一跳，不是助手出事。

契约与逐帧语义在 [docs/api/README.md](../docs/api/README.md) §13；上集群的清单在 [deploy/README.md](deploy/README.md)。
实测记录（真模型 + 真编排层 + 真库）见 README §14。

验收（脚本支持环境变量换端口）：

```bash
OH_PORT=3401 python3 scripts/ws-check.py        # 秒级：101/401/403 矩阵
OH_PORT=3401 python3 scripts/test-webapi.py     # 约 2 分钟，五步全绿（本地模型慢，建议后台跑）
```

接入 Dify / Open WebUI：新建 **OpenAI 类型 provider**，`base_url=http://<host>:3401/v1`，`api_key=<tokens 里的值>`，模型名 `dsh-webops`。注意 `tools`/`temperature` **不会往下传**，行为完全由 profile 决定。

## 3. 问数（skill 驱动，不装任何数据库插件）

`web_fetch` 除了真抓 HTTP，还挂了一个**虚拟主机 `http://db/`**（`siteops-fetch.mjs` 实现）：模型按 `skills/db-ask-data/SKILL.md` 的纪律，先 `GET http://db/` 拿库表清单、再 `GET http://db/ops/tables` 看 schema、最后问数：SQL **始终放在 query 里**（短句 `?sql=<URL 编码>`，长句 `?_body_b64=<base64>` 免转义）——这条路不读请求体，写成 POST 带 body 会直接收到「缺少 SQL」。`readOnly: true` 在宿主侧执法，写操作直接被拒。

示例库是 `demo-data/ops.db`（SQLite，走 `node:sqlite`，零依赖）。**换 Postgres/MySQL 要动两处**：① `dsh plugin --profile webfetch-webapi add pg`（多一个 npm 包，`--dump-config` 会告诉你缺什么）；② patch 里把 `kind: sqlite` 那段换成 `kind: postgres` + DSN（DSN 从环境变量注入，别写进文件）。

本档位这两处**都齐了**：patch 里挂着 `alias: orch / kind: postgres`，驱动 `pg` 写在 `profiles/webfetch-webapi/package.json`（`dsh plugin --profile webfetch-webapi add pg` 落的那一行）。为什么强调"两处都齐"：只装驱动不给 `IQE_PG_DSN`，或只配 alias 不装驱动，问数每次都报缺依赖/未配置 dsn，而 `/health` 一路正常——这是这条线上最难查的那种状态。实测：`IQE_PG_DSN` 指向本机中间件时，`GET http://db/orch/tables` 回 25 张表里可见的 24 张。

宿主侧默认 deny 两张表，不用 profile 写：`jenkins_envs`（里面有 `token` **明文列**，`/schema` 还会顺手给 3 行样例）与 `pg_stat_activity`（别的客户端正在跑的 SQL）。这条 deny 现在**也管住问数**——以前 `tableDeny` 只作用于 `tables`/`schema`，于是 `select token from jenkins_envs` 一路绿灯；判定钉在 `tests/siteops-db.test.mjs`。确实需要读那些表，就在 profile 里显式写 `allowSecretTables: true`（默认关，逃生要留痕迹）。问数前记得先探测表名：本机这两套库的台账主表都是 `tasks`，没有 `subtasks`（007 改的名，仓库那份 skill 里写清了）。

## 4. 交付到没装 dsh 的新机器（`runtime/` 就是为这个准备的）

本目录**已经**带好了 `runtime/`，直接整个目录拷走 → 目标机 `./install.sh` → 跑。**不需要 npm registry**。
要重造/更新 `runtime/`（换了 profile、升了 dsh 版本）：

```bash
# 在本仓库所在机器上，源 = 全局安装的 dsh（DSH_SRC_ROOT 可指定别的 dsh 包目录）
SERVICE_DIRS=$(pwd)/profiles bash scripts/build-runtime.sh webfetch-min ./runtime
# 自带 CLI：108K（没有拖入嵌套农场）
# 第 3.5 步（profiles）抓到裸包：@deepseek-ai/dsh-llm @deepseek-ai/schemastery pg undici ws
# 第 1 轮：树内自带 CLI 跑通 ✅   ✅ 终检：…   运行时：213 个包，83M
```

五步各治一个真实坑（详见 README §12.9）：① 探针只能用**纯 CLI 档** `webfetch-min`（`webfetch-webapi` 一次性跑永不退出，超时 124）；② dsh CLI 只拷 `lib/`+`package.json`（整包会拖进 518 MB 嵌套农场）；③ 补 `dsh-host-webserver` + 按声明闭包 `compression`/`negotiator`/`undici`（**闭包起点绝不能是 `@deepseek-ai/dsh`**，它把所有 bundle 都声明成依赖 → 523 包 / 303 MB）；③.5 **扫我们自己写的 `profiles/*.mjs`** 的裸 import——`siteops-fetch.mjs` 里 `await import('undici')` 就是这么抓到的，缺了会在真发请求时报 `Cannot find package 'undici'`；④ 用**树内自带 CLI**试跑到退出码 0（用全局 `dsh` 试跑会把 `node-addon-require-builtin` 这类运行时 native addon 的缺口完全掩盖）。

体检与隔离验收：

```bash
dsh --profile webfetch-webapi --dump-config > /tmp/dump.txt
python3 scripts/check-tree-deps.py runtime --enabled /tmp/dump.txt --service profiles   # B 类应为 0（pg 属可选）
bash scripts/oh-selfcontained-check.sh          # 假 PATH（无全局 dsh）+ DSH_HOME=本目录，跑全套
```

隔离验收实测（README §12.9 表）：`command -v dsh` = 无；三档 dump-config 各 98 行 0 警告；`dsh-base`/`dsh-host-webserver`/`pi-ai`/`compression`/`negotiator`/`undici` 全部解析进 `runtime/`；一次性 CLI 答 `OK`；`POST /ask` 真问 Harbor 返回 `aiter-nightly / aitest`，`tools=['skill','web_fetch']`，29 s；换 `compression: gzip` 档能起服务且日志零缺包。

## 5. 上生产前必须做的 5 件事（README §13.1 的浓缩）

1. **换 token**：`svc-demo-token` 是示例值。这条面的鉴权是**我们插件自己做的**，官方那道 Host/Origin 信任围栏**不覆盖它**（README §10.7.3 实测：跨站无 token 打我们是 401，打官方 `/api/*` 才是 403）。
2. **`allowOrigins` 填真实前端 Origin**，别用通配。
3. `webserver.host` 若要出容器/出机器，**前面挂 nginx 做 TLS**，并 `proxy_buffering off`；`heartbeatMs` 调到小于反代 idle 超时。
4. `skills/` 与 `siteops-fetch.allowHosts` 换成你真实要驱动的站点清单；写操作默认被 `write-guard.mjs` 拦（放行：`export DSH_SITEOPS_ALLOW_WRITES=1`）。
5. 会话状态在**进程内存**（`Map`），重启即清、多实例不共享 → 要水平扩展就得把会话键换成外部存储，或干脆单实例。

## 6. 入库注意

`.gitignore` 已排除 `.dsh/`（会话日志、缓存）与 `runtime/`（83 MB 依赖树）。profile 里的模型 provider 是内网地址、**无密钥**；但 `tokens` 与内网 IP 会随文件进仓库，公开仓库前请替换。
