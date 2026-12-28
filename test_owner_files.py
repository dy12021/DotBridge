import asyncio,hashlib,tempfile,time,unittest
from pathlib import Path
from unittest.mock import AsyncMock,Mock
from owner_files import OwnerFiles,Outbox
import owner_context

class OwnerFileTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name).resolve()
        self.b=Mock()
        self.b.bot="222";self.b.owner="111";self.b.principal=hashlib.sha256(b"222:111").hexdigest()
        self.b.tasks=set();self.b.audit=Mock()
        self.o=OwnerFiles(self.b,self.root/"outbox")
        self.src=self.root/"guide.mp4";self.src.write_bytes(b"synthetic video")
        self.key=self.o.outbox.stage(self.src,self.b.principal,"owner-verified-1")["transfer_id"]
    async def asyncTearDown(self):
        if self.b.tasks:await asyncio.gather(*self.b.tasks,return_exceptions=True)
        self.temp.cleanup()
    async def send(self):
        await self.o.call("qq_reply_file",{"transfer_id":self.key})
        if self.b.tasks:await asyncio.gather(*self.b.tasks)
        return await self.o.call("qq_file_status",{"transfer_id":self.key})
    async def test_fixed_owner_and_single_dispatch(self):
        self.b.action=AsyncMock(side_effect=[{"user_id":222},{"file_id":"test"}])
        result=await self.send();self.assertEqual(result["status"],"accepted")
        args=self.b.action.await_args.args
        self.assertEqual(args[:2],(False,"upload_private_file"))
        self.assertEqual(args[2]["user_id"],111);self.assertTrue(args[2]["file"].startswith("file:///"))
        self.assertEqual(args[2]["name"],"guide.mp4")
        self.assertEqual((await self.send())["status"],"accepted")
        self.assertEqual(self.b.action.await_count,2)
    async def test_cancel(self):
        self.b.action=AsyncMock()
        self.assertEqual((await self.o.call("qq_cancel_file",{"transfer_id":self.key}))["status"],"cancelled")
        self.assertEqual((await self.send())["status"],"cancelled")
        self.b.action.assert_not_awaited()
    async def test_account_switch(self):
        self.b.action=AsyncMock(return_value={"user_id":111})
        self.assertEqual((await self.send())["status"],"failed")
        self.assertEqual(self.b.action.await_count,1)
    async def test_mutation(self):
        self.b.action=AsyncMock()
        r=self.o.outbox.row(self.key,self.b.principal)
        (self.o.outbox.root/self.key/r["name"]).write_bytes(b"bad")
        self.assertEqual((await self.send())["status"],"failed")
        self.b.action.assert_not_awaited()
    async def test_uncertain_no_repeat(self):
        self.b.action=AsyncMock(side_effect=[{"user_id":222},TimeoutError()])
        self.assertEqual((await self.send())["status"],"uncertain")
        self.assertEqual((await self.send())["status"],"uncertain")
        self.assertEqual(self.b.action.await_count,2)
    async def test_scope_expiry_and_recovery(self):
        with self.assertRaises(ValueError): self.o.outbox.row(self.key,"a"*64)
        with self.assertRaises(ValueError): self.o.outbox.row("../x",self.b.principal)
        self.assertTrue(self.o.outbox.update(self.key,self.b.principal,("staged",),"sending"))
        x=OwnerFiles(self.b,self.root/"outbox")
        self.assertEqual(x.outbox.status(self.key,self.b.principal)["status"],"uncertain")
    async def test_stage_dedupe_for_same_request(self):
        again=self.o.outbox.stage(self.src,self.b.principal,"owner-verified-1")
        self.assertEqual(again["transfer_id"],self.key)
        forbidden=self.root/"secret.exe";forbidden.write_bytes(b"example")
        with self.assertRaises(ValueError):self.o.outbox.stage(forbidden,self.b.principal,"owner-verified-2")
    async def test_expire(self):
        with self.o.outbox.connect() as db:db.execute("UPDATE transfers SET expires=? WHERE id=?",(time.time()-1,self.key))
        self.b.action=AsyncMock()
        self.assertEqual((await self.send())["status"],"expired")
        self.b.action.assert_not_awaited()
    async def test_concurrent_claim(self):
        evt=asyncio.Event()
        async def action(p,m,args):
            if m=="get_login_info":return {"user_id":222}
            await evt.wait();return {"file_id":"test"}
        self.b.action=AsyncMock(side_effect=action)
        await asyncio.gather(self.o.call("qq_reply_file",{"transfer_id":self.key}),self.o.call("qq_reply_file",{"transfer_id":self.key}))
        evt.set()
        if self.b.tasks:await asyncio.gather(*self.b.tasks)
        self.assertEqual(self.b.action.await_count,2)
        self.assertEqual(self.o.outbox.status(self.key,self.b.principal)["status"],"accepted")

class OwnerContextTests(unittest.IsolatedAsyncioTestCase):
    async def test_verified_only(self):
        b=Mock(bot="222",owner="111")
        m=dict(self_id=222,user_id=111,target_id=222,sender={"user_id":111},message_type="private",sub_type="friend",message_id=12,time=123,message=[dict(type="text",data={"text":"hello"}),dict(type="file",data={"name":"test.pdf","file_size":42,"url":"https://private.example/a"})])
        b.action=AsyncMock(side_effect=[{"user_id":222},{"messages":[{k:v for k,v in m.items() if k!="self_id"},m|{"user_id":333,"message_id":13},m|{"message_type":"group","message_id":14},m|{"self_id":111,"message_id":15},m]}, {"user_id":222}])
        out=await owner_context.read(b,{"limit":10})
        self.assertEqual(len(out["messages"]),1)
        self.assertEqual(out["messages"][0]["attachments"],[{"kind":"file","file_name":"test.pdf","size_bytes":42}])
        self.assertEqual(b.action.await_args_list[1].args[2]["user_id"],111)
        self.assertNotIn("private.example",str(out))
    async def test_scope_and_limit(self):
        b=Mock(bot="222",owner="111");b.action=AsyncMock()
        with self.assertRaises(ValueError):await owner_context.read(b,{"limit":21})
        b.action.assert_not_awaited()
if __name__=="__main__":unittest.main()

