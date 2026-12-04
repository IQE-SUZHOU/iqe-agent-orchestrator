#!/usr/bin/env python3
"""用真实 Chrome（headless）验证：别的应用的 Web 前端能不能跨源调这个最小化 DSH。

起 headless Chrome → CDP（零依赖手撸 WebSocket）→ 打开 http://127.0.0.1:<port>/index.html
→ 读页面里 window.__RESULT__。8099 在服务端 allowOrigins 白名单里，8098 不在，
用来证明"能不能通"确实由服务端的 CORS 白名单决定，而不是前端能绕过。
"""
import base64
import json
import os
import signal
import socket
import struct
import subprocess
import sys
import time
import urllib.request
import urllib.parse

CDP = 9444   # 专用端口；开跑前会确认它没被别的 Chrome 占（占过就会驱动到别人的浏览器）
PAGES = [("白名单内 Origin 8099", "http://127.0.0.1:8099/index.html"),
         ("白名单外 Origin 8098", "http://127.0.0.1:8098/index.html")]

def log(*a):
    print(*a, flush=True)

def ws_connect(port, path):
    s = socket.create_connection(("127.0.0.1", port), timeout=20)
    key = base64.b64encode(os.urandom(16)).decode()
    s.sendall((f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
               f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n").encode())
    buf = b""
    while b"\r\n\r\n" not in buf:
        buf += s.recv(4096)
    return s, buf.split(b"\r\n\r\n", 1)[1]

def ws_send(s, text):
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

class Reader:
    def __init__(self, sock, buf=b""):
        self.s = sock
        self.buf = buf

    def frame(self, timeout=120):
        self.s.settimeout(timeout)
        while True:
            while len(self.buf) < 2:
                self.buf += self.s.recv(65536)
            length = self.buf[1] & 0x7F
            offset = 2
            if length == 126:
                while len(self.buf) < 4:
                    self.buf += self.s.recv(65536)
                length = struct.unpack(">H", self.buf[2:4])[0]
                offset = 4
            elif length == 127:
                while len(self.buf) < 10:
                    self.buf += self.s.recv(65536)
                length = struct.unpack(">Q", self.buf[2:10])[0]
                offset = 10
            while len(self.buf) < offset + length:
                self.buf += self.s.recv(65536)
            payload = self.buf[offset:offset + length]
            self.buf = self.buf[offset + length:]
            try:
                return json.loads(payload.decode(errors="replace"))
            except Exception:
                continue

    def wait_for(self, mid, timeout=120):
        deadline = time.time() + timeout
        while time.time() < deadline:
            msg = self.frame(timeout=max(1, int(deadline - time.time())))
            if msg.get("id") == mid:
                return msg

def http_json(method, url, timeout=10):
    req = urllib.request.Request(url, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode())

def main():
    # 端口占用预检：曾经因为 9333 已被别的 headless Chrome 占用，脚本"就绪"检查通过，
    # 却把标签页开进了别人的浏览器里，测试结果完全不可信。
    probe = socket.socket()
    probe.settimeout(1)
    if probe.connect_ex(("127.0.0.1", CDP)) == 0:
        probe.close()
        log(f"端口 {CDP} 已被占用，先换端口或清掉占用者（不要用别的浏览器测）")
        return 2
    probe.close()
    chrome = subprocess.Popen(
        ["google-chrome", "--headless=new", f"--remote-debugging-port={CDP}",
         "--user-data-dir=/tmp/chrome-cors-profile", "--no-sandbox", "--disable-gpu",
         "--disable-dev-shm-usage", "--no-first-run", "about:blank"],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, preexec_fn=os.setsid)
    try:
        for _ in range(60):
            try:
                v = http_json("GET", f"http://127.0.0.1:{CDP}/json/version")
                log(f"Chrome 就绪：{v.get('Browser')}")
                break
            except Exception:
                time.sleep(0.5)
        else:
            log("Chrome 起不来"); return 1

        for label, url in PAGES:
            log(f"\n=== {label} → {url} ===")
            try:
                target = http_json("PUT", f"http://127.0.0.1:{CDP}/json/new?url={urllib.parse.quote(url)}")
            except Exception:
                target = http_json("GET", f"http://127.0.0.1:{CDP}/json/new?url={urllib.parse.quote(url)}")
            ws_url = target["webSocketDebuggerUrl"]
            log(f"  target id={target.get('id','?')[:8]} url={target.get('url')}")
            path = ws_url.split(str(CDP), 1)[1]
            sock, rest = ws_connect(CDP, path)
            rd = Reader(sock, rest)
            ws_send(sock, json.dumps({"id": 1, "method": "Runtime.enable"}))
            rd.wait_for(1, timeout=30)
            # Chrome 155 的 /json/new?url= 只回一个 about:blank 目标，必须自己导航过去
            ws_send(sock, json.dumps({"id": 2, "method": "Page.navigate", "params": {"url": url}}))
            rd.wait_for(2, timeout=30)
            time.sleep(1)

            result = None
            deadline = time.time() + 300
            mid = 10
            while time.time() < deadline:
                mid += 1
                ws_send(sock, json.dumps({"id": mid, "method": "Runtime.evaluate", "params": {
                    "expression": "(window.__RESULT__ && JSON.parse(window.__RESULT__).steps.length >= 3) ? window.__RESULT__ : null",
                    "returnByValue": True}}))
                msg = rd.wait_for(mid, timeout=60)
                value = (msg.get("result") or {}).get("result", {}).get("value")
                if value:
                    result = json.loads(value)
                    break
                time.sleep(2)

            if result is None:
                mid += 1
                ws_send(sock, json.dumps({"id": mid, "method": "Runtime.evaluate", "params": {
                    "expression": "document.title + ' | ' + (window.__RESULT__ || 'no result')",
                    "returnByValue": True}}))
                partial = ((rd.wait_for(mid, timeout=30) or {}).get("result") or {}).get("result", {}).get("value")
                log(f"  超时没拿到完整结果，最后状态：{partial}")
            else:
                log(f"  页面 Origin={result['origin']} 全部通过={result['allOk']}")
                for st in result["steps"]:
                    log(f"    [{'✅' if st['ok'] else '❌'}] {st['name']}\n         {st['detail']}")
            try:
                http_json("GET", f"http://127.0.0.1:{CDP}/json/close/{target['id']}")
            except Exception:
                pass
            sock.close()
        return 0
    finally:
        os.killpg(os.getpgid(chrome.pid), signal.SIGTERM)
        try:
            chrome.wait(timeout=10)
        except Exception:
            os.killpg(os.getpgid(chrome.pid), signal.SIGKILL)

if __name__ == "__main__":
    sys.exit(main())
