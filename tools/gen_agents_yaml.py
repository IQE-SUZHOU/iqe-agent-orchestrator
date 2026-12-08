#!/usr/bin/env python3
"""从 bus-queues.json 的 modes 表生成 deploy/k8s/21-agents.yaml（参考实现，不由流水线 apply）。

为什么要有这个生成器：这份清单是给**业务团队**看的接入样例（"一个进程只消费哪条队列、
用哪个账号、绑哪个 key"）。手工维护它，就会在拆 mode 的这一次悄悄漂成
"8 个 Deployment / stage 级账号"，而读者照着它接，接出来的东西横跨两条队列。
清单只该有一处：bus-queues.json。

用法：
    python tools/gen_agents_yaml.py          # 写文件
    python tools/gen_agents_yaml.py --check  # 不一致就退出 1（make gen-check 用）
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "orchestrator" / "src"))

from iqe_orchestrator.common import bus_config  # noqa: E402

OUT = REPO / "deploy" / "k8s" / "21-agents.yaml"

IMAGE = "172.31.0.3:7777/iqe-agent-orchestrator/iqe-agent-orchestrator:IMAGE_TAG"

#: 个别 stage 的演示开关，写在 Deployment 而不是 ConfigMap 里（各 stage 取值不同）。
STAGE_EXTRA_ENV: dict[str, list[tuple[str, str]]] = {
    "reproduction": [("REPRO_MAX_RUNS", "3")],
    "ticketing": [("TICKET_BACKEND", "jira-mock")],
}

HEADER = """# 12 个 Agent（**一个 mode 一个 Deployment**）：monitor.scan / triage.classify /
# reviewer.gate1|gate2|gate3 / remediation.fix / reproduction.evidence|verify /
# regression.check|bisect / ticketing.create / reporting.case。
# 各自独立 Deployment / 独立 broker 账号 / 独立命令队列+回传队列，互不直连（星型拓扑，只经编排层）。
#
# 为什么按 mode 拆而不是一个 stage 一个进程里 if/else 分发：
# 跨团队对接靠"字段约定"是拦不住人的 —— A 团队把 gate2 的活干成了 gate3 的结论，
# 报文每个字段都合法。按 mode 拆之后边界落在 broker 权限上：ci_agent_reviewer_gate1 的
# read 权限只有 q.agent.reviewer.gate1，它**连**不上 gate2 的队列；回传串了 mode，
# 消费端对账直接 nack 进 q.dlq。详见 docs/architecture/12-队列按mode拆分与跨团队强制边界.md。
#
# 三处必须一起改的东西（本文件由 tools/gen_agents_yaml.py 从 bus-queues.json 生成，别手改）：
#   1) env AGENT_MODE        —— 进程自己认领哪个 mode，取不到就拒绝启动
#   2) secretKeyRef AMQP_<STAGE>_<MODE> —— 一个 mode 一个账号（ci_agent_<stage>_<mode>）
#      （Deployment 名字用连字符 agent-<stage>-<mode>：点也合法，但 kubectl 里要转义，没必要）
#   3) selector 里的 mode 标签 —— 少了它，reviewer 三个 Deployment 的 selector 互相重叠，
#      谁抢到谁的 Pod 完全看运气（这正是拆分要消灭的那类"看起来在跑"故障）
#
# ⛔ 已下线（2026-11-30，已定）：mock agent **不再由本项目部署**，后续由各业务自主对接自己的实现。
#   集群 ci-triage 里原来的 agent-* Deployment 已 scale 0 → 删除，Namespace 现在只剩
#   orchestrator + ci-triage-ui(30099)；没有 per-agent Service，删它们不影响任何服务发现。
#   同时 00-infra.yaml 的 SCHEDULER_ENABLED 已置 "false"（没 agent 接活，定时扫描只会产出
#   必然失败的 case）。业务接入后自行改回 "true"，或直接 POST /api/scan 触发。
#   删除前的完整快照：jsd 机器 /home/amd/.backups/ci-triage-agents-20261130/*.yaml。
#
# ⚠ 历史现状：Agent 早已不在流水线范围内 ——
#   deploy/deploy_image.sh 只 apply 00-infra.yaml + 20-orchestrator.yaml，
#   既不 apply 本文件，也不滚动 / 删除集群里现存的 agent-* Deployment。
#   这份清单留作**参考实现**（协议 / 队列 / 账号划分的样例），不要 apply 到线上：
#   apply 会把 12 个 mock agent 重新拉起来，与业务自己的实现抢同一批队列。
#   ⚠ 2026-12-08 起编排层镜像不再含 agents：本清单里的 image 行只是占位样式，
#   真要 apply 必须换成自己构建的 agents 镜像（agents/ 目录独立打包）。
#   本地开发仍可用（scripts/run_local.sh，连同一个 broker）。
"""

BLOCK = """---
apiVersion: apps/v1
kind: Deployment
metadata:
  name: agent-{stage}-{mode}
  namespace: ci-triage
  labels:
    app: ci-triage-agent
    stage: {stage}
    mode: {mode}
    app.kubernetes.io/part-of: ci-triage-demo
spec:
  replicas: 1
  strategy:
    type: Recreate
  selector:
    matchLabels:
      app: ci-triage-agent
      stage: {stage}
      mode: {mode}
  template:
    metadata:
      labels:
        app: ci-triage-agent
        stage: {stage}
        mode: {mode}
        app.kubernetes.io/part-of: ci-triage-demo
    spec:
      imagePullSecrets:
        - name: harbor-pull
      # 调度约束：只有 dell-r7625 与 jsd 配了 Harbor 的 insecure registry（HTTP:7777）；
      # 新节点 d-001-g2-gfx1151 没配 → ErrImagePull("server gave HTTP response to HTTPS client")。
      # jsd 当前 DiskPressure=True（新建 pod 立刻被 Evicted），所以只用 dell-r7625。
      # 不改节点配置，用调度约束绕开——生产上应给节点补齐 certs.d 配置。
      affinity:
        nodeAffinity:
          requiredDuringSchedulingIgnoredDuringExecution:
            nodeSelectorTerms:
              - matchExpressions:
                  - key: kubernetes.io/hostname
                    operator: In
                    values:
                      - dell-r7625   # 实测：Harbor 可拉 + 无 DiskPressure（jsd 有磁盘压力会被驱逐）
      containers:
        - name: agent-{stage}-{mode}
          image: {image}
          command: ["ci-agent-{stage}"]
          envFrom:
            - configMapRef:
                name: ci-triage-config
            - secretRef:
                name: ci-triage-credentials
          env:
            - name: SVC
              value: agent-{mode_key}
            # 一个进程只认领一个 mode：runtime 用它去 passive 声明 q.agent.<stage>.<mode>，
            # 账号没那条队列的权限就是 ACCESS_REFUSED 起不来，不会"随便挑一个 mode 跑"。
            - name: AGENT_MODE
              value: {mode}
            - name: AMQP_URL
              valueFrom:
                secretKeyRef:
                  name: ci-triage-credentials
                  key: AMQP_{secret}
{extra}          ports:
            - name: http
              containerPort: 8080
          readinessProbe:
            httpGet:
              path: /readyz
              port: 8080
            initialDelaySeconds: 3
            periodSeconds: 5
          livenessProbe:
            httpGet:
              path: /healthz
              port: 8080
            initialDelaySeconds: 15
            periodSeconds: 15
          resources:
            requests:
              cpu: 50m
              memory: 128Mi
            limits:
              cpu: 500m
              memory: 320Mi
          securityContext:
            runAsNonRoot: true
            allowPrivilegeEscalation: false
          volumeMounts:
            - name: work
              mountPath: /var/lib/ci-triage
      volumes:
        - name: work
          emptyDir: {{}}
"""


def render() -> str:
    parts = [HEADER]
    for mode_key in bus_config.mode_keys():
        stage, _, mode = mode_key.partition(".")
        extra = "".join(
            f'            - name: {name}\n              value: "{value}"\n'
            for name, value in STAGE_EXTRA_ENV.get(stage, [])
        )
        parts.append(
            BLOCK.format(
                mode_key=mode_key,
                stage=stage,
                mode=mode,
                # reviewer.gate2 → REVIEWER_GATE2：Secret 键将来是 envFrom 注入的环境变量名，
                # 带点的名字 kubelet 会当 InvalidVariableNames 跳过（Pod 起来了但读不到 AMQP_URL）。
                secret=f"{stage}_{mode}".upper(),
                image=IMAGE,
                extra=extra,
            )
        )
    return "".join(parts)


def main() -> int:
    check = "--check" in sys.argv[1:]
    want = render()
    have = OUT.read_text(encoding="utf-8") if OUT.exists() else ""
    if check:
        if want != have:
            print(
                f"[agents-yaml] {OUT.relative_to(REPO)} 与 bus-queues.json 的 modes 表不一致"
                "，跑 `python tools/gen_agents_yaml.py` 重生成"
            )
            return 1
        print(f"[agents-yaml] ok：{len(bus_config.mode_keys())} 个 mode Deployment")
        return 0
    OUT.write_text(want, encoding="utf-8")
    print(
        f"[agents-yaml] 已生成 {OUT.relative_to(REPO)}（{len(bus_config.mode_keys())} 个 mode Deployment）"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
