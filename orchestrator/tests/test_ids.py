"""ids.py 格式契约单测：taskid/subtaskid 的长度、字符集与前缀规则（全部离线）。

口径（Subtask→task/subtask 重构）：
- taskid = ``task_`` + 32 字符 UTC 时间串 + ``_`` + 16 位 hex 随机数；
- subtaskid = taskid + ``_`` + 16 位 hex 随机数（前缀必须是所属 taskid）；
- 时间串 = strftime('%Y%m%d%H%M%S%f') 20 字符 + time.time_ns()%10**12 补零 12 字符。
"""

from __future__ import annotations

import re

from iqe_orchestrator.common.ids import new_subtask_id, new_task_id, task_timestamp

TS32 = re.compile(r"^\d{32}$")
HEX16 = re.compile(r"^[0-9a-f]{16}$")


def test_task_timestamp_is_32_digits():
    ts = task_timestamp()
    assert len(ts) == 32
    assert TS32.match(ts)


def test_new_task_id_format():
    tid = new_task_id()
    assert tid.startswith("task_")
    ts, rand = tid[len("task_"):].split("_")
    assert len(ts) == 32 and TS32.match(ts)
    assert len(rand) == 16 and HEX16.match(rand)


def test_new_subtask_id_extends_task_id():
    tid = new_task_id()
    sid = new_subtask_id(tid)
    assert sid.startswith(tid + "_")
    assert len(sid) == len(tid) + 1 + 16
    assert HEX16.match(sid[len(tid) + 1:])


def test_two_task_ids_differ():
    assert new_task_id() != new_task_id()
    assert new_subtask_id(new_task_id()) != new_subtask_id(new_task_id())
