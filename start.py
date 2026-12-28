"""Start the local service on demand and open the authenticated dashboard."""

import os
import subprocess
import sys
import time
import urllib.request
import webbrowser

from service import DASH, ROOT, ticket

os.chdir(ROOT)
(ROOT / "runtime").mkdir(exist_ok=True)


def ready():
    try:
        with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
            DASH, timeout=1
        ) as r:
            return b"<title>DotBridge" in r.read(1024)
    except OSError:
        return False


if not ready():
    with open("runtime/service.log", "ab") as log:
        proc = subprocess.Popen(
            [sys.executable, "-u", "service.py"],
            stdout=log,
            stderr=log,
            stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    for i in range(25):
        time.sleep(0.35)
        if ready():
            break
        if proc.poll() is not None:
            raise SystemExit("Check runtime/service.log")
    else:
        raise SystemExit("Service unavailable")
    (ROOT / "runtime/service.pid").write_text(str(proc.pid))


def ensure_tunnel():
    import socket

    if not (ROOT / "runtime/tunnel.dpapi").is_file():
        raise SystemExit("No paired tunnel credentials")
    # Never launch a second poller if a tunnel is already present.
    try:
        with socket.create_connection(("127.0.0.1", 18764), timeout=1):
            return
    except (ConnectionRefusedError, TimeoutError):
        # Windows can time out even when a loopback port is unused.
        # Refuse to start another poller if its health port is occupied.
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            try:
                probe.bind(("127.0.0.1", 18764))
            except OSError as exc:
                raise SystemExit("Tunnel health port is occupied; not starting a duplicate") from exc
    with (
        open("runtime/tunnel-start.log", "ab") as out,
        open("runtime/tunnel-err.log", "ab") as err,
    ):
        proc = subprocess.Popen(
            [sys.executable, "-X", "utf8", "-u", "tunnel.py"],
            stdout=out,
            stderr=err,
            stdin=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )
    (ROOT / "runtime/tunnel.pid").write_text(str(proc.pid))
    for _ in range(20):
        if proc.poll() is not None:
            raise SystemExit("Check runtime/tunnel-err.log")
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(
                "http://127.0.0.1:18764/readyz", timeout=1
            ) as r:
                if r.status == 200:
                    return
        except OSError:
            pass
        time.sleep(0.5)
    raise SystemExit("Tunnel readiness not confirmed; check runtime/tunnel-start.log")


if "--connected" in sys.argv:
    ensure_tunnel()
if "--headless" not in sys.argv:
    webbrowser.open(DASH + "/#" + ticket())
