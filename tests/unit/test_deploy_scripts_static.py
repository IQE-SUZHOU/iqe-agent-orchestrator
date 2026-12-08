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
3. 把 2026-12-01 与 2026-12-08 的两个裁决钉成断言：entrypoint 逐进程传 ``AGENT_MODE``；
   **2026-12-08 收口**：agents 不再打入两个编排层镜像（root 与 allinone），
   entrypoint 不再有 mock 启动循环，mode/账号清单从编排层自己的 bus_config 读，
   大屏页必须烘进镜像。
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


def test_entrypoint_has_no_mock_agent_startup(entrypoint_text: str) -> None:
    """2026-12-08 收口（用户口径）：消费端不打入编排层服务。

    旧断言（RUN_MOCK_AGENTS 默认 0 + 开关包住循环）随裁决一起作废；
    新契约是更硬的：整个 entrypoint 里不允许存在 agent 启动路径。
    """
    assert "RUN_MOCK_AGENTS=" not in entrypoint_text, "RUN_MOCK_AGENTS 开关应该已删除（只允许出现在历史注释里）"
    assert re.search(r'^[ \t]*start_proc "agent-', entrypoint_text, re.MULTILINE) is None, \
        "entrypoint 仍在起 agent 进程"
    code_only = "\n".join(line for line in _lines(REPO / "deploy/allinone/entrypoint.sh") if not line.strip().startswith("#"))
    assert "iqe_agents." not in code_only, "非注释代码里还在引用 iqe_agents——镜像里已经没有这个包了"


def test_entrypoint_reads_mode_list_from_bus_queues(entrypoint_text: str) -> None:
    """进程清单只能有 bus-queues.json 这一份来源，抄第二份必然漂移。
    2026-12-08 起读方换成编排层自己的 bus_config（镜像里不再有 iqe_agents 可 import）。"""
    assert "mode_keys()" in entrypoint_text, "entrypoint 不再从 bus_config 读 mode 清单"
    assert "from iqe_orchestrator.common import bus_config" in entrypoint_text, \
        "mode 清单还在从 iqe_agents 的 bus_config 读——那个包已不进镜像"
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


@pytest.mark.parametrize("dockerfile", ["Dockerfile", "deploy/allinone/Dockerfile"])
def test_images_exclude_agents_and_ship_bigscreen(dockerfile: str) -> None:
    """2026-12-08 收口：两个编排层镜像都不再安装 agents（消费端是外部服务）；
    大屏页必须烘进镜像——线上没有仓库根目录，bigscreen_dist 是唯一命中路径。

    历史：2026-11-30 develop 首次「去 Agent 打包」；2026-12-01 合并短暂回装
    （装但默认不起，RUN_MOCK_AGENTS 开关）；2026-12-08 用户终裁：不打入。
    """
    text = _text(dockerfile)
    assert re.search(r"^COPY agents/", text, re.MULTILINE) is None, f"{dockerfile} 仍在拷装 agents"
    assert re.search(r"pip install[^\n]*\./agents", text) is None, f"{dockerfile} 的 pip install 还带着 ./agents"
    assert (
        re.search(r"^COPY bigscreen3d\s+./orchestrator/src/iqe_orchestrator/bigscreen_dist", text, re.MULTILINE)
        is not None
    ), f"{dockerfile} 的 3D 大屏静态页没烘进镜像，线上 /bigscreen3d/ 会 404"


# ---------------------------------------------------------------- 构建指纹接线


_BUILD_ARGS = ("IQE_VERSION", "IQE_BUILD_NUMBER", "IQE_GIT_SHA", "IQE_BUILT_AT", "IQE_IMAGE")


def _text(rel: str) -> str:
    p = REPO / rel
    assert p.exists(), f"{rel} 不在了"
    return p.read_text(encoding="utf-8")


@pytest.mark.parametrize("script", ["deploy/build_image.sh", "deploy/build_allinone.sh"])
def test_build_scripts_stamp_version_and_build_number(script: str) -> None:
    """构建脚本必须把 Version 与 Build Number 打进 tag、build-arg 与机器可读行。

    断的不是风格，是这条链路：tag = v<版本>-<构建号> → 镜像 ENV/LABEL/build_info.json
    → GET /api/config 的 build 段 → 设置页「关于」。任何一环断了，界面上的构建号
    就跟 Harbor 里那个镜像对不上，出事时按构建号找不到镜像。
    """
    text = _text(script)
    assert "tools/build_stamp.py version" in text, f"{script} 没有从 VERSION 读版本"
    assert "tools/build_stamp.py check" in text, f"{script} 构建前不校验版本声明一致性"
    assert "tools/build_stamp.py build-number" in text, f"{script} 没有生成构建号"
    assert 'TAG="v${VERSION}-${BUILD_NUMBER}"' in text, f"{script} 的 tag 不再是 v<版本>-<构建号>"
    for arg in _BUILD_ARGS:
        assert f"--build-arg {arg}=" in text, f"{script} 没把 {arg} 传进镜像"
    assert "##VERSION=" in text and "##BUILD_NUMBER=" in text, f"{script} 没打印 ##VERSION=/##BUILD_NUMBER="
    assert 'echo "VERSION=$VERSION"' in text and 'echo "BUILD_NUMBER=$BUILD_NUMBER"' in text, (
        f"{script} 的 .last_build 没记 VERSION/BUILD_NUMBER，下游只能靠猜 tag"
    )


@pytest.mark.parametrize("dockerfile", ["Dockerfile", "deploy/allinone/Dockerfile"])
def test_dockerfiles_ship_the_build_fingerprint(dockerfile: str) -> None:
    text = _text(dockerfile)
    for arg in _BUILD_ARGS:
        assert re.search(rf"^ARG {arg}=", text, re.MULTILINE), f"{dockerfile} 缺 ARG {arg}"
    assert "/etc/iqe/build_info.json" in text, f"{dockerfile} 没写 /etc/iqe/build_info.json（buildinfo 的第 2 优先级）"
    assert 'io.iqe.build-number="$IQE_BUILD_NUMBER"' in text, f"{dockerfile} 没打 io.iqe.build-number 标签"
    assert 'org.opencontainers.image.revision="$IQE_GIT_SHA"' in text, f"{dockerfile} 没打 OCI revision 标签"
    # 指纹层必须在 pip install 之后：这几个参数每次构建都变，放前面会让每次构建重装依赖
    assert text.index("/etc/iqe/build_info.json") > text.index("pip install"), (
        f"{dockerfile} 的构建指纹层写在 pip install 之前，每次构建都会重装依赖"
    )


def test_deploy_image_accepts_build_number() -> None:
    """部署端能只报构建号；对不上必须拒绝，不能悄悄换成 latest。"""
    text = _text("deploy/deploy_image.sh")
    assert 'BUILD_NUMBER:-' in text, "deploy_image.sh 不支持按构建号指定镜像"
    assert "对不上" in text, "构建号与 .last_build 对不上时没有明确报错"
    assert "latest" not in text.split("IMAGE_TAG")[0][:400], "取镜像的入口里出现了 latest（会盖掉生产镜像）"
    # 用户报的构建号必须在 source .last_build 之前存下来：那文件里也有一行 BUILD_NUMBER=…，
    # 顺序反了就被覆盖，报错信息里显示的构建号是"上一次构建"的（实测踩过）。
    assert "WANTED_BUILD_NUMBER=\"${BUILD_NUMBER:-}\"" in text, "没在 source .last_build 之前留住用户报的构建号"
    assert text.index("WANTED_BUILD_NUMBER=\"${BUILD_NUMBER:-}\"") < text.index('. "$(dirname "$0")/.last_build"'), (
        "留住构建号的那行必须在 source 之前"
    )


@pytest.mark.parametrize("script", ["deploy/build_image.sh", "deploy/build_allinone.sh"])
def test_last_build_state_file_is_sourced_safely(script: str) -> None:
    """``.last_build`` 是被别的脚本 ``source`` 的，值里有空格就必须带引号。

    实测踩过的形状：PUSH=0 时 DIGEST 写的是「未推送（本地 image id sha256:…）」，
    没引号 → ``source`` 时 bash 把 ``image`` 当成命令执行 → 下游脚本 127 退出，
    报错长得跟"要部署哪个镜像"毫无关系。
    """
    text = _text(script)
    assert 'echo "DIGEST=\\"$DIGEST\\""' in text, f"{script} 写 .last_build 时没给 DIGEST 加引号"
