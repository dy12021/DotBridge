"""Synthetic fixtures only, no live QQ or credentials."""
import asyncio
import time
import sqlite3
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
from personal_sender import PersonalSender
from service import Service, DASH
from aiohttp import web
from aiohttp.test_utils import make_mocked_request

class SenderTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.r=SimpleNamespace(generation=1,transport=object(), enabled=lambda:True, all_mode=lambda:True, settings={"entries":[]})
        self.r.identity=AsyncMock()
        self.rows={"g_x":{"kind":"group","id":"33333","label":"test group"},"f_x":{"kind":"friend","id":"44444","label":"test friend"}}
        async def directory(t,g,kinds):return {a:r.copy() for a,r in self.rows.items() if r["kind"] in kinds}
        self.r.directory=directory
        self.b=SimpleNamespace(reader=self.r,owner="11111",principal="synthetic",audit=Mock(),db=sqlite3.connect(":memory:",isolation_level=None))
        self.sender=PersonalSender(self.b);self.sender.dispatch=AsyncMock(return_value=123)
    async def pending(self,kind="group",target="test group",text="hello"):
        res=await self.sender.prepare(dict(kind=kind,recipient=target,text=text));return res["draft_id"]
    def approve(self,k):
        d=next(r for r in self.sender.reviews() if r["draft_id"]==k);return self.sender.review(k,d["review_digest"],"approve")
    async def test_unapproved(self):
        k=await self.pending();self.assertEqual((await self.sender.send(k))["status"],"pending");self.sender.dispatch.assert_not_called()
    async def test_approval_exact_one_send(self):
        k=await self.pending();self.assertEqual(await self.pending(),k);self.approve(k)
        a,b=await asyncio.gather(self.sender.send(k),self.sender.send(k))
        self.assertEqual(a["status"],"accepted");self.assertEqual(b["status"],"accepted")
        self.sender.dispatch.assert_awaited_once_with(self.r.transport,{"kind":"group","id":"33333","label":"test group"},"hello")
    async def test_friend_and_text_is_exact(self):
        k=await self.pending("friend","f_x","line 1\nline 2");self.approve(k);await self.sender.send(k)
        self.sender.dispatch.assert_awaited_once_with(self.r.transport,{"kind":"friend","id":"44444","label":"test friend"},"line 1\nline 2")
    async def test_cancel_and_bad_digest(self):
        k=await self.pending();self.assertRaises(ValueError,self.sender.review,k,"fake","approve")
        self.approve(k);d=self.sender.reviews()[0];self.sender.review(k,d["review_digest"],"reject")
        self.assertEqual((await self.sender.send(k))["status"],"rejected");self.sender.dispatch.assert_not_called()
    async def test_expiry_revocation(self):
        k=await self.pending();self.approve(k);self.sender.drafts[k]["deadline"]=time.monotonic()-1
        self.assertEqual((await self.sender.send(k))["status"],"expired_or_unknown")
        k=await self.pending();self.approve(k);self.r.generation+=1
        self.assertEqual((await self.sender.send(k))["status"],"expired_or_unknown");self.sender.dispatch.assert_not_called()
    async def test_changed_recipient(self):
        k=await self.pending();self.approve(k);self.rows["g_x"]["label"]="renamed"
        self.assertEqual((await self.sender.send(k))["status"],"invalidated");self.sender.dispatch.assert_not_called()
    async def test_ambiguity_and_unapproved_scope(self):
        self.rows["g_y"]={"kind":"group","id":"55555","label":"test group"}
        with self.assertRaises(ValueError):await self.pending()
        self.r.all_mode=lambda:False
        with self.assertRaises(ValueError):await self.pending(target="33333")
        with self.assertRaises(ValueError):await self.pending(text="[CQ:at,qq=11111]")
        self.sender.dispatch.assert_not_called()
    async def test_uncertain_not_retried(self):
        k=await self.pending();self.approve(k);self.sender.dispatch.side_effect=TimeoutError
        self.assertEqual((await self.sender.send(k))["status"],"uncertain")
        self.assertEqual((await self.sender.send(k))["status"],"uncertain");self.sender.dispatch.assert_awaited_once()
    async def test_approval_local_only(self):
        k=await self.pending();self.assertEqual(set(t["name"] for t in self.sender.tools()),{"qq_prepare_personal_message","qq_send_personal_message","qq_prepare_personal_media","qq_personal_draft_status","qq_personal_media_status","qq_cancel_personal_media","qq_prepare_bot_media","qq_send_bot_media","qq_bot_media_status"})
        svc=Service.__new__(Service);svc.sessions={};svc.b=self.b;self.b.personal_sender=self.sender
        req=make_mocked_request("POST","/send-approval",headers={"Host":"127.0.0.1:18762","Content-Type":"application/json"})
        req.json=AsyncMock(return_value={"draft_id":k,"review_digest":self.sender.drafts[k]["digest"],"decision":"approve"})
        with self.assertRaises(web.HTTPUnauthorized):await svc.panel(req)
        self.assertEqual((await self.sender.send(k))["status"],"pending");self.sender.dispatch.assert_not_called()

    async def test_chat_reply_is_bound_and_single_use(self):
        k=await self.pending(); d=self.sender.drafts[k]; ref="Sentinel_synthetic_reply_123456"
        self.assertRaises(ValueError,self.sender.review,k,d["digest"],"approve","fake")
        self.assertEqual(self.sender.review(k,d["digest"],"approve",ref)["status"],"approved")
        k2=await self.pending(text="second draft");d2=self.sender.drafts[k2]
        self.assertRaises(ValueError,self.sender.review,k2,d2["digest"],"approve",ref)
        self.assertEqual((await self.sender.send(k2))["status"],"pending")
        self.sender.dispatch.assert_not_called()
        await self.sender.send(k);self.sender.dispatch.assert_awaited_once()

    async def test_public_broker_default_off_panel_still_works(self):
        k=await self.pending(); d=self.sender.drafts[k]; self.b.c={}
        svc=Service.__new__(Service); svc.sessions={"local-test":time.time()+60}; svc.b=self.b; self.b.personal_sender=self.sender
        req=make_mocked_request("POST","/send-approval",headers={"Host":"127.0.0.1:18762","Content-Type":"application/json","X-Session":"local-test"})
        payload={"draft_id":k,"review_digest":d["digest"],"decision":"approve"}
        req.json=AsyncMock(return_value=payload|{"approval_ref":"Sentinel_synthetic_public_123456"})
        with self.assertRaises(web.HTTPForbidden): await svc.panel(req)
        self.assertEqual((await self.sender.send(k))["status"],"pending")
        req.json=AsyncMock(return_value=payload)
        response=await svc.panel(req)
        self.assertEqual(response.status,200)
        self.assertEqual((await self.sender.send(k))["status"],"accepted")
        self.sender.dispatch.assert_awaited_once()
