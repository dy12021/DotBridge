import time
import unittest
from unittest.mock import AsyncMock, patch
from bridge import Bridge
from personal import DEFAULT
from test_personal import CFG, message, dm

class GlobalHistoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.b=Bridge(CFG.copy(), ':memory:'); self.r=self.b.reader
        self.t=AsyncMock(); self.t.http.side_effect=self.reply
        self.enterContext(patch('personal.Transport',return_value=self.t))
        self.enterContext(patch('temporary_history.directory',return_value={}))
        self.now=int(time.time()); self.groups=[dict(group_id=33333,group_name='group')]; self.friends=[dict(user_id=44444,nickname='friend')]; self.fail=False
        self.gmsgs=[message(i,'other',time=self.now-i) for i in range(1,47)]
        self.gmsgs[44]['message']='PPT group'; self.fmsgs=[dm(101,'PPT friend',time=self.now-2),dm(102,'unrelated',time=self.now-90),dm(103,'PPT forbidden',user_id=99999,time=self.now-1)]
        await self.r.change(DEFAULT|dict(enabled=True,all_chats=True), 'save',False)
    def reply(self, method,args):
        if method=='get_login_info': return dict(user_id=11111)
        if method=='get_group_list': return self.groups
        if method=='get_friend_list': return self.friends
        if method=='get_group_msg_history':
            if self.fail: raise TimeoutError()
            rows=self.gmsgs
        elif method=='get_friend_msg_history': rows=self.fmsgs
        else: raise AssertionError(method)
        pos=next((i for i,m in enumerate(rows) if m['message_id']==args['message_id']),-1)+1 if args['message_id'] else 0
        return dict(messages=rows[pos:pos+args['count']][::-1])
    async def asyncTearDown(self): self.r.stop(); self.b.db.close()
    async def test_keyword_pages_and_scope(self):
        args=dict(query='ppt',limit=1,start=self.now-200,end=self.now); out=[]
        while True:
            result=await self.b.call('qq_search_all_messages',args)
            out.extend(result['untrusted_messages'])
            if not result['next_cursor']: break
            args['cursor']=result['next_cursor']
        self.assertEqual([x['text'] for x in out],['PPT friend','PPT group']); self.assertTrue(result['scan_complete']); self.assertEqual(result['contacts_done'],2)
        self.assertNotIn('44444',str(out))
    async def test_recent_sorted_no_content(self):
        result=await self.b.call('qq_list_recent_chats',dict(start=self.now-200,end=self.now))
        self.assertTrue(result['scan_complete']); self.assertEqual([x['kind'] for x in result['sessions']],['group','friend']);self.assertNotIn('PPT',str(result))
    async def test_partial_errors_visible(self):
        self.fail=True; result=await self.b.call('qq_search_all_messages',dict(query='PPT'))
        self.assertTrue(result['scan_finished']);self.assertFalse(result['scan_complete']);self.assertEqual(result['failed_count'],1)
    async def test_cursor_bound_and_revoke(self):
        args=dict(query='PPT',limit=1); result=await self.b.call('qq_search_all_messages',args); self.assertTrue(result['next_cursor'])
        with self.assertRaises(ValueError): await self.b.call('qq_search_all_messages',dict(query='other',limit=1,cursor=result['next_cursor']))
        await self.r.change(DEFAULT,'revoke',False)
        with self.assertRaises(ValueError): await self.b.call('qq_search_all_messages',args|dict(cursor=result['next_cursor']))
    async def test_whitelist_not_expanded(self):
        from test_personal import GROUP
        await self.r.change(DEFAULT|dict(enabled=True,entries=[GROUP]),'save',False)
        rows=await self.b.call('qq_search_all_messages',dict(query='PPT',limit=2))
        self.assertEqual([m['text'] for m in rows['untrusted_messages']],['PPT group'])
