"""demos/ 的每个 Agent demo 都必须单文件、零仓库内依赖。

路径是 `demos/<NN>-<agent>/demo.py`：拷走这一个文件（加 `aio_pika`）
就能跑，所以这里禁止 import 仓库模块，也禁止读仓库里的样例文件。
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ROOT = REPO / "demos"

# 目录名形如 01-monitor / 07-ticketing
_AGENT_DIR = re.compile(r"^\d{2}-[a-z][a-z0-9-]*$")
_FORBIDDEN = re.compile(r"^\s*(?:from|import)\s+(?:iqe_agents|_mq_kit)\b", re.MULTILINE)


def _agent_dirs() -> list[Path]:
    return sorted(p for p in ROOT.iterdir() if p.is_dir() and not p.name.startswith("."))


@pytest.mark.unit
def test_one_folder_per_agent() -> None:
    assert (ROOT / "README.md").is_file(), "demos 缺 README.md"
    dirs = _agent_dirs()
    assert len(dirs) == 8, f"应当有 8 个 Agent 目录，实际 {len(dirs)}：{[d.name for d in dirs]}"
    for d in dirs:
        assert _AGENT_DIR.match(d.name), f"{d.name} 命名应为 NN-<agent>"
        assert (d / "demo.py").is_file(), f"{d.name} 缺 demo.py"
        assert (d / "README.md").is_file(), f"{d.name} 缺 README.md"


@pytest.mark.unit
def test_agent_demos_are_self_contained() -> None:
    """除 aio_pika / 标准库外不许有依赖：不 import 仓库模块，不读仓库文件。"""
    for d in _agent_dirs():
        src = (d / "demo.py").read_text(encoding="utf-8")
        bad = _FORBIDDEN.search(src)
        assert bad is None, f"{d.name}/demo.py 仍在 import 仓库模块：{bad.group(0).strip()}"
        assert "def main(" in src and 'if __name__ == "__main__":' in src, f"{d.name} 缺 CLI 入口"
        assert "input.json" not in src, f"{d.name}/demo.py 仍在引用 input.json"
