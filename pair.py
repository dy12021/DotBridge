"""One-time local bootstrap for a private tunnel. Expires after ten minutes."""

import json
import re
import secrets
import time
from pathlib import Path
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs
from secure import seal

ROOT = Path(__file__).resolve().parent
DEST = ROOT / "runtime/tunnel.dpapi"
PAGE = """<!doctype html><html lang=zh><meta charset=utf-8><title>DotBridge · 本机配对</title>
<style>body{max-width:500px;margin:10vh auto;font:16px/1.8 system-ui;color:#132b36}input,button{display:block;margin:8px 0 16px;padding:10px;width:100%;box-sizing:border-box}button{background:#185f56;color:white;border:0}</style>
<h2>DotBridge · 本机配对</h2>仅限本机。本次录入将使用 Windows 当前用户加密保存，完成后关闭配对服务。
<form method=post autocomplete=off><label>专用隧道 ID<input name=tid required autocomplete=off></label>
<label>受限运行密钥<input name=key type=password required autocomplete=new-password></label>
<button>加密保存并结束配对</button></form></html>"""


class Pair(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def respond(self, body, code=200):
        self.send_response(code)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Referrer-Policy", "strict-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; frame-ancestors 'none'; base-uri 'none'",
        )
        self.end_headers()
        self.wfile.write(body.encode())

    def valid(self):
        return self.headers.get(
            "Host"
        ) == self.server.authority and secrets.compare_digest(
            self.path, self.server.route
        )

    def do_GET(self):
        if not self.valid():
            return self.respond("Denied", 403)
        self.respond(PAGE)

    def do_POST(self):
        if (
            not self.valid()
            or self.headers.get("Origin") != "http://" + self.server.authority
            or self.headers.get_content_type() != "application/x-www-form-urlencoded"
        ):
            return self.respond("Denied", 403)
        n = int(self.headers.get("Content-Length", "0"))
        if not 1 <= n <= 4096:
            return self.respond("Size", 400)
        fields = parse_qs(self.rfile.read(n).decode("ascii"))
        tid = fields.get("tid", [""])[0].strip()
        key = fields.get("key", [""])[0].strip()
        if not re.fullmatch("tunnel_[A-Za-z0-9_-]{8,128}", tid) or not re.fullmatch(
            "sk-[A-Za-z0-9_.-]{24,1024}", key
        ):
            return self.respond("Invalid format", 400)
        with DEST.open("xb") as f:
            f.write(seal(json.dumps([tid, key]).encode()))
        self.server.done = True
        self.respond("<h2>本机加密保存成功，配对服务已关闭</h2>")


if __name__ == "__main__":
    DEST.parent.mkdir(exist_ok=True)
    if DEST.exists():
        raise SystemExit("Already paired")
    with HTTPServer(("127.0.0.1", 0), Pair) as srv:
        srv.timeout = 1
        srv.done = False
        srv.route = "/pair/" + secrets.token_urlsafe(24)
        srv.authority = "127.0.0.1:" + str(srv.server_port)
        print("http://" + srv.authority + srv.route, flush=True)
        end = time.monotonic() + 600
        while not srv.done and time.monotonic() < end:
            srv.handle_request()

