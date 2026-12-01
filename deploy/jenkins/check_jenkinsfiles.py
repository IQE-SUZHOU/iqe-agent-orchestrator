#!/usr/bin/env python3
"""Jenkinsfile 静态体检：在装上 Jenkins 之前拦住「一跑就炸」的错误。

为什么需要它：Jenkins 上的报错回读很慢（排队→跑→看 consoleText），而且报错点
经常离真正的错误很远。本机两条真实踩过的坑：

1. sh '''…''' 里的反斜杠。Groovy 的三单引号字符串虽然不插值，但仍然处理转义，
   写 ${VAR%%\\%} 这种 bash 惯用写法时，\\% 对 Groovy 是非法转义，
   整个 pipeline 连解析都过不去（报错：unexpected char: '\\'，行号还是脚本行号，
   看不出是 sh 块里的 bash）。
2. Declarative 的 parameters {} 要等任务跑过一次才注册；安装器把它们写进
   config.xml 时，参数类型的 XML 类名写错（jenkins.model.ChoiceParameterDefinition）
   XStream 不报错、直接丢掉那个参数 —— 必须逐个核对参数名。

用法：
    python3 deploy/jenkins/check_jenkinsfiles.py            # 体检目录下所有 *.jenkinsfile
    python3 deploy/jenkins/check_jenkinsfiles.py -v         # 连通过项一起打印
退出码：0 全部通过；1 有问题。
"""

from __future__ import annotations

import glob
import os
import re
import sys

TQ = chr(39) * 3  # '''

# Groovy 字符串里合法的反斜杠转义（单引号/三单引号通用；八进制在 Groovy 里不被 declarative 接受）
VALID_ESCAPES = set("\\'\"ntrbf$u/\n")

# sh 块里出现这些，说明 Groovy 侧对象被写进了 bash（bash 只会报 command not found）
GROOVY_ONLY_IN_SH = ("currentBuild", "readFile(", "writeFile(", "archiveArtifacts", "build job:")


def segments(text: str):
    """按 ''' 切段，返回 (是否在 sh 字符串内, 该段起始行号, 段文本)。"""
    line = 1
    for idx, seg in enumerate(text.split(TQ)):
        yield idx % 2 == 1, line, seg
        line += seg.count("\n") + 1


def check_escapes(path: str, text: str, verbose: bool) -> list[str]:
    errs = []
    for inside, base_line, seg in segments(text):
        if not inside:
            continue
        for m in re.finditer(r"\\", seg):
            nxt = seg[m.end() : m.end() + 1]
            if nxt not in VALID_ESCAPES:
                line = base_line + seg[: m.start()].count("\n")
                ctx = seg[max(0, m.start() - 45) : m.start() + 45].replace("\n", "⏎")
                errs.append(
                    "行 %d：sh '''…''' 里非法 Groovy 转义 \\%s（\\%% 之类要换成 '%%' 引号写法）\n      …%s…"
                    % (line, nxt or "EOF", ctx)
                )
        if not verbose:
            continue
    return errs


def check_groovy_comments(path: str, text: str) -> list[str]:
    """Groovy 区（三单引号之外）用 # 写注释 = 解析失败，报错只有 unexpected char: '#'。

    sh 块里用 #，Groovy 区用 //。这条规则一旦混了就整条流水线连编译都过不去。
    """
    errs = []
    for inside, base_line, seg in segments(text):
        if inside:
            continue
        for offset, line in enumerate(seg.splitlines()):
            if line.lstrip().startswith("#"):
                errs.append(
                    "行 %d：Groovy 区用 # 写注释（%s）—— 要改成 //"
                    % (base_line + offset, line.strip()[:60])
                )
    return errs


def check_groovy_calls_in_sh(path: str, text: str) -> list[str]:
    errs = []
    for inside, base_line, seg in segments(text):
        if not inside:
            continue
        for name in GROOVY_ONLY_IN_SH:
            for m in re.finditer(re.escape(name), seg):
                line = base_line + seg[: m.start()].count("\n")
                errs.append(
                    "行 %d：%s 出现在 sh 块里 —— 它是 Groovy 侧的东西，bash 只会当成命令未找到"
                    % (line, name)
                )
    return errs


# Groovy 三单引号字符串的转义还原：bash 拿到的是还原后的文本，
# 直接把源文件片段丢给 bash -n 会把 \`+换行（Groovy 里的合法续行）误判成语法错误。
_GROOVY_ESCAPES = {
    "\\": "\\",
    "'": "'",
    '"': '"',
    "n": "\n",
    "t": "\t",
    "r": "\r",
    "b": "\b",
    "f": "\f",
    "$": "$",
}


def groovy_unescape(seg: str) -> str:
    out, i = [], 0
    while i < len(seg):
        c = seg[i]
        if c == "\\" and i + 1 < len(seg):
            nxt = seg[i + 1]
            if nxt == "u" and len(seg) >= i + 6:
                try:
                    out.append(chr(int(seg[i + 2 : i + 6], 16)))
                    i += 6
                    continue
                except ValueError:
                    pass
            out.append(_GROOVY_ESCAPES.get(nxt, nxt))
            i += 2
            continue
        out.append(c)
        i += 1
    return "".join(out)


def check_bash_syntax(path: str, text: str) -> list[str]:
    """把每个 sh 块（三单引号里以 #! 开头的段）抽出来交给 bash -n 做语法检查。

    Groovy 那一关只管转义合法性；bash 自己的问题（少个 fi、引号没闭合）得让 bash 说。
    """
    import subprocess
    import tempfile

    errs = []
    for inside, base_line, seg in segments(text):
        if not inside or not seg.lstrip().startswith("#!"):
            continue
        with tempfile.NamedTemporaryFile("w", suffix=".sh", delete=False, encoding="utf-8") as fh:
            fh.write(groovy_unescape(seg))
            tmp = fh.name
        try:
            r = subprocess.run(["bash", "-n", tmp], capture_output=True, text=True)
        finally:
            os.unlink(tmp)
        if r.returncode != 0:
            errs.append(
                "sh 块（起始行 %d）bash 语法错误：\n%s"
                % (base_line, "\n".join("      " + x for x in r.stderr.strip().splitlines()))
            )
    return errs


def check_parameters(path: str, text: str) -> list[str]:
    errs = []
    m = re.search(r"parameters\s*\{", text)
    if not m:
        return [
            "缺少 parameters {} 块：安装器靠它生成 config.xml 里的参数定义（不写就只能等首跑注册）"
        ]
    depth, i = 0, m.end() - 1
    while i < len(text):
        if text[i] == "{":
            depth += 1
        elif text[i] == "}":
            depth -= 1
            if depth == 0:
                break
        i += 1
    block = text[m.end() : i]
    calls = re.findall(r"(string|booleanParam|choice|text|password)\(\s*name:\s*'([^']*)'", block)
    if not calls:
        errs.append("parameters 块里没有任何参数定义")
    seen = set()
    for kind, name in calls:
        if name in seen:
            errs.append("参数 %s 重复定义" % name)
        seen.add(name)
        if kind == "choice" and "choices" not in block[block.index(name) :]:
            errs.append("choice 参数 %s 没有 choices" % name)
    if "deploy" in os.path.basename(path) and "MODE" not in seen:
        errs.append("部署任务的 MODE 默认必须是 status（安全默认值，别删）")
    return errs


def check_deploy_safety(path: str, text: str) -> list[str]:
    errs = []
    if "deploy" not in os.path.basename(path):
        return errs
    if "MODE', choices: ['status'" not in text.replace("  ", " "):
        # 宽松判断：choices 列表第一项必须是 status
        m = re.search(r"choice\(name:\s*'MODE',\s*choices:\s*\[?\s*'([^']+)'", text)
        if not m or m.group(1) != "status":
            errs.append("MODE 的默认值（choices 第一项）必须是 status，不能是 dry-run/deploy")
    if "CONFIRM" not in text:
        errs.append("部署任务必须有 CONFIRM 二次确认闸门")
    return errs


def main() -> int:
    verbose = "-v" in sys.argv
    files = [a for a in sys.argv[1:] if not a.startswith("-")]
    if not files:
        here = os.path.dirname(os.path.abspath(__file__))
        files = sorted(glob.glob(os.path.join(here, "*.jenkinsfile")))
    if not files:
        print("✗ 没找到任何 *.jenkinsfile")
        return 1
    rc = 0
    for f in files:
        text = open(f, encoding="utf-8").read()
        errs = (
            check_escapes(f, text, verbose)
            + check_groovy_calls_in_sh(f, text)
            + check_parameters(f, text)
            + check_deploy_safety(f, text)
            + check_groovy_comments(f, text)
            + check_bash_syntax(f, text)
        )
        name = os.path.basename(f)
        if errs:
            rc = 1
            print("✗ %s" % name)
            for e in errs:
                print("   · " + e)
        else:
            print("✓ %s（转义 / Groovy 调用位置 / 参数定义 均通过）" % name)
    return rc


if __name__ == "__main__":
    sys.exit(main())
