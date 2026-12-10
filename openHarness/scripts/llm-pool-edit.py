#!/usr/bin/env python3
"""改 IQE 模型池的一小段工具：加一份 / 撤一份 / 清场。配套 test-model-catalog-sync.sh。

为什么单独一个文件而不是塞进 bash：模型池那份配置里 `models` 是「名字 -> 那一份的配置」的字典，
而且发布前必须先跑探针、任一份探针失败就不发布——这些逻辑塞在 here-doc 里既难读也难测。

三个 mode：
  ensure-absent  池里有这份就撤掉（清上一轮遗留），没有就什么都不做
  add            照着 active 那一份复制出一份新的
  remove         撤掉这份（active 就是它时拒绝，不把默认那份删了）

不会打印 api_key。
"""

import json
import sys
import urllib.request

BASE, MODEL, MODE = sys.argv[1], sys.argv[2], sys.argv[3]


def http(method: str, path: str, payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"{BASE}{path}", data=data, method=method, headers={"content-type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=180) as resp:
        return json.loads(resp.read().decode())


def publish(doc: dict, note: str) -> None:
    probe = http("POST", "/api/llm/config/probe", {"doc": doc, "deep": False})
    counts: dict[str, int] = {}
    for item in probe.get("results", []):
        level = item.get("level", "?")
        counts[level] = counts.get(level, 0) + 1
    print(f"  探针小结：{counts}")
    if counts.get("fail"):
        print("  有探针失败，中止（不把坏配置发出去）")
        sys.exit(1)
    result = http("POST", "/api/llm/config", {"doc": doc, "note": note, "actor": "agent"})
    print(f"  发布结果：version={result.get('version')} noop={result.get('noop')} 池 {', '.join(doc.get('models', {}))}")


doc = http("GET", "/api/llm/config")["doc"]
models = doc.setdefault("models", {})
active = doc.get("active")

if MODE == "ensure-absent":
    if MODEL not in models:
        print(f"  现场干净：池里没有「{MODEL}」")
        sys.exit(0)
    models.pop(MODEL)
    publish(doc, f"清理上一轮遗留的探针 {MODEL}")
elif MODE == "add":
    template = models.get(active) or next(iter(models.values()), None)
    if template is None:
        print("  池是空的，没得抄，中止")
        sys.exit(1)
    models[MODEL] = json.loads(json.dumps(template))
    publish(doc, f"model-catalog-sync 证明：加一份 {MODEL}")
elif MODE == "remove":
    if active == MODEL:
        print(f"  active 就是「{MODEL}」，不敢撤")
        sys.exit(2)
    models.pop(MODEL, None)
    publish(doc, f"model-catalog-sync 证明：撤掉 {MODEL}")
else:
    print(f"  未知 mode：{MODE}")
    sys.exit(2)
