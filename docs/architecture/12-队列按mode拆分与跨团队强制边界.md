# 12 · 队列按 mode 拆分：把「合同」从消息字段搬到 broker 边界

日期：2026-12-01　落地分支：`feature/jsd_bigscreen_3d_bg`　范围：**只改服务端**（前端 web-ui 本次不动）

## 1. 为什么要拆

改动前的口径是「一个 stage 一条命令队列，队列里跑该 stage 的所有 mode，靠 `payload.mode` 决定走哪段剧本」。
在单一团队内部这没问题，但跨团队交付时它是**软约束**：

- `q.agent.reviewer` 同时吃 gate1/gate2/gate3，三个团队共用一个入口 —— 谁投错了 mode，只有消费端解析才知道；
- 回程更松：所有 agent 都往 `ci.result.<stage>` 投，编排层从一条 `q.orch.results` 里捞全体结果，**队列层面看不出是谁的回执**；
- 越界了也只有日志，broker 上没有痕迹，责任扯不清。

结论：**用队列边界和 broker 账号权限替代字段约定**。mode 就是交付单元，一个 mode 一套队列、一个账号。

## 2. 决策记录

| # | 决策 | 理由与代价 |
| --- | --- | --- |
| D1 | **拆分粒度 = mode**，不是 stage。页面 12 个节点（= 12 个 mode）就是 12 个交付单元 | 页面口径与 broker 口径终于一致；代价：reviewer 从 1 个进程变 3 个 |
| D2 | **进程 = mode = 1:1:1**（12 个 agent 进程，端口 8101–8112） | 一个团队改代码不再影响同进程其他 mode；代价：本机常驻内存 500MB→720MB |
| D3 | **命令队列只绑精确 routing key**，`ci.cmd.<stage>.#` 这种通配**全部去掉** | 投错 mode → broker 侧无绑定 → 消息不可路由。这是"强制"的第一层 |
| D4 | **回程队列 per-mode**：`q.reply.<stage>.<mode>` ← `ci.result.<stage>.<mode>`，`q.orch.results` 删除 | 回执在 broker 上就带着作者身份。第二层 |
| D5 | **消费侧双向核对**：编排层用「队列名推出的 (stage,mode)」与「envelope 里的 (stage,mode)」比对，不一致 → `nack(requeue=False)` → DLQ，reason=`queue_mode_mismatch` | 防"投对队列但信封写错 mode"，以及反向的伪造。第三层 |
| D6 | **broker 账号也 per-mode**：`ci_agent_<stage>_<mode>`，`read` 只有自己的命令队列，`write` 只有 `ci.result` | 最硬的一层：别的团队的队列他连 `basic.get` 都发不出去。改前的 `ci_agent_<stage>` 能读同 stage 全部 mode |
| D7 | **`q.orch.events` 删除**，编排层内部事件只进审计镜像 | 实测 `_on_event` 只做 `counters.inc` + 日志，**不驱动状态图**（图靠 `_on_result` 的 future 推进）；无任何测试依赖。事件计数挪到发布侧 `ci_events_published_total`，观测不丢 |
| D8 | **审计镜像 2 条保留**：`q.audit.results` ← `ci.result.#`、`q.audit.events` ← `ci.event.#`（不消费，7/30 天） | 留证据链。它们不参与合同，12 个团队都不该看它 —— 对外口径是 **25 条**，broker 上实际 **27 条** |
| D9 | **旧队列直接删除重建**，不灰度 | 本机/开发环境，灰度会让"哪条是真的"更难查。`purge → delete → 按新拓扑重建` |
| D10 | **前端本次不动**，只交付差异清单 | 用户明确「前端先不动，只修改服务端」。Event Bus 页的 stage 行会变旧，见 §6 |
| D11 | **`reporting.daily` 从 agent mode 里废掉**，日报改由编排层进程内汇总 | 拆到 mode 才发现它是个假 mode：没有任何团队会实现它，日报的输入（当日 task + 指标）本来就在编排层手里，绕一圈 broker 只是把一次函数调用变成一次可失败的跨网络投递。留着它，12 个交付单元里就有一条"没人认领的队列"——正是这次要消灭的东西。`nodes.json` 13 → 12 节点 |

## 3. 目标拓扑（对外 25 条，broker 实际 27 条）

### 3.1 命令队列 12 条（收）

| 队列 | 绑定 `ci.cmd` | 消费账号 | 进程 | 端口 |
| --- | --- | --- | --- | --- |
| `q.agent.monitor.scan` | `ci.cmd.monitor.scan` | `ci_agent_monitor_scan` | monitor/scan | 8101 |
| `q.agent.triage.classify` | `ci.cmd.triage.classify` | `ci_agent_triage_classify` | triage/classify | 8102 |
| `q.agent.reviewer.gate1` | `ci.cmd.reviewer.gate1` | `ci_agent_reviewer_gate1` | reviewer/gate1 | 8103 |
| `q.agent.reviewer.gate2` | `ci.cmd.reviewer.gate2` | `ci_agent_reviewer_gate2` | reviewer/gate2 | 8104 |
| `q.agent.reviewer.gate3` | `ci.cmd.reviewer.gate3` | `ci_agent_reviewer_gate3` | reviewer/gate3 | 8105 |
| `q.agent.remediation.fix` | `ci.cmd.remediation.fix` | `ci_agent_remediation_fix` | remediation/fix | 8106 |
| `q.agent.reproduction.evidence` | `ci.cmd.reproduction.evidence` | `ci_agent_reproduction_evidence` | reproduction/evidence | 8107 |
| `q.agent.reproduction.verify` | `ci.cmd.reproduction.verify` | `ci_agent_reproduction_verify` | reproduction/verify | 8108 |
| `q.agent.regression.check` | `ci.cmd.regression.check` | `ci_agent_regression_check` | regression/check | 8109 |
| `q.agent.regression.bisect` | `ci.cmd.regression.bisect` | `ci_agent_regression_bisect` | regression/bisect | 8110 |
| `q.agent.ticketing.create` | `ci.cmd.ticketing.create` | `ci_agent_ticketing_create` | ticketing/create | 8111 |
| `q.agent.reporting.subtask` | `ci.cmd.reporting.subtask` | `ci_agent_reporting_subtask` | reporting/subtask | 8112 |

队列参数沿用现值：`x-message-ttl=3600000`、`x-dead-letter-exchange=ci.dlx`、`x-dead-letter-routing-key=ci.dlq.<stage>.<mode>`。
prefetch 按 stage 继承（monitor 1 / triage 4 / reviewer 4 / remediation 2 / reproduction 4 / regression 2 / ticketing 2 / reporting 2）；
拆到 mode 后 reviewer 的 4 变成三个进程各 4，**并发上限实际提高**，这点写在验收里盯住。

### 3.2 回程队列 12 条（发）

`q.reply.<stage>.<mode>` ← `ci.result.<stage>.<mode>`，与 §3.1 的 12 个 mode 一一对应。
同样挂 `ci.dlx` 死信（信封核对失败的消息要有地方落），TTL 1 小时。
**agent 只 `write` exchange `ci.result`，具体落到哪条队列由 routing key 决定，agent 无权声明回程队列。**

### 3.3 死信 1 条 + 审计镜像 2 条

| 队列 | 绑定 | 消费者 | TTL |
| --- | --- | --- | --- |
| `q.dlq` | `ci.dlx` / `ci.dlq.#` | 编排层 | 1 h |
| `q.audit.results` | `ci.result` / `ci.result.#` | 无（留存）| 7 天 |
| `q.audit.events` | `ci.event` / `ci.event.#` | 无（留存）| 30 天 |

`q.dlq` 的 `original_routing_key` 从此**自带 stage 与 mode**（`ci.cmd.triage.classify` / `ci.result.reviewer.gate1`），
死信归因不再需要猜。

### 3.4 删除

`q.agent.monitor` … `q.agent.reporting`（8 条 stage 级）、`q.orch.results`、`q.orch.events`。共 10 条。

顺带删掉 mode `reporting.daily`（D11）：它没有独立的队列（当时和 `case` 这个历史 mode 共用 `q.agent.reporting`），
所以不影响队列数，影响的是节点数（13 → 12）与契约里的 mode 枚举。

## 4. 强制三层，以及每层拦什么

| 层 | 机制 | 拦住的场景 | 现场表现 |
| --- | --- | --- | --- |
| L1 broker 绑定 | 每条命令队列只绑自己那一个精确 key，无 `#` | 团队把 `ci.cmd.triage.gate9`（不存在的 mode）投出来 | exchange 无绑定，消息不可路由；编排层发布用 `mandatory=true`，return 回调计数 `ci_cmd_unroutable_total` 并写一行 dlq 表（reason=`unroutable_command`）|
| L2 broker 账号 | per-mode 账号，`read` 只覆盖自己那条命令队列 | 别的团队去 `basic.get` 别人的队列 | 403 ACCESS_REFUSED，broker 审计日志有记录，与代码无关 |
| L3 消费侧核对 | 队列名 (stage,mode) ↔ envelope (stage,mode) 双向比对 | 投对队列但信封 mode 写错；或信封冒充别的 stage | `nack(requeue=False)` → `q.dlq`，reason=`queue_mode_mismatch`，大屏死信井 +1 |

jsonschema 的 stage+mode 输入/输出契约校验保留不变，它是 L4，负责"字段内容合不合法"，与 L1–L3 不重叠。

### 4.1 接入方最容易踩的一条：别在发布路径上声明交换机

`Bus.publish` 以前在第一次发布时对目标交换机做**非被动** `declare_exchange`（"懒声明，
谁发布谁声明"）。只有一个发布方的时候看不出问题；拆分后 12 个 agent 也要发结果，而
L2 故意**不给** agent 账号 `ci.result` 的 `configure` 权限，于是每个 agent 第一次回传就撞：

```
ACCESS_REFUSED - configure access to exchange 'ci.result' in vhost 'ci'
refused for user 'ci_agent_monitor_scan'
```

现象极其迷惑：playbook 跑完了、agent 日志也打了业务事件，编排层那边一路 `timeout` ——
发送侧的异常被 aio-pika 的 consumer 回调吞成一段截断的 channel 关闭栈，日志里连权限
两个字都看不见。现在的规矩写在 `common/bus.py`：

- 交换机在 `connect()` 里一次解析完：编排层非被动（它拥有拓扑），agent **被动**解析
  （RabbitMQ 的 passive declare 不检查 `configure`，所以既拿得到发布句柄，又没有重建
  拓扑的能力）；缺交换机会在**启动时**抛一句带修法的人话，而不是等第一次发布。
- 发布路径不再声明拓扑：`self.exchanges` 命中就直接发，没命中只做被动声明。
- 想"修好"这个 ACCESS_REFUSED 而去给 agent 加 `ci.result` 的 configure 权限，等于允许
  任何一个团队把 12 个团队共用的回程交换机删掉重建 —— L2 就没了。回归锁在
  `orchestrator/tests/test_bus_publish_result.py`（断言 agent 侧解析必须 passive、
  发布路径必须不声明）。

## 5. 迁移步骤（存量环境升级，本机与集群同一套）

这次拆分是**破坏性**的，旧拓扑不能留：旧账号 `ci_agent_triage` 的 `read` 覆盖
`^q\.agent\.triage.*`，在新模型下等于给刚立好的边界留了个后门；旧队列
`q.agent.reviewer` 上那条 `ci.cmd.reviewer.#` 更是 L1 想消灭的东西。存量环境按下面顺序走，
两个迁移工具都是**先出计划、再落手**：

```bash
export PYTHONPATH=$BG/orchestrator/src:$BG/agents/src
# 1) 先看计划：要删哪些队列 / 绑定 / 账号，哪些队列还有消费者所以不许删
$VENV -m iqe_orchestrator.tools.migrate_bus_to_modes \
     --mgmt http://127.0.0.1:15673 --admin-user guest --admin-pass <mgmt口令> --vhost ci
# 2) 停掉旧栈（消费者归零）之后落手：purge → delete
$VENV -m iqe_orchestrator.tools.migrate_bus_to_modes ... --apply
# 3) 建 12 个 per-mode 账号与权限矩阵（幂等，可反复跑）
$VENV -m iqe_orchestrator.tools.setup_broker \
     --mgmt http://127.0.0.1:15673 --admin-user guest --admin-pass <mgmt口令> \
     --vhost ci --app-pass <业务口令>
# 4) nodes_config 换代：PG 里那一行还是拆分前的 13 节点（含已作废的 reporting.daily），
#    编排层读到它就 degraded_config，日报与 reporting.subtase 的计划都对不上
$VENV -m iqe_orchestrator.tools.migrate_nodes_config --apply      # 需要 PG_DSN
# 5) 起编排层（declare_topology 按 bus-queues.json 建 27 条队列 + 精确绑定）再起 12 个 agent
bash scripts/run_local.sh
# 6) 现场把三层边界各打一发，全绿才返回 0
$VENV -m iqe_orchestrator.tools.bus_boundary_check \
     --mgmt http://127.0.0.1:15673 --admin-user guest --admin-pass <mgmt口令> \
     --amqp amqp://127.0.0.1:5672/ci --vhost ci --app-pass <业务口令> --base-url http://127.0.0.1:8080
```

几个坑已经写进工具行为里：

- **只删自己的东西**：`migrate_bus_to_modes` 认 `q.agent.` / `q.reply.` / `q.orch.` /
  `q.audit.` / `q.dlq` 五个前缀，同一个 vhost 里别人挂的队列一律不碰。
- **有消费者就拒绝删**：`consumers > 0` 的队列列进 `queues_blocked_by_consumers` 直接停手，
  `--force` 才强删 —— 否则你删掉的是一条还没人 ack 的在途命令队列。
- **`q.dlq` 与两条审计镜像保留**：死信台账和审计镜像跟"按 stage 还是按 mode"无关，
  历史条目留着才有追溯价值（本机实测留着 7745 条 events / 6944 条 results）。
- **404 算跳过**：队列 / 绑定 / 账号已经不存在时报 `SKIP`，所以脚本可以反复跑。
- `migrate_nodes_config` 发布新 generation、旧行改 `retired`，**不删数据**，回滚有据。
- **回滚**：`git revert` 本次提交 + 再跑一次 `setup_broker`。旧队列里的数据不保留 ——
  开发环境，命令消息 1 小时 TTL，没有归档价值。
- 别拿 `$BG/.plans/bus-queues.json` 那份旧覆盖文件启动：`run_local.sh` 现在会直接拒绝
  （它没有 `modes` 表，会静默盖掉 27 条的新拓扑）。

## 5.5 注入接口的两种失败要分清

`POST /api/ops/inject` 是故意投坏消息看边界拦不拦得住的地方，拆分后它有两种坏法，
落点完全不同，别混：

| `kind` | 坏在哪 | 落点 |
| --- | --- | --- |
| `bad_command`（等价写法 `unroutable_command`）| routing key 指向不存在的 mode，**broker 层面就投递失败** | 响应 `status:"unroutable"` + `published:0`；台账一行 `reason=unroutable_command`；**没有任何 agent 收到过它** |
| `bad_payload` | 边界是对的，载荷字段不合法 | 正常投出去，agent 侧 jsonschema 拦下 → `contract_violation`，回执 failed |
| `duplicate_command` | 幂等键重复 | 第二个 agent 直接丢弃，台账不重复计 |

`bad_command` 走的是 L1，`bad_payload` 走的是 L4。以前只有后者，所以"边界"这件事
在演示里是不可见的；现在它是可演示、可断言的。

## 6. 前端差异清单（本次不动，交给前端跟）

1. Event Bus 配置页：`GET /api/bus/topology` 的 `agents` 数组现在返回 **12 行**（每行多了 `mode`、`mode_key`、`cmd_queue`、`reply_queue`），不再是 8 行 stage；`web-ui/src/data/bus-topology.ts` 的本地默认图要同步。
   注意：**没有** `GET /api/bus/agents` 这个列表接口（会 404），列表数据只有 topology 一处；`/api/bus` 下现在是在线的 5 条：`topology`、`queues`、`queues/{queue}/peek`、`PUT agents/{key}`、`changes`。
2. `PUT /api/bus/agents/{key}`：`{key}` 现在**同时接受** stage（`triage`，作用于该 stage 全部 mode）与 mode（`triage.classify`，只改一个）。
3. 大屏 / 拓扑图：`/api/bus/topology` 的边从此只有精确 mode 键，通配键 `ci.cmd.<stage>.#` 的边消失 —— 图会变干净，不是坏了。
4. 队列计数类文案若写死「8 条 agent 队列」要改成 12/25。

## 7. 验收标准

每一条都有对应命令，跑完看 §8 的实测记录。**别信「配置看起来对」，只信打出来的那一手。**

- [x] broker 上队列总数 27（对外口径 25）；`GET /api/bus/queues` 与本文 §3 逐条对上，`queues_missing` 为空。
- [x] 每条命令队列**只有 1 个绑定**，routing key 精确到 mode；`ci.cmd` 上查不到任何通配绑定
      （全 vhost 只剩 3 条 `#`，都是死信与审计镜像的显式设计，见 §3.3）。
- [x] L1：`POST /api/ops/inject {"kind":"bad_command"}` → 响应 `status:"unroutable"`、`published:0`，
      dlq 表出现 `reason=unroutable_command` 一行，12 条命令队列的 ready 全都不变。
- [x] L2：`ci_agent_monitor_scan` 读**自己**的 `q.agent.monitor.scan` → 可读；读别的 mode 的队列、
      以及自己那条回程队列 `q.reply.monitor.scan` → 一律 `ACCESS_REFUSED`（回程只归编排层）。
- [x] L3：按 `ci.cmd.reviewer.gate1` 投一条 `mode=gate2` 的信封 → 消费者 `nack(requeue=False)`，
      台账 reason=`queue_mode_mismatch`，且不是被 L4 的契约检查抢走（reason 前缀可分辨）。
- [x] 配置改写双口径：`PUT /api/bus/agents/{key}?dry_run=true` 用 stage 影响该 stage 全部 mode，
      用 `stage.mode` 只影响那一格；未知 key 404 并把合法 stage/mode 全列出来。
- [x] 全链路：`POST /api/scan {"wait":false}` 跑完后命令/回程队列 ready 全为 0，案件终态数与拆分前一致。
- [x] 单测 + 契约检查（实模式与 `--empty` 双模式）全绿。

一把梭的自证工具（L1+L2+L3 全跑，任何一项不过退出码非 0）：

```bash
PYTHONPATH=orchestrator/src:agents/src \
  python -m iqe_orchestrator.tools.bus_boundary_check \
    --mgmt http://127.0.0.1:15673 --admin-user guest --admin-pass guest \
    --amqp 127.0.0.1:5672 --vhost ci --app-pass "$CI_APP_PASS" \
    --base-url http://127.0.0.1:8080
```

## 8. 2026-12-01 本机实测记录

环境：`scripts/run_local.sh` 起 13 个进程（1 编排层 + 12 个 mode）；broker 为本机 docker
`ci-dev-infra`（AMQP 127.0.0.1:5672，管理口 15673，vhost `ci`）；配置源为仓库默认值
`common/data/bus-queues.json`，无 `.plans/bus-queues.json` 覆盖。

| 项 | 实测 |
| --- | --- |
| 队列总数 | 27 = 12 命令 + 12 回程 + 1 死信 + 2 审计镜像；`/api/bus/queues` 同数，`queues_missing=[]` |
| 绑定 | `ci.cmd` → 12 条命令队列，每条恰好 1 个绑定；全 vhost 仅 3 条通配：`ci.dlx→q.dlq`=`ci.dlq.#`、`ci.event→q.audit.events`=`ci.event.#`、`ci.result→q.audit.results`=`ci.result.#` |
| 消费者 | 12 条命令队列各 1 个（对应 mode 进程）；12 条回程队列各 1 个（编排层） |
| L1 | `status=unroutable`、`published=0`、`routing_key=ci.cmd.monitor.bogus_mode`、`dlq_rows=1`，reason=`unroutable_command: … 没有绑定任何命令队列` |
| L2 | 14 条账号探针全过：自己的命令队列可读，其余 11 条命令队列 + 自己的回程队列全 `ACCESS_REFUSED`；权限表 `write=^(ci.result)$`、`configure=^(q.agent.monitor.scan)$`、read 不含 `q.dlq`/audit |
| L3 | 台账 reason=`queue_mode_mismatch: 队列（ci.cmd.reviewer.gate1）属于 reviewer.gate1，信封 stage='reviewer' mode='gate2'` |
| 配置改写 | `PUT agents/reviewer?dry_run=true` → `targets=[gate1,gate2,gate3]`；`agents/reviewer.gate2` → 单格；`reviewer.nope` → 404 并列出全部合法 stage/mode |
| 全链路 | 一次 scan 建的 3 个案件全部 `closed`；跑完后 27 条队列只有 2 条审计镜像非空（8727 / 7797 条，镜像本就无人消费），命令与回程队列 ready 全 0 |
| 测试 | `pytest -m "unit or contract"` 366 绿；`-m integration` 43 绿（打活栈）；`selfcheck` 143；`api_contract_check` 全部通过（实模式 + `--empty`）；`make lint` 无告警；mypy 94 错全在存量文件 |

### 8.1 验收时踩到的两个「假绿灯」，工具已改成不会骗人

1. **`--amqp` 被当主机名**。`bus_boundary_check` 早期把 `--amqp` 直接拼进
   `amqp://user:pass@{--amqp}/{vhost}`，于是传 `amqp://127.0.0.1:5672/ci` 会拼出畸形主机名，
   连接以 `[Errno -3] Temporary failure in name resolution` 失败；而当时的判定是
   「抛异常 = 读不到」，14 条「必须不可读」的探针**全部因连不上而通过**。
   现在：`--amqp` 归一（`host:port` 或整条 URL 都吃，vhost 仍以 `--vhost` 为准），
   探针结局分四态 `readable / refused / missing / error`，**只有 broker 明确拒绝才算边界生效**，
   连不上或队列不存在一律 FAIL 并标注「探针没跑通，不能当作边界生效」。
2. **别看 `q.dlq` 的 depth**。`q.dlq` 由编排层消费（`dispatch.start()` 同时消费 12 条回程 + 死信），
   死信进来会被立刻取走并落账，队列深度常年 0。死信的证据在 `GET /api/dlq` 台账里，不在深度里。
