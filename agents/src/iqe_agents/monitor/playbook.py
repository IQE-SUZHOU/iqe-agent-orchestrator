"""Monitor 剧本：双数据源（Jenkins REST / mock feed）→ 逐 build 签名 → 去噪/合并 → observations + counts。

输入（契约 2026.12.09.102904）：``{scan_id, lookback, url, build?}``——
- build 为正整数 → **watch 分支**：读 ``{url}{build}/api/json`` 的 building，回
  ``{url, build, building, result?, …}``；不产 observations（编排层据此推进盯构建状态机）。
- build 为 null/缺 → 窗口扫描：按 ``url``（老命令的 pipeline/pipeline_url 仍兼容）拉
  最近 builds → observations + counts。

数据源：
- jenkins：凭据来自命令 ``input.jenkins``（环境分层）或 JENKINS_URL/JENKINS_USER/JENKINS_TOKEN env
  （未配置且读不到 → Blocked(source_unavailable)）。
  url 是 job 基地址（…/job/a/job/b/）；命中 folder/视图（返回 jobs）时逐子 job 展开——同一
  pipeline 返回多个 job，每个 job 的 build 拉取最近 20 个，失败 build 取 consoleText 尾部 8KB；
  超出 lookback 窗口的 build 丢弃。
- mock（仅老形状、无 url 的命令）：读 ci_feed/<scenario>.json。

剧本规则（确定性，同一输入同一输出）：
1. SUCCESS            → signal=none，signature=null，不占用下游。
2. FAILURE/UNSTABLE/ABORTED → signal=error，然后按序判抑制：
   a) 签名族命中 fixtures/known_issues.json 且 noise_score >= 0.85 →  抑制（known_issue_noise）；
   b) 同一次扫描内同签名族已有一条未抑制的 error → 保留 build 号最大者，其余抑制
      （duplicate_signature_merge）；
   c) 其余为未抑制 error（promoted），UNSTABLE/ABORTED 的 promoted_reason=unstable_result。
3. 场景文件缺失 → Blocked(source_unavailable)；仅 scenario == "default" 才允许回落 default.json。
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
from datetime import datetime, UTC
from typing import Any

from iqe_agents.common.config import cfg
from iqe_agents.common.jenkins_url import build_api_url, build_url, job_path_from_url, normalize_base
from iqe_agents.common.tools.fingerprint import component_of, signature_family, signature_of
from iqe_agents.runtime import Blocked, Ctx


log = logging.getLogger("agent.monitor.playbook")

FEED_DIR = "ci_feed"
SOURCE_NAME = "mock-jenkins"
MAX_EXCERPT = 1500  # 主观测里携带的日志截断长度（证据表存全文）
NOISE_SUPPRESS = 0.85  # 已知噪声抑制阈值
ERROR_RESULTS = ("FAILURE", "UNSTABLE", "ABORTED")
MERGE_KEEP = "max_build"  # 同签名族保留 build 号最大的一条

JENKINS_TREE = "name,builds[number,result,timestamp,duration,url]{0,20},jobs[name,url]{0,40}"
SUB_TREE = "name,builds[number,result,timestamp,duration,url]{0,20}"
BUILD_TREE = "building,result,duration,url"
CONSOLE_TAIL = 8192  # Jenkins consoleText 取尾部 8KB 作 log_excerpt
WATCH_LOG_TAIL = 4000  # watch 分支回执里 log_excerpt 的契约上限（maxLength 4000）
SOURCE_JENKINS = "jenkins-rest"


def _feed_file(ctx: Ctx, scenario: str) -> str:
    return f"{FEED_DIR}/{scenario}.json"


def fixture_names(scenario: str) -> list[str]:
    """剧本名兼容：编排层的 scenario_hint 可能用连字符，夹具文件用下划线（反之亦然）。"""
    out: list[str] = []
    for name in (scenario, scenario.replace("-", "_"), scenario.replace("_", "-")):
        if name and name not in out:
            out.append(name)
    return out


def _load_feed(ctx: Ctx) -> dict[str, Any]:
    """取剧本流水夹具；缺失即 blocked(source_unavailable)。"""
    scenario = ctx.scenario or "default"
    for name in fixture_names(scenario):
        if ctx.fixtures.exists(FEED_DIR, f"{name}.json"):
            return ctx.fixtures.json(FEED_DIR, f"{name}.json")
    if scenario == "default" and ctx.fixtures.exists(FEED_DIR, "default.json"):
        return ctx.fixtures.json(FEED_DIR, "default.json")
    hint = getattr(cfg, "mock_feed_source", "") or ""
    path = f"{ctx.fixtures.path(FEED_DIR, f'{scenario}.json')}"
    log.warning("ci_feed_missing", extra={"ctx": {"scenario": scenario, "path": path}})
    raise Blocked(
        "source_unavailable", f"Mock CI feed 不可读: {path}" + (f" (hint={hint})" if hint else "")
    )


def _known_families(ctx: Ctx) -> dict[str, dict]:
    if not ctx.fixtures.exists("known_issues.json"):
        return {}
    doc = ctx.fixtures.json("known_issues.json") or {}
    out: dict[str, dict] = {}
    for row in doc.get("families", []):
        if row.get("family"):
            out[row["family"]] = row
    return out


def _job_allowed(job: str, jobs_filter: list[str]) -> bool:
    if not jobs_filter:
        return True
    for item in jobs_filter:
        if not item:
            continue
        if item.endswith("*"):
            if job.startswith(item[:-1]):
                return True
        elif job == item or item in job:
            return True
    return False


# --------------------------------------------------------------------------- Jenkins REST 模式
def _lookback_seconds(lookback: str) -> float | None:
    m = re.match(r"^(\d+)\s*([smhd])?$", str(lookback or "").strip().lower())
    if not m:
        return None
    mult = {"s": 1, "m": 60, "h": 3600, "d": 86400}.get(m.group(2) or "s", 1)
    return int(m.group(1)) * mult


def _iso_ms(ts_ms) -> str | None:
    """Jenkins timestamp(ms) → ISO；缺失/非数值回 None，不许一行坏数据毒死整轮拉取。"""
    try:
        return datetime.fromtimestamp(ts_ms / 1000, tz=UTC).isoformat()
    except (TypeError, ValueError, OSError, OverflowError):
        return None


# URL 里的 userinfo 段（http://user:pass@host）在日志与 Blocked 消息里一律打码
_REDACT_RE = re.compile(r"(https?://)[^/@\s]+@", re.I)


def _redact(text: str) -> str:
    """脱敏一段文本里所有 URL 的 userinfo（token 可能随异常回显进消息）。"""
    return _REDACT_RE.sub(r"\1***@", str(text))


def _jenkins_session(jenkins_env: dict | None = None, *, allow_anon: bool = False):
    """Jenkins REST 会话：命令里的 ``input.jenkins``（环境分层）优先于进程 env。

    jenkins_env 由编排层下发时按 env_id 实时解析（{base_url, username, token}），
    每请求级生效；没带环境时才退回 JENKINS_URL/JENKINS_USER/JENKINS_TOKEN。
    allow_anon=True 用于**命令自带完整 URL** 的场合（watch / 手填地址）：此时 base
    只是摆设，匿名请求即可（与编排层 /api/jenkins/builds 同一权限模型）；
    只有「按 job 名拼路径」才真正要求 base 存在。
    """
    import requests

    base = str((jenkins_env or {}).get("base_url") or "").rstrip("/")
    user = str((jenkins_env or {}).get("username") or "")
    token = str((jenkins_env or {}).get("token") or "")
    if not base:
        base = (os.environ.get("JENKINS_URL") or "").rstrip("/")
        user, token = os.environ.get("JENKINS_USER") or "", os.environ.get("JENKINS_TOKEN") or ""
    if not base and not allow_anon:
        raise Blocked(
            "source_unavailable",
            "Jenkins 未配置：命令未携带环境凭据，且无 JENKINS_URL/JENKINS_USER/JENKINS_TOKEN 环境变量",
        )
    sess = requests.Session()
    if user:
        sess.auth = (user, token)
    return sess, base


def _pipeline_api(base: str, pipeline: str | None, pipeline_url: str | None) -> str:
    """pipeline 的 api/json 地址：手填 URL 原样拼接（不校验合法性）；仅名字按 JENKINS_URL 拼 job 路径。

    pipeline 字段本身是完整 URL 时也直接当地址用：旧巡检计划把 URL 存进了名字
    字段（scan._normalize_pipeline 已修，这里是 agent 侧双保险），按名字拼会产出
    {base}/job/http:/... 这种坏地址。
    """
    if pipeline_url:
        return f"{pipeline_url.rstrip('/')}/api/json"
    if re.match(r"^https?://", str(pipeline or ""), re.I):
        return f"{str(pipeline).rstrip('/')}/api/json"
    segs = [s for s in str(pipeline or "").split("/") if s and s.lower() != "job"]
    if not segs:
        raise Blocked("source_unavailable", f"pipeline 标识不可用: {pipeline!r}")
    if not base:
        raise Blocked(
            "source_unavailable",
            f"按 job 名「{pipeline}」拼地址需要 Jenkins base：命令未携带环境且无 JENKINS_URL 环境变量",
        )
    return f"{base}/job/" + "/job/".join(segs) + "/api/json"


def _console_tail(sess, build_url, number: Any) -> str:
    if not build_url:
        return ""
    try:
        resp = sess.get(f"{str(build_url).rstrip('/')}/consoleText", timeout=20)
        resp.raise_for_status()
        return resp.text[-CONSOLE_TAIL:]
    except Exception as exc:
        log.warning(
            "jenkins_console_failed", extra={"ctx": {"build": number, "err": _redact(exc)[:200]}}
        )
        return ""


def _build_rows_from(doc: dict, job_hint: str, sess, *, depth: int = 0) -> list[dict[str, Any]]:
    """api/json 响应归一成与 mock feed 相同的 builds 行；folder（含 jobs）逐层展开（最多 2 层）。"""
    rows: list[dict[str, Any]] = []
    sub_jobs = doc.get("jobs") or []
    if sub_jobs and depth < 2:  # folder/视图：同一 pipeline 返回多个 job，逐个展开
        for j in sub_jobs:
            url = (j.get("url") or "").rstrip("/")
            try:
                resp = sess.get(f"{url}/api/json", params={"tree": SUB_TREE}, timeout=15)
                resp.raise_for_status()
            except Blocked:
                raise
            except Exception as exc:
                raise Blocked(
                    "source_unavailable", _redact(f"Jenkins 子 job 请求失败 {j.get('name')}: {exc}")
                ) from exc
            rows.extend(_build_rows_from(resp.json(), str(j.get("name") or ""), sess, depth=depth + 1))
        return rows
    for b in doc.get("builds") or []:
        number = b.get("number")
        result = str(b.get("result") or "UNKNOWN")
        log_excerpt = ""
        if result in ERROR_RESULTS:  # 只对失败 build 拉控制台尾部
            log_excerpt = _console_tail(sess, b.get("url"), number)
        rows.append(
            {
                "job": job_hint,
                "build": number,
                "result": result,
                "branch": None,
                "duration_s": (b.get("duration") or 0) / 1000.0,
                "started_at": _iso_ms(b.get("timestamp")),
                "log_excerpt": log_excerpt,
                "context": {},
            }
        )
    return rows


def _fetch_jenkins_builds(
    pipeline: str | None,
    pipeline_url: str | None,
    lookback: str,
    jenkins_env: dict | None = None,
) -> list[dict[str, Any]]:
    """Jenkins REST 拉最近 builds，归一成 feed 兼容行；请求失败走 Blocked(source_unavailable)。"""
    # 手填全地址时 base 只是摆设，匿名请求即可（与编排层刷新构建号接口同一权限模型）；
    # 只有名字拼接路径才真正要求 base，由 _pipeline_api 自己拦。
    has_full_url = bool(pipeline_url) or bool(re.match(r"^https?://", str(pipeline or ""), re.I))
    sess, base = _jenkins_session(jenkins_env, allow_anon=has_full_url)
    api = _pipeline_api(base, pipeline, pipeline_url)
    try:
        resp = sess.get(api, params={"tree": JENKINS_TREE}, timeout=15)
        resp.raise_for_status()
        doc = resp.json()
    except Exception as exc:
        if isinstance(exc, Blocked):
            raise
        raise Blocked("source_unavailable", _redact(f"Jenkins 请求失败 {api}: {exc}")) from exc
    job_hint = str(doc.get("name") or pipeline or "jenkins")
    rows = _build_rows_from(doc, job_hint, sess)
    seconds = _lookback_seconds(lookback)
    if seconds is not None:
        cutoff = datetime.now(UTC).timestamp() - seconds
        # 无时间戳 / 时间戳坏（_row_epoch → None）的行一律保留：宁可多观测，不许静默蒸发
        rows = [
            r for r in rows
            if not r.get("started_at") or (ep := _row_epoch(r)) is None or ep >= cutoff
        ]
    for r in rows:  # 补 pipeline 定位上下文（下游分诊/证据可见）
        r["context"].update(
            {
                "pipeline": pipeline,
                "pipeline_url": pipeline_url or api[: -len("/api/json")],
                "source": "jenkins",
            }
        )
    log.info(
        "jenkins_builds_fetched",
        extra={"ctx": {"pipeline": pipeline, "rows": len(rows), "lookback": lookback}},
    )
    return rows


def _watch_build(url: str, build: int, jenkins_env: dict | None) -> dict[str, Any]:
    """watch 分支（契约 §1.1）：读 ``{url}{build}/api/json`` 的 building 进度位，不做窗口扫描。

    回执形状 ``{url, build, building, result?, duration_ms?, build_url?, job?, log_excerpt?}``；
    地址读不到（404/网络）→ Blocked(source_unavailable)，由编排层保留会话按策略重试。
    """
    sess, _base = _jenkins_session(jenkins_env, allow_anon=True)
    api = build_api_url(url, build)
    try:
        resp = sess.get(api, params={"tree": BUILD_TREE}, timeout=15)
        resp.raise_for_status()
        doc = resp.json()
    except Blocked:
        raise
    except Exception as exc:
        raise Blocked("source_unavailable", _redact(f"Jenkins 请求失败 {api}: {exc}")) from exc
    building = bool(doc.get("building"))
    result = None if building else (str(doc.get("result") or "").upper() or None)
    out: dict[str, Any] = {
        "url": normalize_base(url),
        "build": int(build),
        "building": building,
        "result": result,
        "duration_ms": doc.get("duration") if isinstance(doc.get("duration"), int) else None,
        "build_url": str(doc.get("url") or build_url(url, build)),
    }
    job = job_path_from_url(url)
    if job:
        out["job"] = job
    if not building and result in ERROR_RESULTS:  # 失败回执带控制台尾部，供立案取证
        tail = _console_tail(sess, doc.get("url") or build_url(url, build), build)
        if tail:
            out["log_excerpt"] = tail[:WATCH_LOG_TAIL]
    return out


def _row_epoch(row: dict) -> float | None:
    """started_at ISO → epoch；解析失败回 None（调用方按「无时间戳」保留该行）。"""
    try:
        return datetime.fromisoformat(str(row.get("started_at"))).timestamp()
    except Exception:
        return None


async def handler(ctx: Ctx) -> dict[str, Any]:
    payload = ctx.env.get("payload", {}) or {}
    src = payload.get("input", {}) or {}
    scan_id = src.get("scan_id") or ctx.env.get("run_id") or "scan-unknown"
    lookback = src.get("lookback") or "15m"
    jobs_filter = list(src.get("jobs_filter") or [])
    task_id = src.get("task_id")
    pipeline = src.get("pipeline")
    jenkins_env = src.get("jenkins") if isinstance(src.get("jenkins"), dict) else None

    # 契约 2026.12.09.102904：url 是唯一地址字段；老命令的 pipeline_url 仍兜住
    url = str(src.get("url") or "").strip()
    pipeline_url = str(src.get("pipeline_url") or "").strip() or (
        url if re.match(r"^https?://", url, re.I) else None
    )

    # ---- watch 分支（build=正整数）：只问一次 building 进度位，立刻回，不做窗口扫描 ----
    build = src.get("build")
    if isinstance(build, int) and not isinstance(build, bool):
        if not pipeline_url:
            raise Blocked("source_unavailable", f"watch 命令缺可请求的 job 地址：url={url!r}")
        out = await asyncio.to_thread(_watch_build, pipeline_url, build, jenkins_env)
        log.info(
            "watch_status_fetched",
            extra={"ctx": {"build": build, "building": out["building"], "result": out.get("result")}},
        )
        return out

    source = src.get("source") or ("jenkins" if (pipeline or pipeline_url) else "mock")

    if source == "jenkins":  # 真实 Jenkins 巡检：REST 拉取（阻塞 REST 放线程池，不卡事件循环）
        builds = await asyncio.to_thread(
            _fetch_jenkins_builds, pipeline, pipeline_url, lookback, jenkins_env
        )
        feed_name = pipeline or pipeline_url or "jenkins"
        job_default = str(pipeline) if pipeline else SOURCE_NAME
    else:
        feed = _load_feed(ctx)
        builds = list(feed.get("builds") or [])
        if pipeline:  # mock 兑底：按 pipeline(job 名) 过滤；feed 不含该 job → 空观测而非 blocked
            builds = [b for b in builds if str(b.get("job")) == pipeline]
        feed_name = _feed_file(ctx, ctx.scenario or "default")
        job_default = feed.get("job_default") or SOURCE_NAME
    known = _known_families(ctx)
    threshold = float(getattr(cfg, "noise_threshold", NOISE_SUPPRESS) or NOISE_SUPPRESS)

    # ---- 第一遍：逐 build 计算签名与初始判定 ----
    rows: list[dict[str, Any]] = []
    for b in builds:
        job = str(b.get("job") or job_default)
        number = b.get("number")
        result = str(b.get("result") or "UNKNOWN")
        if not _job_allowed(job, jobs_filter):
            continue
        log_excerpt = str(b.get("log_excerpt") or "")
        if result == "SUCCESS":
            rows.append(
                {
                    "obs_id": f"obs-{scan_id}-{number}",
                    "source": SOURCE_NAME,
                    "job": job,
                    "build": number,
                    "result": result,
                    "signal": "none",
                    "signature": None,
                    "noise_score": 0.0,
                    "known_issue_ref": None,
                    "promoted_reason": None,
                    "suppressed": False,
                    # 成功构建也带上 console 尾部：轻量分诊（classify_only）仍然需要日志做蒸馏归档
                    "log_excerpt": log_excerpt[:MAX_EXCERPT],
                    "evidence_refs": [],
                    "context": dict(b.get("context") or {}),
                }
            )
            continue

        sig = signature_of(log_excerpt)
        family = signature_family(sig)
        entry = known.get(family)
        noise = float(entry.get("noise_score", 0.0)) if entry else 0.0
        context = dict(b.get("context") or {})
        context.update(
            {
                "family": family,
                "component": component_of(log_excerpt),
                "scan_id": scan_id,
                "branch": b.get("branch"),
                "duration_s": b.get("duration_s"),
                "started_at": b.get("started_at"),
            }
        )
        row = {
            "obs_id": f"obs-{scan_id}-{number}",
            "source": SOURCE_NAME,
            "job": job,
            "build": number,
            "result": result,
            "signal": "error",
            "signature": sig,
            "noise_score": noise,
            "known_issue_ref": family if entry else None,
            "promoted_reason": None,
            "suppressed": False,
            "log_excerpt": log_excerpt[:MAX_EXCERPT],
            "evidence_refs": [],
            "context": context,
        }
        if entry and noise >= threshold:
            row["suppressed"] = True
            context["suppressed_reason"] = "known_issue_noise"
        rows.append(row)

    # ---- 第二遍：同签名族合并（保留 build 号最大者） ----
    promoted_by_family: dict[str, dict[str, Any]] = {}
    for row in sorted(
        [r for r in rows if r["signal"] == "error" and not r["suppressed"]],
        key=lambda r: (r["build"] if isinstance(r["build"], int) else 0),
    ):
        fam = row["context"]["family"]
        keep = promoted_by_family.get(fam)
        if keep is None:
            promoted_by_family[fam] = row
            continue
        # 后来的 build 号更大 → 换主观测，旧的改判为抑制
        keep["suppressed"] = True
        keep["context"]["suppressed_reason"] = "duplicate_signature_merge"
        keep["evidence_refs"] = []
        row["context"]["duplicate_merge_count"] = (
            int(row["context"].get("duplicate_merge_count", 1)) + 1
        )
        row["context"].setdefault("duplicate_builds", []).append(keep["build"])
        promoted_by_family[fam] = row

    for row in rows:
        if row["signal"] != "error" or row["suppressed"]:
            continue
        if row["result"] in ("UNSTABLE", "ABORTED"):
            row["promoted_reason"] = "unstable_result"
        else:
            row["promoted_reason"] = "new_failure_signature"

    # ---- 第三遍：为主观测写证据（UI 侧看得到证据链） ----
    for row in rows:
        if row["signal"] != "error" or row["suppressed"]:
            continue
        uri = await ctx.evidence(
            "log_excerpt",
            row["log_excerpt"] or "",
            {
                "job": row["job"],
                "build": row["build"],
                "family": row["context"]["family"],
                "signature": row["signature"],
                "note": f"{row['job']}#{row['build']} {row['result']} 签名族 {row['context']['family']}",
            },
        )
        row["evidence_refs"] = [
            {"kind": "log_excerpt", "uri": uri, "note": f"build {row['build']} 失败段"}
        ]
    # 被抑制的观测同样落证据：UI 上能回答「这条为什么被降噪」
    for row in [r for r in rows if r["signal"] == "error" and r["suppressed"]]:
        uri = await ctx.evidence(
            "log_excerpt",
            row["log_excerpt"] or "",
            {
                "job": row["job"],
                "build": row["build"],
                "family": row["context"].get("family"),
                "signature": row["signature"],
                "suppressed": True,
                "suppressed_reason": row["context"].get("suppressed_reason"),
                "noise_score": row.get("noise_score"),
                "note": f"{row['job']}#{row['build']} 已抑制："
                f"{row['context'].get('suppressed_reason')}（噪声族 {row['context'].get('family')}）",
            },
        )
        row["evidence_refs"] = [
            {"kind": "log_excerpt", "uri": uri, "note": f"build {row['build']} 抑制证据"}
        ]

    if not promoted_by_family:
        await ctx.evidence(
            "log_excerpt",
            f"scan {scan_id} lookback={lookback}：{len(rows)} 条构建观测，无新增失败。",
            {"note": "扫描摘要（无 promoted error）", "scan_id": scan_id},
        )

    promoted = [r for r in rows if r["signal"] == "error" and not r["suppressed"]]
    suppressed = [r for r in rows if r["suppressed"]]
    counts = {"observed": len(rows), "promoted": len(promoted), "suppressed": len(suppressed)}
    log.info(
        "monitor_scan", extra={"ctx": {"scan_id": scan_id, "scenario": ctx.scenario, **counts}}
    )
    return {
        "scan_id": scan_id,
        "task_id": task_id,
        "pipeline": pipeline,
        "source": source,
        "observations": rows,
        "counts": counts,
        "scan_window": lookback,
        "source_status": [
            {
                "name": SOURCE_JENKINS if source == "jenkins" else SOURCE_NAME,
                "ok": True,
                "feed": feed_name,
                "job_default": job_default,
                "task_id": task_id,
                "pipeline": pipeline,
                "pipeline_url": pipeline_url,
                "source": source,
            }
        ],
    }
