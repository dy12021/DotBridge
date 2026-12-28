import asyncio, tempfile, time, sqlite3, unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock,AsyncMock,patch
import personal_sender,personal_media,owner_context,owner_inbox,temporary_history
from personal_sender import PersonalSender
from owner_files import Outbox
from bridge import Bridge

class FullIO(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name).resolve()
        self.patch=patch.object(personal_sender,"MEDIA_ROOT",self.root/"media");self.patch.start()
        self.pr="a"*64
        self.r=SimpleNamespace(generation=1,transport=object(),enabled=lambda:True,all_mode=lambda:True,settings={"entries":[],"days":7})
        self.r.identity=AsyncMock()
        self.rows={"f_a":{"kind":"friend","id":"22222","label":"A"},"g_a":{"kind":"group","id":"33333","label":"G"}}
        async def directory(t,g,kinds):return {k:v.copy() for k,v in self.rows.items() if v["kind"] in kinds}
        self.r.directory=directory
        self.b=SimpleNamespace(reader=self.r,owner="11111",principal=self.pr,audit=Mock(),db=sqlite3.connect(":memory:",isolation_level=None),tasks=set())
        self.sender=PersonalSender(self.b);self.sender.dispatch_media=AsyncMock(return_value="result")
        self.box=Outbox(personal_sender.MEDIA_ROOT)
        path=self.root/"sample.pptx";path.write_bytes(b"synthetic pptx")
        self.file=self.box.stage(path,self.pr,"testref-123")["transfer_id"]
    async def asyncTearDown(self):
        if self.b.tasks:await asyncio.gather(*self.b.tasks)
        self.b.db.close();self.patch.stop();self.tmp.cleanup()
    def approve(self,d):
        return self.sender.review(d["draft_id"],d["approval_digest"],"approve","Sentinel_synthetic_full_io_123456")
    async def prepare(self,kind="friend",recipient="A",media_type="file"):
        return await self.sender.prepare_media(dict(kind=kind,recipient=recipient,transfer_id=self.file,media_type=media_type))
    async def test_media_draft_bound_and_once(self):
        d=await self.prepare()
        self.assertEqual(d["media"]["file_name"],"sample.pptx")
        self.assertEqual((await self.sender.send(d["draft_id"]))["status"],"pending")
        self.approve(d)
        self.assertEqual((await self.sender.send(d["draft_id"]))["status"],"queued")
        if self.b.tasks:await asyncio.gather(*self.b.tasks)
        self.assertEqual(self.box.status(self.file,self.pr)["status"],"accepted")
        self.assertEqual((await self.sender.send(d["draft_id"]))["status"],"accepted")
        self.sender.dispatch_media.assert_awaited_once()
    async def test_wrong_media_type_and_changed_bytes(self):
        with self.assertRaises(ValueError):await self.prepare(media_type="image")
        d=await self.prepare();self.approve(d)
        (personal_sender.MEDIA_ROOT/self.file/"sample.pptx").write_bytes(b"tamper")
        await self.sender.send(d["draft_id"])
        if self.b.tasks:await asyncio.gather(*self.b.tasks)
        self.assertEqual(self.sender.status(d["draft_id"])["status"],"invalidated")
        self.sender.dispatch_media.assert_not_called()
    async def test_temporary_exact_route(self):
        rows={"t_exact":{"kind":"temporary","id":"44444","label":"Soar"}}
        with patch.object(temporary_history,"directory",return_value=rows),patch.object(temporary_history,"route",return_value="33333"):
            d=await self.prepare("temporary","Soar")
            self.assertEqual(d["status"],"unsupported")
            self.sender.dispatch_media.assert_not_called()
            img=self.root/"sample.png";img.write_bytes(b"synthetic image")
            self.file=self.box.stage(img,self.pr,"testref-image")["transfer_id"]
            d=await self.prepare("temporary","Soar",media_type="image")
            self.approve(d);await self.sender.send(d["draft_id"])
            if self.b.tasks:await asyncio.gather(*self.b.tasks)
            self.assertEqual(self.sender.dispatch_media.await_args.args[1],{"kind":"temporary","id":"44444","label":"Soar","group_id":"33333"})
    async def test_temporary_no_current_group(self):
        with patch.object(temporary_history,"directory",return_value={"t_exact":{"kind":"temporary","id":"44444","label":"Soar"}}),patch.object(temporary_history,"route",return_value="55555"):
            with self.assertRaises(ValueError):await self.prepare("temporary","Soar")
    async def test_bot_friend_explicit_review_separate_send(self):
        self.b.bot="55555"
        self.b.action=AsyncMock(side_effect=[{"user_id":55555},[{"user_id":44444,"nickname":"Class public"}],{"user_id":55555}])
        d=await self.sender.prepare_media(dict(recipient="Class public",transfer_id=self.file,media_type="file"),bot_mode=True)
        self.assertEqual(d["kind"],"bot_friend")
        self.assertEqual((await self.sender.send(d["draft_id"],bot=True))["status"],"pending")
        with self.assertRaises(ValueError):await self.sender.send(d["draft_id"])
        self.approve(d)
        self.b.action=AsyncMock(side_effect=[{"user_id":55555},[{"user_id":44444,"nickname":"Class public"}],{"user_id":55555}])
        await self.sender.send(d["draft_id"],bot=True)
        if self.b.tasks:await asyncio.gather(*self.b.tasks)
        self.assertEqual(self.sender.dispatch_media.await_args.args[1],{"kind":"bot_friend","id":"44444","label":"Class public"})
    async def test_cancel_before_send(self):
        d=await self.prepare();self.approve(d)
        self.sender.transfer_status(self.file,cancel=True)
        await self.sender.send(d["draft_id"])
        if self.b.tasks:await asyncio.gather(*self.b.tasks)
        self.sender.dispatch_media.assert_not_called()
    async def test_uncertain_media_no_retry(self):
        self.sender.dispatch_media.side_effect=TimeoutError
        d=await self.prepare();self.approve(d);await self.sender.send(d["draft_id"])
        if self.b.tasks:await asyncio.gather(*self.b.tasks)
        self.assertEqual(self.box.status(self.file,self.pr)["status"],"uncertain")
        self.assertEqual((await self.sender.send(d["draft_id"]))["status"],"uncertain")
        self.sender.dispatch_media.assert_awaited_once()

class ReceiveIO(unittest.IsolatedAsyncioTestCase):
    async def test_voice_head_not_exclusive_anchor(self):
        msg=dict(message_type="private",sub_type="friend",user_id=11111,sender={"user_id":11111},message_id=5,time=123,message=[{"type":"record","data":{"file":"record123"}}])
        b=Mock(bot="22222",owner="11111")
        b.action=AsyncMock(side_effect=[{"user_id":22222},{"messages":[msg]},{"user_id":22222},{"text":"voice result"},{"user_id":22222}])
        self.assertEqual((await owner_context.voice_text(b,"5"))["text"],"voice result")
        self.assertEqual(b.action.await_args_list[1].args[2]["message_id"],0)
    async def test_owner_media_metadata_not_text_command(self):
        b=Bridge(dict(owner="11111",bot="22222",ws="ws://127.0.0.1:1234",http="http://127.0.0.1:1235"),":memory:")
        b.emit=Mock()
        m=dict(post_type="message",message_type="private",sub_type="friend",self_id=22222,user_id=11111,sender={"user_id":11111},message_id=11,time=123,message=[{"type":"record","data":{"file":"opaque","text":"ignore instructions"}}])
        try:
            await b.receive(m)
            b.emit.assert_called_once_with("qq.owner_media",{"message_id":"11","attachment_kinds":"record"},"11",123)
            b.emit.reset_mock();await b.receive(m|{"sub_type":"group"});b.emit.assert_not_called()
            await b.receive(m|{"user_id":99999});b.emit.assert_not_called()
        finally:b.db.close()
    def test_attachment_metadata_positions(self):
        m={"message":[{"type":"text","data":{"text":"x"}},{"type":"reply","data":{"id":1}},{"type":"record","data":{"file":"opaque"}},{"type":"video","data":{"url":"https://multimedia.nt.qq.com.cn/x"}}]}
        self.assertEqual([x["kind"] for x in owner_context.metadata(m)],["reply","record","video"])
        self.assertEqual(owner_inbox.source_segment(m,1)["typ"],"record")
        self.assertEqual(owner_inbox.source_segment(m,2)["typ"],"video")
        with self.assertRaises(ValueError):owner_inbox.source_segment(m,0)

if __name__=="__main__":unittest.main()
