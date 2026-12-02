# 单 agent 闭环验证实操（以 triage 为例）

> 本文记录「**起容器 → 跑 triage 参考脚本 → 在 /ui/ops 看计数器**」这条单 agent 与编排层消息闭环的完整实操。
> 配套：参考骨架 `agents/src/iqe_agents/tools/triage_agent_reference.py`（已提交）、`docs/operations/l2-逐个-agent-直发.md`（12 个逐个演示）、`docs/operations/agent-接入指南.md`。
> 容器：allinone 一体镜像（PG + RabbitMQ + 编排层 + 12 mock agent）。

---

## 0. 先分清两条路径（别混）

| 路径 | 命令 | 验证的是 | 会不会建 case |
|---|---|---|---|
| **本文（单 agent 闭环 / L2）** | `triage_agent_reference.py`（连真实 MQ） | triage agent ↔ 编排层 这一对队列的「收 → 处理 → 发 → ack」 | 不建 case（`result_without_pending`） |
| 全链路（L3） | `POST /api/scan`（编排层驱动） | 一个 case 走完 12 agent DAG 全链路 | 建 case、走完整分支 |

本文只验证 **triage 单 agent 跟编排层把消息走通**；要看 12 个 agent 全跑完一个 case，走 L3 `/api/scan`。

---

## 1. 起容器（allinone 一体）

```bash
CID=ci-allinone   # 已起则跳过 run；新起：
sudo docker run -d --name ci-allinone \
  -p 18080:8080 -p 15672:15672 \
  -e CI_DEMO_PASS=ci-demo-pass \
  local/iqe-allinone:plan-a10
```

allinone 镜像**自包含**：一个容器内 PG + RabbitMQ + 编排层 + 12 mock agent 全起。脚本连容器内 `127.0.0.1:5672` 的 RabbitMQ。

**就绪判定**：
```bash
sudo docker exec "$CID" curl -sf http://localhost:8080/readyz
# 期望：{"ok":true,"nodes_version":"...","degraded_config":false,...}
sudo docker exec "$CID" sh -c 'for p in $(seq 8101 8112); do
  code=$(curl -s -o /dev/null -w "%{http_code}" http://127.0.0.1:$p/healthz); echo "8$p: $code"; done'
# 期望：8101..8112 全 200（12 个 mock agent 在线）
```

---

## 2. 跑 triage 参考脚本（连真实 MQ + 触发新 case + 收/处理/发）

参考脚本 `agents/src/iqe_agents/tools/triage_agent_reference.py` 做的事（对应 5 步）：

```
[0] agent 侧连 amqp://ci_agent_triage_classify:.../ci，订阅 q.agent.triage.classify
[1] 用 ci_orch 触发 N 个「新」case：构造 command 信封 → 发 q.agent.triage.classify（rk=ci.cmd.triage.classify）
[2] 收到 q.agent.triage.classify 上的一条 command（agent 侧真实消费）
[3] 处理（agent 内部：读 input→判别 rca/路由/置信，可换成真实推理/取证）
[4] 把 result 信封发到 q.orch.triage.classify（rk=ci.result.triage.classify）+ 回 ack
[5] 编排层 consume q.orch.* 收到并消费（→ /ui/ops counters +1）
```

执行（容器内，已映射 18080）——脚本已随镜像 build 打进 site-packages（Dockerfile `COPY agents/src` + `pip install ./agents`），**直接 `python3 -m` 跑，无需 docker cp**：
```bash
sudo docker exec "$CID" python3 -m iqe_agents.tools.triage_agent_reference --count 3
```
> 只有当你在宿主**改了**脚本却**没重新 build 镜像**时，才需要 `sudo docker cp agents/src/iqe_agents/tools/triage_agent_reference.py "$CID":/tmp/tref.py` 再 `python3 /tmp/tref.py`（临时把新副本塞进去）。正常流程：改完 → `deploy/build_allinone.sh` 重新 build → `python3 -m iqe_agents.tools.triage_agent_reference` 直接跑。

实测输出（每次 case_id 都是新 ULID，`processed < count` 属预期——在跑的 mock triage 会抢走部分命令，但结果仍落到 q.orch）：
```
INFO agent 侧已连 amqp://ci_agent_triage_classify:ci-demo-pass@127.0.0.1:5672/ci 并订阅 q.agent.triage.classify
[触发新] 推送 command → case=NEW-...（第 1/3，新 case_id）
[收] q.agent.triage.classify：case=NEW-...（新） input={"case_id":..., "source":"jenkins","job":"ci/gfx1151/llama.cpp/build","build":1234,"signal":"error","signature":"sig-driver-timeout-001","context":{"component":"driver"},...}
[处理] case=NEW-...  读 input(component=driver) → 判别 rca=driver、路由 external、置信 0.95
[发] q.orch.triage.classify：case=NEW-... status=ok
     output={"case_id":...,"component":"driver","rca":"driver","confidence":0.95,"path":"external",...}
完成：触发 3 个新 case，本脚本 agent 消费处理并推送结果 1 条
[Web UI] /ui/ops counters → ci_results_inbound_total{stage="triage",status="ok"} +N
```

---

## 3. 在 /ui/ops 看计数器（编排层确实消费了结果）

- 浏览器：`http://localhost:18080/ui/ops`
- 或命令行：
  ```bash
  # 跑前基线
  sudo docker exec "$CID" curl -s http://localhost:8080/api/counters | grep -E '^ci_results_inbound_total\{stage="triage",status="ok"\}'
  # 跑脚本后 +N（N=脚本实际处理数）
  ```

### 3.1 计数器 6 组读法（/api/counters = Prometheus 文本，/ui/ops 与 /metrics 同值）

| 组 | 指标 | 说明 |
|---|---|---|
| ① 命令下发 | `ci_dispatch_total{mode,stage}` / `ci_scans_total` | 全链路（L3 `/api/scan`）编排层向各 agent 发命令的计数（按 mode+stage 细分；**注意 label 顺序是 `{mode,…,stage}`**） |
| ② 结果接收 | `ci_results_inbound_total` / `ci_late_or_duplicate_results_total` / `ci_cases_finished_total` | **agent 发回、编排层收到的结果**（inbound）；迟到/重投（L2 直发、重放多出来的结果）；case 收尾数 |
| ③ 异常 | `ci_dlq_total` | 进死信的坏结果 |
| ④ 契约 | `ci_contract_unpinned_total` | P4 配置世代热替换相关（非本次重点） |
| ⑤ 时延 | `ci_dispatch_wait_seconds_{count,max,avg}` | 等待回执的时延（count=总等待次数，含 L2） |

**口诀**：`inbound` 涨=编排层收到你 agent 结果；`dispatch` 涨=全链路驱动到了该 agent；`dlq` 涨=有坏结果；`late/dup` 涨=直发/重投（幂等兜底，正常）。

### 3.2 恒等式 + 实例

对某 agent 的某 mode：
```
inbound(对上) ≈ dispatch(全链路驱动数) + late_dup(直发/重投数)
```
实测 triage.classify（某次跑脚本前基线）：`dispatch=35`、`inbound=74`、`late_dup=39` → `74 ≈ 35 + 39`（全链路 35 条对上 + L2 直发 39 条）。跑脚本后再 +N。

> `/api/counters` 返回 **Prometheus 文本**；`/api/stats.counters` 是**同值的 dict 版**。两者都是累计计数（容器重启清零），看的是「编排层消费了多少结果」。

**照抄可 grep 的三条精确 label（triage.classify）**：
```bash
sudo docker exec "$CID" curl -s http://localhost:8080/api/counters | grep -aE '^ci_(dispatch_total\{mode="classify",stage="triage"\}|results_inbound_total\{stage="triage",status="ok"\}|late_or_duplicate_results_total\{stage="triage",status="ok"\})' | sed 's/^ *//'
# ci_dispatch_total{mode="classify",stage="triage"}      35.0   ← 全链路驱动数
# ci_results_inbound_total{stage="triage",status="ok"}    74.0   ← 编排层收到并消费的结果
# ci_late_or_duplicate_results_total{stage="triage",status="ok"} 39.0 ← 直发/重投（幂等兜底）
```

---

## 4. 边界说明（本文验证 ≠ 全链路）

- 本文验证的是 **triage 单 agent ↔ 编排层** 的消息闭环（收 q.agent.triage.classify → 处理 → 发 q.orch.triage.classify → 编排层消费计数 +1）。
- 它**不建 case**（结果走 `result_without_pending`），所以 `/ui/tasks`、`/ui/reports`、各 stage 的 `ci_dispatch_total` 看不到本次 L2。
- 要看「12 个 agent 全跑完一个 case」的台账/各 stage 计数/日报，走 **L3 `/api/scan`**（编排层建 case 推 DAG，12 agent 全亮）。

---

## 5. 前端 12-agent 同步审查（本次结论）

后端已是 12 个 stage.mode；前端审查结果 **已全面对齐 12，无需改动**：

| 前端位置 | 数据源 | 现状 |
|---|---|---|
| `/ui/agents`（`AgentSettingsPage.vue`） | 动态 `GET /api/agents/contracts`（真源后端 12）+ 静态 `agent-contracts.ts` 兜底 | 动态自动跟着后端 12 走 ✅ |
| `data/agent-contracts.ts` | 写死 | 正好 12 条 key，与后端逐字一致 ✅ |
| `data/workflow.ts`（编排画布 palette） | 写死 | 12 个 modeKey ✅ |
| `api/types.ts` | loose `string` 类型，无 stage/mode 枚举写死 | 不会因 8→12 变红 ✅ |
| `client.ts` | `agentContracts()`/`workflowModes()` 动态端点 | 注释已写「12 个 agent」 ✅ |

无「8 agent」残留、无按 mode 值写死的分支。**将来仅当后端再加第 13 个 stage.mode 时**，`agent-contracts.ts` + `workflow.ts` 这两处写死清单才需补；现 12=12 不动。

---

## 附：本次涉及文件 / 命令速查

- 参考脚本：`agents/src/iqe_agents/tools/triage_agent_reference.py`（已提交；`--dry` 离线 / 默认连真实 MQ）。
- 12 个逐个演示：`agents/src/iqe_agents/tools/l2_direct_send_demo.py` + `docs/operations/l2-逐个-agent-直发.md`。
- 队列（triage.classify）：收 `q.agent.triage.classify`(rk `ci.cmd.triage.classify`)、发 `q.orch.triage.classify`(rk `ci.result.triage.classify`)。
- 账号：触发新 case 用 `ci_orch`（唯一能写 `ci.cmd`）；收/发结果用 `ci_agent_triage_classify`（最小权限）；口令 `ci-demo-pass`，vhost `ci`。
- **RabbitMQ 管理台**：`http://localhost:15672/#/queues`，登录 **`ci_integration` / `ci-demo-pass`**（management tag，可看全 vhost 队列/consumer；容器 `-p 15672:15672`）。
- PG 直连：`sudo docker exec -e PGPASSWORD=ci-demo-pass ci-allinone psql -h 127.0.0.1 -U postgres ci_triage -c "..."`。
