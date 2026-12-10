# Jenkins 流水线：构建镜像 / 部署到 k8s

两条 Pipeline 任务，一条打镜像推 Harbor，一条把镜像上线到集群：

| 任务名 | 干什么 | 默认参数下的行为 |
|---|---|---|
| `iqe-agent-orchestrator_build-image` | `docker build` + 镜像内自检 + 推 Harbor | 从 GitHub 取 `feature/jsd_orchestrator`，构建并推送，**不碰集群** |
| `iqe-agent-orchestrator_deploy-image` | 换镜像、必要时建库/建 Secret、盯 rollout | `MODE=status`：**只读现状**，什么都不改 |
| `iqe-agent-orchestrator_allinone-image` | cron 例检远端分支（develop），有新提交才构建**全自包含镜像**（前端 dist + 编排层 + PG + RabbitMQ，不含 Agent）并推 Harbor，成功后自动触发下游部署 | cron 无新提交秒回；手动构建默认「打完即真部署」 |
| `iqe-agent-orchestrator_allinone-deploy` | 把 all-in-one 镜像发到 BRANCH 对应的环境（矩阵 develop→dev / dev_red→dev_red / dev_blue→dev_blue，每分支一个环境，重部署同名替换） | `MODE=status`：**只读现状** |

> **部署范围只有一件事：orchestrator。** 12 个 Agent 进程不在 k8s 部署，见下节。

## 部署范围：只发 orchestrator（12 个 mode 的 mock Agent 不上 k8s）

已定的口径：

- `deploy/deploy_image.sh` 只 apply `00-infra.yaml` + `20-orchestrator.yaml`；
- `deploy/k8s/21-agents.yaml` 留在仓库里当参考，**不 apply**；
- 集群里现存的 8 个 `agent-*` Deployment **原样保留**：不滚动、不删除、也不在 diff 里出现。
  连带一条：`rollout restart` 已经限定 `deployment/orchestrator`，
  裸写 `rollout restart deployment` 会把 agent-* 一起重启，那是越界；
- Secret 里 8 个 `AMQP_<stage>` 键**照旧生成**（阶段名单改从 `setup_broker.STAGES` 取）。
  别顺手删：现存 agent Deployment 用 `secretKeyRef` 取这些键，键一旦没了，
  它们下次重建就是 `CreateContainerConfigError`。

代价要认下来：agent 进程是 `q.agent.<stage>.<mode>` 唯一的消费者（12 个 mode 各一条）。k8s 侧没有 agent 时，
新提交的 Case 会停在第一个 stage 一直 `running` —— 那是「没人干活」，不是编排层挂了。
所以部署段的验收只到 orchestrator 的 `rollout` + `/readyz` + `/api/config`，**不验端到端跑单**。
要端到端：本机 jsd 起 12 个 mode 进程（`scripts/run_local.sh`，连同一个 broker；进程 = `ci-agent-<stage>` + `AGENT_MODE`），
或临时手动 `kubectl apply -f deploy/k8s/21-agents.yaml`。

## all-in-one：前后端 + PG 同镜像（演示/交付口径）

入口脚本与流水线：

| 环节 | 仓库脚本 | Jenkins 任务 |
|---|---|---|
| 打包（含前端构建） | `deploy/build_allinone.sh` | `iqe-agent-orchestrator_allinone-image` |
| 部署 / 回滚 | `deploy/deploy_allinone.sh` | `iqe-agent-orchestrator_allinone-deploy` |
| 本地开发（不用镜像） | `scripts/dev_console.sh` | 无（源码直跑） |

镜像内容：`node:22-alpine` 构建 web-ui → `dist` 拷进 `iqe_orchestrator/web_dist`；运行层是
`python:3.12-slim` + `postgresql` + `rabbitmq-server` + `tini`。entrypoint 顺序拉起
PG → MQ（vhost `/ci` + 9 账号）→ 编排层 `:8080`；**不含 Agent**，q.agent.* 留给外部 Agent 消费。

**互斥（只对 dev/develop 环境生效）**：dev 与形态 A（`orchestrator` + 8 个 `agent-*`，
共用 infra-database）同时跑会重复处置业务。所以：
- dev 的 `MODE=deploy` 先把形态 A scale 到 0，原副本数写进回滚锚点（默认 `~/.iqe-allinone/allinone_prev`；
  **故意不在仓库里**——取码步骤每次 `git clean -qfdx`，仓库内那份 `deploy/.allinone_prev` 会被清掉，
  于是下一次部署只能记到"现在已经是 0"，restore 就把形态 A 恢复成 0。marker 早就是这个位置，锚点 2026-12-10 才跟上）；
- `MODE=restore` 删掉该分支环境，dev 还会按该锚点恢复形态 A。dev_red/dev_blue 在独立 ns，不影响形态 A。

```bash
# 打包（推 Harbor 的 *-allinone 仓库；tag 与 latest）
bash deploy/build_allinone.sh
PUSH=0 bash deploy/build_allinone.sh          # 只构建验证

# 部署（人必须确认；不带 CONFIRM 会被脚本自己拒掉；BRANCH 默认 develop→dev）
MODE=dry-run IMAGE_TAG=<tag> bash deploy/deploy_allinone.sh
MODE=deploy CONFIRM=yes IMAGE_TAG=<tag> BRANCH=develop bash deploy/deploy_allinone.sh
MODE=restore CONFIRM=yes BRANCH=develop bash deploy/deploy_allinone.sh   # 回滚

# 验收
kubectl -n ci-triage port-forward svc/allinone 18080:8080
curl -s localhost:18080/readyz
for p in 8080 8101 8102 8103 8104 8105 8106 8107 8108; do
  kubectl -n ci-triage exec deploy/allinone -- curl -s -o /dev/null -w "$p %{http_code}\n" localhost:$p/healthz
done
```

Jenkins 上两条任务的默认值都是「不改变集群」：打包任务 `PUSH=true` 只推镜像；
部署任务 `MODE=status` 只读。真正上线要 `MODE=deploy` **且** `CONFIRM=yes`。

## 设计：逻辑在仓库里，Jenkins 只是遥控器

所有 docker / kubectl 的实际动作都写在仓库脚本里：

- `deploy/build_image.sh` —— 构建 + 镜像内 selfcheck + 推 Harbor（**永不 kubectl**）
- `deploy/deploy_image.sh` —— 渲染清单 + 建库/建 broker/建 Secret + apply + rollout（**永不 build**；只管 orchestrator）
- `deploy/deploy.sh` —— 二者的串联（等价于老的 `make deploy`）

Jenkinsfile 里**不写**任何构建/部署细节，只做「取码 → 调脚本 → 转述结果」。
理由只有一个：避免 Jenkins 上一份、本地一份，跑几天就漂移。本地能跑的命令，
Jenkins 跑的就是同一条。脚本结尾都会打印机器可读的 `##KEY=value`
（`##IMAGE=` `##TAG=` `##VERSION=` `##BUILD_NUMBER=` `##DIGEST=` `##GIT_SHA=` `##CONTENT_HASH=` `##RC=`），
Jenkinsfile 靠这些行拼构建描述、并把 tag 交给部署段。

**Version 与 Build Number 的口径**（细节在 `docs/operations.md` 「版本与构建号」）：

- Version 来自仓库根 `VERSION` 文件，只有人改：`make version-set V=0.9.0`（同时同步四处版本声明，拒绝回退）。
- Build Number 每次构建自动产生：`<时间>-<git 短 sha>[-dirty]-<内容哈希>`，不另立台账。
- 镜像 tag = `v<Version>-<Build Number>`。所以 `##BUILD_NUMBER=` 与 Harbor 里那个 tag 是同一个东西：
  出事时拿设置页「关于」里的构建号，`make image-for-build N=<构建号>` 就能定位那次构建的镜像与 digest。
- 构建任务的 `currentBuild.displayName` 因此带上版本（`#47 0.8.0`），description 是完整 tag。

## 装任务

```bash
export JENKINS_AUTH='jsd:<api-token>'      # token 不进仓库，只认环境变量
make jenkins-check        # 体检两个 Jenkinsfile（见下）
make jenkins-install      # 体检通过后装（幂等：没有就建，有就更新）
```

`install_jobs.sh` 有三道自保：

1. **白名单**：只允许动 `iqe-agent-orchestrator_build-image` / `iqe-agent-orchestrator_deploy-image`，
   传别的任务名直接拒。
2. **走 Script Console**：这台 Jenkins（2.587 / Jetty12）的 `POST /job/<name>/config.xml` 实测 500，
   所以脚本用 `/scriptText` + `j.updateByXml(...)`；Jenkinsfile 内容用 base64 送进去，
   避开「Groovy 字符串里套 Groovy」的转义地狱。
3. **装完自证**：让 Jenkins 把**真正存下来**的脚本算 sha256，跟源文件比；再核对参数名一个不少。
   两项任一不符就退非零。

## 体检：`make jenkins-check`

`check_jenkinsfiles.py` 拦的四类错，全是这台环境上真踩过的：

| 检查 | 踩过的坑 |
|---|---|
| Groovy 转义 | `sh '''…'''` 里写 `${USE%%\%}`，`\%` 对 Groovy 是非法转义 → **整条流水线解析失败**，报错只给个 `unexpected char: '\'` |
| sh 语法（先按 Groovy 规则还原转义，再 `bash -n`） | 远端命令**少个收尾双引号**，装上去要跑到那一步才炸 |
| Groovy 对象写进 sh | `currentBuild.description = …` 写在 `sh` 里，bash 只会回 command not found |
| 参数定义 | Declarative 的 `parameters {}` 要等**首跑**才注册；安装器直接把它写进 `config.xml`，装完就能 `buildWithParameters`。类名写成 `jenkins.model.ChoiceParameterDefinition` 时 XStream **不报错、静默丢掉整个参数**，所以必须逐个核对参数名 |

## 运行

### 构建段 `iqe-agent-orchestrator_build-image`

| 参数 | 默认 | 说明 |
|---|---|---|
| `BRANCH` | `feature/jsd_orchestrator` | 要打包的分支（必填） |
| `GIT_URL` | GitHub 仓库地址 | 公开仓库匿名可克隆 |
| `LOCAL_REPO` | 空 | **非空 = 用 jsd 上已有的克隆构建**（见「开发期：分支还没 push」） |
| `IMAGE_TAG` | 空 | 空 = 按仓库规则生成 `YYYYmmdd-HHMM-<git短sha>[-dirty]-<内容哈希12位>` |
| `PUSH` | `true` | `false` = 只构建不推 Harbor，验证用 |
| `DEPLOY_AFTER` | `false` | `true` = 构建成功后触发部署段 |
| `DEPLOY_CONFIRM` | 空 | 只有填 `yes`，交接过去的才是 `MODE=deploy`；否则是 `dry-run` |

产物：归档 `build.log`、`.built_tag`；构建描述写成 `<sha> → <tag>`；
`deploy/.last_build`（在 **jsd 上、源码目录里**）记下本次 tag/digest，供部署段默认取用。

### 部署段 `iqe-agent-orchestrator_deploy-image`

| 参数 | 默认 | 说明 |
|---|---|---|
| `MODE` | **`status`** | `status` 只看现状；`dry-run` 渲染清单 + `kubectl diff`（只读）；`deploy` 真部署 |
| `IMAGE_TAG` | 空 | `MODE≠status` 必填。回滚 = 把旧 tag 再部署一次 |
| `SETUP` | `true` | 是否一并做 broker vhost/账号、建库建表、生成 Secret；回滚时建议 `false` |
| `CONFIRM` | 空 | `MODE=deploy` 时必须原样填 `yes`，否则任务在 stage 0 直接拒（**闸门在任何 kubectl 之前**） |
| `BRANCH` / `GIT_URL` / `LOCAL_REPO` | 同构建段 | 清单和镜像要同一代，否则环境变量跟代码错位 |
| `VERIFY` | `true` | `MODE=deploy` 后盯 `/readyz` 到 `status=ready`，并检查 `nodes_version` / `degraded_config` |
| `NOTE` | 空 | 只写进构建描述，事后追溯是谁让上的 |

安全梯（三层，互相独立）：

1. 默认 `MODE=status`，误点只会读；
2. `dry-run` 全程只做 `kubectl diff`，把 diff 当结果打印（rc≤1 视为正常，diff 本来就返回 1）；
3. 真改动必须 `MODE=deploy` **且** `CONFIRM=yes`。

### 回滚

部署段每次日志开头都会打印当前 namespace 里所有 Deployment 的镜像（含不受管的 `agent-*`，
它们也在日志里，只是不会被改 = 回滚锚点），结束时（无论成败）再打印一次命令：

```
MODE=deploy  CONFIRM=yes  SETUP=false  IMAGE_TAG=<日志开头那个旧 tag>
```

镜像 tag 里带 git 短 sha 和内容哈希，`MODE=status` 还会列出 Harbor 上的历史 tag，
所以「回到上一版」永远是填一个具体 tag，而不是 `latest`。

## 开发期：分支还没 push 到 GitHub

现在（写这份文档时）GitHub 上的 `feature/jsd_orchestrator` 还停在 `96ab3fe`，
没有 `deploy/build_image.sh` / `deploy/deploy_image.sh`。此时若从 GitHub 克隆，
任务会在取码 stage **exit 3** 并明确说「把分支 push 到 GitHub，或填 LOCAL_REPO」——
不会悄悄构建出一份旧代码却打着新 tag。

过渡办法：把 `LOCAL_REPO` 填成 jsd 上已有的克隆（例如
`/home/amd/sut-target-os/python_langraph_os_demo/code`）。该克隆**只读使用**：
不 fetch、不 checkout，只取工作区内容和 HEAD。push 之后把 `LOCAL_REPO` 留空即可。

## 环境事实（踩坑记录）

- Jenkins `http://172.31.0.3:30080`（2.587 / Jetty 12）。crumb 已关。
- Pipeline 跑在 **`agent { label 'built-in' }`**，也就是 Jenkins pod 里。pod 里**没有**
  docker、没有 kubectl、没有项目目录，所以所有实际动作都通过
  `ssh -i /var/jenkins_home/.ssh/jsd_key amd@172.31.1.15`（本机 jsd）执行。
- 长任务用远端 `setsid nohup` + 轮询 `##RC=` 的写法，不占着 ssh 连接；
  轮询上限构建 240×15s、部署 200×15s。超时（rc=124）不代表远端失败，
  远端日志路径会打在 console 上（`/tmp/iqe_build_<N>.log`、`/tmp/iqe_deploy_<N>.log`）。
- **口令不进 Jenkins**：Harbor 推送账号、PG/MQ 口令由脚本自己读文件，查找顺序是
  显式 `SECRETS_ENV` → 仓库内 `deploy/secrets.env` → **`~/.secrets/iqe-agent-orchestrator.env`**。
  第三条是给 GitHub 克隆用的：`deploy/secrets.env` 已 gitignore，Jenkins 工作区里根本没有它
  （踩过：构建跑到 `docker login` 才报「缺少 HARBOR_USER」）。同一道理，`deploy_image.sh`
  找不到 `../.venv` 时会退回项目主 venv，并把 `PYTHONPATH` 钉到本次取码的源码上。
  Jenkins 侧只用了凭据 `harbor-admin-pass` 做构建预检（读 Harbor `/v2/` 与项目是否存在），失败只告警不阻断。
- Harbor `172.31.0.3:7777`，项目 `iqe-agent-orchestrator`；robot 账号
  `robot$iqe-agent-orchestrator+deploy` 只有 push 权限，它的 core API 会 403，
  所以部署前校验镜像存在用的是 registry v2 的 `HEAD /v2/<repo>/manifests/<tag>`。
- 集群：namespace `ci-triage`，清单 `deploy/k8s/{00-infra,20-orchestrator}.yaml` 归流水线管，
  `21-agents.yaml` 只作参考（不在流水线范围内，见「部署范围」），`30-allinone.yaml` 是本地单容器演示用的，
  构建脚本会**拒绝**把镜像往 `*-allinone` 仓库推。UI `http://172.31.0.3:30099`。

## 手工等价命令（不经过 Jenkins）

```bash
# 只构建不推
PUSH=0 bash deploy/build_image.sh
# 看现状（只读）
MODE=status bash deploy/deploy_image.sh
# 看会改什么（只读）
MODE=dry-run IMAGE_TAG=<tag> bash deploy/deploy_image.sh
# 真上线（会读 deploy/secrets.env，需要人确认）
MODE=deploy IMAGE_TAG=<tag> bash deploy/deploy_image.sh
```
