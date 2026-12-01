# ci-triage 全自包含演示镜像（编排层 + RabbitMQ + Postgres + 12 个 Agent）

一个镜像里装齐整条流水线所需的全部中间件与进程，`docker run` 一条命令即可演示
「12 阶段 / 两条分支 / 三道闸门」。**这是演示件，不是生产部署件**：
生产口径仍是根目录 `Dockerfile`（无状态进程）+ 集群 `infra-database` 的 PG / RabbitMQ。

## 1. 镜像内容

| 组件 | 说明 |
|---|---|
| Postgres | 容器内 `127.0.0.1:5432`，库 `ci_triage`，启动时自动建库 + 迁移。装的是 Debian 的 `postgresql` 元包，版本随 base 走（当前实测 17，数据目录 `/var/lib/postgresql/17/main`） |
| RabbitMQ + management | `127.0.0.1:5672`，vhost `/ci`，管理台 `:15672`（guest/guest） |
| 编排层 | `iqe_orchestrator.main`，API/UI `:8080`，启动时声明 4 exchange + 27 队列 |
| 12 个 Agent 进程 | 代码装在镜像里；按 `AGENT_MODE=<mode>` 起 12 个进程，健康检查 `:8101..8112`。**`docker run` 默认不起（`RUN_MOCK_AGENTS=0`），k8s 那份 `30-allinone.yaml` 显式写 `1`** |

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
  -e RUN_MOCK_AGENTS=1 \
  -p 18080:8080 -p 15672:15672 \
  172.31.0.3:7777/iqe-agent-orchestrator/iqe-agent-orchestrator-allinone:latest

# 就绪（默认：编排层 1 个进程 + 迁移完成；起 12 个 Agent 时共 13 个）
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
→ 12 个 Agent 进程（**仅当 `RUN_MOCK_AGENTS=1`**；mode 清单与端口 8101..8112 都取自
镜像里的 `bus-queues.json`，与 `scripts/run_local.sh` 同源，不再各写一份）。
任何一步失败会打印相关日志尾部并以非 0 退出（容器不会「假活」）。
`RUN_MOCK_AGENTS=0`（默认）时最后一步整段跳过，日志里会明说「Agent 未启动（默认），
案件停在 blocked」，而不是悄悄少起 12 个进程。

## 5. 已知取舍

* 容器内进程以 root 启动（`pg_ctlcluster` / `rabbitmq-server` 需要切换系统用户），
  python 进程降权到 UID 10001。**不要**把这个镜像塞进 `runAsNonRoot: true` 的生产命名空间。
* 数据：**裸 `docker run` 不加 volume 时数据在容器内**，`docker rm` 即清空；k8s 清单
  （`30-allinone.yaml` + `32-allinone-pv.yaml`）已把 `/var/lib/postgresql`、
  `/var/lib/rabbitmq`、`/var/lib/ci-triage`（plans）挂到 NFS 的 PVC 上，重启不丢。
* 起不起 mock Agent 由 `RUN_MOCK_AGENTS` 决定，**两个口径都要记住**：
  * `docker run` 裸起：默认 `0`，只有编排层在跑（`develop` 的「去 Agent 打包」语义——
    演示镜像不该冒充各工程自己的 Agent）。这时案件发出去没人消费，停在 `blocked`。
  * k8s 的 `30-allinone.yaml`：显式 `1`。因为这个形态是"自包含演示环境"，
    **巡检也一样依赖消费者**（巡检到点是往 `q.agent.monitor.*` 投命令，真 Jenkins 的读取
    发生在 monitor Agent 里），没人消费就只能拿到 `blocked` + `timeout`。
    这里起 mock 不会抢真实团队的命令：allinone 自带容器内 RabbitMQ，
    真实团队的 Agent 连的是形态 A 那套 `infra-database` broker，不是一个 broker。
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

两层脚本，别混用：

* `deploy/deploy_allinone.sh` —— **部署入口（Jenkins `allinone-deploy` 就调它）**。
  按分支查环境（`develop`→dev / `dev_red` / `dev_blue`，矩阵在 `allinone_env.sh`），
  负责 Harbor 镜像存在性校验、dev 与形态 A 的互斥 scale（原副本数写进
  `deploy/.allinone_prev`），渲染/apply/rollout/暴露全部委托给下一层。
* `deploy/allinone_env.sh` —— 底层渲染与 apply（`list|status|render|deploy|expose`），
  手工排障时才直接调。

```bash
bash deploy/deploy_allinone.sh                                   # MODE=status，只读现状
TAG=… bash deploy/build_allinone.sh                              # 构建 + 推 Harbor，结尾打印 tag
MODE=deploy CONFIRM=yes BRANCH=develop IMAGE_TAG=$TAG \
  bash deploy/deploy_allinone.sh                                 # dev=ci-triage:30680
MODE=restore CONFIRM=yes BRANCH=develop bash deploy/deploy_allinone.sh   # 按锚点回形态 A
```

手工等价物（不走 Jenkins 时）：`bash deploy/allinone_env.sh deploy dev "$TAG"`。

**现状（2026-12-01）**：集群 `ci-triage` 里跑的就是这份 allinone（1/1 Ready，入口 30680），
`deployment/orchestrator` 已缩到 0 副本。两套 broker 不能同时消费同一批
`q.agent.*` 队列——allinone 自带 RabbitMQ，`orchestrator` 用 `infra-database` 那套，
所以两者只能活一个；要切回 orchestrator 形态，先 `kubectl scale deploy/allinone --replicas=0`
再滚 `orchestrator`，否则同一个队列会出现两个消费者互相抢消息。
另有一条 5 天前的遗留 `svc/ci-triage-ui`（NodePort 30099），selector 指向
`app=ci-triage-orchestrator`，orchestrator 缩到 0 之后它就没有后端了（实测连不上）——
**别再用 30099 验收**，用 30680。
