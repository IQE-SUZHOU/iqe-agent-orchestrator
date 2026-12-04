#!/usr/bin/env python3
"""WS /ws 的独立验收（零依赖手撸帧）：hello → ask 的增量事件 → done → 同会话第二轮。"""
import base64, json, os, socket, struct, sys, time

BASE = os.environ.get("OH_HOST", "127.0.0.1")
PORT = int(os.environ.get("OH_PORT", "3401"))
TOKEN = os.environ.get("OH_TOKEN", "svc-demo-token")
ORIGIN = os.environ.get("OH_ORIGIN", "http://127.0.0.1:8099")

def log(*a): print(*a, flush=True)

def handshake(token=TOKEN, origin=ORIGIN):
    s = socket.create_connection((BASE, PORT), timeout=15)
    key = base64.b64encode(os.urandom(16)).decode()
    req = (f"GET /ws HTTP/1.1\r\nHost: {BASE}:{PORT}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
           f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n")
    if token: req += f"Authorization: Bearer {token}\r\n"
    if origin: req += f"Origin: {origin}\r\n"
    s.sendall((req + "\r\n").encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        p = s.recv(4096)
        if not p: break
        buf += p
    head, rest = buf.split(b"\r\n\r\n", 1)
    return s, head.decode(errors="replace").splitlines()[0], rest

def send_text(s, text):
    payload = text.encode(); mask = os.urandom(4); n = len(payload)
    hdr = b"\x81"
    if n < 126: hdr += bytes([0x80 | n])
    elif n < 65536: hdr += bytes([0x80 | 126]) + struct.pack(">H", n)
    else: hdr += bytes([0x80 | 127]) + struct.pack(">Q", n)
    s.sendall(hdr + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(payload)))

def read_until(s, buf, stop_types, deadline):
    """读到 stop_types 里的事件类型就返回；socket 超时不算失败。"""
    frames = []
    while time.time() < deadline:
        s.settimeout(max(0.5, deadline - time.time()))
        while len(buf) < 2:
            try: buf += s.recv(65536)
            except socket.timeout: return frames, buf
        length = buf[1] & 0x7F; offset = 2
        if length == 126:
            while len(buf) < 4: buf += s.recv(65536)
            length = struct.unpack(">H", buf[2:4])[0]; offset = 4
        elif length == 127:
            while len(buf) < 10: buf += s.recv(65536)
            length = struct.unpack(">Q", buf[2:10])[0]; offset = 10
        while len(buf) < offset + length:
            try: buf += s.recv(65536)
            except socket.timeout: return frames, buf
        payload = buf[offset:offset + length]; buf = buf[offset + length:]
        try: obj = json.loads(payload.decode())
        except Exception: continue
        frames.append(obj)
        if obj.get("type") in stop_types:
            return frames, buf
    return frames, buf

s, line, rest = handshake()
log(f"握手 -> {line}")
if "101" not in line: sys.exit(1)

t0 = time.time()
frames, rest = read_until(s, rest, {"hello"}, time.time() + 10)
log(f"+{time.time()-t0:5.2f}s  hello -> {frames}")

Q = "用 web_fetch 抓取 http://172.31.0.3:7777/api/v2.0/projects?page=1&page_size=2 ，只输出项目名称"
send_text(s, json.dumps({"type": "ask", "q": Q, "session_id": "ws-check-1"}))
t0 = time.time()
frames, rest = read_until(s, rest, {"done", "error"}, time.time() + 240)
seen = {}
for o in frames:
    t = o.get("type"); seen[t] = seen.get(t, 0) + 1
    if t in ("tool", "usage", "done", "error", "meta"):
        log(f"+{time.time()-t0:6.2f}s  {t:8s} {str(o)[:130]}")
log(f"事件计数={seen}")
done = next((o for o in frames if o.get("type") == "done"), None)
if done: log(f"最终答案={done.get('answer')!r} turns={done.get('turns')} tools={done.get('tools')}")

# 同一 session_id 的第二轮：应记得上文
send_text(s, json.dumps({"type": "ask", "q": "我上一条问的是什么？一句话回答", "session_id": "ws-check-1"}))
t0 = time.time()
frames, rest = read_until(s, rest, {"done", "error"}, time.time() + 240)
done2 = next((o for o in frames if o.get("type") == "done"), None)
log(f"第二轮 answer={done2.get('answer') if done2 else frames!r}")
if done2: log(f"第二轮 turns={done2.get('turns')} session_id={done2.get('session_id')}")

# 坏消息
send_text(s, json.dumps({"nope": 1}))
frames, rest = read_until(s, rest, {"error"}, time.time() + 15)
log(f"坏消息 -> {frames}")
s.close()
log("WS 验收完成")
