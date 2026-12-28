"""Only /mcp is reachable by the tunnel client."""

import asyncio
import base64
import hmac
import os
import secrets
import subprocess
import time
from pathlib import Path

from aiohttp import web

import phone
import owner_inbox
from bridge import Bridge, load_config
from secure import token

ROOT = Path(__file__).resolve().parent
DASH = "http://127.0.0.1:18762"


def ticket():
    body = f"{int(time.time())}.{secrets.token_hex(16)}"
    return (
        body + "." + hmac.digest(token("panel").encode(), body.encode(), "sha256").hex()
    )


class Service:
    def __init__(self):
        self.b = Bridge(load_config())
        self.runner = None
        self.jobs = []
        self.sessions = {}
        self.used = {}
        self.lock = asyncio.Lock()
        self.started = time.time()
        self.last_recovery = 0
        self.status = {}

    async def start(self):
        if self.runner:
            return
        app = web.Application(client_max_size=65536)
        app.router.add_post("/mcp", self.b.rpc)
        runner = web.AppRunner(app, access_log=None)
        await runner.setup()
        await web.TCPSite(runner, "127.0.0.1", 18761).start()
        self.runner = runner
        b = self.b
        self.jobs = [asyncio.create_task(b.pump())]
        if b.qq:
            self.jobs.append(asyncio.create_task(b.listen()))
        b.reader.start()
        if b.c.get("android_enabled"):
            self.jobs.append(asyncio.create_task(b.observe()))
        b.audit("MCP", "started")

    async def stop(self):
        if not self.runner:
            return
        await self.runner.cleanup()
        self.runner = None
        tasks = [*self.jobs, *self.b.tasks]
        if self.b.reader.task:
            tasks.append(self.b.reader.task)
        if self.b.reader.worker:
            tasks.append(self.b.reader.worker)
        self.b.reader.stop()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.jobs = []
        self.b.images.clear()
        self.b.personal_sender.clear()
        self.b.audit("MCP", "stopped")

    async def monitor(self):
        b = self.b
        failures = 0
        while True:
            now = time.time()
            b.images = {k: v for k, v in b.images.items() if v[0] > time.monotonic()}
            self.sessions = {k: v for k, v in self.sessions.items() if v > now}
            self.used = {k: v for k, v in self.used.items() if v > now}
            b.cleanup()
            b.personal_sender.cleanup()
            try:
                if b.owner_files:
                    b.owner_files.outbox.cleanup(b.principal)
                owner_inbox.cleanup(b.principal)
                from personal_sender import MEDIA_ROOT
                from owner_files import Outbox
                if MEDIA_ROOT.exists():Outbox(MEDIA_ROOT).cleanup(b.principal)
            except Exception as exc:
                b.audit("owner_transfer_cleanup",type(exc).__name__)
            if b.c.get("android_enabled") and self.runner:
                try:
                    self.status = await phone.call(
                        "android_status", {}, b.c.get("android_control") is True
                    )
                    if self.status["ready"]:
                        if failures:
                            b.audit("DotPhone", "online")
                        failures = 0
                    else:
                        failures += 1
                        if failures >= 3 and time.time() - self.last_recovery > 180:
                            self.last_recovery = time.time()
                            await self.recover()
                except Exception as e:
                    self.status = {"ready": False}
                    b.audit("DotPhone", type(e).__name__)
            await asyncio.sleep(12)

    async def recover(self):
        # Never stop a foreign or unverified emulator; no global kill-server.
        try:
            async with phone.LOCK:
                try:
                    await phone.check()
                    return
                except subprocess.CalledProcessError:
                    pass
                env = {
                    k: v
                    for k, v in os.environ.items()
                    if not any(
                        w in k.upper() for w in ("TOKEN", "SECRET", "PASSWORD", "KEY")
                    )
                }
                proc = await asyncio.create_subprocess_exec(
                    "powershell.exe",
                    "-NoProfile",
                    "-File",
                    str(ROOT / "start-phone.ps1"),
                    env=env,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    creationflags=subprocess.CREATE_NO_WINDOW,
                )
                result = "launched" if await proc.wait() == 0 else "occupied or offline"
        except Exception as e:
            result = type(e).__name__
        self.b.audit("phone recovery", result)
        self.b.emit(
            "system.task_finished",
            dict(job="phone recovery", result=result),
            secrets.token_hex(16),
        )

    async def panel(self, req):
        if "http://" + req.host != DASH or req.headers.get("Origin", DASH) != DASH:
            raise web.HTTPForbidden()
        if req.path == "/":
            return web.Response(
                text=(ROOT / "panel.html").read_text(encoding="utf8"),
                content_type="text/html",
                headers={
                    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src blob:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
                    "Referrer-Policy": "no-referrer",
                },
            )
        if req.method != "POST" or req.content_type != "application/json":
            raise web.HTTPForbidden()
        data = await req.json()
        if req.path == "/login":
            t = data.get("ticket", "")
            body, _, sig = t.rpartition(".")
            ts = body.partition(".")[0]
            if not (
                t.isascii()
                and ts.isdigit()
                and len(ts) <= 11
                and abs(int(ts) - time.time()) < 60
                and t not in self.used
                and hmac.compare_digest(
                    hmac.digest(token("panel").encode(), body.encode(), "sha256").hex(),
                    sig,
                )
            ):
                raise web.HTTPUnauthorized()
            key = secrets.token_urlsafe(32)
            self.used[t] = time.time() + 65
            self.sessions[key] = time.time() + 8 * 3600
            return web.json_response(dict(key=key))
        if self.sessions.get(req.headers.get("X-Session"), 0) <= time.time():
            raise web.HTTPUnauthorized()
        b = self.b
        if req.path == "/send-approval":
            # This route is on the local authenticated panel, never the MCP listener.
            if data == {}:
                return web.json_response(dict(drafts=b.personal_sender.reviews()), headers={"Cache-Control":"no-store"})
            if set(data) not in ({"draft_id","review_digest","decision"},{"draft_id","review_digest","decision","approval_ref"}):
                raise web.HTTPBadRequest()
            # Public installations require local panel review by default. A trusted
            # OS-local integration may explicitly opt in to the independent broker.
            if "approval_ref" in data and b.c.get("allow_local_approval_broker") is not True:
                raise web.HTTPForbidden()
            try:
                result=b.personal_sender.review(data["draft_id"],data["review_digest"],data["decision"],data.get("approval_ref"))
            except (ValueError,TypeError):
                raise web.HTTPBadRequest()
            return web.json_response(result,headers={"Cache-Control":"no-store"})
        if req.path == "/scope":
            if data == {}:
                return web.json_response(
                    dict(
                        policy=b.reader.settings,
                        warning=b.reader.last_failure,
                        scopes=[
                            dict(
                                ref=b.reader.scope(r)[:8],
                                alias=r["alias"],
                                local_new=b.reader.unread(r, 0, int(time.time())),
                            )
                            for r in b.reader.settings["entries"]
                        ],
                    ),
                    headers={"Cache-Control": "no-store"},
                )
            async with self.lock:
                try:
                    await b.reader.change(
                        data.get("policy"), data.get("mode"), bool(self.runner)
                    )
                except Exception as exc:
                    b.audit("个人号", "校验拒绝", detail=type(exc).__name__)
                    return web.json_response(
                        dict(
                            ok=False,
                            reason="未保存。请核对授权范围、个人号独立回环端口、令牌与在线身份。",
                        )
                    )
                return web.json_response(dict(ok=True))
        if req.path == "/state":

            def rows(sql):
                return [dict(r) for r in b.db.execute(sql)]

            return web.json_response(
                dict(
                    running=bool(self.runner),
                    ws=b.active,
                    personal=b.personal_active,
                    read=b.personal(),
                    all_chats=b.reader.all_mode(),
                    pending=len(b.reader.pending),
                    important=b.db.execute("SELECT COUNT(*) FROM important").fetchone()[
                        0
                    ],
                    control=b.c.get("android_control"),
                    phone=self.status,
                    tools=[t["name"] for t in b.tools()],
                    started=self.started,
                    subscriptions=rows(
                        "SELECT name,expires FROM subscriptions ORDER BY expires"
                    ),
                    queue=rows(
                        "SELECT attempt,due,created FROM queue ORDER BY seq LIMIT 40"
                    ),
                    logs=rows("SELECT * FROM audit ORDER BY rowid DESC LIMIT 80"),
                )
            )
        if req.path == "/screen" and b.c.get("android_enabled"):
            png = await phone.call("android_screenshot", {}, False)
            return web.Response(
                body=base64.b64decode(png["data"]),
                content_type="image/png",
                headers={"Cache-Control": "no-store"},
            )
        if req.path == "/act":
            action = data.get("action")
            async with self.lock:
                if action in ("start", "stop", "restart"):
                    if action != "start":
                        await self.stop()
                    if action != "stop":
                        await self.start()
                elif action == "control" and type(data.get("enabled")) is bool:
                    b.c["android_control"] = data["enabled"]
                    b.audit("control", "on" if data["enabled"] else "off")
                elif action == "clear":
                    async with b.sub_lock:
                        for r in list(b.db.execute("SELECT id FROM subscriptions")):
                            b.drop(r[0])
                        b.verified.clear()
                    b.audit("subscriptions", "revoked")
                elif (
                    action in ("tap", "back", "home", "swipe", "input") and self.runner
                ):
                    await b.call("android_" + action, data.get("args", {}))
                    b.audit("local " + action, "ok")
                else:
                    raise web.HTTPBadRequest()
            return web.json_response(dict(ok=True))
        raise web.HTTPNotFound()

    async def lifecycle(self, app):
        await self.start()
        watch = asyncio.create_task(self.monitor())
        try:
            yield
        finally:
            watch.cancel()
            await asyncio.gather(watch, return_exceptions=True)
            await self.stop()
            self.b.db.close()


def run():
    os.chdir(ROOT)
    os.environ.setdefault("MCP_TOKEN", token("mcp"))
    if len(os.environ["MCP_TOKEN"]) < 32:
        raise ValueError("Invalid MCP token")
    service = Service()
    app = web.Application(client_max_size=8192)
    app.router.add_route("*", "/{path:.*}", service.panel)
    app.cleanup_ctx.append(service.lifecycle)
    web.run_app(app, host="127.0.0.1", port=18762, access_log=None)


if __name__ == "__main__":
    run()
