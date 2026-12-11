# 8 个 Agent 的 MQ 接入 demo

**这里演示的不是「怎么调 handler」，而是「怎么接总线」**（8 个 Agent / 13 个 mode，每个 Agent 一个自包含单文件）：一条命令消息从编排层发出，经交换机与队列进场，
被校验、被 mock 处理，再以 result 信封回到编排层——全过程在一个终端里打印出来，每一行都对应生产
`agents/src/iqe_agents/runtime.py` 里的真实分支。

```
   编排层  publish  ci.cmd.<stage>.<mode>            exchange=ci.cmd（topic）
      │
      ├─ 路由键 ci.cmd.<stage>.#  ───────────────▶  q.demo.<stage>   （生产 q.agent.<stage>）
      │                                               │  ① 收消息     message / routing_key / redelivered
      │                                               │  ② 解信封     schema 不合法 → nack → DLX
      │                                               │  ③ 过滤       msg_type / stage 不对 → ack 丢弃
      │                                               │  ④ TTL        age > ttl → 回 expired，不重跑
      │                                               │  ⑤ 幂等       has_result / claim 两层
      │                                               │  ⑥ 入参契约   mode 归属 + payload 形状
      │                                               │  ⑦ mock       playbook + 夹具，逐条 evidence
      │                                               │  ⑧ 出参契约   stage-contracts.json
      │                                               │  ⑨ 回消息     ci.result.<stage>（publisher confirm）
      │                                               │  ⑩ ack        确认后才算处理完
      └─ 编排层等结果 ◀──────────────── ci.result.<stage> ◀┘
```

跑一次看到的就是上面这张图的实际执行：谁在发、谁在收、哪一步拒收、哪一步回结果、耗时多少。

## 1. 目录

| 目录 | Agent | modes | step id | 生产队列 |
|---|---|---|---|---|
| `01-monitor/` | ① 巡检发现 | `scan` | `scan` | `q.agent.monitor` |
| `02-triage/` | ② 分诊定级 | `classify` | `t1` | `q.agent.triage` |
| `03-reviewer/` | ③⑥⑧ 三道闸门 | `gate1` / `gate2` / `gate3` | `g1` / `g2` / `g3` | `q.agent.reviewer` |
| `04-remediation/` | ④a 内部修复 | `fix` | `r1` | `q.agent.remediation` |
| `05-reproduction/` | ④b 复现 / ⑤a 验证 | `evidence` / `verify` | `e1` / `v1` | `q.agent.reproduction` |
| `06-regression/` | ⑤b 回归 / ⑥c 二分 | `check` / `bisect` | `c1` / `b1` | `q.agent.regression` |
| `07-ticketing/` | ⑦b 建单 | `create` | `k1` | `q.agent.ticketing` |
| `08-reporting/` | ⑨ 结案 / 日报 | `case` / `daily` | `p1` / `daily1` | `q.agent.reporting` |

```
<NN>-<agent>/demo.py       单文件自包含：信封 / 十步处理 / mock / 发送端 / CLI 全在里面
<NN>-<agent>/README.md     该 Agent 的契约表、判定规则、剧本、接入替换点、坑
README.md                  本文件（路由图 / 跑法 / 失败语义 / 权限 / 坑）
```

每个 `demo.py` **不 import 仓库里的任何模块**（没有 `_mq_kit`、没有 `iqe_agents`），也不读
`demos/*/input.json`：契约清单同步自 `stage-contracts.json`，样本输入与夹具都内联在文件里，
唯一外部依赖是 `aio_pika`。复制单个文件到任何机器（装了 aio_pika + 能连 broker）都能跑。

## 2. 先配 MQ 地址（必须）

demo **不内置兜底地址**：`--amqp` 与 `AMQP_URL` 都没有时，任何会连 broker 的路径都会打印配置指引并
`rc=2`（`--list` 不受影响）。地址解析只有两级：**`--amqp` > `AMQP_URL`**。

```bash
# 本机 dev-infra（docker 容器 ci-dev-infra）
export AMQP_URL='amqp://guest:guest@127.0.0.1:5672/ci'

# 或用 k8s 里现成的共享沙箱 vhost（演示账号，独立 ci-demo，不碰生产 q.agent.*）
export AMQP_URL='amqp://ci_demo:<口令>@10.100.200.12:5672/ci-demo'

python demo.py --check     # 只验「配置 / 连通 / 权限」，不消费不发消息
```

`--check` 会声明三个交换机、`q.demo.<stage>` 与绑定，再尽量删掉队列，并把三类问题分开报：

| 报错 | 含义 |
|---|---|
| `ACCESS_REFUSED` | 账号或口令错（远程还需允许 from 任意来源） |
| `Connection.Close` | vhost 不存在，或该账号无权访问这个 vhost |
| `AMQPConnectionError` / `Connect call failed` | 地址不通：host:port、port-forward 或网络策略 |

demo 用该账号建自己的 `q.demo.<stage>`，并**复用** broker 上已有的 `ci.cmd` / `ci.result` / `ci.dlx`。

## 3. 三种跑法

```bash
# ① 全链路（默认）：起消费端 + 发一条命令 + 等结果，一个终端看完整往返
.venv/bin/python demos/03-reviewer/demo.py

# ② 只当 Agent：另开一个终端发命令（消息真的经过 broker）
.venv/bin/python demos/03-reviewer/demo.py --serve
.venv/bin/python demos/03-reviewer/demo.py --send --mode gate2

# ③ 只当编排层：自己发命令、自己等结果（Agent 得另起，否则会提示队列没人消费）
.venv/bin/python demos/03-reviewer/demo.py --send
```

不带 `--serve` / `--send` 时（默认全链路）两侧都在同一个进程里，但用的是两条独立连接
（`demo-agent-*` / `demo-orch-*`），消息**确实走了一遍 broker**，不是函数调用。

### 毒消息：看 nack → DLX 这条腿

```bash
# 信封不合法（缺 attempt 等必填）→ load() 失败 → nack(requeue=False) → ci.dlx → q.dlq
.venv/bin/python demos/02-triage/demo.py --poison envelope

# 信封合法但 payload.mode 不属于本 stage → 入参契约拒收 → nack(requeue=False) → ci.dlx
.venv/bin/python demos/02-triage/demo.py --poison mode
```

验证：管理台 <http://127.0.0.1:15673> → Queues → `q.dlq`（本地 `q.dlq` 有消费者会立刻取走，
看 `deliver_get` 计数或消息内容更快）。

## 4. 命令行

| 参数 | 说明 |
|---|---|
| `--mode` | 该 Agent 的 mode，默认见各 `demo.py` 的 `DEFAULT_MODE` |
| `--serve` | 只起消费端（Ctrl-C 退出；`--count N` 处理 N 条后自退） |
| `--send` | 只发命令并等结果 |
| `--poison {envelope,mode}` | 发一条毒消息，演示进 DLX |
| `--scenario` | 剧本场景，如 `gate1_reject` / `blocked_no_machine` / `inconclusive` |
| `--case-id` | 覆盖样例里的 case_id |
| `--queue` | 默认 `q.demo.<stage>`；`--as-agent` 时强制 `q.agent.<stage>` |
| `--as-agent` | 用生产队列 + Agent 账号口径（只能 `--serve`） |
| `--amqp` | 直接给 MQ 地址（优先级高于 `AMQP_URL`） |
| `--json` | 打印完整 result 信封 |
| `--check` | 只验配置 / 连通 / 权限，不消费不发消息 |
| `--list` | 列出 modes / step / mock 步骤 + 当前 MQ 配置状态 |
| `--timeout` | 等结果秒数，默认 30 |

环境变量：`AMQP_URL`（总线）、`MOCK_DELAY_MS`（默认 `150:500`，演示想快就设 `0:0`）、`MOCK_SCENARIO`（全局剧本）。

## 5. 队列与权限：为什么 demo 不用 `q.agent.*`

生产拓扑是星型的，权限在 broker 上强制（见 `deploy/setup_broker.py`）：

| 账号 | configure | write | read |
|---|---|---|---|
| `ci_orch` | exchange + 全部队列 | `ci.cmd` / `ci.event` / `ci.dlx` / 各队列 | 全部 |
| `ci_agent_<stage>` | `q.agent.<stage>` / `ci.result` | **只有 `ci.result`** | **只有 `q.agent.<stage>`** |

所以：Agent 账号**发不了命令**、**建不了拓扑**、**读不到别人的队列**。demo 因此分两种口径：

- **默认（lab 口径）**：`guest` 身份，自建 `q.demo.<stage>`（`auto_delete`，带同样的 DLX 参数），
  绑 `ci.cmd.<stage>.#`。好处是不去抢正式 Agent 的队列，可以边跑线上 Agent 边跑 demo。
- **`--as-agent`（生产口径）**：用 `ci_agent_<stage>` 账号 + `q.agent.<stage>` 队列，只做 passive 声明。
  这条路径能验证权限矩阵，但会和正式 Agent 抢消息（同一队列多个消费者），
  只在没起正式 Agent 的机器上用：

```bash
AMQP_URL='amqp://ci_agent_reviewer:***@127.0.0.1:5672/ci' \
  .venv/bin/python demos/03-reviewer/demo.py --serve --as-agent
```

## 6. 失败语义（与 `runtime.py` 完全一致）

| 触发 | 动作 | 报文去哪 | 编排层看到 |
|---|---|---|---|
| 信封不合法（schema 校验失败） | `nack(requeue=False)` | `ci.dlx` → `q.dlq` | 没有结果（DLQ 归档） |
| `msg_type` / `stage` 不匹配 | `ack` | — | 没有结果（本来不是给它的） |
| `age > ttl_ms` | 回 `status=expired` 后 `ack` | `ci.result.<stage>` | `expired` |
| 幂等命中（`has_result` / `claim` 失败） | `ack` | — | 没有结果（已处理过） |
| 入参契约违约（含 mode 不属于本 stage） | `nack(requeue=False)` | `ci.dlx` → `q.dlq` | 没有结果（DLQ 归档） |
| 剧本 `Blocked` | 回 `status=blocked` 后 `ack` | `ci.result.<stage>` | `blocked` + `error.code` |
| 剧本异常 / `MockRetry` | 回 `status=retryable` 后 `ack` | `ci.result.<stage>` | `retryable`，编排层重试 |
| 发布 result 失败 | **不 ack** | broker 重投 | 重投时被幂等层吸收 |

两条最容易搞错的边界：

1. **`blocked` 不是 nack**。机器被占、复现跑不了，是业务上的"暂时做不了"，要把结论回给编排层；
   nack 只会让 broker 再投一次，然后还是 blocked。
2. **毒消息绝不重投**。`requeue=True` 会让它在队列里空转，正确做法是 `requeue=False` 交给 DLX 归档。

## 7. 接入自己的实现

demo 与生产共用同一份契约与同一个 handler 入口，替换点只有四处：

| # | 位置 | 换什么 |
|---|---|---|
| 1 | `demo.py` 的 `mock_process(mode, inp, scenario, env)` | 换成你的实现（HTTP 调模型、跑脚本、查库）。返回 `(status, output, evidence_refs, error)` |
| 2 | `iqe_agents.<stage>.playbook.handler` 内部 | 保留 `ctx.evidence(kind, body, meta)`，证据链是 UI / 报告 / 闸门的数据源 |
| 3 | `check_input()` / `REQUIRED_INPUT` | 生产已用 `stage-contracts.json`；自定义字段请走契约文件，别在代码里加白名单 |
| 4 | `AgentWorker._respond` + `IdemStore` | demo 是内存幂等表；生产是 `Postgres stage_runs`（`claim` / `has_result`） |

上线时不要用 demo 的队列名：把 `--queue` 换成 `q.agent.<stage>`，账号换成 `ci_agent_<stage>`，
其它代码一行不用改——`--as-agent` 走的就是这条路径。

## 8. 与生产 `runtime.py` 的差异

| 项 | demo | 生产 |
|---|---|---|
| DB | `selfcheck.FakeDB`（内存） | Postgres（`cases` / `stage_runs` / `evidence`） |
| 幂等 | 内存字典 | `stage_runs` 唯一键（claim + has_result） |
| 拓扑声明 | 自建 demo 队列（lab） / passive（`--as-agent`） | 编排层统一声明，Agent 只 passive |
| 出参契约 | **打印校验结果并计入退出码** | 软校验，只计数 + 告警 |
| 健康端点 | 无（`/readyz` 由生产 `main.py` 提供） | `:8101-8108` `/healthz` `/readyz` |
| 事件 | 不发布 `ci.event` | Agent 同样不发（只有编排层发） |

## 9. 实测（k8s 共享沙箱 vhost `ci-demo` / RabbitMQ 4.3.6，2026-11-30）

8 个 demo、13 个 mode 默认剧本全链路全绿（`MOCK_DELAY_MS=0:0`，往返 16–24ms）：

```
01-monitor/scan             rc=0  status=ok  counts={observed:3, promoted:1, suppressed:0}
02-triage/classify          rc=0  status=ok  rca=driver path=external confidence=0.82
03-reviewer/gate1           rc=0  status=ok  verdict=approve decision=external
03-reviewer/gate2           rc=0  status=ok  verdict=approve reason_code=ok
03-reviewer/gate3           rc=0  status=ok  verdict=approve reason_code=ok
04-remediation/fix          rc=0  status=ok  fixed=true change_type=script
05-reproduction/evidence    rc=0  status=ok  reproducible=yes attempts=3
06-regression/check         rc=0  status=ok  is_regression=true
06-regression/bisect        rc=0  status=ok  bisected=true guilty_patch=a1b2c3d
07-ticketing/create         rc=0  status=ok  created / OS-1796 / P1 / OS-Driver
08-reporting/daily          rc=0  status=ok  12 个 case 的日报
08-reporting/case           rc=0  status=ok  单案七步报告
```

分支路径（`--scenario`；每个 demo 的 README §6 有完整表）：

```
02-triage --scenario infra_flaky            → confidence=0.66（交闸门 1 要证据）
02-triage --scenario known_issue            → duplicate_of=KB-2026-1103
03-reviewer --scenario wrong_path           → verdict=rework reason_code=wrong_path
03-reviewer --scenario gate3_duplicate      → verdict=reject reason_code=duplicate_ticket
03-reviewer --scenario gate3_needs_info     → verdict=needs_info reason_code=missing_ticket_sections
04-remediation --scenario reroute_driver    → fixed=false target=external:OS-Driver
04-remediation --scenario rollback          → change_type=config target=ci/config/jenkins-agent.yaml
05-reproduction --scenario blocked_no_machine → status=blocked（不是 nack）
05-reproduction --scenario harness_flaky    → status=retryable
07-ticketing --scenario draft_only          → ticket_status=drafted url=null
07-ticketing --scenario duplicate           → ticket_status=linked_duplicate
--poison envelope                           → nack → ci.dlx → q.dlq（编排层收不到结果）
--poison mode                               → 入参契约拒收 → nack → ci.dlx
--serve + --send（两个终端）                 → 消息真实过 broker，两侧各自打印
--serve --as-agent（ci_agent_*）             → passive 订阅 q.agent.<stage>，能消费、能回 ci.result
```

## 10. 坑

1. **`step_id` 必须过 `^[a-z][a-z0-9_]{0,15}$`**，且要拼进 `idempotency_key`。demo 用 `g1_d3f1` 这种
   带随机后缀的写法，就是为了避开 Agent 侧幂等表——固定 key 第二次发会被静默 ack，表现为"发出去了但没结果"。
2. **入参契约要按 mode 校验**。`validate_stage_contract(stage, "input", mode)` 不传 mode 就退化成 stage 级并集，
   mode 粒度收紧完全不生效；`--poison mode` 演示的正是这条。
3. **出参字段大量必填**（remediation / reproduction / regression / ticketing 的 output 全字段必填），
   异常分支漏填 `null` / 空数组，生产是 `schema_invalid` 告警，demo 会直接把违约路径打出来。
4. **demo 队列是 `auto_delete`**：消费端一退队列就没了，剩下的消息随之丢弃——这正是不该拿 demo 队列接
   生产流量的原因。
5. **`q.dlq` 有消费者**（编排层/UI 在归档），所以毒消息进去后队列深度常是 0，别据此判断"没进 DLQ"。
6. **`--as-agent` 不能配合 `--send`**：Agent 账号对 `ci.cmd` 没有 write 权限，程序会直接退出码 2。
7. **manager UI 端口是 15673**（dev-infra 映射的 15672），不是 15672 默认值。

按阶段的 12 步视角见 [`../README.zh.md`](../README.zh.md)；批量验收用 `make demos-check`（只验 MQ）与 `make demos`（全链路）；布局/自包含单测在 `tests/unit/test_demos_layout.py`。
