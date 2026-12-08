"""边界自证工具自身的探针定性（离线，不连 broker）。

这里守的是一条真踩过的坑：``--amqp`` 传了整条 URL，被当主机名拼进连接串，
14 条「必须不可读」的探针全因 ``Temporary failure in name resolution`` 而「通过」。
所以工具的铁律是：**只有 broker 明确拒绝才算边界生效**，连不上就是工具自己失败。
"""

from __future__ import annotations

import argparse
import asyncio
from urllib.parse import quote

import pytest

from iqe_orchestrator.tools import bus_boundary_check as bbc

pytestmark = pytest.mark.unit


# ---------------- --amqp 归一 ----------------
@pytest.mark.parametrize(
    "raw, want",
    [
        ("127.0.0.1:5672", ("127.0.0.1:5672", "")),
        ("127.0.0.1", ("127.0.0.1:5672", "")),
        ("amqp://127.0.0.1:5672/ci", ("127.0.0.1:5672", "ci")),
        ("amqp://guest:guest@rb.internal:5673/%2F", ("rb.internal:5673", "/")),
        ("  amqp://rb/vhost-a  ", ("rb:5672", "vhost-a")),
    ],
)
def test_amqp_endpoint_forms(raw: str, want: tuple[str, str]) -> None:
    assert bbc.classify_amqp_endpoint(raw) == want


@pytest.mark.parametrize("raw", ["", "   ", "amqp://", "amqp://:5672/ci"])
def test_amqp_endpoint_rejects_garbage(raw: str) -> None:
    with pytest.raises(ValueError):
        bbc.classify_amqp_endpoint(raw)


def _checker(**over: object) -> bbc.Checker:
    a = {"amqp": "127.0.0.1:5672", "vhost": "ci", "app_pass": "ci-demo-pass"}
    a.update(over)
    return bbc.Checker(argparse.Namespace(**a))


def test_connection_string_built_from_normalized_endpoint() -> None:
    # 整条 URL 也好、host:port 也好，落地的连接串必须是同一个合法地址
    for raw in ("127.0.0.1:5672", "amqp://127.0.0.1:5672/ci"):
        c = _checker(amqp=raw)
        assert c.amqp("ci_agent_monitor_scan") == (
            "amqp://ci_agent_monitor_scan:ci-demo-pass@127.0.0.1:5672/ci"
        )


def test_password_and_vhost_are_escaped() -> None:
    c = _checker(app_pass="p@ss/w", vhost="/")
    url = c.amqp("ci_orch")
    assert url == f"amqp://ci_orch:{quote('p@ss/w', safe='')}@127.0.0.1:5672/{quote('/', safe='')}"
    # 口令里的 @ 没转义会把主机名切错
    assert url.count("@") == 1


# ---------------- 异常定性 ----------------
class _FakeRefused(Exception):
    pass


def test_classify_error_table() -> None:
    assert (
        bbc.classify_amqp_error(
            _FakeRefused("ACCESS_REFUSED - access to queue 'q.agent.review.gate1' refused")
        )
        == bbc.REFUSED
    )
    assert bbc.classify_amqp_error(RuntimeError("NOT_ALLOWED ...")) == bbc.REFUSED
    assert bbc.classify_amqp_error(RuntimeError("PRECONDITION_FAILED ...")) == bbc.MISSING
    assert bbc.classify_amqp_error(RuntimeError("channel not found; queue not exists")) == (
        bbc.MISSING
    )
    # 这条就是本机踩过的假绿来源：DNS 失败 ≠ 不可读
    assert (
        bbc.classify_amqp_error(OSError("[Errno -3] Temporary failure in name resolution"))
        == bbc.ERROR
    )
    assert bbc.classify_amqp_error(RuntimeError("Connection refused")) == bbc.ERROR


def test_probe_expectation_never_green_on_transport_error() -> None:
    # 必须不可读：只有真被拒才过
    assert bbc.probe_expectation(False, bbc.REFUSED) == (True, "")
    ok, note = bbc.probe_expectation(False, bbc.ERROR)
    assert ok is False and "探针" in note
    ok, note = bbc.probe_expectation(False, bbc.MISSING)
    assert ok is False and "队列" in note
    ok, note = bbc.probe_expectation(False, bbc.READABLE)
    assert ok is False and note == ""
    # 必须可读：READABLE 才过
    assert bbc.probe_expectation(True, bbc.READABLE)[0] is True
    assert bbc.probe_expectation(True, bbc.ERROR)[0] is False


def test_try_read_reports_verdict(monkeypatch: pytest.MonkeyPatch) -> None:
    """把 connect 换掉，验证 try_read 不会把异常一律当「读不到」。"""

    async def fake_connect(url: str, **kw: object):
        if "refused-user" in url:
            raise _FakeRefused("ACCESS_REFUSED - access to queue refused for user")
        raise OSError("[Errno -3] Temporary failure in name resolution")

    monkeypatch.setattr(bbc.aio_pika, "connect_robust", fake_connect)
    c = _checker()

    verdict, detail = asyncio.run(c.try_read("refused-user", "q.agent.review.gate1"))
    assert verdict == bbc.REFUSED
    assert "ACCESS_REFUSED" in detail

    verdict, detail = asyncio.run(c.try_read("ci_agent_monitor_scan", "q.agent.monitor.scan"))
    assert verdict == bbc.ERROR
    assert "name resolution" in detail
    # 关键：这条如果被算成「不可读」，整套自证就是假的
    assert bbc.probe_expectation(False, verdict)[0] is False


def test_try_read_empty_queue_counts_as_readable(monkeypatch: pytest.MonkeyPatch) -> None:
    import aio_pika

    class _Q:
        async def get(self, **kw: object) -> None:
            raise aio_pika.exceptions.QueueEmpty

    class _Ch:
        async def declare_queue(self, *a: object, **kw: object) -> _Q:
            return _Q()

    class _Conn:
        async def channel(self, **kw: object) -> _Ch:
            return _Ch()

        async def close(self) -> None:
            return None

    async def fake_connect(url: str, **kw: object) -> _Conn:
        return _Conn()

    monkeypatch.setattr(bbc.aio_pika, "connect_robust", fake_connect)
    verdict, _ = asyncio.run(_checker().try_read("ci_agent_monitor_scan", "q.agent.monitor.scan"))
    assert verdict == bbc.READABLE
