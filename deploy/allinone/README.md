# ci-triage 全自包含演示镜像（编排层 + RabbitMQ + Postgres + 12 个 Agent）

一个镜像里装齐整条流水线所需的全部中间件与进程，`docker run` 一条命令即可演示
「12 阶段 / 两条分支 / 三道闸门」。**这是演示件，不是生产部署件**：
生产口径仍是根目录 `Dockerfile`（无状态进程）+ 集群 `infra-database` 的 PG / RabbitMQ。

## 1. 镜像内容

| 组件 | 说明 |
|---|---|
| Postgres 15 | 容器内 `127.0.0.1:5432`，库 `ci_triage`，启动时自动建库 + 迁移 |
| RabbitMQ 3.10 + management | `127.0.0.1:5672`，vhost `/ci`，管理台 `:15672`（guest/guest） |
| 编排层 | `iqe_orchestrator.main`，API/UI `:8080`，启动时声明 4 exchange + 27 队列 |
| 12 个 Agent 进程 | `iqe_agents.<stage>.main` + `AGENT_MODE=<mode>`，健康检查 `:8101..8112` |

RabbitMQ 账号沿用星型权限模型：`ci_orch` + `ci_agent_<stage>_<mode>` 共 13 个，
口令统一由 `CI_DEMO_PASS` 派生（默认 `ci-demo-pass`），Agent 账号对 `ci.cmd` 无写权限。
**账号按 mode 划分而不是按 stage**：`ci_agent_reviewer_gate1` 的 read 权限只有 `q.agent.reviewer.gate1`，拿它的凭证消费 `gate2` 的队列会被 broker 直接拒——跨团队的边界落在权限上，不靠文档里的口头约定。

## 2. 构建 / 推送

```bash
# 构建 + 推 Harbor（默认 iqe-agent-orchestrator/iqe-agent-orchestrator-allinone）
bash deploy/build_allinone.sh

# 只构建、指定 tag
PUSH=0 TAG=local-dev bash deploy/build_allinone.sh
```

镜像 tag 默认 `日期-时分-gitsha`，同时打一个 `latest`。

## 3. 运行与验证

```bash
docker run -d --name ci-allinone \
  -p 18080:8080 -p 15672:15672 \
  172.31.0.3:7777/iqe-agent-orchestrator/iqe-agent-orchestrator-allinone:latest

# 就绪（编排层 + 12 个 Agent 共 13 个进程 + 迁移全部完成）
curl -s localhost:18080/readyz

# 跑一次完整外部分支（网关 1 → 4b → 5b → 6c → 7b → 8b → 9）
curl -s -XPOST localhost:18080/api/scan \
  -H 'content-type: application/json' \
  -d '{"scenario":"new_failure","wait":true}' | head -c 400

# 观察链路与闸门结论
curl -s localhost:18080/api/cases | head -c 400
open http://localhost:18080/ui/          # Vue SPA 总览（Case 列表、扫描/日报入口）
open http://localhost:18080/ui/plans    # Workflow 注册表 + 已封存计划
open http://localhost:18080/ui/health   # Stage 执行情况 + DLQ
```

改口令（PG 与 MQ 同源）：

```bash
docker run -d --name ci-allinone -e CI_DEMO_PASS='my-demo-pass' -p 18080:8080 <image>
```

## 4. 日志与排障

```bash
docker exec ci-allinone tail -n 80 /var/log/ci-triage/orchestrator.log
docker exec ci-allinone ls /var/log/ci-triage          # setup_broker.log / agent-<stage>_<mode>.log（12 份）
docker exec ci-allinone rabbitmqctl list_queues -p ci name messages consumers
docker exec ci-allinone psql -U postgres -d ci_triage -c 'select status,count(*) from cases group by 1'
```

启动顺序由 `entrypoint.sh` 保证：PG → RabbitMQ → vhost/账号 → 编排层 `/readyz`
→ 12 个 Agent 进程（mode 清单与端口 8101..8112 都取自镜像里的 `bus-queues.json`，
与 `scripts/run_local.sh` 同源，不再各写一份）。任何一步失败会打印相关日志尾部并以非 0 退出（容器不会「假活」）。

## 5. 已知取舍

* 容器内进程以 root 启动（`pg_ctlcluster` / `rabbitmq-server` 需要切换系统用户），
  python 进程降权到 UID 10001。**不要**把这个镜像塞进 `runAsNonRoot: true` 的生产命名空间。
* 数据在容器内（无 volume），`docker rm` 即清空；需要留存请挂 `/var/lib/postgresql` 与
  `/var/lib/rabbitmq`。
* 演示口令是明文默认值，只用于本地/评审环境。k8s 里口令走 Secret
  `allinone-credentials`（`allinone_env.sh` 部署时若不存在会自动生成随机值，不回显）。
* 镜像体积约 700MB–1GB（erlang + postgres + python 依赖）。
* 巡检：`30-allinone.yaml` 已配 `JENKINS_URL`（pod 内实测可读，只读不触发构建），
  同时把旧的整轮夹具扫描关掉（`MONITOR_SCAN_INTERVAL_S=0`）。所以真巡检要在
  `/ui/scans`（或 `POST /api/inspections`）建计划才会跑；没计划时扫描页是空的，
  这是刻意的——不用夹具轮次冒充真实 Jenkins 结果。

## 6. k8s 清单

* `30-allinone.yaml`：Deployment + Service（ClusterIP）。
* `31-allinone-nodeport.yaml`：NodePort **30680**(http) / 30672(amqp) / 30673(管理台)，
  线上 UI/API 入口 `http://172.31.0.3:30680/ui/`。
* `32-allinone-pv.yaml`：PG 与编排层 plans 走 172.31.0.3 的 NFS，容器重启数据不丢。

三环境（dev / dev_red / dev_blue）的渲染与部署统一走 `deploy/allinone_env.sh`：

```bash
bash deploy/allinone_env.sh status              # 只读看三套现状
TAG=… bash deploy/build_allinone.sh             # 构建 + 推 Harbor，结尾打印 tag
bash deploy/allinone_env.sh deploy dev "$TAG"   # dev=ci-triage:30680，red=30681，blue=30684
```

**现状（2026-12-01）**：集群 `ci-triage` 里跑的就是这份 allinone（1/1 Ready，入口 30680），
`deployment/orchestrator` 已缩到 0 副本。两套 broker 不能同时消费同一批
`q.agent.*` 队列——allinone 自带 RabbitMQ，`orchestrator` 用 `infra-database` 那套，
所以两者只能活一个；要切回 orchestrator 形态，先 `kubectl scale deploy/allinone --replicas=0`
再滚 `orchestrator`，否则同一个队列会出现两个消费者互相抢消息。
另有一条 5 天前的遗留 `svc/ci-triage-ui`（NodePort 30099），selector 指向
`app=ci-triage-orchestrator`，orchestrator 缩到 0 之后它就没有后端了（实测连不上）——
**别再用 30099 验收**，用 30680。
