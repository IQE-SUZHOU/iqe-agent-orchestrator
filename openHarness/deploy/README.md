# `deploy/`（openHarness 侧）：把助手服务跑成集群里一个独立工作负载

涉及三份文件：

| 文件 | 是什么 | 状态 |
|---|---|---|
| `Dockerfile.dsh-ops` | 把 `openHarness/`（`runtime/` 入口 + `profiles/` + `skills/`）打成镜像 | 已写，**未构建** |
| `k8s-dsh-ops.yaml` | Deployment `dsh-ops` + ClusterIP Service `dsh-ops`（端口 3401，namespace `ci-triage`） | 已写，**未 apply** |
| `README.md` | 本文件：上线前必须解决的事项与验收方法 | — |

同目录里原有的 `dsh-webops.service`（systemd 本机常驻）与 `verify-exposure.sh`（本机暴露面自查）与本次无关，不动。

**形态已改（2026-12-10 用户口径）：助手并入 all-in-one 镜像，跑在同一个容器里** —— 落点是
`deploy/allinone/Dockerfile` 的 DSH 助手块 + `deploy/allinone/entrypoint.sh` 第 3.5 节。
本目录的 `Dockerfile.dsh-ops` + `k8s-dsh-ops.yaml` 保留为**备选形态**（独立工作负载），
下面第 1 节写的是"当初为什么想分开"以及合并之后每一条怎么落地。

---

## 1. 形态：主形态 = 并入 all-in-one 同容器；本目录这份 = 备选（独立 Deployment）

原先分体的三条理由，合并后各自的等价实现：

- **探针不绑死**：容器的 readiness 仍然只看编排层自己的 `/readyz`，助手的健康不进探针。助手健康走 `GET /api/chat/health`（编排层代理到助手的 `/health`）——它坏了在界面上看得见，但不会把 Pod 判成 NotReady。
- **爆炸半径**：助手**不进 entrypoint 的 `PIDS`**。编排层 / PG / RabbitMQ 任一退出 → 容器停；助手退出 → entrypoint 的看门狗原地拉起（最多 6 次，间隔 5 秒），不把整个环境（含 PG 数据）带进重启循环。
- **资源画像**：同容器共用 Pod 的 limits（编排层 2 CPU / 3Gi），助手用 `DSH_MAX_CONCURRENT=1` 限自己的推理并发，不再单开一份 Pod 配额。
- **不暴露端口**：助手 bind `127.0.0.1:3401`（entrypoint 写死），不进 Service、不给 NodePort —— 与分体方案同一个口径：助手端口一旦落到节点上，等于把工具闸门挪到用户能直接访问的位置。
- **合并换来的实收益**：问数的 `IQE_PG_DSN` 直接就是 `127.0.0.1:5432`。分体时 all-in-one 的 PG 只对内容器监听，别的 Pod 连不上（`ci-triage` 的 Service 只有 8080/5672/15672），这条当时是卡住的。
- **凭据**：Secret 名 `dsh-assistant`（键 `token`），由 `deploy/allinone_env.sh` 的 `ensure_ns_infra` 自动生成。必须自动生成：清单里 `secretKeyRef` 缺这份时 Pod 直接卡 `ContainerCreating`，比"助手不可用"严重得多。

## 2. 构建

```bash
# 上下文 = openHarness/ 目录本身（Dockerfile 里 COPY 的是 profiles/ skills/ runtime/bin/dsh）
docker build -f openHarness/deploy/Dockerfile.dsh-ops openHarness \
  -t 172.31.0.3:7777/iqe-agent-orchestrator/dsh-ops:<TAG>
```

三条**构建前置**（现在都不成立，先解决再 build）：

1. **`openHarness/runtime/bin/dsh` 必须存在于构建上下文。** `openHarness/.gitignore` 排除了 `runtime/`（它是 `openHarness/scripts/build-runtime.sh` 的产物，约 83 MB）。本 Dockerfile 只要它的**三行入口**，依赖树改由镜像里的 npm 层生成，所以只需要这个文件在：`bash openHarness/scripts/build-runtime.sh webfetch-min ./openHarness/runtime`（只为了生成入口与一份最小依赖，之后 npm 层会重装）。
2. **npm 层需要 registry 可达**（公网 npmjs 或内网镜像）。离线环境改走 Dockerfile 里注释的兜底路线：`COPY runtime/ ./runtime/`，前提是本地已用 `build-runtime.sh` 生成完整 `runtime/node_modules`。
3. **基座 `node:22-slim` 从公网拉**：集群侧节点没有出网代理。构建在能出网的开发机上做（与 `deploy/build_image.sh` 同一前提），或先把 node 基座镜像 mirror 到 Harbor 再改 `FROM`。

版本口径沿用仓库既有约定（`deploy/build_image.sh`：版本唯一出处是仓库根 `VERSION`，当前 `0.8.0`；`TAG=v${VERSION}-${BUILD_NUMBER}`）：
- Jenkins 里构建：`TAG=v0.8.0-${BUILD_NUMBER}`
- 手工构建：`TAG=v0.8.0-$(git rev-parse --short HEAD)`（工作区脏就加 `-dirty`）
- ⚠️ **不要用可重复推送的同名 tag**：`imagePullPolicy: IfNotPresent` + 节点上已缓存的同 tag = 你以为更新了，pod 里跑的还是旧镜像。要重推就换 tag（这条坑在 `k8s-service-release` 里已沉淀）。

## 3. 推送 Harbor 与拉取凭据

- 目标仓库：`172.31.0.3:7777/iqe-agent-orchestrator/dsh-ops`（与编排层同一个 **项目** `iqe-agent-orchestrator`）。Harbor 是 **HTTP:7777**（insecure registry）。
- **未解决**：这个项目的**推送权限**没验证过——我这一轮没有跑任何 Harbor/kubectl 命令（本轮只写文件）。上线前需要：项目里存在 `dsh-ops` 仓库、推送账号有 push 权限（robot 账号见 `harbor-registry` 技能）。
- 拉取凭据 `secret/harbor-pull`：**`ci-triage` 里已经有**（`deploy/k8s/20-orchestrator.yaml`、`21-agents.yaml`、`30-allinone.yaml` 都在用它；`deploy/allinone_env.sh` 会把它从 `ci-triage` 复制到新 ns）。所以 `imagePullSecrets: [{name: harbor-pull}]` 在本 ns 不用新建。
- **调度约束必须补**（当前 `k8s-dsh-ops.yaml` 里**没有**）：只有 `dell-r7625` 与 `jsd` 配了 Harbor 的 insecure registry，新节点 `d-001-g2-gfx1151` 没配 → `ErrImagePull("server gave HTTP response to HTTPS client")`；而 `jsd` 有 DiskPressure，新建 pod 会被立刻驱逐。照 `21-agents.yaml` / `30-allinone.yaml` 的写法钉 `kubernetes.io/hostname In [dell-r7625]`。

## 4. Secret：需要哪些键名

清单里用 `valueFrom.secretKeyRef`，**清单本身不出现任何真值**。约定一个 generic Secret `dsh-ops-secret`（namespace `ci-triage`）：

| 键名 | 喂给哪个环境变量 | 是什么 |
|---|---|---|
| `token` | `DSH_TOKEN` | 助手 HTTP 侧的访问 token（对应 profile `web-integration.tokens` 里那一份）。**readiness 探针用的就是它** |
| `pg_dsn` | `IQE_PG_DSN` | 虚拟主机问数用的 Postgres 连接串（`postgresql://user:pass@host:5432/iqe`）。助手侧没有任何工具能读环境变量，所以口令只到宿主层为止 |
| `model_base_url`（可选，建议） | `DSH_MODEL_BASE_URL` | 模型地址。现在清单里是明文值；把它挪进 Secret 更干净（地址本身不是秘密，但和 key 成对管理省事） |
| `model_api_key`（可选） | `DSH_MODEL_API_KEY` | 模型 provider 的 key。若模型侧不要 key 就省略 |

创建示例（值由运维填，别写进仓库）：
```bash
kubectl -n ci-triage create secret generic dsh-ops-secret \
  --from-literal=token='<随机串>' \
  --from-literal=pg_dsn='postgresql://<user>:<pass>@<host>:5432/iqe' \
  --from-literal=model_base_url='http://<模型服务>.<ns>.svc:8090/v1'
```

✅ **已经接通**：profile 现在读环境变量，不再是字面量——`baseURL: process.env.DSH_MODEL_BASE_URL`、`allowHosts: process.env.IQE_ORCH_HOST`、`databases[0].dsn: process.env.IQE_PG_DSN`、`tokens: process.env.DSH_TOKEN.split(',')`、`maxConcurrent: process.env.DSH_MAX_CONCURRENT`、`customSkillDirs: process.env.DSH_IQE_SKILLS`、`workspaceRoot: process.env.DSH_WORKSPACE`、`webserver.host: process.env.DSH_BIND_HOST`。清单里给的名字与之对齐。

两个容易踩的点：
- **`DSH_TOKEN` 为空 = 免鉴权 + 只允许 loopback**（profile 里 `tokens` 空数组的语义）。所以生产必须给真 token；顺带说明：token 为空时"不带凭据的 readiness"反而能过，别把这条当成"探针不用带头"的依据。
- `DSH_IQE_SKILLS` / `DSH_WORKSPACE` **必须给**：profile 的兜底是相对路径（`openHarness/skills`、`openHarness`），在镜像 `WORKDIR=/app/openHarness` 下会算成 `/app/openHarness/openHarness/skills`（不存在）→ 技能加载不到。

## 5. 探针与 token 的坑（最容易把 Pod 卡成永远 NotReady）

- **token 非空时，不带凭据的健康检查会 401**：助手 `/health` 要 `Authorization: Bearer <token>`。readiness 若不带这个头，容器**永远不会 Ready**（Service 也永远没有 endpoint），现象是"pod Running 但 NotReady、调用方 connection refused"。
- kubelet 的 `httpGet.httpHeaders` 只接受**字面量**，不能 `valueFrom`。所以清单里那行 `Bearer REPLACE_WITH_TOKEN_PLACEHOLDER` 必须替换成真实 token 才能 apply —— 而真值不能提交进仓库。两条出路：
  1. 部署时用脚本注入（照 `deploy/allinone_env.sh` 那种"清单里留占位、部署脚本改写"的做法）；
  2. 把 readiness 换成 **exec 探针**，从容器环境里读 token：`node:22-slim` **没有 curl/wget**，只能用自带的 Node 18+ 全局 `fetch`，例如
     `command: [node, -e, "fetch('http://127.0.0.1:3401/health',{headers:{authorization:'Bearer '+process.env.DSH_TOKEN}}).then(r=>process.exit(r.ok?0:1)).catch(()=>process.exit(1))"]`
- **liveness 用 `tcpSocket: 3401`**：存活判定故意不带凭据——token 配错时 readiness 已经把流量挡住了，不该让 kubelet 反复重启一个"其实活着"的进程。
- readiness 的 `initialDelaySeconds` 要给够（进程要装载 profile、连模型、起 HTTP）；`failureThreshold` 别太激进。

## 6. 运行态与存储

- `emptyDir` 挂 `/data/dsh-home`，**带 `sizeLimit: 512Mi`**：DSH 的 home（会话、缓存、日志）落在这里。有意设上限——它长疯了要撑爆的是这个 emptyDir，不是节点根盘（`/data` 写满是集群侧的老坑）。
- **会话不持久**是有意取舍：Pod 重建（升级、驱逐、节点重启）= 会话上下文清零。要持久化再换成 PVC，但先想清楚"助手记得上次对话"是否真是需求。
- 镜像里的 `DSH_HOME=/app/openHarness`（`--profile <名字>` 解析的是 `$DSH_HOME/profiles/<名字>`），`HOME` 由清单给成 `/data/dsh-home`。若把 `DSH_HOME` 改成 `/data/dsh-home`，`emptyDir` 会把镜像里烘进去的 `profiles/` 遮掉，`--profile` 就找不到 profile —— 要那么做就得加 initContainer 先 `cp` 一份。
- `replicas: 1` + `strategy: Recreate`：模型只有一个推理槽，会话上下文在进程内存里。滚动更新会让新旧两套上下文交错，所以直接重建。

## 7. profile 侧现状与仍需确认的三件事（本轮没动 `profiles/**`）

**已经接通**：`profiles/webfetch-webapi/cordis.patch.yml` 现在读环境变量，不再是字面量——`baseURL ← DSH_MODEL_BASE_URL`、`allowHosts ← IQE_ORCH_HOST`、`databases[0] = {alias: orch, kind: postgres, dsn ← IQE_PG_DSN, readOnly: true, maxRows: 50}`、`tokens ← DSH_TOKEN`、`maxConcurrent ← DSH_MAX_CONCURRENT`、`customSkillDirs ← DSH_IQE_SKILLS`、`workspaceRoot ← DSH_WORKSPACE`、`webserver.host ← DSH_BIND_HOST`。清单里的变量名与之对齐（见 §4）。

仍需确认的三件事：

1. **`DSH_BIND_HOST=0.0.0.0` 必须显式给**（本轮已补进 `k8s-dsh-ops.yaml`）。兜底是 `127.0.0.1`：容器里只监听回环 = Service 有 endpoint 也连不上，现象是"pod Running/Ready 但 Connection refused"。
2. **`DSH_IQE_SKILLS` / `DSH_WORKSPACE` 必须给**：profile 的兜底是相对路径（`openHarness/skills`、`openHarness`），在镜像 `WORKDIR=/app/openHarness` 下会算成 `/app/openHarness/openHarness/skills`（不存在）→ 技能加载不到、会话工作区落错地方。
3. **写护栏的放行名单必须与技能一致**（本轮核过，是对上的）：`siteops-write-guard` 现在是**白名单**口径——`allowWrites` 七条正是 G1 那七条（逐条 `method + path 正则`）；`denyAlways` 覆盖 G2（含 `DELETE` 任意路径）；`auditWrites: true` 每次 ALLOW/DENY 都留审计行。**不在名单里的写一律拒**，包括语义无害的 `POST /api/agents/contracts/validate`（技能里已按"会被拒"写）。

另外：容器里**不要设 `DSH_SITEOPS_ALLOW_WRITES=1`**。它是旧口径（`denyMethods` 一刀切）的逃生开关，对 G1 无意义、对 `denyAlways` 无效；在生产容器里设它只会把闸门口径搅混。G1 的"先复述、等确认、后验收"靠技能纪律，不靠这个开关。

顺带两条对齐（2026-12-10 线上撞过之后重写；原先那句「技能里『唯一可用主机由宿主注入』在集群形态下才是真的」正是这次事故的源头）：

- `allowHosts` 只有一个值，而且随形态变：助手并入编排层同一个 pod 之后是 `127.0.0.1:8080`（容器回环，最短路径），独立部署才是 `allinone:8080` / `orchestrator:8080`。它由 `IQE_ORCH_HOST` 注入，不从文件里读——同一份 profile 要在两种形态下复用。
- 技能文档里的 `<BASE>` 由 [scripts/render-skills.sh](../scripts/render-skills.sh) 在启动时替换成上面那个真实地址：容器入口（`deploy/allinone/entrypoint.sh`）与本机 `scripts/start-webapi-iqe.sh` 调同一支脚本，产物落在可写目录，`DSH_IQE_SKILLS` 指过去；换不干净就不落地，退回镜像里那份技能树。**这条不能理解成"模型会自己去换"**：这个运行时里助手只有 `skill` + `web_fetch`，「编排层在哪」除了写进它读到的文本没有别的通道告诉它。留占位符，它就照文档给的形状拼了一个 `orchestrator:8080`，被 fence 拒（`Error: host "orchestrator" is not in siteops allowHosts`），那一轮 API 侧的身份自证整段丢掉，只剩问数那条路能走。被拒时 fence 现在会把放行的主机列出来（`tests/siteops-allow-hosts.test.mjs` 钉着）——那是第二次兜底，不是替代注入。

## 8. 验收（真正 apply 之后，按顺序做）

```bash
# 1) 落在哪个节点、拉镜像成功没（失败先看这里，见 §3 的调度约束）
kubectl -n ci-triage get pod -l app=dsh-ops -o wide

# 2) Ready 没（NotReady 九成的原因是 §5 的 token 头）
kubectl -n ci-triage rollout status deploy/dsh-ops
kubectl -n ci-triage describe pod -l app=dsh-ops | sed -n '/Conditions/,/Events/p'

# 3) 集群内可达（先 port-forward，再按真实调用路径打）
kubectl -n ci-triage port-forward svc/dsh-ops 3401:3401 &
curl -s -o /dev/null -w '%{http_code}\n' -H "authorization: Bearer $TOKEN" http://127.0.0.1:3401/health   # 期望 200
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3401/health                                      # 期望 401（DSH_TOKEN 非空时）
# 编排层 pod → 助手服务名这条真实链路，另外单独验一次（allinone 镜像里有没有 curl 未核实，用 python 更稳）：
kubectl -n ci-triage exec deploy/allinone -- python3 -c \
  "import os,urllib.request;r=urllib.request.urlopen('http://dsh-ops:3401/health',timeout=5);print(r.status)"

# 4) 功能验收：走编排层那条线，不直连助手
#    POST /api/chat → 会话完成后，回答里的每个数字都应能回到 GET /api/tasks?limit=20 这类只读接口对上
```

判定标准（缺一条就不算上线成功）：Pod Ready；带 token 打 `/health` 回 200、不带 token 回 401（**前提是 `DSH_TOKEN` 非空**；为空时 profile 的 `tokens: []` 语义是"只允许 loopback 且免鉴权"，那 401 不会出现——这本身就是配置不对的信号）；`/api` 侧一次问答能给出带来源接口的数字；`GET /readyz`（编排层）的 `nodes_version` 在问答前后没变（证明没把实例搞混）。

回滚：`kubectl -n ci-triage rollout undo deploy/dsh-ops`；或直接删这条工作负载（它不持有业务数据，`emptyDir` 里只有会话缓存）：
```bash
kubectl -n ci-triage delete deploy/dsh-ops svc/dsh-ops
```

## 9. 已知不确定（别当成已验证）

- Harbor 项目 `iqe-agent-orchestrator` 对 `dsh-ops` 这个仓库的**推送权限**：未验证（本轮不跑 Harbor/kubectl/docker 任何命令）。
- 集群内模型服务的服务名与端口（清单里的 `llama-server-service.ai-inference.svc:8090`）：**没有从集群核实**。本轮只核实了前提的一半——profile 的原值 `http://172.31.1.15:8091/v1` 在 Pod 内不可达（清单注释里的既有结论）。
- `docker build` 没有实跑：`runtime/bin/dsh` 是否存在于构建上下文、npm 层能否在该机器上装起来，都未验证。npm 层顶层版本钉在 `@deepseek-ai/dsh@0.2.0-rc.2`（与本机 `runtime/node_modules` 里的版本一致，含 `dsh-base` / `dsh-host-webserver` 同版），**lock 是构建期生成的**，不是仓库里的 lock。
- 助手 `/health` 的确切响应形状、以及"无 token 时到底 401 还是 loopback 免鉴权"的具体分支：依据是 `openHarness/QUICKSTART.md` 与 profile 的 `tokens` 语义，本轮未实跑。
- **本轮核过的事实**（可以直接依赖）：`harbor-pull` 在 `ci-triage` 已存在；本 ns 的其它清单都钉 `dell-r7625`（Harbor insecure registry + jsd 有 DiskPressure）；`siteops-write-guard` 的 `allowWrites` 七条 = 技能里的 G1 七条、`denyAlways` = G2 全集（含任意 `DELETE`）、`denyOtherTools` 默认 false、`allowTools` 默认 `web_fetch, skill`；不在名单的写会被拒。
- 一处接口层面的疑问：`chat_api.py` 里有 `POST /api/chat` 与 `GET /api/chat/health`，它们不在编排层那份 49 条 `/api` 清单里（`app.py:46` 有 import）。本轮没有把这两条写进技能目录——需要 owners 确认它们是不是这条线的正式入口。
