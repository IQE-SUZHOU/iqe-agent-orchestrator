#!/usr/bin/env python3
"""最小 SDK(JSON-RPC over stdio) 探针：驱动 `dsh --profile <p>`，打印握手与事件。

用法:
  python3 sdk_probe.py                      # 只做 initialize + shutdown（冒烟）
  python3 sdk_probe.py --prompt "你的问题"    # 追加一轮 session/prompt
  python3 sdk_probe.py --profile webfetch-svc --timeout 420
"""
import argparse
import json
import os
import subprocess
import sys
import threading
import time

DEF_PROFILE = "webfetch-svc"
DEF_PROVIDER = "local-jsd-flash-next"
DEF_MODEL = "qwen3.8-flash-next-iq3_xxs"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default=DEF_PROFILE)
    ap.add_argument("--provider", default=DEF_PROVIDER)
    ap.add_argument("--model", default=DEF_MODEL)
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--session-id", default="sdk-probe-1")
    ap.add_argument("--prompt", default=None)
    ap.add_argument("--timeout", type=float, default=420)
    ap.add_argument("--raw-log", default="/tmp/sdk_probe_raw.jsonl")
    a = ap.parse_args()

    env = dict(os.environ, DSH_HOME=os.environ.get("DSH_HOME", "/home/amd/.dsh"))
    proc = subprocess.Popen(
        ["dsh", "--profile", a.profile],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=a.cwd, env=env, text=True, bufsize=1,
    )

    err_lines = []
    def pump_err():
        for line in proc.stderr:
            err_lines.append(line.rstrip())
    threading.Thread(target=pump_err, daemon=True).start()

    def send(obj):
        proc.stdin.write(json.dumps(obj, ensure_ascii=False) + "\n")
        proc.stdin.flush()

    pending = {}
    done = threading.Event()
    raw = open(a.raw_log, "w")
    t0 = time.time()
    tool_names = None
    final_texts = []
    status_hist = []
    ev_count = {}

    def reader():
        nonlocal tool_names
        for line in proc.stdout:
            line = line.strip()
            if not line:
                continue
            raw.write(line + "\n"); raw.flush()
            try:
                msg = json.loads(line)
            except Exception:
                print(f"[非 JSON 行] {line[:200]}")
                continue
            if "id" in msg and "method" not in msg:
                fut = pending.pop(msg["id"], None)
                if fut is not None:
                    fut.append(msg)
                continue
            method = msg.get("method")
            params = msg.get("params") or {}
            if method == "session.event":
                ev = params.get("event") or {}
                et = ev.get("type") or "?"
                ev_count[et] = ev_count.get(et, 0) + 1
                data = ev.get("data") or {}
                if et == "request/header":
                    hdr = data.get("header") or {}
                    tools = [t.get("name") for t in (hdr.get("tools") or [])]
                    tool_names = tools
                    print(f"[{el()}] >>> 模型可见工具 TOOLS: {tools}")
                elif et in ("tool/call", "tool/result"):
                    print(f"[{el()}] {et}: {json.dumps(data, ensure_ascii=False)[:600]}")
                elif et in ("message/created", "message/content", "assistant/message"):
                    s = json.dumps(data, ensure_ascii=False)
                    if '"text"' in s:
                        final_texts.append(s)
            elif method == "session.status":
                status_hist.append(params.get("status"))
                print(f"[{el()}] session.status -> {params.get('status')} ({params.get('sessionId')})")
            else:
                print(f"[{el()}] 通知 {method}: {json.dumps(params, ensure_ascii=False)[:300]}")
            if a.prompt and status_hist[-2:] == ["running", "idle"]:
                done.set()

    def el():
        return f"{time.time() - t0:6.1f}s"

    threading.Thread(target=reader, daemon=True).start()

    def rpc(method, params, timeout):
        rid = len(pending) + 1
        box = pending[rid] = []
        send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        deadline = time.time() + timeout
        while not box and time.time() < deadline:
            time.sleep(0.05)
        if not box:
            raise TimeoutError(f"{method} 无响应")
        box = box[0]
        if "error" in box:
            raise RuntimeError(f"{method} 错误: {json.dumps(box['error'], ensure_ascii=False)}")
        return box.get("result")

    try:
        res = rpc("initialize", {"cwd": a.cwd, "provider": a.provider, "model": a.model}, 90)
        print(f"[{el()}] initialize OK -> {json.dumps(res, ensure_ascii=False)}")
        if a.prompt:
            pr = rpc("session/prompt",
                     {"sessionId": a.session_id, "contentBlocks": [{"type": "text", "text": a.prompt}]}, 30)
            print(f"[{el()}] session/prompt 已入队 messageId={pr.get('messageId')}")
            print(f"[{el()}] 等待 idle（上限 {a.timeout:.0f}s）…")
            done.wait(a.timeout)
            print(f"[{el()}] 事件类型统计: {ev_count}")
            print(f"[{el()}] 状态序列: {status_hist}")
            txts = []
            for blob in final_texts[-3:]:
                txts.append(blob[:1500])
            print(f"[{el()}] 最后的 assistant 文本片段:\n" + "\n---\n".join(txts))
        rpc("shutdown", {}, 30)
        print(f"[{el()}] shutdown OK")
    except Exception as e:
        print(f"[{el()}] !! {type(e).__name__}: {e}")
        try:
            proc.stdin.close()
        except Exception:
            pass
    finally:
        try:
            proc.wait(timeout=20)
        except Exception:
            proc.kill()
        print(f"exit={proc.returncode}")
        if err_lines:
            print("--- stderr 尾部 ---")
            print("\n".join(err_lines[-15:]))


if __name__ == "__main__":
    main()
