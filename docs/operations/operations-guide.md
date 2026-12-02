# IQE CI 分诊系统 · 运行手册

> 英文版见同目录 `operations-guide-en.md`（命令 / 队列名 / 账号 / 指标逐字一致，散文译成英文；「真实输出」块保留脚本原始中文抓取）。
> 一篇讲完 4 件事：**① 怎么跑起来 → ② 消息队列和账号密码 → ③ 以一个 mock agent（triage）为例，从 agent 视角讲"收 / 处理 / 发" → ④ Web UI 上能观测什么**。
> 本手册的命令都在 `local/iqe-allinone:demo` 容器里实测过（12/12 agent healthz 200、`/api/scan` 出 3 个 case、参考 agent 真连跑通）。

**30 秒认识这个系统**：它是一条 **mock（假数据）的 CI 失败分诊流水线**——"Jenkins 巡检发现失败 → 定位根因 → 三道闸门裁决 → 修复/取证 → 回归 → 建单 → 日报"。
1 个**编排层**（状态机，负责"下一步走哪个阶段"）驱动 **12 个 agent 进程**；大家不直连，全靠 **RabbitMQ**（一种消息队列：agent 把任务/结果放进队列，别人从队列里取，互相不知道对方在哪）收发消息；状态存 **Postgres**（数据库）；上面盖了一层 **Vue 单页 Web UI**（`/ui/`）。

> ⚠️ 这是演示系统：agent 的"智能"来自预设剧本（`fixtures/`），不是真的做根因分析（RCA）。
> 价值在**编排与消息契约的正确性**。业务方将来替换的只是 handler 里的剧本逻辑，架构不动。

> 术语先垫一下（后面反复出现）：
> - **stage / mode**：流水线阶段 / 阶段里的子任务。12 个 agent 就是 12 个 `stage.mode`（如 `triage.classify` = 分诊阶段的"分类"子任务）。
> - **信封（envelope）**：agent 之间发的 JSON 消息，分 `command`（命令）和 `result`（结果）两种。
> - **L2 直发**：agent 开发者手动触发自己那条「收→处理→发」的验证方式（第二部分 §4）。

---

## 一、怎么跑起来（从零到跑通）

### 1. 拿代码（clone / 分支）

```bash
# 仓库在 GitHub：IQE-SUZHOU/iqe-agent-orchestrator，分支 dev_red_yzh
git clone -b dev_red_yzh git@github.com:IQE-SUZHOU/iqe-agent-orchestrator.git
cd iqe-agent-orchestrator
# 本机没有 clone 过、或想更新到最新：
#   git -C <仓库目录> pull origin dev_red_yzh
```

> 本机示例路径是 `/home/zhyuan/Desktop/LAIC/iqe-agent-orchestrator`，换成你自己的 clone 位置即可。

### 2. 约定：本机 docker 要带 sudo

普通用户对 `docker.sock` 没有权限，直接 `docker …` 会报 `permission denied`。
**本手册每条 docker 命令都带了 `sudo`，照抄即可**（文档里写 `docker` 没带 sudo 的话，都要自己补上）。

### 3. 六步跑通（线性照做，冷构建约 10 分钟；缓存热 1–2 分钟）

```bash
cd /home/zhyuan/Desktop/LAIC/iqe-agent-orchestrator   # 换成你自己的仓库位置

# ① 构建 allinone 镜像（编排层 + 12 agent + PG + RabbitMQ 全塞进一个镜像）
#    注意是 build_allinone.sh（一体演示镜像），不是 build_image.sh（生产主镜像）
sudo PUSH=0 ALLINONE_REPO=local/iqe-allinone TAG=demo bash deploy/build_allinone.sh
#    PUSH=0 = 只留在本地不推镜像仓库；TAG=demo 是自取的名字
#    产物：local/iqe-allinone:demo

# ② 起容器（容器内：PG:5432 / RabbitMQ:5672+管理台15672 / 编排层:8080 / agent:8101-8112）
sudo docker run -d --name ci-allinone -p 18080:8080 -p 15672:15672 \
  local/iqe-allinone:demo
#    -p 18080:8080：宿主 18080 → 容器编排层 8080（Web UI 和 HTTP API 都走它）
#    -p 15672:15672：RabbitMQ 管理台，排障才用（登录 ci_integration / ci-demo-pass，见第二部分）

# ③ 等约 20 秒，验编排层活着
sudo docker exec ci-allinone curl -s http://127.0.0.1:8080/readyz; echo
#    期望（单行 JSON）：
#    {"status":"ready","svc":"orchestrator","workflows":3,"plan_mode":"auto","nodes_version":"...","degraded_config":false}
#    注意：/readyz 只反映编排层，不包含 agent 状态——agent 要用下一步逐个验

# ④ 逐个验 12 个 agent（端口 8101–8112，期望 12 行 200）
sudo docker exec ci-allinone sh -c 'for p in $(seq 8101 8112); do echo -n "$p "; curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:$p/healthz; done'

# ⑤ 看 Web UI
sudo docker exec ci-allinone curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8080/ui/
#    期望 200；宿主浏览器开 http://127.0.0.1:18080/ui/（第四部分讲每个页面看什么）

# ⑥ 触发一轮全链路扫描（编排层驱动 12 agent，mock 剧本建 3 个 case 并跑完）
curl -s -X POST http://127.0.0.1:18080/api/scan \
  -H 'Content-Type: application/json' -d '{"scenario":"new_failure"}' | head -c 300; echo
#    期望：{"scan_id":"...","status":"done","counts":{"observed":3,...,"cases_created":3,...},"cases":[...],...}
#    注意：cases_created 嵌在顶层 counts 里，不是顶层键；case 数由剧本 new_failure 决定（=3），请求体里没有 cases 字段
```

### 4. 容器里内置的小工具（进容器后直接跑）

```bash
sudo docker exec -it ci-allinone sh    # 进容器
```

| 命令 | 说明 |
|---|---|
| `demo-pipeline` | 直接跑默认 5 步链路演示 |
| `mock-inject-triage` | L2 直发：给任一 agent 发 1 条命令（用法 `mock-inject-triage -h`） |
| `ci-selfcheck` | 离线自检，期望 145 断言全过 |
| `ci-db-migrate` | 幂等建库建表；启动时已自动跑过；手动重跑要带 `PG_DSN` 环境变量 |
| `ci-broker-setup` | 幂等建 RabbitMQ 账号/队列；启动时已自动跑过；`--dry-run` / `--verify` 只读核对 |

---

## 二、消息队列详情 + 账号密码

### 1. 拓扑：谁收、谁发、有哪些队列

容器启动时（`deploy/allinone/entrypoint.sh` 的 setup_broker 段，首次创建、已建则跳过）在 vhost `ci` 下建好：

- **4 个 topic exchange**：`ci.cmd`（命令面）、`ci.result`（结果面）、`ci.event`（事件面）、`ci.dlx`（死信）
- **28 条队列**：`q.agent.<stage>.<mode>` ×12（agent 收命令）+ `q.orch.<stage>.<mode>` ×12（编排层收结果）+ `q.dlq` + `q.orch.events` + `q.audit.events` + `q.audit.results`

```
编排层(ci_orch) ──ci.cmd: ci.cmd.<stage>.<mode>──► q.agent.<stage>.<mode> ──► 你的 agent 消费
     ▲                                                              │
     └────────────ci.result: ci.result.<stage>.<mode>◄──────────────┘ 你的 agent publish_result
```

规则一句话：**只有编排层能发命令（`ci.cmd` 全段）；每个 agent 只能收自己的 `q.agent.*`、只能发自己的 `q.orch.*`（最小权限，账号级别隔离）**。

### 2. 12 个 agent 速查表（照表查你负责的那行）

| # | agent（stage.mode） | 收命令队列 | 发结果队列 | 账号 | rk（结果） | 容器内端口 |
|---|---|---|---|---|---|---|
| 1 | monitor.scan | q.agent.monitor.scan | q.orch.monitor.scan | ci_agent_monitor_scan | ci.result.monitor.scan | 8101 |
| 2 | triage.classify | q.agent.triage.classify | q.orch.triage.classify | ci_agent_triage_classify | ci.result.triage.classify | 8102 |
| 3 | reviewer.gate1 | q.agent.reviewer.gate1 | q.orch.reviewer.gate1 | ci_agent_reviewer_gate1 | ci.result.reviewer.gate1 | 8103 |
| 4 | reviewer.gate2 | q.agent.reviewer.gate2 | q.orch.reviewer.gate2 | ci_agent_reviewer_gate2 | ci.result.reviewer.gate2 | 8104 |
| 5 | reviewer.gate3 | q.agent.reviewer.gate3 | q.orch.reviewer.gate3 | ci_agent_reviewer_gate3 | ci.result.reviewer.gate3 | 8105 |
| 6 | remediation.fix | q.agent.remediation.fix | q.orch.remediation.fix | ci_agent_remediation_fix | ci.result.remediation.fix | 8106 |
| 7 | reproduction.verify | q.agent.reproduction.verify | q.orch.reproduction.verify | ci_agent_reproduction_verify | ci.result.reproduction.verify | 8107 |
| 8 | reproduction.evidence | q.agent.reproduction.evidence | q.orch.reproduction.evidence | ci_agent_reproduction_evidence | ci.result.reproduction.evidence | 8108 |
| 9 | regression.check | q.agent.regression.check | q.orch.regression.check | ci_agent_regression_check | ci.result.regression.check | 8109 |
| 10 | regression.bisect | q.agent.regression.bisect | q.orch.regression.bisect | ci_agent_regression_bisect | ci.result.regression.bisect | 8110 |
| 11 | ticketing.create | q.agent.ticketing.create | q.orch.ticketing.create | ci_agent_ticketing_create | ci.result.ticketing.create | 8111 |
| 12 | reporting.case | q.agent.reporting.case | q.orch.reporting.case | ci_agent_reporting_case | ci.result.reporting.case | 8112 |

> 日报（`reporting` 的 `kind=daily`）复用 reporting.case 通道（`input.kind=daily`），不是第 13 个 agent。

### 3. 账号矩阵（全部实测：`list_users` 共 15 个用户——14 个 `ci_*` 账号 + `guest`）

| 账号 | 数量 | 用途 | 口令 | 权限 |
|---|---|---|---|---|
| `ci_orch` | 1 | 编排层：发 `ci.cmd.*` 全段 + 收 `q.orch.*` / `q.dlq` / 审计队列 | `ci-demo-pass` | policy 通配 + 结果/死信/审计段读写 |
| `ci_agent_<stage>_<mode>` | 12 | 各 agent：只收自己的 `q.agent.*`、只发自己的 `ci.result.*` | `ci-demo-pass` | configure/write/read 仅自己 3 段（最小权限） |
| `ci_integration` | 1 | 集成测试 + **RabbitMQ 管理台登录**（management tag） | `ci-demo-pass` | 管理台可看全拓扑，但**不是** administrator（不能建用户/改权限/动别的 vhost） |
| `guest` | 1 | RabbitMQ 自带默认账号 | （随机口令） | **已弱化，不可用**（见下） |

- **demo 口令 `ci-demo-pass` 的来历**：容器环境变量 `CI_DEMO_PASS`（`deploy/allinone/entrypoint.sh:11`，默认值 `ci-demo-pass`）。同一口令派生出：PG 的 `postgres` 密码、14 个 `ci_*` MQ 账号的密码（`ci_orch` + 12 个 agent + `ci_integration`；`guest` 是随机口令，除外）。k8s/生产侧对应的 secret 叫 `CI_APP_PASS`，demo 里不用管。
- **guest 是"弱化"不是"删除"**：entrypoint 启动时对它做三件事——换随机口令、清空权限（`/` 和 `ci` 两个 vhost）、去掉 administrator tag。所以 `rabbitmqctl list_users` 里还能看到 guest，但它**登不上、什么也干不了**。管理台一律用 `ci_integration / ci-demo-pass`。
- **`ci_orch` 只是 RabbitMQ 账号，不是 PG 角色**（再强调一次，最容易踩）。
- **账号/队列都不在 Postgres 里**——别去 PG 找 `users` / `rabbitmq` 表，没有；它们是容器启动时由 broker 初始化建的。
- 连接串模板（vhost `ci`，URL 里不编码）：`amqp://ci_agent_triage_classify:ci-demo-pass@127.0.0.1:5672/ci`。⚠️ 这个 `127.0.0.1:5672` 只在**容器内**可达（在 `docker exec` 里用）；想在宿主机跑自己的 agent 进程连它，得给 ② 的 `docker run` 加 `-p 5672:5672`。

### 4. 验证方式：L2 直发（agent 开发者验证自己的链路）

| 维度 | L2 直发 |
|---|---|
| 谁发命令 | 你手动（`mock-inject-triage` / 参考 agent 脚本）直接发到 `q.agent.<stage>.<mode>` |
| 建不建 case | **不建**：不产生 `cases` / `stage_runs` 行（编排层没有在飞的 case 等这个结果） |
| 编排层日志 | 同一个 key 出**两行**：`result_consumed`（INFO）+ `result_without_pending`（WARNING）——"结果到了但没有在飞的 case 等它"，**属预期，不是错误** |
| 落到 PG | 内置 agent 消费时写 `evidence` 行；参考脚本（不连 PG）不写；均不建 `cases`/`stage_runs` |
| Web UI | 只有 `/ui/ops` 计数器会 +N（第四部分） |
| 给谁用 | agent 开发者验证"我这条 收→处理→发 链路通没通"（**业务方验证接入就选它**） |

**L2 直发最小 4 条命令**（以 `triage.classify` 为例，换成你负责的 stage.mode）：

```bash
# 1. 直发 1 条（case_id 每次随机）
sudo docker exec ci-allinone mock-inject-triage -n 1 --stage triage --action classify
# 2. 看队列（agent 在线会即时取走：ready/unacked ≈ 0；处理中那一瞬间 unacked 短暂=1）
sudo docker exec ci-allinone rabbitmqctl -p ci list_queues -q name messages_ready messages_unacknowledged consumers \
  | grep 'q\.\(agent\|orch\)\.triage\.classify'
# 3. agent 日志确认发出结果
sudo docker exec ci-allinone sh -c "grep -a result_published /var/log/ci-triage/agent-triage-classify.log | tail -1"
# 4. 编排层日志确认收到（取与你 case 前缀 DEMO-… 匹配那条）
sudo docker exec ci-allinone sh -c "grep -a result_consumed /var/log/ci-triage/orchestrator.log | grep -a triage | tail -1"
# 特例 reporting.case：要 --case-id <已存在的 case>，否则查无数据 → 回 blocked（合法契约行为）
```

> 注意：第 2 条 grep 里的 `triage.classify` 要换成你自己的 stage.mode；原样粘贴尖括号占位符会搜空。
> 队列平时是 0 不是没跑——agent 在线（prefetch=1）消息一到就被取走，管理台 15s 刷新拍不到；要看"处理中"就盯 `messages_unacknowledged`。

---

## 三、以一个 mock agent（triage）为例："怎么收 / 处理 / 发"

以 `triage.classify`（分诊·分类）为例。它是最有代表性的一环：收到"某 job 构建失败"的命令后，判别**根因（rca）/ 内外路由 / 置信度**，结果给三道闸门裁决用。

### 1. 收：订阅来自编排层的命令队列

agent 订阅 **`q.agent.triage.classify`**——编排层发给 triage 的命令都进这个队列。

### 2. 处理：你的 handler

拿到命令后调你的 `handler(ctx)`：入参在 `ctx.env["payload"]["input"]`，出参是 triage.classify 的 15 个必填字段（`stage-contracts.json` 的 `modes_detail` 定清单，软校验——缺字段只告警不阻断）。中间是什么逻辑（mock 的判别规则，或你的真实推理/取证）随便换，agent 只负责把它跑完、把结果交出去。

### 3. 发：把结果推送到结果队列

agent 把结果推到 **`q.orch.triage.classify`**——编排层从这里收回结果。

### 4. 自包含参考脚本 + 真实输出

**脚本位置**（已 build 进镜像 site-packages）：
- 仓库内：`agents/src/iqe_agents/tools/triage_agent_reference.py`（277 行）
- 容器内：`/usr/local/lib/python3.12/site-packages/iqe_agents/tools/triage_agent_reference.py`

**它做了什么**：把上面「收 → 处理 → 发」完整写了一遍——自连 broker、不依赖包内模块，注释已标注四个关键段；result 信封形状与 `stage-contracts.json` 的 triage.classify output 一致（**15 必填字段**，脚本本身不校验，校验靠 `ci-selfcheck` / 契约测试）。

**关键设计**：两个角色两个账号（`ci_orch` 发命令 / `ci_agent_triage_classify` 收+发结果）、prefetch=1、先发结果再 ack、每次触发的是全新 case（`NEW-<ULID>`，不复现）。

跑法（下面命令里的长路径 = 上方「容器内」路径）：

```bash
# 方式一：宿主侧直接 exec（不用进容器）
sudo docker exec ci-allinone python3 /usr/local/lib/python3.12/site-packages/iqe_agents/tools/triage_agent_reference.py --count 3   # 真连
sudo docker exec ci-allinone python3 /usr/local/lib/python3.12/site-packages/iqe_agents/tools/triage_agent_reference.py --dry       # 离线只看信封

# 方式二：进入容器后按 .py 路径直接跑（脚本自包含）
sudo docker exec -it ci-allinone bash
python3 /usr/local/lib/python3.12/site-packages/iqe_agents/tools/triage_agent_reference.py --count 3
```

下面这段真实输出，对应参考脚本里 收→处理→发 的核心代码（摘自 `on_command` + 触发循环；`【】` 标出与输出逐行对应的动作）：

```python
# 收：agent 订阅 q.agent.triage.classify（prefetch=1，一次一条）
recv_q = await ach.declare_queue("q.agent.triage.classify", durable=True, passive=True)

async def on_command(msg):                          # 【收】一条命令进来
    cmd = json.loads(msg.body.decode())
    case_id = cmd["case_id"]
    print(f"[收] q.agent.triage.classify：case={case_id} input={cmd['payload']['input']}")
    output = process(cmd["payload"]["input"])       # 【处理】mock 判别（替换点＝你的真实推理/取证）
    print(f"[处理] case={case_id} component={output['component']} → rca={output['rca']} 路由 {output['path']} 置信 {output['confidence']}")
    res = result_envelope(cmd, output)
    await res_ex.publish(res 的 JSON, routing_key="ci.result.triage.classify")   # 【发】结果推回 q.orch
    await msg.ack()
    print(f"[发] q.orch.triage.classify：case={case_id} status=ok")

await recv_q.consume(on_command, no_ack=False)

# 触发（编排层侧）：每次先造一个全新 case_id，再把它的 command 推到 ci.cmd
for i in range(count):
    cid = new_case_id()
    await cmd_ex.publish(command_envelope(cid), routing_key="ci.cmd.triage.classify")         # 【触发新】
    print(f"[触发新] 推送 command：case={cid}（第 {i + 1}/{count}）")
```

一份**真实输出**（2026-12-02，容器 `ci-allinone`；`case_id` 每次运行随机、下文以 `NEW-…QMPQ` 为例；`[收]`/`[发]` 与 `[触发新]` 的行间交错顺序也会随并发消费时序略有不同，属正常）：

```text
$ sudo docker exec ci-allinone python3 /usr/local/lib/python3.12/site-packages/iqe_agents/tools/triage_agent_reference.py --count 3
[触发新] 推送 command 到 q.agent.triage.classify（ci.cmd.triage.classify）：case=NEW-01M8TT3PWWZG7J596JY4ED5JWW（第 1/3，新 case_id）
[触发新] 推送 command 到 q.agent.triage.classify（ci.cmd.triage.classify）：case=NEW-01M8TT3RBTX49S9ARTJG1HBF9D（第 2/3，新 case_id）
[收] q.agent.triage.classify：case=NEW-01M8TT3STTPKY1HPSW9S9QKMPQ（新）input={"case_id": "NEW-01M8TT3STTPKY1HPSW9S9QKMPQ", "source": "jenkins", "job": "ci/gfx1151/llama.cpp/build", "build": 1234, "signal": "error", "signature": "sig-driver-timeout-001", "context": {"component": "driver"}, "log_excerpt": "ERROR driver init: timeout after 30s\nassert failed: ctx.handle != null"}
[处理] case=NEW-01M8TT3STTPKY1HPSW9S9QKMPQ  读 input(component=driver) → 判别 rca=driver、路由 external、置信 0.95（agent 内部，可换成真实推理/取证）
[触发新] 推送 command 到 q.agent.triage.classify（ci.cmd.triage.classify）：case=NEW-01M8TT3STTPKY1HPSW9S9QKMPQ（第 3/3，新 case_id）
[发] q.orch.triage.classify（ci.result.triage.classify）：case=NEW-01M8TT3STTPKY1HPSW9S9QKMPQ status=ok
     output={"case_id": "NEW-01M8TT3STTPKY1HPSW9S9QKMPQ", "component": "driver", "rca": "driver", "confidence": 0.95, "path": "external", "signature": "sig-driver-timeout-001", "os_stage": "build", "routed_reason": "按 component=driver 路由到 external（mock 规则）", "evidence": [], "duplicate_of": null, "kb_refs": [], "key_frames": [], "skill_refs": [], "triage_notes": ["mock 判别：component=driver → rca=driver, path=external"], "llm_calls": 0}
完成：触发 3 个新 case，本脚本 agent 消费处理并推送结果 1 条
（processed < count = 有别的在线消费者如 mock triage 抢走了部分命令；结果仍会落到 q.orch）
[Web UI] 本次 L2 直发（本脚本消费 1 条）在 Web UI 上的反映：
  · /ui/ops counters → ci_results_inbound_total{stage="triage",status="ok"} +N（编排层收到并消费的 triage 结果；Prometheus /metrics 同值，累计）
  · /ui/agents → triage.classify 契约（输入/输出形状），静态参考，一直可见
  · /ui/tasks、/ui/ops stats、/ui/reports → 这些是「case 级」视图，看不到本次 L2：
      因为 L2 直发走 result_without_pending（不建 case、不建 stage_run，NEW-* case 数=0）
      → 要看 case 台账 / 各 stage 计数 / 日报，走 /api/scan（编排层驱动建 case，见第一部分⑥），12 agent 全跑后全亮
[stderr]
INFO agent 侧已连 amqp://ci_agent_triage_classify:ci-demo-pass@127.0.0.1:5672/ci 并订阅 q.agent.triage.classify
```

> 注意（`--count N` 真连）：参考脚本与容器内置的 agent-triage-classify **共用同一条 `q.agent.triage.classify` 队列**，两个消费者竞争消费，所以 `processed < N`（部分命令被内置 agent 拿走）属正常，不代表参考实现失败；`rabbitmqctl -p ci list_consumers` 看到该队列 `consumers=2` 即可印证（脚本运行期间是 2：内置 agent + 本脚本；脚本退出后回 1，即正常状态）。
> 换成你的实现验证闭环：照第二部分的 L2 最小 4 条命令走一遍你的 stage，第 4 条出现与你 case 前缀匹配的 `result_consumed status=ok` 即通。

---

## 四、Web UI 上能观测什么

宿主浏览器开 `http://127.0.0.1:18080/ui/`（SPA 挂在 `/ui/` 下，`GET /` 302 → `/ui/`）。路由（`web-ui/src/router.ts:11-21`）：

| 页面 | URL | 看什么 | 解读 |
|---|---|---|---|
| 运行状态（计数器） | `/ui/ops` | stage/DLQ/**计数器**/注入演练 | 数据来自 `/api/stats`、`/api/dlq`、`/api/counters`、`/healthz`、`/readyz`；计数器是 Prometheus 文本 |
| Agent 契约 | `/ui/agents` | 12 个 stage.mode 的输入/输出契约（字段表 + 样例 + 前端校验） | **静态参考页**（`GET /api/agents/contracts`，12 条），不是实时队列——实时队列去 RabbitMQ 管理台 `:15672`（`ci_integration / ci-demo-pass`） |
| 任务（case 台账） | `/ui/tasks` | case 列表 + 各 stage 计数 | **case 级视图**：全链路扫描（第一部分⑥）建的 case 才出现；L2 直发看不到 |
| 日报 | `/ui/reports` | 当天/某天的分诊日报（`GET /api/daily-report`） | 同上，case 级 |
| 巡检 | `/ui/scans` | 触发扫描 + 扫描台账 | UI 上的 `POST /api/scan` 入口（和第一部分 ⑥ 同命令） |
| 其余 | `/ui/`（助手·聊天占位）、`/ui/dashboard`、`/ui/cases/:id`、`/ui/plans`、`/ui/workflows`、`/ui/settings` | 会话/工作台/单 case 详情/封存计划/DAG 编排/设置 | 排障主要用前三行 |

### 1. `/ui/ops` 计数器怎么读（`GET /api/counters`，`/metrics` 同值）

按"agent 与编排层之间的缝"分 6 组：

| 组 | 指标 | 含义（对 agent 开发者） |
|---|---|---|
| ① 命令下发 | `ci_dispatch_total{mode,stage}` / `ci_scans_total` | 全链路驱动到你 agent 的次数（**L2 直发不写它**） |
| ② 结果接收 | `ci_results_inbound_total{stage,status}` / `ci_late_or_duplicate_results_total{stage,status}` | 编排层**收到并 ack 的你的 agent 结果**（L2 直发也涨）；没对上号 → late/dup |
| ③ 异常 | `ci_dlq_total{stage}` | 你 agent 发的坏结果（不合规进死信队列），涨 = 有坏消息 |
| ④ 契约 | `ci_contract_unpinned_total` | 节点世代（P4 配置热替换）未钉全（**P4 规划，当前 `/metrics` 未实现**） |
| ⑤ 时延 | `ci_dispatch_wait_seconds_{count,max,avg}` | 编排层等回执的时长 |
| ⑥ 完成 | `ci_cases_finished_total` | 全链路跑完的 case 数 |

**恒等式**：`inbound(stage) ≈ dispatch(全链路对上) + late_dup(直发/重投)`。例（长跑容器 triage.classify）：`inbound=74 ≈ dispatch 35 + late_dup 39`；再跑一次 L2 直发 +N。
（新容器 `dispatch=0` 时该指标行不发射——Prometheus 零值惯例，grep 只出 inbound+late_dup，属正常。）

### 2. L2 直发在 Web UI 上怎么看（对照第二部分 §4）

- **L2 直发**（`mock-inject-triage` / 参考 agent 脚本）：内置 agent 消费时只写 `evidence` 行、参考脚本（不连 PG）不写，且**都不建 case、不建 stage_run** → `/ui/tasks`、`/ui/reports`、`ci_cases_finished_total` **看不到**这次，只有 `/ui/ops` 的 `ci_results_inbound_total` 会 +N。
- 想直接看"某条消息进没进死信"：`/ui/ops` 的 DLQ 面板（`GET /api/dlq`），或管理台看 `q.dlq`。
