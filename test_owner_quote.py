import unittest
from unittest.mock import AsyncMock
from bridge import Bridge

class QuoteTests(unittest.IsolatedAsyncioTestCase):
    async def test_specific_verified_quote(self):
        b=Bridge(dict(owner="111",bot="222",ws="ws://127.0.0.1:1234",http="http://127.0.0.1:1235"),":memory:")
        m=dict(message_type="private",sub_type="friend",user_id=111,sender={"user_id":111},message_id=8,time=42,message="hello")
        b.action=AsyncMock(side_effect=[{"user_id":222},{"messages":[m]},{"user_id":222},{"user_id":222},{"message_id":99}])
        try:
            r=await b.call("qq_reply_owner",{"text":"reply","reply_to_message_id":"8"})
            self.assertEqual(r["status"],"accepted")
            send=b.action.await_args.args
            self.assertEqual(send[2]["user_id"],111)
            self.assertEqual(send[2]["message"][0],{"type":"reply","data":{"id":8}})
        finally:b.db.close()
    async def test_wrong_quote_rejected(self):
        b=Bridge(dict(owner="111",bot="222",ws="ws://127.0.0.1:1234",http="http://127.0.0.1:1235"),":memory:")
        m=dict(message_type="group",user_id=111,sender={"user_id":111},message_id=8,time=42,message="hello")
        b.action=AsyncMock(side_effect=[{"user_id":222},{"messages":[m]},{"user_id":222}])
        try:
            with self.assertRaises(ValueError):await b.call("qq_reply_owner",{"text":"reply","reply_to_message_id":"8"})
            self.assertEqual(b.action.await_count,3)
        finally:b.db.close()

