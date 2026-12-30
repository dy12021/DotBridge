"""Synthetic regression tests for write receipts and atomic attachment staging."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from threading import Barrier
import asyncio
import sqlite3
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch
from aiohttp import web
from aiohttp.test_utils import TestServer

from bridge import Bridge
from owner_files import Outbox, OwnerFiles
import personal_sender
from personal_sender import PersonalSender


class StageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.box = Outbox(self.root / "outbox")
        self.principal = "a" * 64

    def source(self, name, content):
        p = self.root / name
        p.write_bytes(content)
        return p

    @contextmanager
    def race_at_unlocked_read(self, prefix):
        # Use real SQLite operations. Synchronize both reads only if no write
        # transaction protects them, to expose the legacy check-then-insert race.
        original = self.box.connect
        gate = Barrier(2, timeout=5)

        class GateConnection:
            def __init__(self, db):
                self.db = db

            def execute(self, sql, params=()):
                cursor = self.db.execute(sql, params)
                if sql.startswith(prefix) and not self.db.in_transaction:
                    gate.wait()
                return cursor

        @contextmanager
        def staged_connect():
            with original() as db:
                yield GateConnection(db)

        with patch.object(self.box, "connect", staged_connect):
            yield

    def concurrent_stage(self, requests):
        start = Barrier(len(requests), timeout=5)
        def run(request):
            start.wait()
            return self.box.stage(request[0], self.principal, request[1])
        with ThreadPoolExecutor(max_workers=len(requests)) as pool:
            futures = [pool.submit(run, r) for r in requests]
            results, errors = [], []
            for f in futures:
                try:
                    results.append(f.result(timeout=15))
                except Exception as exc:
                    errors.append(exc)
            return results, errors

    def test_concurrent_duplicate_staging_returns_one_transfer(self):
        src = self.source("sample.pdf", b"synthetic attachment")
        with self.race_at_unlocked_read("SELECT * FROM transfers WHERE principal=? AND approval=? AND sha256=?"):
            results, errors = self.concurrent_stage([(src, "same-owner-request")] * 2)
        self.assertEqual(errors, [])
        self.assertEqual(len(results), 2)
        self.assertEqual(results[0]["transfer_id"], results[1]["transfer_id"])
        self.assertEqual(self.box.counts(self.principal), {"staged": 1})
        self.assertEqual(len([p for p in self.box.root.iterdir() if p.is_dir()]), 1)

    def test_concurrent_staging_respects_active_limit(self):
        for i in range(7):
            self.box.stage(self.source(f"sample-{i}.pdf", bytes([i])), self.principal, f"request-{i}")
        left = self.source("last-left.pdf", b"left")
        right = self.source("last-right.pdf", b"right")
        with self.race_at_unlocked_read("SELECT count(*) FROM transfers WHERE principal=? AND state"):
            results, errors = self.concurrent_stage([(left, "request-left"), (right, "request-right")])
        self.assertEqual(len(results), 1)
        self.assertEqual(len(errors), 1)
        self.assertIsInstance(errors[0], ValueError)
        self.assertEqual(self.box.counts(self.principal), {"staged": 8})
        self.assertEqual(len([p for p in self.box.root.iterdir() if p.is_dir()]), 8)

    def test_same_content_different_name_not_silently_reused(self):
        original = self.source("approved.pdf", b"same bytes")
        renamed = self.source("another.pdf", b"same bytes")
        staged = self.box.stage(original, self.principal, "same-owner-request")
        with self.assertRaises(ValueError):
            self.box.stage(renamed, self.principal, "same-owner-request")
        self.assertEqual(self.box.status(staged["transfer_id"], self.principal)["file_name"], "approved.pdf")
        self.assertEqual(self.box.counts(self.principal), {"staged": 1})


class ReplyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.b = Bridge(dict(owner="111", bot="222", http="http://127.0.0.1:12345", ws="ws://127.0.0.1:12346", android_enabled=True), ":memory:")
        self.addCleanup(self.b.db.close)

    async def test_malformed_upstream_receipt_remains_uncertain_and_is_not_resent(self):
        for index, response in enumerate(({}, {"message_id": None}, {"message_id": ""}, {"message_id": True}, {"message_id": []}, None)):
            with self.subTest(response=response):
                self.b.action = AsyncMock(side_effect=[{"user_id": 222}, response, {"user_id": 222}])
                args = {"text": f"synthetic test {index}"}
                result = await self.b.call("qq_reply_owner", args)
                self.assertEqual(result, {"status": "uncertain", "retry": False})
                self.assertEqual(await self.b.call("qq_reply_owner", args), {"duplicate": True, "status": "uncertain"})
                self.assertEqual(self.b.action.await_count, 3)

    async def test_screenshot_without_receipt_is_not_accepted(self):
        import time
        self.b.images["synthetic"] = (time.monotonic() + 60, "placeholder")
        self.b.action = AsyncMock(side_effect=[{"user_id": 222}, {}, {"user_id": 222}])
        args = {"text": "synthetic caption", "capture_id": "synthetic"}
        self.assertEqual(await self.b.call("qq_reply_screenshot", args), {"status": "uncertain", "retry": False})
        self.assertEqual(await self.b.call("qq_reply_screenshot", args), {"duplicate": True, "status": "uncertain"})
        self.assertEqual(self.b.action.await_count, 3)

    async def test_complete_upstream_receipt_accepted_once(self):
        self.b.action = AsyncMock(side_effect=[{"user_id": 222}, {"message_id": -123}, {"user_id": 222}])
        args = {"text": "synthetic valid receipt"}
        self.assertEqual(await self.b.call("qq_reply_owner", args), {"status": "accepted", "message_id": -123})
        self.assertEqual(await self.b.call("qq_reply_owner", args), {"duplicate": True, "status": "accepted"})
        self.assertEqual(self.b.action.await_count, 3)


class AttachmentReceiptTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.principal = "a" * 64
        self.b = SimpleNamespace(owner="11111", bot="22222", principal=self.principal, tasks=set(), audit=Mock())
        self.box = OwnerFiles(self.b, self.root / "owner")

    async def test_owner_native_media_rejects_invalid_message_identifier(self):
        src = self.root / "synthetic.png"
        src.write_bytes(b"synthetic image")
        transfer = self.box.outbox.stage(src, self.principal, "synthetic-owner-approval")["transfer_id"]
        self.b.action = AsyncMock(side_effect=[{"user_id": 22222}, {"message_id": False}])
        args = {"transfer_id": transfer, "media_type": "image"}
        await self.box.call("qq_reply_media", args)
        await asyncio.gather(*self.b.tasks)
        self.assertEqual((await self.box.call("qq_file_status", {"transfer_id": transfer}))["status"], "uncertain")
        self.assertEqual((await self.box.call("qq_reply_media", args))["status"], "uncertain")
        self.b.action.assert_awaited()
        self.assertEqual(self.b.action.await_count, 2)


    async def test_owner_file_whitespace_identifier_is_uncertain(self):
        src = self.root / "synthetic.pdf"
        src.write_bytes(b"synthetic file")
        transfer = self.box.outbox.stage(src, self.principal, "synthetic-owner-approval")["transfer_id"]
        self.b.action = AsyncMock(side_effect=[{"user_id": 22222}, {"file_id": " "}])
        args = {"transfer_id": transfer}
        await self.box.call("qq_reply_file", args)
        await asyncio.gather(*self.b.tasks)
        self.assertEqual((await self.box.call("qq_file_status", args))["status"], "uncertain")
        self.assertEqual((await self.box.call("qq_reply_file", args))["status"], "uncertain")
        self.assertEqual(self.b.action.await_count, 2)


class PersonalReceiptTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        media_patch = patch.object(personal_sender, "MEDIA_ROOT", self.root / "media")
        media_patch.start()
        self.addCleanup(media_patch.stop)
        self.principal = "a" * 64
        self.calls = []
        self.response = {}
        app = web.Application()
        async def callback(req):
            self.calls.append((req.path, await req.json()))
            return web.json_response({"retcode": 0, "data": self.response})
        app.router.add_post("/{method}", callback)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        transport = SimpleNamespace(ep={"http": (str(server.make_url("/")).rstrip("/"), {})})
        r = SimpleNamespace(transport=transport, generation=1, enabled=lambda: True, all_mode=lambda: True, settings={"entries": []})
        r.identity = AsyncMock()
        r.directory = AsyncMock(return_value={"f_synthetic": {"kind": "friend", "id": "33333", "label": "fixture"}})
        self.b = SimpleNamespace(owner="11111", bot="22222", principal=self.principal, tasks=set(), audit=Mock(), reader=r, db=sqlite3.connect(":memory:", isolation_level=None))
        self.addCleanup(self.b.db.close)
        self.sender = PersonalSender(self.b)

    def approve(self, draft):
        self.sender.review(draft["draft_id"], draft["approval_digest"], "approve")

    async def test_personal_text_invalid_receipt_is_uncertain_once(self):
        for index, receipt in enumerate(({"message_id": True}, {"message_id": " "}, {"message_id": []})):
            self.response = receipt
            draft = await self.sender.prepare({"kind": "friend", "recipient": "fixture", "text": f"synthetic message {index}"})
            self.approve(draft)
            first = await self.sender.send(draft["draft_id"])
            self.assertEqual(first["status"], "uncertain")
            self.assertEqual((await self.sender.send(draft["draft_id"]))["status"], "uncertain")
        self.assertEqual(len(self.calls), 3)
        self.assertTrue(all(path == "/send_private_msg" and params["user_id"] == 33333 for path, params in self.calls))

    async def test_personal_file_invalid_receipt_is_uncertain_once(self):
        src = self.root / "synthetic.pdf"
        src.write_bytes(b"synthetic file")
        box = Outbox(personal_sender.MEDIA_ROOT)
        transfer = box.stage(src, self.principal, "synthetic-personal-approval")["transfer_id"]
        self.response = {"file_id": True}
        draft = await self.sender.prepare_media({"kind": "friend", "recipient": "fixture", "transfer_id": transfer, "media_type": "file"})
        self.approve(draft)
        await self.sender.send(draft["draft_id"])
        await asyncio.gather(*self.b.tasks)
        self.assertEqual(self.sender.transfer_status(transfer)["status"], "uncertain")
        self.assertEqual((await self.sender.send(draft["draft_id"]))["status"], "uncertain")
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(self.calls[0][0], "/upload_private_file")


    async def test_personal_valid_receipts_accepted_once(self):
        self.response = {"message_id": -123}
        draft = await self.sender.prepare({"kind": "friend", "recipient": "fixture", "text": "synthetic positive"})
        self.approve(draft)
        self.assertEqual(await self.sender.send(draft["draft_id"]), {"status": "accepted", "message_id": -123})
        self.assertEqual((await self.sender.send(draft["draft_id"]))["status"], "accepted")
        src = self.root / "synthetic.pdf"
        src.write_bytes(b"synthetic file")
        box = Outbox(personal_sender.MEDIA_ROOT)
        transfer = box.stage(src, self.principal, "synthetic-personal-approval")["transfer_id"]
        self.response = {"file_id": "opaque-synthetic-id"}
        draft = await self.sender.prepare_media({"kind": "friend", "recipient": "fixture", "transfer_id": transfer, "media_type": "file"})
        self.approve(draft)
        await self.sender.send(draft["draft_id"])
        await asyncio.gather(*self.b.tasks)
        self.assertEqual(self.sender.transfer_status(transfer)["status"], "accepted")
        self.assertEqual((await self.sender.send(draft["draft_id"]))["status"], "accepted")
        self.assertEqual([path for path, _ in self.calls], ["/send_private_msg", "/upload_private_file"])


if __name__ == "__main__":
    unittest.main()
