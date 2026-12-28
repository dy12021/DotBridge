import asyncio
import base64
import tempfile
import time
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, patch

from bridge import EVENT, Bridge, post, signature
from events import CallbackError, ResponseError


class Durable(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "state.sqlite"
        self.config = dict(
            owner="111",
            bot="222",
            http="http://127.0.0.1:3000",
            ws="ws://127.0.0.1:3001",
            android_enabled=True,
        )
        self.b = Bridge(self.config, self.path)
        self.params = dict(
            name=EVENT,
            delivery=dict(
                mode="webhook",
                url="https://example.org/test-private",
                secret="whsec_" + base64.b64encode(b"a" * 32).decode(),
            ),
        )
        self.b._post = AsyncMock()

    async def asyncTearDown(self):
        await asyncio.gather(*self.b.tasks)
        self.b.db.close()
        self.tmp.cleanup()

    def count(self, table):
        return self.b.db.execute("SELECT count(*) FROM " + table).fetchone()[0]

    async def emit(self, n):
        await self.b.receive(
            dict(
                post_type="message",
                message_type="private",
                message_id=n,
                self_id=222,
                user_id=111,
                message="hello-private-" + str(n),
            )
        )

    async def test_expiry_and_rotation(self):
        first = await self.b.subscribe(self.params | dict(ttlMs=5000))
        self.assertLessEqual(
            datetime.fromisoformat(first["refreshBefore"]).timestamp() - time.time(),
            5.01,
        )
        again = await self.b.subscribe(self.params)
        self.assertEqual(first["id"], again["id"])
        self.assertEqual(self.b._post.await_count, 1)
        self.params["delivery"]["secret"] = (
            "whsec_" + base64.b64encode(b"b" * 32).decode()
        )
        await self.b.subscribe(self.params)
        await self.b.subscribe(self.params)
        await self.emit(2)
        await asyncio.gather(*self.b.tasks)
        dest = self.b._post.await_args.args[0]
        self.assertEqual(dest["old"], b"a" * 32)
        self.assertEqual(dest["key"], b"b" * 32)
        self.assertEqual(self.count("subscriptions"), 1)

    async def test_fifo_restart(self):
        sid = (await self.b.subscribe(self.params))["id"]
        self.b._post.side_effect = ResponseError(503)
        await self.emit(3)
        await self.emit(4)
        await self.emit(3)
        await asyncio.gather(*self.b.tasks)
        self.assertEqual(self.count("queue"), 2)
        self.assertEqual(self.b._post.await_count, 2)
        received = self.b._post.await_args.args[1]["eventId"]
        self.b.db.close()
        for secret in (b"hello-private", b"test-private", b"a" * 32):
            self.assertNotIn(secret, self.path.read_bytes())
        self.b = Bridge(self.config, self.path)
        self.b._post = AsyncMock()
        self.b.db.execute("UPDATE queue SET due=0")
        await self.b.drain(sid)
        self.assertEqual(self.count("queue"), 0)
        calls = [c.args[1] for c in self.b._post.await_args_list]
        self.assertEqual([c["data"]["message_id"] for c in calls], ["3", "4"])
        self.assertEqual(calls[0]["eventId"], received)

    async def test_terminal_errors(self):
        for code in (413, 410):
            await self.b.subscribe(self.params)
            self.b._post.side_effect = ResponseError(code)
            await self.emit(code)
            await asyncio.gather(*self.b.tasks)
            self.assertEqual(self.count("queue"), 0)
            self.assertEqual(self.count("subscriptions"), int(code == 413))

    async def test_revoke(self):
        await self.b.subscribe(self.params)
        await self.emit(123)
        for _ in range(2):
            await self.b.subscribe(self.params, True)
        await asyncio.gather(*self.b.tasks)
        self.assertEqual(self.count("queue"), 0)
        self.assertEqual(self.b._post.await_count, 1)

    async def test_expired(self):
        await self.b.subscribe(self.params)
        self.b.db.execute("UPDATE subscriptions SET expires=0")
        await self.emit(12)
        self.b.cleanup()
        self.assertEqual(self.count("subscriptions"), 0)
        self.assertEqual(self.count("queue"), 0)

    async def test_invalid(self):
        for x in (0, -1, False, "200"):
            with self.assertRaises(ValueError):
                await self.b.subscribe(self.params | dict(ttlMs=x))
        self.b._post.side_effect = TimeoutError()
        with self.assertRaisesRegex(CallbackError, "timeout"):
            await self.b.subscribe(self.params)
        self.assertFalse(self.count("subscriptions"))

    async def test_host(self):
        for url in (
            "http://chatgpt.com",
            "https://127.0.0.1",
            "https://chatgpt.com@localhost",
            "https://chatgpt.com:444/",
        ):
            with self.assertRaises(ValueError):
                await post(dict(url=url), {})

    async def test_screenshot_scope(self):
        self.b.action = AsyncMock(
            side_effect=[dict(user_id=222), dict(message_id=33), dict(user_id=222)]
        )
        args = dict(text="test", capture_id="file:///host")
        with self.assertRaises(KeyError):
            await self.b.call("qq_reply_screenshot", args)
        self.b.images["opaque"] = (time.monotonic() + 3, "example")
        args["capture_id"] = "opaque"
        await self.b.call("qq_reply_screenshot", args)
        body = self.b.action.await_args.args[-1]
        self.assertEqual(body["user_id"], 111)
        self.assertEqual(body["message"][1]["data"]["file"], "base64://example")
        self.assertTrue((await self.b.call("qq_reply_screenshot", args))["duplicate"])
        self.assertEqual(self.b.action.await_count, 3)

    async def test_landscape(self):
        self.config["android_control"] = True
        with patch(
            "phone.adb",
            side_effect=[b"DotPhone", b"1", b"cur=1280x720 rotation=1", b""],
        ) as adb:
            await self.b.call("android_tap", dict(x=999, y=400))
            adb.assert_awaited_with("shell", "input", "tap", "999", "400")
        with patch("phone.adb", side_effect=[b"DotPhone", b"1", b"cur=1280x720"]):
            with self.assertRaises(ValueError):
                await self.b.call("android_tap", dict(x=4, y=720))

    async def test_signature(self):
        import hashlib
        import hmac

        raw = "中文".encode()
        expected = base64.b64encode(
            hmac.new(b"z" * 32, b"msg.123." + raw, hashlib.sha256).digest()
        ).decode()
        self.assertEqual(signature(b"z" * 32, "msg", "123", raw), "v1," + expected)

    async def test_callback_challenge_and_host(self):
        import json
        import os
        from contextlib import asynccontextmanager
        from unittest.mock import MagicMock

        target = dict(
            id="example",
            key=b"z" * 32,
            url="https://connectors.api.openai.com/webhook/test",
        )
        data = {"type": "verification", "challenge": "unique-test"}

        @asynccontextmanager
        async def request(url, **kwargs):
            self.assertFalse(kwargs["allow_redirects"])
            headers = kwargs["headers"]
            self.assertEqual(headers["X-MCP-Subscription-Id"], target["id"])
            self.assertEqual(
                headers["webhook-signature"],
                signature(
                    target["key"],
                    headers["webhook-id"],
                    headers["webhook-timestamp"],
                    kwargs["data"],
                ),
            )
            self.assertEqual(json.loads(kwargs["data"]), data)

            async def chunks(n):
                yield b'{"challenge":'
                yield json.dumps(answer).encode() + b"}"

            response = MagicMock(status=200)
            response.content.iter_chunked = chunks
            yield response

        with (
            patch.dict(os.environ),
            patch("bridge.aiohttp.ClientSession.post", side_effect=request),
        ):
            os.environ.pop("CALLBACK_HOSTS", None)
            answer = data["challenge"]
            await post(target, data)
            answer = "wrong"
            with self.assertRaises(ValueError):
                await post(target, data)
            for host in (
                "connectors.api.openai.com.example.org",
                "api.openai.com",
                "chatgpt.com",
                "foo.connectors.api.openai.com",
            ):
                with self.assertRaises(ValueError):
                    await post(target | dict(url="https://" + host), data)
