"""部署脚本的静态守门：语法能过 + 关键接线没被改坏。

真实事故（2026-12-01 合并 ``jsd_web_ui_3d`` → ``develop``）：合并解冲突时在
``deploy/allinone/entrypoint.sh`` 里留下一个孤立的裸单词 ``D``，同一次合并还把
``start_proc`` 的 ``[agent_mode]`` 参数丢了。前者让容器起来就 ``exit 127`` 无限重启
（Jenkins 部署任务 5 分钟 rollout 超时才暴出来），后者让 ``RUN_MOCK_AGENTS=1`` 时
12 个 mock Agent 全部退化成"没有 mode 的进程"。两个都跟代码逻辑无关，纯手抖，
所以守门也只能用最笨的办法：**读文件本身**。

三类检查：

1. 所有 ``*.sh`` 过 ``bash -n``（语法）。
2. 独占一行的裸单词只能是流程关键字或 heredoc 终止符——粘贴/解冲突残渣的形状就是这个。
3. 把 2026-12-01 的两个裁决钉成断言：entrypoint 逐进程传 ``AGENT_MODE``、
   ``RUN_MOCK_AGENTS`` 默认 0、Dockerfile 仍然装 ``agents`` 与 ``bigscreen_dist``。
"""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

_SKIP_DIRS = {".git", "node_modules", ".venv", "venv", "__pycache__", "dist", ".run"}

# 流程关键字与 shell 内建（heredoc 终止符、本文件定义的函数名另外扫出来）
_CONTROL_WORDS = {
    "fi",
    "done",
    "esac",
    "then",
    "else",
    "elif",
    "}",
    "{",
    "(",
    ")",
    "do",
    "break",
    "continue",
    "return",
    "exit",
    ";;",
    ":",
    # 内建命令：裸调用（不带参数）是合法的
    "echo",
    "true",
    "false",
    "set",
    "unset",
    "export",
    "local",
    "shift",
    "read",
    "cd",
    "wait",
    "trap",
    "source",
    "eval",
    "times",
    "umask",
}

_BARE_WORD = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_HEREDOC = re.compile(r"<<-?\s*['\"]?([A-Za-z_][A-Za-z0-9_]*)")
_FUNC_DEF = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\s*\(\)", re.MULTILINE)


def _shell_scripts() -> list[Path]:
    out: list[Path] = []
    for p in REPO.rglob("*.sh"):
        if set(p.relative_to(REPO).parts) & _SKIP_DIRS:
            continue
        out.append(p)
    return sorted(out)


def _lines(path: Path) -> list[str]:
    return path.read_text(encoding="utf-8").splitlines()


def test_shell_scripts_exist() -> None:
    assert _shell_scripts(), f"{REPO} 里一个 .sh 都没找到，这个测试就失效了"


@pytest.mark.parametrize("script", _shell_scripts(), ids=lambda p: p.relative_to(REPO).as_posix())
def test_shell_script_parses(script: Path) -> None:
    proc = subprocess.run(
        ["bash", "-n", str(script)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, f"bash -n 没过：{script.relative_to(REPO)}\n{proc.stderr}"


@pytest.mark.parametrize("script", _shell_scripts(), ids=lambda p: p.relative_to(REPO).as_posix())
def test_no_stray_bare_word_lines(script: Path) -> None:
    """独占一行的裸单词 = 解冲突/粘贴残渣的典型形状（本次是 ``D``）。

    合法情形只有两种：shell 流程关键字，以及 heredoc 的终止符。终止符从文件自身扫出来，
    所以新增 heredoc 不需要改这个测试。
    """
    lines = _lines(script)
    delimiters = {m.group(1) for line in lines for m in _HEREDOC.finditer(line)}
    defined = set(_FUNC_DEF.findall("\n".join(lines)))
    allowed = _CONTROL_WORDS | delimiters | defined

    bad: list[tuple[int, str]] = []
    for n, text in enumerate(lines, 1):
        word = text.strip()
        if not _BARE_WORD.match(word) or word in allowed:
            continue
        # 本文件定义过的函数、heredoc 终止符、流程关键字/内建，以及 PATH 上真实存在的
        # 命令都算合法。剩下的（本次是 ``D``）就是残渣。
        if shutil.which(word):
            continue
        bad.append((n, word))
    assert not bad, (
        f"{script.relative_to(REPO)} 里有独占一行的裸单词，几乎肯定是手抖残留："
        + "；".join(f"第 {n} 行 `{t}`" for n, t in bad)
    )


# ---------------------------------------------------------------- entrypoint 接线


@pytest.fixture(scope="module")
def entrypoint_text() -> str:
    p = REPO / "deploy/allinone/entrypoint.sh"
    assert p.exists(), "deploy/allinone/entrypoint.sh 不在了"
    return p.read_text(encoding="utf-8")


def test_entrypoint_passes_agent_mode_per_process(entrypoint_text: str) -> None:
    """``start_proc`` 必须逐进程传 AGENT_MODE。

    漏传的后果不报错：12 个进程都用默认 mode，命令在别的队列里过夜。
    """
    m = re.search(r"^start_proc\(\) \{([^\n]*)\n(.*?)\n\}", entrypoint_text, re.MULTILINE | re.DOTALL)
    assert m, "没找到 start_proc 函数体"
    header, body = m.group(1), m.group(2)
    assert "agent_mode" in header, f"start_proc 签名丢了 [agent_mode]：{header}"
    assert 'mode="${6:-}"' in body, "start_proc 没接第 6 个参数（mode）"
    assert 'mode_env="AGENT_MODE=$mode"' in body, "start_proc 没把 mode 拼成 AGENT_MODE=…"
    assert "$mode_env" in body, "start_proc 没把 $mode_env 传给 runuser env（引号包死也算错）"


def test_entrypoint_agent_loop_passes_mode(entrypoint_text: str) -> None:
    calls = re.findall(r'^[ \t]*start_proc "agent-[^;\n]*$', entrypoint_text, re.MULTILINE)
    assert calls, "没找到启动 mock Agent 的 start_proc 调用"
    for call in calls:
        assert call.rstrip().endswith('"$mode"'), f"启动 Agent 少传 mode：{call.strip()}"


def test_entrypoint_mock_agents_off_by_default(entrypoint_text: str) -> None:
    """develop 的裁决：镜像里有 Agent，但默认不起——mock 不能抢真实团队的命令。"""
    assert 'RUN_MOCK_AGENTS="${RUN_MOCK_AGENTS:-0}"' in entrypoint_text, "RUN_MOCK_AGENTS 默认值不是 0"
    assert 'if [ "$RUN_MOCK_AGENTS" = "1" ]; then' in entrypoint_text, "Agent 启动循环没有 RUN_MOCK_AGENTS 开关"
    assert entrypoint_text.count("RUN_MOCK_AGENTS") >= 3, "RUN_MOCK_AGENTS 只在赋值处出现，开关大概率被删了"


def test_entrypoint_reads_mode_list_from_bus_queues(entrypoint_text: str) -> None:
    """进程清单只能有 bus-queues.json 这一份来源，抄第二份必然漂移。"""
    assert "mode_keys()" in entrypoint_text, "entrypoint 不再从 bus_config 读 mode 清单"
    code_only = "\n".join(
        line for line in _lines(REPO / "deploy/allinone/entrypoint.sh")
        if not line.strip().startswith("#")
    )
    hardcoded = re.findall(r"81\d\d", code_only)
    assert not hardcoded, f"entrypoint 里写死了端口 {hardcoded}，应当来自 bus-queues.json"


# ---------------------------------------------------------------- Dockerfile 接线


@pytest.fixture(scope="module")
def dockerfile_text() -> str:
    p = REPO / "deploy/allinone/Dockerfile"
    assert p.exists(), "deploy/allinone/Dockerfile 不在了"
    return p.read_text(encoding="utf-8")


def test_allinone_image_ships_agents_and_bigscreen(dockerfile_text: str) -> None:
    """RUN_MOCK_AGENTS=1 的前提是镜像里 import 得到 iqe_agents；大屏页必须烘进镜像。

    2026-11-30 develop 把 Agent 从镜像里删了（去 Agent 打包），2026-12-01 合并时的裁决是
    "装但默认不起"：行为与不含 Agent 的镜像一致，要演示才起进程。
    """
    assert re.search(r"^COPY agents/src", dockerfile_text, re.MULTILINE), "镜像不再安装 agents 代码"
    assert re.search(r"pip install.*\./agents", dockerfile_text), "pip install 没带上 ./agents"
    assert (
        re.search(r"^COPY bigscreen3d\s+./orchestrator/src/iqe_orchestrator/bigscreen_dist", dockerfile_text, re.MULTILINE)
        is not None
    ), "3D 大屏静态页没烘进镜像，线上 /bigscreen3d/ 会 404"
