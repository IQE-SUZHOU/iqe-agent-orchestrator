# conftest.py + _l3l4_helpers.py — L3/L4 负向端到端的自管栈 fixture

与既有 `test_e2e_monitor_scenarios.py`（假设栈已在跑、只读 env）不同，负向测试必须
掐死并重启编排层，所以进程生命周期由 fixture 直接管理：

| 组件 | 生命周期 | 说明 |
|---|---|---|
| dev infra（PG+RabbitMQ 容器） | 幂等 start，不清理 | 连接参数按 `docker port` 实际映射推导（5432 可能被别的项目容器占用，用 DEV_PG_PORT 重映射） |
| `stack`（12 个 agent） | session 级，finalizer 清理 | 每个进程 `start_new_session=True` 脱离会话；端口冲突 fail-fast，不与旧栈共存 |
| 编排层 | 每条用例自管 | `start_orch(extra_env)` 按需起（REVIEW_PAUSES_ENABLED / RESUME_ON_START / CRASH_POINT 全部 env 定型）；`kill_orchestrators()` 默认 SIGKILL（=kill -9 语义）；`clean_orchestrators` fixture 每用例前后兜底 |
| `start_replica(port)` | L3-2 专用 | 第二编排层副本，同 PG/MQ 只换 HTTP 口 |
| `restart_agent(mode, env)` | L3-3 专用 | 临时给单 agent 换夹具 env，用完恢复 |
| `fake_jenkins` | session 级 | v1.5 扫描走 Jenkins REST 无 mock 兜底；fixture 提供只读假源（build 42 FAILURE + build 41 SUCCESS），monitor 只读 api/json + consoleText 两个端点 |

## 硬约束

- **绝不把测试数据写进集群库**：PG_DSN 一律本机容器 DSN；secrets.env 只取
  PG_APP_USER / PG_APP_PASS / CI_APP_PASS 三个凭据键，其 PG_DSN/AMQP_HOST（集群指向）被丢弃。
- 进程一律 `start_new_session=True` + fixture finalizer 清理，不用 shell & 裸跑。
- fixture 启动顺序：编排层先起一次（declare_topology 落地全套交换机/队列，setup_broker
  只建账号）→ agent 再起（被动声明）→ 杀掉这个编排层留给用例自管。
- 所有 agent 的 `MOCK_DELAY_MS=2000:2000`：把每步 dispatched 在飞窗口拉宽到 2s，
  L3-1 的 kill -9 才能确定性掐在窗正中央（远小于各步 30s 起的超时，不造伪超时）。
- fixture 刻意不 autouse：只有 L3/L4 用例模块自己挂，不影响同目录依赖外部栈的存量用例。

## 已知坑

- 本仓库 `/metrics` 渲染无空格分隔（`name{labels}1.0`），`counter_total` 按 regex 取值，
  不能照抄 Prometheus 官方解析。
- asyncpg 占位符是 `$1`，不是 psycopg2 的 `%s`。
