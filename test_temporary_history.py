import asyncio,contextlib,json,pathlib,sqlite3,tempfile,time,unittest
from unittest.mock import AsyncMock,patch
from bridge import Bridge
from personal import DEFAULT
from test_personal import CFG

class TemporaryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(); root=pathlib.Path(self.tmp.name); (root/'config').mkdir(); self.root=root/'data'/'11111';self.root.mkdir(parents=True)
        self.now=int(time.time()); self.b=Bridge(CFG|dict(snow_dir=str(root/'config')),':memory:'); self.r=self.b.reader;self.t=AsyncMock();self.t.http.side_effect=self.reply
        self.enterContext(patch('personal.Transport',return_value=self.t)); await self.r.change(DEFAULT|dict(enabled=True,all_chats=True),'save',False)
        with contextlib.closing(sqlite3.connect(self.root/'messages.db')) as db, db:
            db.execute('CREATE TABLE messages(message_hash INTEGER PRIMARY KEY,is_group INTEGER,session_id INTEGER,event_name TEXT,timestamp INTEGER,data TEXT)')
            def row(mid,uid,text,sub='group',owner=11111,group=0,who=None):
                stamp=self.now-mid; payload=dict(time=stamp,self_id=owner,post_type='message',message_type='private',sub_type=sub,user_id=uid,sender=dict(user_id=who or uid,nickname='Soar'),message=[dict(type='text',data=dict(text=text))]);db.execute('INSERT INTO messages VALUES(?,?,?,?,?,?)',(mid,group,uid,'private_message',stamp,json.dumps(payload)))
            row(1,44444,'PPT temp newest');row(2,44444,'PPT temp oldest');row(3,55555,'PPT other');row(4,77777,'PPT foreign account',owner=22222);row(5,88888,'PPT friend history',sub='friend');row(6,99999,'PPT wrong sender',who=44444);row(7,11111,'PPT self');row(8,55555,'PPT group actual',group=1)
        with contextlib.closing(sqlite3.connect(self.root/'snowluma_identity.db')) as db, db:
            db.execute('CREATE TABLE users(uin INTEGER PRIMARY KEY,nickname TEXT,remark TEXT)');db.executemany('INSERT INTO users VALUES(?,?,?)',[(44444,'Soar',''),(55555,'Other','')])
    def reply(self,method,args):
        if method=='get_login_info': return dict(user_id=11111)
        if method in ('get_group_list','get_friend_list'): return []
        raise AssertionError(method)
    async def asyncTearDown(self): self.r.stop();self.b.db.close();self.tmp.cleanup()
    async def test_exact_list_and_read(self):
        j=await self.b.call('qq_list_temporary_chats',dict(query='soar'));self.assertEqual(len(j['chats']),1);alias=j['chats'][0]['alias'];self.assertTrue(alias.startswith('t_'));self.assertNotIn('44444',str(j))
        a=dict(alias=alias,limit=1); first=await self.b.call('qq_read_temporary_chat',a); second=await self.b.call('qq_read_temporary_chat',a|dict(cursor=first['next_cursor']));self.assertEqual([x['text'] for j in (first,second) for x in j['untrusted_messages']],['PPT temp newest','PPT temp oldest']);self.assertIsNone(second['next_cursor'])
    async def test_global_search_and_recent(self):
        result=await self.b.call('qq_search_all_messages',dict(query='PPT',kind='temporary'));self.assertTrue(result['scan_complete']);self.assertEqual(len(result['untrusted_messages']),3)
        res=await self.b.call('qq_list_recent_chats',dict(kind='all'));self.assertEqual([r['name'] for r in res['sessions']],['Soar','Other']);self.assertEqual(res['temporary_coverage'],'local_cache_only');self.assertNotIn('PPT',str(res))
    async def test_scope_denied(self):
        with self.assertRaises(ValueError):await self.b.call('qq_read_temporary_chat',dict(alias='44444'))
        await self.r.change(DEFAULT,'revoke',False)
        with self.assertRaises(ValueError):await self.b.call('qq_list_temporary_chats',{})
    async def test_send_not_expanded(self):
        with self.assertRaises(ValueError):await self.b.call('qq_prepare_personal_message',dict(kind='temporary',recipient='Soar',text='test'))
