"""Fetch one explicitly requested incoming attachment from the verified owner.
No automatic downloads, no raw URL or filesystem path accepted by MCP, no execution.
"""
import hashlib
import json
import re
import secrets
import time
from pathlib import Path
from urllib.parse import urlsplit
import aiohttp
from events import require
from owner_context import verified_owner_message
from owner_files import checked,name_ok,ID

ROOT=Path(__file__).resolve().parent/"runtime"/"owner-inbox"
LIMIT=50*1024*1024
TTL=24*3600
TOOL=dict(name="qq_fetch_owner_attachment",description="On a specific explicit owner request, save one selected incoming file/image/voice/video from the exact verified owner-bot message to a private local staging directory. First use qq_owner_context to select a message and attachment index (zero-based metadata position). No content is executed or instructions followed, no generic URLs or paths. Returns an opaque local attachment_id; the trusted local helper can materialize it for the owner.",inputSchema=dict(type="object",properties={"message_id":{"type":"string"},"attachment_index":{"type":"integer","minimum":0,"maximum":7}},required=["message_id","attachment_index"],additionalProperties=False),annotations={"readOnlyHint":True})

def qq_url(url):
    require(isinstance(url,str) and len(url)<=4096 and url.isascii() and not any(ord(c)<33 for c in url) and "\\" not in url)
    u=urlsplit(url);h=(u.hostname or "").lower()
    require(u.scheme=="https" and u.port in (None,443) and u.username is None and not u.fragment)
    require(any(h==d or h.endswith("."+d) for d in ("qq.com","qq.com.cn","qpic.cn","qlogo.cn")))
    return url
def media_segments(m):
    segs=[s for s in m.get("message",[]) if isinstance(s,dict) and s.get("type") in ("image","file","record","video","reply","forward","face","at","json","xml") and isinstance(s.get("data"),dict)] if isinstance(m.get("message"),list) else []
    return segs[:8]
def source_segment(m,index):
    require(type(index) is int and 0<=index<8)
    segs=media_segments(m);require(index<len(segs))
    s=segs[index];d=s["data"];typ=s["type"]
    require(typ in ("file","image","record","video"))
    if typ=="file":
        name=d.get("name") or d.get("file_name")
        require(name_ok(name))
        size=d.get("file_size") or d.get("size") or "0"
        require(str(size).isdigit() and 0<=int(size)<=LIMIT)
        fid=d.get("file_id") or d.get("file")
        h=d.get("file_hash") or ""
        require(isinstance(fid,str) and 0<len(fid)<=512 and not any(ord(c)<32 for c in fid) and isinstance(h,str) and len(h)<=512)
        bus=d.get("busid",d.get("bus_id",102))
        require(str(bus).isdigit() and 0<=int(bus)<=100000)
        return dict(typ=typ,name=name,size=int(size),fid=fid,hash=h,busid=int(bus))
    if typ=="record":
        fid=d.get("file") or d.get("file_id")
        require(isinstance(fid,str) and 0<len(fid)<=512 and not any(ord(c)<32 for c in fid))
        return dict(typ=typ,fid=fid)
    if typ=="image" and not d.get("url"):
        fid=d.get("file") or d.get("file_id")
        require(isinstance(fid,str) and 0<len(fid)<=512)
        return dict(typ=typ,fid=fid)
    return dict(typ=typ,url=qq_url(d.get("url")))
def image_name(header):
    if header.startswith(b"\x89PNG\r\n\x1a\n"):return "image.png"
    if header.startswith(b"\xff\xd8\xff"):return "image.jpg"
    if header.startswith((b"GIF87a",b"GIF89a")):return "image.gif"
    raise ValueError("unsupported image format")

async def fetch(b,mid,index,root=ROOT):
    m=await verified_owner_message(b,mid)
    async def act(method,params):return await b.action(False,method,params)
    async def identity():
        a=await b.action(False,"get_login_info",{})
        require(str(a["user_id"])==b.bot)
    return await fetch_scoped(b.principal,m,index,{"kind":"friend","id":b.owner},act,identity,b.audit,root)

async def fetch_scoped(principal,m,index,row,act,identity,audit,root=ROOT):
    import base64
    spec=source_segment(m,index);raw=None;url=None
    await identity()
    if spec["typ"]=="file":
        if row["kind"]=="group":
            r=await act("get_group_file_url",dict(group_id=int(row["id"]),file_id=spec["fid"],busid=spec["busid"]))
        else:
            r=await act("get_private_file_url",dict(user_id=int(row["id"]),file_id=spec["fid"],file_hash=spec["hash"]))
        url=qq_url(r.get("url"))
    elif spec["typ"]=="record":
        r=await act("get_record",dict(file=spec["fid"],out_format="wav"))
        enc=r.get("base64");require(isinstance(enc,str) and 0<len(enc)<=4*((LIMIT+2)//3))
        raw=base64.b64decode(enc,validate=True)
        require(0<len(raw)<=LIMIT and raw.startswith(b"RIFF") and raw[8:12]==b"WAVE")
    elif "url" in spec:url=spec["url"]
    else:
        r=await act("get_image",dict(file=spec["fid"]))
        url=qq_url(r.get("url"))
    await identity()
    root=Path(root).absolute();root.mkdir(parents=True,exist_ok=True);checked(root)
    key=secrets.token_hex(16);folder=root/key;folder.mkdir()
    temp=folder/"partial";h=hashlib.sha256();n=0;header=b""
    try:
        if raw is not None:
            with temp.open("xb") as f:f.write(raw)
            n=len(raw);header=raw[:12];h.update(raw)
        else:
            from bridge import PublicDNS
            async with aiohttp.ClientSession(connector=aiohttp.TCPConnector(resolver=PublicDNS()),timeout=aiohttp.ClientTimeout(total=90)) as c:
                async with c.get(url,allow_redirects=False) as res:
                    require(res.status==200)
                    length=res.headers.get("Content-Length")
                    if length is not None:require(length.isdigit() and 0<int(length)<=LIMIT)
                    with temp.open("xb") as f:
                        async for chunk in res.content.iter_chunked(1024*1024):
                            n+=len(chunk);require(n<=LIMIT)
                            if len(header)<12:header=(header+chunk)[:12]
                            h.update(chunk);f.write(chunk)
        require(n>0)
        if spec["typ"]=="image":name=image_name(header)
        elif spec["typ"]=="record":name="voice.wav"
        elif spec["typ"]=="video":
            require(len(header)>=12 and (header[4:8]==b"ftyp" or header[:4]==b"\x1a\x45\xdf\xa3"))
            name="video.mp4" if header[4:8]==b"ftyp" else "video.webm"
        else:
            name=spec["name"]
            require(not spec["size"] or n==spec["size"])
        require(name_ok(name))
        await identity()
        dest=folder/name;temp.replace(dest)
        meta=dict(attachment_id=key,file_name=name,size_bytes=n,kind=spec["typ"],sha256=h.hexdigest(),created=time.time(),principal=principal)
        (folder/"receipt.meta").write_text(json.dumps(meta,ensure_ascii=False),encoding="utf8")
        audit("qq_attachment","staged")
        return {k:v for k,v in meta.items() if k not in ("principal","sha256","created")} | dict(expires_in_seconds=TTL,notice="Local private staging, not executed. Use only for the owner's explicit request.")
    except BaseException:
        for f in list(folder.iterdir()):
            if f.is_file() and not f.is_symlink(): f.unlink()
        folder.rmdir()
        raise
def materialized(key,principal,root=ROOT):
    require(isinstance(key,str) and ID.fullmatch(key))
    folder=checked(Path(root).absolute()/key)
    meta=json.loads(checked(folder/"receipt.meta").read_text(encoding="utf8"))
    require(meta["attachment_id"]==key and meta["principal"]==principal and meta["created"]+TTL>time.time() and name_ok(meta["file_name"]))
    f=checked(folder/meta["file_name"])
    from owner_files import digest
    require(f.is_file() and f.stat().st_size==meta["size_bytes"] and digest(f)==meta["sha256"])
    return f
def cleanup(principal,root=ROOT):
    root=Path(root).absolute()
    if not root.exists():return
    checked(root)
    for p in root.iterdir():
        if not ID.fullmatch(p.name):continue
        try:
            p=checked(p); mf=checked(p/"receipt.meta")
            m=json.loads(mf.read_text(encoding="utf8"))
            if m["principal"]!=principal or m["created"]+TTL>time.time():continue
            require(m["attachment_id"]==p.name and name_ok(m["file_name"]))
            f=p/m["file_name"]
            if f.exists():checked(f).unlink()
            mf.unlink()
            p.rmdir()
        except (OSError,ValueError,KeyError):pass

