"""``log_with(logger, level, event, **ctx)`` 的调用形状守卫。

第三个位置参数就叫 ``event``，所以任何 ``log_with(..., event=xxx)`` 都会撞成
``TypeError: log_with() got multiple values for argument 'event'``。这类错的恶心之处：
只有走到那条分支才炸，而「发布事件」这条分支在拆分后第一次端到端跑通结果回传之前
根本到不了（前面卡在 ACCESS_REFUSED），于是一跑就是一片 ``case_graph_crash``。
静态扫一遍源码比等运行时撞见便宜得多。
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SRC_DIRS = [ROOT / "orchestrator" / "src", ROOT / "agents" / "src"]

_CALL = re.compile(r"log_with\((?:[^()]|\([^()]*\))*\)", re.S)


def _sources() -> list[Path]:
    out: list[Path] = []
    for d in SRC_DIRS:
        out.extend(p for p in d.rglob("*.py"))
    assert out, f"没扫到任何源码：{SRC_DIRS}"
    return out


def test_no_log_with_passes_event_kwarg() -> None:
    bad: list[str] = []
    for path in _sources():
        text = path.read_text(encoding="utf-8")
        if "log_with(" not in text:
            continue
        for call in _CALL.findall(text):
            if re.search(r"(^|[\s,(])event\s*=", call):
                line = text[: text.find(call)].count("\n") + 1
                bad.append(f"{path.relative_to(ROOT)}:{line}: {' '.join(call.split())[:120]}")
    assert bad == [], "log_with 的第三个位置参数已经是 event，别再用同名关键字：\n" + "\n".join(bad)
