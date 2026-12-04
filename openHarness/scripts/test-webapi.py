#!/usr/bin/env python3
"""web-integration 插件的端到端验收：SSE 时序 / OpenAI 兼容（含流式）/ WebSocket（零依赖手撸帧）。"""
import base64
import hashlib
import json
import os
import socket
import struct
import sys
import time
import urllib.request

BASE = os.environ.get("OH_HOST", "127.0.0.1")
PORT = int(os.environ.get("OH_PORT", "3401"))
TOKEN = os.environ.get("OH_TOKEN", "svc-demo-token")
ORIGIN = os.environ.get("OH_ORIGIN", "http://127.0.0.1:8099")
Q = "用 web_fetch 抓取 http://172.31.0.3:7777/api/v2.0/projects?page=1&page_size=2 ，只输出项目名称"

def log(*a):
    print(*a, flush=True)

def http(method, path, body=None, token=True, origin=ORIGIN, stream=False, timeout=300):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(f"http://{BASE}:{PORT}{path}", data=data, method=method)
    if token:
        req.add_header("Authorization", f"Bearer {TOKEN}")
    if data is not None:
        req.add_header("content-type", "application/json")
    if origin:
        req.add_header("Origin", origin)
    t0 = time.time()
    resp = urllib.request.urlopen(req, timeout=timeout)
    if not stream:
        return resp.status, resp.read().decode(), time.time() - t0
    return resp, t0

# ── 1) POST /ask 基线 ────────────────────────────────────────────────
log("=== 1) POST /ask ===")
status, text, secs = http("POST", "/ask", {"q": Q})
body = json.loads(text)
log(f"status={status} elapsed={secs:.1f}s answer={body.get('answer')!r} tools={body.get('tools')} sid={body.get('session_id')[:8]}")

# ── 2) SSE 流式：证明增量真的逐帧到达 ────────────────────────────────
log("\n=== 2) POST /ask/stream（SSE 到达时序）===")
resp, t0 = http("POST", "/ask/stream", {"q": Q}, stream=True)
events = []
buf = b""
while True:
    chunk = resp.read(1)
    if not chunk:
        break
    buf += chunk
    while b"\n\n" in buf:
        frame, buf = buf.split(b"\n\n", 1)
        ev, data = None, None
        for line in frame.decode().splitlines():
            if line.startswith("event: "):
                ev = line[7:]
            elif line.startswith("data: "):
                data = line[6:]
        if ev is None:
            continue
        events.append((time.time() - t0, ev, data))
        log(f"  +{time.time()-t0:6.2f}s  {ev:9s} {(data or '')[:70]}")
log(f"SSE 帧数={len(events)} 事件类型={sorted(set(e for _, e, _ in events))}")

# ── 3) OpenAI 兼容（非流式）：用 urllib 模拟 SDK ─────────────────────
log("\n=== 3) POST /v1/chat/completions（非流式）===")
status, text, secs = http("POST", "/v1/chat/completions", {
    "model": "dsh-webops", "messages": [
        {"role": "system", "content": "只回答事实，不要解释。"},
        {"role": "user", "content": Q},
    ], "user": "openai-demo-user",
})
o = json.loads(text)
log(f"status={status} elapsed={secs:.1f}s object={o.get('object')} model={o.get('model')}")
log(f"content={o['choices'][0]['message']['content']!r} finish={o['choices'][0]['finish_reason']}")
log(f"dsh 字段={o.get('dsh')}")

# 会话复用：同一个 user 再问一轮，应知道上文
status, text, secs = http("POST", "/v1/chat/completions", {
    "model": "dsh-webops", "messages": [{"role": "user", "content": "我刚才让你查的是什么？一句话"}], "user": "openai-demo-user",
})
o2 = json.loads(text)
log(f"复用同一 user 的第二轮 answer={o2['choices'][0]['message']['content']!r} (turns={o2.get('dsh', {}).get('turns')})")

# ── 4) OpenAI 兼容（流式）：chunk 时序 + [DONE] ──────────────────────
log("\n=== 4) POST /v1/chat/completions（stream=true）===")
resp, t0 = http("POST", "/v1/chat/completions", {
    "model": "dsh-webops", "stream": True,
    "messages": [{"role": "user", "content": "只回复两个字：OK"}], "user": "openai-stream-user",
}, stream=True)
chunks, delta_chars, done = 0, 0, False
raw = b""
while True:
    b = resp.read(1)
    if not b:
        break
    raw += b
    while b"\n\n" in raw:
        frame, raw = raw.split(b"\n\n", 1)
        for line in frame.decode().splitlines():
            if not line.startswith("data: "):
                continue
            payload = line[6:]
            if payload == "[DONE]":
                done = True
                log(f"  +{time.time()-t0:6.2f}s  [DONE]")
                continue
            c = json.loads(payload)
            chunks += 1
            d = c["choices"][0]["delta"]
            delta_chars += len(d.get("content") or "")
            if chunks <= 3 or c["choices"][0]["finish_reason"]:
                log(f"  +{time.time()-t0:6.2f}s  chunk#{chunks} delta={d!r} finish={c['choices'][0]['finish_reason']}")
log(f"OpenAI 流式：chunks={chunks} 累计字数={delta_chars} 收到 [DONE]={done}")

# ── 5) WebSocket：零依赖手撸帧 ───────────────────────────────────────
log("\n=== 5) WS /ws ===")

def ws_handshake(token, origin):
    s = socket.create_connection((BASE, PORT), timeout=10)
    key = base64.b64encode(os.urandom(16)).decode()
    req = (f"GET /ws HTTP/1.1\r\nHost: {BASE}:{PORT}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n")
    if token:
        req += f"Authorization: Bearer {token}\r\n"
    if origin:
        req += f"Origin: {origin}\r\n"
    s.sendall((req + "\r\n").encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        piece = s.recv(4096)
        if not piece:
            break
        buf += piece
    head, rest = buf.split(b"\r\n\r\n", 1)
    return s, head.decode(errors="replace").splitlines()[0], rest

def ws_send_text(s, text):
    payload = text.encode()
    mask = os.urandom(4)
    n = len(payload)
    hdr = b"\x81"
    if n < 126:
        hdr += bytes([0x80 | n])
    elif n < 65536:
        hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
    else:
        hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
    s.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

def ws_recv(s, buf, timeout=240):
    s.settimeout(timeout)
    frames = []
    try:                       # 超时/断连不抛，返回已收到的部分（老版本这里直接把脚本崩掉）
        while True:
            while len(buf) < 2:
                piece = s.recv(65536)
                if not piece:
                    return frames, buf
                buf += piece
            b1, b2 = buf[0], buf[1]
            opcode = b1 & 0x0F
            length = b2 & 0x7F
            offset = 2
            if length == 126:
                while len(buf) < 4:
                    buf += s.recv(65536)
                length = struct.unpack(">H", buf[2:4])[0]
                offset = 4
            elif length == 127:
                while len(buf) < 10:
                    buf += s.recv(65536)
                length = struct.unpack(">Q", buf[2:10])[0]
                offset = 10
            while len(buf) < offset + length:
                piece = s.recv(65536)
                if not piece:
                    return frames, buf
                buf += piece
            payload = buf[offset:offset + length]
            buf = buf[offset + length:]
            if opcode == 0x1:
                frames.append(payload.decode())
                try:
                    kind = json.loads(payload.decode()).get("type")
                except Exception:
                    kind = None
                if kind in ("done", "error"):
                    return frames, buf      # 服务端发完 done 不主动关连接，收到终帧就走
            elif opcode == 0x8:
                return frames, buf

    except (TimeoutError, OSError):
        pass
    return frames, buf

# 5a) 负例：无 token / 错 token / 非白名单 Origin
s, line, _ = ws_handshake(None, ORIGIN)
log(f"5a 无 token      -> {line}")
s.close()
s, line, _ = ws_handshake("wrong-token", ORIGIN)
log(f"5a 错 token      -> {line}")
s.close()
s, line, _ = ws_handshake(TOKEN, "http://evil.example.com")
log(f"5a 非白名单 Origin -> {line}")
s.close()

# 5b) 正例
s, line, rest = ws_handshake(TOKEN, ORIGIN)
log(f"5b 正确握手       -> {line}")
t0 = time.time()
frames, _ = ws_recv(s, rest, timeout=5)
log(f"5b hello        -> {frames}")
ws_send_text(s, json.dumps({"type": "ask", "q": Q, "session_id": "ws-demo-1"}))
frames, _ = ws_recv(s, b"", timeout=240)
for f in frames:
    o = json.loads(f)
    log(f"  +{time.time()-t0:6.2f}s  {o.get('type'):9s} {str(o)[:110]}")
types = [json.loads(f).get("type") for f in frames]
log(f"WS 事件类型={sorted(set(types))}  是否收到 done={'done' in types}")
s.close()

log("\n全部完成")
