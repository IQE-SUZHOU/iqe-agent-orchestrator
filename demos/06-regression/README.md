# regression · ⑤b 回归判定 / ⑥c 二分定位

> **一句话职责**：先回答"这次失败是不是新引入的"（`check`），如果是，再回答"是哪个提交引入的"（`bisect`）。
>
> 这个结论决定了工单的**性质**（回归 → 找人回滚；非回归 → 记环境问题）和**优先级**（回归 + 定位到提交 → P1），所以它是 external 路径上"要不要惊动开发"的分水岭。

## 1. 位置与路由

| 项 | 值 |
|---|---|
| modes | `check`（阶段 5b）/ `bisect`（阶段 6c） |
| 命令 subject | `ci.cmd.regression.check` / `.bisect` |
| 队列 / 绑定 | `q.agent.regression` ← `ci.cmd.regression.#` |
| 结果 subject | `ci.result.regression` |
| step id | `c1`（check）/ `b1`（bisect） |
| Agent 账号 | `ci_agent_regression`：configure/read 只有 `q.agent.regression`，write 只有 `ci.result` |
| demo 队列 | `q.demo.regression`（auto_delete，DLX=`ci.dlx`）← `ci.cmd.regression.#` |
| 生产入口 | `agents/src/iqe_agents/regression/main.py` |
| 剧本 | `agents/src/iqe_agents/regression/playbook.py` 的 `handler(ctx)` |

编排层按 `check` 的结论分流（`on:` 段）：

```
c1(check) ─ is_regression=true  → b1(bisect) → k1(ticketing)
          └ not_regression     → k1(ticketing)   # 跳过 6c，工单里写「长期环境问题」
```

## 2. 输入契约（`payload.input`）

| 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|
| `case_id` | string | 是 | 缺了 `Blocked(schema_invalid)` |
| `component` / `job` / `signature` / `key_frames` / `rca` / `source` | — | 是 | 上游既有字段 |
| `reproduction` | object | 是 | 5b/6c 都要：只有复现出来的失败才值得判回归 |
| `baseline` | string | `bisect` 必填 | 基线标识，如 `staging-pass-2026-11-24` |
| `change_window` | string | `bisect` 必填 | 变更区间，如 `a1b2c3d..f4e5d6a` |
| `build` | int \| null | | 构建号 |
| `requested_focus` | string | | 闸门打回时额外要求 |

`baseline` / `change_window` 在 `check` 里可缺省：优先取 `input`，再取夹具，最后回落字符串 `unknown`。

## 3. 输出契约（`payload.output`）

两个 mode 输出同形，**10 个字段全部必填**：

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string | 回显 |
| `mode` | enum | `check` / `bisect` |
| `is_regression` | bool \| null | **三态**：`true` 是回归、`false` 非回归、`null` = 判不出来（bisect 未收敛） |
| `baseline` | string | 比对基线 |
| `change_window` | string | 变更区间 |
| `bisected` | bool | 是否定位到了具体提交 |
| `guilty_patch` | object \| null | `{commit, pr, author, confidence, rationale}` |
| `candidates` | object[] | 候选提交（最多回传 20 条），只有 `check` 会给 |
| `evidence` | object[] | 本阶段落的证据引用 |
| `notes` | string[] | 人读说明（最多 10 条） |

## 4. 判定规则（Mock 口径，确定性）

### 4.1 `check`（5b）

1. 基线取自 `input.baseline` → 夹具 → `unknown`；变更区间同理。
2. `is_regression` 直接取夹具；**夹具没给（`null`）时保守判 `false`**，并追加一条 note
   "基线缺失：保守判定为非回归，需人工确认"——不轻易把失败升级成回归，避免误伤发布。
3. 落一条 `kind=regression_check` 证据，正文包含复现结论、基线、变更区间、候选提交清单。

### 4.2 `bisect`（6c）

1. 夹具给 `guilty_patch` 就规范化成 `{commit, pr, author, confidence, rationale}`（`confidence` 缺省 0.5）。
2. 没给 → `guilty_patch=null`、`bisected=false`、`is_regression=null`；
   同时用 `KnowledgeBase.guilty_patch_for(component, signature)` 查历史同类补丁，
   把结果**只写进 `notes` 并且标注"不作为结论"**——知识库不能替代二分。
3. 落一条 `kind=regression_bisect` 证据。

### 4.3 下游怎么用这个结论

| `is_regression` | `guilty_patch` | 工单优先级（7b） |
|---|---|---|
| `true` | 有 `commit` | **P1** |
| `true` | `null` | P2（回归但未定位，需人工继续二分） |
| `false` | — | P2（按长期环境问题跟踪） |

## 5. 接入自己的实现

Mock 的边界：`is_regression` 与 `guilty_patch` 都是夹具里写死的。真实实现要接"基线库 + 逐提交触发"：

```python
# playbook.py 里的替换点
baseline = await db.find_baseline(component, config)  # 1. 找同配置最近一次通过的基线
is_regression = await compare_signature(baseline, current)  # 2. 签名/用例集比对

# 6c：区间内二分
while candidates:
    mid = candidates[len(candidates) // 2]
    outcome = await trigger_pipeline(build=mid)  # 3. 每个候选都要跑一次
    candidates = candidates[:k] if outcome.fail else candidates[k:]
guilty = await git.meta(candidates[0])  # 4. commit → PR/author
```

替换边界：

- **`is_regression` 的三态不能压成两态**：`null` 表示"没判出来"，和 `false`（"确定不是回归"）在 UI 与工单里表达完全不同；
- `bisect` 每跑一个候选都是一次完整流水线，**必须配预算上限**（候选数、总时长），否则会拖垮构建队列；
- `guilty_patch.rationale` 要写"为什么是这个提交"（在哪复现、父提交是否通过），不要只给 commit 号；
- `confidence` 是给闸门 3 与工单正文看的，未收敛时不要编造。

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
| check | `default` | 窗口内有 3 个候选 → is_regression=true |
| check | `no_regression` | 复现不了 / 窗口空 → is_regression=false |
| check | `empty_window` | 窗口内没有候选补丁 |
| bisect | `default` | 二分收敛到 a1b2c3d，bisected=true |
| bisect | `bisect_inconclusive` | 结果不稳定 → 保留候选交人工 |


```bash
# 全链路：两个 mode
.venv/bin/python demos/06-regression/demo.py                 # 默认 check
.venv/bin/python demos/06-regression/demo.py --mode bisect

# 夹具分支
.venv/bin/python demos/06-regression/demo.py --scenario no_regression
.venv/bin/python demos/06-regression/demo.py --mode bisect --scenario bisect_inconclusive

# 拆成两个终端
.venv/bin/python demos/06-regression/demo.py --serve
.venv/bin/python demos/06-regression/demo.py --send --mode bisect
```

实测输出（bisect，消费端视角节选）：

```
[15:40:23.398] ① 收消息     rk=ci.cmd.regression.bisect tag=1 redelivered=False 2009B
[15:40:23.407] ⑥ 入参       mode=bisect 契约通过（case_id=demo-case-external）
[15:40:23.407] ⑦ mock       剧本 regression/bisect（scenario=default，3 步）
[15:40:23.410]                 产出：{"mode": "bisect", "is_regression": true, "bisected": true, "guilty_patch": {"commit": "a1b2c3d", "pr": "PR-1187", "author": "wang.lei", "confidence": 0.86, …}}
[15:40:23.413] ⑧ 出参       stage 契约通过（10 个字段，1 条 evidence）
[15:40:23.425] ⑨ 回消息     → ci.result.regression status=ok 1183B（publisher confirm）
[15:40:23.425] ⑩ ack        tag=1，处理耗时 12ms
[15:40:23.428] 往返         40ms（publish → 消费 → mock → 回消息 → 编排层收到）
    结果: status=ok produced_by=regression dur=25ms evidence=1 条
```

三态与二分分支（全部真实跑过）：

```
check : is_regression=true   baseline=staging-pass-2026-11-24  candidates 3 个
bisect: bisected=true        guilty_patch=a1b2c3d（PR-1187，confidence 0.86）
--scenario no_regression → is_regression=false
--scenario bisect_inconclusive  → bisected=false, guilty_patch=null, is_regression=null
```

## 7. 坑

1. **`bisect` 的 `is_regression=null` 不是 `false`**。下游若写成 `if not out["is_regression"]`，会把"没判出来"当成"确认非回归"，工单性质就错了。
2. **`check` 的 `candidates` 与 `bisect` 的 `candidates` 不同**：前者是"变更区间里的候选"，后者回空数组（已经收敛了）。
3. **回归判定不应依赖"这次跑绿了"**：`check` 的输入是 `reproduction`，也就是"复现成功"之后才判回归；没有复现的失败判回归意义不大。
4. **二分未收敛也要出结果**（`guilty_patch=null` + `notes` 里给知识库参考），不要 `Blocked`——建单仍然要继续，只是正文写"需人工继续二分"。
