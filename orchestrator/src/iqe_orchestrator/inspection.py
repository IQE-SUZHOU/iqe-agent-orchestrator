"""巡检计划：自定义要巡检哪些 Jenkins pipeline（统一形状 ``{url, build}``）、按什么策略巡检，
到点把任务下发给 Monitor。

一条计划 = 一组 pipeline 条目 + 一种策略 + 参数。策略只有五种，口径写死在这里：

| 策略 | params | 语义 | 跑完之后 |
|---|---|---|---|
| `once` | — | 创建/更新后立刻巡检一轮 | `next_run_at = null`（不再自动跑） |
| `at` | `{"at": "2026-12-02T09:00"}` | 指定时刻巡检一轮 | `next_run_at = null` |
| `interval` | `{"interval_s": 3600}` | 创建即跑第一轮，之后每隔 N 秒一轮 | `next_run_at = 本轮时刻 + N` |
| `daily` | `{"daily_at": "09:30"}` | 每天 HH:MM 一轮 | 下一个 HH:MM |
| `cron` | `{"cron": "30 9 * * 1-5"}` | 标准 5 段 cron（分 时 日 月 周） | 下一个匹配分钟 |

`daily` / `cron` 的时刻按 `params.tz`（IANA 名）判定，缺省用 `REPORT_TZ`；算出来的
`next_run_at` 落库，编排层重启后仍然按它跑，不靠进程自己数秒。
`params.max_watch_s`（默认 24h，300s ~ 7d）只对 watch 计划有意义：盯一个构建的兜底时限。

条目形状（v1.5 统一，方案见 docs/architecture/15）：

- **窗口扫描**：`{"url": "http://…/trigger/", "build": null}` —— 到点逐条目拆一条
  `{mode:"scan", input:{scan_id, task_id, lookback, url, build:null, …}}` 按绑定键
  `ci.cmd.monitor.scan` 发到 `q.agent.monitor.scan`，lookback 窗口内的构建回流成 observations。
- **watch（盯一个构建）**：`build` 是正整数（manual）或字符串 `"auto"`（每轮取
  lastBuild 定号后一直盯到完成）；**含 build 的条目每计划恰好 1 条，且不许混窗口扫描条目**。
  状态机见 :meth:`InspectionRunner._run_watch_round`：building=true 按策略排复查；
  false 收口（FAILURE/ABORTED 提升建 task 进 triage 链路），计划自动停
  （`enabled=false + next_run_at=null`，可复活）；超时 blocked(watch_timeout) 同样停。
  `"auto"` 只活在计划配置层，线上下发的 build 恒为 `null | 正整数`。

`url` 硬性必填：没有登记文件、没有 mock 兜底 —— 演示假数据是 agent 侧按
`scenario_hint` 的剧本行为，不占计划、不进契约。
"""

from __future__ import annotations

import logging
import re
from datetime import datetime, timedelta, UTC
from zoneinfo import ZoneInfo

from iqe_orchestrator.common.config import cfg
from iqe_orchestrator.common.dates import tz as report_tz
from iqe_orchestrator.common.envelope import ulid
from iqe_orchestrator.common.jenkins_read import last_build_number
from iqe_orchestrator.common.jenkins_url import normalize_base
from iqe_orchestrator.common.logs import counters, log_with

from .scan import ScanRunner

log = logging.getLogger("orchestrator.inspection")

STRATEGIES = ("once", "at", "interval", "daily", "cron")
MAX_PIPELINES = 20
# 回看窗口上限：一周。用秒表达，别再用字符串比大小（"8d" 和 "168h" 比不出关系）。
MAX_LOOKBACK_S = 168 * 3600
_LOOKBACK_UNIT_S = {"s": 1, "m": 60, "h": 3600, "d": 86400}
MIN_INTERVAL_S = 30
MAX_INTERVAL_S = 30 * 24 * 3600
OVERLAP_GRACE_S = 120  # 上一轮还没回来时，把下次时刻往后推这么多秒，不去排队堆事件
CRON_HORIZON_DAYS = 400  # cron 最多往后找这么远（覆盖「每年 1 月 1 日」这种）
MIN_WATCH_S = 300
MAX_WATCH_S = 7 * 24 * 3600
DEFAULT_MAX_WATCH_S = 24 * 3600
# 盯完之后视为失败的构建结果（提升建 task）；SUCCESS 收口不建，其余（null/UNKNOWN）只收口。
WATCH_FAILURE_RESULTS = ("FAILURE", "ABORTED")

# 每种策略只接受自己那几个参数：给 once 传 cron 会被静默忽略，那种「存下来了但不生效」
# 是最难查的坑，所以在入口就挡住。max_watch_s 对所有策略开放（只对 watch 计划生效）。
_PARAMS_BY_STRATEGY = {
    "once": {"max_watch_s"},
    "at": {"at", "tz", "max_watch_s"},
    "interval": {"interval_s", "max_watch_s"},
    "daily": {"daily_at", "tz", "max_watch_s"},
    "cron": {"cron", "tz", "max_watch_s"},
}

_LOOKBACK_RE = re.compile(r"^(\d{1,4})([smhd])$")
_HHMM_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


class StrategyError(ValueError):
    """计划本身不合法（API 层直接 422，不落库）。"""


# ────────────────────────── 条目形状（统一 {url, build}） ──────────────────────────


def parse_plan_entry(item: object) -> dict:
    """计划条目严格新形状 ``{url, build: None|int|"auto", env_id?}``；不合法 StrategyError。

    - 旧字符串元素、``name``/``pipeline`` 字段一律不再解析（无存量，422 点名）；
    - ``build``：缺省/None=窗口扫描；正整数=manual watch；"auto"=watch 盯最新。
    """
    if not isinstance(item, dict):
        raise StrategyError(
            f"pipeline 条目必须是对象 {{url, build?, env_id?}}（字符串旧形状已作废）：{item!r}"
        )
    try:
        url = normalize_base(item.get("url"))
    except ValueError as exc:
        raise StrategyError(str(exc)) from exc
    build = item.get("build")
    if build is not None and build != "auto" and (
        isinstance(build, bool) or not isinstance(build, int) or build < 1
    ):
        raise StrategyError(f'build 只能是正整数、"auto" 或不传：{build!r}')
    entry: dict = {"url": url, "build": build if build is not None else None}
    env_id = str(item.get("env_id") or "").strip()
    if env_id:
        entry["env_id"] = env_id
    return entry


def watch_signature(pipelines: object) -> tuple[str, object] | None:
    """计划里 watch 条目的身份 (url, build)；没有 watch 条目返回 None。

    update_plan 拿它比对新旧：签名变了（换 url、换号、auto↔manual）就把 watch 会话
    清回 null，避免拿着旧会话盯新目标。
    """
    for item in pipelines or []:
        if isinstance(item, dict) and item.get("build") is not None:
            return (str(item.get("url") or ""), item.get("build"))
    return None


# ────────────────────────── 策略：算下次时刻 ──────────────────────────


def _plan_tz(params: dict) -> ZoneInfo:
    name = (params or {}).get("tz") or ""
    if not name:
        return report_tz()
    try:
        return ZoneInfo(str(name))
    except Exception as exc:
        raise StrategyError(f"params.tz 不是可用的时区名：{name}（{exc}）") from exc


def _aware(dt: datetime, zone: ZoneInfo) -> datetime:
    """没带偏移的时间串按计划的时区解释；带了就照它。"""
    return dt if dt.tzinfo else dt.replace(tzinfo=zone)


def parse_at(value: object, zone: ZoneInfo) -> datetime:
    if not isinstance(value, str) or not value.strip():
        raise StrategyError('策略 at 需要 params.at，例如 {"at": "2026-12-02T09:00"}')
    raw = value.strip().replace(" ", "T")
    try:
        dt = datetime.fromisoformat(raw)
    except ValueError as exc:
        raise StrategyError(f"params.at 不是 ISO8601 时刻：{value}") from exc
    return _aware(dt, zone)


def _cron_fields(expr: str) -> tuple[set[int], set[int], set[int], set[int], set[int]]:
    parts = str(expr or "").split()
    if len(parts) != 5:
        raise StrategyError(f"cron 需要 5 段（分 时 日 月 周），收到 {len(parts)} 段：{expr!r}")
    return (
        _cron_field(parts[0], 0, 59, "分"),
        _cron_field(parts[1], 0, 23, "时"),
        _cron_field(parts[2], 1, 31, "日"),
        _cron_field(parts[3], 1, 12, "月"),
        _cron_dow(parts[4]),
    )


def _cron_dow(raw: str) -> set[int]:
    """cron 的周：0 与 7 都是周日；1=周一 … 6=周六。返回归一到 0-6 的集合。"""
    out = {v % 7 for v in _cron_field(raw, 0, 7, "周")}
    return out


def _cron_field(raw: str, lo: int, hi: int, name: str) -> set[int]:
    vals: set[int] = set()
    for part in str(raw).split(","):
        part = part.strip()
        if not part:
            raise StrategyError(f"cron 的「{name}」段有空项")
        step = 1
        if "/" in part:
            base, _, step_raw = part.partition("/")
            if not step_raw.isdigit() or int(step_raw) < 1:
                raise StrategyError(f"cron 的「{name}」段步进不合法：{part}")
            step, part = int(step_raw), base.strip()
        if part == "*":
            start, end = lo, hi
        elif "-" in part:
            a, _, b = part.partition("-")
            if not (a.isdigit() and b.isdigit()):
                raise StrategyError(f"cron 的「{name}」段范围不合法：{part}")
            start, end = int(a), int(b)
        elif part.isdigit():
            start = end = int(part)
            if step > 1:
                start, end = lo, hi  # 「5/10」按「范围内每 10 个」处理，与 cron 惯用语一致
        else:
            raise StrategyError(f"cron 的「{name}」段看不懂：{part}")
        if start < lo or end > hi:
            raise StrategyError(f"cron 的「{name}」段越界：{part}（允许 {lo}-{hi}）")
        if start > end:
            raise StrategyError(f"cron 的「{name}」段起点大于终点：{part}")
        vals.update(range(start, end + 1, step))
    if not vals:
        raise StrategyError(f"cron 的「{name}」段没有匹配任何值")
    return vals


def next_run_at(strategy: str, params: dict, *, after: datetime) -> datetime | None:
    """算出 after 之后的下一次巡检时刻；None = 这条计划不会再自动跑。"""
    zone = _plan_tz(params)
    now_local = after.astimezone(zone)

    if strategy == "once":
        return after

    if strategy == "at":
        at = parse_at((params or {}).get("at"), zone)
        return at.astimezone(zone)

    if strategy == "interval":
        raw = (params or {}).get("interval_s")
        if not isinstance(raw, (int, float)) or isinstance(raw, bool):
            raise StrategyError("策略 interval 需要 params.interval_s（秒，整数）")
        step = int(raw)
        if step < MIN_INTERVAL_S or step > MAX_INTERVAL_S:
            raise StrategyError(f"interval_s 要在 {MIN_INTERVAL_S} 到 {MAX_INTERVAL_S} 秒之间")
        return after + timedelta(seconds=step)

    if strategy == "daily":
        raw = (params or {}).get("daily_at") or ""
        m = _HHMM_RE.match(str(raw).strip())
        if not m:
            raise StrategyError(f'策略 daily 需要 params.daily_at="HH:MM"，收到 {raw!r}')
        hh, mm = int(m.group(1)), int(m.group(2))
        nxt = now_local.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if nxt <= now_local:
            nxt += timedelta(days=1)
        return nxt

    if strategy == "cron":
        minutes, hours, doms, months, dows = _cron_fields(str((params or {}).get("cron") or ""))
        dom_fixed = len(doms) != 31
        dow_fixed = len(dows) != 7
        start = (now_local + timedelta(minutes=1)).replace(second=0, microsecond=0)
        for offset in range(CRON_HORIZON_DAYS):
            day = (start + timedelta(days=offset)).date()
            if day.month not in months:
                continue
            dom_ok = day.day in doms
            dow_ok = ((day.weekday() + 1) % 7) in dows  # Python 周一=0 → cron 周一=1
            if dom_fixed and dow_fixed:
                if not (dom_ok or dow_ok):  # 标准 cron：日和周都限定时，二者满足其一即可
                    continue
            elif (dom_fixed and not dom_ok) or (dow_fixed and not dow_ok):
                continue
            for hh in sorted(hours):
                for mm in sorted(minutes):
                    cand = datetime(day.year, day.month, day.day, hh, mm, tzinfo=zone)
                    if cand > now_local:
                        return cand
        raise StrategyError(
            f"cron {params.get('cron')!r} 在 {CRON_HORIZON_DAYS} 天内没有匹配的时刻"
        )

    raise StrategyError(f"不认识的策略 {strategy!r}（可用：{' / '.join(STRATEGIES)}）")


# ────────────────────────── 计划校验 ──────────────────────────


def normalize_plan(
    *,
    name: object,
    pipelines: object,
    strategy: object,
    params: object,
    lookback: object,
    scenario: object,
    enabled: object,
) -> dict:
    """把外部输入收敛成能落库的形状；不合法就 StrategyError（API 层翻成 422）。"""
    title = str(name or "").strip()
    if not title or len(title) > 80:
        raise StrategyError("计划名不能为空，且不超过 80 字")

    if not isinstance(pipelines, list) or not pipelines:
        raise StrategyError("必须至少给一个 pipeline 条目 {url, build?, env_id?}（巡检要有明确对象）")
    cleaned: list = []
    for item in pipelines:
        entry = parse_plan_entry(item)
        key = (entry["url"], str(entry["build"]))
        if any((c["url"], str(c["build"])) == key for c in cleaned):
            continue
        cleaned.append(entry)
    if not cleaned:
        raise StrategyError("pipeline 列表去掉空白以后是空的")
    if len(cleaned) > MAX_PIPELINES:
        raise StrategyError(f"一条计划最多 {MAX_PIPELINES} 个条目（Monitor 契约上限）")
    watches = [c for c in cleaned if c["build"] is not None]
    if watches and len(cleaned) > 1:
        raise StrategyError("watch 条目（带 build）要单独成一条计划，不能和窗口扫描混排")
    if len(watches) > 1:
        raise StrategyError("一条计划最多一个 watch 条目（一期口径）")

    if strategy not in STRATEGIES:
        raise StrategyError(f"不认识的策略 {strategy!r}（可用：{' / '.join(STRATEGIES)}）")

    # params 可以整体不传（once 就没有参数；Pydantic 那边也声明成 dict|None），
    # 但传了就必须是对象——字符串/数组要挡住，否则 set(raw_params) 会拿到字符或下标。
    if params is None:
        raw_params: dict = {}
    elif isinstance(params, dict):
        raw_params = dict(params)
    else:
        raise StrategyError("params 必须是对象，或者不传")
    allowed = _PARAMS_BY_STRATEGY[str(strategy)]
    extra = sorted(set(raw_params) - allowed)
    if extra:
        raise StrategyError(
            f"策略 {strategy} 不接受 params 里的 {extra}（可用：{sorted(allowed) or '无'}）"
        )
    if strategy == "interval" and "interval_s" not in raw_params:
        raise StrategyError("策略 interval 必须给 params.interval_s")
    if strategy == "daily" and "daily_at" not in raw_params:
        raise StrategyError("策略 daily 必须给 params.daily_at")
    if strategy == "cron" and "cron" not in raw_params:
        raise StrategyError("策略 cron 必须给 params.cron")
    if strategy in ("daily", "cron", "at") and "tz" not in raw_params:
        # 时刻按哪个时区判定必须说清楚：UI 会把用户本地时区写进来，纯 API 调用缺省用 REPORT_TZ。
        raw_params["tz"] = cfg.report_tz
    if "max_watch_s" in raw_params:
        raw = raw_params["max_watch_s"]
        if isinstance(raw, bool) or not isinstance(raw, (int, float)):
            raise StrategyError(f"max_watch_s 要的是秒数（整数）：{raw!r}")
        secs = int(raw)
        if secs < MIN_WATCH_S or secs > MAX_WATCH_S:
            raise StrategyError(
                f"max_watch_s 要在 {MIN_WATCH_S} 秒到 {MAX_WATCH_S // 86400} 天之间"
            )
        raw_params["max_watch_s"] = secs

    look = str(lookback or "24h").strip()
    m = _LOOKBACK_RE.match(look)
    if not m:
        raise StrategyError(f"lookback 形如 15m / 1h / 6h / 24h / 168h，收到 {look!r}")
    # 上限统一换算成秒再比：原来只判 "N h" 的数值，"8d"（192h）漏过去，
    # 而字符串恰好等于 "168h" 的合法上限反倒被 `== MAX_LOOKBACK` 挡了。
    secs = int(m.group(1)) * _LOOKBACK_UNIT_S[m.group(2)]
    if secs > MAX_LOOKBACK_S:
        raise StrategyError(
            f"lookback 最多 {MAX_LOOKBACK_S // 3600}h（一周），收到 {look}，再长请先改成按天巡检"
        )

    scen = str(scenario).strip() if scenario else None
    if scen and (len(scen) > 40 or not re.fullmatch(r"[A-Za-z0-9_.-]+", scen)):
        raise StrategyError(f"scenario 只允许字母数字 . _ -，收到 {scen!r}")

    return {
        "name": title,
        "pipelines": cleaned,
        "strategy": str(strategy),
        "params": raw_params,
        "lookback": look,
        "scenario": scen,
        "enabled": bool(True if enabled is None else enabled),
    }


# ────────────────────────── 执行：到点把 JSON 推给 Monitor ──────────────────────────


class InspectionRunner:
    """计划的读写 + 到点触发。窗口扫描只管下发；watch 到点跑一轮状态机（§方案 §4）。"""

    def __init__(self, db, scan: ScanRunner):
        self.db = db
        self.scan = scan
        self._inflight: set[str] = set()

    # ---- CRUD ----
    async def create_plan(self, *, plan_id: str | None = None, **raw) -> dict:
        plan = normalize_plan(**raw)
        now = datetime.now(report_tz())
        nxt = self._schedule(plan, now)
        return await self.db.inspection_plan_upsert(
            plan_id=plan_id or ulid(),
            name=plan["name"],
            pipelines=plan["pipelines"],
            strategy=plan["strategy"],
            params=plan["params"],
            lookback=plan["lookback"],
            scenario=plan["scenario"],
            enabled=plan["enabled"],
            next_run_at=nxt,
        )

    async def update_plan(self, plan_id: str, **raw) -> dict | None:
        old = await self.db.inspection_plan_get(plan_id)
        if old is None:
            return None
        merged = {
            "name": raw.get("name", old["name"]),
            "pipelines": raw.get("pipelines", old.get("pipelines")),
            "strategy": raw.get("strategy", old["strategy"]),
            "params": raw.get("params", old.get("params")),
            "lookback": raw.get("lookback", old["lookback"]),
            "scenario": raw.get("scenario", old.get("scenario")),
            "enabled": raw.get("enabled", old["enabled"]),
        }
        plan = normalize_plan(**merged)
        changed_schedule = (
            plan["strategy"] != old["strategy"]
            or plan["params"] != (old.get("params") or {})
            or plan["enabled"] != old["enabled"]
        )
        fields = dict(plan)
        if changed_schedule:
            # 策略一改就重新排期：否则「每 1 小时」改成「每天 09:30」以后，
            # 旧的 next_run_at 还会照老策略把这一轮触发掉。
            fields["next_run_at"] = self._schedule(plan, datetime.now(report_tz()))
        if watch_signature(plan["pipelines"]) != watch_signature(old.get("pipelines")):
            # watch 目标换了（换 url / 换号 / auto↔manual / 有↔无）：会话作废，
            # 下一轮从新目标重新定号，绝不拿着旧会话盯新构建。
            fields["watch_state"] = None
        return await self.db.inspection_plan_update(plan_id, **fields)

    def _schedule(self, plan: dict, now: datetime) -> datetime | None:
        """排下次时刻；`at` 给了过去的时刻直接挡回来，不然它会「创建成功、下一 tick 立刻跑」。"""
        if not plan["enabled"]:
            return None
        nxt = next_run_at(plan["strategy"], plan["params"], after=now)
        if plan["strategy"] == "at" and (nxt is None or nxt <= now):
            raise StrategyError(
                f"指定时刻 {plan['params'].get('at')} 已经过去或无法解析，请选一个未来时刻"
                f"（要立刻巡检就用策略 once）"
            )
        return nxt

    async def list_plans(self, limit: int = 50) -> list[dict]:
        return await self.db.list_inspection_plans(limit)

    async def get_plan(self, plan_id: str) -> dict | None:
        return await self.db.inspection_plan_get(plan_id)

    async def delete_plan(self, plan_id: str) -> bool:
        return await self.db.delete_inspection_plan(plan_id)

    # ---- 触发 ----
    async def run_plan(
        self,
        plan: dict,
        *,
        fire_reason: str = "schedule",
        wait: bool = False,
        reschedule: bool = True,
    ) -> dict:
        """跑一轮：watch 计划进状态机，窗口扫描逐条目下发并记台账。

        `reschedule=False` 用于「立即执行」按钮：跑是跑了，但不因此挪动计划自己的下次时刻。
        """
        pipelines = list(plan.get("pipelines") or [])
        watch = next((e for e in pipelines if e.get("build") is not None), None)
        if watch:
            return await self._run_watch_round(
                plan, watch, fire_reason=fire_reason, reschedule=reschedule
            )

        plan_id = plan["plan_id"]
        exec_id, scan_id = ulid(), ulid()
        strategy, params = plan["strategy"], (plan.get("params") or {})
        await self.db.inspection_exec_open(
            exec_id=exec_id,
            plan_id=plan_id,
            scan_id=scan_id,
            fire_reason=fire_reason,
            pipelines=pipelines,
        )
        self._inflight.add(plan_id)
        try:
            res = await self.scan.run_scan(
                scan_id=scan_id,
                scenario=plan.get("scenario") or None,
                lookback=plan.get("lookback") or "24h",
                # 条目原样透传（严格形状 {url, build:null, env_id?}），凭据按 env_id 现查
                pipelines=pipelines,
                wait_tasks=wait,
                inspection={
                    "plan_id": plan_id,
                    "plan_name": plan["name"],
                    "strategy": strategy,
                    "params": params,
                    "exec_id": exec_id,
                    "fire_reason": fire_reason,
                },
            )
        finally:
            self._inflight.discard(plan_id)

        status = res.get("status") or "done"
        counts = dict(res.get("counts") or {})
        counts["plan_id"] = (
            plan_id  # pipeline 数量另有一列（inspection_execs.pipelines），不塞进 counts
        )
        await self.db.inspection_exec_close(exec_id, status, counts, res.get("error"))
        await self._advance(
            plan, scan_id=scan_id, status=status, error=res.get("error"), reschedule=reschedule
        )
        counters.inc("ci_inspection_total", plan=plan_id, status=status)
        fields: dict = {
            "plan_id": plan_id,
            "plan_name": plan["name"],
            "strategy": strategy,
            "fire_reason": fire_reason,
            "pipeline_count": len(pipelines),
            "scan_id": scan_id,
            "status": status,
        }
        # Monitor 的计数直接进日志字段；同名的一律让位给上面那份，别让 log_with 撞关键字
        fields.update({k: v for k, v in counts.items() if isinstance(v, int) and k not in fields})
        log_with(log, "info" if status == "done" else "warn", "inspection_fired", **fields)
        return {
            "exec_id": exec_id,
            "scan_id": scan_id,
            "status": status,
            "counts": counts,
            "error": res.get("error"),
        }

    # ---- watch 状态机（方案 §4） ----
    async def _run_watch_round(
        self,
        plan: dict,
        entry: dict,
        *,
        fire_reason: str,
        reschedule: bool,
    ) -> dict:
        """盯一个构建的一轮：定号 → 下发 → 按 building 收口 / 排复查 / 兜底停。

        会话上下文存 `inspection_plans.watch_state`（重启续盯）；building=false 或超过
        max_watch_s 都让计划自动停（enabled=false + next_run_at=null，可复活）。
        """
        plan_id = plan["plan_id"]
        exec_id = ulid()
        scan_id = ulid()
        now = datetime.now(UTC)
        params = plan.get("params") or {}
        max_watch_s = int(params.get("max_watch_s") or DEFAULT_MAX_WATCH_S)
        await self.db.inspection_exec_open(
            exec_id=exec_id,
            plan_id=plan_id,
            scan_id=scan_id,
            fire_reason=fire_reason,
            pipelines=[entry],
            watched=True,
        )
        self._inflight.add(plan_id)
        try:
            return await self._watch_round_inner(
                plan, entry, exec_id, scan_id, now,
                max_watch_s=max_watch_s, fire_reason=fire_reason, reschedule=reschedule,
            )
        finally:
            self._inflight.discard(plan_id)

    async def _watch_round_inner(
        self,
        plan: dict,
        entry: dict,
        exec_id: str,
        scan_id: str,
        now: datetime,
        *,
        max_watch_s: int,
        fire_reason: str,
        reschedule: bool,
    ) -> dict:
        plan_id = plan["plan_id"]
        url = entry["url"]
        ws = plan.get("watch_state") if isinstance(plan.get("watch_state"), dict) else None
        creds = await self.scan.jenkins_creds(entry.get("env_id"))

        # 1) 会话判定：续盯用已定的号；新会话先定号（manual 用计划号，auto 现查 lastBuild）
        if ws and isinstance(ws.get("build"), int):
            build = int(ws["build"])
            round_no = int(ws.get("round") or 0) + 1
            session_id = str(ws.get("session") or ulid())
            started_at = ws.get("started_at")
        else:
            try:
                if entry["build"] == "auto":
                    build = await last_build_number(url, creds)
                else:
                    build = int(entry["build"])
            except Exception as exc:  # JenkinsError / 网络 / 解析
                code = getattr(exc, "code", "watch_resolve_failed")
                detail = getattr(exc, "detail", str(exc))
                err = {"code": code, "detail": f"确定 watch 构建号失败：{detail}"[:400]}
                await self.db.inspection_exec_close(exec_id, "blocked", {}, err)
                await self._advance(plan, scan_id=scan_id, status="blocked", error=err,
                                    reschedule=reschedule)
                counters.inc("ci_inspection_total", plan=plan_id, status="blocked")
                log_with(log, "warn", "watch_resolve_failed", plan_id=plan_id, url=url,
                         code=code, err=str(detail)[:200])
                return {"exec_id": exec_id, "scan_id": scan_id, "status": "blocked",
                        "counts": {}, "error": err}
            build_resolved = entry["build"] == "auto"
            round_no, session_id, started_at = 1, ulid(), now.isoformat()
            ws = {"build": build, "build_resolved": build_resolved}

        # 2) 兜底时限：超过 max_watch_s 不再下发，直接 blocked 停计划
        elapsed = None
        try:
            elapsed = (now - datetime.fromisoformat(str(started_at))).total_seconds()
        except (TypeError, ValueError):
            elapsed = 0
        if elapsed is not None and elapsed > max_watch_s:
            err = {"code": "watch_timeout",
                   "detail": f"盯 {url}#{build} 超过 {max_watch_s}s 仍未完成，计划自动停"}
            counts = {"round": round_no, "build": build, "building": None}
            await self.db.inspection_exec_close(exec_id, "blocked", counts, err)
            await self._advance(plan, scan_id=scan_id, status="blocked", error=err,
                                reschedule=reschedule)
            await self._stop_watch(plan_id)
            counters.inc("ci_inspection_total", plan=plan_id, status="blocked")
            log_with(log, "warn", "watch_timeout", plan_id=plan_id, build=build,
                     round=round_no, elapsed_s=int(elapsed))
            return {"exec_id": exec_id, "scan_id": scan_id, "status": "blocked",
                    "counts": counts, "error": err}

        # 3) 下发一轮检查
        did, res = await self.scan.watch_once(
            scan_id=scan_id,
            run_id=ulid(),
            url=url,
            build=build,
            round_no=round_no,
            lookback=plan.get("lookback") or "24h",
            jenkins=creds,
            inspection={
                "plan_id": plan_id,
                "plan_name": plan["name"],
                "strategy": plan["strategy"],
                "params": plan.get("params") or {},
                "exec_id": exec_id,
                "fire_reason": fire_reason,
            },
            scenario=plan.get("scenario") or None,
        )
        out = res.output or {}
        counts: dict = {
            "round": round_no,
            "build": build,
            "build_resolved": bool(ws.get("build_resolved")),
            "tasks_created": 0,
        }

        if res.status != "ok":
            # 401/404/网络类失败：本轮 blocked，会话保留，照策略重试（时限兜底停）
            counts.update({"building": None, "result": None})
            await self.db.inspection_exec_close(exec_id, "blocked", counts, res.error)
            await self._advance(plan, scan_id=scan_id, status="blocked", error=res.error,
                                reschedule=reschedule)
            await self._save_watch_state(plan_id, build, round_no, session_id, started_at, did)
            counters.inc("ci_inspection_total", plan=plan_id, status="blocked")
            log_with(log, "warn", "watch_round_blocked", plan_id=plan_id, build=build,
                     round=round_no, err=str((res.error or {}).get("code")))
            return {"exec_id": exec_id, "scan_id": scan_id, "status": "blocked",
                    "counts": counts, "error": res.error}

        if "building" not in out:
            # 回执 ok 但不是 watch 分支形状：契约即验收，点名不猜
            err = {"code": "watch_bad_output",
                   "detail": f"monitor 回执缺 building 字段（watch 契约分支）：keys={sorted(out)[:8]}"}
            counts.update({"building": None, "result": None})
            await self.db.inspection_exec_close(exec_id, "blocked", counts, err)
            await self._advance(plan, scan_id=scan_id, status="blocked", error=err,
                                reschedule=reschedule)
            await self._save_watch_state(plan_id, build, round_no, session_id, started_at, did)
            return {"exec_id": exec_id, "scan_id": scan_id, "status": "blocked",
                    "counts": counts, "error": err}

        building = bool(out.get("building"))
        result = str(out.get("result") or "").upper() or None
        counts.update({"building": building, "result": result})

        if building:
            # 4a) 还在跑：exec 记 done（本轮检查完成），会话推进，按策略排复查
            await self.db.inspection_exec_close(exec_id, "done", counts, None)
            await self._advance(plan, scan_id=scan_id, status="done", error=None,
                                reschedule=reschedule)
            await self._save_watch_state(plan_id, build, round_no, session_id, started_at, did)
            counters.inc("ci_inspection_total", plan=plan_id, status="watching")
            log_with(log, "info", "watch_round_running", plan_id=plan_id, build=build,
                     round=round_no)
            return {"exec_id": exec_id, "scan_id": scan_id, "status": "watching",
                    "counts": counts, "error": None}

        # 4b) building=false：构建完成 → FAILURE/ABORTED 提升建 task，SUCCESS 只收口
        task_ids: list[str] = []
        if result in WATCH_FAILURE_RESULTS:
            tid = await self.scan.promote_watch_failure(
                scan_id=scan_id, run_id=ulid(), dispatch_task_id=did,
                url=url, build=build, watch_output=out,
            )
            task_ids = [tid]
            counts["tasks_created"] = 1
        await self.db.inspection_exec_close(exec_id, "done", counts, None)
        await self._advance(plan, scan_id=scan_id, status="done", error=None,
                            reschedule=reschedule)
        await self._stop_watch(plan_id)
        counters.inc("ci_inspection_total", plan=plan_id, status="done")
        log_with(log, "info", "watch_finished", plan_id=plan_id, build=build,
                 round=round_no, result=result, tasks=len(task_ids))
        return {"exec_id": exec_id, "scan_id": scan_id, "status": "done",
                "counts": counts, "error": None, "tasks": task_ids, "watch": {
                    "build": build, "round": round_no, "result": result, "stopped": True}}

    async def _save_watch_state(
        self, plan_id: str, build: int, round_no: int, session_id: str,
        started_at: str, dispatch_task_id: str,
    ) -> None:
        await self.db.inspection_plan_update(
            plan_id,
            watch_state={
                "build": build,
                "round": round_no,
                "session": session_id,
                "started_at": started_at,
                "dispatch_task_id": dispatch_task_id,
            },
        )

    async def _stop_watch(self, plan_id: str) -> None:
        """自动停：enabled=false + 排空下次时刻 + 清会话（复活就是把 enabled 改回来）。"""
        await self.db.inspection_plan_update(
            plan_id, enabled=False, next_run_at=None, watch_state=None
        )

    async def _advance(
        self, plan: dict, *, scan_id: str, status: str, error: dict | None, reschedule: bool = True
    ) -> None:
        """跑完以后排下一次。once/at 排空（不再自动跑），循环类照策略往后推；人工触发不排。"""
        strategy, params = plan["strategy"], (plan.get("params") or {})
        now = datetime.now(report_tz())
        nxt: datetime | None = None
        if not reschedule:
            fields: dict = {
                "last_run_at": now,
                "last_scan_id": scan_id,
                "last_error": error,
                "run_count": int(plan.get("run_count") or 0) + 1,
            }
            await self.db.inspection_plan_update(plan["plan_id"], **fields)
            return
        if plan.get("enabled") and strategy not in ("once", "at"):
            try:
                nxt = next_run_at(strategy, params, after=now)
            except StrategyError as exc:
                log_with(
                    log,
                    "error",
                    "inspection_reschedule_failed",
                    plan_id=plan["plan_id"],
                    err=str(exc)[:200],
                )
        await self.db.inspection_plan_update(
            plan["plan_id"],
            next_run_at=nxt,
            last_run_at=now,
            last_scan_id=scan_id,
            last_error=error,
            run_count=int(plan.get("run_count") or 0) + 1,
        )

    async def tick(self, limit: int = 5) -> int:
        """调度器每轮调用：把到点的计划各下发一次，返回触发了几条。"""
        due = await self.db.due_inspection_plans(limit=limit)
        fired = 0
        for plan in due:
            if plan["plan_id"] in self._inflight:
                # 上一轮还在跑：不排队堆命令，往后推一段宽限
                await self.db.inspection_plan_update(
                    plan["plan_id"],
                    next_run_at=datetime.now(report_tz()) + timedelta(seconds=OVERLAP_GRACE_S),
                )
                log_with(log, "warn", "inspection_skipped_overlap", plan_id=plan["plan_id"])
                continue
            fired += 1
            await self.run_plan(plan, fire_reason="schedule")
        return fired
