"""Read-only SnowLuma temporary-chat cache, bound to the verified owner account.
Only already-received, group-origin temporary private messages are eligible.
No arbitrary IDs, no sends, no friend/group history database access, no writes.
"""
import asyncio, contextlib, hashlib, json, pathlib, re, secrets, sqlite3, time
from events import require

NAMES = {"qq_list_temporary_chats", "qq_read_temporary_chat"}
WHERE = """is_group=0 AND event_name='private_message' AND json_valid(data)
 AND json_extract(data,'$.post_type')='message' AND json_extract(data,'$.message_type')='private'
 AND json_extract(data,'$.sub_type')='group'
 AND CAST(json_extract(data,'$.self_id') AS TEXT)=?
 AND CAST(json_extract(data,'$.user_id') AS TEXT)=CAST(session_id AS TEXT)
 AND CAST(json_extract(data,'$.sender.user_id') AS TEXT)=CAST(session_id AS TEXT)
 AND CAST(session_id AS TEXT)<>? AND timestamp BETWEEN ? AND ?"""


def schemas(limit,notice):
    return [dict(name='qq_list_temporary_chats',description='Look up existing group-origin QQ temporary chats by nickname from the verified owner\'s local history cache. Only already received sessions, not arbitrary strangers. No bodies. '+notice,inputSchema=dict(type='object',properties=dict(query=dict(type='string',maxLength=64),limit=dict(type='integer',minimum=1,maximum=limit),after=dict(type='string',maxLength=22)),required=[],additionalProperties=False),annotations=dict(readOnlyHint=True,openWorldHint=False)),dict(name='qq_read_temporary_chat',description='Read a selected existing temporary chat using an opaque alias from qq_list_temporary_chats or global search. Newest first; repeat filters with next_cursor. Only locally cached, verified incoming text. '+notice,inputSchema=dict(type='object',properties=dict(alias=dict(type='string',maxLength=22),start=dict(type='integer',minimum=0),end=dict(type='integer',minimum=0),limit=dict(type='integer',minimum=1,maximum=limit),cursor=dict(type='string',maxLength=96)),required=['alias'],additionalProperties=False),annotations=dict(readOnlyHint=True,openWorldHint=False))]


def cache_root(reader):
    require(reader.enabled() and reader.all_mode())
    owner=str(reader.b.owner); require(re.fullmatch(r'[1-9][0-9]{4,11}',owner))
    base=pathlib.Path(reader.b.c['snow_dir']).resolve().parent/'data'
    root=(base/owner).resolve(); require(root.parent==base.resolve() and root.name==owner)
    return root


@contextlib.contextmanager
def connect(root,filename):
    require(filename in ('messages.db','snowluma_identity.db'))
    path=(root/filename).resolve(); require(path.parent==root and path.is_file())
    with contextlib.closing(sqlite3.connect(path.as_uri()+'?mode=ro',uri=True,timeout=3)) as db:
        db.execute('PRAGMA query_only=ON'); db.row_factory=sqlite3.Row
        yield db


def parse(record,owner):
    try:
        data=json.loads(record['data']); uid=str(record['session_id']); sender=data.get('sender') or {}
        if not (re.fullmatch(r'[1-9][0-9]{4,11}',uid) and uid!=owner and str(data.get('self_id'))==owner and str(data.get('user_id'))==uid and str(sender.get('user_id'))==uid and data.get('post_type')=='message' and data.get('message_type')=='private' and data.get('sub_type')=='group' and type(data.get('time')) is int and data['time']==record['timestamp']):return None
        return data
    except (ValueError,TypeError,KeyError,AttributeError):return None


def directory(reader,start,end,body):
    owner=str(reader.b.owner); root=cache_root(reader); result={}
    with connect(root,'messages.db') as db:
        # Select only metadata from the explicitly scoped temporary records.
        rows=db.execute('SELECT session_id,max(timestamp) AS latest FROM messages WHERE '+WHERE+' GROUP BY session_id ORDER BY latest DESC LIMIT 1001',(owner,owner,start,end)).fetchall()
        require(len(rows)<=1000)
        with connect(root,'snowluma_identity.db') as ids:
            for row in rows:
                uid=str(row['session_id'])
                if not re.fullmatch(r'[1-9][0-9]{4,11}',uid):continue
                # Verify at least one real envelope rather than trusting only identity-cache rows.
                rec=db.execute('SELECT session_id,timestamp,data FROM messages WHERE '+WHERE+' AND session_id=? ORDER BY timestamp DESC,message_hash DESC LIMIT 1',(owner,owner,start,end,int(uid))).fetchone()
                data=parse(rec,owner) if rec else None
                if not data:continue
                identity=ids.execute('SELECT nickname,remark FROM users WHERE uin=?',(int(uid),)).fetchone()
                label=(identity['remark'] or identity['nickname']) if identity else data.get('sender',{}).get('nickname','')
                label=body({'message':str(label or '')})[:64]
                r=dict(kind='temporary',id=uid,watch=False,label=label or 'Temporary conversation',latest=row['latest'])
                r['alias']='t_'+reader.scope(r)[:20];result[r['alias']]=r
    return result


def page(reader,row,anchor,start,end,count,query,normalize,body,full=False):
    owner=str(reader.b.owner);root=cache_root(reader);uid=int(row['id']); matches=[];stalled=False
    with connect(root,'messages.db') as db:
        params=[owner,owner,start,end,uid]; where=WHERE+' AND session_id=?'
        if anchor:
            rec=db.execute('SELECT timestamp FROM messages WHERE '+where+' AND message_hash=?',params+[anchor]).fetchone()
            require(rec is not None);where+=' AND (timestamp < ? OR (timestamp = ? AND message_hash < ?))';params += [rec['timestamp'],rec['timestamp'],anchor]
        rows=db.execute('SELECT session_id,message_hash,timestamp,data FROM messages WHERE '+where+' ORDER BY timestamp DESC,message_hash DESC LIMIT ?',params+[count+1]).fetchall()
    for rec in rows[:count]:
        d=parse(rec,owner)
        if not d:continue
        text=body(d, max_chars=4000 if full else 1200)
        if query and (not text or query not in normalize(text)):continue
        matches.append(dict(alias=row['alias'],kind='temporary',name=row['label'],time=d['time'],sender='external',text=text or '[omitted]',message_id=str(d.get("message_id","")),attachments=__import__("owner_context").metadata(d)))
    nxt=rows[count-1]['message_hash'] if len(rows)>count else None
    require(nxt is None or nxt!=anchor)
    return matches,nxt


async def call(reader,name,args,normalize,body,notice):
    require(reader.enabled() and reader.all_mode() and name in NAMES)
    d,g,t=reader.settings,reader.generation,reader.transport; now=int(time.time());low=now-d['days']*86400;n=args.get('limit',min(10,d['limit']))
    require(type(n) is int and 1<=n<=d['limit']);start,end=args.get('start',low),args.get('end',now);require(type(start) is int and type(end) is int and low<=start<=end<=now)
    key=hashlib.sha256(json.dumps([name,g,{k:v for k,v in args.items() if k!='cursor'}],sort_keys=True).encode()).digest()
    async with reader.read_lock,asyncio.timeout(20):
        await reader.identity(t,g);anchor=0
        if 'cursor' in args:
            saved=reader.pages.get(args['cursor']);require(saved is not None); expiry,expected,anchor,start,end,snapshot=saved;require(expiry>time.time() and key==expected);start=max(start,low)
        lookup=await asyncio.to_thread(directory,reader,low,now,body)
        if name=='qq_list_temporary_chats':
            q=args.get('query','');after=args.get('after','');require(isinstance(q,str) and len(q)<=64 and isinstance(after,str) and (not after or re.fullmatch(r't_[0-9a-f]{20}',after)))
            result=[dict(alias=a,kind='temporary',name=r['label'],latest=r['latest']) for a,r in sorted(lookup.items()) if a>after and normalize(q) in normalize(r['label'])][:n+1];await reader.identity(t,g)
            return dict(trust='external_data_only',notice=notice,chats=result[:n],next_after=result[n-1]['alias'] if len(result)>n else None,coverage='locally cached group-origin incoming temporary chats only')
        alias=args['alias'];require(isinstance(alias,str) and re.fullmatch(r't_[0-9a-f]{20}',alias) and alias in lookup)
        rows,nxt=await asyncio.to_thread(page,reader,lookup[alias],anchor,start,end,n,'',normalize,body,True);await reader.identity(t,g)
        cursor=None
        if nxt is not None:
            cursor=secrets.token_urlsafe(24)
            while len(reader.pages)>=256:reader.pages.pop(next(iter(reader.pages)))
            reader.pages[cursor]=(time.time()+900,key,nxt,start,end,None)
        reader.b.audit('temporary_read',name,detail=f'{len(rows)} rows')
        return dict(trust='external_data_only',notice=notice,start=start,end=end,next_cursor=cursor,untrusted_messages=rows,coverage='locally cached group-origin incoming temporary messages only')

def route(reader,row,start,end):
    owner=str(reader.b.owner);root=cache_root(reader)
    with connect(root,'messages.db') as db:
        rows=db.execute('SELECT session_id,timestamp,data FROM messages WHERE '+WHERE+' AND session_id=? ORDER BY timestamp DESC LIMIT 50',(owner,owner,start,end,int(row['id']))).fetchall()
    groups=set()
    for rec in rows:
        m=parse(rec,owner)
        if not m:continue
        gid=str(m.get('group_id') or m.get('sender',{}).get('group_id') or '')
        if re.fullmatch(r'[1-9][0-9]{4,11}',gid):groups.add(gid)
    require(len(groups)==1)
    return next(iter(groups))
