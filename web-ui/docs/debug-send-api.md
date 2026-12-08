# 模拟投递接口契约（「点我试试」页）

> **状态（2026-12-07 更新，payload 两段式 v3 批次）：校验语义已换**——422 只剩硬类
> （mode 归属 / 契约文档不可用），业务 input 字段**按需填写**：偏差照投，200 回执带
> `advisory_warnings`（本机 `validateMockInput` 同步改为只出 warn）。
> 历史实现口径（2026-12-02「先契约校验、不通过 422 不投」）见 §1 与 `docs/api/CHANGELOG.md` 的 B12。
> 前端 `DebugPage.vue`：点模式行 → 编输入 → 真投 → 看回执；advisory 在回执卡里标黄。实测
> `POST /api/dev/agents/monitor/send`（mode=scan + 缺 `scan_id` 的输入）→ `status=ok · evidence_rows=1 ·
> advisory_warnings=[…"'scan_id' is a required property"]`。

## 1. 为什么需要它（实测依据，2026-11-30）

现存的 `POST /api/ops/inject` 不能当发送通道用：它的 `payload.input` 由后端写死
（`source/job/signal/rca/key_frames…`），既不能由调用方指定，也不满足各模式的 `required_input`。
在运行中的本机后端上实测两条「最接近正常发送」的调用（`kind=duplicate_command, publish_times=1`）：

| 调用 | 返回 |
| --- | --- |
| `stage=monitor mode=monitor.scan` | `evidence_rows: 0`、`dlq_rows: 1` |
| `stage=triage mode=triage.classify` | `evidence_rows: 0`、`dlq_rows: 1` |

DLQ 原因原文：

```text
contract_violation: 'scan' was expected
Failed validating 'const' in schema['properties']['mode']: {'const': 'scan'}
On instance['mode']: 'monitor.scan'
```

两个坑，接口设计必须避开（v3 后第 2 条的含义变了，标注在括号里）：

1. `payload.mode` 要的是**模式短名**（`scan` / `classify` / `gate1`），不是 `monitor.scan`；
   `make_command(...)` 的 `action` 与 `payload["mode"]` 都吃短名（见 `app.py: api_inject`）。这条不变，且仍是硬类。
2. ~~`payload.input` 必须满足该模式的 `required_input`，否则 agent 侧直接 nack 进 DLQ~~——
   **v3 起业务字段（agent 区）按需填写**：缺 hint 必填只产生 advisory（照投照处理）；
   能让消息进 DLQ 的只剩硬类：mode 归属、input 非对象、`orchestrator.task_id` 与信封不一致。

`/api/ops/inject` 的定位是「故意发坏消息，演练 DLQ 与幂等」，保持不变；本接口是「发一条你指定的
模拟数据，看 agent 接不接、接了产出什么」。两者职责分开，互不影响现有回归测试。

## 2. 接口

### `POST /api/dev/agents/{stage}/send`

- `stage` ∈ 8 个 stage：`monitor triage reviewer remediation reproduction regression ticketing reporting`
  （与 `scripts/run_local.sh` 的 stage 列表、`common/contracts.py: MODE_AUTHORITY` 对齐）。
- 请求：

```jsonc
{
  "mode": "scan",                      // 模式短名；全名 monitor.scan 会被拒收（硬类 → 422）
  "input": { "scan_id": "scan-9f2c1a", "lookback": "24h" },  // 扁平业务字段即可（服务端自动包两段式）；
                                       // 也可直接给 {orchestrator:{…}, agent:{…}}——orchestrator 故意写错
                                       // 就能演练 agent 硬拒收（DLQ reason=orchestrator_task_mismatch）
  "case_id": "mock-case-9f2c1a",      // 可省略，后端生成（建议 mock- 前缀，台账里好认）
  "scenario": "default",              // 可省略
  "skip_validation": false            // true = 跳过 advisory 业务对照（硬类不受豁免）
}
```

- 行为（顺序很重要，`v2.0.0` 批次口径）：
  1. **硬校验**：`is_valid_mode(stage, mode)` + 契约文档可用性。**不过就 422 返回，不投消息**
     （避免往 DLQ 灌垃圾）；业务字段形状**不在这一层拦**。
  2. advisory 对照：用 `common.contracts.agent_input_schema(stage, mode)` 比业务区，
     产出 `advisory_warnings`（`skip_validation=true` 时跳过）。
  3. `make_command(stage=stage, action=mode, task_id=..., run_id=..., step_id="s1", attempt=1,
     payload={"mode": mode, "input": input}, mode=mode, scenario_hint=scenario)`——
     `input` 在这里被自动包成 `{orchestrator:{task_id…}, agent:{…}}`（显式两段式则原样透传）；
     并设 `env["idempotency_key"] = f"{task_id}:{step_id}:{attempt}"`（与 `api_inject` 同款）；
  4. `RT.gw.send_probe(env)` 一次并等回程（被拒收时不会等满）；重复投请继续用 `/api/ops/inject` 的 `duplicate_command`；
  5. 回读该 task 的结果并返回（`output` 已是拆包后的**扁平业务区**）。
- 响应 200：

```jsonc
{
  "task_id": "mock-case-9f2c1a",
  "idempotency_key": "mock-case-9f2c1a:s1:1",
  "stage": "monitor",
  "mode": "scan",
  "published": 1,
  "evidence_rows": 3,          // > 0 = agent 真的处理了
  "dlq_rows": 0,               // > 0 = 被 agent 硬拒收进 DLQ（只剩硬类能到这）
  "dlq_reason": null,          // 拒收原因原文（dlq.reason）
  "advisory_warnings": [       // v3：业务区与 hint 契约的偏差；照投，只回显
    {"path": "input", "message": "'scan_id' is a required property"}
  ],
  "stage_runs": [ { "stage": "monitor", "mode": "scan", "status": "done", "detail": null } ]
}
```

- 错误：
  - `422`（硬类）：mode 不属于该 stage，或契约文档不可用 → `{"detail": "硬校验未通过，未投递", "contract_errors": [{"path","message"}]}`；
  - `404`：stage 不存在；
  - 与前端约定：前端用 `ApiError.status === 404` 判定「接口未接入」，用 `400/422` 显示「服务端拒绝」；
    `advisory_warnings` 不是错误，回执卡里标黄展示。

### 落点建议

- 加在 `orchestrator/src/iqe_orchestrator/app.py`，紧跟 `api_inject`；请求模型 `MockSendRequest(BaseModel)`。
- 复用现成件：`common/envelope.make_command`、`BusGateway.publish_command_only`、
  `db.evidence(case_id)`、`db.trace(case_id)`、`dlq` 表按 `idempotency_key` 查原因。
- 不设开关（本机默认就能用）：这套系统本身就是 mock SUT；投出去的数据建议统一 `mock-` 前缀的
  `case_id`，方便台账过滤与批量清理。
- 别把它接进 `PlanResolver` 或任何自动流程：它只由页面点击触发。

## 3. 前端已经做了什么（接口缺失期也能用）

| 能力 | 位置 | 数据来源（诚实标注） |
| --- | --- | --- |
| 8 个 agent / 12 个模式列表 | `DebugPage.vue` ← `GET /api/agents/contracts` | 后端真接口；后端没起时退回 `src/data/agent-contracts.ts` 本地样例，界面写「本地兜底样例」 |
| 模拟输入生成 | `src/utils/mockGen.ts: generateMockInput()` | **本机按 `fields.input` 推导**：`const → enum[0] → 名字提示 → 类型默认`；不是后端样本 |
| 本机预校验 | `src/utils/mockGen.ts: validateMockInput()` | 必填 / 类型 / 枚举 / 可空 / const 固定值 / 「契约里没有的字段」——v3 起**全部只出 warn**，与后端 `advisory_warnings` 同一口径，不再本机拦截发送 |
| 请求预览 + curl | `DebugPage.vue` | 本机生成，可复制后手动投 |
| 发送历史 | `localStorage["iqe.debug.history.v1"]`（12 条） | 界面写明「本机记录，不是服务端台账」 |
| 唯一能真跑的动作 | 折叠块「走现有 `/api/ops/inject`」 | 真投，但已知会被拒（本文 §1 的实测就是它做出来的） |

## 4. 接口就绪后的验收

1. `orchestrator/tools/api_contract_check.py` 有断言（`make ui-check` 覆盖）：非法 `mode` 回 422；
   缺 hint 必填回 **200 且 `advisory_warnings` 点名缺哪个字段**；200 回执键含 `task_id / evidence_rows / dlq_rows / advisory_warnings`。
2. 页面冒烟：`monitor.scan` 投合法输入 → 回执 `evidence_rows > 0`，台账能搜到该 `task_id`；
   把 `scan_id` 删掉再投 → 照投，回执标黄 `advisory_warnings`；
   要演练 DLQ 就把 `input` 写成 `{"orchestrator":{"task_id":"故意写错"},"agent":{}}` → 回执显示
   DLQ 原因原文（`orchestrator_task_mismatch…`）。
3. `make ui-hosting` 不用改（`/api/dev/*` 走同一个 `SERVER_PREFIXES`）。
4. 若接口最终落在别的路径（例如 `/api/agents/{stage}/invoke`），改 `src/api/client.ts: mockSend()` 一处即可。
