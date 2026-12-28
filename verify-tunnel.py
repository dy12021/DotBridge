"""Simulated control plane -> real private tunnel binary -> live read-only MCP."""

import http.server
import json
import os
import subprocess
import threading
import time
from datetime import datetime, timezone

from secure import token
from tunnel import command

done = threading.Event()
sent = False


class Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        global sent
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        obj = {}
        if "poll" in self.path:
            if sent:
                time.sleep(0.25)
                obj = {"commands": []}
            else:
                sent = True
                obj = {
                    "commands": [
                        dict(
                            command_type="jsonrpc",
                            request_id="check",
                            shard_token="check",
                            channel="main",
                            created_at=datetime.now(timezone.utc).isoformat(),
                            headers={
                                "Content-Type": ["application/json"],
                                "Accept": ["application/json, text/event-stream"],
                            },
                            jsonrpc=dict(
                                jsonrpc="2.0",
                                id=12,
                                method="tools/call",
                                params={"name": "qq_status", "arguments": {}},
                            ),
                        )
                    ]
                }
        elif body:
            result = json.loads(body)
            print("response", result.get("resp_code"), list(result.keys()))
            if result.get("resp_code") == 200 and "result" in result.get(
                "resp_json", {}
            ):
                done.set()

        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        try:
            self.wfile.write(json.dumps(obj).encode())
        except ConnectionError:
            pass

    do_POST = do_GET

    def log_message(self, *args):
        pass


if __name__ == "__main__":

    class LocalServer(http.server.ThreadingHTTPServer):
        def handle_error(self, request, address):
            import sys

            if not isinstance(sys.exception(), ConnectionError):
                super().handle_error(request, address)

    srv = LocalServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in (
            "SYSTEMROOT",
            "WINDIR",
            "PATH",
            "USERPROFILE",
            "TMP",
            "TEMP",
            "APPDATA",
            "LOCALAPPDATA",
        )
    }
    env.update(
        CONTROL_PLANE_TUNNEL_ID="tunnel_" + "0" * 32,
        CONTROL_PLANE_API_KEY="local-check-only",
        CONTROL_PLANE_BASE_URL="http://127.0.0.1:" + str(srv.server_port),
        DOT_MCP_HEADER="Bearer " + (os.getenv("MCP_TOKEN") or token("mcp")),
    )
    proc = subprocess.Popen(
        command("run") + ["--log.level", "warn", "--log.format", "json"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    try:
        ok = done.wait(5)
    finally:
        proc.terminate()
        proc.communicate(timeout=3)
        srv.shutdown()
    if not ok:
        raise SystemExit("Local tunnel test failed")
    print("Local control plane simulation: signed-in local MCP call succeeded")
