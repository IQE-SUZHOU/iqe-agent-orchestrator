# 10 前端编排驱动执行：契约版本、字段路由与 DAG 编译器（v4）

> 代码基线：`code/` · `feature/jsd_orchestrator` @ `e90465b`（P1 已在工作区落地）
> 前端基线：`web-worktree/web-ui` · `feature/jsd_web_ui`
> **v4 变更（已实现 P1）**：① 版本号改为**系统生成的时间戳** `YYYY.MM.DD.HHMMSS`，人只填变更说明；
> ② 账本落 `common/data/schemas/contract-versions.json`（随镜像、随 `sync-common`，不进 DB）；
> ③ pin 校验已接进 `graph._step`：内容一致放行、只有兼容变更只告警、breaking 即阻断当步。
> **v3 余下部分**（契约发布 HTTP 接口、N8 反向依赖门禁、DAG 编译器）仍在后续批次，见 §9。
> 术语对齐：旧文里的 `MAJOR` = 实现的 `breaking`，`MINOR` = 实现的 `compatible`。
> v2 已定的两条不变：DAG 编译为 steps（不做动态 LangGraph）、`shape: free` 让任意拓扑可发布。

---

## 0. 一页结论

| 项 | 结论 |
|---|---|
| 核心痛点 | 今天双方都只是**软校验**：`graph.py:829` 与 `agents/runtime.py:_check_output` 违反契约只打 warn。agent 删掉 `decision` → 路由条件永不命中 → task 落 `default` 或 `route_unmatched`，错误现场是「路由没中」，不是「契约漂移」，排查成本极高 |
| 解法 | 契约按 `(stage, mode, direction)` 独立版本化；workflow 编译时把**路由用到的字段定义**快照进 `contract_pin`；运行期按 pin 做**硬校验**，不符即 `output_contract_drift` 阻断当步 |
| 为什么自包含 | pin 内联字段快照，运行时不查库、不依赖 agent 回传版本号；agent 新增字段不受影响（只校验 pin 声明的字段） |
| 发布侧 | 契约 diff 自动分级：新增可选字段/放宽 enum = `compatible`（旧 pin 只告警），删字段/改类型/收窄 enum/新增必填 = `breaking`（旧 pin 阻断）；N8 反向依赖门禁在批次 4 |
| 存储 | **零新表、零 DB 依赖**：账本 `data/schemas/contract-versions.json`（13 个 mode 的当前快照 + history），与契约同一份提交，code review 可见 |
| 进度 | **P1 已落地**（契约版本 + pin 硬校验，1 人日）；余下 4 批 ≈ 8 人日；接口 16 个（14 条前端需求 + A5 版本历史 + B9 升级 pin） |
| 不做 | 动态 LangGraph、并行分支、表达式引擎、聊天域 4 个接口、`GET /api/runs/{run_id}` |

---

## 1. 需求与现状差

### 1.1 四条需求 → 四个技术命题

| 需求 | 技术命题 | 落点 |
|---|---|---|
| 按前端编排结果执行 | DAG → 合法可执行 steps，发布即热加载 | `dagc.py` + `workflow_admin.py` |
| 按节点输出字段值动态路由 | 路由从「10 个动词键」改为「字段条件」 | `routes` + `_route_for` + V10 |
| 字段由 agent 输出格式确定 | 字段/类型/enum 全部来自 `modes_detail.output` | A1 下发 `outputs` |
| **输入/输出 JSON 有版本管理，workflow 按版本路由** | mode×direction 版本 + workflow pin + 运行期硬校验 + 发布期反向门禁 | 本文 §2–§3、V11/V12、N8 |

### 1.2 今天为什么挡不住「agent 删字段」

```python
# graph.py:829 —— 编排侧
"""出参软校验：不合契约只告警（Agent 侧已经校验过，这里防的是版本漂移）。"""
except Exception as exc:
    counters.inc("ci_stage_output_violations_total", ...)
    log_with(log, "warn", "stage_output_contract_violation", ...)   # ← 不断链

# agents/runtime.py:271 —— agent 侧
"""出参契约软校验：违反只告警（便于观察 Mock 与契约漂移），不阻断链路。"""
```

后果链：契约删字段 → 两侧都只 warn → `routes` 首匹配失败 → 若写了 `default` 就**静默走错分支**；没写才 block，且错误是 `route_unmatched`。

顺带发现一个真实缺陷：`agents/runtime.py:297` 的入参校验是 `validate_stage_contract(self.stage, "input")`——**没传 mode**，等于只校验 stage 级并集，mode 粒度的收紧完全不生效。**已修**（传了 `mode`）。

### 1.3 v2 → v3 的差异

| v2 | v3 |
|---|---|
| `routes.when.field` 按**当前**契约校验 | 按 step 里 **pin 的版本**校验（编译期固化，运行期自包含） |
| 契约改动靠 N8 扫字段名 | N8 升级为**版本依赖图**：MAJOR 变更拦下所有 pin 旧 major 的 workflow |
| 运行时不做字段硬校验 | pin 字段缺失/类型不符 → 硬阻断 `output_contract_drift` |
| 契约发布接口降级「不做」 | 恢复 `POST /api/agents/contracts/publish`（带 `force`），否则版本管理没有入口 |

---

## 2. 契约版本管理

### 2.1 粒度与编号

- **粒度**：`(stage, mode)` 一条版本线，共 13 条。一条线同时覆盖 input 与 output ——
  指纹是 `{input: {fields, required}, output: {fields, required}}` 的整体，校验也成对进行。
- **编号**：**系统生成**，UTC 时间戳 `YYYY.MM.DD.HHMMSS`（如 `2026.11.30.031104`）。
  - 人不填版本号，只填**变更说明**（`--note`，≥ 4 字，`fix`/`update` 这类占位会被拒）；
  - 同一秒内连续发布自动 +1 秒，严格递增；固定 6 段，字典序 = 时间序；
  - **一次发布共用一个版本号**：同时改了 triage 和 gate1，两条版本线都记这一版，读起来就是「这次发了哪一版」。
- **指纹**：`digest` = 有效字段契约的规范化 JSON（`sort_keys=True, separators=(",",":")`）的 `sha256` 前 12 位。
  「有效字段契约」只含会改变判定的部分：`type`、`enum`、`const`、`items`、`nullable`、`required`；
  `description`、`title`、`default` 不参与 —— 改文档措辞不该逼所有 workflow 升 pin。
- **历史**：每条形如 `{version, digest, level, note, actor, at, spec, history[]}`，`history` 保存旧快照，
  所以「pin 的版本 → 当时的字段定义」永远查得到，不必翻 git。

### 2.2 变更分级（发布时自动 diff 上一版快照）

| 变更 | 级别 | 对旧 pin 的影响 |
|---|---|---|
| 新增可选字段 | `compatible` | 放行 |
| 放宽 enum（加枚举值） | `compatible` | 放行 |
| required 去掉某项 | `compatible` | 放行 |
| 仅改 description / title | **不发版** | 指纹不变，等于没改 |
| 新增 required 字段 | `breaking` | 阻断（上游会缺字段） |
| 删除字段 | `breaking` | **阻断**（引用它的路由永不命中） |
| 改类型（string→number 等） | `breaking` | 阻断（比较语义变了） |
| 收窄 enum（删枚举值） | `breaking` | 阻断（分支变死分支） |
| 可空 → 不可空 | `breaking` | 阻断 |

判定实现：`common/contract_versions.py: classify(prev_spec, cur_spec) -> (level, changes[])`，
`changes` 精确到 `output.decision` / `input.rca` 这一层，带 `kind` 与一句 `detail`，直接可贴进 PR 评论。

### 2.3 存储：账本文件（零新表、零 DB 依赖）

`orchestrator/src/iqe_orchestrator/common/data/schemas/contract-versions.json`（agents 侧由 `make sync-common` 同步）：

```jsonc
{
  "schema": "contract-versions/v1",
  "policy": { "version": "utc-timestamp", "note_required": true,
              "pin": "full-version", "behind": "warn-if-compatible" },
  "updated_at": "2026-11-30T03:11:04.223Z",
  "modes": {
    "reviewer.gate1": {
      "version": "2026.11.30.031104",
      "digest": "0668f3df1eef",
      "level": "initial",
      "note": "初始版本：按 modes_detail 现有 13 个 mode 建立字段契约基线",
      "actor": "bootstrap",
      "at": "2026-11-30T03:11:04.223Z",
      "spec": { "input":  { "fields": { … }, "required": [ … ] },
                "output": { "fields": { … }, "required": [ … ] } },
      "history": [ /* 旧版本快照，供 pin 追溯 */ ]
    }
  }
}
```

为什么先落文件、不进 DB：账本必须和契约在**同一次提交**里，才能 review「改了什么、谁改的、为什么改」；
DB 版留给后续的 HTTP 发布接口（多实例共享历史）。两者用同一个字段对齐：
`config_revisions(kind='contracts').doc.schema_versions[mode].version` 就是这里的 `version`。

```bash
../.venv/bin/python tools/stamp_contracts.py --note "gate1 增加 requested_info 可选字段"   # 发布
../.venv/bin/python tools/stamp_contracts.py --check                                     # CI 门禁
make contract-version NOTE="gate1 增加 requested_info 可选字段"                            # 同上，短一点
```

`--check` 的判据是「当前契约算出的指纹 ≠ 账本指纹」，因此「改了契约却忘了写说明」会在 `make gen-check` 被拦下。

### 2.4 版本生命周期与回滚

```
编辑 stage-contracts.json
  └─ stamp --note "……" ──► 账本追加一版（旧快照进 history，仍可被 pin 引用）
  └─ 回滚 ──► 把契约改回旧内容，再 stamp 一次
              （版本号前进、内容回退：永不复用旧号，避免「同号不同内容」）
```

- 账本只增不改：`history` 是 pin 校验的依据，手改会被 `--check` 的自校验（`digest` 与 `spec` 互算）拦下；
- mode 下线（从 `modes_detail` 删除）也要 stamp 一次，否则 `--check` 报「账本里有、契约里已删」。

### 2.5 本轮已实现（P1，1 人日）

| 文件 | 改动 |
|---|---|
| `common/contract_versions.py`（新） | `now_version/now_stamp/digest/field_map/mode_spec/spec_digest/classify/load_ledger/mode_entry/plan_stamp/write_ledger/pin_for/pin_plan/check_pin/check_output` |
| `common/contracts.py` | `mode_detail()` / `validate_stage_contract()` 增加 `doc=` 参数（发布前拿「未落盘」的契约算指纹） |
| `common/data/schemas/contract-versions.json`（新） | 13 个 mode 的初始基线（`level:"initial"`），约 32 KB |
| `plan.py` | `Step.contract_pin`；`V11`（格式）、`V12`（漂移阻断）；`Plan.to_dict()` 原样带出 pin |
| `plan.schema.json` | `steps[].contract_pin`（`version` 时间戳 + `digest`）；顺带 `maxItems` 12 → 24 对齐 `MAX_PLAN_STEPS` |
| `graph.py` | `_step` 里 `_pin_guard()`：`resolve_verb()` **之前**两层校验（见 §3.2），`drift` 直接 blocked |
| `tools/stamp_contracts.py`（新） | `--note` 发布、`--check` 门禁、`--pin-plan` 给计划钉版本 |
| `Makefile` | `gen-check` 加 `stamp_contracts.py --check`；新增 `make contract-version NOTE="…"` |
| `orchestrator/tests/test_contract_versions.py`（新） | 12 条：时间戳递增、指纹忽略 description、四类分级、note 必填、三轮发布（initial→compatible→breaking）、幂等、pin 往返、V11/V12、出参 missing/type/enum |

新增指标（`/metrics`）：`ci_contract_unpinned_total`、`ci_contract_unversioned_total`、
`ci_contract_minor_behind_total`、`ci_contract_drift_total`、`ci_contract_output_drift_total`。

### 2.6 与 nodes.json 的关系

`nodes.json` 的 `contract.output_check` 现在是 `warn|hard`（triage 是 warn）。**本方案不改它**：pin 校验是独立的一层硬门，与 `output_check` 并行存在——前者只查路由字段（少而关键），后者查全 schema（多而软）。

---

## 3. workflow 的契约 pin

### 3.1 pin 结构（编译期写入，两个字段）

```yaml
- id: g1
  stage: reviewer
  mode: gate1
  timeout_s: 20
  contract_pin:
    version: "2026.11.30.031104"   # 系统生成的时间戳版本
    digest: "0668f3df1eef"         # 当时「有效字段契约」的指纹
  on: { internal: …, external: … }
```

- **pin 只放版本 + 指纹**：字段定义不内联进 YAML（13 个 mode、每步 1–3 个字段，内联会让 YAML 失控）；
  运行期按 `version` 从账本 `contract-versions.json` 取快照 —— 账本随镜像，不查库、不问 agent。
- **一条版本线覆盖 input + output**：指纹是 `{input, output}` 的整体，pin 也就一对值，不必分方向。
- **`pin_plan()` 负责写 pin**：`tools/stamp_contracts.py --pin-plan <yaml>`，或编译器直接调 `contract_versions.pin_plan()`。
- **没有 pin 的步骤不阻断**（三份内置 workflow 目前就是这样），只计数 `ci_contract_unpinned_total`：
  推荐但暂不强制，等 DAG 编译器上线由发布链路自动补齐。

### 3.2 运行时硬校验（两层，防失效的关键）

位置：`graph.py:_step` → `res.status == "ok"` → `_check_output()`（软，查全 schema）→ `_pin_guard()`（硬）→ `resolve_verb()`。

**第一层·契约层（契约文件被改过）** `contract_versions.check_pin()`

| 判定 | 触发条件 | 动作 |
|---|---|---|
| `ok` | pin 版本 == 当前版本，或指纹相同（只改了 description） | 放行 |
| `minor_behind` | pin 落后，但差额里只有 `compatible` 变更 | **告警放行**（`ci_contract_minor_behind_total`） |
| `drift` | 差额里有 `breaking` 变更，或 pin 的版本已查不到 | **阻断**，`blocked_reason` 写明字段与变更类型 |
| `unpinned` / `unversioned` | 步骤没 pin / 该 mode 还没进账本 | 计数放行 |

**第二层·出参层（agent 实现漂了但契约没改）** `contract_versions.check_output()`

```python
for field, spec in pinned_snapshot.output.fields.items():
    缺字段且 pin 时为 required → drift(field, "missing")
    值为 None 且 pin 时不可空  → drift(field, "null")
    类型与 pin 时不符          → drift(field, "type")
    不在 pin 时的 enum 里      → drift(field, "enum")
# agent 新增字段一律不拦：只查 pin 时已声明的字段
```

走 `drift` 时统一落 `terminated=True, status="blocked"`，`blocked_reason` 形如：

```
reviewer:gate1 出参与 pin 契约不符（output_contract_drift）：decision missing: pin 时是必填字段，本次出参没有
```

trace 里另有 `contract_drift` / `stage_output_drift` 事件 —— 排障时一眼分清「契约被改」还是「agent 漂了」。

- **绝不因为 pin 校验失败而回落到 `default` 分支**：回落会把「漂移」演成「走错分支」，那正是要消灭的现象。
- 与 `nodes.json.contract.output_check`（`warn|hard`）并行不冲突：pin 查的是「路由依赖的字段」，少而硬；`output_check` 查的是全 schema，多而软。

### 3.3 pin 新鲜度：运行期已生效，发布期在批次 4

运行期按 §3.2 上表执行（本轮已实现）。发布期门禁（`E-PIN-STALE` / `W-PIN-BEHIND` / `upgrade-pins`）
随 workflow 发布接口一起做：`POST /api/workflows/{key}/publish` 落盘前先跑同一套判定，
避免「发布成功、一跑就 blocked」。在那之前，`stamp_contracts.py --pin-plan --check` 是命令行侧的等价门禁。

### 3.4 升级路径

`POST /api/workflows/{key}/upgrade-pins`：

1. 读当前 published 契约，取每个 step 的 mode/direction 最新版本；
2. 重新展开字段定义 → 与旧 pin 比对：字段还在且类型兼容 → 自动升级；字段消失/类型变了 → 返回 `manual_fix:[{step, field, reason}]`（不自动改 routes，避免猜语义）；
3. 返回 `{changed:[…], manual_fix:[…], recompiled_steps}`，由前端展示 diff 并确认后再 publish。

---

## 4. 路由 DSL

### 4.1 前端模型 → plan 映射（1:1）

| 前端 | plan |
|---|---|
| `branch.field` | `when.field` |
| `branch.op`（`== != > < contains exists`） | `when.op`（补 `>= <= in not_exists`） |
| `branch.value`（字符串） | `when.value`（按 pin 字段类型转换） |
| `branch.fallback` | `default` |
| 边指向后继 | `next` |
| 边指向前驱 | `jump` + `max_loops` |
| 无出边 | `end: true` |

### 4.2 YAML

```yaml
- id: g1
  stage: reviewer
  mode: gate1
  contract_pin: { … §3.1 … }
  routes:
    - when: { field: decision, op: eq, value: internal }
      next: r1
      set_status: routed_internal
    - when: { field: verdict, op: eq, value: needs_info }
      jump: t1
      max_loops: 2
    - default:
        next: e1
```

`routes` 与旧 `on` 互斥（V10 拦截）；`default` 唯一且居末。

### 4.3 求值语义

1. **顺序首匹配**，都不中走 `default`；
2. `field` 只允许点路径 `^[A-Za-z_]\w*(\.\w+)*$`，直接取值，**无 eval、无模板**；
3. 类型转换按 **pin 的字段定义**（不是当前契约），保证「按版本路由」；
4. 字段缺失：`exists` 判 `key in out and out[key] is not None`；其他 op 视为不匹配并记 `route_field_missing`；
5. 无 `default` 且未命中 → `route_unmatched` → blocked，绝不 `cursor+1`；
6. jump 预算 key = `{step_id}:{route_index}`，不同回边不共享。

### 4.4 运算符

| op | 适用 | 备注 |
|---|---|---|
| `eq` / `ne` | 全部 | 布尔接受 `"true"/"false"` |
| `gt` / `ge` / `lt` / `le` | number | `confidence`、`attempts` |
| `in` / `not_in` | enum/string | `value` 为数组 |
| `contains` | string/array | `notes`、`failing_tests` |
| `exists` / `not_exists` | 全部 | null 视为不存在 |

前端 `BranchOp` 需补 4 个；后端同时接受 `== != > <` 符号别名（旧草稿不失效）。

### 4.5 与旧 `on` 共存

三份内置 workflow 保持 `on + verbs + shape: strict`，零改动；前端发布的一律 `shape: free + routes + contract_pin`；同一 step 两者并存 → `E-ROUTE-DUAL`。

---

## 5. 执行语义（free）

| 约束 | 规则 | 违反码 |
|---|---|---|
| 单入口 | 入度 0 唯一，且为 `triage.classify` 或 trigger 首节点 | `E-MULTI-ENTRY` |
| 条件互斥 | 一个 branch 只能一条出线 | `E-BRANCH-FANOUT` |
| 禁并行 | 一次只跑一个 step，多出边是「选一条」 | 结构保证 |
| 扇入 | 允许，OR join（分支互斥下只有一条路径到达） | — |
| 环 | 只能编译成显式 `jump`，目标必须是祖先 | `E-CYCLE` |
| 非终点必覆盖 | 除 reporting / `end` 外，出边全被 routes 覆盖或写 `default` | `E-DEAD-END` |
| 触发节点 | `monitor.scan` 编译为顶层 `trigger`，不进 steps | `E-TRIGGER-MISPLACED` |

终止：`end` → `set_status or 当前 status`；走完 → `closed`；未命中/回炉超限/drift → `blocked`。free 下 reporting 不在末尾只给 `W-REPORT-NOT-LAST`。

运行时事件：`route_taken`、`route_unmatched`、`route_field_missing`、`route_type_mismatch`、`contract_drift`。

---

## 6. 校验矩阵与错误码

| 规则 | 内容 | strict | free |
|---|---|---|---|
| V0 | plan schema | 硬 | 硬 |
| V1 | 1 ≤ steps ≤ `max_plan_steps` | 硬 | 硬 |
| V2 | monitor 不进 steps | 硬 | 硬 |
| V3 | stage/mode ∈ 契约 | 硬 | 硬 |
| V4 | 主线形状 | 硬 | warning |
| V5 | next 前向 / jump 回退 | 硬 | 硬 |
| V6 | max_loops 上限 | 硬 | 硬 |
| V7 | step id | 硬 | 硬 |
| V8 | 防注入（含 `when.value`） | 硬 | 硬 |
| V9 | 闸门闭合 | 硬 | warning |
| V10 | routes 结构/字段/类型/覆盖 | 硬 | 硬 |
| **V11** | **contract_pin 结构 + 版本格式**（时间戳 + 12 位指纹） | 已实现（硬） | 硬 |
| **V12** | **pin 新鲜度**（`breaking` 落后 = 硬 / `compatible` 落后 = warning / 版本查不到 = 硬） | 已实现（硬） | 硬 |

错误码（新增）：

| code | 触发 |
|---|---|
| `E-ROUTE-DUAL` / `E-ROUTE-EMPTY` / `E-ROUTE-TARGET` | 见 v2 |
| `E-ROUTE-FIELD-UNKNOWN` | `field` 不在 **pin.fields**（而不是当前契约） |
| `E-ROUTE-TYPE` / `E-ROUTE-ENUM` / `E-ROUTE-OP` / `E-ROUTE-DEFAULT` / `E-ROUTE-BACKWARD` | 见 v2 |
| `E-PIN-MISSING` / `E-PIN-SHAPE` | free 下 step 没有 pin / pin 结构非法 |
| `E-PIN-STALE` / `E-PIN-UNKNOWN` | MAJOR 落后 / 版本已不存在 |
| `W-PIN-BEHIND` | MINOR 落后 |
| `E-CONTRACT-BREAKING` | 契约发布会打断已 pin 的 workflow（N8） |
| `W-CONTRACT-GAP` | pin 字段不在新契约但该 workflow 未被引用（提示清理） |
| `E-MULTI-ENTRY` / `E-CYCLE` / `E-DEAD-END` / `E-BRANCH-FANOUT` / `E-TRIGGER-MISPLACED` | 图结构 |

### N8：契约发布的反向依赖门禁

```
publish(contracts):
  1. diff 每个 mode/direction → 得到 {mode, direction, from, to, level}
  2. 若存在 MAJOR：
     dependency = 扫 config_revisions(kind='workflow', status='published')
       .steps[].contract_pin.output.mode_key == mode
       .steps[].contract_pin.output.version 的主版本 < to 的主版本
     若 dependency 非空 且 not force → 422 {"code":"E-CONTRACT-BREAKING","blocked_by":[…],"hint":"升级 pin 或 force"}
     若 force → 写 published，同时把 dependency 中的 workflow 标 stale
  3. 发布后：reload_contracts() + 物化 + 通知（dev/staging）
```

`force` 的语义要在文档与 UI 上写死：**只给紧急止血用，被标 stale 的 workflow 无法 run**。

---

## 7. DAG 编译器（新增 `dagc.py`）

### 7.1 线格式

```jsonc
{
  "key": "my_flow", "title": "我的流水线", "shape": "free",
  "trigger": { "signal": "error", "job_pattern": ".*", "lookback": "24h" },
  "nodes": [
    { "id": "n1", "mode_key": "triage.classify", "x": 80, "y": 200 },
    { "id": "g1", "mode_key": "reviewer.gate1", "x": 600, "y": 180,
      "branches": [
        { "id": "b1", "field": "decision", "op": "==", "value": "internal" },
        { "id": "b2", "op": "exists", "fallback": true }
      ] }
  ],
  "edges": [
    { "id": "e1", "from": "n1", "branch": "b0", "to": "g1" },
    { "id": "e2", "from": "g1", "branch": "b1", "to": "r1" },
    { "id": "e3", "from": "g1", "branch": "b2", "to": "e1n" }
  ]
}
```

### 7.2 编译九步

1. **拆触发**：`monitor.scan` → `trigger`，位置非法报 `E-TRIGGER-MISPLACED`；
2. **定序**：Kahn（忽略回边），多入口/隐式环报错；
3. **节点 → step**：`mode_key` 校验 ∈ nodes.json 且 enabled；
4. **取 pin**：查当前 published 契约的 `schema_versions[mode].output/input`，抽出 routes 引用字段的定义（`$ref` 展开）→ 写 `contract_pin`；
5. **分支 → routes**：按 branch 顺序，`fallback` → `default`；
6. **边 → 目标**：后向 → `next`，回边 → `jump + max_loops`；
7. **收尾**：无出边 → `end`；reporting 非末 → warning；
8. **过闸**：构造临时 plan（`shape:free`）跑 V0–V12，issue 归一化 `{code, node, edge, msg}`；
9. **落盘**：publish 时才写 YAML（validate 不落盘）。

### 7.3 反编译

`GET /api/workflows/{key}` 由 steps 反推 `dag`：`routes[i] → branches`、`next/jump → edges`、`default → fallback`、`contract_pin` 原样带出（供前端显示「按 v2.0 发布」）。往返必须无损（§13.3）。

---

## 8. 接口规划

### A 契约域（7 个）

| # | 接口 | 优先级 | 要点 |
|---|---|---|---|
| A1 | `GET /api/agents/contracts` | P0 | 13 mode + `outputs:[{name,type,enum,nullable,required}]` + **每条 `schema_versions`** + `path_matrix` |
| A2 | `GET /api/agents/contracts/{mode_key}/{direction}?version=` | P1 | 默认当前 published；指定 version 取历史；带 `ETag: sha256` |
| A3 | `POST /api/agents/contracts/validate` | P1 | JSON Schema 自检 + 禁止收窄 required + V8 黑名单 + **diff 分级 + 受影响 workflow 预览**（不落库） |
| A4 | `PUT /api/agents/contracts/{mode_key}/{direction}` | P2 | 写 `config_revisions(kind='contracts', status='draft')`，`If-Match` 乐观锁 |
| A5 | `GET /api/agents/contracts/{mode_key}/{direction}/versions` | P1 | 历史版本列表（`version/sha256/updated_at/actor/level`），来自 `config_history()` |
| A6 | `POST /api/agents/contracts/publish` | P2 | 校验 → diff → N8 反向依赖 → 写 PG → 物化 → `reload_contracts()`；支持 `force` |
| A7 | `GET /api/agents/contracts/export` | P2 | 契约包下载（zip/json，含 `schema_versions`） |

> A6 的边界必须写在文档与代码注释里：它只让**编排侧**生效；agent 侧契约在镜像里（`make sync-common` 字节门禁），所以生产必须「改仓库 → 发镜像」；A6 仅用于 dev/staging 与应急。

### B 编排域（9 个）

| # | 接口 | 优先级 | 要点 |
|---|---|---|---|
| B1 | `GET /api/workflows/modes` | P0 | 13 节点 + `role(trigger/step)` + `outputs`（含 `schema_version`）+ `limits` |
| B2 | `GET /api/workflows/drafts/{key}` | P0 | 草稿取 `config_revisions(kind='workflow', status='draft')` |
| B3 | `PUT /api/workflows/drafts/{key}` | P0 | `If-Match` 乐观锁；只存 DAG |
| B4 | `DELETE /api/workflows/drafts/{key}` | P1 | 软删 `retired` |
| B5 | `POST /api/workflows/validate` | P1 | `compile_dag()` + V0–V12 → `{ok, steps, issues, warnings, pin_summary}` |
| B6 | `POST /api/workflows/publish` | P1 | 编译 → 校验 → 写 YAML（`shape:free` + pin）→ `load_registry()` → `upsert/prune` → PG |
| B7 | `GET /api/workflows/{key}` | P1 | steps + 反编译 dag + `validation` + `stale` + `pin_summary`（须在 `/modes` 之后注册） |
| B8 | `POST /api/workflows/{key}/run` | P2 | `workflow_key` 透传；`stale` 一律 409 |
| B9 | `POST /api/workflows/{key}/upgrade-pins` | P2 | 升级 pin + 重新编译，返回 `changed/manual_fix` |

`GET /api/runs/{run_id}` 不做（`tasks/{task_id}/trace` + `/plan` 已覆盖）。

### D 系统域（1 个）

| # | 接口 | 优先级 | 要点 |
|---|---|---|---|
| D1 | `PUT /api/config` | P2 | 白名单；不可热更项 409 `config_not_hot_reloadable` |

统计：原 19 条需求中聊天 4 条移出（15 条），其中 14 条落地（A1–A6 中 6 条、B1–B8 8 条、D1 1 条、A7 1 条）、1 条不做（runs）；版本管理另增 **A5** 与 **B9**。

---

## 9. 数据模型

| 项 | 方案 | 迁移 |
|---|---|---|
| 契约版本 | `config_revisions(kind='contracts')` doc 内 `schema_versions`，历史靠 `config_history()` | **无** |
| workflow 草稿/发布 | `config_revisions(kind='workflow')` | **无** |
| pin | 内联在 workflow 的 `steps[].contract_pin`（YAML + doc 双份，同源） | **无** |
| stale 标记 | workflow doc 顶层 `stale: {since, reason, contract_version}` | **无** |

版本号生成复用 `hotreload._bump()`（`YYYY-MM-DD.N`）；mode 级 `MAJOR.MINOR` 由 diff 计算，不用 `_bump`。

---

## 10. 改造清单（文件级）

| 文件 | 改动 | 批 |
|---|---|---|
| `common/contracts.py` | `schema_versions()`、`mode_schema_version()`、`resolve_mode_schema()`（展开 `$ref`）、`diff_mode_schema()`、`resolve_field_spec()` | 1/3 |
| `tools/gen_modes_detail.py` | 生成 `x-input-version/x-output-version` 与顶层 `schema_versions`；装载期一致性断言 | 3 |
| `plan.py` | `Step.routes` + `Step.contract_pin`；V10/V11/V12；`shape` 分支（V4/V9 降级） | 1 |
| `graph.py` | `_route_for(raw, verb, output)` 条件求值；**pin 硬校验**；jump 预算 key 改 `step:route_index`；5 个新事件 | 1 |
| `agents/src/iqe_agents/runtime.py` | 顺手修 `_validate_input` 未传 mode（`:297`） | 1 |
| `common/data/schemas/plan.schema.json` | `steps.routes`、`steps.contract_pin`、顶层 `shape`、`maxItems 12→24` | 1 |
| `dagc.py`（新） | `compile_dag()` / `decompile_steps()`；写 pin；错误码 | 2 |
| `workflow_admin.py`（新） | 草稿 + `workflow_publish()` + `upgrade_pins()` + stale | 2/5 |
| `app.py` | A1–A7、B1–B9、D1（全部在 `mount_web_ui` 之前） | 2–5 |
| `common/config.py` + `paths.py` | `WORKFLOWS_WRITE_DIR`（默认 `<PLANS_DIR>/workflows`）+ 启动 seed | 4 |
| `docs/api/*` | 新接口登记 + `make api-audit-update` | 各批 |

**不改**：`nodes.json`（13 节点够用）、`hotreload.publish`（继续只管 nodes）、三份内置 workflow、envelope 协议（不往 payload 塞版本，避免 agent 入参严格校验误拒）。

---

## 11. 排期（≈9 人日）

| 批 | 内容 | 人日 | 验收 |
|---|---|---|---|
| **1a 契约版本 + pin（已完成）** | `contract_versions.py`、账本、`stamp_contracts.py`、`Step.contract_pin`、V11/V12、`_pin_guard` 两层校验、`runtime.py` 修 mode | 1 | ✅ 12 条单测；`make gen-check` 含契约账本门禁 |
| **1b 执行路由** | `routes`、V10、`_route_for` 求值 | 1.5 | 手写 `my_flow.yaml`：`fixed==true`、`confidence>=0.8`、`ticket_status in […]` 各跑一条 task；删掉 `decision` 后 task 在 gate1 处 `output_contract_drift` |
| **2 编译器 + 草稿** | `dagc.py`（写 pin）+ B5 + B1 + B2/B3/B4 | 1.5 | `s2_full` 往返等价；12 条非法图命中预期码 |
| **3 契约版本** | `schema_versions` + diff 分级 + A1/A2/A3/A5 + 生成脚本 | 2 | gate1.output 加可选字段 → MINOR；删 `decision` → MAJOR 且列出受影响 workflow |
| **4 发布** | `WORKFLOWS_WRITE_DIR` + B6/B7 + A6/N8 + stale | 2 | 发布即生效、重启仍在；force 后受影响 workflow 变 stale 且 run 被拒 |
| **5 触发 + 运维** | B8 + B9 + D1 + A4/A7 | 1 | 指定 workflow 起 task；`upgrade-pins` 自动升字段仍在的、人工列出要改的 |

---

## 12. 决策与风险

| # | 决策 | 推荐 | 代价 |
|---|---|---|---|
| D1 | 图形态 | 仍是「5 内核 + 注册表解释」，DAG 只编译成 steps | 画布与运行时图非一一对应 |
| D2 | 路由表达力 | 结构化条件，不做表达式引擎 | 复杂条件拆多条 |
| D3 | pin 粒度 | 完整版本（`2.0`），不自动跟随 MAJOR；MINOR 允许落后并 warning | 契约升级后需主动升级 pin |
| D4 | 硬校验范围 | 只校验 pin 字段，不校验全 schema | 非路由字段漂移仍只 warn（可接受） |
| D5 | 发布目录 | `WORKFLOWS_WRITE_DIR` + 启动 seed | emptyDir 下 Pod 重建回基线 |
| D6 | 鉴权 | 写接口 `IQE_ADMIN_TOKEN`，默认空 = 127.0.0.1 | — |

风险：

| 风险 | 影响 | 缓解 |
|---|---|---|
| agent 镜像与编排侧契约不同步 | 运行期 `output_contract_drift` 频发 | A6 只用于 dev；生产同镜像发布；`/api/config` 显示当前契约版本与指纹 |
| force 发布后大量 workflow stale | 无法 run | `blocked_by` 清单必须在 UI 二次确认；提供批量 `upgrade-pins` |
| 手改 YAML 的 pin 指向账本里没有的版本 | 运行期一跑就 blocked | 账本 `history` 保全集 + V12 fail-closed；`--pin-plan --check` 提前发现 |
| 契约改了却忘了写说明 | 版本停在旧号、pin 判定失真 | `--check` 比对指纹，CI（`make gen-check`）退出 1 |
| 历史版本体积（每版整份 doc） | 列表接口变慢 | 列表只读 `schema_versions`；详情按需；`config_history` 已 limit |
| `plan.schema.json` `maxItems: 12` vs 配置 24 | 13 步以上被拒 | **已改 24** |
| 扇入 + loop 重复执行 | 状态重复 | jump 已作废目标之后的 `completed/outputs` |

---

## 13. 验收

1. **路由三态**：布尔 / 数值 / 枚举集合各一例，`route_taken` 的 `field/op/value/actual/pin_version` 正确。
2. **可空字段**：`is_regression: null` 不命中 `eq true/false`，落 `default`（pin `nullable: true`）。
3. **删字段硬阻断**：把 `reviewer.gate1.output.decision` 从契约删掉（force）→ 旧 pin 的 `s2_full` 在 gate1 后 `output_contract_drift`，`blocked_reason` 含字段名与 pin 版本；**不得**走 `default`。
4. **往返等价**：`s2_full.yaml` → DAG → 编译 → steps 与原文深度相等（忽略 `id/timeout_s`）。
5. **非法图 14 例**：多入口、隐式环、branch 两条出线、field 不在 pin、bool 用 `>`、enum 越界、缺 default、next 回指、jump 前指、monitor 居中、超 24 步、`on`+`routes` 并存、缺 pin、pin MAJOR 落后 —— 全部预期码。
6. **发布闭环**：publish → 列表立现 → 重启仍在；N8 拦住 MAJOR；force 后 workflow `stale=true` 且 run 409。
7. **版本历史**：同一 mode 连续 3 次发布，`/versions` 返回 3 条且 sha 与当前 doc 一致；回滚发布生成更大版本号而非复用旧号。
8. **门禁**：`make api-audit` 待办 0；`pytest -m "unit or contract"` 全绿；`make selfcheck` 断言不降。

---

## 14. 画布接管执行的落地（2026-12 批次：发布 → 版本钉住 → 引擎路由 → 大屏联动）

本节是 §0「一页结论」里画布链路（而非 v4 契约批次）的**已实现**记录：画布草稿从「只能保存回显」变成「真正接管执行」。
契约 pin / V4 设计规则那一摊（§2–§3）仍在原批次计划里，与本节互不阻塞。

### 14.1 一条链

```
画布草稿（UI 形状：branches{field,op,value,fallback} + edges{from,branch,to,kind?}）
  │  PUT /api/workflows/drafts/{key}          ← validate_draft（jump 边不参与成环检测）
  ▼
POST /api/workflows/drafts/{key}/publish
  │  canvas_from_draft：UI 形状 → 编译形状（边路由折进 branch：jump→jump_to，否则→to；无出线→end；
  │  _coerce_value 还原 JSON 类型）→ compile_canvas(canvas_exempt=True)：V0–V12 全跑，只豁免 V4/V9
  ▼
workflow_revisions 新行（steps + branch_map + canvas 原文）→ workflow_publish 立即 active
  │  版本名 `v{YYYYMMDD-HHMMSS}-{version}`，同名旧 active 自动 retired
  ▼
TaskEngine：_resolve_plan 优先级 plan_pinned > 画布 active > registry YAML > LLM/内置
  │  start_task / 重放都重新钉「当下 active」版本；task.progress 带 workflow_version
  ▼
_step 执行 branch_map（pick_branch 声明序，fallback 兜底）→ route_from_branch（jump_to > end > to）
  │  复用原 _advance 的 jump/loop/失效机制；回炉耗尽 → blocked「{key} 回炉超过 {n} 轮」；
  │  分支没命中 → blocked「画布分支没有命中 step=…」（不回退内置，D3）
  ▼
大屏 snapshot.workflow 帧：active 版本 + 每节点近 24h done/blocked/late/inflight → 3D/2D 画布面板
```

### 14.2 已定的四个口径（用户确认）

| # | 决策 | 落地 |
|---|---|---|
| D1 | 接管开关默认开 | `CI_CANVAS_TAKEOVER`（默认 true）；没发布过版本前行为与旧链路完全一致；关掉开关即整链回落（安全阀） |
| D2 | 发布即生效 | publish 内部直接 `workflow_publish`，无「草稿→待审」中间态；回滚/撤下走版本抽屉 |
| D3 | 分支没命中 = blocked | 不做 DLQ、不做内置兜底；`blocked_reason` 带 step 与动词，人工重放 |
| D4 | 重放重新钉版本 | replay 与新建任务一样吃「当下 active」；进行中的任务始终跑自己钉住的那版 |

### 14.3 校验口径为什么豁免 V4/V9

- V4（`on` 表设计形状）与 V9（gate 双分支闭合等 on 表闭合规则）吃的是 **YAML `on:` 语义**；画布编译产物的路由活在 **branch_map** 里，`on` 表只是 steps 兼容投影，逐字照它校验必炸（同一 verb 两条出线的覆盖歧义）。
- 豁免只发生在 `canvas_exempt=True`（publish 与画布计划运行期 `_validate_plan` 同一口径）；**V5（next 前进/jump 后退/max_loops/set_status 枚举）与 V6 不豁免**。
- 画布自己的结构闸门在 `validate_canvas`：恰好一个 `reporting.subtask` 终态、终态无前进出线、唯一入口、全可达、`when.field` 在可路由白名单（`fields_of(mode,"output")` + `__verb`）——环检测天然不吃 jump 边（回炉线合法）。

### 14.4 接口与数据面

- `POST /api/workflows/drafts/{key}/publish`（422 逐条违规 `{ok,errors:[{path,message}]}`，画布违规带 `$.canvas` 前缀、计划违规 `$.plan`）
- `GET /api/workflows/versions` / `POST /api/workflows/versions/{v}/activate`（回滚）/ `POST /api/workflows/deactivate`（撤下接管）/ `GET /api/workflows/active`（takeover 开关 + 生效版本）
- `plan.schema.json` 的 `source` 枚举加 `canvas`；`task.progress` 新增 `workflow_version`；`graph.TaskState` 新增 `plan_branches`/`workflow_version`（已进 nodes.json state 段，`make gen-check` 把关）
- `snapshot` 帧新增 `workflow` 段（null=无生效画布）：`{version,title,sha,published_at,takeover,running_tasks,nodes[{id,mode,x,y,done24,blocked24,late24,inflight,avg_ms}],edges[{from,to,kind}]}`，见 [13 篇 §快照帧](13-3D大屏后端接口实现与差异裁决.md)

### 14.5 UI 联动

- **WorkflowPage**：工具条「发布」（确认弹窗，脏则先存草稿）+「版本」抽屉（列表/设生效/撤下）+ 生效版本徽标；422 违规逐条进 toast。
- **大屏**：复用既有 WS `snapshot` 帧，不新增轮询。3D（bigscreen3d）右栏「编排画布」SVG 缩略：节点按画布 x/y 摆放，着色 idle 灰 / done 绿 / 在途青 / 卡点红 + `✓n ✕n ▶n` 徽标，jump 边橙色虚线，水印 `vN · 生效 · 在途任务数`；2D 驾驶舱同款面板（`snapshot.workflow` 直读）。

### 14.6 测试矩阵（本批新增）

| 层 | 文件 | 覆盖 |
|---|---|---|
| 纯函数 | `tests/test_workflow_runtime.py`（38） | `_match_when`/`pick_branch`/`route_from_branch` 三态、fallback、优先级 |
| API | `orchestrator/tests/test_workflows_publish.py`（10） | 发布/版本名/双闸门 422/jump 边豁免/回滚/撤下/无库 503 |
| 引擎 | `orchestrator/tests/test_graph_canvas.py`（6） | 前进路由动词、回炉 jump+预算耗尽、分支未命中 blocked、跨发布版本钉住、开关关回落、无 active 回落 |
| 大屏 | `orchestrator/tests/test_bigscreen_workflow.py`（4） | workflow 帧形状/短 mode 兜底/null 空态/缓存与 force |

---

## 附录 A：需求映射

| # | 前端接口 | 处置 |
|---|---|---|
| 1、16–18 | 聊天 4 条 | **本轮不做** |
| 2 | `GET /api/agents/contracts` | A1（含版本） |
| 3 | `GET /api/workflows/modes` | B1（含 `outputs.schema_version`） |
| 4、5、8 | 草稿 GET/PUT/DELETE | B2/B3/B4 |
| 6 | `PUT /api/agents/contracts/{mode}/{direction}` | A4 |
| 7 | `POST /api/agents/contracts/validate` | A3（含 diff + 影响面） |
| 9 | `POST /api/workflows/validate` | B5 |
| 10 | `POST /api/workflows/publish` | B6 |
| 11 | `GET /api/workflows/{key}` | B7 |
| 12 | `POST /api/workflows/{key}/run` | B8 |
| 13 | `GET /api/runs/{run_id}` | **不做** |
| 14 | `GET /api/agents/contracts/export` | A7 |
| 15 | `POST /api/agents/contracts/publish` | A6（v3 恢复，dev/staging 限定） |
| 19 | `PUT /api/config` | D1 |
| 新增（版本管理） | — | A5 版本历史、B9 升级 pin |

## 附录 B：13 mode 可路由字段（pin 建议）

| mode | 字段（类型/约束） |
|---|---|
| `triage.classify` | `path`(enum internal/external/none)、`confidence`(0–1)、`component`、`os_stage`、`duplicate_of` |
| `reviewer.gate1/2/3` | `decision`(internal/external/none)、`verdict`(approve/rework/needs_info/reject)、`reason_code`(11 值) |
| `remediation.fix` | `fixed`(bool)、`change_type`、`risk`(low/medium/high) |
| `reproduction.evidence/verify` | `reproducible`($ref enum)、`fix_verified`(bool\|null)、`attempts`、`failing_tests` |
| `regression.check/bisect` | `is_regression`(bool\|null)、`bisected`(bool)、`guilty_patch` |
| `ticketing.create` | `ticket_status`(created/drafted/linked_duplicate/failed)、`priority`(P0–P3) |
| `reporting.subtask` | 无业务分支字段 |
| `monitor.scan` | 触发器，不进 steps |

## 附录 C：变更分级算法

```python
def diff_mode_schema(old: dict, new: dict) -> dict:
    changes, level = [], "MINOR"
    o_props, n_props = old.get("properties", {}), new.get("properties", {})
    for f in o_props.keys() - n_props.keys():
        changes.append({"path": f"properties/{f}", "kind": "removed"}); level = "MAJOR"
    for f in n_props.keys() - o_props.keys():
        kind = "required_added" if f in (new.get("required") or []) else "optional_added"
        changes.append({"path": f"properties/{f}", "kind": kind})
        if kind == "required_added": level = "MAJOR"
    for f in o_props.keys() & n_props.keys():
        a, b = o_props[f], n_props[f]
        if a.get("type") != b.get("type") and not _both_nullable_same(a, b):
            changes.append({"path": f"properties/{f}/type"}); level = "MAJOR"
        if set(b.get("enum") or []) < set(a.get("enum") or []):
            changes.append({"path": f"properties/{f}/enum", "kind": "narrowed"}); level = "MAJOR"
    if old.get("required") and set(new.get("required") or []) > set(old["required"]):
        level = "MAJOR"
    return {"level": level, "changes": changes,
            "sha256": sha12(new), "version": bump(old_version, level)}
```

（`bump`：MINOR → `x.(y+1)`；MAJOR → `(x+1).0`。）
