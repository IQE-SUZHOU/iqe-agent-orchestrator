# 三环境 all-in-one 部署（dev / dev_red / dev_blue）

编排层以 **all-in-one 形态**（一个容器 = PostgreSQL + RabbitMQ + orchestrator）
跑在集群里，对外暴露 UI/API、AMQP 和 MQ 管理台，供业务侧自行对接某个 stage。
**2026-12-08 收口**：mock agent 不再打入镜像、也不再起进程（RUN_MOCK_AGENTS 开关已删）——
消费端属于外部服务；没接入时案件停在 blocked（等待补料）。参考实现仍在仓库 `agents/`，
要跑消费闭环就单独构建部署它，连各环境的 AMQP NodePort 即可。

## 环境与命名矩阵

| 环境 | git 分支 | namespace | Deployment | PVC 前缀 | NodePort（UI / AMQP / 管理台） |
|---|---|---|---|---|---|
| dev（日常开发） | `develop` | `ci-triage` | `allinone` | `allinone-pgdata` / `allinone-plans` | 30680 / 30672 / 30673 |
| dev_red（红队测试） | `dev_red` | `ci-triage-red` | `allinone-red` | `allinone-red-pgdata` / `allinone-red-plans` | 30681 / 30682 / 30683 |
| dev_blue（蓝队测试） | `dev_blue` | `ci-triage-blue` | `allinone-blue` | `allinone-blue-pgdata` / `allinone-blue-plans` | 30684 / 30685 / 30686 |

三环境互相隔离：独立 namespace、独立 PV/PVC、独立 NodePort、独立口令。红蓝对抗
各自压各自的库，不会互相踩数据，也不会互相消费对方的队列。

节点 IP：`dell-r7625 = 172.31.0.3`、`jsd = 172.31.1.15`（NodePort 两个 IP 都通）。

## 部署一条命令

```bash
# 镜像 tag 规则：YYYYmmdd-HHMM-<git short sha>，由 deploy/build_allinone.sh 产出
bash deploy/allinone_env.sh list                    # 看环境矩阵
bash deploy/allinone_env.sh deploy dev      <TAG>   # develop
bash deploy/allinone_env.sh deploy dev_red  <TAG>
bash deploy/allinone_env.sh deploy dev_blue <TAG>
bash deploy/allinone_env.sh status dev              # 看某个环境状态
```

`deploy` 做的事：NFS 目录 → namespace + `secret/harbor-pull` + `secret/allinone-credentials`
→ 静态 PV/PVC → Deployment → 等 rollout → NodePort → pod 内 `/readyz` 与管理台自证 → 打印连接串。
口令由 `openssl rand` 生成，不回显、不落盘。

镜像必须从干净的工作树构建（共享工作树里常有别的会话未提交的改动）：

```bash
git worktree add /tmp/aiomerge <sha>          # 已存在则 git -C /tmp/aiomerge checkout <sha>
SECRETS_ENV=deploy/secrets.env TAG=<TAG> PUSH=1 bash deploy/build_allinone.sh
```

## 数据持久化：为什么是 0.3 上的静态 NFS PV

`pgdata`（业务库）与 `plans`（编排产物）落在 NFS 服务端 `172.31.0.3:/mnt/data1/nfs/k8s/`，
pod 重建、节点漂移都不丢数据：

```
/mnt/data1/nfs/k8s/ci-triage-dev-pgdata     ci-triage-dev-pgdata-pv     (20Gi)
/mnt/data1/nfs/k8s/ci-triage-dev-plans      ci-triage-dev-plans-pv      (10Gi)
/mnt/data1/nfs/k8s/ci-triage-red-pgdata     …  red/blue 同构
```

Manifest：`deploy/k8s/32-allinone-pv.yaml`（PV + PVC 一对一，`Retain`，`ReadWriteOnce`）。

- **为什么用静态 PV，而不用集群里现成的 `nfs-dynamic`**：实测
  `nfs-subdir-external-provisioner` 报 `ProvisioningSucceeded`、PVC 显示 `Bound`，
  但 0.3 上**根本没建出目录**，kubelet 挂载时 `No such file or directory`；而
  provisioner 镜像是 distroless，连 `sh` 都没有，无从排查。静态 PV 的目录由
  `allinone_env.sh` 显式 `mkdir`，成败可见。
- **PV 里写死 `claimRef`**：`nfs-static` 是 `kubernetes.io/no-provisioner`，没有
  selector 时同 class 下任何后建的 PVC 都可能把这块盘抢走；三环境必须钉死一对一。
- **PVC 的 `spec` 不可变**：换 storageClass 必须先停 Deployment、等 pod 消失、
  删 PVC 再重建，否则会 `spec is immutable after creation`。
- **`mqdata` 有意留在 emptyDir**：RabbitMQ 官方明确不建议把 mnesia 放 NFS
  （文件锁 + 心跳丢包 → 节点被踢群/脑裂）。而 vhost、用户、队列全部由
  `setup_broker` + 编排层启动时幂等重建，重建成本远低于数据损坏风险。
- **pod 钉在 `dell-r7625`**：既是 NFS 服务端本机挂载最短路径，也因为只有它和
  `jsd` 把 Harbor `172.31.0.3:7777`（HTTP）配成了 insecure registry，调度到别的
  节点直接 `ErrImagePull: server gave HTTP response to HTTPS client`。

备份（`mqdata` 不在其中，队列里的消息本来就允许丢）：

```bash
kubectl -n ci-triage exec deploy/allinone -- \
  su postgres -c 'pg_dumpall -U postgres' > backup-$(date +%F).sql
```

## 业务侧连接

带口令的完整接入清单（三环境账号、连接串、队列、PV 布局）不落仓库，放在运维机：
`/home/amd/sut-target-os/python_langraph_os_demo/ops/iqe-three-envs.md`（权限 600）。
本文件只描述怎么连、怎么部署，**任何口令都不要写进这里**。

```bash
# 取口令
kubectl -n ci-triage get secret allinone-credentials \
  -o jsonpath='{.data.CI_DEMO_PASS}' | base64 -d
```

| 用途 | 连接 |
|---|---|
| 编排层账号 | `amqp://ci_orch:<CI_DEMO_PASS>@172.31.0.3:30672/ci` |
| 业务实现某个 mode | `amqp://ci_agent_<stage>_<mode>:<CI_DEMO_PASS>@172.31.0.3:30672/ci` |
| MQ 管理台 | `http://172.31.0.3:30673/`，账号 `ci_integration` |
| UI / API | `http://172.31.0.3:30680/ui/` · `/api/*` |

`<stage>.<mode>` 共 12 个：monitor.scan / triage.classify / reviewer.gate1|gate2|gate3 /
remediation.fix / reproduction.evidence|verify / regression.check|bisect / ticketing.create /
reporting.case（权威清单：`agents/src/iqe_agents/common/data/bus-queues.json` 的 `modes` 表）。
命令队列 `q.agent.<stage>.<mode>` ← `ci.cmd.<stage>.<mode>`，回传队列 `q.reply.<stage>.<mode>` ← `ci.result.<stage>.<mode>`；星型拓扑，只有 `ci_orch` 能写 `ci.cmd`，绑定键全部精确到 mode，**没有 `#` 通配**——通配等于把一个团队的报文抄给另一个团队。

**vhost 的名字就叫 `ci`，不是 `/ci`。** AMQP URI 里的 `/ci` 是 URL 路径分隔符；
登录管理台后 vhost 过滤框要填 `ci`。这个区别踩过：`rabbitmqctl -p /ci` 会报
`Virtual host '/ci' does not exist`，而当时那行挂着 `|| true`，失败被吞掉，
业务登管理台看到的是空白页。

## 测试数据同步（本地 dev 栈 → 线上三环境）

`bash deploy/sync_test_data.sh <dev|dev_red|dev_blue|all>`

同步的是**整库 + 计划文件**：本地 `scripts/dev_infra.sh` 那套 PG（20 张表：cases /
scans / plans / evidence / stage_runs / kb_entries / workflows / config_revisions /
checkpoints …）以及 `.plans/` 目录下的计划 YAML。

- **文件和库必须一起搬**：`plans.file_path` 存的是绝对路径，本地是 `$REPO/.plans/<case>/<plan>.yaml`，
  容器里是 `/var/lib/ci-triage/plans/<case>/<plan>.yaml`。只恢复库的话 UI 上"查看计划"
  全部 404，所以脚本恢复完会改写这一列，并断言"残留本地路径行数 = 0"。
- **dump 必须 `--no-owner --no-privileges`**：本地把表授权给了 `ci_triage_app`，而 all-in-one
  容器里应用用的是 `postgres`（见 `deploy/allinone/entrypoint.sh` 的 `PG_DSN`），线上没有
  那个角色，带上 ACL 会直接 `role does not exist`。
- **恢复前自动在 NFS 卷 `backups/pre_sync_<时间戳>.dump` 留一份现网备份**，同步错了能退。
- **恢复完必须重建 pod**：all-in-one 是单容器（PG 与 orchestrator 同容器，entrypoint
  任一子进程退出就整容器退出），做不到"只停应用不停库"，所以 `--clean` 的 DROP/CREATE
  期间 orchestrator 是在跑的，个别在途查询会报错，重建 pod 收尾。
- 验收看 `/api/totals`（不是 `/api/cases`，那个是分页，一页 100 条，`count` 是本页条数）。

## 已知代价

1. **明文 AMQP，无 TLS**。要 5671/TLS 得给镜像里的 RabbitMQ 配证书并重做镜像。
2. 办公网任意机器都能对 NodePort 30672 发起认证，抗暴力只靠口令强度
   （`openssl rand 24B`），建议基础设施侧再按来源 IP 限一道。
3. `guest` 已在 `entrypoint.sh` 里废掉（随机口令 + 去掉 administrator tag + 清空权限），
   实测 `rabbitmqctl authenticate_user guest guest` → `invalid credentials`。
   加固必须写在镜像里的 entrypoint，运行时 `kubectl exec` 改的撑不过 pod 重启。
4. `ci_integration` 只给 `management` tag（能看队列、不能建用户/改权限/看别的 vhost），
   不给 administrator。

## 改动前必读的两个坑

- **容器原地重启会 CrashLoopBackOff**：`setup_broker` 用 guest/guest 登管理台，
  而 guest 随即被加固掉；`emptyDir` 的生命周期是 pod 而非容器，OOM/崩溃原地重启时
  卷里的 mnesia 还在 → 管理台 401 → `die` → 每次都失败。已由
  `entrypoint.sh::broker_provisioned()` 守卫（用 `rabbitmqctl` 走本地 erlang cookie
  判断拓扑已就绪则跳过）。
- **`rabbitmqctl ... -q` 是制表符分隔的多列输出**，还会带一行表头（`name`、`user`）。
  要按用户名比对必须先 `awk '{print $1}'`，直接 `grep -x` 整行永远不匹配。
