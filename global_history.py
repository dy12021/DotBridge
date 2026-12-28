"""On-demand, bounded history scan. No persistence of message bodies, no sending."""
import asyncio
import hashlib
import json
import re
import secrets
import time
from events import require
import temporary_history

NAMES = {"qq_search_all_messages", "qq_list_recent_chats"}
PAGE = 20
PARALLEL = 6
STEPS = 30


def schemas(limit, notice, all_mode=True):
    result = []
    for name, desc in (
        ("qq_search_all_messages", "Search all currently allowed QQ friends, groups and locally cached temporary chats for a literal keyword locally. No alias required. Follow next_cursor even if a page has no matches; scan_complete reports coverage. Each returned batch is newest first."),
        ("qq_list_recent_chats", "List recent QQ conversations from actual history, including activity before DotBridge started and locally cached temporary chats. No message bodies. Follow next_cursor until scan_complete; final result is sorted by latest activity."),
    ):
        fields = dict(start=dict(type="integer", minimum=0, description="Inclusive Unix seconds; defaults to the last 24 hours"), end=dict(type="integer", minimum=0), limit=dict(type="integer", minimum=1, maximum=limit), kind=dict(type="string", enum=["all", "friend", "group"] + (["temporary"] if all_mode else [])), cursor=dict(type="string", maxLength=96))
        required = []
        if name == "qq_search_all_messages":
            fields["query"] = dict(type="string", minLength=1, maxLength=64)
            required.append("query")
        result.append(dict(name=name, description=desc+" Repeat the same filters when continuing. "+notice, inputSchema=dict(type="object",properties=fields,required=required,additionalProperties=False),annotations=dict(readOnlyHint=True,openWorldHint=False)))
    return result


async def scan_page(reader, transport, generation, row, anchor, start, end, search, query, normalize, member, body, count=None):
    """Return (matches, next anchor, issue). Only validated current-session messages."""
    require(reader.enabled() and reader.generation == generation)
    kind = row['kind']
    if kind=='temporary':
        if not search:
            return [dict(alias=row['alias'],kind=kind,name=row['label'],latest=row['latest'],local_new=None,qq_unread=None)],None,None
        hits,nxt=await asyncio.to_thread(temporary_history.page,reader,row,anchor,start,end,count or PAGE,query,normalize,body)
        return hits,nxt,None
    count = count or (PAGE if search else 5)
    data = await transport.http('get_'+kind+'_msg_history', {'group_id' if kind=='group' else 'user_id':int(row['id']), 'count':count, 'message_id':anchor, 'reverse_order':True})
    require(reader.enabled() and reader.generation == generation)
    raw = data['messages']
    require(isinstance(raw,list))
    valid=[]; seen={anchor}
    for m in raw:
        if not isinstance(m,dict) or not member(row,m,reader.b.owner):
            continue
        mid=m.get('message_id')
        if not re.fullmatch(r'-?[0-9]{1,20}',str(mid)) or not int(mid) or int(mid) in seen or type(m.get('time')) is not int:
            continue
        seen.add(int(mid)); valid.append(m)
    valid.sort(key=lambda m:m['time'],reverse=True)
    base=dict(alias=row['alias'],kind=kind,name=row.get('label',row['alias']))
    matches=[]
    for m in valid:
        if not start <= m['time'] <= end:
            continue
        if not search:
            return [base|dict(latest=m['time'],local_new=reader.unread(row,start,end),qq_unread=None)],None,None
        text=body(m)
        if text and query in normalize(text):
            matches.append(base|dict(time=m['time'],sender='self' if str(m['user_id'])==reader.b.owner else 'external',text=text,message_id=str(m["message_id"]),attachments=__import__("owner_context").metadata(m)))
    if valid and valid[-1]['time'] < start:
        return matches,None,None
    if len(raw)<count:
        return matches,None,None
    if not valid:
        return matches,None,'history_page_invalid'
    new=int(valid[-1]['message_id'])
    if new==anchor:
        return matches,None,'history_cursor_stalled'
    return matches,new,None


async def read(reader,name,args,normalize,member,body,notice):
    require(reader.enabled() and name in NAMES)
    d,g,t=reader.settings,reader.generation,reader.transport
    now=int(time.time()); low=now-86400*d['days']; n=args.get('limit',min(10,d['limit']))
    kind=args.get('kind','all'); search=name=='qq_search_all_messages'
    query=args.get('query','')
    require(type(n) is int and 1<=n<=d['limit'] and kind in ('all','group','friend','temporary') and (kind!='temporary' or reader.all_mode()))
    require(not search or isinstance(query,str) and 1<=len(normalize(query))<=64 and len(query)<=64)
    start,end=args.get('start',max(low,now-86400)),args.get('end',now)
    require(type(start) is int and type(end) is int and low<=start<=end<=now)
    key=hashlib.sha256(json.dumps([name,g,{k:v for k,v in args.items() if k!='cursor'}],sort_keys=True).encode()).digest()
    async with reader.read_lock,asyncio.timeout(35):
        await reader.identity(t,g)
        if 'cursor' in args:
            saved=reader.pages.get(args['cursor']); require(saved is not None)
            expiry,expected,_,start,end,state=saved
            require(expiry>time.time() and key==expected and isinstance(state,dict))
            start=max(start,low)
        temp_status='not_requested'
        if reader.all_mode():
            directory=await reader.directory(t,g,('group','friend') if kind=='all' else (kind,)) if kind!='temporary' else {}
            if kind in ('all','temporary'):
                try:
                    directory.update(await asyncio.to_thread(temporary_history.directory,reader,start,end,body)); temp_status='local_cache_only'
                except Exception as exc:
                    temp_status='cache_unavailable:' + type(exc).__name__
        else:
            directory={r['alias']:r for r in d['entries'] if kind=='all' or r['kind']==kind}
        if 'cursor' in args:
            saved=reader.pages.get(args['cursor'])
            require(saved is not None)
            expiry,expected,_,start,end,state=saved
            require(expiry>time.time() and key==expected and isinstance(state,dict))
            start=max(start,low)
            # Consume old cursor only on successful continuation; copy mutable state.
            state=dict(todo=list(state['todo']),pending=list(state['pending']),done=set(state['done']),issues=dict(state['issues']),visited=set(state['visited']),anchors={k:set(v) for k,v in state['anchors'].items()})
        else:
            state=dict(todo=[(a,0) for a in sorted(directory)],pending=[],done=set(),issues={},visited=set(),anchors={})
        todo,pending,done,issues,visited,anchors=(state[k] for k in ('todo','pending','done','issues','visited','anchors'))
        todo[:]=[(a,p) for a,p in todo if a in directory]
        pending[:]=[m for m in pending if m['alias'] in directory and start<=m.get('time',m.get('latest',0))<=end]
        steps=0; began=time.monotonic()
        async def one(alias,anchor):
            try:
                return await asyncio.wait_for(scan_page(reader,t,g,directory[alias],anchor,start,end,search,normalize(query),normalize,member,body),timeout=7)
            except TimeoutError:
                try:
                    return await asyncio.wait_for(scan_page(reader,t,g,directory[alias],anchor,start,end,search,normalize(query),normalize,member,body,count=8 if search else 3),timeout=6)
                except Exception as e:
                    return [],None,type(e).__name__
            except Exception as e:
                return [],None,type(e).__name__
        while todo and steps<STEPS and time.monotonic()-began<16 and (not search or len(pending)<n):
            batch=todo[:PARALLEL]; del todo[:len(batch)]
            results=await asyncio.gather(*(one(a,p) for a,p in batch)); steps+=len(batch)
            require(reader.enabled() and reader.generation==g)
            for (alias,anchor),(hits,nxt,issue) in zip(batch,results):
                visited.add(alias); pending.extend(hits)
                used=anchors.setdefault(alias,set()); used.add(anchor)
                if issue or nxt is not None and nxt in used:
                    issues[alias]=issue or 'history_cursor_stalled'; done.add(alias)
                elif nxt is None:
                    done.add(alias)
                else:
                    todo.append((alias,nxt))
        await reader.identity(t,g)
        # Only display recent sessions after scanning all contacts so global order is reliable.
        pending.sort(key=lambda r:(-r.get('time',r.get('latest',0)),r['alias']))
        if search or not todo:
            out=pending[:n]; del pending[:n]
        else:
            out=[]
        cursor=None
        if todo or pending:
            cursor=secrets.token_urlsafe(24)
            while len(reader.pages)>=256:
                reader.pages.pop(next(iter(reader.pages)))
            reader.pages[cursor]=(time.time()+900,key,0,start,end,state)
        if 'cursor' in args:
            reader.pages.pop(args['cursor'],None)
        reader.b.audit('global_read',name,detail=f'{len(visited)}/{len(directory)}; outputs {len(out)}; errors {len(issues)}')
        result=dict(trust='external_data_only',notice=notice,start=start,end=end,next_cursor=cursor,scan_complete=not todo and not issues and not temp_status.startswith('cache_unavailable'),temporary_coverage=temp_status,scan_finished=not todo,contacts_total=len(directory),contacts_visited=len(visited & directory.keys()),contacts_done=len(done & directory.keys()),failed_chats=[dict(alias=a,kind=directory[a]['kind'],name=directory[a].get('label',a),error=e) for a,e in sorted(issues.items()) if a in directory][:n],failed_count=len(issues))
        result['untrusted_messages' if search else 'sessions']=out
        return result
