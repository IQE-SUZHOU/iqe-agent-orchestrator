# 14 · 合并 jsd_web_ui_3d：巡检重做、大屏同源，以及"深度测试"到底测了什么

日期：2026-12-01　落地分支：`feature/jsd_bigscreen_3d_bg`（合入 `feature/jsd_web_ui_3d` @ `b589d9d`）
本轮范围：合并 + 巡检 API 落地确认 + 全功能深度测试 + 合 `develop` 推远程 + 触发 k8s 部署。

> 读法：§1 是合并本身（6 处冲突怎么判的），§2 是巡检的真实语义（文档与代码对齐用），
> §3 是测试矩阵与数字，§4 是测试期间抓出来的真缺陷，§5 是线上形态与配置的真相（部署口径），
> §6 是明确留下的债，§7 是可复跑的线上验收清单。

---

## 1. 合并了什么

| 项 | 值 |
| --- | --- |
| 对方提交 | 12 条（`a7feaa9`…`b589d9d`），主体是「Event Bus 配置页 + 调试页 + 3D 大屏 + 巡检重做」 |
| 文件规模 | 94 个文件，`+12382 / -666`，其中新增 28 个文件 |
| 冲突 | 6 个文件，全部人工判定，无一处 `--ours/--theirs` 一把梭 |
| 合并方式 | `git merge --no-ff`（保留分支拓扑，便于回退） |

对方带进来的关键新文件：`orchestrator/src/iqe_orchestrator/inspection.py`（巡检计划引擎）、
`bigscreen3d/`（独立 3D 大屏，Three.js，11 个文件，含 `tests/live_frames.test.mjs`）、
`common/jenkins.py` + `monitor/jenkins_feed.py`（真 Jenkins 只读客户端）、
`web-ui/src/pages/BusPage.vue` / `DebugPage.vue` / `ScansPage` 的计划表单。

### 1.1 六处冲突的处置

| # | 文件 | 冲突性质 | 处置 | 判据 |
| --- | --- | --- | --- | --- |
| C1 | `Makefile`（+8/−3） | 双方各自加 target：我方 `api-audit*` / `sync-common` / 三环境，对方大屏与巡检相关 | 取并集，`.PHONY` 行合并 | target 之间无副作用冲突 |
| C2 | `deploy/k8s/00-infra.yaml`（+13/−5） | 双方各自往 ConfigMap 加 env：我方队列/TTL/nodes，对方 `INSPECTION_TICK_S` / `INSPECTION_MAX_PER_TICK` | 取并集；顺手把 `MONITOR_SCAN_INTERVAL_S: "0"` 的注释重写成"两次语义变化"的完整说明 | 两边都是新增键，没有同键不同值 |
| C3 | `orchestrator/src/iqe_orchestrator/app.py`（+257/−30） | 对方加 8 条巡检路由 + `InspectionPlanRequest`/`InspectionPlanPatch`；我方加 `include_router(bus_api)`、`include_router(bigscreen)`、`POST /api/dev/agents/{stage}/send` | 两段都保留 | 路由前缀不重叠（`/api/inspections*` vs `/api/bus*`、`/api/bigscreen*`） |
| C4 | `orchestrator/src/iqe_orchestrator/tools/api_contract_check.py`（+247/−56） | 端点清单被两边各改一版：对方按巡检端点扩，我方按 12+12 队列拆分改 | 以「代码里的 router 是唯一事实」为准合流，净增 247 行就是两套清单合流的代价 | 清单式校验最容易各写各的，合流后必须能跑绿 |
| C5 | `orchestrator/src/iqe_orchestrator/tools/hosting_smoke.py`（+94/−17） | 托管自证断言：对方加大屏同源与 `/bigscreen3d`，我方加 Event Bus 页与调试页 | 断言并集 | 冒烟脚本只会嫌少不会嫌多 |
| C6 | `orchestrator/src/iqe_orchestrator/web.py`（+38/−1） | 对方加 `find_bigscreen3d()` / `mount_bigscreen3d()`；我方加 SPA 壳 `no-cache` | 都保留 | 实测 `/ui/`、`/bigscreen3d/`、`/bigscreen3d/js/live.js` 同时 200：SPA 的 index 回落只覆盖 `/ui/*`，不吃大屏路径 |

**契约盖章**：这批改动**全是新增**，没有改动任何既有响应字段。
`docs/api/README.md` 头部因此写明「未发布批次（目标 `v1.2.0`）……这批全是新增，不动任何既有字段」，
而 `API_VERSION` 三元组（README / CHANGELOG / `openapi.snapshot.json`）仍一致停在 `v1.0.0`——
版本号要等用户确认发布才动，这是 `make api-audit` 的 VERSION 门禁在管的事。

---

## 2. 巡检：从"全局定时扫描"改成"计划驱动"

这是本轮功能面最大的一块，也是文档最容易写歪的一块，所以把语义钉在这里。

### 2.1 数据与调度

* 两张表：`inspection_plans`（计划）与 `inspection_execs`（执行台账）。
* 调度：`SCHEDULER_ENABLED=true` 时起 `tick()` 循环，`INSPECTION_TICK_S=15`、
  `INSPECTION_MAX_PER_TICK=5`。tick 只问一句"有没有到点的"，不自己算周期。
* **旧的 `MONITOR_SCAN_INTERVAL_S` 保留成开关，默认 0（停用）**。它跑的是整轮演示夹具，
  观测标 `mock-jenkins`；开着它 = 让"看起来有数据"和真巡检混在一张列表里。
  allinone 演示形态以前显式开 3600，本轮改成 0，理由见 §5.2。
* 重叠保护：上一轮还在飞 → 本轮跳过并写事件 `inspection_skipped_overlap`，宽限 `OVERLAP_GRACE_S=120`。
* 手工触发 `POST /api/inspections/{id}/run`：`_advance(reschedule=False)`，**不动 `next_run_at`**；
  `once`/`at` 跑完把 `next_run_at` 置 null（跑过了就是跑过了）。

### 2.2 五种策略，参数是封闭集

`STRATEGIES = ("once","at","interval","daily","cron")`，每种策略**只接受自己的参数**，
混进别的键直接 422，绝不静默忽略（`_PARAMS_BY_STRATEGY`）：

| 策略 | 接受的参数 | 关键校验 |
| --- | --- | --- |
| `once` | 无 | 多余键 → 422 |
| `at` | `at`, `tz` | 过去时刻 → 422 |
| `interval` | `interval_s` | 30 ≤ x ≤ 2592000 |
| `daily` | `daily_at`, `tz` | 时刻格式 + tz 必须存在 |
| `cron` | `cron`, `tz` | 表达式可解析，且 400 天内必须至少命中一次 |

其它硬边界：`MAX_PIPELINES=20`（一条计划最多盯 20 条 pipeline）、
`MAX_LOOKBACK_S=168*3600`（**按秒比较**，所以 `8d` 会被拒——按字符比会误放行）、
`enabled=false` ⇒ `next_run_at=null`（关掉就是不会自己醒）。
`update_plan` 只在 strategy / params / enabled 真的变了才重算排期。

所有 422 的 detail 是人话中文，例：「计划名不能为空，且不超过 80 字」「未知策略……」；
实测覆盖的关键词：未知策略 / once / interval / 30 / once(at 过去) / cron / pipeline / 20 /
lookback / 168 / daily / tz。

### 2.3 只读 Jenkins，以及"没配就是没配"

* 路由规则：`inspection` 且 `jobs_filter` 非空 → 打真 Jenkins，观测 `source:"jenkins"`；
  没带 `inspection` 块 → 走夹具，`source:"mock-jenkins"`。**两者不会互相冒充**。
* Jenkins 客户端只读：全程不触发构建；`redacted_url()` 保证日志与响应里永不出现 `user:token`。
* 阻断码是封闭枚举：`jenkins_not_configured` / `jenkins_<code>` / `jenkins_no_pipeline_readable`。
  一轮被阻断**不会打断调度循环**，也不会把计划打成废计划。
* `POST /api/inspections/{id}/run` 与 `/api/jenkins/pipelines` **失败也回 200**，
  判定要看 body 里的 `status` / `ok`——这是刻意的（轮次结果不是 HTTP 层的错），
  前端与验收脚本都按这个口径写。

### 2.4 真机跑通的数字（本机 + 真 Jenkins `http://172.31.0.3:30080`）

```
POST /api/inspections                      → 201，strategy_text "每 1 小时一轮"
POST /api/inspections/{id}/run?wait=true   → 200，3.2s
   counts: observed 9 / promoted 2 / suppressed 2 / cases_created 7   # 历史口径：当时键名，现名 tasks_created
           errors_promoted 2 / observed_only 5
GET  /api/jenkins/status                   → configured=true reachable=true jobs=45
GET  /api/inspections                      → strategies 5 项，inspection_tick_s 15，scheduler_enabled true
DELETE /api/inspections/{id}               → {"deleted":"…"}；再删 404「没有这条巡检计划：…」
```

---

## 3. 深度测试矩阵（每一项都是实测数，不是目标数）

| 层 | 命令 | 结果 |
| --- | --- | --- |
| 离线全量 | `make test`（`-m "unit or contract"`，testpaths = tests + orchestrator/tests + agents/tests） | **466 passed / 43 deselected**（合并后复跑 429，加 §5.5 的 36 条部署脚本静态守卫 = 466；最终数在 `dbf8f2d` 上复测，见 §3.1） |
| 集成 | `make test-integration`（真 broker + 真 PG） | **43 passed** |
| 巡检专项 | `.run/acc_inspection.py`（87 项断言：五种策略、422 文案、台账字段、run 不动排期、重叠跳过） | 全通过 |
| API 文档门禁 | `make api-audit` | **待办 0 / 提示 2**（PLANNED `/api/chat`、未带 `--live` 的降级说明） |
| OpenAPI 快照 | `make api-audit-update ORCH_BASE=http://127.0.0.1:8080` | 43 个路径写盘，`+204/-48`；版本三元组 `v1.0.0` 一致 |
| 代码风格 | `make lint` | All checks passed |
| 契约生成物 | `make gen-check` | 绿（`nodes_version` `2026-12-01.2`，12 个 mode） |
| 公共层一致性 | `tests/contract/test_common_parity.py`（`make sync-common` 之后） | 绿（byte-identical） |
| 类型 | `make typecheck` | **96 errors**（合并前基线 94），见 §3.2 |
| 前端 | `npm run build`（vue-tsc + vite） | ✓；`/ui/` 200（曾因缺 `web-ui/dist` 404，见 §4.4） |
| 大屏实时 | WS 现场探针 + ui-check 帧形状断言；`/bigscreen3d/`、`/bigscreen3d/js/live.js` | 200 / 200 |
| 总线契约 | L1 投错 mode 不可路由 / L2 账号越权 403 / L3 回程只能进自己那条 | 现网自证 `e283943` 全绿 |

### 3.1 两个数为什么可信

466 / 43 是 marker 选择的结果，不是"我跑了 tests/ 目录"。中途我图快跑过一次
`pytest tests/unit tests/contract`，那是 206 条的子集——**子集绿不等于全量绿**，
所以最终数取 `make test` / `make test-integration`（口径与 CI 一致）。
`pytest -q` 在本机经常不打 "N passed" 汇总行，所以判定看退出码 + 进度点总数，别只看有没有那行字。
在 `/tmp` 这类非仓库默认位置跑，还要显式给 `make test PY=<venv>`——Makefile 里默认是
`../.venv/bin/python`，找不到解释器会报 `Error 127`，那**不是测试失败**，别当成回归。

### 3.2 mypy 94 → 96 的差额说明

新增 2 条来自 `inspection.py` / `bus_api.py` 里既有风格的重载与 `Any` 边界告警，
不是新引入的类型缺陷；`mypy` 在本仓库**不是构建门禁**（`make typecheck` rc≠0 是常态），
但差额必须有解释，不能悄悄涨。历史基线写在 `docs/architecture/11-…:166` 与 doc 12 §8（都写 94），
本轮不改它们，以本节为准。

---

## 4. 测试期间抓出来的真缺陷（都已修）

### 4.1 信封 `payload.error.code` 枚举缺 Jenkins 阻断码（最严重）

巡检被阻断时发的信封 `payload.error.code = jenkins_not_configured` 不在封闭枚举里，
于是**合法的阻断被 schema 判非法**，`_publish()` 走异常路径，整条链路降级。
修法：枚举补进 6 个 `jenkins_*` 码；`_publish()` 在自身校验失败时降级为
`blocked` / `schema_invalid`（宁可标成"没做成"，也不让消息凭空消失）；
回归 `tests/contract/test_envelope_error_codes.py` + `tests/unit/test_agent_result_publish.py`。

教训：**封闭枚举是契约的一部分**，新增一种"失败"就等于改契约。跨团队边界上，
失败形态没有枚举 = 失败被当成攻击。

### 4.2 镜像根本没装 3D 大屏（合并引入的部署回归）

`bigscreen3d/` 在仓库根目录，两个 Dockerfile 都只拷了 `web-ui/dist`。
`find_bigscreen3d()` 的三级查找是 `IQE_BIGSCREEN_DIR` → `cwd/bigscreen3d` → 包内 `bigscreen_dist`：
本机跑 `scripts/run_local.sh` 命中第 2 级（一切正常），镜像里没有仓库根目录，
**三级全空 → `/bigscreen3d` 不挂载 → 线上一片 404**，而日志只有温和的一句
"bigscreen3d 目录不存在"。这是"本机全绿、线上大屏没了"的教科书样本。
修法：两个 Dockerfile 各加 `COPY bigscreen3d → orchestrator/src/iqe_orchestrator/bigscreen_dist`，
`MANIFEST.in` 加 `recursive-include`；打 wheel 实测包内 **11 条大屏资源**。

### 4.3 API 文档审计工具的三个盲区（工具比文档更容易骗人）

1. `` `${wait ? "?wait=true" : ""}` `` 被规范化成 `{}`，造出幽灵端点 `/api/inspections/{}/run{}`
   → `_interp()` 现在对含 `?`/`&` 的三元串返回 `"?"`。
2. `bus_api.py` / `bigscreen.py` 里的 `@router.*` 扫不到（5 条接口"不存在"）
   → 新增 `_router_prefix()` + `_routes_in()`，按模块 `prefix` 一起扫。
3. `/bigscreen3d` 是 `include_in_schema=False` 的 302 页面跳转，被误报 UNDOC
   → 进 `PAGE_EXEMPT`（连同 `/`、`/docs`、`/openapi.json`、`/redoc`）。

### 4.4 其它（当场修掉的文档/脚本失真）

* `client.ts` 里 3 处"后端未实现"的注释已过期 → 改成实测行为，**并保持行数不变**
  （端点索引按行号引用前端调用点，改一行会连锁 24 处失真）。
* `docs/api/README.md` 索引 46 条全部重钉行号；`CHANGELOG` 新增段的 A 编号与 v1.1.0 批次
  冲突 → 重编为 A11–A26。
* `deploy/allinone/README.md`、`30-allinone.yaml`、`allinone_env.sh`、`build_allinone.sh`、
  `entrypoint.sh`、`deploy_image.sh`、`secrets.env.example`、`scripts/dev_infra.sh` 里
  残留的「8 Agent / 9 个进程 / 9 个 MQ 账号」口径统一改成 12 / 13 / 27 队列。
* `30-allinone.yaml` 与 `allinone_env.sh` 注释里指向的 `deploy/deploy_allinone.sh`
  在**当时那条分支上确实不存在**（大屏分支里没有），注释一度改指 `allinone_env.sh`。
  合并 `develop` 时查清了真相：`develop` 的 `985248a` 已经把这个脚本补上，而且是
  Jenkins `allinone-deploy` 的入口（Harbor 校验 + 形态 A 互斥 scale + `.allinone_prev` 锚点，
  渲染委托 `allinone_env.sh`）。所以合并后又把注释指回 `deploy_allinone.sh`。
  **教训**：断言"某脚本不存在"之前先 `git log --all -- <path>`，只在一条分支上 `ls` 是不够的。
* `web-ui/docs/backend-api-gaps.md` 顶部加"缺口基本清零，只剩会话域"的日期横幅。

---

## 5. 线上形态与配置的真相（部署口径）

### 5.1 集群现状（2026-12-01 深夜，`dbf8f2d` 部署完成后的实测；括号里是部署前的样子）

| 对象 | 现状 |
| --- | --- |
| `ns ci-triage` `deploy/allinone` | 1/1 Running、0 重启；容器内 12 个 agent 全就绪（`:8101..8112` 各 200，12 条 `q.agent.*` 每条恰好 1 消费者）。镜像 tag 随每次 develop 构建变化，现网值用 `kubectl -n ci-triage get deploy allinone -o jsonpath='{.spec.template.spec.containers[0].image}'` 查（本轮记录 `20261202-0008-765b158`；部署前那一版是 `20261201-1919-bd22c07`），**线上入口 `http://172.31.0.3:30680/ui/`** |
| `svc/ci-triage-ui`（NodePort **30099**） | selector 指 `app=ci-triage-orchestrator`；orchestrator 已 0 副本 ⇒ **30099 已无后端，实测连不上**。别再拿它验收 |
| `deploy/orchestrator` | **0/0**，镜像还是 `20261130-1449-b4d1c72-…` |
| `ns ci-triage-red` / `-blue` | 各自的 allinone，1/1，入口 30681 / 30684 |
| 线上代码版本 | `nodes_version=2026-12-01.2`，与仓库一致（部署前线上是 `2026-11-27.4`，落后 4 天，正是本轮要部署的东西） |

**结论：这一版"部署到 k8s"落到的是 allinone 形态**（形态 B）。`deployment/orchestrator`
是 0 副本，只滚它等于没服务任何流量。两套 broker 不能同时活（`q.agent.*` 会出现两个消费者抢消息），
切回形态 A 走 `MODE=restore CONFIRM=yes BRANCH=develop bash deploy/deploy_allinone.sh`
（按 `deploy/.allinone_prev` 里记的原副本数恢复），手工等价物是
`kubectl -n ci-triage scale deploy/allinone --replicas=0` 再滚 `orchestrator`。

### 5.2 本轮为巡检改的两处部署配置

1. `deploy/k8s/00-infra.yaml`：把注释掉的 `JENKINS_URL: "http://172.31.0.3:30080"` **打开**。
   依据：这个 Jenkins 匿名可读（无 token GET `/api/json` 回 200，45 条 pipeline），
   所以只配 URL 就能跑真巡检；真要收紧，把 `JENKINS_USER` / `JENKINS_TOKEN` 放进 Secret，
   不再回清单里写明文。
2. `deploy/k8s/30-allinone.yaml`：加 `JENKINS_URL` + `INSPECTION_TICK_S=15` + `INSPECTION_MAX_PER_TICK=5`，
   并把 `MONITOR_SCAN_INTERVAL_S` 从 3600 改成 **0**。
   原注释写着「这台 all-in-one 没有真 Jenkins」——**前提是错的**：在 pod 里 curl
   同一个 Jenkins 回 200。既然能读真值，就不该继续用夹具整轮冒充演示数据。
   代价写清楚：**一条计划都没建时 `/ui/scans` 是空的**，空的比假的诚实。

### 5.3 队列拓扑迁移

allinone 自带 broker，`entrypoint.sh` 每次启动用 `setup_broker` 幂等重建拓扑
（4 exchange + 27 队列 + 13 账号），所以形态 B 上线即拿到 12+12 拆分后的新拓扑；
形态 A 的集群共享 broker（`infra-database`）目前还是 stage 级旧拓扑，只有走
`deploy/deploy.sh` / `deploy_image.sh`（`SETUP=1`）时才会被 `setup_broker` 迁到新拓扑。
`GET /api/bus/topology` 的 `queues_missing` 就是这件事的自证字段：空数组 = broker 实值与
`bus-queues.json` 完全对齐。

### 5.4 与 `develop` 的「去 Agent 打包」对账（合并 `develop` 时改的口径）

`develop` 的 `985248a` 做了两件大屏分支不知道的事：**allinone 镜像不再起 12 个 mock Agent**
（真实链路的 Agent 由各工程自己提供，演示镜像不该冒充它们），以及
**Jenkins 全自动链路**——`iqe-agent-orchestrator_allinone-image`（cron `H/10 * * * *`，
比对最近 commit SHA 与 marker，有才构建）→ `_allinone-deploy` →
`MODE=deploy CONFIRM=yes BRANCH=develop IMAGE_TAG=$TAG bash deploy/deploy_allinone.sh`。

两边直接冲突在 `deploy/allinone/entrypoint.sh`：我们的版本无条件起 12 个进程，
`develop` 的版本压根不装 Agent。合并裁决不是二选一，而是加一个开关：

| `RUN_MOCK_AGENTS` | 行为 |
| --- | --- |
| `0`（镜像默认，= `develop` 语义） | 只跑编排层；Agent 代码在镜像里但不起进程，日志明说「案件停在 blocked」 |
| `1`（**k8s 演示环境用这个**，`30-allinone.yaml` 显式写死） | 按 `bus-queues.json` 的 12 个 mode 起 12 个进程（`AGENT_MODE=<mode>`，端口 8101–8112） |

这样镜像的默认行为没被动过（**合并不能悄悄推翻别的分支更新的决策**），
而 12 mode 拆分需要的整链路演示在同一个镜像里一键可开。

**但我原先写在同一节的判断是错的，线上实测把它推翻了**：我写过「`RUN_MOCK_AGENTS=0`
所以线上巡检不受影响——巡检是编排层自己只读轮询 Jenkins，不依赖 Agent 消费」。
错在把「调度在编排层」当成了「执行在编排层」。调度确实是编排层的 tick，
到点之后是**把 monitor 命令投进 `q.agent.monitor.*`**（`inspection.py` 开头就写着走
`dispatch.BusGateway.dispatch`），真 Jenkins 的读取发生在 monitor Agent 进程里。
所以 `#5` 部署成功后跑第一轮巡检，结果是：

```json
{"status":"blocked","counts":{"observed":0,...},
 "error":{"code":"timeout","detail":"等待 monitor 结果超过 30.0s"}}
```

结论改过来：**巡检和扫描一样依赖 Agent 消费者**，`RUN_MOCK_AGENTS=0` 的 allinone
是一个"能打开但什么都跑不动"的环境。演示形态没有理由这样交付，于是
`30-allinone.yaml` 显式写 `RUN_MOCK_AGENTS: "1"`。这里起 mock 不会抢真实团队的命令——
allinone 自带容器内 RabbitMQ，真实团队的 Agent 连的是形态 A 那套 `infra-database` broker，
两个 broker 之间没有一条共享队列。镜像默认值保持 `0` 不动。

### 5.5 合并手抖把线上打挂了一次（deploy #4 失败实录）

推上去的 `c264536` 让 allinone 容器 **起不来**：`deploy/allinone/entrypoint.sh:197` 多出一个
孤立的裸单词 `D`，容器走到那儿就 `D: command not found` → `exit 127` → CrashLoop，
Jenkins `_allinone-deploy #4` 在「等就绪」5 分钟超时处失败（`3. 线上验收` 被 skip）。

同一次合并还悄悄丢了 `start_proc` 的第 6 个参数：解冲突时取回了 `develop` 那份**不认 mode**
的 `start_proc`，而调用点仍传 `"$mode"`——`RUN_MOCK_AGENTS=1` 时 12 个 mock 全部拿不到
`AGENT_MODE`，退化成"没有 mode 的进程"，命令会在别人那条队列里过夜，且**不报任何错**。

为什么 43 条契约 + 430 条单测一条都没拦住：`bash -n` 认为 `D` 是完全合法的（一个裸命令名），
而 mode 接线只存在于 shell 里，Python 侧看不见。所以守门只能对着文件本身做，落在
`tests/unit/test_deploy_scripts_static.py`（34 条）：

| 检查 | 抓什么 |
| --- | --- |
| 每个 `*.sh` 过 `bash -n` | 语法级断裂 |
| 独占一行的裸单词：只允许流程关键字 / 内建 / 本文件定义的函数 / heredoc 终止符 / `PATH` 上真存在的命令 | `D` 这种粘贴与解冲突残渣（注入 `D` 实测立刻红） |
| `start_proc` 签名含 `[agent_mode]`、体内有 `mode="${6:-}"` 与 `mode_env="AGENT_MODE=$mode"`、调用点以 `"$mode"` 结尾 | mode 接线被回退 |
| `RUN_MOCK_AGENTS` 默认必须是 `0`，Agent 循环必须被这个开关包住 | 「去 Agent 打包」的裁决被悄悄推翻 |
| Dockerfile 仍 `COPY agents/src` + `pip install ./agents` + `COPY bigscreen3d …/bigscreen_dist` | 镜像内容回退（§4.2、§5.4 两次事故都长这样） |

**教训写死在这里**：改了 `deploy/**` 之后，「测试全绿」不等于「容器起得来」。真正等价的验证
只有一种——让镜像在集群里滚动一次并等 `/readyz`。这条链路的价值在本次体现出来了：
`deploy_allinone.sh` 的等就绪阶段就是失败点，失败信息直接给了三条排障命令，没有让人猜。

复跑：`bash deploy/acceptance_online.sh`（§7，22 项）。

---

## 6. 明确留下的债（知道，不是忘了）

| # | 事项 | 影响 |
| --- | --- | --- |
| L1 | hub 统计仍是 stage 粒度（大屏按 mode 展示，`dispatch_total` 等按 stage 汇总） | 大屏读数偏"粗"，不影响正确性 |
| L2 | `dispatch.py:297` `HUB.on_result()` 没带 queue / routing_key | 大屏无法区分同 stage 的不同 mode 回程 |
| L3 | `/ui/assets/*` 打不开时回 200 + HTML（SPA 回落） | 资源 404 变 200，排查时要看 Content-Type |
| L4 | doc 07 的 file:line 引用是上一轮的，已漂移 | 读代码时以 §7 的 API 与代码为准 |
| L5 | doc 09 的 P5（节点元数据的第四批）未做 | 与本轮无关 |
| L6 | Jenkins pipeline 串行拉取 vs `stage_timeout_s=30`：20 条 pipeline × 慢 job 最坏会顶到超时 | 真环境把 `MAX_PIPELINES` 用满之前要盯一眼 |
| L7 | `modes_detail.monitor.scan.input` 没镜像 `inspection` 块（契约页看不到这个字段） | 契约文档与大屏表单口径要靠 §10 补 |
| L8 | `selfcheck` 输出里「8 Agent / 12 个 mode」措辞 | 纯文案 |
| L9 | 本机 `q.audit.events` / `q.audit.results` 无消费者会堆积 | 只影响本机演示栈，生产形态有 consumer |
| L10 | `types.ts:502` 注释仍写"接口未接入"；BusPage/DebugPage 的「接口未接入（404）」pill 只在真 404 时出现 | 无害的防御分支 |
| L11 | 会话域（chat）后端未实现，前端默认 mock | 文档里以 PLANNED 标注，审计工具每次都会提示 |
| L12 | `demos/` 是 8 个单文件 demo（`develop` 口径），粒度是 stage；`agents/` 是 12 个 mode 进程 | demo 不是 Agent 实现，别拿 `demos/<NN>/demo.py` 当跨团队交付物；两套口径各说各的（`make demos-check` 只验 demo） |
| L13 | ~~线上默认 `RUN_MOCK_AGENTS=0`~~ 已改为演示环境显式 `1`（§5.4）。留下的真问题：**没有消费者时只报 `timeout`**，不报「没人消费 `q.agent.monitor.*`」 | 巡检 blocked 的 30s `timeout` 会让人以为是 Jenkins 慢。该有一条 `no_consumer` 归因（比对队列 `consumers=0` 即可判定），下一轮补 |
| L14 | 镜像没有"构建期就能起得来"的冒烟：`entrypoint.sh` 不在任何 CI 阶段里跑 | 坏入口要等到部署任务的 5 分钟等就绪才暴露（§5.5 就是）。方向：`_allinone-image` 里 `docker run` 起来探 `/readyz`，或给 entrypoint 加 `--dry-run` 分支 |
| L15 | 本轮加进 `_allinone-deploy` 验收阶段的 `/bigscreen3d/` 断言，**要重装 job 才生效**（Jenkinsfile 是 `install_jobs.sh` 以 base64 CDATA 内嵌进 job 配置的） | `install_jobs.sh` 需要 `JENKINS_AUTH`，本机 `deploy/secrets.env` 没有 → 现阶段线上那个 job 跑的仍是旧脚本，大屏没托管只会由 `acceptance_online.sh` 抓到 |

---

## 7. 线上验收清单（可复跑）

入口用 **30680**（30099 已失效）。**别手搓 curl，跑脚本**：

```bash
bash deploy/acceptance_online.sh            # 默认打 30680；22 项判定，退出码 0 = 全过
bash deploy/acceptance_online.sh http://127.0.0.1:8080   # 本地栈同一套口径
```

七节：存活与 `nodes_version` → 前端/大屏是否真在镜像里 → Jenkins 只读连通 →
巡检契约 → 总线拓扑（`queues_missing:[]` + 12 mode）→ 大屏快照 → 建（或复用）一条真计划跑一轮。
覆盖的点与期望值：

```bash
BASE=http://172.31.0.3:30680
curl -s $BASE/api/config | grep nodes_version            # 期望 2026-12-01.2（不是 2026-11-27.4）
curl -s $BASE/api/jenkins/status                         # configured=true reachable=true jobs≈45
curl -s $BASE/api/inspections                            # strategies 5 项 + inspection_tick_s 15
curl -s $BASE/api/bus/topology | head -c 400             # queues_missing: [] + 12 个 mode_key
curl -s -o /dev/null -w '%{http_code}\n' $BASE/bigscreen3d/   # 200（镜像装了大屏才算过）
```

建一条真计划并立刻跑一轮（只读 Jenkins，不触发构建），三个坑都在这段里：

```bash
# 坑 1：字段是 plan_id，不是 id（jq -r .id 会得到 null，后面全 404）
# 坑 2：改计划用 PUT（PATCH 没有这个路由，返回 405 的 detail 会被当成"成功但空"）
# 坑 3：pipelines 要挑**近两小时真有构建**的 job。挑到 color=notbuilt 的，
#        observed 恒 0，`status:"done"` 照样绿——这轮等于什么都没测。
ID=$(curl -s -XPOST $BASE/api/inspections -H 'content-type: application/json' -d '{
      "name":"线上验收-每小时巡检","strategy":"interval","params":{"interval_s":3600},
      "pipelines":["report-boot","trigger_job"],"lookback":"2h"}' | jq -r .plan_id)
curl -s -XPOST "$BASE/api/inspections/$ID/run?wait=true" | jq '{status,counts}'
curl -s "$BASE/api/inspections/$ID/execs" | jq '.items[0] | {fire_reason,status,counts}'
curl -s "$BASE/api/tasks?limit=12" | jq '[.items[]|{task_id,dispatch_task_id,source,job}] | .[0:3]'
```

判定：`status="done"`、`error:null`、`counts.observed > 0`、台账里 `fire_reason` 有 `manual`。
**`source` 不在 `run` 的响应里**——`run` 只回 `exec_id/scan_id/status/counts/error`；
「数据是不是真 Jenkins」要看落库 task 的 `source`，期望 `jenkins` 而不是 `mock-jenkins`
（`agents/src/iqe_agents/monitor/playbook.py`：命令里带 `inspection`+`jobs_filter` 才走真
Jenkins，只有 `scan_id/lookback` 走夹具）。实测一轮：`observed:19`、`cases_created:11`（历史口径：现名 `tasks_created`）、
task `source:"jenkins"`、`job:"report-boot"`。
任何一步回 `blocked` 都要看 `payload.error.code` 是不是 `jenkins_*`，不要靠"页面有数据"下结论。


---

## 8. 部署实况（2026-12-01 深夜，无人值守跑完的那一串）

合并 → 推 `develop` → cron 自动打镜像 → 自动部署，全程没有手工 `kubectl`。Jenkins 上的账（时间为本机）：

| 镜像 job | 部署 job | 结果 |
| --- | --- | --- |
| `#30` `c264536 → 20261201-2311-c264536`（385s） | `#4` `deploy @ c264536`（309s） | **两个都 FAILURE**：等 Ready 5 分钟超时，pod `exitCode 127`。原因见 §5.5（合并残留裸单词 `D`） |
| `#33` `00a7b92 → 20261201-2338-00a7b92`（102s） | `#5`（71s） | SUCCESS，容器起来了；但线上验收第 7 节回 `blocked` ⇒ 暴露 `RUN_MOCK_AGENTS` 的问题（§5.4） |
| `#34` `dbf8f2d → 20261201-2348-dbf8f2d`（103s） | `#6`（71s） | SUCCESS：功能代码到齐，验收 22/0 |
| `#36` `765b158 → 20261202-0008-765b158` | `#7` | SUCCESS：文档同步后 cron 自己又滚了一次，`acceptance_online.sh` 在新 pod 上再跑仍 **22/0**（12/12 agent healthz、12 队列各 1 消费者）。**这就是常态**：每次推 develop 都会滚版，所以现网 tag 用 §5.1 那条命令查，不要相信任何文档里写的样本值（含本行）。 |

`#35` 之后 cron 例检都是「develop 无新提交，跳过」——链路自己在守着自己的 SHA。

### 8.1 部署后的线上验收（`bash deploy/acceptance_online.sh`，22 项全过）

```
通过 22 项 / 失败 0 项
巡检台账：{"status":"done","error":null,"observed":29}
```

关键几项实测值，留作下次的比对基准：`nodes_version=2026-12-01.2`；`/ui/`、`/bigscreen3d/`、
`/bigscreen3d/js/live.js` 均 200；Jenkins `configured=true reachable=true`，45 条 pipeline；
`/api/bus/topology` 的 `queues_missing: []` + 12 个 `mode_key`；`/api/agents/contracts`
`count:12` 且每条 `sample_input` 非空；巡检计划 `enabled=true`、`run_count` 会随 tick 自己涨、
`next_run_at` 有值、`last_error=null`。

### 8.2 容器内 Agent 的真凭据（不是看日志说起了）

* `:8101..8112` 十二个 `/healthz` 全 200，`svc` 名逐个是 `agent-monitor.scan`、`agent-triage.classify` 这种带 mode 的；
* `rabbitmqctl -p ci list_queues name consumers`：12 条 `q.agent.*` **每条恰好 1 个消费者**
  （多于 1 说明外部还有人在抢，0 就是 §5.4 那种 `blocked`）；
* `/api/bigscreen/snapshot` 里每个 agent 带 `queue_depth` / `unacked` / `consumers` / `reply_consumers`，
  扫完一轮之后 depth 全回 0，`e2e_avg_ms≈2300`。

> Pod 里查 `/proc/<pid>/environ` 是 Permission denied（进程属 uid 10001），别在这上面绕；
> 用"每条队列恰好 1 个消费者"证 `AGENT_MODE` 真的透传了，比读环境变量硬。

### 8.3 全链路自证（巡检之外的主链路）

`POST /api/scan {"scenario":"new_failure","wait":true}` → `status:"done"`、
`counts {observed:3, promoted:1, cases_created:3, errors_promoted:1, observed_only:2}`（历史口径：现名 `tasks_created`）、`error:null`；
随后 `GET /api/tasks` 里这些 task 全部走到 `closed`（12 个 mode 接力走完，没有停在 `blocked`）。
task `source` 同时能看到 `jenkins`（巡检来的）和 `mock-jenkins`（演示扫描来的），这是预期的两套入口，不是脏数据。

`/api/dlq` 里现存 55 条，最后一条落在 `14:21`（`expired`），再往上是 11-30 的
`contract_violation: 'classify' was expected` —— 那是 mode 拆分之前旧信封的存量，
NFS 上持久化带过来的。新一轮部署之后 DLQ 没有新增，不用清。

### 8.4 要退回去怎么退

`MODE=restore CONFIRM=yes BRANCH=develop bash deploy/deploy_allinone.sh`
（按 `deploy/.allinone_prev` 恢复形态 A 的副本数）。**别去动 30099**，它从形态 B 上线起就没有后端。

---

## 追加记（2026-12-08）：本文的 mock 消费端口径已被新一轮裁决取代

本文 §5.4 与 L13 的结论（「巡检依赖消费者，`30-allinone.yaml` 必须显式 `RUN_MOCK_AGENTS=1`」）
在当天是线上实测出来的真话，但当天晚些时候用户终裁推翻了它的处置方式：**mock 消费端不需要
打入编排层服务**。落地为：

* 两个编排层镜像（根 `Dockerfile` 与 `deploy/allinone/Dockerfile`）都不再安装 `agents`；
* `entrypoint.sh` 的 mock 启动循环与 `RUN_MOCK_AGENTS` 开关删除；mode/账号清单改从
  `iqe_orchestrator.common.bus_config` 读（13 账号星型权限照建，供外部 agent 用）；
* `30-allinone.yaml` 删 env；`30-allinone` 起没人消费时案件停在 `blocked`（等待补料）——
  §5.4 描述的「blocked + timeout」现象现在是**预期状态**而不是待修故障；
* 静态守门测试同步换契约（`test_deploy_scripts_static.py`：禁止 agent 启动路径、
  禁止镜像拷装 agents）；`build_image.sh` 镜像内自检去掉 `iqe_agents` 依赖。

「没有消费者时该报 no_consumer 归因」这条 L13 遗留依然有效，只是优先级降了。
当前口径看 [deploy/allinone/README.md](../deploy/allinone/README.md) §1/§5。
