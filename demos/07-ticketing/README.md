# ticketing · ⑦b 建单

> **一句话职责**：把前六步的结论压成一张**能交付给别的团队**的工单——先查重，再定责任人，再定优先级，最后写正文。
>
> 它是"内部工具"和"人的世界"之间的唯一接口。写歪了，要么重复建单（同一问题七个单），要么派错人（driver 的锅甩给 Infra）。

## 1. 位置与路由

| 项 | 值 |
|---|---|
| mode | `create`（唯一） |
| 命令 subject | `ci.cmd.ticketing.create` |
| 队列 / 绑定 | `q.agent.ticketing` ← `ci.cmd.ticketing.#` |
| 结果 subject | `ci.result.ticketing` |
| step id | `k1` |
| Agent 账号 | `ci_agent_ticketing`：configure/read 只有 `q.agent.ticketing`，write 只有 `ci.result` |
| demo 队列 | `q.demo.ticketing`（auto_delete，DLX=`ci.dlx`）← `ci.cmd.ticketing.#` |
| 生产入口 | `agents/src/iqe_agents/ticketing/main.py` |
| 剧本 | `agents/src/iqe_agents/ticketing/playbook.py` 的 `handler(ctx)` |

它在 `c1/b1 → k1 → g3` 上：建完单还要过闸门 3，工单正文不合格会被 `needs_info` 打回重做。

## 2. 输入契约（`payload.input`）

| 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|
| `case_id` | string | 是 | 缺了 `Blocked(schema_invalid)`；也是 `external_key` 的生成种子 |
| `rca` | enum | 是 | 决定责任人（`assignee_map`）与优先级 |
| `component` / `job` / `signal` / `signature` / `key_frames` / `source` / `path` | — | 是 | 上游既有字段，进正文 |
| `reproduction` | object | 是 | `reproducible` / `attempts` / `matrix` / `new_evidence` 都要用 |
| `regression` | object | 是 | `is_regression` + `guilty_patch` 决定优先级与正文 |
| `duplicate_of` | string \| null | 是 | 上游 triage 查重结论（可为 `null`） |
| `requested_focus` | string | | 闸门 3 打回时的补充要求 |
| `build` | int \| null | | 构建号 |

## 3. 输出契约（`payload.output`）

**11 个字段全部必填**：

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string | 回显 |
| `backend` | string | 工单系统标识（`cfg.ticket_backend` 优先） |
| `ticket_status` | enum | `created` / `drafted` / `linked_duplicate` |
| `external_key` | string \| null | 工单键；`linked_duplicate` 时为 `null` |
| `url` | string \| null | 工单地址；`drafted` / `linked_duplicate` 时为 `null` |
| `duplicate_of` | string \| null | 关联的已有工单 |
| `priority` | enum | `P1` / `P2` / `P3` |
| `assignee_team` | string | 责任团队 |
| `linked_patches` | string[] | 关联的 guilty patch（有则一个） |
| `sections` | object[] | 正文段落 `{key, title, content}`，顺序即 UI 显示顺序 |
| `audit` | object | 决策快照，见下 |

`audit` 里有一样重要的东西：**`dedup_source`**（`fixture` / `triage` / `none`）。
它回答"这张单为什么没建"或"为什么关联到那张单"，是事后复盘查重的唯一线索。
另外 `routing_rule="rca×reproducible×regression"` 把优先级算法写进了结果本身。

## 4. 判定规则（Mock 口径，确定性）

### 4.1 三种状态，按顺序判

1. **查重命中**：夹具 `duplicate_of`（或 `duplicate_of_key`）非空，或上游 `input.duplicate_of` 非空
   → `ticket_status=linked_duplicate`，`external_key=null`、`url=null`，不另建单。
2. **`cfg.ticket_autocreate=false`**（`TICKET_AUTOCREATE`）→ `ticket_status=drafted`，
   `external_key="DRAFT-<case_id 前 6 位>"`、`url=null`：只起草，等人点"提交"。
3. **正常建单** → `ticket_status=created`，
   `external_key="OST-{1000 + crc32(case_id) % 800}"`、`url=http://jira.mock/browse/<key>`。

第 3 条的键由 `case_id` 算出来，**同一个 Case 永远得到同一个键**——这让"重试建单"天然幂等，不会建出重复单。

### 4.2 优先级 `P1/P2/P3`

按顺序命中第一条：

| 顺序 | 条件 | 优先级 |
|---|---|---|
| 1 | `is_regression=true` 且 `guilty_patch.commit` 非空 | **P1** |
| 2 | `reproducible in ("no", "flaky")` | **P3** |
| 3 | `rca=driver` 且 `reproducible=yes` | **P1** |
| 4 | `rca in ("test", "environment")` | P2 |
| 5 | 其余 | P2 |

**注意第 2 条在 driver 之前**：驱动缺陷如果复现不出来，也只是 P3。

### 4.3 责任人

`assignee_map`（夹具可覆盖，缺省见下）按 `rca` 映射，查不到一律 `OS-Triage`：

```
driver → OS-Driver    test → OS-QA    environment/infrastructure → OS-Infra    unknown → OS-Triage
```

### 4.4 正文段落

缺省六段：`rca` / `repro` / `regression` / `evidence` / `impact` / `next_steps`。
其中 **`rca`、`repro`、`evidence` 是硬要求**：夹具如果把这三段删了，直接 `Blocked(schema_invalid, "工单缺少必需段落")`。

每段的正文是"结构化结论的自然语言化"：

- `repro` 段把 `matrix` 摊成 `- <os> / <config> → <outcome>`；
- `regression` 段三分支：非回归 → "同配置历史基线同样失败，属长期环境问题"；回归且定位 → "guilty patch: <commit>（<pr> / <author>，置信度 <c>）"；回归未定位 → "需人工在候选区间内继续定位"；
- `next_steps` 段跟着状态走：重复单 → 关联已有单补证据；非回归 → 按环境问题跟踪不阻塞发布；有 patch → 让责任人决定回滚还是补丁修复。

## 5. 接入自己的实现

Mock 的边界：只拼字符串，不碰真 Jira。真实实现要把"三件事"接出去：

```python
# playbook.py 里的替换点
hit = await jira.search(f'labels="sig:{signature}" AND status != Closed')  # 1. 真查重
if hit:
    await jira.link(hit.key, case_id)  #    关联
else:
    issue = await jira.create(
        project=project_key, summary=..., description=render_sections(sections)
    )
    external_key, url = issue.key, issue.browse_url  # 2. 真建单
await ctx.evidence("ticket_payload", json.dumps(payload), {...})  # 3. 审计落库（必须保留）
```

替换边界：

- **`ctx.evidence("ticket_payload", ...)` 不要删**：闸门 3 与结案报告都靠它复核"当时提交了什么"；
- 查重键建议就用 `signature`（monitor 算的那个），不要用标题模糊匹配；
- `sections` 的 `key` 是契约（闸门 3 按 key 校验非空），`title` 可以随工单系统改；
- 真实建单要能处理"建单成功但落库失败"——重试用 `case_id` 派生的幂等键，或先写本地 pending 再补。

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
| create | `default` | 建单：created + P1 + OS-Driver，六段正文 |
| create | `duplicate` | 上游判重 → linked_duplicate，不再新建 |
| create | `fixture_dedup` | 本地去重索引命中（dedup_source=fixture） |
| create | `draft_only` | 没凭据 → drafted，url=null |
| create | `missing_sections` | 正文缺 repro 段（闸门 3 会打回） |


```bash
# 全链路：起消费端 + 发命令 + 等结果
.venv/bin/python demos/07-ticketing/demo.py                      # 默认 create
.venv/bin/python demos/07-ticketing/demo.py --json               # 看 sections 正文
.venv/bin/python demos/07-ticketing/demo.py --scenario duplicate

# 拆成两个终端（左边 Agent，右边编排层）
.venv/bin/python demos/07-ticketing/demo.py --serve
.venv/bin/python demos/07-ticketing/demo.py --send
```

实测输出（create，消费端视角节选）：

```
[15:40:23.623] ① 收消息     rk=ci.cmd.ticketing.create tag=1 redelivered=False 2512B
[15:40:23.633] ⑥ 入参       mode=create 契约通过（case_id=demo-case-external）
[15:40:23.633] ⑦ mock       剧本 ticketing/create（scenario=default，3 步）
[15:40:23.635]                 产出：{"ticket_status": "created", "external_key": "OST-1654", "priority": "P1"}
[15:40:23.637] ⑧ 出参       stage 契约通过（11 个字段，1 条 evidence）
[15:40:23.644] ⑨ 回消息     → ci.result.ticketing status=ok 2209B（publisher confirm）
[15:40:23.644] ⑩ ack        tag=1，处理耗时 11ms
[15:40:23.654] 往返         40ms（publish → 消费 → mock → 回消息 → 编排层收到）
    结果: status=ok produced_by=ticketing dur=23ms evidence=1 条
    摘要: {"ticket_status": "created", "external_key": "OST-1654", "priority": "P1"}
```

`--scenario duplicate` → `ticket_status=linked_duplicate`、`external_key=null`、`priority=P1`
（仍是 `status=ok`：命中去重是幂等成功，不是出错）。

## 7. 坑

1. **`backend` 取的是配置不是夹具**：夹具里写的 `"backend": "jira"` 会被 `cfg.ticket_backend` 覆盖（实测输出 `jira-mock`）。排查"为什么连到测试 Jira"时先看这个配置。
2. **`linked_duplicate` 时 `external_key` 是 `null`**，真实工单号在 `duplicate_of` 里。UI/报告读错字段会显示"未成单"。
3. **`sections` 是"能少写不能少段"**：可以加段，但 `rca`/`repro`/`evidence` 三段必须在且内容非空，否则 `Blocked` 而不是 `needs_info`——那是**契约违规**，不是业务打回。
4. **优先级算法写在 agent 里，不在工单系统里**。要改优先级口径（比如"回归一律 P1"），改这里并同步 `audit.routing_rule` 文案，别只改 Jira 的自动化规则。
