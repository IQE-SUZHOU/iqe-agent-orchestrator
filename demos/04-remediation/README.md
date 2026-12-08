# remediation · ④a 内部修复

> **一句话职责**：对 `path=internal` 的失败，按知识库里的既有修复方案生成一个**可验证的改动**（改哪个文件、怎么改、风险多大），并交出工作项键，然后由 5a 去验证它到底有没有用。
>
> 它**不判断问题是谁的**（那是 triage 与 gate1 的事），也**不验证修复是否有效**（那是 reproduction:verify 的事）。它只负责"把修法做成一件具体的改动"。

## 1. 位置与路由

| 项 | 值 |
|---|---|
| mode | `fix`（唯一） |
| 命令 subject | `ci.cmd.remediation.fix` |
| 队列 / 绑定 | `q.agent.remediation` ← `ci.cmd.remediation.#` |
| 结果 subject | `ci.result.remediation` |
| step id | `r1` |
| Agent 账号 | `ci_agent_remediation`：configure/read 只有 `q.agent.remediation`，write 只有 `ci.result` |
| demo 队列 | `q.demo.remediation`（auto_delete，DLX=`ci.dlx`）← `ci.cmd.remediation.#` |
| 生产入口 | `agents/src/iqe_agents/remediation/main.py` |
| 剧本 | `agents/src/iqe_agents/remediation/playbook.py` 的 `handler(ctx)` |

所在的内部路径是 `g1(internal) → r1 → v1(verify) → g2`；修复被打回时编排层用 `jump: r1` 回炉，`requested_focus` 就是回炉的理由。

## 2. 输入契约（`payload.input`）

| 字段 | 类型 | 必填 | 含义 |
|---|---|---|---|
| `case_id` | string | 是 | 缺了直接 `Blocked(schema_invalid)` |
| `rca` | enum | 是 | `driver` 会让本阶段走"转派"分支 |
| `component` | string | 是 | **决定 `change_type` 与 `target` 的唯一依据** |
| `job` | string | 是 | 只用于证据正文 |
| `signature` | string \| null | 是 | 知识库检索的第二维 |
| `key_frames` | string[] | 是 | 关键帧，进证据 |
| `source` | string | 是 | 观测来源 |
| `kb_fix_refs` | string[] | 是 | 编排层记录的知识库修复引用（见坑 3） |
| `build` | int \| null | | 构建号 |
| `requested_focus` | string | | 闸门 2 打回时的具体要求，非空表示"重做" |

## 3. 输出契约（`payload.output`）

这个 stage 的**输出字段全部是必填**（`stage-contracts.json` 里 `required` 列了 11 个），少一个就 `schema_invalid`：

| 字段 | 类型 | 含义 |
|---|---|---|
| `case_id` | string | 回显 |
| `fixed` | bool | 是否产出了可用改动。**`false` 是一条合法结论，不是失败** |
| `change_type` | enum | `script` / `config` / `test` / `data` |
| `target` | string | 改动落点（文件或配置路径） |
| `diff_summary` | string | 改动摘要（真实实现里应是 diff 的浓缩，不是 commit message） |
| `work_item_key` | string \| null | ADO 工作项键；`fixed=false` 时必须是 `null` |
| `work_item_url` | string \| null | 与 key 同生同灭 |
| `risk` | enum | `low` / `medium` / `high`，缺省 `low if fixed else high` |
| `adopted_from_kb` | string \| null | 采纳的知识库条目 id |
| `evidence` | object[] | 本阶段落的证据引用 |
| `notes` | string[] | 人读说明（最多 10 条） |

## 4. 判定规则（Mock 口径，确定性）

1. **`rca=driver` → 不修，转派**：产品代码缺陷不在自动化修复范围内，直接返回
   `fixed=false`、`change_type=data`、`target=kernel/drivers/amdgpu`、
   `diff_summary="驱动代码缺陷不在自动化修复范围：交产品组按 guilty patch 分支修复"`、
   `work_item_key=work_item_url=None`、`risk=high`。
   **注意它仍然是一个 `status=ok` 的结果**——转派是正常业务结论，不是 blocked。
2. **修复形态由组件决定**（`CHANGE_TYPE_BY_COMPONENT`）：

   | component | change_type |
   |---|---|
   | `ci-infra` / `apt-repo` / `install` | `script` |
   | `toolchain` / `network` / `image-build` | `config` |
   | `test` | `test` |
   | `driver` / `unknown` | `data` |

3. **改动落点也由组件决定**（`TARGET_BY_COMPONENT`），例如 `ci-infra → ci/scripts/staging_install.sh`、`toolchain → ci/config/toolchain.yaml`、`test → tests/kernel-mode/queue_reinit.cfg`。
4. **优先采纳知识库**：`KnowledgeBase.fixes_for(component, signature)` 有命中且 `fixed=true` 时，`adopted_from_kb` 取第一条的 id，并把"采纳了哪条、落到哪"写进 `notes`。
5. **回炉重做**：`requested_focus` 非空时，`notes` 里追加"闸门 2 打回后重做：<要求>"——这是审计"第二轮到底补了什么"的锚点。
6. **`fixed=false` 时**：`work_item_key` 必须为 `null`，并追加"没有可安全复用的修复：保留证据并交人工确认预期行为"。

## 5. 接入自己的实现

Mock 的边界：改动是夹具里写死的字符串。真实实现要换掉"生成改动 + 提工作项"这一段：

```python
# playbook.py 里的替换点
kb_fixes = kb.fixes_for(component, signature)  # 保留：修复方案仍来自知识库
# ↓ 1. 在隔离工作区真正改文件
patch = await apply_patch(kb_fixes[0], target)  # git apply / 模板渲染
# ↓ 2. 提 ADO 工作项，拿真实键
item = await ado.create_workitem(title=..., fields=...)
out["work_item_key"], out["work_item_url"] = item.key, item.url
out["diff_summary"] = summarize_diff(patch)  # 必须是 diff 的浓缩
```

替换边界：

- `fixed` / `target` / `diff_summary` 是 gate2 与报告的直接输入，**不能省**；
- `fixed=false` 时 `work_item_key` / `work_item_url` 也**必须给 `null`**（不是省略），否则按 mode 校验会判缺字段；
- 真实改代码务必在**隔离工作区**做，不要直接动主干；`risk` 要反映改动面（脚本 < 配置 < 测试用例）；
- 不要在 handler 里做验证——验证是 5a 的活，这里只产出改动。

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
| fix | `default` | 内部组件：fixed=true，采纳 KB 方案 |
| fix | `reroute_driver` | 外部责任：fixed=false，target=external:OS-Driver |
| fix | `kb_miss` | 知识库没方案：走 FALLBACK_PLAN |
| fix | `high_risk` | risk=high，后续闸门会要复核 |


```bash
# 全链路：起消费端 + 发命令 + 等结果
.venv/bin/python demos/04-remediation/demo.py                       # 默认 fix
.venv/bin/python demos/04-remediation/demo.py --json                 # 看完整 output（work_item_url 等）
.venv/bin/python demos/04-remediation/demo.py --scenario rollback    # 另一类修复形态

# 拆成两个终端
.venv/bin/python demos/04-remediation/demo.py --serve
.venv/bin/python demos/04-remediation/demo.py --send
```

实测输出（fix，消费端视角节选）：

```
[15:40:22.937] ① 收消息     rk=ci.cmd.remediation.fix tag=1 redelivered=False 1025B
[15:40:22.945] ⑥ 入参       mode=fix 契约通过（case_id=demo-case-internal）
[15:40:22.945] ⑦ mock       剧本 remediation/fix（scenario=default，3 步）
[15:40:22.948]                 产出：{"fixed": true, "change_type": "script", "target": "ci/scripts/staging_install.sh"}
[15:40:22.950] ⑧ 出参       stage 契约通过（11 个字段，1 条 evidence）
[15:40:22.963] ⑨ 回消息     → ci.result.remediation status=ok 1498B（publisher confirm）
[15:40:22.963] ⑩ ack        tag=1，处理耗时 11ms
[15:40:22.965] 往返         38ms（publish → 消费 → mock → 回消息 → 编排层收到）
    结果: status=ok produced_by=remediation dur=23ms evidence=1 条
```

`--scenario rollback` 走另一类修复形态：`change_type=config`、`target=ci/config/jenkins-agent.yaml`、
`work_item_key=ADO-4822`、`risk=medium`（仍是 `status=ok`，`fixed` 只表达“这次改动做了”）。

## 7. 坑

1. **`fixed=true` 不代表修好了**。这里只是"给出了改动"，是否有效由 `reproduction:verify` 的 `fix_verified` 决定，再由 gate2 裁决。
2. **`rca=driver` 一定要能走到转派分支**。如果上游 triage 把驱动缺陷判成 `environment`，这里就会"修 CI 脚本"，越修越偏——所以 gate1 的 path 校验是必要防线。
3. **输入里的 `kb_fix_refs` 在 Mock 里不参与决策**：剧本自己用 `component + signature` 再查一遍 `fixtures/kb`。真实实现应改成"按编排层给的 refs 取具体方案"，否则编排层记的引用和 agent 用的方案会各说各话。
4. **`change_type` 是封闭枚举**。加新类型（比如 `pipeline`）必须同时改 `stage-contracts.json` 与 UI，否则前端会显示原始值。
