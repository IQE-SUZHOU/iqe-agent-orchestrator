# AGENTS.md — IQE CI 分诊编排系统（后端工作区）

> 给在这个仓库里干活的 AI 与新同事。三段式：**项目是什么** → **改东西的规则** → **别人已经踩过的坑**。
> 最后一节是与人类协作的硬约束，**优先级最高**，与前面任何一条冲突时以它为准。
> 语言：本仓库代码注释、文档、提交说明、对话一律**中文**（代码标识符除外）。

---

## 1. 一句话架构

Mock 出来的 CI 失败分诊流水线：**Jenkins 巡检发现失败 → 定位根因 → 三闸门裁决 → 修复/取证 → 回归 → 建单 → 日报**。
由 1 个编排层（LangGraph）驱动 12 个 Mock Agent 进程（**一 mode 一进程一队列对**，见 `docs/architecture/12-队列按mode拆分与跨团队强制边界.md`），全部通过 RabbitMQ 通信，状态落 Postgres，Web UI 是独立 Vue SPA。

**这是 Mock 演示系统**：Agent 的"智能"来自夹具与剧本，不是真做 RCA。价值在**编排与契约的正确性**，不在业务真实度。

规模（数字会变，用命令自证）：

| 维度 | 当前 | 自证命令 |
|---|---|---|
| 契约 stage / mode | **8 个 stage 键，展开 12 个 mode**（`reporting.daily` 已下线，日报改编排层进程内汇总） | `python -c "import json;d=json.load(open('orchestrator/src/iqe_orchestrator/common/data/schemas/stage-contracts.json'));print(len(d['stages']), sum(len(v['modes']) for v in d['stages'].values()))"` |
| 流程图节点 | 12 个（两分支三闸门；一个 stage 可对应多个节点：reviewer=gate1/2/3、reproduction=evidence/verify、regression=check/bisect、reporting=case） | `docs/architecture/01-架构总览.md` |
| Agent / 部署单元 | 代码里 **12 个 mode 进程**（脚本按 8 stage 发、进程按 mode 起，`AGENT_MODE` 认领）+ 1 编排层；**线上只跑编排层** —— mock agent 已于 2026-11-30 从 k8s 删除，后续由业务自主对接（见 §5.6） | `kubectl -n ci-triage get deploy --no-headers \| grep -c '^agent-'` 期望 `0` |
| 数据表 | 15 张 | `grep -c 'create table if not exists' orchestrator/src/iqe_orchestrator/migrations/001_init.sql` |
| 北向 HTTP 端点 | 24 个 | `make api-audit` |
| 编排节点声明 | 12 条（`nodes.json`，**生成物**，P3 起是执行期唯一依据） | `make gen-check` |
| 节点配置真源与世代 | PG `config_revisions`（迁移 002）；启动物化到 `<PLANS_DIR>/nodes/`，每条 case 钉住一代（`progress.nodes_version`） | `curl :8080/readyz` 看 `nodes_version` / `degraded_config` |

| 离线自检断言 | 143 | `make selfcheck` |

---

## 2. 仓库地图

```
orchestrator/src/iqe_orchestrator/   编排层（唯一能发命令的人）
  ├── graph.py          5 内核节点元循环：resolve_plan → validate_plan → step ⇄ advance → finalize
  ├── plan.py           计划解析（workflow / LLM / builtin）+ Validator V0–V9
  ├── dispatch.py       发命令 → 等回执（进程内 Future 按 idempotency_key 配对）
  ├── app.py            FastAPI HTTP 端点（数量以 `make api-audit` 自证，明细在 docs/api/）；web.py 托管 Vue SPA
  ├── scan.py scheduler.py reporting.py
  └── common/           ← 共享层真源（bus/db/envelope/contracts/config/paths/tools）
agents/src/iqe_agents/
  ├── monitor triage reviewer remediation reproduction regression ticketing reporting
  └── common/           ← orchestrator/common 的**副本**，必须 make sync-common 同步
web-ui/                 Vue 3 + Naive UI SPA（base=/ui/），src/api/client.ts 是唯一出口
tests/                  unit / contract / integration 三层（markers）
docs/api/               北向接口文档 + 变更日志 + OpenAPI 快照（前端对接权威）
docs/architecture/      00–12 设计文档（07 是通信契约总表，09 是节点元数据化方案，12 是队列按 mode 拆分的裁决）
deploy/                 build_image.sh / deploy_image.sh（deploy.sh = 两者串联）+ jenkins/ 两条流水线 + k8s 清单 + secrets.env(gitignored)
scripts/                sync_common.sh / run_local.sh / check_secrets.sh
tools/api_doc_audit.py  接口文档四方比对（代码/文档/前端/线上）
demos/ 8 个 Agent 单文件 demo（拷走即跑，除 aio_pika 只用标准库）
.plans/                 运行期落盘的执行计划，已 gitignore，别提交（本地会攒几百个目录）
```

两个子项目各自独立 `pyproject.toml`，根 `pyproject.toml` 只放开发工具与统一配置，**根不打包**。
入口命令：`ci-orchestrator`、`ci-agent-{monitor,triage,reviewer,remediation,reproduction,regression,ticketing,reporting}`（脚本按 8 stage 发，**进程按 mode 起**：`AGENT_MODE` 认领 12 个 mode 之一，见 `scripts/run_local.sh`）、`ci-selfcheck`、`ci-db-migrate`、`ci-broker-setup`。

---

## 3. 六条不变量（改代码前必须守住）

1. **只有编排层能向命令面发布**。Agent 只能把 `{mode, input}` 变成 `{stage, attempt, status, output|error}` 发回结果面。破坏这条 = 破坏整个架构，不接受。
2. **契约以 `stage-contracts.json` 为准**。它是唯一真源；文档解释它、代码读它，任何一方与它冲突，改那一方。
3. **图是数据驱动的**：LangGraph 只编译一次 5 个内核节点，具体走哪些阶段由每个 case 的 plan 决定（`thread_id = f"{case_id}#{gen}"`）。加新阶段 = 改契约 + workflow YAML，**不是**加图节点。
4. **编排层必须单实例**（`replicas: 1` + `strategy: Recreate`）。回执配对用的是进程内 Future，多副本会让回执找不到人。
5. **说不通的消息进 DLQ，不回错误**。信封不合法、入参不合规 → `dlq` 表 + 广播，这是唯一的失败可见面。
6. **`common/` 是"一份源码、两处副本"**。改 orchestrator 侧后必须 `make sync-common`，`tests/contract/test_common_parity.py` 按 **sha256** 逐文件比对（等价于字节一致），不一致直接红。

---

## 4. 配置与运行

配置**全部来自环境变量**，同一镜像不同 env 跑 13 个单元（1 编排 + 12 mode Agent，`AGENT_MODE` 认领）。真源 `common/config.py`，**在 import 时读一次成单例**（文件末尾 `cfg = Config()`）：

> ⚠️ **env 没有热更新**：改环境变量必须重启进程（`cfg` 在 import 时定型）。
> **契约 JSON 有**：`common/contracts.py` 的缓存 key 含 `mtime_ns` 与 `size`，覆盖
> `stage-contracts.json` 之后下一次读取就生效，不用重启进程、也不用 re-import。
> 但**运行中的 case 不受影响**——它按 plan 里 pin 的 mode 跑完（`docs/architecture/09` §5.2）。
> 更大的「配置进 PG + 管理接口热替换」按 09 方案推进，别在业务代码里临时加 hack。

常用旋钮（完整表看 `config.py`）：

| 变量 | 默认 | 备注 |
|---|---|---|
| `AMQP_URL` / `PG_DSN` | 本机 127.0.0.1 | 集群里由 ConfigMap/Secret 注入；`cfg.redacted()` 会去敏 |
| `HTTP_PORT` | **8080** | 单元在容器内同端口；本机 run_local 一 mode 一端口（编排 8080 + Agent 8101..8112）；对外只有 NodePort **30099** |
| `MAX_INFLIGHT_CASES` | 4 | 并发 case 的信号量 |
| `STAGE_TIMEOUT_S` / `STAGE_MAX_ATTEMPTS` | 30 / 2 | 阶段超时与重试 |
| `MAX_REVIEW_LOOPS` | 2 | 闸门回环上限 |
| `REVIEW_PAUSES_ENABLED` | False | 评审暂停总开关；开着重启编排栈才生效（§6，见 graph.md） |
| `REVIEW_STEP_DELAY_S` | 0 | 慢动作旋钮：每步派发前 sleep 的秒数，给检查点页挂断点留时间窗；生产保持 0 |
| `PLAN_MODE` | `auto` | `auto`\|`strict`\|`llm_only`；`MOCK_LLM_ENABLED=true` 时用 mock planner |
| `REPORT_TZ` | **UTC** | 日报的"一天"按它划分，别混进本地时区 |
| `SCAN_STARTUP_DELAY_S` | 30 | Agent Pod 比编排层晚就绪，宽限期防首轮误判 timeout |
| `MOCK_SCENARIO` / `MOCK_DELAY_MS` / `MOCK_FAILURE_RATE` | default / 150:500 / 0 | 剧本行为 |
| `IQE_WEB_DIST` | 未设 | SPA 产物目录查找顺序：env → `./web-ui/dist` → 包内 `web_dist` |

本地：`make run-local`（起 13 个进程：1 编排 + 12 mode Agent，默认连集群 MQ/DB）；**开发期不碰集群**：
`bash scripts/dev_infra.sh start` 用 allinone 镜像只起本机 PG + RabbitMQ（应用代码仍跑本机 venv，
改完重启进程即生效），然后 `LOCAL_INFRA=1 make run-local`。`dev_infra.sh status|stop|reset` 管理生命周期。集群事实：namespace `ci-triage`，只剩 1 个 Deployment（`orchestrator`，8080）+ 一个 Service `ci-triage-ui` NodePort 30099，镜像仓库 `172.31.0.3:7777/iqe-agent-orchestrator/`。

---

## 5. 改东西的规则

### 5.1 改契约（阶段 / mode / 输入输出）
`common/data/schemas/stage-contracts.json` → `../.venv/bin/python tools/gen_modes_detail.py` → `make sync-common` → 同步 Agent 剧本与夹具 → `make selfcheck`（**143** 断言必须全绿）→ `pytest -m contract` → 回填 `docs/architecture/07` → 若影响 HTTP 响应，走 5.3。

* `stages.<stage>.input/output` 是**手写的 stage 级并集**；`modes_detail` 是**生成物**，
  从 `tests/fixtures/golden/` 的真实运行样本派生，**不许手改**（`tests/contract/test_modes_detail.py`
  会跑 `gen_modes_detail.py --check` 拦漂移）。
* 加了新 mode 或改了入参字段，先重采 golden 再生成：
  `../.venv/bin/python tools/capture_golden_traces.py --live <实例>`（只读接口）。
* 校验函数 `validate_stage_contract(stage, which, mode=None)`：传 mode 才启用单 mode 约束
  （`verify` 必带 `remediation`、`bisect` 必带 `change_window`…）；不传保持历史宽松口径。

### 5.1.1 改节点语义（给什么入参 / 怎么裁决 / 往哪落库）
`common/data/schemas/nodes.json` 是**生成物**，由 `tools/gen_nodes_v1.py` 从代码事实生成，**不许手改**
（`make gen-check` 与 `tests/contract/test_nodes_parity.py` 都会拦）。P3 起它就是执行路径的唯一依据：
`graph._step` 每步先 `node_registry.current().must_node(stage, mode)`，入参 / 动词 / 落库 /
成功后状态全部来自声明，`graph.py` 里已经没有 stage/mode 字面量
（`test_graph_no_longer_hardcodes_node_semantics` 会把它们抓出来）。

改一条节点语义的正确顺序：**只改 `tools/gen_nodes_v1.py` 的三张映射表**
（`INPUT_BINDINGS` / `VERB_BINDINGS` / `ARTIFACT_BINDINGS`）→ 重新生成 → 跑 parity；
不要往 `graph.py` 里加 stage 分支。只有两种改动需要动内核代码，且必须四处对齐：
新增 **provider** → `common/node_registry.py`（两份 `common/` + `make sync-common`）
+ `nodes.schema.json` 的 `providers` 白名单 + `gen_nodes_v1.py` 的白名单常量 + parity 的白名单比对；
新增 **writer** → `graph._store_artifacts` 的分派体 + `artifact_writers` 白名单，同上。

P3 之前的实现冻结在 `tools/legacy_step_semantics.py`（逐字来自切换那一刻的 `graph.py`）。
它是等价性唯一对手：golden 采集与 parity 双跑都以它为基准，**别删、别"顺手改成新写法"**。
provider 的三种兜底别混用：`default` 只在**缺键**生效，`or_default` 在 **falsy** 生效，
`fallback` 是 falsy 时换另一个 provider；`state` 加 `required: true` 才会 KeyError fail-fast。
超时 / 重试的优先级是 **计划 step > 节点 `dispatch` > `cfg`**（`graph._dispatch_param`；
`plan.parse` 会把没写的字段预填成 cfg 默认值，所以"等于默认"按没处理）。

**发布与世代（P4）**：运行期生效的那一版存在 PG `config_revisions`，唯一入口是
`hotreload.publish()`（顺序固定：校验 → 写库 → 物化 `<PLANS_DIR>/nodes/` → 换内存指针；
P5 才有 HTTP 接口）。`<PLANS_DIR>/nodes/*.json` 与 `config_revisions.doc` 都是**产物**，
手改等于伪造真源；要改内容还是回到 `gen_nodes_v1.py` 重新生成再发布。回滚 = 把历史里那一版的
**内容**再发布一次（占新版本号，走同一套校验）。`_run` 开头把世代钉进
`state["nodes_version"]`，所以发新配置不影响在飞 case；`_nodes()` 里那句"取不到回落 current"
只该在重启后旧版被裁掉时命中，命中会打 `ci_nodes_pin_fallback_total`。
PG 挂了服务照样起（退回镜像内基线 + `/readyz` 报 `degraded_config=true`），别改成 fail-fast。
`node_registry` 的 `_lock` 必须是 **RLock**：`current()` 会在持锁分支里调 `swap()`，
换成 `Lock` 就是首次装载自锁死。

### 5.2 改共享层
只改 `orchestrator/.../common/`，然后 `make sync-common`。**不要直接编辑 `agents/.../common/`**，会被下次同步覆盖。

### 5.3 改 HTTP 接口（前端会被影响）
四步，缺一不可：① `docs/api/CHANGELOG.md` 加条目并选标记（🆕♻️⚠️🗑️❌📝）+ 写清"前端动作"；② 改 `docs/api/README.md` 对应条目与 §2 索引表；③ 同步 `docs/architecture/07` 的索引行；④ `make api-audit` 通过后 `make api-audit-update` 刷基线。
`make api-audit` 退出 1 = 有改动没登记，**不许绕过**。（它扫不到响应字段变动，见 §6。）

### 5.4 Python 风格
3.12+；行宽 100（black/isort/ruff 三处配置一致；ruff 关掉了 `E501`，行长交给 black）；`from __future__ import annotations`；全异步栈（aio-pika + asyncpg）。
注释与 docstring 解释**为什么**，不解释 what —— 仓库里已有的注释都是这个风格（例：`deploy/deploy.sh` 解释"曾经就漂过一次：review → reviewer"）。
路径一律走 `common/paths.py`（包内资源 `common/data/`），**不要假设源码目录旁边就是仓库根**：镜像里代码装在 site-packages。
mypy 有存量错误（约 99 处 / 18 文件），**别新增**；不要顺手全量格式化无关文件。

### 5.5 测试与验收（改完必须自证，别只说"应该可以"）

| 命令 | 何时 | 期望 |
|---|---|---|
| `make test`（= `-m "unit or contract"`） | 每次提交前，离线秒级 | 全绿（当前 200 passed） |
| `make selfcheck` | 动过契约/剧本 | `断言总数：143 … 全部通过` |
| `make gen-check` | 动过 `graph.py`/`plan.py`/golden/契约 | `modes_detail 已是最新` + `nodes.json 与代码一致` |
| `make lint && make typecheck` | 每次 | ruff 干净；mypy 不多于存量（当前 90） |
| `make api-audit` | 动过 `app.py`/`web.py`/`web-ui/src/api` | 退出 0 |
| `make test-integration` | 需要真实链路：编排层 + 8 Agent 在跑 | 当前 43 passed |

**开发阶段一律先在本机验证，不动 k8s**：`bash scripts/dev_infra.sh start`（只起本机 PG + RabbitMQ）
→ `LOCAL_INFRA=1 bash scripts/run_local.sh` → 集成测试用
`set -a; . deploy/secrets.env; set +a; eval "$(bash scripts/dev_infra.sh env)"; ORCH_BASE_URL=http://127.0.0.1:8080 make test-integration`。
⚠️ `deploy/secrets.env` 里的 `PG_DSN` 指向**集群库**，不 eval 本机 env 会把测试数据写进线上。

### 5.6 部署
构建与部署是**两个脚本**，各管一段、互不越界：

| 脚本 | 只做 | 绝不做 |
|---|---|---|
| `deploy/build_image.sh` | `docker build` + 镜像内 selfcheck + 推 Harbor | 任何 kubectl |
| `deploy/deploy_image.sh` | 渲染清单 + 建库/建 broker/建 Secret + apply + rollout | 任何 build；**部署 Agent**（12 个 mode 进程不上 k8s，只往 Secret 写账号） |
| `deploy/deploy.sh` | 二者串联（等价老行为） | — |

**部署范围只有 orchestrator；mock agent 已彻底下线（2026-11-30）**：`deploy_image.sh` 只 apply
`00-infra.yaml` + `20-orchestrator.yaml`，永不 apply `k8s/21-agents.yaml`。集群里原先遗留的
8 个 `agent-*` Deployment 已 scale 0 → 删除，Namespace `ci-triage` 只剩 `orchestrator` +
`ci-triage-ui`(30099)（没有 per-agent Service，删它们不动任何服务发现）。
**Agent 后续由各业务自主对接自己的实现**，`21-agents.yaml` 降级为参考实现（协议 / 队列 / 账号
划分的样例；已按拆分口径重写为 12 个 per-mode Deployment，由 `tools/gen_agents_yaml.py` 生成，别手改），
别 apply —— 那会把 12 个 mock 消费者拉起来抢同一批 `q.agent.<stage>.<mode>` 队列。
Secret 里 `AMQP_ORCH` + 12 个 `AMQP_<STAGE>_<MODE>` 键照旧生成（名单取自 bus-queues.json 的 modes 表）：
业务对接要复用同一批 per-mode 队列与 `ci_agent_<stage>_<mode>` 账号，删了他们就接不上。
`00-infra.yaml` 的 `SCHEDULER_ENABLED` 已置 `"false"`：没 agent 接活时定时扫描只会产出必然失败的
case（`STAGE_TIMEOUT_S × STAGE_MAX_ATTEMPTS` 后 error）。业务接入后自行改回 `"true"`，或直接
`POST /api/scan` 触发。
部署验收只看 orchestrator 的 rollout + `/readyz` + `/api/config`，不验端到端跑单；
要端到端就在本机起 agent（`scripts/run_local.sh`）连同一个 broker。

`MODE=status`（只看现状）/ `dry-run`（`kubectl diff`，只读）/ `deploy`（真改）三档；
tag 规则只在 `build_image.sh` 里（`时间-git短sha[-dirty]-内容哈希12位`）。
两个脚本都有内容哈希门禁（tracked 文件数 < 100 直接退出，防把构建上下文搞丢）。
**别在 git worktree 的 `backend/` 分支目录里跑部署** —— 那是重构前的旧代码。

CI 侧两条 Jenkins Pipeline 任务（`deploy/jenkins/`，详见该目录 README）：
`iqe-agent-orchestrator_build-image` 与 `iqe-agent-orchestrator_deploy-image`。
Jenkinsfile **不含任何构建/部署逻辑**，只是取码 + 调上面两个脚本 + 转述 `##KEY=value`。
装任务前先 `make jenkins-check`（拦 Groovy 转义 / sh 语法 / 参数注册三类"一跑就炸"的错），
再 `make jenkins-install`（需 `JENKINS_AUTH`；装完用 sha256 自证与源文件逐字节一致）。

---

## 6. 已经踩过的坑（别再发现一遍）

| 坑 | 事实 | 对策 |
|---|---|---|
| Harbor 同 tag 重推不生效 | 节点缓存按 tag 命中 | tag 里带内容哈希，别复用 tag |
| `common/` 两份漂移 | parity 测试按字节比 | 改完 `make sync-common` |
| 阶段 / mode 名单脚本硬编码 | 曾漂过 `review` vs `reviewer` | `deploy_image.sh` 从 bus-queues.json 的 modes 表读名单（与 broker 账号同源），勿写死 |
| 手滑把 mock agent 拉回线上 | `21-agents.yaml` 还在仓库里，顺手 `kubectl apply -f` 就把 12 个 mock 消费者重新上线，与业务自己的实现抢同一批 `q.agent.<stage>.<mode>` 队列（同一队列 = 命令被随机一方吃掉） | 集群只 apply `00-infra.yaml` + `20-orchestrator.yaml`；要试 mock agent 用本机 `scripts/run_local.sh` |
| 关了 `SCHEDULER_ENABLED` 以为全停 | `scheduler.py:start()` 无条件起 `_daily_loop`，`REPORT_AT`（默认 18:00 UTC）每天仍会跑一次日报。`reporting.daily` 下线后日报已是编排层进程内自汇总落库、不经总线，不再产生「投出去没人接」的死信，但它**照跑** | 该开关只管 `_scan_loop`（每小时扫描）；日报要停得改代码把 `_daily_loop` 纳入开关 |
| Jenkinsfile 里写 `\%`、`#` 注释、少个引号 | Groovy 解析失败，报错只给 `unexpected char`，跑完才看得见 | `make jenkins-check`（含 bash -n）先拦 |
| Declarative 参数要首跑才注册 | 新任务 `buildWithParameters` 回 400 not parameterized | 安装器把参数定义直接写进 config.xml，并逐个核对参数名 |
| 编排层多副本 | 回执配对是进程内 Future | 保持 `replicas: 1` + `Recreate` |
| `/` 返回 HTML | 现在 302 → `/ui/`；`dist` 缺失时改 503 | 别 `fetch("/")` 解析 HTML |
| `/ui/api/*` 404 变 HTML | SPA 回落对服务端前缀**不生效**（`web.py:SERVER_PREFIXES`） | 探活别打 `/ui/...` |
| 发了新版用户仍看到旧页面 | `/ui/` 只给 ETag/Last-Modified 时浏览器按启发式缓存 index.html（约 `(now-mtime)/10`，镜像里 mtime 是构建时间 → 能到小时级），实测新版浅色上线后用户仍看到旧黑色版且不发请求 | HTML 壳 `no-cache`、只有带哈希的 `/ui/assets/*` 走 immutable（`web.py:cache_control_for`）；排查先比 `curl -sI` 与 `md5` 对比线上资产，再看标签页标题：`CI Triage · 编排控制台`=缓存的旧版 |
| `limit` 不校验 | `limit=-1` 直接 **500**；`0`→空数组；`abc`→422 | 前端自己夹范围 |
| 证据没有 `body` | 只有 `excerpt`（`left(body,400)`），且是 JSON 不是下载 | 要全文得改后端 |
| `progress` 键集会变 | 进行中 15 键含 `updated_at`；完成后换成 `finished_at`，少 `requested_focus` | 前端按可选字段处理 |
| `trace` 里混入 monitor | monitor 行 `case_id` 为 `null`，靠 `run_id` 关联 | 别按 `case_id` 二次过滤 |
| OpenAPI 没有响应 schema | 后端**没写 `response_model`** | 接口审计扫不到响应变动，必须人工标注 CHANGELOG |
| `/api/config` 裸 fetch | 在 `AppShell.vue` 里绕过 `client.ts` | 新代码一律走 `client.ts` |
| `.plans/` 越跑越多 | 每个 case 落一份 YAML（本地已攒几百） | 已 gitignore，别 `git add -A` |
| 定时日报没跑起来 | `scheduler.py` 传参顺序与 `trigger_daily(gw, db, *, day)` 不匹配，异常被 `_daily_loop` 吞掉 | 已知 P1，未修；改动前先读 `docs/architecture/08 §12-1` |

---

## 7. 明确不做

* 不做真实 RCA、不接真实 Jenkins/Jira（`TICKET_BACKEND=jira-mock` 是刻意的）。
* 不在演示代码里做鉴权 —— HTTP 端点当前**无鉴权**，这是既定范围，别"顺手加"，也别当真部署到公网。
* 不追求 mypy 全量归零、不追求响应模型补全（要做得单独立项）。
* `docs/architecture/09` 的节点元数据化 + 热更新尚未落地：方案已定稿，**未得到明确指令不要开工**。

---

## 8. 与人类协作的硬约束（最高优先级）

1. **回复用中文**，简短直接：先结论、再证据、再下一步。不要把没跑过的命令说成"应该能过"。
2. **并发上限：最多 2 个 subagent**。本机推理引擎性能有限，超开会一起变慢变笨。能自己直接读的别派出去。
3. **无人值守时盯住目标本身**，不为"步骤做完了"停下；每个阶段用可验证的证据（命令 + 输出）自证，最终交付时汇总。
4. Git 纪律：
   * 只 `git add <具体文件>`，**永远不许 `git add -A` / `git add .`**（工作树里有别人的改动、`.plans/`、`secrets.env`、`web-ui/dist`）。
   * 窄提交，一个提交一件事；**提交信息里不要用反引号**。
   * **不改写已推送的历史、不 force-push**。历史里已存在的问题按「只推新提交 + 轮换凭据」处理。
   * 提交前跑 §5.5 的离线门禁；改动涉及别的并行会话正在编辑的文件，先确认。
5. **任何凭据不得写入被跟踪文件**（`.pre-commit` 的 `check_secrets.sh` 会拦）。本地只从 `deploy/secrets.env` 读，它已 gitignore。发现明文口令按"轮换 + 推新提交"处理，不讨论抹历史。
6. 破坏性操作（删集群资源、删镜像、`git reset --hard`、清库、改分支保护）**必须先向人确认**。
7. 任务系统里**不许自行把任务标记为完成/取消**：做完提交验收申请，由人确认。
8. 不确定就问，但一次问清；不要为了稳妥把一件明确的事拆成多轮反复确认。
