# ci-triage 全自包含演示镜像（编排层 + RabbitMQ + Postgres + DSH 助手）

一个镜像里装齐编排层所需的全部中间件，`docker run` 一条命令即可跑起台账 / UI / 大屏 / 聊天页助手。
**2026-12-08 收口：agents 不再打入镜像**——消费端（mock 或真实）属于外部服务，
要闭环跑链路就把仓库 `agents/` 单独构建后连本镜像的 AMQP。
**2026-12-10 用户口径：DSH 助手并入本镜像**（原先打算做成集群里的独立工作负载，见
`openHarness/deploy/README.md`；同镜像后助手用容器回环打编排层的模型网关与库，
问数不再需要为 PG 多开任何端口）。**这是演示件，不是生产部署件**：
生产口径仍是根目录 `Dockerfile`（无状态进程）+ 集群 `infra-database` 的 PG / RabbitMQ。

## 1. 镜像内容

| 组件 | 说明 |
|---|---|
| Postgres | 容器内 `127.0.0.1:5432`，库 `ci_triage`，启动时自动建库 + 迁移。装的是 Debian 的 `postgresql` 元包，版本随 base 走（当前实测 17，数据目录 `/var/lib/postgresql/17/main`） |
| RabbitMQ + management | `127.0.0.1:5672`，vhost `/ci`，管理台 `:15672`（guest/guest） |
| 编排层 | `iqe_orchestrator.main`，API/UI `:8080`，启动时声明 4 exchange + 27 队列 |
| DSH 助手 | `/app/openHarness`（精简运行时 + profile `webfetch-webapi` + skills），entrypoint 第 3.5 节拉起，**只听 `127.0.0.1:3401`**：不进 Service、不给 NodePort。依赖树直接解 `openHarness/vendor` 那份离线包（构建不碰 registry）。技能里的 `<BASE>` 在启动时由 `openHarness/scripts/render-skills.sh` 换成 `http://127.0.0.1:8080`（助手只有 `skill` + `web_fetch`，主机不注入到它读的文本里，它就只能照形状猜）。开关 `DSH_ASSISTANT=off` |
| 消费端 | **不在本镜像**（2026-12-08 收口）。`q.agent.*` 等外部 agent 服务消费（仓库 `agents/` 单独构建）；没接入时案件停在 `blocked`（等待补料） |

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

# 就绪（编排层 1 个进程 + 迁移完成）
curl -s localhost:18080/readyz

# 跑一次扫描：出案件与台账；任务等外部 agent 消费（本机闭环用仓库 scripts/run_local.sh 起 agent）
curl -s -XPOST localhost:18080/api/scan \
  -H 'content-type: application/json' \
  -d '{}' | head -c 400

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
docker exec ci-allinone ls /var/log/ci-triage          # setup_broker.log / orchestrator.log
docker exec ci-allinone rabbitmqctl list_queues -p ci name messages consumers
docker exec ci-allinone psql -U postgres -d ci_triage -c 'select status,count(*) from cases group by 1'
```

启动顺序由 `entrypoint.sh` 保证：PG → RabbitMQ → vhost/账号（13 个，星型权限）→ 编排层 `/readyz`。
任何一步失败会打印相关日志尾部并以非 0 退出（容器不会「假活」）。
消费端不在本镜像（见第 1 节表格）；`q.agent.*` 的 consumers 列在排障时永远先看——为 0 时先怪没人消费，别怪 Jenkins 慢。

## 5. 已知取舍

* 容器内进程以 root 启动（`pg_ctlcluster` / `rabbitmq-server` 需要切换系统用户），
  python 进程降权到 UID 10001。**不要**把这个镜像塞进 `runAsNonRoot: true` 的生产命名空间。
* 数据：**裸 `docker run` 不加 volume 时数据在容器内**，`docker rm` 即清空；k8s 清单
  （`30-allinone.yaml` + `32-allinone-pv.yaml`）已把 `/var/lib/postgresql`、
  `/var/lib/rabbitmq`、`/var/lib/ci-triage`（plans）挂到 NFS 的 PVC 上，重启不丢。
* 消费端口径（2026-12-08 收口，用户拍板）：**mock agent 不打入编排层服务，也不在 k8s 起进程**。
  此前 `30-allinone.yaml` 显式 `RUN_MOCK_AGENTS=1` 的口径作废（当时的动机——巡检到点往
  `q.agent.monitor.*` 投命令、没人消费就 blocked——依然成立，只是现在的结论是接受它：
  编排层演示台账 + 外部消费闭环，各归各位）。
  要集群内闭环：拿仓库 `agents/` 单独构建一个 agent 服务，用 `ci_agent_<stage>_<mode>` 账号
  连对应环境的 AMQP NodePort（dev 是 30672），星型权限已配好。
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
  负责 Harbor 镜像存在性校验、dev 与形态 A 的互斥 scale（原副本数写进回滚锚点
  `~/.iqe-allinone/allinone_prev`，放在仓库外是因为取码每次 `git clean -qfdx` 会清掉仓库内那份），
  渲染/apply/rollout/暴露全部委托给下一层。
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
