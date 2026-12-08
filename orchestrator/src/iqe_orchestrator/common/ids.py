"""taskid 生成与反查规则（唯一 id 体系：取消 subtask 概念）。

三段式（第三段决定「这次触发出几个 job」）::

    task_<时间戳32>_<随机16>              下发给 monitor agent 的触发 id：不占 tasks 行，
                                          归档在 scans.dispatch_task_ids，并出现在每个派生 task 上
    task_<时间戳32>_<随机16>_0            monitor 只回一个 jenkins pipeline job：该 task 的第三段固定 0
    task_<时间戳32>_<随机16>_<随机16>     回了多个 job：每个 task 各带一个新的 16 位随机段

时间戳 32 字符：UTC ``YYYYMMDDHHMMSSffffff``（14 位秒级 + 6 位微秒）再拼纳秒低 12 位
（防同微秒碰撞、保持单调可读）；随机数 16 字符用 ``secrets.token_hex(8)``。

反查（「判断最后 16 位找当时触发的 taskid」）：第二段的 16 位随机就是触发随机，
SQL 侧 ``split_part(task_id, '_', 3)``（``task_`` 前缀占第 1 段），表达式索引
``idx_tasks_trigger`` 见 migrations/007_single_task_id.sql；Python 侧用 :func:`trigger_rand`。
"""

from __future__ import annotations

import secrets
import time
from datetime import datetime, UTC

SINGLE_JOB_SUFFIX = "0"


def task_timestamp() -> str:
    """32 字符 UTC 时间串：14 位秒级 + 6 位微秒 + 12 位纳秒低位。"""
    base = datetime.now(UTC).strftime("%Y%m%d%H%M%S%f")  # 20 字符
    return base + f"{time.time_ns() % 10**12:012d}"  # 补齐到 32 字符


def new_dispatch_task_id() -> str:
    """下发给 monitor agent 的触发 id：``task_<ts32>_<rand16>``（本身不是一条 task）。"""
    return f"task_{task_timestamp()}_{secrets.token_hex(8)}"


def new_task_id(dispatch_task_id: str, *, single_job: bool) -> str:
    """monitor 回来后每个 job 一条 task：单 job 固定 ``_0``，多 job 各带新 16 位随机。"""
    if single_job:
        return f"{dispatch_task_id}_{SINGLE_JOB_SUFFIX}"
    return f"{dispatch_task_id}_{secrets.token_hex(8)}"


def segments(task_id: str) -> list[str]:
    """拆成 ``["task", 时间戳32, 触发随机16, 第三段?]``；不是合法 id 返回空列表。"""
    return str(task_id or "").split("_")


def trigger_rand(task_id: str) -> str | None:
    """取触发随机段（SQL 里等价于 ``split_part(task_id, '_', 3)``）；非法 id 返回 None。"""
    parts = segments(task_id)
    if len(parts) < 3 or parts[0] != "task" or len(parts[2]) != 16:
        return None
    return parts[2]


def dispatch_id_of(task_id: str) -> str | None:
    """从 task id 回到当时的下发 id（砍掉第三段）；本身就是下发 id 时原样返回。"""
    parts = segments(task_id)
    if len(parts) < 3 or parts[0] != "task" or len(parts[2]) != 16:
        return None
    return "_".join(parts[:3])


def job_suffix(task_id: str) -> str | None:
    """第三段：``"0"`` = 这次触发只有一个 job；16 位随机 = 多 job 之一；无第三段 = 下发 id 本身。"""
    parts = segments(task_id)
    if len(parts) < 4 or parts[0] != "task":
        return None
    return parts[3]
