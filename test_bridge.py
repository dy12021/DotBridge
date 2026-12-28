import asyncio
import base64
import os
import unittest
from unittest.mock import AsyncMock, patch

import aiohttp
from aiohttp.test_utils import TestClient, TestServer

from bridge import EVENT, Bridge, web


class Tests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = patch.dict(os.environ, MCP_TOKEN="x" * 40)
        self.env.start()
        self.b = Bridge(
            dict(
                owner="111",
                bot="222",
                ws="ws://127.0.0.1:3456",
                http="http://127.0.0.1:4567",
            ),
            ":memory:",
        )
        self.msg = dict(
            post_type="message",
            message_type="private",
            self_id=222,
            user_id=111,
            message="hi",
            message_id=8,
        )

    async def asyncTearDown(self):
        self.env.stop()
        self.b.db.close()

    async def test_events(self):
        p = dict(
            name=EVENT,
            arguments={},
            delivery=dict(
                mode="webhook",
                url="https://example.org/in",
                secret="whsec_" + base64.b64encode(b"x" * 32).decode(),
            ),
        )
        with patch("bridge.post", new_callable=AsyncMock) as send:
            await self.b.subscribe(p)
            await self.b.subscribe(p)
            for change in [
                dict(user_id=999),
                dict(message_type="group"),
                dict(self_id=111),
                {},
                {},
            ]:
                await self.b.receive(self.msg | change)
            await asyncio.gather(*self.b.tasks)
            self.assertEqual(send.await_count, 2)
            self.assertEqual(send.await_args.args[1]["data"]["text"], "hi")
            await self.b.subscribe(p, True)
            self.assertEqual((await self.b.call("qq_status", {}))["subscriptions"], 0)

    async def test_reply(self):
        self.b.action = AsyncMock(side_effect=[{"user_id": 222}, {"message_id": 1}])
        await self.b.call("qq_reply_owner", dict(text="ok"))
        self.assertEqual(
            self.b.action.await_args.args,
            (
                False,
                "send_private_msg",
                dict(user_id=111, message="ok", auto_escape=True),
            ),
        )
        for args in [dict(text="bad", user_id=444), dict(text="[CQ:at,qq=all]")]:
            with self.assertRaises(ValueError):
                await self.b.call("qq_reply_owner", args)

    async def test_wrong_account(self):
        self.b.action = AsyncMock(return_value={"user_id": 111})
        with self.assertRaises(ValueError):
            await self.b.call("qq_reply_owner", dict(text="hi"))
        self.assertEqual(self.b.action.await_count, 1)

    async def test_read(self):
        with self.assertRaises(ValueError):
            await self.b.call("qq_read_group", dict(alias="school"))
        self.b.c.update(read_enabled=True, groups={"school": 333})
        with self.assertRaises(ValueError):
            await self.b.call("qq_read_group", dict(alias="school"))
        self.assertFalse(self.b.personal())

    async def test_http(self):
        app = web.Application()
        app.router.add_post("/mcp", self.b.rpc)
        async with TestClient(
            TestServer(app),
            connector=aiohttp.TCPConnector(
                resolver=aiohttp.resolver.ThreadedResolver()
            ),
        ) as c:
            self.assertEqual((await c.post("/mcp")).status, 401)
            for method, key in [
                ("initialize", "capabilities"),
                ("tools/list", "tools"),
                ("events/list", "events"),
            ]:
                r = await c.post(
                    "/mcp",
                    json=dict(jsonrpc="2.0", id=1, method=method),
                    headers={"Authorization": "Bearer " + "x" * 40},
                )
                self.assertIn(key, (await r.json())["result"])

    async def test_loopback_bot(self):
        received = []

        async def ws(req):
            sock = web.WebSocketResponse()
            await sock.prepare(req)
            await sock.send_json(self.msg)
            async for _ in sock:
                pass
            return sock

        async def bot(req):
            if req.headers.get("Authorization") != "Bearer demo":
                raise web.HTTPUnauthorized()
            if req.path == "/get_login_info":
                data = {"user_id": 222}
            else:
                received.append(await req.json())
                data = {"message_id": 22}
            return web.json_response(dict(retcode=0, data=data))

        app = web.Application()
        app.router.add_get("/ws", ws)
        app.router.add_post("/{action}", bot)

        async with TestServer(app) as server:
            self.b.c.update(
                ws=str(server.make_url("/ws").with_scheme("ws")),
                http=str(server.make_url("/")),
            )
            arrived = asyncio.Event()

            async def callback(sub, event):
                if "data" in event:
                    await self.b.call(
                        "qq_reply_owner", dict(text="reply " + event["data"]["text"])
                    )
                    arrived.set()

            with (
                patch.dict(os.environ, BOT_TOKEN="demo"),
                patch("bridge.post", callback),
            ):
                await self.b.subscribe(
                    dict(
                        name=EVENT,
                        delivery=dict(
                            mode="webhook",
                            url="https://example.org",
                            secret="whsec_" + base64.b64encode(b"x" * 32).decode(),
                        ),
                    )
                )
                listener = asyncio.create_task(self.b.listen())
                try:
                    await asyncio.wait_for(arrived.wait(), 3)
                    self.assertEqual(
                        received,
                        [dict(user_id=111, message="reply hi", auto_escape=True)],
                    )
                finally:
                    listener.cancel()
                    await asyncio.gather(listener, return_exceptions=True)


class AccountTests(unittest.IsolatedAsyncioTestCase):
    async def test_split_tokens(self):
        b = Bridge(
            dict(
                owner="111",
                bot="222",
                ws="ws://127.0.0.1:3001",
                http="http://127.0.0.1:3000",
                _tokens={"BOT_TOKEN": "http", "BOT_WS_TOKEN": "ws"},
            ),
            ":memory:",
        )
        self.addCleanup(b.db.close)
        self.assertEqual(b.auth("BOT_TOKEN")["Authorization"], "Bearer http")
        self.assertEqual(b.auth("BOT_WS_TOKEN")["Authorization"], "Bearer ws")

    async def test_ws_identity(self):
        b = Bridge(
            dict(
                owner="111",
                bot="222",
                ws="ws://127.0.0.1:3001",
                http="http://127.0.0.1:3000",
            ),
            ":memory:",
        )
        self.addCleanup(b.db.close)
        ws = AsyncMock()

        async def response():
            return dict(
                echo=ws.send_json.await_args.args[0]["echo"],
                retcode=0,
                data=dict(user_id=account),
            )

        ws.receive_json.side_effect = response
        account = 111
        with self.assertRaises(ValueError):
            await b.verify_ws(ws)
        account = 222
        await b.verify_ws(ws)
