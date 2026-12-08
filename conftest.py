"""根 conftest：给漏写 ``pytestmark`` 的测试文件补默认标记。

真实事故：``make test`` 跑的是 ``-m "unit or contract"``，而标记完全靠每个测试文件自己写
``pytestmark = pytest.mark.unit``。于是**漏写一行的文件会安静地从每一次跑测里消失** ——
本地 ``pytest 那个文件`` 全绿，``make test`` 一条都不跑，绿灯完全是假的。本次 mode 拆分
发现的量级：11 个文件、95 条测试处于这种状态（含拆分新增的迁移工具、DLQ 归因、
回传发布、log_with 形状四个文件，以及更早的 test_bus_api / test_broker_mgmt /
test_common_parity 等）。

规则用目录表达，不再依赖个人自觉：

- ``tests/integration/`` → ``integration``（需要编排层 + 12 个 agent 在跑）
- ``tests/contract/``   → ``contract``（两个子项目之间的一致性）
- 其余（含 ``orchestrator/tests``、``agents/tests``、``tests/unit``）→ ``unit``

已经显式打了标记的一律不动，所以这份规则只做兜底，不会把 integration 降级成 unit。
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent
_MARKED = {"unit", "contract", "integration"}


def _default_marker_for(path: Path) -> str:
    try:
        rel = path.resolve().relative_to(ROOT).as_posix()
    except ValueError:  # 不在仓库内（极少见），按 unit 处理
        return "unit"
    if rel.startswith("tests/integration/"):
        return "integration"
    if rel.startswith("tests/contract/"):
        return "contract"
    return "unit"


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if _MARKED & {m.name for m in item.iter_markers()}:
            continue
        item.add_marker(getattr(pytest.mark, _default_marker_for(Path(str(item.fspath)))))
