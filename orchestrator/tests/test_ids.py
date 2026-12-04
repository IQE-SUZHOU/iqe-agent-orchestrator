"""ids.py 格式契约单测：三段式 taskid 的长度、字符集与前缀规则（全部离线）。

口径（取消 subtask 概念之后，唯一一把尺）::

    task_<32 位时间戳>_<16 位随机>            下发给 monitor 的触发 id：不占 tasks 行
    task_<32 位时间戳>_<16 位随机>_0          这次触发只回来一个 jenkins job：第三段固定 0
    task_<32 位时间戳>_<16 位随机>_<16 位随机> 回来多个 job：每个 task 各带新的 16 位随机

时间串 = ``strftime('%Y%m%d%H%M%S%f')`` 20 字符 + ``time.time_ns()%10**12`` 补零 12 字符。
"""

from __future__ import annotations

import re

from iqe_orchestrator.common.ids import (
    SINGLE_JOB_SUFFIX,
    dispatch_id_of,
    job_suffix,
    new_dispatch_task_id,
    new_task_id,
    segments,
    task_timestamp,
    trigger_rand,
)

TS32 = re.compile(r"^\d{32}$")
HEX16 = re.compile(r"^[0-9a-f]{16}$")
DISPATCH_SHAPE = re.compile(r"^task_\d{32}_[0-9a-f]{16}$")
TASK_SHAPE = re.compile(r"^task_\d{32}_[0-9a-f]{16}_(0|[0-9a-f]{16})$")


def test_task_timestamp_is_32_digits():
    ts = task_timestamp()
    assert len(ts) == 32
    assert TS32.match(ts)


def test_new_dispatch_task_id_format():
    """下发 id 只有两截：``task_`` + 32 位时间戳 + 16 位触发随机，没有第三段。"""
    did = new_dispatch_task_id()
    assert DISPATCH_SHAPE.match(did), did
    parts = segments(did)
    assert parts[0] == "task" and len(parts) == 3
    assert TS32.match(parts[1]) and HEX16.match(parts[2])
    assert len(did) == len("task_") + 32 + 1 + 16


def test_single_job_task_pins_third_segment_to_zero():
    did = new_dispatch_task_id()
    tid = new_task_id(did, single_job=True)
    assert tid == f"{did}_{SINGLE_JOB_SUFFIX}"
    assert TASK_SHAPE.match(tid), tid
    assert job_suffix(tid) == "0"


def test_multi_job_task_gets_a_fresh_random_suffix():
    """多 job：第三段是**新的** 16 位随机（不是 0、不是序号），且逐 job 互不相同。"""
    did = new_dispatch_task_id()
    tids = [new_task_id(did, single_job=False) for _ in range(4)]
    assert len(set(tids)) == 4
    for tid in tids:
        assert tid.startswith(did + "_")
        tail = tid[len(did) + 1 :]
        assert HEX16.match(tail) and tail != "0"
        assert dispatch_id_of(tid) == did, "task 反推回当时的下发 id"
    # 同一批下发派生的 task 共享触发随机段——这就是「判断最后 16 位之前的那一段」
    assert len({trigger_rand(t) for t in tids}) == 1
    assert trigger_rand(tids[0]) == segments(did)[2]


def test_dispatch_and_task_ids_are_unique_across_calls():
    a, b = new_dispatch_task_id(), new_dispatch_task_id()
    assert a != b
    assert new_task_id(a, single_job=True) != new_task_id(b, single_job=True)
    assert new_task_id(a, single_job=False) != new_task_id(a, single_job=False)


def test_reverse_lookup_helpers_reject_non_task_shapes():
    """legacy / 手填形状（ULID、裸随机串）不许被当成可反查的 taskid。"""
    for bad in ("", None, "01M8DT1NQ7MCFPS4DAMSQS26J0", "case-1", "task_short_rand"):
        assert trigger_rand(bad) is None, bad
        assert dispatch_id_of(bad) is None, bad
    assert job_suffix("01M8DT1NQ7MCFPS4DAMSQS26J0") is None
    # 下发 id 本身就是前两截：反查原样返回，第三段为空
    did = new_dispatch_task_id()
    assert dispatch_id_of(did) == did
    assert job_suffix(did) is None
