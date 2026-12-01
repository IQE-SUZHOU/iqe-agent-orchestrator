"""Monitor 的真实数据源：按巡检计划点名的 pipeline 去 Jenkins 取最近构建。

产出的行形状与夹具 `ci_feed/<scenario>.json` 一致（job / number / result / started_at /
duration_s / log_excerpt / context），所以 playbook 里的签名、降噪、同族合并算法一行都不用改
—— 换的只是「数据从哪来」。

口径：
- 只取已完成的构建（SUCCESS / FAILURE / UNSTABLE / ABORTED）。正在跑的构建日志还没写完，
  签出来的名会漂，所以不进观测，只在 source_status 里报「本轮跳过 N 条在跑的」。
- 只有失败/不稳定/中止的构建才去取 consoleText（签名要用日志），成功的只留元数据。
- 某条 pipeline 在 Jenkins 上不存在：不算整轮失败，写进 source_status 让 UI 看得见；
  连不上 Jenkins / 没配 Jenkins：直接 Blocked，宁可这轮巡检标成 blocked，也不拿夹具冒充真值。
"""

from __future__ import annotations

import logging

from iqe_agents.common import jenkins
from iqe_agents.runtime import Blocked

log = logging.getLogger("agent.monitor.jenkins_feed")

SOURCE_NAME = "jenkins"
SIGNED_RESULTS = ("FAILURE", "UNSTABLE", "ABORTED")


async def load_feed(pipelines: list[str], lookback: str, builds_per_job: int) -> dict:
    """返回 {builds: [...], source_status: [...]}；builds 的行与夹具同形状。"""
    if not jenkins.configured():
        raise Blocked(
            "jenkins_not_configured",
            "巡检计划要求去 Jenkins 取数，但 JENKINS_URL 未配置 —— 这一轮不拿夹具冒充真值",
        )
    builds: list[dict] = []
    status: list[dict] = []
    for job in pipelines:
        try:
            rows = await jenkins.job_recent_builds(job, lookback=lookback, limit=builds_per_job)
        except jenkins.JenkinsError as exc:
            if exc.code == "not_found":
                status.append(
                    {
                        "name": job,
                        "ok": False,
                        "code": exc.code,
                        "detail": exc.detail,
                        "observed": 0,
                    }
                )
                continue
            # 加前缀后的字符串会进 result 信封的 payload.error.code，
            # 必须是 envelope.schema.json 枚举里的项（tests/contract/test_envelope_error_codes.py 卡住）
            raise Blocked(f"jenkins_{exc.code}", f"{job}：{exc.detail}") from exc
        running = [r for r in rows if r["result"] == "RUNNING"]
        done = [r for r in rows if r["result"] != "RUNNING"]
        for r in done:
            if r["result"] in SIGNED_RESULTS:
                r["log_excerpt"] = await jenkins.console_tail(job, r["number"])
        builds.extend(done)
        status.append(
            {
                "name": job,
                "ok": True,
                "observed": len(done),
                "running_skipped": len(running),
                "server": jenkins.redacted_url(),
            }
        )

    readable = [s for s in status if s.get("ok")]
    if not readable:
        # 点名的 pipeline 一条都不存在：这轮没有可巡检的对象，标 blocked 比交一份空观测诚实
        raise Blocked(
            "jenkins_no_pipeline_readable",
            "计划里的 pipeline 在 Jenkins 上都读不到："
            + "；".join(f"{s['name']}({s.get('code')})" for s in status),
        )
    return {
        "builds": builds,
        "job_default": SOURCE_NAME,
        "source_status": status,
        "source": SOURCE_NAME,
    }
