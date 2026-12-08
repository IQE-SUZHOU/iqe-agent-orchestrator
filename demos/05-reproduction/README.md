# reproduction · ④b 复现取证 / ⑤a 修复验证

> **一句话职责**：一个 Agent 干两件相反的活——external 路径上，把失败"再演一遍"来证明它是真的（`evidence`）；internal 路径上，把修好的东西"再跑一遍"来证明它真修好了（`verify`）。
>
> 两者的共同点是**都要占机位、都要重跑**，所以这个 Agent 是整条流水线里唯一真正"动实验环境"的角色，也最容易卡住。

## 1. 位置与路由

| 项 | 值 |
|---|---|
| modes | `evidence`（阶段 4b）/ `verify`（阶段 5a） |
| 命令 subject | `ci.cmd.reproduction.evidence` / `.verify` |
| 队列 / 绑定 | `q.agent.reproduction` ← `ci.cmd.reproduction.#` |
| 结果 subject | `ci.result.reproduction` |
| step id | `e1`（external 路径）/ `v1`（internal 路径） |
| Agent 账号 | `ci_agent_reproduction`：configure/read 只有 `q.agent.reproduction`，write 只有 `ci.result` |
| demo 队列 | `q.demo.reproduction`（auto_delete，DLX=`ci.dlx`）← `ci.cmd.reproduction.#` |
| 生产入口 | `agents/src/iqe_agents/reproduction/main.py` |
| 剧本 | `agents/src/iqe_agents/reproduction/playbook.py` 的 `handler(ctx)` |

两条分支各用一次，**不会同时跑**：

```
external: g1(external) → e1(evidence) → c1(check) → …
internal: g1(internal) → r1(fix)      → v1(verify)  → g2
```

## 2. 输入契约（`payload.input`）

| 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|
| `case_id` | string | 是 | 缺了 `Blocked(schema_invalid)` |
| `rca` | enum | 是 | `infrastructure` 在 `evidence` 模式会被直接拒绝重跑 |
| `component` / `job` / `signature` / `key_frames` / `source` | — | 是 | 上游既有字段 |
| `build` | int \| null | | 要复现的构建号 |
| `requested_focus` | string | | 闸门打回时额外要求 |
| **`verify` 追加** `remediation` | object | 是 | 4a 的修复结论，`fixed=false` 会导致 `fix_verified=false` |

## 3. 输出契约（`payload.output`）

这个 stage 的输出**12 个字段全部必填**，两个 mode 用同一套：

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string | 回显 |
| `mode` | enum | `evidence` / `verify` |
| `reproducible` | enum | `yes` / `no` / `flaky` / `blocked`（`$defs/reproducible`） |
| `attempts` | int | 实际执行的重跑次数 |
| `matrix` | object[] | 复现矩阵，每行 `{os, config, outcome}`（最多回传 10 行） |
| `steps_summary` | string[] | 步骤叙述（锁机 → 重建 → 比对 → 释放） |
| `failing_tests` / `passing_tests` | string[] | 断言级明细 |
| `fix_verified` | bool \| null | **只有 `verify` 模式能给 `true`/`false`；`evidence` 模式必须是 `null`** |
| `new_evidence` | object[] | 本次新增的证据引用（`kind/uri/note`） |
| `blocked_reason` | string \| null | 部分不可复现的原因说明 |
| `log_excerpt` | string | 重跑日志摘录（最多 4000 字） |

## 4. 判定规则（Mock 口径，确定性）

1. **两条不重跑的护栏**（都会 `Blocked`，不是"跑失败"）：
   - `mode=evidence` 且 `rca=infrastructure` → `Blocked("disabled", "infrastructure 类不做受控重跑")`：基础设施故障重跑一万次也一样，别占机位；
   - `cfg.repro_enabled=false`（`REPRO_ENABLED`）→ `Blocked("disabled")`：整条重跑能力被运维关掉时，所有复现请求都阻断。
2. **机位不可用 → `Blocked`**：夹具 `raise_blocked: {code, detail}` 会先落一条 `repro_log` 证据，再 `Blocked(code, detail)`。这样 UI 上能看到"卡在锁机"而不只是一个错误码。
3. **重跑配额**：`matrix` 超过 `cfg.repro_max_runs`（`REPRO_MAX_RUNS`，0 表示不限）时被截断——这是保护重跑机位的硬闸。
4. **每次 attempt 都留一条证据**：`matrix` 每行写一条 `kind=repro_log` 的证据，带 `attempt` / `os` / `config` / `outcome` / `signature`，UI 可以逐次追溯。
5. **`verify` 的最终判定**：`fix_verified = 夹具.fix_verified AND remediation.fixed`。
   即使夹具说"修好了"，4a 没给出改动（`fixed=false`）也只能是 `false`——
   并且 `steps_summary` 里会追加一句"4a 未产出可用修复：验证只记录基线结论，供闸门 2 打回"。
6. **`attempts`**：夹具给了 int 就用它，但会被夹到 `[1, len(matrix)]`；没给就用矩阵行数。

## 5. 接入自己的实现

Mock 的边界：矩阵与结论都是夹具里的静态数据。真实实现要接三段真动作：

```python
# playbook.py 里的替换点
await lock_machine(job)  # 1. Jenkins Lockable Resources 锁机
try:
    build_no = await trigger_rebuild(job, same_params=True)  # 2. 同参重建
    console = await fetch_console(job, build_no)
    outcome = "fail" if signature_of(console) == signature else "pass"  # 3. 指纹比对
finally:
    await unlock_machine(job)  # 锁了就必须还，异常路径也要还
```

替换边界：

- **`finally` 里必须释放机位**——这是本 Agent 最容易造成"机位泄漏"的地方；
- `signature` 的比对口径要和 monitor 完全一致（`common/tools/fingerprint.py`），否则"复现成功"会判成 `flaky`；
- `fix_verified` 的语义是"**带修复**重跑后原签名不再出现"，不是"这次跑绿了"；
- `evidence` 模式的 `fix_verified` 必须回 `null`，不要写成 `false`（`false` 在 gate2 里是"修了但没用"的强信号）。

## 6. 跑起来

**先配 MQ（本 demo 不内置地址，没配会打印指引并 rc=2）**

```sh
export AMQP_URL='amqp://<user>:<pass>@<host>:5672/<vhost>'
python demo.py --check     # 只验配置 / 连通 / 权限，不消费不发消息
python demo.py --list      # 只看契约与 mock 步骤，不需要 MQ
```

可换的剧本（`--scenario`）：

| mode | 剧本 | 看什么 |
|---|---|---|
| evidence | `default` | reproducible=yes，矩阵 2/3 失败 |
| evidence | `blocked_no_machine` | 机位被占 → status=blocked（不是 nack） |
| evidence | `harness_flaky` | 临时故障 → status=retryable |
| evidence | `not_reproducible` | 3 次全绿 → reproducible=no |
| evidence | `infra_skip` | 基础设施类不占机位 |
| verify | `default` | 修复后矩阵转绿 → fix_verified=true |
| verify | `verify_fail` | 修复没生效 → fix_verified=false |


```bash
# 全链路：两个 mode 各跑一次
.venv/bin/python demos/05-reproduction/demo.py                    # 默认 evidence
.venv/bin/python demos/05-reproduction/demo.py --mode verify

# 剧本主动阻断：机器被占
.venv/bin/python demos/05-reproduction/demo.py --scenario blocked_no_machine

# 拆成两个终端
.venv/bin/python demos/05-reproduction/demo.py --serve
.venv/bin/python demos/05-reproduction/demo.py --send --mode verify
```

实测输出（verify，消费端视角节选）：

```
[15:40:23.164] ① 收消息     rk=ci.cmd.reproduction.verify tag=1 redelivered=False 1755B
[15:40:23.173] ⑥ 入参       mode=verify 契约通过（case_id=demo-case-internal）
[15:40:23.173] ⑦ mock       剧本 reproduction/verify（scenario=default，3 步）
[15:40:23.175]                 产出：{"mode": "verify", "reproducible": "yes", "fix_verified": true}
[15:40:23.178] ⑧ 出参       stage 契约通过（12 个字段，4 条 evidence）
[15:40:23.191] ⑨ 回消息     → ci.result.reproduction status=ok 2422B（publisher confirm）
[15:40:23.191] ⑩ ack        tag=1，处理耗时 11ms
[15:40:23.196] 往返         42ms（publish → 消费 → mock → 回消息 → 编排层收到）
    结果: status=ok produced_by=reproduction dur=24ms evidence=4 条
```

两种结论形态：

```
evidence: reproducible=yes  attempts=2  fix_verified=null（matrix 2 行，sut-target-os 24.04 → fail）
verify  : reproducible=yes  attempts=3  fix_verified=true（matrix 3 行，config=patched → pass）
```

`blocked` 分支（机器被占）—— **回结果 + ack，不是 nack**：

```
[15:38:50.500]             剧本主动阻断：source_unavailable — 重跑机位被占用（Mock）
[15:38:50.500] ⑧ 出参       status=blocked 无 output，跳过出参契约（生产也是这么放行的）
[15:38:50.512] ⑨ 回消息     → ci.result.reproduction status=blocked 780B（publisher confirm）
[15:38:50.513] ⑩ ack        tag=1，处理耗时 8ms
    结果: status=blocked produced_by=reproduction dur=19ms
    错误: {"code": "source_unavailable", "detail": "重跑机位被占用（Mock）"}
```

退出码 1（因为 `status != ok`），而毒消息（`--poison …`）根本不会有 result——两者的区别就是“业务阻断” vs “消息被拒收”。

## 7. 坑

1. **`sleep_s` 是把 demo 变慢的开关**（`fixtures/repro/timeout.json`），它模拟的是"重跑超时"：线上会走 step timeout → `retryable` → 重试耗尽 → DLQ。带上它跑会真的卡住（宿主机上等满 `sleep_s`），别在批量验证里加。
2. **`blocked` 与 `reproducible=blocked` 是两件事**：前者是"这次没跑成"（`status=blocked`，无输出），后者是"跑了但环境不满足"（`status=ok`，`reproducible=blocked`）。
3. **`matrix`、`attempts`、`failing_tests` 这些字段全必填**，即使没跑起来也要给空数组/`0`——真实实现里最容易在异常分支漏填。
4. **机位是共享资源**：`REPRO_MAX_RUNS` 与锁机超时都要配，否则一个卡死的复现会把整条流水线的重跑能力占满。
