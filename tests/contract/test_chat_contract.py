"""聊天这一族的跨语言契约守卫。

为什么要有这个文件：`POST /api/chat` 的两侧是两种语言——Python 的 pydantic 模型与
TypeScript 的 fetch 调用，中间还夹着第三份"合同"（web-ui/docs/chat-contract.md）。
这三份东西各自由不同的人改，而它们不一致时的表现是**运行时才炸**：
前端多送一个键 → 后端 422；后端多推一帧 → 前端崩在解析上；文档写旧名 → 自研脚本照文档写就 422。
mypy 与 vue-tsc 都看不见对面，所以这里把三份东西钉在一起。

离线、不联网、不起服务：全部是读文件 + 读路由表。
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

from iqe_orchestrator.chat_api import ChatRequest, _FRAME_OF_EVENT, settings

pytestmark = pytest.mark.contract

ROOT = Path(__file__).resolve().parents[2]
CHAT_TS = ROOT / "web-ui/src/api/chat.ts"
CONTRACT_DOC = ROOT / "web-ui/docs/chat-contract.md"
API_DOC = ROOT / "docs/api/README.md"
API_CHANGELOG = ROOT / "docs/api/CHANGELOG.md"
ARCH_INDEX = ROOT / "docs/architecture/07-通信契约总表.md"
PROFILE = ROOT / "openHarness/profiles/webfetch-webapi/cordis.patch.yml"
AUDIT_TOOL = ROOT / "tools/api_doc_audit.py"


def _text(path: Path) -> str:
    assert path.is_file(), f"缺少 {path.relative_to(ROOT)}：契约守卫依赖这几份文件都在"
    return path.read_text(encoding="utf-8")


# ── 1. 请求体：前端送的键必须是后端认识的键 ─────────────────────────────


def _frontend_body_keys() -> set[str]:
    src = _text(CHAT_TS)
    # 只取 POST /api/chat 那次 fetch 的 body：往后找第一个 JSON.stringify 的物件字面量。
    at = src.index('fetch("/api/chat"')
    block = src[at : at + 900]
    body = block[block.index("JSON.stringify(") :]
    obj = body[: body.index("}),") + 1]
    keys = set(re.findall(r"([A-Za-z_][A-Za-z0-9_]*)\s*:", obj))
    assert keys, "没能从 chat.ts 里解析出请求体键：这一族契约改了写法，守卫要跟着改"
    return keys


def test_前端送出的键后端全都认识() -> None:
    backend = set(ChatRequest.model_fields)
    assert _frontend_body_keys() <= backend, (
        "chat.ts 送了后端没有的字段：ChatRequest 是 extra=forbid，多一个键就是 422，"
        f"后端认的键是 {sorted(backend)}"
    )


def test_后端要求的必填键前端全都送() -> None:
    required = {n for n, f in ChatRequest.model_fields.items() if f.is_required()}
    assert required <= _frontend_body_keys(), f"前端没送必填键 {sorted(required - _frontend_body_keys())}"


def test_命名换代后不再用_case_id_当字段名() -> None:
    assert "case_id" not in _frontend_body_keys()
    assert "subtask_id" in set(ChatRequest.model_fields)


# ── 2. 事件帧：后端可能推的每一帧，文档里都要有说法 ─────────────────────


def _emittable_frame_keys() -> set[str]:
    # _FRAME_OF_EVENT 是上游事件 → 页面帧的映射；再加上收尾与错误两种帧。
    payload_keys = {v["kind"] if isinstance(v, dict) else v for v in _FRAME_OF_EVENT.values()}
    mapped = {
        key for key in ("meta", "text", "reasoning", "trace", "usage") if key in _FRAME_OF_EVENT
    }
    assert payload_keys <= {"meta", "text", "reasoning", "trace", "usage"}
    return mapped | {"error", "done"}


def test_每一类帧在契约文档里都有登记() -> None:
    doc = _text(CONTRACT_DOC)
    missing = [k for k in sorted(_emittable_frame_keys()) if f"`{k}`" not in doc and f'"{k}"' not in doc]
    assert not missing, f"后端会推这些帧，但 chat-contract.md 没写：{missing}（前端照文档实现就会漏）"


def test_收尾标记两边一致() -> None:
    doc = _text(CONTRACT_DOC)
    assert "[DONE]" in doc, "文档没写收尾标记，前端不知道流什么时候算结束"


def test_文档里的请求体字段与后端一致() -> None:
    doc = _text(CONTRACT_DOC)
    backend = set(ChatRequest.model_fields)
    for name in backend:
        assert f"`{name}`" in doc, (
            f"后端有字段 {name}，文档里没有 `+name+` 这种可引用写法："
            "照文档写脚本的人会发现文档里找不到这个字段名"
        )


# ── 3. 四步文档仪式：改 HTTP 路由四处都要有痕迹（AGENTS.md §5.3）────────


def test_接口文档索引表里有这两行() -> None:
    doc = _text(API_DOC)
    assert re.search(r"\|\s*POST\s*\|\s*`/api/chat`\s*\|", doc), "索引表缺 POST /api/chat"
    assert re.search(r"\|\s*GET\s*\|\s*`/api/chat/health`\s*\|", doc), "索引表缺 GET /api/chat/health"


def test_接口文档正文有对应小节() -> None:
    doc = _text(API_DOC)
    assert "### `POST /api/chat`" in doc, "正文缺 POST /api/chat 小节"
    assert "### `GET /api/chat/health`" in doc, "正文缺 GET /api/chat/health 小节"


def test_变更日志登记了新增且写了前端动作() -> None:
    log = _text(API_CHANGELOG)
    at = log.index("`POST /api/chat`")
    window = log[max(0, at - 400) : at + 1600]
    assert "🆕" in window, "变更日志里这一族没打 🆕 标记"
    assert "前端动作" in window, "变更日志缺「前端动作」列内容：AGENTS.md §5.3 要求写清前端要做什么"


def test_通信契约总表也登记了这一族() -> None:
    arch = _text(ARCH_INDEX)
    assert "/api/chat" in arch, "docs/architecture/07 的通信面索引没同步：api-audit 拦不住漏这一处"


def test_审计工具不再把_chat_当成未实现() -> None:
    tree = ast.parse(_text(AUDIT_TOOL), filename=str(AUDIT_TOOL))
    planned: set[str] = set()
    scanned: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            names = [t.id for t in node.targets if isinstance(t, ast.Name)]
            if "PLANNED_CALLS" in names:
                planned = {
                    e.value for e in ast.walk(node.value) if isinstance(e, ast.Constant) and isinstance(e.value, str)
                }
            if "CHAT_API_PY" in names:
                scanned.append("chat_api")
    assert "/api/chat" not in planned, "/api/chat 已经实现了，还留在 PLANNED_CALLS 里会让 api-audit 少查一层"
    assert scanned == ["chat_api"], "审计工具没把 chat_api.py 纳入路由扫描：新端点会被报成 GONE"


# ── 4. 助手侧闸门：白名单/黑名单里的正则必须真的打得到路由 ───────────────


def _yaml_block(key: str) -> list[tuple[str, str]]:
    """从 profile 里抠出 allowWrites / denyAlways 的 (method, path) 对。

    不引 yaml 解析器（profile 里有 cordis 的 !!js 标签，标准解析器不认），
    按行抠三元组即可——这里的判据是"正则能不能命中真实路径"，不是"配置能解析"。
    """
    lines = _text(PROFILE).splitlines()
    start = next(i for i, raw in enumerate(lines) if raw.strip() == f"{key}:")
    out: list[tuple[str, str]] = []
    for line in lines[start + 1 :]:
        stripped = line.strip()
        if stripped.startswith("- { method:"):
            method = re.search(r"method:\s*'?([A-Z]+)'?", stripped)
            path = re.search(r"path:\s*'([^']+)'", stripped)
            assert method and path, f"闸门规则写法不合规，解析不出来：{stripped}"
            out.append((method.group(1), path.group(1)))
        elif stripped and not stripped.startswith("#") and not stripped.startswith("-"):
            break  # 这个块结束了
    assert out, f"profile 里 {key} 是空的：分档闸门等于没配"
    return out


def _real_paths() -> list[str]:
    from iqe_orchestrator.app import app

    found: set[str] = set()

    def add(route: object) -> None:
        path = getattr(route, "path", None)
        if not path:
            return
        # 带参数的路径换成一个真实形状的值，才能用闸门的正则去命中
        # （闸门判的是浏览器/助手实际请求的那个 URL，里面没有 {task_id} 这种花括号）
        found.add(re.sub(r"\{[^}]*\}", "task_x1_y2", path))

    def walk(route: object) -> None:
        inner = getattr(route, "original_router", None)
        if inner is not None:
            for sub in inner.routes:
                add(sub)
        for sub in getattr(route, "routes", []) or []:
            add(sub)
            walk(sub)

    walk(app)
    return sorted(found)


def test_闸门白名单每条规则都打得到真实路由() -> None:
    paths = _real_paths()
    for method, pattern in _yaml_block("allowWrites"):
        hits = [p for p in paths if re.search(pattern, p) and "{" not in p]
        assert hits, f"G1 规则 {method} {pattern} 命中 0 条路由：正则写错了，这条白名单等于没写"


def test_闸门黑名单每条规则都打得到真实路由() -> None:
    paths = _real_paths()
    for method, pattern in _yaml_block("denyAlways"):
        hits = [p for p in paths if re.search(pattern, p)]
        assert hits, f"G2 规则 {method} {pattern} 命中 0 条路由：黑名单形同虚设"


def test_允许写的档只允许POST() -> None:
    """分档设计里 G1 只有 POST：`PUT`/`PATCH` 在本仓库全是"改配置"或"改计划形状"的动作，
    出现在会被自动放行的一档，等于把 G2 从后面搬到了前面。"""
    for method, pattern in _yaml_block("allowWrites"):
        assert method == "POST", f"{method} {pattern} 放进了会被自动放行的档：这一档只收 POST"


def test_白名单与黑名单不冲突() -> None:
    """同一条真实路由不能既在放行名单又在永久禁止名单。
    运行时的判定顺序是黑名单先赢（node 侧有测试钉住），但配置里出现这种矛盾
    说明改的人没想清楚这条到底让不让做。"""
    paths = _real_paths()
    def hit(rules: list[tuple[str, str]]) -> dict[str, list[str]]:
        out: dict[str, list[str]] = {}
        for method, pattern in rules:
            out.setdefault(f"{method} ", []).extend(p for p in paths if re.search(pattern, p))
        return out

    allow = {(m, p) for m, p in _yaml_block("allowWrites")}
    deny = {(m, p) for m, p in _yaml_block("denyAlways")}
    for method, a_pat in allow:
        for d_method, d_pat in deny:
            if d_method != method:
                continue
            both = [p for p in paths if re.search(a_pat, p) and re.search(d_pat, p)]
            assert not both, f"{method} 的路径 {a_pat} 与黑名单 {d_pat} 同时命中 {both[:3]}：到底让不让做？"


def test_删除类动作全在黑名单里() -> None:
    methods = {m for m, _ in _yaml_block("denyAlways")}
    assert "DELETE" in methods, "闸门没有整体禁掉 DELETE"


def test_助手并发按插件缺省放行且排队有上限() -> None:
    """会话各自一条槽之后，「第二个请求（哪怕属于另一个会话）当场被拒」就是缺陷而不是保护。
    并发按 DSH 这个插件自己的缺省（2）放行，槽满改成排队。这里守四件事：

    1. profile 的缺省与插件源码的缺省是同一个数——改一处不改另一处，线上就跟文档不一样；
    2. 两个排队旋钮存在且都能用环境变量临时调（想把引擎让出一条路，不必改文件）；
    3. 队伍长度出现在 `/health` 里：有没有人在排队，运维不必翻日志；
    4. 同一会话串行这件事在源码里是**显式排队**，不是「撞上了才发现」。
    """
    profile = _text(PROFILE)
    line = next((row for row in profile.splitlines() if "maxConcurrent:" in row), "")
    assert "DSH_MAX_CONCURRENT || 2" in line, f"助手并发缺省不是 2：{line.strip()}"

    plugin = _text(ROOT / "openHarness/profiles/webfetch-webapi/web-integration.mjs")
    m = re.search(r"maxConcurrent:\s*z\.number\(\)\.default\((\d+)\)", plugin)
    assert m, "助手插件里没有 maxConcurrent 的缺省声明：profile 与插件谁说了算？"
    assert m.group(1) == "2", f"插件缺省是 {m.group(1)}，profile 按 2 写：两边不一致"

    for knob, env in (("maxQueue", "DSH_MAX_QUEUE"), ("maxQueueWaitMs", "DSH_MAX_QUEUE_WAIT_MS")):
        assert f"{knob}: !!js Number(process.env.{env}" in profile, f"profile 里 {knob} 没接环境变量：想收紧只能改文件"

    assert "queued: queue.length" in plugin, "/health 里没有队伍长度：有没有人排队只能翻日志"
    assert "const acquireSlot = (" in plugin and "queue.push(waiter)" in plugin, (
        "助手里没有真正的排队（先入队再争取放行）：槽满就会回到当场拒绝"
    )


# ── 5. 没配助手时的降级必须对前端可见 ───────────────────────────────────


def test_未配置时的提示语在文档与代码里是同一句() -> None:
    from iqe_orchestrator.chat_api import DISABLED_HINT

    doc = _text(API_DOC)
    assert DISABLED_HINT in doc, (
        "代码里的「助手未启用」提示与接口文档不一致：运维照文档排查会找不到这句话"
    )


def test_默认配置就是未启用() -> None:
    # 这条断言守的是"默认不安全"这个方向：不设 DSH_BASE 必须是关闭，而不是指向某个默认地址
    s = settings()
    assert not s.enabled, f"默认配置居然是启用状态（base={s.base!r}）：新环境没配助手就会往未知地址发请求"
