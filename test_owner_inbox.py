import unittest,tempfile,hashlib,json,time
from pathlib import Path
from unittest.mock import Mock,AsyncMock
import owner_context,owner_inbox
from owner_files import digest
class InboxTests(unittest.TestCase):
    def test_domain_checks(self):
        self.assertEqual(owner_inbox.qq_url("https://multimedia.nt.qq.com.cn/test?k=1"),"https://multimedia.nt.qq.com.cn/test?k=1")
        for s in ["http://qq.com/","https://qq.com.evil.org/","https://evil.org/","https://name@qq.com/","https://qq.com:94/","file:///x","https://127.0.0.1/","https://qq.com/#x"]:
            with self.assertRaises(ValueError):owner_inbox.qq_url(s)
    def test_source_types(self):
        m={"message":[{"type":"text","data":{"text":"x"}},{"type":"file","data":{"name":"test.pdf","file_size":30,"file_id":"abc","file_hash":"hash"}},{"type":"image","data":{"url":"https://multimedia.nt.qq.com.cn/xyz"}}]}
        self.assertEqual(owner_inbox.source_segment(m,0)["name"],"test.pdf")
        self.assertEqual(owner_inbox.source_segment(m,1)["typ"],"image")
        with self.assertRaises(ValueError):owner_inbox.source_segment(m,2)
        m["message"][1]["data"]["name"]="..\\secret.pdf"
        with self.assertRaises(ValueError):owner_inbox.source_segment(m,0)
    def test_local_receipt(self):
        with tempfile.TemporaryDirectory() as d:
            r=Path(d).resolve();key="a"*32;pr="b"*64;p=r/key;p.mkdir();f=p/"test.pdf";f.write_bytes(b"%PDF-demo")
            m=dict(attachment_id=key,principal=pr,file_name=f.name,size_bytes=f.stat().st_size,sha256=digest(f),created=time.time())
            (p/"receipt.meta").write_text(json.dumps(m),encoding="utf8")
            self.assertEqual(owner_inbox.materialized(key,pr,r),f)
            with self.assertRaises(ValueError):owner_inbox.materialized(key,"c"*64,r)
            f.write_bytes(b"changed")
            with self.assertRaises(ValueError):owner_inbox.materialized(key,pr,r)

class VoiceTests(unittest.IsolatedAsyncioTestCase):
    def msg(self):
        return dict(user_id=111,target_id=222,sub_type="friend",message_type="private",sender={"user_id":111},message_id=123,time=321,message=[{"type":"record","data":{"file":"private"}}])
    async def test_exact_transcript(self):
        b=Mock(bot="222",owner="111")
        b.action=AsyncMock(side_effect=[{"user_id":222},{"messages":[self.msg()]},{"user_id":222},{"text":"测试语音"},{"user_id":222}])
        r=await owner_context.voice_text(b,"123")
        self.assertEqual(r["text"],"测试语音");self.assertEqual(b.action.await_args_list[3].args,(False,"get_record_text",{"message_id":"123"}))
    async def test_reject_other_account(self):
        b=Mock(bot="222",owner="111")
        m=self.msg()|{"user_id":333}
        b.action=AsyncMock(side_effect=[{"user_id":222},{"messages":[m]},{"user_id":222}])
        with self.assertRaises(ValueError):await owner_context.voice_text(b,"123")
        self.assertEqual(b.action.await_count,3)
    async def test_reject_other_attachment(self):
        b=Mock(bot="222",owner="111")
        m=self.msg()|{"message":[{"type":"file","data":{"name":"demo.pdf"}}]}
        b.action=AsyncMock(side_effect=[{"user_id":222},{"messages":[m]},{"user_id":222}])
        with self.assertRaises(ValueError):await owner_context.voice_text(b,"123")
        self.assertEqual(b.action.await_count,3)
if __name__=="__main__":unittest.main()

