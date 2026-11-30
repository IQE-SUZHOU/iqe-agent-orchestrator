# monitor · ① 巡检发现

> **一句话职责**：把 Jenkins 上的失败变成可判定的观察项——先去噪、再合并、最后晋升，只让真正需要人管的失败进入流水线。
>
> monitor 是整条流水线的**唯一入口**，两条分支共用。它不判断"是谁的问题"，只判断"这条失败值不值得开 Case"。

## 1. 位置与路由

| 项 | 值 |
|---|---|
| mode | `scan`（唯一） |
| 命令 subject | `ci.cmd.monitor.scan` |
| 队列 / 绑定 | `q.agent.monitor` ← `ci.cmd.monitor.#` |
| 结果 subject | `ci.result.monitor` |
| step id | `scan` |
| Agent 账号 | `ci_agent_monitor`：configure/read 只有 `q.agent.monitor`，write 只有 `ci.result` |
| demo 队列 | `q.demo.monitor`（auto_delete，DLX=`ci.dlx`）← `ci.cmd.monitor.#` |
| 生产入口 | `agents/src/iqe_agents/monitor/main.py` |
| 剧本 | `agents/src/iqe_agents/monitor/playbook.py` 的 `handler(ctx)` |

## 2. 输入契约（`payload.input`）

| 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|
| `scan_id` | string | 是 | 本次扫描 id，编排层生成，贯穿 `observations[].obs_id` |
| `lookback` | string | 是 | 回看窗口，如 `15m` / `24h`，最长 16 字符 |
| `jobs_filter` | string[] | | 只扫这些 job；空数组表示全部 |
| `dry_run` | boolean | | 只返回将要晋升的项，不落库（演示/排障用） |

## 3. 输出契约（`payload.output`）

| 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|
| `scan_id` | string | 是 | 回显 |
| `observations` | object[] | 是 | 每条 build 一条，含 `source` `job` `build` `result` `signal`；失败项还带 `signature` `noise_score` `promoted_reason` `suppressed` |
| `counts` | object | 是 | `observed` / `promoted` / `suppressed` 三计数 |
| `scan_window` | string | | 实际扫描窗口 |
| `source_status` | object[] | | 各数据源可用性（Jenkins 不可达时会用到） |

## 4. 判定规则（Mock 口径，确定性）

剧本按顺序执行，**同一输入永远同一输出**：

1. `SUCCESS` → `signal=none`，`signature=null`，不占用下游；
2. `FAILURE` / `UNSTABLE` / `ABORTED` → `signal=error`，然后按顺序判抑制：
   - **已知噪声**：签名族命中 `fixtures/known_issues.json` 且 `noise_score >= 0.85` → `suppressed=true`，`promoted_reason=known_issue_noise`；
   - **同族合并**：同一次扫描里同签名族已有一条未抑制的 error → 只保留 build 号最大的那条，其余 `promoted_reason=duplicate_signature_merge`；
   - **其余晋升**：`suppressed=false`；其中 `UNSTABLE` / `ABORTED` 的 `promoted_reason=unstable_result`；
3. 场景夹具缺失 → `Blocked("source_unavailable")`，这是**唯一**的阻断路径。

`counts.promoted` 是编排层决定"要不要开 Case"的唯一依据：`promoted=0` 时整条链路不会被触发。

## 5. 接入自己的实现

只替换两处，其余不要动：

```python
# playbook.py
def _load_feed(scan_id: str, lookback: str, jobs: list[str]) -> dict:
    """现在读 fixtures/ci_feed/<scenario>.json；真实实现换成 Jenkins REST。"""
    # Jenkins: GET /job/<job>/api/json?tree=builds[number,result,timestamp]
    #           + /job/<job>/<n>/wfapi/describe（阶段与耗时）
    #           + /job/<job>/<n>/testReport/api/json（JUnit）
    ...


async def handler(ctx: Ctx) -> dict:
    feed = _load_feed(...)
    observations, counts = _classify(feed)  # 去噪/合并/晋升规则都在这里
    return {"scan_id": ..., "observations": observations, "counts": counts}
```

替换边界：

- **必须保留** `scan_id` / `observations[]` 的必填字段 / `counts`；
- `signature` 建议沿用 `common/tools/fingerprint.py` 的 `signature_family()`，否则同族合并会失效（同一次失败会被建多次单）；
- 新增字段可以（schema 允许多余字段），但不要改名。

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
| scan | `new_failure`（默认） | 一条新失败被 promoted，counts.promoted=1 |
| scan | `quiet` | 全绿：promoted=0，什么都不带出去 |
| scan | `noisy` | 失败命中已知问题 → suppressed，不进下游 |


```bash
# 全链路：起消费端 + 发命令 + 等结果（一个终端看完整往返）
.venv/bin/python demos/01-monitor/demo.py

# 拆成两个终端：左边 Agent，右边编排层
.venv/bin/python demos/01-monitor/demo.py --serve
.venv/bin/python demos/01-monitor/demo.py --send

# 毒消息：信封不合法 → nack(requeue=False) → ci.dlx → q.dlq
.venv/bin/python demos/01-monitor/demo.py --poison envelope

# 看 mock 处理步骤
.venv/bin/python demos/01-monitor/demo.py --list
```

实测输出（全链路，消费端视角节选：②解信封与 mock 明细行有省略）：

```
[15:38:33.426] ① 发命令     ci.cmd.monitor.scan key=R-demo-scan:scan_d8642:1 481B
[15:38:33.430] ① 收消息     rk=ci.cmd.monitor.scan tag=1 redelivered=False 481B
[15:38:33.436] ③ 过滤       msg_type=command stage=monitor mode=scan → 归我处理
[15:38:33.436] ④ TTL        age=17ms ≤ ttl=900000ms
[15:38:33.436] ⑤ 幂等       claim(R-demo-scan:scan_d8642:1) 成功，首次处理
[15:38:33.438] ⑥ 入参       mode=scan 契约通过（case_id=None）
[15:38:33.438] ⑦ mock       剧本 monitor/scan（scenario=new_failure，3 步）
[15:38:33.443]                 产出：{"scan_id": "scan-demo-demo-case-external", "counts": {"observed": 3, "promoted": 1, "suppressed": 0}}
[15:38:33.448] ⑧ 出参       stage 契约通过（5 个字段，1 条 evidence）
[15:38:33.465] ⑨ 回消息     → ci.result.monitor status=ok 3634B（publisher confirm）
[15:38:33.465] ⑩ ack        tag=1，处理耗时 13ms
[15:38:33.471] 往返         52ms（publish → 消费 → mock → 回消息 → 编排层收到）
    结果: status=ok produced_by=monitor dur=29ms evidence=1 条
    输出: 契约通过
    摘要: {"scan_id": "scan-demo-demo-case-external", "counts": {"observed": 3, "promoted": 1, "suppressed": 0}}
```

上面每一行都对应生产 `runtime.py` 的一个分支：①③④⑤⑥⑩ 在 `AgentRuntime._handle`，⑦ 在
`playbook.handler`，⑧ 在 `_check_output`，⑨ 在 `Bus.publish_result`。

## 7. 坑

1. **`scenario` 决定 feed**。`new_failure` 才会有 error 观测；`default` 可能全是绿，`promoted=0` 会让后面所有阶段"没反应"。
2. **`noise_score` 阈值 0.85** 是 Mock 值。真实实现里这个分数应该来自历史同签名的修复率，不要硬编码。
3. 扫描是**幂等**的：同 `scan_id` 重复跑不会重复开 Case（编排层按 `scan_id` 去重），但 `observations[].obs_id` 会重复，落库前要 upsert。
4. `ABORTED` 也算 error——它是"人为取消"，但 Mock 里按失败处理，真实接入时建议单独给 `promoted_reason=cancelled` 并默认不晋升。
