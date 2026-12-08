# triage · ② 分诊定级

> **一句话职责**：把一段杂乱日志变成三个可判决的量——`rca`（根因域）、`component`（组件）、`confidence`（置信度），并给出走 internal 还是 external 的**预判**。
>
> 它是唯一读日志正文的 Agent。这里判歪了，后面三道闸门都在为错误的分流做补救。

## 1. 位置与路由

| 项 | 值 |
|---|---|
| mode | `classify`（唯一） |
| 命令 subject | `ci.cmd.triage.classify` |
| 队列 / 绑定 | `q.agent.triage` ← `ci.cmd.triage.#` |
| 结果 subject | `ci.result.triage` |
| step id | `t1` |
| Agent 账号 | `ci_agent_triage`：configure/read 只有 `q.agent.triage`，write 只有 `ci.result` |
| demo 队列 | `q.demo.triage`（auto_delete，DLX=`ci.dlx`）← `ci.cmd.triage.#` |
| 生产入口 | `agents/src/iqe_agents/triage/main.py` |
| 剧本 | `agents/src/iqe_agents/triage/playbook.py` 的 `handler(ctx)` |

## 2. 输入契约（`payload.input`）

| 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|
| `case_id` | string | 是 | 编排层开的 Case |
| `source` | string | 是 | 观测来源，如 `mock-jenkins` |
| `job` | string | 是 | Jenkins job 名 |
| `signal` | enum | 是 | `none` / `error` / `flaky` / `slow` |
| `build` | int \| null | | 构建号 |
| `signature` | string \| null | | monitor 算出的签名，用于同族判定 |
| `log_excerpt` | string \| null | | 日志片段（Mock 里是蒸馏后的正文） |
| `context` | object | | 上游上下文，含 `mock_scenario` 等 |
| `evidence_refs` | object[] | | monitor 落的证据引用 |
| `requested_focus` | string \| null | | 闸门打回时的复核要求 |

## 3. 输出契约（`payload.output`）

| 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|
| `case_id` | string | 是 | 回显 |
| `rca` | enum | 是 | 根因域：`driver` / `environment` / `infrastructure` / `test` / `toolchain` … 见 `$defs/rca` |
| `path` | enum | 是 | `internal` / `external` 预判 |
| `confidence` | number | 是 | 0–1，闸门 1 会拿 `>= 0.70` 做阈值 |
| `evidence` | object[] | 是 | 本阶段落的证据（蒸馏摘要、关键帧） |
| `component` | string | | 组件名，remediation 靠它决定 `change_type` |
| `signature` / `duplicate_of` | string \| null | | 签名与历史重复单 |
| `key_frames` | string[] | | 关键日志帧，闸门 1 会检查是否为空 |
| `routed_reason` | string \| null | | 给出该 `path` 的理由 |
| `kb_refs` | object[] | | 知识库命中条目，供闸门 1 与 remediation 引用 |
| `skill_refs` / `llm_calls` | array / int | | 真实实现接模型后可观测性字段 |

## 4. 判定规则（Mock 口径）

1. **组件 → 根因**：`component_to_rca` 规则表映射，如 `driver` → `rca=driver`、`toolchain` → `rca=environment`；
2. **置信度**：`confidence_by_component`，样例里 driver 是 0.82（高于闸门阈值 0.70）；
3. **分支预判**：`path_by_component`，缺省 `default_path`
   - `ci-infra` / `test` / `toolchain` / `apt-repo` / `install` → **internal**
   - `driver` / `image-build` / `network` / `timeout` / `unknown` → **external**
4. **预判不是结论**：`reviewer:gate1` 的 `decision` 会覆盖它，两边不一致时闸门会写 `wrong_path`；
5. **知识库检索**：同组件 / 同签名族的历史条目进 `kb_refs`，这是 remediation "采纳历史修复方案"的来源。

## 5. 接入自己的实现

Mock 的边界是"根因、置信度、路径全部来自 `fixtures/triage/rules.json` 与 `scenarios.json` 的确定性规则表"。
真实实现要换掉的是这一层判定：

```python
# playbook.py 里的替换点
distilled = distiller.distill(log_excerpt)  # 保持：LogDistiller 先把日志压到关键帧
# ↓ 原来是查规则表，换成模型判定 + Jarvis 取证
rca, component, confidence = classify_by_model(distilled)
path = path_of(component)  # 仍建议保留规则表做兜底
kb = await kb_search(component=component, signature=signature)
```

替换边界：

- `rca` / `path` / `confidence` / `evidence` 是**必填**，缺一个就 `schema_invalid`；
- `path` 只允许 `internal` / `external`（`$defs/path`）；
- **模型输出必须再过一遍 schema**，否则脏值会一路传到闸门（闸门 1 也会因此 `reject`）。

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
| classify | `default` | 规则命中 driver 族：rca=driver / path=external / conf≈0.82 |
| classify | `infra_flaky` | conf≈0.66，交闸门 1 要更多证据 |
| classify | `known_issue` | 命中已知问题库：duplicate_of=KB-2026-1103 |
| classify | `unknown_family` | 规则未命中：llm_calls=1，conf≈0.55 |
| classify | `llm_conflict` | LLM 与规则冲突：以规则为准并降置信度 |


```bash
# 全链路：起消费端 + 发命令 + 等结果
.venv/bin/python demos/02-triage/demo.py

# 拆成两个终端
.venv/bin/python demos/02-triage/demo.py --serve
.venv/bin/python demos/02-triage/demo.py --send

# 毒消息：信封合法但 mode 不属于本 stage → 入参契约拒收 → nack → ci.dlx
.venv/bin/python demos/02-triage/demo.py --poison mode
```

实测输出（classify，消费端视角节选）：

```
[15:40:22.249] ① 发命令     ci.cmd.triage.classify key=demo-case-external:t1_d02e4:1 1790B
[15:40:22.253] ① 收消息     rk=ci.cmd.triage.classify tag=1 redelivered=False 1790B
[15:40:22.258] ③ 过滤       msg_type=command stage=triage mode=classify → 归我处理
[15:40:22.258] ⑤ 幂等       claim(demo-case-external:t1_d02e4:1) 成功，首次处理
[15:40:22.261] ⑥ 入参       mode=classify 契约通过（case_id=demo-case-external）
[15:40:22.261] ⑦ mock       剧本 triage/classify（scenario=default，3 步）
[15:40:22.265]                 产出：{"rca": "driver", "path": "external", "component": "driver", "confidence": 0.82}
[15:40:22.267] ⑧ 出参       stage 契约通过（15 个字段，4 条 evidence）
[15:40:22.280] ⑨ 回消息     → ci.result.triage status=ok 3182B（publisher confirm）
[15:40:22.280] ⑩ ack        tag=1，处理耗时 11ms
[15:40:22.283] 往返         40ms（publish → 消费 → mock → 回消息 → 编排层收到）
    结果: status=ok produced_by=triage dur=25ms evidence=4 条
    摘要: {"rca": "driver", "path": "external", "component": "driver", "confidence": 0.82}
```

毒消息（`--poison mode`）断在入参校验这一步，这一步过后才会真正处理：

```
[15:38:50.858] ⑥ 入参       违约：stage=triage 不接受 mode='not_my_mode'（允许 ['classify']）
[15:38:50.858] ✗ 拒收       nack(requeue=False) → ci.dlx → q.dlq（毒消息，不重投）
```

## 7. 坑

1. **`confidence` 低于 0.70 不会让本阶段失败**，但闸门 1 会 `reject`（`insufficient_evidence`），看起来像"闸门在捣乱"，其实是这里给低了。
2. **`path` 预判错误不会在本阶段暴露**，要到 `gate1` 才以 `wrong_path` 结论出现——排障时先看 triage 的 `routed_reason`。
3. 夹具里可以用 `force_component` / `force_path` / `force_rca` 覆盖判定，这是**演示 reject / 路径反转**用的开关，不要留在真实实现里。
4. `kb_refs` 为空不影响契约，但会让 remediation 无法 `adopted_from_kb`，修复质量下降。
