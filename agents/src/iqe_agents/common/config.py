"""全局配置：全部来自环境变量，便于 7 个部署单元用同一镜像不同 env 运行。

路径类默认值走 :mod:`common.paths`（包内 ``common/data/``），不再依赖“源码目录就是仓库根”。
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from . import paths


def _s(name: str, default: str) -> str:
    v = os.environ.get(name)
    return default if v is None or v == "" else v


def _i(name: str, default: int) -> int:
    try:
        return int(_s(name, str(default)))
    except ValueError:
        return default


def _f(name: str, default: float) -> float:
    try:
        return float(_s(name, str(default)))
    except ValueError:
        return default


def _b(name: str, default: bool) -> bool:
    return _s(name, "true" if default else "false").strip().lower() in ("1", "true", "yes", "on")


#: AMQP 连接的出厂默认值。单独一个常量，因为管理 API 的账号与 vhost 也从这里派生
#: （见 :func:`_amqp_part`），两处默认串不一致就会一个连 vhost ``ci``、另一个查 ``/``。
DEFAULT_AMQP_URL = "amqp://guest:guest@127.0.0.1:5672/ci"


def _amqp_part(name: str, default: str) -> str:
    """从 AMQP_URL 里抠一段（用户名 / 口令 / vhost），抠不到就用 default。

    管理 HTTP API 与 AMQP 用的是同一套账号，没必要再配一遍 MQ_MGMT_USER/PASS；
    只在「管理端口映射不同」或「想用一个只读账号看拓扑」时才显式覆盖。
    注意兜底用的是 :data:`DEFAULT_AMQP_URL` 而不是空串 —— 留空会让 vhost 解析成 ``/``，
    管理 API 于是去查一个空 vhost，页面上所有队列都显示「不存在」。
    """
    from urllib.parse import unquote, urlparse

    try:
        info = urlparse(_s("AMQP_URL", DEFAULT_AMQP_URL))
    except ValueError:
        return default
    if name == "user":
        val = unquote(info.username or "")
    elif name == "pass":
        val = unquote(info.password or "")
    else:  # vhost：URL path 去掉开头的 '/'；'//' 才是真的名叫 '/'
        val = unquote((info.path or "").lstrip("/"))
    return val or default


def _mgmt_default_url() -> str:
    """没配 ``MQ_MGMT_URL`` 时的兜底：host 取 ``AMQP_URL`` 的 host，端口取 ``MQ_MGMT_PORT``（默认 15672）。

    管理口和 AMQP 口必须是同一个 broker，否则 Event Bus 页 / 大屏显示的是「另一个集群的队列」，
    而投递发生在手上这个 —— 这正是「换台机器看到的队列数不一样」的成因之一。
    """
    from urllib.parse import urlparse

    host = ""
    try:
        host = urlparse(_s("AMQP_URL", DEFAULT_AMQP_URL)).hostname or ""
    except ValueError:
        host = ""
    port = _s("MQ_MGMT_PORT", "15672") or "15672"
    return f"http://{host or '127.0.0.1'}:{port}"


#: L4 故障注入崩溃点词表（doc 16 §5.1 四观测点）：发命令后 / 落 decision 后 /
#: 业务写入前 / finish_pause 前。词表与开关 ``crash_point`` 同住这里，是为了让
#: 「能崩在哪」与「崩了怎么恢复」（graph.md）在同一屏对得上；非法值在
#: :meth:`Config.__post_init__` fail-fast——拼错的点会让故障注入静默不命中。
CRASH_POINTS: frozenset[str] = frozenset(
    {"after_dispatch", "after_decision", "before_artifacts", "before_finish_pause"}
)


@dataclass
class Config:
    """演示用配置（设计文档 design/05 §4 的旋钮）。"""

    svc: str = field(default_factory=lambda: _s("SVC", "unknown"))
    app_env: str = field(default_factory=lambda: _s("APP_ENV", "demo"))

    # --- 基础设施（复用集群现有服务）---
    amqp_url: str = field(default_factory=lambda: _s("AMQP_URL", DEFAULT_AMQP_URL))
    # Event Bus 配置页需要读 broker 现值（队列绑定 / 深度 / prefetch / 消费者 / 账号），
    # 这些只有 RabbitMQ 管理 HTTP API 有，AMQP 连接本身拿不到。
    # 本地 ci-dev-infra 把 15672 映到宿主 15673，容器里则是 15672，所以端口要能覆盖。
    # 默认值跟 AMQP_URL 的 host 走（端口仍是 15672，可用 MQ_MGMT_PORT 覆盖）：
    # 写死 127.0.0.1 会踩两个坑——① 本机有 kubectl port-forward 占着 15672，读回来的是别人的
    # broker，队列数与真实拓扑对不上；② AMQP 指向远端时管理口还留在本地，页面永远显示「队列不存在」。
    mq_mgmt_url: str = field(default_factory=lambda: _s("MQ_MGMT_URL", _mgmt_default_url()))
    mq_mgmt_user: str = field(
        default_factory=lambda: _s("MQ_MGMT_USER", _amqp_part("user", "guest"))
    )
    mq_mgmt_pass: str = field(
        default_factory=lambda: _s("MQ_MGMT_PASS", _amqp_part("pass", "guest"))
    )
    mq_vhost: str = field(default_factory=lambda: _s("MQ_VHOST", _amqp_part("vhost", "/")))
    pg_dsn: str = field(
        default_factory=lambda: _s("PG_DSN", "postgresql://postgres@127.0.0.1:5432/ci_triage")
    )

    # --- 路径（默认在包内 common/data/，可用 DATA_DIR 或逐项 env 覆盖）---
    schemas_dir: str = field(
        default_factory=lambda: str(paths.resource_dir("SCHEMAS_DIR", "schemas"))
    )
    fixtures_dir: str = field(
        default_factory=lambda: str(paths.resource_dir("FIXTURES_DIR", "fixtures"))
    )
    workflows_dir: str = field(
        default_factory=lambda: str(paths.resource_dir("WORKFLOWS_DIR", "workflows"))
    )
    plans_dir: str = field(default_factory=lambda: str(paths.plans_dir()))

    # --- 编排上限 ---
    stage_timeout_s: float = field(default_factory=lambda: _f("STAGE_TIMEOUT_S", 30.0))
    stage_max_attempts: int = field(default_factory=lambda: _i("STAGE_MAX_ATTEMPTS", 2))
    max_review_loops: int = field(default_factory=lambda: _i("MAX_REVIEW_LOOPS", 2))
    max_plan_steps: int = field(default_factory=lambda: _i("MAX_PLAN_STEPS", 24))
    orch_prefetch: int = field(default_factory=lambda: _i("ORCH_PREFETCH", 64))
    max_inflight_tasks: int = field(default_factory=lambda: _i("MAX_INFLIGHT_TASKS", 4))
    recursion_limit: int = field(default_factory=lambda: _i("RECURSION_LIMIT", 40))
    ttl_ms: int = field(default_factory=lambda: _i("TTL_MS", 900_000))
    # A3 启动恢复扫描（设计稿 §5.2）：默认关闭，开启后重启时续跑有 checkpoint 的非终态 task
    resume_on_start: bool = field(default_factory=lambda: _b("RESUME_ON_START", False))
    # 评审暂停（设计稿 §6）：per-task 定点断点，默认关；关闭时断点行被忽略（R0）
    review_pauses_enabled: bool = field(
        default_factory=lambda: _b("REVIEW_PAUSES_ENABLED", False)
    )
    # 慢动作旋钮：每步派发前 sleep 的秒数，给人手在检查点页设断点留时间窗
    # （巡检一轮秒级跑完，断点来不及挂——2026-12-10 用户实测）。0 = 零开销（R0 同款保证）；
    # demo/dev 旋钮，生产必须保持 0。env 启动时定型，改了要重启编排进程。
    review_step_delay_s: float = field(default_factory=lambda: _f("REVIEW_STEP_DELAY_S", 0.0))
    # 崩溃注入点（L4 故障注入，doc 16 §5.1 四观测点）：CRASH_POINT=after_dispatch /
    # after_decision / before_artifacts / before_finish_pause，钩子命中即 SIGKILL 自杀
    # （等价 kill -9，不走 graph_crash 兜底）。空 = 关闭，钩子点只剩一次字符串比较（零开销）。
    # env 启动时定型；重启恢复时必须清掉它，否则同一点会再次崩溃（测试用它控制只崩一次）。
    crash_point: str = field(default_factory=lambda: _s("CRASH_POINT", ""))

    def __post_init__(self) -> None:
        # L4 故障注入开关 fail-fast：拼错的崩溃点等于「以为武装了其实没崩」，
        # 与其静默不命中，宁可启动即炸。
        if self.crash_point and self.crash_point not in CRASH_POINTS:
            raise ValueError(
                f"CRASH_POINT 非法：{self.crash_point!r}"
                f"（合法值：{sorted(CRASH_POINTS)}，或空串=关闭）"
            )

    # --- 计划层 ---
    plan_mode: str = field(default_factory=lambda: _s("PLAN_MODE", "auto"))  # auto|strict|llm_only
    #: 画布接管执行（doc 03）：on = DB 里 active 的画布编译版本进入计划选择链首位
    #: （钉住 > 画布 active > registry YAML > builtin/LLM）；off = 回到旧行为（安全阀）。
    canvas_takeover: bool = field(default_factory=lambda: _b("CI_CANVAS_TAKEOVER", True))
    plan_llm_endpoint: str = field(default_factory=lambda: _s("PLAN_LLM_ENDPOINT", ""))
    plan_model: str = field(default_factory=lambda: _s("PLAN_MODEL", "mock-planner/v1"))
    plan_mock_enabled: bool = field(default_factory=lambda: _b("MOCK_LLM_ENABLED", True))
    plan_mock_scenario: str = field(default_factory=lambda: _s("PLAN_MOCK_SCENARIO", "internal_ok"))
    plan_ctx_chars: int = field(default_factory=lambda: _i("PLAN_CTX_CHARS", 1200))

    # --- LLM 配置下发（agent 侧兜底通道；总线推送见 common/llm_config.py）---
    # 编排层北向 API 的 base url（agent 启动拉一次 + 周期拉，永远给最新一代）。
    # 留空 = 不拉：只靠总线推送；总线和拉取都哑时，agent 沿用自己的环境变量。
    orch_api_url: str = field(default_factory=lambda: _s("ORCH_API_URL", ""))
    # 周期拉取间隔（秒）：MQ 掉线/老 broker 权限没跟上时，最迟一个周期后仍收敛到最新代。
    llm_pull_interval_s: int = field(default_factory=lambda: _i("LLM_PULL_INTERVAL_S", 300))

    # --- 调度 ---
    # 编排层启动后到第一次定时扫描之间的宽限期：Agent Pod / 进程通常比编排层晚几十秒就绪，
    # 宽限期内下命令会让 Monitor 命令在队列里等着，直接把第一次扫描判成 timeout。
    scan_startup_delay_s: int = field(default_factory=lambda: _i("SCAN_STARTUP_DELAY_S", 30))
    # 巡检已改为「计划驱动」：跑不跑、跑哪些 pipeline、多久跑一轮，全部由 inspection_plans 决定。
    # 下面这个旧的「全局定时扫描」保留成开关（0 = 关），它走的是仓库夹具。
    # 想回到旧行为只有设成 3600 这一条路：巡检计划里的 pipeline 必须是 Jenkins 上的**具体 job 名**，
    # `*` 在 Jenkins 路径不会被展开（会被当成一个叫 `*` 的 job → not_found），通配只对夹具路径有效。
    monitor_scan_interval_s: int = field(default_factory=lambda: _i("MONITOR_SCAN_INTERVAL_S", 0))
    scheduler_enabled: bool = field(default_factory=lambda: _b("SCHEDULER_ENABLED", True))
    # 巡检计划轮询周期：到点判定用库里的 now()，所以 tick 只决定「最多晚多少秒」。
    inspection_tick_s: int = field(default_factory=lambda: _i("INSPECTION_TICK_S", 15))
    inspection_max_per_tick: int = field(default_factory=lambda: _i("INSPECTION_MAX_PER_TICK", 5))
    report_at: str = field(default_factory=lambda: _s("REPORT_AT", "18:00"))
    # 日报的「一天」按这个时区划分（统计窗口与 day 计算都走 common.dates）。
    # Postgres now() 是 UTC、k8s Pod 默认也是 UTC，因此默认 UTC；本机演示可设 Asia/Shanghai。
    report_tz: str = field(default_factory=lambda: _s("REPORT_TZ", "UTC"))

    # --- Jenkins（巡检真取数 / 巡检页选 pipeline）──
    # 留空 = 不接 Jenkins：巡检页的 pipeline 列表读不到就明说；巡检计划到点的那一轮会被 Monitor
    # 标成 blocked(jenkins_not_configured)，**不会**偷偷改用夹具冒充真值（没 inspection 块的手动扫描才走夹具）。
    jenkins_url: str = field(default_factory=lambda: _s("JENKINS_URL", ""))
    jenkins_user: str = field(default_factory=lambda: _s("JENKINS_USER", ""))
    jenkins_token: str = field(default_factory=lambda: _s("JENKINS_TOKEN", ""))
    jenkins_timeout_s: float = field(default_factory=lambda: _f("JENKINS_TIMEOUT_S", 8.0))
    jenkins_builds_limit: int = field(default_factory=lambda: _i("JENKINS_BUILDS_LIMIT", 20))

    # --- Mock 行为 ---
    mock_scenario: str = field(default_factory=lambda: _s("MOCK_SCENARIO", "default"))
    mock_delay_ms: str = field(default_factory=lambda: _s("MOCK_DELAY_MS", "150:500"))
    mock_failure_rate: float = field(default_factory=lambda: _f("MOCK_FAILURE_RATE", 0.0))
    noise_threshold: float = field(default_factory=lambda: _f("NOISE_THRESHOLD", 0.85))
    repro_enabled: bool = field(default_factory=lambda: _b("REPRO_ENABLED", True))
    repro_max_runs: int = field(default_factory=lambda: _i("REPRO_MAX_RUNS", 3))
    ticket_autocreate: bool = field(default_factory=lambda: _b("TICKET_AUTOCREATE", True))
    ticket_backend: str = field(default_factory=lambda: _s("TICKET_BACKEND", "jira-mock"))
    # 2026-12-08 裁决（feature/jsd_debug）：mock agent 只连 MQ，不连编排层的 PG。
    # 默认开：agent 不起 DB 连接池，evidence 随 evidence_refs 内联回传（不落 evidence 表）。
    # 置 0 回到旧行为：agent 直写 evidence + 库内 claim/has_result 幂等（真实团队接入时可用）。
    agent_no_db: bool = field(default_factory=lambda: _b("AGENT_NO_DB", True))

    # --- 服务 ---
    http_port: int = field(default_factory=lambda: _i("HTTP_PORT", 8080))
    log_level: str = field(default_factory=lambda: _s("LOG_LEVEL", "info"))
    log_json: bool = field(default_factory=lambda: _b("LOG_JSON", True))
    # 把每条命令/结果的完整载荷打进日志（默认关闭）：本机控制台演示 LOG_IO=1 即可
    # 看到 input/output 全量数据流，而不只是 stage/mode/status 这些元数据。
    log_io: bool = field(default_factory=lambda: _b("LOG_IO", False))

    def redacted(self) -> dict:
        # mq_mgmt_pass 没有 '@'，不能走下面那套「只留 @ 之后」的掩码，必须整段抹掉。
        hidden = {"amqp_url", "pg_dsn"}
        masked = {"mq_mgmt_pass"}
        out = {}
        for k, v in self.__dict__.items():
            if k in hidden:
                out[k] = v.split("@")[-1]
            elif k in masked:
                out[k] = "***" if v else ""
            else:
                out[k] = v
        return out


cfg = Config()
