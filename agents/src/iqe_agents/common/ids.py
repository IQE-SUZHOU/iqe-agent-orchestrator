"""taskid / subtaskid 生成规则（由巡检功能确定，Case→task 体系重构）。

- taskid    = ``task_<时间戳32字符>_<随机数16字符>``
- subtaskid = ``<taskid>_<随机数16字符>``

时间戳 32 字符：UTC ``YYYYMMDDHHMMSSffffff``（14 位秒级 + 6 位微秒，共 20 位）
再拼纳秒低 12 位（防同微秒碰撞、保持单调可读）；随机数 16 字符用
``secrets.token_hex(8)``。示例::

    task_20261202103000123456789012345678_a1b2c3d4e5f60718
    task_20261202103000123456789012345678_a1b2c3d4e5f60718_9f8e7d6c5b4a3210
"""

from __future__ import annotations

import secrets
import time
from datetime import datetime, UTC


def task_timestamp() -> str:
    """32 字符 UTC 时间串：14 位秒级 + 6 位微秒 + 12 位纳秒低位。"""
    base = datetime.now(UTC).strftime("%Y%m%d%H%M%S%f")  # 20 字符
    return base + f"{time.time_ns() % 10**12:012d}"  # 补齐到 32 字符


def new_task_id() -> str:
    """pipeline 级巡检任务 id：task_<ts32>_<rand16>。"""
    return f"task_{task_timestamp()}_{secrets.token_hex(8)}"


def new_subtask_id(task_id: str) -> str:
    """job 级分诊任务 id（原 Case）：在 taskid 基础上拼接 16 位随机数。"""
    return f"{task_id}_{secrets.token_hex(8)}"
