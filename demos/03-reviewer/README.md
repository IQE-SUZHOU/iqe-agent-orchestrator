# reviewer · ③⑥⑧ 三道闸门

> **一句话职责**：在三个"要花钱/要担责"的动作之前做机械预检——gate1 判分诊结论能不能用来分流，gate2 判修复是不是真的被验证过，gate3 判工单是不是能交付。
>
> 一个 Agent 承载三道闸门（`payload.mode` 区分），**只做预检不做事**：它不会重跑、不会改代码、不会建单，只是把"证据够不够、字段齐不齐、轮次超没超"算清楚，然后给结论。

## 1. 位置与路由

| 项 | 值 |
|---|---|
| modes | `gate1`（阶段 3）/ `gate2`（阶段 6a）/ `gate3`（阶段 8b） |
| 命令 subject | `ci.cmd.reviewer.gate1` / `.gate2` / `.gate3` |
| 队列 / 绑定 | `q.agent.reviewer` ← `ci.cmd.reviewer.#` |
| 结果 subject | `ci.result.reviewer` |
| step id | `g1` / `g2` / `g3`（见 `fixtures/plans/external_ok.yaml`） |
| Agent 账号 | `ci_agent_reviewer`：configure/read 只有 `q.agent.reviewer`，write 只有 `ci.result` |
| demo 队列 | `q.demo.reviewer`（auto_delete，DLX=`ci.dlx`）← `ci.cmd.reviewer.#`，三个 mode 共用一个队列 |
| 生产入口 | `agents/src/iqe_agents/reviewer/main.py` |
| 剧本 | `agents/src/iqe_agents/reviewer/playbook.py` 的 `handler(ctx)` |

三道闸门的结论会直接决定计划走向（`on:` 分支），所以 `verdict` / `decision` 的取值必须和编排层一致：

| 闸门 | 问的问题 | `verdict` 取值 | 编排层动作 |
|---|---|---|---|
| `gate1` | 分诊结论能不能用来分流？ | `approve` / `needs_info` / `reject` | `approve` → 按 `decision` 走 r1（internal）或 e1（external）；`needs_info` → 跳回 t1 |
| `gate2` | 修复是否真的被验证通过？ | `approve` / `rework` / `reject` | `rework` → 回炉 r1；`reject` → 关单 |
| `gate3` | 工单是否具备可交付质量？ | `approve` / `needs_info` / `reject` | `needs_info` → 回到 k1 补正文 |

## 2. 输入契约（`payload.input`）

三种 mode 共用同一套基础字段（上游 state 直接铺进来），再按闸门追加下游产出：

| 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|
| `case_id` | string | 是 | 三个 mode 都要 |
| `source` / `job` / `signal` / `rca` / `component` / `signature` / `key_frames` | — | 是 | 来自 monitor / triage |
| `path` | enum | 是 | triage 的 `internal` / `external` 预判 |
| `confidence` | number | 是 | gate1 拿 `>= 0.70` 做阈值 |
| `evidence_count` | int | 是 | 编排层回填的证据条数（不是 agent 自己数） |
| `loop_seq` | int | | 当前回炉轮次，缺省 1；上限 `cfg.max_review_loops`（默认 2） |
| `requested_focus` | string | | 上一轮打回时要求补的内容，会写进 `notes` |
| `build` | int \| null | | 构建号 |
| **`gate2` 追加** | `remediation` + `reproduction` | 是 | 4a 的修复结论 + 5a 的验证结论 |
| **`gate3` 追加** | `ticketing` + `regression` + `reproduction` | 是 | 7b 的工单 + 5b/6c 的回归结论 |

## 3. 输出契约（`payload.output`）

| 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|
| `case_id` | string | 是 | 回显 |
| `gate` | enum | 是 | `gate1` / `gate2` / `gate3` |
| `verdict` | enum | 是 | 见上表的取值 |
| `decision` | enum | 是 | `internal` / `external` / `none`；**只有 gate1 approve 时才不是 `none`** |
| `reason_code` | enum | 是 | `ok` / `insufficient_evidence` / `inconsistent_evidence` / `wrong_path` / `missing_repro` / `fix_not_verified` / `missing_ticket_sections` / `duplicate_ticket` / `wrong_owner` / `mock_reject` / `loop_exhausted` |
| `requested_info` | string[] | 是 | 打回时给上游的具体要求（最多 10 条） |
| `checks` | object[] | 是 | 机械预检明细，`checks[i].id` 就是契约定点 |
| `quality_scores` | object | 是 | `evidence` / `consistency` / `path` / `overall` 加权分 |
| `notes` | string | 是 | 人读的复核说明（最多 1000 字） |

`checks[i]` 的结构固定为 `{id, name, pass, detail, reason_code}`：**`detail` 是排障的第一现场**，它把"算这个 check 用的原始值"都写出来了（例如 `证据 5 条，关键帧 5 条`）。

## 4. 判定规则（Mock 口径，确定性）

### 4.1 gate1：`checks` 四项全过才 `approve`

| check id | 判据 | 失败业务码 |
|---|---|---|
| `evidence_present` | `evidence_count > 0` 或 `key_frames` 非空 | `insufficient_evidence` |
| `triage_confident` | `rca != "unknown"` 且 `confidence >= 0.70` | `insufficient_evidence` |
| `path_known` | `path in (internal, external)` | `insufficient_evidence` |
| `loop_not_exhausted` | `loop_seq <= max_review_loops` | `loop_exhausted` |

通过 → `verdict=approve`、`decision=path`（**闸门确认了 triage 的预判**）；否则 `verdict=needs_info`、`decision=none`。

### 4.2 gate2：`checks` 六项

| check id | 判据 | 失败业务码 |
|---|---|---|
| `fix_applied` | `remediation.fixed is true` | `missing_repro` |
| `change_target` | `remediation.target` 非空 | `insufficient_evidence` |
| `verification_present` | `reproduction.mode == "verify"` | `missing_repro` |
| `fix_verified` | `reproduction.fix_verified is true` | `fix_not_verified` |
| `evidence_present` | `evidence_count >= 2` | `insufficient_evidence` |
| `loop_not_exhausted` | 轮次未超 | `loop_exhausted` |

有任何一项不过 → `verdict=rework`（回炉 4a），`reason_code` 取第一个失败项；`fix_verified` 单独优先。

### 4.3 gate3：工单质量四项

| check id | 判据 | 失败业务码 |
|---|---|---|
| `ticket_status` | `in (created, drafted, linked_duplicate)` | `insufficient_evidence` |
| `ticket_sections` | `rca` / `repro` / `evidence` 三段都必须存在**且非空** | `missing_ticket_sections` |
| `owner_assigned` | `assignee_team` 非空 | `wrong_owner` |
| `duplicate_consistent` | 有 `duplicate_of` 时状态必须是 `linked_duplicate` | `duplicate_ticket` |
| `loop_not_exhausted` | 轮次未超 | `loop_exhausted` |

不过 → `needs_info`（回到 7b 补正文）。

### 4.4 三处"闸门之外"的特殊规则

1. **轮次封顶**：任何 mode 只要 `loop_seq > max_review_loops`，最终结论一律被改成 `reject` + `loop_exhausted`——这是唯一的强制 reject 路径，防止上游无限打回。
2. **夹具只能收紧不能放开**：`fixtures/reviewer/<scenario>.json` 的 `gate1|gate2|gate3` 段可以整体覆盖结论，但**只允许把 `approve` 改成别的**（机械预检已判不通过的，夹具改不回 approve，除非显式 `"force": true`）；`first_loop_only: true` 表示只覆盖第一轮。
3. **`requested_info` 自动兜底**：打回时若夹具没给要求，就按失败 check 的 id 映射到 `REQUEST_INFO` 里的话术（最多 3 条）。

## 5. 接入自己的实现

Mock 的边界：结论完全由 `checks` 的机械阈值决定。真实实现要把"机械预检"升级成"机械预检 + 语义复核"：

```python
# playbook.py 里的替换点
checks, verdict, reason_code = _gate1(src, loop_seq, loop_max)  # 保留：确定性硬门槛
# ↓ 新增：语义复核（模型判"证据与结论是否自洽"），只能收紧结论
if verdict == "approve":
    verdict, reason_code = await semantic_review(gate, checks, src)
```

替换边界：

- `verdict` / `decision` / `reason_code` 的**枚举值不要改**，编排层按它们做 `on:` 分支；
- `checks[i].id` 是契约编号（`evidence_present` 等），改名等于断掉 UI 与自测的取值；
- 语义复核**不要放宽**阈值（0.70 置信度、2 条证据），否则闸门会变成橡皮章；
- `decision` 在非 approve 时必须回到 `none`，否则编排层会拿一个"未通过闸门的路径"去分流。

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
| gate1 | `default` | 4 项 check 全过 → approve，decision=path |
| gate1 | `wrong_path` | path 与 rca 不一致 → rework + wrong_path |
| gate1 | `mock_reject` | 直接 reject（reason_code=mock_reject） |
| gate2 | `default` | fixed 且 fix_verified → approve |
| gate2 | `gate2_blocked` | 复现被阻断 → needs_info |
| gate2 | `gate2_reject` | reject |
| gate3 | `default` | 工单六段齐 + 责任团队有 → approve |
| gate3 | `gate3_duplicate` | 重复单 → reject + duplicate_ticket |


```bash
# 全链路：起消费端 + 发命令 + 等结果（一个终端看完整往返）
.venv/bin/python demos/03-reviewer/demo.py                     # gate1
.venv/bin/python demos/03-reviewer/demo.py --mode gate2
.venv/bin/python demos/03-reviewer/demo.py --mode gate3 --json

# 演示非 approve 结论（夹具覆盖）
.venv/bin/python demos/03-reviewer/demo.py --scenario wrong_path
.venv/bin/python demos/03-reviewer/demo.py --mode gate2 --scenario gate2_blocked
.venv/bin/python demos/03-reviewer/demo.py --mode gate3 --scenario gate3_needs_info

# 拆成两个终端（三个 mode 共用一个队列，--send 发哪个 mode，--serve 就处理哪个）
.venv/bin/python demos/03-reviewer/demo.py --serve
.venv/bin/python demos/03-reviewer/demo.py --send --mode gate2

# 毒消息：mode 不属于本 stage → 入参契约拒收 → nack → ci.dlx
.venv/bin/python demos/03-reviewer/demo.py --poison mode
```

实测输出（gate1，完整十步）：

```
[15:38:13.378] ① 收消息    rk=ci.cmd.reviewer.gate1 tag=1 redelivered=False 1042B
[15:38:13.383] ② 解信封    msg_id=01M8NP7N… key=demo-case-external:g1_d297f:1 age=16ms
[15:38:13.383] ③ 过滤     msg_type=command stage=reviewer mode=gate1 → 归我处理
[15:38:13.384] ④ TTL      age=17ms ≤ ttl=900000ms
[15:38:13.385] ⑤ 幂等     claim(demo-case-external:g1_d297f:1) 成功，首次处理
[15:38:13.387] ⑥ 入参     mode=gate1 契约通过（case_id=demo-case-external）
[15:38:13.387] ⑦ mock     剧本 reviewer/gate1（scenario=default，3 步）
[15:38:13.387]            1/3 读 monitor/triage 产出与编排层回填的 evidence_count
[15:38:13.387]            2/3 跑 4 项机械 check（证据、置信度≥0.70、路径一致性、字段齐备）
[15:38:13.387]            3/3 出 verdict=approve|needs_info|reject 与 decision
[15:38:13.390]             产出：{"gate": "gate1", "verdict": "approve", "decision": "external", "reason_code": "ok"}
[15:38:13.391] ⑧ 出参     stage 契约通过（9 个字段，1 条 evidence）
[15:38:13.404] ⑨ 回消息    → ci.result.reviewer status=ok 1630B（publisher confirm）
[15:38:13.404] ⑩ ack      tag=1，处理耗时 11ms
[15:38:13.408] 往返       40ms（publish → 消费 → mock → 回消息 → 编排层收到）
    结果: status=ok produced_by=reviewer dur=24ms evidence=1 条
    摘要: {"gate": "gate1", "verdict": "approve", "decision": "external", "reason_code": "ok"}
```

三个 mode + 夹具分支（全部真实跑过）：

```
gate1  approve / decision=external / reason_code=ok
gate2  approve / decision=none     / reason_code=ok
gate3  approve / decision=none     / reason_code=ok（ticket_status=created，external_key=OST-1654）
--scenario wrong_path        → rework    / wrong_path
--scenario mock_reject       → reject    / mock_reject（人工否决）
--scenario gate2_blocked     → rework    / fix_not_verified
--scenario gate3_needs_info  → needs_info / missing_ticket_sections
```

注意：打回类结论（reject / rework / needs_info）仍然是 `status=ok`——闸门正常工作了，不是处理失败。

## 7. 坑

1. **`decision` 只有 gate1 有意义**。gate2/gate3 返回 `decision=none` 是正常的，别把它当"没分好流"。
2. **`evidence_count` 是编排层回填的**，不是 agent 自己数的。自己实现时如果从 `evidence_refs` 现算，会和 UI 显示的数字对不上。
3. **`gate2` 的 `fix_applied` 失败业务码是 `missing_repro`**（历史遗留命名，语义是"没有可用修复"），下游按业务码做统计时注意这一处不对称。
4. **打回必然产生 `requested_focus`**，下一轮它会出现在 4a/7b 的 `notes` 里。如果 `requested_focus` 一直是空，说明回炉链路没接上（编排层没把闸门结论带回去）。
