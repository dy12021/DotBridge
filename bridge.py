"""Single-owner QQ bridge. Bind only to loopback, behind an authenticated MCP gateway."""

import asyncio
import base64
import hashlib
import hmac
import ipaddress
import json
import os
import secrets
import socket
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlsplit

import aiohttp
from aiohttp import web

import phone
from personal import READS
from global_history import NAMES as GLOBAL_READS
from temporary_history import NAMES as TEMP_READS
from personal_sender import PersonalSender, TOOLS as PERSONAL_SEND_TOOLS
from owner_files import OwnerFiles, NAMES as FILE_TOOLS, TRANSFER_TOOLS
import owner_context
import owner_inbox
import personal_media
from events import EVENT, CallbackError, Events, ResponseError, require, schema, receipt_id


def local(url, scheme):
    parsed = urlsplit(url)
    require(
        parsed.scheme == scheme
        and parsed.hostname == "127.0.0.1"
        and parsed.username is None
        and not parsed.query
        and not parsed.fragment
    )
    return url


class PublicDNS(aiohttp.resolver.ThreadedResolver):
    async def resolve(self, host, port=0, family=socket.AF_INET):
        answers = await super().resolve(host, port, family)
        for item in answers:
            ip = ipaddress.ip_address(item["host"])
            require(
                ip.is_global
                and not ip.is_multicast
                and not getattr(ip, "ipv4_mapped", None)
            )
        return answers


def signature(key, ident, stamp, raw):
    return (
        "v1,"
        + base64.b64encode(
            hmac.digest(key, f"{ident}.{stamp}.".encode() + raw, "sha256")
        ).decode()
    )


async def post(sub, data):
    url = sub["url"]
    u = urlsplit(url)
    require(
        u.scheme == "https"
        and u.port in (None, 443)
        and u.hostname
        and u.hostname
        in os.getenv("CALLBACK_HOSTS", "connectors.api.openai.com").split(",")
        and u.username is None
        and url.isascii()
        and not any(ord(c) < 33 for c in url)
        and chr(92) not in url
        and not u.fragment
        and all(c.isalnum() or c in ".-" for c in u.hostname)
    )
    require(not u.hostname.split(".")[-1].isdigit())
    ident = data.get("eventId") or secrets.token_hex(16)
    stamp = str(int(time.time()))
    raw = json.dumps(data, ensure_ascii=False).encode()
    keys = [sub["key"]]
    if sub.get("rotate", 0) > time.time():
        keys.append(sub["old"])
    headers = {
        "webhook-id": ident,
        "webhook-timestamp": stamp,
        "X-MCP-Subscription-Id": sub["id"],
        "Content-Type": "application/json",
        "webhook-signature": " ".join(signature(k, ident, stamp, raw) for k in keys),
    }
    async with aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(resolver=PublicDNS(), family=socket.AF_INET),
        timeout=aiohttp.ClientTimeout(total=10),
    ) as client:
        async with client.post(
            url, data=raw, headers=headers, allow_redirects=False
        ) as res:
            if not 200 <= res.status < 300:
                raise ResponseError(res.status)
            if "challenge" in data:
                body = bytearray()
                async for chunk in res.content.iter_chunked(1024):
                    body.extend(chunk)
                    require(len(body) <= 8192)
                require(
                    len(body) <= 8192
                    and hmac.compare_digest(
                        json.loads(body)["challenge"], data["challenge"]
                    )
                )


def plain(message):
    if isinstance(message, str):
        return message if "[CQ:" not in message else ""
    return "".join(x["data"]["text"] for x in message if x.get("type") == "text")


def load_config(path="config.json"):
    config = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    # Fresh public installs never activate an account or device implicitly.
    config.setdefault("qq_enabled", False)
    config.setdefault("android_enabled", False)
    config.setdefault("android_control", False)
    config.setdefault("owner_files_enabled", False)
    config.setdefault("allow_local_approval_broker", False)
    if config["qq_enabled"] is not True:
        return config
    require(isinstance(config.get("snow_dir"), str) and bool(config["snow_dir"]))
    directory = Path(config["snow_dir"])

    def endpoint(role, kind, port):
        account = config[role]
        require(account.isascii() and account.isdigit())
        file = directory / f"onebot_{account}.json"
        rows = json.loads(file.read_text(encoding="utf-8-sig"))["networks"][kind]
        matches = [
            row
            for row in rows
            if row["host"] == "127.0.0.1"
            and int(row["port"]) == port
            and row.get("path", "") in ("", "/")
            and row.get("accessToken")
        ]
        require(len(matches) == 1)
        return matches[0]["accessToken"]

    # Keep independent authenticated bot ports configurable to avoid conflicts
    # with the personal QQ session and other clients using the default ports.
    http_port = int(config.get("bot_http_port", 3000))
    ws_port = int(config.get("bot_ws_port", 3001))
    require(1 <= http_port <= 65535 and 1 <= ws_port <= 65535 and http_port != ws_port)
    config.update(http=f"http://127.0.0.1:{http_port}", ws=f"ws://127.0.0.1:{ws_port}")
    config["_tokens"] = {
        "BOT_TOKEN": endpoint("bot", "httpServers", http_port),
        "BOT_WS_TOKEN": endpoint("bot", "wsServers", ws_port),
    }
    # Personal access is exclusively managed by the local encrypted policy.
    return config


class Bridge(Events):
    def __init__(self, config, path="state.sqlite"):
        self.c = config
        self.qq = config.get("qq_enabled", True) is True
        if not self.qq:
            config = dict(
                config, owner=0, bot=1, ws="ws://127.0.0.1", http="http://127.0.0.1"
            )
        self.owner, self.bot = str(config["owner"]), str(config["bot"])
        require(
            self.owner.isdecimal() and self.bot.isdecimal() and self.owner != self.bot
        )
        local(config["ws"], "ws")
        local(config["http"], "http")
        self.db = sqlite3.connect(path, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.active = False
        self.personal_active = False
        self.images = {}
        self.setup()
        self.personal_sender = PersonalSender(self)
        self.owner_files = OwnerFiles(self) if self.qq and config.get('owner_files_enabled') is True else None

    async def _post(self, sub, data):
        try:
            await post(sub, data)
        except Exception as exc:
            host = urlsplit(sub["url"]).hostname or ""
            label = (
                host
                if host.endswith((".openai.com", ".chatgpt.com"))
                or host in ("chatgpt.com", "openai.com")
                else "unlisted"
            )
            reason = type(exc).__name__
            if isinstance(exc, ResponseError):
                reason = f"http_{exc.status}"
            if isinstance(exc, aiohttp.ClientConnectorError):
                reason += " " + str(exc.errno)
            if isinstance(exc, ValueError):
                import traceback

                reason += " " + str(traceback.extract_tb(exc.__traceback__)[-2].lineno)
            self.audit("callback check", reason, detail=label)
            raise

    def personal(self):
        return self.reader.enabled()

    async def receive(self, m):
        if (
            m.get("post_type") != "message"
            or m.get("message_type") != "private"
            or str(m.get("self_id")) != self.bot
            or str(m.get("user_id")) != self.owner
            or str(m.get("sender", {}).get("user_id", self.owner)) != self.owner
        ):
            return
        # Never dispatch group-origin temporary conversations or attachments as text commands.
        if m.get("sub_type","friend")!="friend" or m.get("group_id"):return
        text = plain(m["message"]).strip()
        mid = str(m["message_id"])
        if text:self.emit(EVENT, dict(message_id=mid, text=text[:4000]), mid, m.get("time"))
        kinds=[x["kind"] for x in owner_context.metadata(m)]
        if kinds:self.emit("qq.owner_media",dict(message_id=mid,attachment_kinds=",".join(kinds)),mid,m.get("time"))

    async def observe(self):
        previous = None
        while True:
            try:
                if self.db.execute(
                    "SELECT 1 FROM subscriptions WHERE name='android.notification' AND expires>?",
                    (time.time(),),
                ).fetchone():
                    async with phone.LOCK:
                        if not await phone.check():
                            raise ValueError()
                        current = await phone.notifications()
                    if previous is not None:
                        for key in current.keys() - previous.keys():
                            self.emit(
                                "android.notification",
                                dict(package=current[key]),
                                secrets.token_hex(16),
                            )
                    previous = current
                else:
                    previous = None
            except Exception:
                previous = None
            await asyncio.sleep(5)

    async def listen(self):
        while True:
            try:
                if self.c.get("snow_dir"):
                    login = await self.action(False, "get_login_info", {})
                    require(str(login["user_id"]) == self.bot)
                async with aiohttp.ClientSession(
                    connector=aiohttp.TCPConnector(
                        resolver=aiohttp.resolver.ThreadedResolver()
                    )
                ) as client:
                    async with client.ws_connect(
                        self.c["ws"], headers=self.auth("BOT_WS_TOKEN"), heartbeat=30
                    ) as ws:
                        if self.c.get("snow_dir"):
                            await self.verify_ws(ws)
                        self.active = True
                        async for msg in ws:
                            if msg.type == aiohttp.WSMsgType.TEXT:
                                await self.receive(msg.json())
            except Exception as e:
                self.audit("OneBot", type(e).__name__)
            finally:
                self.active = False
            await asyncio.sleep(5)

    async def verify_ws(self, ws, expected=None):
        echo = secrets.token_hex(12)
        await ws.send_json(dict(action="get_login_info", params={}, echo=echo))
        async with asyncio.timeout(8):
            while True:
                reply = await ws.receive_json()
                if reply.get("echo") == echo:
                    require(
                        reply.get("retcode") == 0
                        and str(reply["data"]["user_id"]) == (expected or self.bot)
                    )
                    return

    def auth(self, name):
        token = self.c.get("_tokens", {}).get(name) if name != "MCP_TOKEN" else None
        token = token or os.getenv(name)
        if not token and name == "BOT_WS_TOKEN":
            token = os.getenv("BOT_TOKEN")
        require(bool(token))
        return {"Authorization": "Bearer " + token}

    async def action(self, personal, method, params):
        require(not personal and method in ("get_login_info", "send_private_msg", "upload_private_file", "get_friend_msg_history", "get_record_text", "get_private_file_url", "get_record", "get_image", "get_forward_msg", "get_friend_list"))
        if method=="get_friend_list":require(params=={})
        if method == "upload_private_file":
            require(self.owner_files is not None and set(params)=={"user_id","file","name","upload_file"} and str(params["user_id"])==self.owner and params["upload_file"] is True and isinstance(params["file"],str) and params["file"].startswith("file:///"))
        if method == "get_friend_msg_history":
            require(set(params)=={"user_id","count","message_id","reverse_order"} and str(params["user_id"])==self.owner and type(params["count"]) is int and 1<=params["count"]<=20 and params["reverse_order"] is True)
        if method=="get_forward_msg":
            require(set(params)=={"id"} and isinstance(params["id"],str) and 0<len(params["id"])<=512)
        if method in ("get_record","get_image"):
            require(set(params)<= {"file","out_format"} and isinstance(params.get("file"),str) and 0<len(params["file"])<=512 and (method!="get_record" or params.get("out_format")=="wav"))
        if method == "get_record_text":
            require(set(params)=={"message_id"} and isinstance(params["message_id"],str) and params["message_id"].lstrip("-").isdigit())
        if method=="get_private_file_url":
            require(set(params)=={"user_id","file_id","file_hash"} and str(params["user_id"])==self.owner and isinstance(params["file_id"],str) and isinstance(params["file_hash"],str))
        base = local(self.c["http"], "http")
        headers = self.auth("BOT_TOKEN")
        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(
                resolver=aiohttp.resolver.ThreadedResolver()
            ),
            timeout=aiohttp.ClientTimeout(
                total=180 if method == "upload_private_file" else 35 if method in ("get_record","get_image") else 35
                if method == "send_private_msg"
                and isinstance(params.get("message"), list)
                else 8
            ),
        ) as client:
            async with client.post(
                base.rstrip("/") + "/" + method,
                json=params,
                headers=headers,
                allow_redirects=False,
            ) as res:
                body = await res.json(content_type=None)
                require(res.status == 200 and body.get("retcode") == 0)
                return body["data"]

    def tools(self):
        out = [
            dict(
                name="qq_status",
                description="Check bot and subscription status",
                inputSchema=schema(),
                annotations={"readOnlyHint": True},
            ),
            dict(
                name="qq_reply_owner",
                description="Send plain text only to the configured owner using the independent bot. Optional reply_to_message_id quotes an exact verified incoming owner message, only when the owner explicitly asks. Ordinary replies do not quote.",
                inputSchema=dict(type="object",properties={"text":{"type":"string"},"reply_to_message_id":{"type":"string"}},required=["text"],additionalProperties=False),
                annotations={"readOnlyHint": False, "openWorldHint": True},
            ),
        ]
        if self.c.get("android_enabled") is True:
            out.append(
                dict(
                    name="qq_reply_screenshot",
                    description="Send an exact recent android_screenshot by capture_id with a caption to the owner only. Requires explicit owner request.",
                    inputSchema=schema("capture_id", "text"),
                    annotations={"readOnlyHint": False, "openWorldHint": True},
                )
            )
        out.extend(self.reader.tools())
        out.extend(self.personal_sender.tools())
        if self.reader.enabled():out.extend(personal_media.tools())
        if self.owner_files is not None:
            out.extend(TRANSFER_TOOLS)
        out.append(owner_context.TOOL)
        out.append(owner_context.VOICE_TOOL)
        out.append(owner_context.FORWARD_TOOL)
        out.append(owner_inbox.TOOL)
        out.append(dict(name="qq_health", description="Read-only live bot identity/connection, personal connection, subscription and attachment transfer phase counts. No account identifiers or chat bodies.", inputSchema=schema(), annotations={"readOnlyHint":True}))
        if not self.qq:
            out = []
        if self.c.get("android_enabled") is True:
            out.extend(phone.tools(self.c.get("android_control") is True))
        return out

    async def call(self, name, args):
        tool = next((t for t in self.tools() if t["name"] == name), None)
        require(
            tool
            and isinstance(args, dict)
            and set(tool["inputSchema"]["required"])
            <= set(args)
            <= set(tool["inputSchema"]["properties"])
        )
        if name in personal_media.NAMES:return await personal_media.call(self,name,args)
        if name=="qq_fetch_owner_attachment":
            return await owner_inbox.fetch(self,args["message_id"],args["attachment_index"])
        if name=="qq_read_owner_forward":return await owner_context.forward_text(self,args["message_id"])
        if name=="qq_owner_voice_text":
            return await owner_context.voice_text(self,args["message_id"])
        if name in owner_context.NAMES:
            return await owner_context.read(self,args)
        if name in FILE_TOOLS:
            require(self.owner_files is not None)
            return await self.owner_files.call(name,args)
        if name == "qq_health":
            healthy=False
            try:
                acc=await self.action(False,"get_login_info",{})
                healthy=str(acc["user_id"])==self.bot
            except Exception:
                pass
            state=await self.call("qq_status",{})
            return state | dict(bot_identity_verified=healthy, owner_file_enabled=self.owner_files is not None, transfers=self.owner_files.outbox.counts(self.principal) if self.owner_files else {}, checked_at_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()))
        if name in PERSONAL_SEND_TOOLS:
            if name == "qq_prepare_personal_message":
                return await self.personal_sender.prepare(args)
            if name=="qq_prepare_personal_media":return await self.personal_sender.prepare_media(args)
            if name=="qq_prepare_bot_media":return await self.personal_sender.prepare_media(args,bot_mode=True)
            if name=="qq_send_bot_media":return await self.personal_sender.send(args["draft_id"],bot=True)
            if name=="qq_personal_draft_status":return self.personal_sender.status(args["draft_id"])
            if name in ("qq_personal_media_status","qq_cancel_personal_media","qq_bot_media_status"):
                return self.personal_sender.transfer_status(args["transfer_id"],cancel=name=="qq_cancel_personal_media")
            return await self.personal_sender.send(args["draft_id"])
        if name.startswith("android_"):
            data = await phone.call(name, args, self.c.get("android_control") is True)
            if name == "android_screenshot" and self.qq:
                cid = secrets.token_hex(16)
                self.images[cid] = (time.monotonic() + 180, data["data"])
                while len(self.images) > 4:
                    self.images.pop(next(iter(self.images)))
                data["_meta"] = {"capture_id": cid}
            return data
        if name == "qq_status":
            return dict(
                ws=self.active,
                subscriptions=self.db.execute(
                    "SELECT count(*) FROM subscriptions WHERE expires>?", (time.time(),)
                ).fetchone()[0],
                read=self.personal(),
                personal_ws=self.personal_active,
                whitelist_wake=self.reader.waking(),
                all_chats=self.reader.all_mode(),
                local_filter=self.reader.waking() and self.reader.all_mode(),
                owner_file_enabled=self.owner_files is not None,
            )
        if name in ("qq_reply_owner", "qq_reply_screenshot"):
            text = args["text"]
            require(
                isinstance(text, str)
                and 0 < len(text.strip()) <= 2000
                and "[CQ:" not in text
            )
            message = text
            if name=="qq_reply_owner" and "reply_to_message_id" in args:
                await owner_context.verified_owner_message(self,args["reply_to_message_id"])
                message=[dict(type="reply",data=dict(id=int(args["reply_to_message_id"]))),dict(type="text",data=dict(text=text))]
            if name == "qq_reply_screenshot":
                expires, image = self.images[args["capture_id"]]
                require(expires > time.monotonic())
                message = [
                    dict(type="text", data=dict(text=text)),
                    dict(type="image", data=dict(file="base64://" + image)),
                ]
            account = await self.action(False, "get_login_info", {})
            require(str(account["user_id"]) == self.bot)
            key = hashlib.sha256(
                json.dumps([self.principal, name, args], sort_keys=True).encode()
            ).hexdigest()
            now = time.time()
            self.db.execute("DELETE FROM sent WHERE ts<?", (now - 120,))
            if not self.db.execute(
                "INSERT OR IGNORE INTO sent VALUES(?,?,'uncertain')", (key, now)
            ).rowcount:
                return dict(
                    duplicate=True,
                    status=self.db.execute(
                        "SELECT status FROM sent WHERE id=?", (key,)
                    ).fetchone()[0],
                )
            result = await self.action(
                False,
                "send_private_msg",
                dict(
                    user_id=int(self.owner),
                    message=message,
                    auto_escape=isinstance(message, str),
                ),
            )
            # A success response without a usable message identifier does not
            # establish upstream acceptance. The prior uncertain claim remains
            # in place, so identical retries in the duplicate window are blocked.
            message_id = receipt_id(result)
            if message_id is None:
                self.audit("reply_receipt", "uncertain")
                return dict(status="uncertain", retry=False)
            self.db.execute("UPDATE sent SET status='accepted' WHERE id=?", (key,))
            return dict(message_id=message_id, status="accepted")
        require(
            name in READS or name in GLOBAL_READS or (self.reader.all_mode() and name in TEMP_READS)
            or (
                self.reader.all_mode() and name in {"qq_list_chats", "qq_get_important"}
            )
        )
        return await self.reader.read(name, args)

    async def rpc(self, req):
        if req.headers.get("Origin") or not hmac.compare_digest(
            req.headers.get("Authorization", "").encode(),
            self.auth("MCP_TOKEN")["Authorization"].encode(),
        ):
            raise web.HTTPUnauthorized()
        rid = None
        try:
            body = await req.json()
            require(isinstance(body, dict) and body.get("jsonrpc") == "2.0")
            rid = body.get("id")
            method = body["method"]
            p = body.get("params", {})
            require(isinstance(method, str))
            if method.startswith("notifications/"):
                return web.Response(status=202)
            require(type(rid) in (str, int) and isinstance(p, dict))
            if method in ("initialize", "events/list", "tools/list"):
                self.audit(method, "request")
            if method == "initialize":
                v = p.get("protocolVersion")
                out = dict(
                    protocolVersion=v
                    if v in ("2025-03-26", "2025-06-18", "2025-11-25")
                    else "2025-03-26",
                    capabilities=dict(tools={}, events={}),
                    serverInfo=dict(name="DotBridge", version="0.10.1"),
                )
            elif method == "ping":
                out = {}
            elif method == "events/list":
                out = dict(events=self.catalog())
            elif method in ("events/subscribe", "events/unsubscribe"):
                out = await self.subscribe(p, method == "events/unsubscribe")
            elif method == "tools/list":
                out = dict(tools=self.tools())
            elif method == "tools/call":
                name = p["name"]
                require(name in [t["name"] for t in self.tools()])
                start = time.monotonic()
                try:
                    data = await self.call(name, p.get("arguments", {}))
                    content = [
                        dict(type="text", text=json.dumps(data, ensure_ascii=False))
                    ]
                    if name == "android_screenshot":
                        content = [data]
                        if "_meta" in data:
                            content.append(
                                dict(type="text", text=json.dumps(data["_meta"]))
                            )
                    out = dict(content=content)
                    self.audit(
                        name,
                        "ok",
                        int((time.monotonic() - start) * 1000),
                        str(len(json.dumps(data))) + " B",
                    )
                except Exception as e:
                    self.audit(
                        name, type(e).__name__, int((time.monotonic() - start) * 1000)
                    )
                    out = dict(
                        isError=True,
                        content=[
                            dict(
                                type="text",
                                text="Check device readiness, identity, permissions and arguments. Do not automatically retry writes.",
                            )
                        ],
                    )
            else:
                return web.json_response(
                    dict(
                        jsonrpc="2.0",
                        id=rid,
                        error=dict(code=-32601, message="Method not found"),
                    )
                )
            return web.json_response(dict(jsonrpc="2.0", id=rid, result=out))
        except Exception as exc:
            print("RPC rejected", type(exc).__name__, flush=True)
            error = dict(code=-32602, message="Invalid request or upstream failure")
            if isinstance(exc, CallbackError):
                error = dict(
                    code=-32015,
                    message="Callback verification failed",
                    data=dict(reason=str(exc)),
                )
            return web.json_response(dict(jsonrpc="2.0", id=rid, error=error))


if __name__ == "__main__":
    from service import run

    run()
