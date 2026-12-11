#!/usr/bin/env python3
"""北向接口文档审计：文档 / 代码 / 前端调用 / 线上 四方比对，把改动标出来。

用法：

    python tools/api_doc_audit.py                       # 本地三方（代码 vs 文档 vs 前端）
    python tools/api_doc_audit.py --live http://172.31.1.15:30099
    python tools/api_doc_audit.py --update-snapshot      # 认可现状，刷新 OpenAPI 快照
    make api-audit                                       # 等价于第一种

退出码：0 = 干净；1 = 存在待办，可直接当 CI 门禁。

边界（诚实声明）：后端未写 response_model，OpenAPI 里响应没有 schema，因此
**响应字段级变更本工具扫不到**，必须靠人工在 docs/api/CHANGELOG.md 标注。
本工具兜住的是：端点增删、请求参数/请求体 schema 变化、前端调用漂移、版本号不一致。
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import sys
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, UTC
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP_PY = ROOT / "orchestrator/src/iqe_orchestrator/app.py"
WEB_PY = ROOT / "orchestrator/src/iqe_orchestrator/web.py"
#: 挂在 APIRouter 上的路由（`app.include_router(...)` 不带额外 prefix，模块内 prefix 为准）
BUS_API_PY = ROOT / "orchestrator/src/iqe_orchestrator/bus_api.py"
BIGSCREEN_PY = ROOT / "orchestrator/src/iqe_orchestrator/bigscreen.py"
JENKINS_ENV_API_PY = ROOT / "orchestrator/src/iqe_orchestrator/jenkins_env_api.py"
#: 自然语言入口 POST /api/chat（事件流）+ GET /api/chat/health，独立模块挂在 APIRouter 上
CHAT_API_PY = ROOT / "orchestrator/src/iqe_orchestrator/chat_api.py"
LLM_GATEWAY_PY = ROOT / "orchestrator/src/iqe_orchestrator/llm_gateway.py"
DOC = ROOT / "docs/api/README.md"
CHANGELOG = ROOT / "docs/api/CHANGELOG.md"
SNAPSHOT = ROOT / "docs/api/openapi.snapshot.json"
UI_SRC = ROOT / "web-ui/src"

METHODS = ("get", "post", "put", "patch", "delete", "head", "options")

#: 非 @app.<method> 产生的路由：mount、SPA 回落、FastAPI 内建。文档里有、代码扫不到。
PAGE_EXEMPT_PREFIX = ("/ui",)
#: `/` 与 `/bigscreen3d` 有两条互斥实现（dist 在→302 且不入 OpenAPI；dist 缺→503/404），属页面入口而非数据契约
PAGE_EXEMPT = {"/", "/docs", "/openapi.json", "/redoc", "/bigscreen3d"}

#: 前端契约已定、后端尚未实现（前端默认走 mock）：UI-CALL / GONE 都放行，只做提示。
#: 前端只当外链入口展示（SettingsPage 的地址速查清单），不走 fetch：不算数据依赖。
LINK_ONLY = {"/metrics"}

#: 聊天页的数据依赖不走 client.ts，它有自己的适配器 api/chat.ts（SSE 要自己读流）。
#: 所以索引表里这两行的行号只能拿 chat.ts 校验，拿 client.ts 必然对不上。
UI_SRC_OF = {"/api/chat": "api/chat.ts", "/api/chat/health": "api/chat.ts"}

#: 契约已定、后端还没实现的调用。`/api/chat` 已在 chat_api.py 实现（事件流转发），
#: 从这张表里挪出去，改由索引表 + 正文小节记账；这张表留给以后新的「先定契约后实现」。
PLANNED_CALLS: set[str] = set()


def is_page(path: str) -> bool:
    return path in PAGE_EXEMPT or path.startswith(PAGE_EXEMPT_PREFIX)


# --------------------------------------------------------------------------- 归一化
# ${q({ limit })} 这种一层嵌套的模板插值要先整体换成 {}，否则尾部 } 会截断路径。
TMPL = re.compile(r"\$\{(?:[^{}]|\{[^{}]*\})*\}")


def _interp(m: re.Match) -> str:
    """`${encodeURIComponent(id)}` 是路径参数 → {}；`${q(f)}` 是 query 串 → ? 后被丢弃。

    第三种写法也是 query：三元拼查询串，如 `/run${wait ? "?wait=true" : ""}`。
    引号里出现 `?` 或 `&` 就说明这段插值拼的是查询串而不是路径段，
    当成 {} 会造出一个代码里根本不存在的 `/api/.../{}` 幽灵端点。
    """
    inner = m.group(0)[2:-1].strip()
    if inner.startswith("?") or re.match(r"^(?:q|qs|query)\s*[(.]", inner):
        return "?"
    # 反引号模板也算"引号"：`?prefix=${encodeURIComponent(x)}` 这类三元查询串里
    # 的 ? 在反引号段里，['"] 只认单双引号会漏判，造出 /api/.../{} 幽灵端点
    if re.search(r"""['\"`][^'\"`]*[?&]""", inner):
        return "?"
    return "{}"


def norm(path: str) -> str:
    """`/api/tasks/${encodeURIComponent(id)}/plan.yaml` ≡ `/api/tasks/{task_id}/plan.yaml`。"""
    p = TMPL.sub(_interp, path)
    p = p.split("?", 1)[0].split("#", 1)[0]
    p = re.sub(r"\{[^}]*\}", "{}", p)
    p = re.sub(r"(?:/\{\})+", "/{}", p)
    p = re.sub(r"/{2,}", "/", p)
    if len(p) > 1:
        p = p.rstrip("/")
    return p or "/"


# --------------------------------------------------------------------------- 代码侧
def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


#: 模块级 `router = APIRouter(prefix="/api/bus", ...)`：路由装饰器里只写后半段。
_ROUTER_PREFIX = re.compile(r"""APIRouter\([^)]*?prefix\s*=\s*["']([^"']*)["']""", re.S)


def _router_prefix(src: str) -> str:
    m = _ROUTER_PREFIX.search(src)
    return m.group(1).rstrip("/") if m else ""


def _routes_in(
    src_file: Path, obj_names: set[str], prefix: str = ""
) -> list[tuple[str, str, bool]]:
    """扫一个文件里 `<obj>.<method>("/x", …)` 形式的装饰器（含函数内定义的）。"""
    out: list[tuple[str, str, bool]] = []
    if not src_file.is_file():
        return out
    tree = ast.parse(src_file.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for dec in node.decorator_list:
            if not (isinstance(dec, ast.Call) and isinstance(dec.func, ast.Attribute)):
                continue
            if dec.func.attr.lower() not in METHODS:
                continue
            if not (isinstance(dec.func.value, ast.Name) and dec.func.value.id in obj_names):
                continue
            if not (dec.args and isinstance(dec.args[0], ast.Constant)):
                continue
            in_schema = not any(
                kw.arg == "include_in_schema"
                and isinstance(kw.value, ast.Constant)
                and kw.value.value is False
                for kw in dec.keywords
            )
            out.append((dec.func.attr.upper(), norm(prefix + str(dec.args[0].value)), in_schema))
    return out


def routes_from_code() -> list[tuple[str, str, bool]]:
    """ast 扫 `@app.get("/x", …)` 与 router 上的 `@router.get("/y", …)`，返回 (METHOD, path, in_schema)。"""
    out: list[tuple[str, str, bool]] = []
    out += _routes_in(APP_PY, {"app"})
    out += _routes_in(WEB_PY, {"app"})
    for src_file in (BUS_API_PY, BIGSCREEN_PY, JENKINS_ENV_API_PY, CHAT_API_PY, LLM_GATEWAY_PY):
        out += _routes_in(src_file, {"router"}, _router_prefix(_read(src_file)))
    return out


# --------------------------------------------------------------------------- 文档侧
def endpoints_from_doc() -> tuple[set[tuple[str, str]], set[tuple[str, str]], set[str]]:
    """返回 (索引表条目, 正文条目, 标注「前端在用」的 path)。

    分开收集是有意的：索引表是前端唯一的入口，**只在正文写了、索引表漏了**
    也算未同步，必须单独报出来。
    """
    text = DOC.read_text(encoding="utf-8")
    body: set[tuple[str, str]] = set()
    index: set[tuple[str, str]] = set()
    used: set[str] = set()

    # 正文与页面表里的 `GET /path` 形式
    for m in re.finditer(r"`(GET|POST|PUT|PATCH|DELETE)\s+(/[-A-Za-z0-9_/{}.]+)`", text):
        body.add((m.group(1), norm(m.group(2))))

    # 索引表行：| 1 | GET | [`/healthz`](#x) | 用途 | ✅ :48 | v1.0.0 |
    for line in text.splitlines():
        if line.count("|") < 4:
            continue
        cells = [c.strip() for c in line.split("|")]
        meth = next((c for c in cells if c in ("GET", "POST", "PUT", "PATCH", "DELETE")), None)
        if not meth:
            continue
        # 路径格形如 `/healthz`（曾带锚点链接，现统一为纯文本）
        pm = re.search(r"`(/[A-Za-z0-9_/{}.:-]*)`", line)
        if pm:
            index.add((meth, norm(pm.group(1))))
            if "✅" in line:
                used.add(norm(pm.group(1)))

    # 正文条目的「前端在用」——窗口严格止于下一个 ### 之前，避免串到下一节
    for blk in re.split(r"(?m)^###\s+", text):
        head = re.match(r"`(GET|POST)\s+(/[^`\s]+)`", blk)
        if head and "前端在用" in blk.split("\n####")[0][:600]:
            used.add(norm(head.group(2)))
    return index, body, used


# --------------------------------------------------------------------------- 前端侧
#: 与 calls_from_ui 同一条路径字面量正则：校验「索引表 UI 列的行号」是否还指着 本端点。
_UI_PATH = re.compile(r"""[`"'](/(?:api/|healthz|readyz|metrics)[A-Za-z0-9_./{}$()\-]*)""")


def ui_refs_from_doc() -> dict[str, dict]:
    """索引表的 UI 列：path → {method, lines, used}。

    行号是「前端在用：client.ts:71」这种标注的锚点，代码一改就失效 —— 单独抽出来，
    才能把「标了在用但行号指到别的接口」当成待办，而不是让人肉记得去核。
    """
    refs: dict[str, dict] = {}
    for line in DOC.read_text(encoding="utf-8").splitlines():
        if line.count("|") < 4:
            continue
        cells = [c.strip() for c in line.split("|")]
        meth = next((c for c in cells if c in ("GET", "POST", "PUT", "PATCH", "DELETE")), None)
        if not meth:
            continue
        pm = re.search(r"`(/[A-Za-z0-9_/{}.:-]*)`", line)
        if not pm:
            continue
        ui_cell = cells[5] if len(cells) > 5 else ""
        lines: list[int] = []
        for a, b in re.findall(r":(\d+)(?:-(\d+))?", ui_cell):
            lines.append(int(a))
            if b:
                lines.append(int(b))
        refs[norm(pm.group(1))] = {"method": meth, "lines": lines, "used": "✅" in line}
    return refs


def _ui_paths_in(line: str) -> set[str]:
    return {norm(m.group(1)) for m in _UI_PATH.finditer(TMPL.sub(_interp, line))}


def check_ui_refs(refs: dict[str, dict], ui: dict[str, list[str]]) -> list[str]:
    """索引表 UI 列的两类偏差（死链与未标注），UI-LINE/UI-MARK。"""
    out: list[str] = []
    src_lines_of: dict[str, list[str]] = {}

    def lines_of(path: str) -> list[str]:
        """按端点挑校验用的前端文件：默认 client.ts，聊天页那两个走 api/chat.ts。"""
        rel = UI_SRC_OF.get(path, "api/client.ts")
        if rel not in src_lines_of:
            f = UI_SRC / rel
            src_lines_of[rel] = f.read_text(encoding="utf-8").splitlines() if f.is_file() else []
        return src_lines_of[rel]
    real = real_calls(ui)
    for path, ref in sorted(refs.items()):
        if path in PLANNED_CALLS or path in LINK_ONLY:
            continue
        if path in real and not ref["used"]:
            out.append(f"UI-MARK  {path} — 索引表标「—」，但前端在调：{ui[path][0]}")
        if not ref["used"] or path not in real:
            continue  # 未用的端点没有行号可校验；标了在用却搜不到由 UI-DEAD 报
        src_lines = lines_of(path)
        for n in ref["lines"]:
            window = src_lines[max(0, n - 1) : n + 1]  # ±1 行：模板字符串常跨两行
            if any(path in _ui_paths_in(ln) for ln in window):
                break
        else:
            rel = UI_SRC_OF.get(path, "api/client.ts")
            out.append(f"UI-LINE  {path} — 索引表指向 {rel}:{ref['lines']}，那里调的不是它")
    return out


def calls_from_ui() -> dict[str, list[str]]:
    """web-ui/src 里的后端路径字面量 → 出现位置（含绕过 client.ts 的裸 fetch）。

    `<a href="/metrics">` 这类只是页面外链跳转，不是数据依赖，位置后加 `(link)`，
    以免索引表的「UI」列被误判为在用。
    """
    hits: dict[str, list[str]] = {}
    if not UI_SRC.is_dir():
        return hits
    pat = re.compile(r"""[`"'](/(?:api/|healthz|readyz|metrics)[A-Za-z0-9_./{}$()\-]*)""")
    for f in sorted(UI_SRC.rglob("*")):
        if f.suffix not in (".ts", ".vue", ".js") or not f.is_file():
            continue
        rel = f.relative_to(ROOT)
        for i, raw in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            tag = " (link)" if re.search(r"\bhref=|\btarget=", raw) else ""
            for m in pat.finditer(TMPL.sub(_interp, raw)):
                hits.setdefault(norm(m.group(1)), []).append(f"{rel}:{i}{tag}")
    return hits


def real_calls(ui: dict[str, list[str]]) -> set[str]:
    """剔除「只有外链引用」的路径——它们不是前端的数据依赖。"""
    return {p for p, where in ui.items() if any(not w.endswith(" (link)") for w in where)}


# --------------------------------------------------------------------------- 线上侧
def live_openapi(base: str) -> dict:
    with urllib.request.urlopen(base.rstrip("/") + "/openapi.json", timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def flatten(spec: dict) -> dict[str, dict]:
    """OpenAPI → {path: {METHOD: {params, body}}}，便于逐字段 diff。"""
    out: dict[str, dict] = {}
    for path, item in (spec.get("paths") or {}).items():
        for method, op in item.items():
            if method.lower() not in METHODS:
                continue
            params = sorted(
                f"{p.get('name')}:{p.get('in')}:{'req' if p.get('required') else 'opt'}"
                for p in (op.get("parameters") or [])
            )
            body = ""
            ref = (
                ((op.get("requestBody") or {}).get("content") or {})
                .get("application/json", {})
                .get("schema", {})
                .get("$ref", "")
            )
            if ref:
                sch = (spec.get("components", {}).get("schemas", {}) or {}).get(
                    ref.rsplit("/", 1)[-1], {}
                )
                req = set(sch.get("required", []))
                body = ",".join(
                    f"{k}{'!' if k in req else ''}:{v.get('type', 'any')}"
                    for k, v in sorted(sch.get("properties", {}).items())
                )
            out.setdefault(norm(path), {})[method.upper()] = {"params": params, "body": body}
    return out


def code_as_flat(code_pairs: set[tuple[str, str]]) -> dict[str, dict]:
    """没有 --live 时的降级快照：只有路径与方法，参数级 diff 不可用。"""
    out: dict[str, dict] = {}
    for m, p in sorted(code_pairs):
        out.setdefault(p, {})[m] = {"params": [], "body": ""}
    return out


# --------------------------------------------------------------------------- 版本号
def version_of(path: Path, pattern: str) -> str:
    if not path.is_file():
        return ""
    m = re.search(pattern, path.read_text(encoding="utf-8"))
    return m.group(1) if m else ""


# --------------------------------------------------------------------------- 主流程
@dataclass
class Report:
    todo: list[str] = field(default_factory=list)
    note: list[str] = field(default_factory=list)
    ok: list[str] = field(default_factory=list)


def main() -> int:
    ap = argparse.ArgumentParser(
        description="接口文档 vs 代码 vs 前端 vs 线上 一致性审计",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    ap.add_argument("--live", metavar="BASE_URL", help="顺带比对线上 /openapi.json")
    ap.add_argument(
        "--update-snapshot", action="store_true", help="用现状刷新 docs/api/openapi.snapshot.json"
    )
    ap.add_argument("--quiet", action="store_true", help="只输出问题")
    args = ap.parse_args()

    rep = Report()
    code = routes_from_code()
    code_pairs = {(m, p) for m, p, _ in code if not is_page(p)}
    index_pairs, body_pairs = endpoints_from_doc()[:2]
    doc_used = endpoints_from_doc()[2]
    doc_pairs = index_pairs | body_pairs
    ui = calls_from_ui()

    if not code_pairs:
        rep.todo.append("CODE  从 app.py/web.py 没扫到任何路由，解析器可能已失效")

    # 1 代码有、文档没登记
    for m, p in sorted(code_pairs - doc_pairs):
        rep.todo.append(f"UNDOC  {m} {p} — 代码里有这个路由，文档未登记，前端无从得知")
    # 2 文档登记了、代码没有
    for m, p in sorted(doc_pairs - code_pairs):
        if is_page(p):
            continue
        rep.todo.append(f"GONE   {m} {p} — 文档登记了但代码已无此路由，前端可能还在调")
    # 2.1 索引表与正文对不上（前端只看索引表，漏了等于没有）
    for m, p in sorted(body_pairs - index_pairs):
        if is_page(p):
            continue
        rep.todo.append(f"INDEX  {m} {p} — 正文有这条，端点索引表漏了，前端扫不到")
    for m, p in sorted(index_pairs - body_pairs):
        if is_page(p):
            continue
        rep.todo.append(f"INDEX  {m} {p} — 索引表登记了，正文没有对应小节（缺字段与错误码说明）")
    # 3 前端调了、文档没登记
    doc_paths = {p for _, p in doc_pairs}
    for p, where in sorted(ui.items()):
        if p in PLANNED_CALLS:
            continue
        if p not in doc_paths:
            rep.todo.append(f"UI-CALL  {p} — 前端在调但文档未登记：{', '.join(where[:3])}")
    for p in sorted(PLANNED_CALLS & set(ui)):
        rep.note.append(
            f"PLANNED  {p} — 契约已定、后端未实现（前端默认 mock，见 web-ui/docs/chat-contract.md）"
        )
    rep.todo.extend(check_ui_refs(ui_refs_from_doc(), ui))
    # 4 文档说在用，源码已无真调用（外链不算数据依赖）
    for p in sorted(doc_used - real_calls(ui)):
        rep.todo.append(f"UI-DEAD  {p} — 文档标「前端在用」，但 web-ui/src 已无真调用（外链不算）")

    # 5 OpenAPI 快照 diff
    spec = None
    if args.live:
        try:
            spec = live_openapi(args.live)
        except Exception as exc:
            rep.note.append(f"LIVE   拉取 {args.live}/openapi.json 失败：{str(exc)[:120]}")
    current = flatten(spec) if spec else code_as_flat(code_pairs)
    old = json.loads(SNAPSHOT.read_text(encoding="utf-8")) if SNAPSHOT.is_file() else None
    if old and not spec and not args.update_snapshot and old.get("paths"):
        # 快照带参数信息而本次没有时，参数级比对只会产出假 BREAKING
        rich = any(
            v.get("params") or v.get("body") for ops in old["paths"].values() for v in ops.values()
        )
        if rich:
            rep.note.append(
                "OFFLINE  未带 --live：本次只做路径级 diff，参数级结论需 `--live <url>` 重跑"
            )

    if args.update_snapshot:
        snap = {
            "x_api_version": version_of(DOC, r"API_VERSION：\s*`?(v[\d.]+)`?") or "v0.0.0",
            "generated_at": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "live" if spec else "code（无参数级信息，建议带 --live 再刷新）",
            "paths": current,
        }
        SNAPSHOT.write_text(json.dumps(snap, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        rep.ok.append(f"SNAP   已写入 {SNAPSHOT.relative_to(ROOT)}：{len(current)} 个路径")
        old = None

    if old:
        o_p, c_p = set(old.get("paths", {})), set(current)
        for p in sorted(o_p - c_p):
            rep.todo.append(f"⚠️ BREAKING  路径消失：{p}")
        for p in sorted(c_p - o_p):
            rep.note.append(f"🆕 ADDED  路径新增：{p}")
        for p in sorted(o_p & c_p):
            if not spec:
                continue  # 降级模式：没有运行时参数信息，跳过参数级 diff
            for m in sorted(set(old["paths"][p]) & set(current[p])):
                o, c = old["paths"][p][m], current[p][m]
                for x in sorted(set(o.get("params", [])) - set(c.get("params", []))):
                    rep.todo.append(f"⚠️ BREAKING  {m} {p} 参数消失：{x}")
                for x in sorted(set(c.get("params", [])) - set(o.get("params", []))):
                    tag = "⚠️ BREAKING " if x.endswith(":req") else "🆕 ADDED "
                    rep.todo.append(f"{tag} {m} {p} 新增参数：{x}")
                if o.get("body") != c.get("body"):
                    rep.todo.append(
                        f"♻️ COMPAT  {m} {p} 请求体变化：快照[{o.get('body') or '—'}] → 现在[{c.get('body') or '—'}]"
                    )

    # 6 版本号三处一致
    v_doc = version_of(DOC, r"API_VERSION：\s*`?(v[\d.]+)`?")
    v_log = version_of(CHANGELOG, r"当前 API_VERSION：\s*`?(v[\d.]+)`?")
    v_snap = str((old or {}).get("x_api_version", ""))
    if not v_doc:
        rep.todo.append("VERSION  README 顶部找不到 API_VERSION")
    if v_doc and v_log and v_doc != v_log:
        rep.todo.append(f"VERSION  README={v_doc} 与 CHANGELOG={v_log} 不一致")
    if v_doc and v_snap and v_snap != v_doc:
        rep.todo.append(
            f"VERSION  快照={v_snap} 与 README={v_doc} 不一致（变更被认可后跑 --update-snapshot）"
        )

    # 7 线上 vs 代码
    if spec:
        live_pairs = {(m, p) for p, ops in flatten(spec).items() for m in ops}
        for m, p in sorted(code_pairs - live_pairs):
            if p != "/":
                rep.note.append(f"DRIFT  {m} {p} 代码有、线上无（镜像滞后，或该路由未发布）")
        for m, p in sorted(live_pairs - code_pairs):
            rep.todo.append(f"DRIFT  {m} {p} 线上有、代码无（线上领先，需回灌代码）")

    if not args.quiet:
        print(
            f"审计范围：代码 {len(code_pairs)} 路由 · 文档 {len(doc_pairs)} 条 · "
            f"前端 {len(real_calls(ui))} 个真调用 + {len(ui) - len(real_calls(ui))} 个外链"
        )
        print(f"API_VERSION  README={v_doc or '-'}  CHANGELOG={v_log or '-'}  快照={v_snap or '-'}")
        print(f"OpenAPI 参数级比对：{'线上' if spec else '降级为路径级'}")
    for x in rep.todo:
        print("  [ ]", x)
    for x in rep.note:
        print("  (!)", x)
    if not args.quiet:
        for x in rep.ok:
            print("  (ok)", x)
    if not rep.todo and not rep.note:
        print("  ✓ 文档、代码、前端调用三方一致")
    print(f"\n待办 {len(rep.todo)} / 提示 {len(rep.note)}")
    return 1 if rep.todo else 0


if __name__ == "__main__":
    sys.exit(main())
