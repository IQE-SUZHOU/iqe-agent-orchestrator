#!/usr/bin/env python3
"""最小 ACP(stdio JSON-RPC) 探针：驱动 `dsh --profile webfetch-acp`。

用法:
  python3 acp_probe.py                      # initialize + session/new（冒烟）
  python3 acp_probe.py --prompt "问题"        # 再跑一轮 session/prompt
"""
import argparse, json, os, subprocess, sys, threading, time

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="webfetch-acp")
    ap.add_argument("--cwd", default=os.getcwd())
    ap.add_argument("--prompt", default=None)
    ap.add_argument("--timeout", type=float, default=540)
    ap.add_argument("--raw-log", default="/tmp/acp_probe_raw.jsonl")
    a = ap.parse_args()

    env = dict(os.environ, DSH_HOME=os.environ.get("DSH_HOME", "/home/amd/.dsh"))
    proc = subprocess.Popen(["dsh", "--profile", a.profile],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        cwd=a.cwd, env=env, text=True, bufsize=1)
    err = []
    threading.Thread(target=lambda: [err.append(l.rstrip()) for l in proc.stderr], daemon=True).start()

    pending, raw = {}, open(a.raw_log, "w")
    t0 = time.time()
    upd_hist, texts = {}, []

    def el(): return f"{time.time()-t0:6.1f}s"

    def reader():
        for line in proc.stdout:
            line = line.strip()
            if not line: continue
            raw.write(line + "\n"); raw.flush()
            try: msg = json.loads(line)
            except Exception:
                print(f"[非 JSON 行] {line[:200]}"); continue
            if "id" in msg and "method" not in msg:
                box = pending.pop(msg["id"], None)
                if box is not None: box.append(msg)
                continue
            m = msg.get("method"); p = msg.get("params") or {}
            if m == "session/update":
                u = (p.get("update") or {})
                ut = u.get("sessionUpdate") or u.get("type") or "?"
                upd_hist[ut] = upd_hist.get(ut, 0) + 1
                if ut in ("agent_message_chunk", "agent_thought_chunk"):
                    c = u.get("content") or {}
                    t = c.get("text") if isinstance(c, dict) else None
                    if t: texts.append(t)
                else:
                    print(f"[{el()}] update {ut}: {json.dumps(u, ensure_ascii=False)[:220]}")
            else:
                print(f"[{el()}] 通知 {m}: {json.dumps(p, ensure_ascii=False)[:220]}")

    threading.Thread(target=reader, daemon=True).start()

    def send(o):
        proc.stdin.write(json.dumps(o, ensure_ascii=False) + "\n"); proc.stdin.flush()

    def rpc(method, params, timeout):
        rid = len(pending) + 1
        box = pending[rid] = []
        send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
        end = time.time() + timeout
        while not box and time.time() < end: time.sleep(0.05)
        if not box: raise TimeoutError(f"{method} 无响应")
        b = box[0]
        if "error" in b: raise RuntimeError(f"{method} 错误: {json.dumps(b['error'], ensure_ascii=False)}")
        return b.get("result")

    try:
        r = rpc("initialize", {"protocolVersion": 1,
                               "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False}}}, 90)
        print(f"[{el()}] initialize OK -> {json.dumps(r, ensure_ascii=False)[:600]}")
        r = rpc("session/new", {"cwd": a.cwd, "mcpServers": []}, 60)
        sid = r.get("sessionId")
        print(f"[{el()}] session/new OK sessionId={sid} keys={sorted(r.keys())}")
        if a.prompt and sid:
            r = rpc("session/prompt", {"sessionId": sid, "prompt": [{"type": "text", "text": a.prompt}]}, a.timeout)
            print(f"[{el()}] session/prompt OK -> {json.dumps(r, ensure_ascii=False)[:300]}")
            print(f"[{el()}] session/update 统计: {upd_hist}")
            print(f"[{el()}] 助手文本: {''.join(texts)[:1200]}")
    except Exception as e:
        print(f"[{el()}] !! {type(e).__name__}: {e}")
    finally:
        try: proc.stdin.close()
        except Exception: pass
        try: proc.wait(timeout=20)
        except Exception: proc.kill()
        print(f"exit={proc.returncode}")
        if err: print("--- stderr 尾部 ---"); print("\n".join(err[-12:]))

if __name__ == "__main__":
    main()
