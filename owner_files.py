"""Owner-only, explicitly staged attachments. No remote paths or arbitrary file reads."""
import asyncio
import contextlib
import hashlib
import os
import re
import secrets
import sqlite3
import stat
import time
from pathlib import Path
from events import require, schema, receipt_id

ROOT = Path(__file__).resolve().parent / "runtime" / "owner-outbox"
MAX_SIZE = 100 * 1024 * 1024
TTL = 3600
RETENTION = 86400
EXTENSIONS = frozenset(("pdf","pptx","docx","xlsx","mp4","mov","webm","mp3","wav","png","jpg","jpeg","gif","zip","txt","csv","srt","json","stl","3mf","blend","svg"))
ID = re.compile(r"[0-9a-f]{32}")
NAMES = {"qq_reply_file","qq_reply_media","qq_file_status","qq_cancel_file"}
VISIBLE_STATES = ("staged","queued","validating","sending","accepted","failed","uncertain","cancelled","expired")
TRANSFER_TOOLS = [
    dict(name="qq_reply_media",description="Send the selected owner-requested locally staged image, voice or video as native QQ media to the fixed owner only. Uses the same one-use transfer_id and durable status/cancel tools as qq_reply_file. No paths, no other recipients.",inputSchema=schema("transfer_id","media_type"),annotations={"readOnlyHint":False,"openWorldHint":True}),
    dict(name="qq_reply_file", description="Send one exact, locally staged attachment to the configured owner only, after the owner explicitly requests the file. Only a locally issued opaque transfer_id is accepted; never a path. Returns transfer phase; use qq_file_status to check. Do not repeat an uncertain send.", inputSchema=schema("transfer_id"), annotations={"readOnlyHint":False,"openWorldHint":True}),
    dict(name="qq_file_status", description="Read the status of one opaque owner attachment transfer. Phase only (no byte percentage or receipt claim).",inputSchema=schema("transfer_id"),annotations={"readOnlyHint":True}),
    dict(name="qq_cancel_file", description="Cancel one staged or queued owner attachment before sending starts. Cannot recall a transmitted file.",inputSchema=schema("transfer_id"),annotations={"readOnlyHint":False,"openWorldHint":False}),
]
def checked(path):
    p=Path(path)
    require(p.is_absolute())
    require(not str(p).startswith(("\\\\","//")))
    if os.name=="nt":
        require(p.drive and ":" not in str(p)[2:])
    # Check each ancestor for redirects (including Windows junctions).
    for ancestor in (p,*p.parents):
        s=ancestor.lstat()
        require(not stat.S_ISLNK(s.st_mode))
        require(not getattr(s,"st_file_attributes",0)&getattr(stat,"FILE_ATTRIBUTE_REPARSE_POINT",0))
    require(p.resolve(strict=True)==p.absolute())
    return p
def name_ok(name):
    return (isinstance(name,str) and 1<=len(name)<=150 and Path(name).name==name and not any(ord(c)<32 or c in '<>:"/\\|?*' for c in name) and not name.endswith((" ",".")) and Path(name).suffix.lower().lstrip(".") in EXTENSIONS)
def digest(path):
    h=hashlib.sha256()
    with path.open("rb") as f:
        for data in iter(lambda:f.read(1024*1024),b""):h.update(data)
    return h.hexdigest()

class Outbox:
    def __init__(self,root=ROOT):
        self.root=Path(root).absolute()
        self.root.mkdir(parents=True,exist_ok=True)
        checked(self.root)
        self.dbfile=self.root/"transfers.sqlite"
        with self.connect() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS transfers(
                id TEXT PRIMARY KEY, principal TEXT NOT NULL, approval TEXT NOT NULL,
                name TEXT NOT NULL, size INTEGER NOT NULL, sha256 TEXT NOT NULL,
                state TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL,
                expires REAL NOT NULL, reason TEXT NOT NULL DEFAULT '',
                UNIQUE(principal,approval,sha256)
            )""")
    @contextlib.contextmanager
    def connect(self):
        c=sqlite3.connect(self.dbfile,timeout=10)
        c.row_factory=sqlite3.Row
        try:
            with c:yield c
        finally:c.close()
    def stage(self,source,principal,approval_ref):
        require(re.fullmatch(r"[A-Za-z0-9_:-]{6,160}",approval_ref))
        require(re.fullmatch(r"[0-9a-f]{64}",principal))
        src=checked(Path(source).absolute())
        st=src.stat()
        require(stat.S_ISREG(st.st_mode) and name_ok(src.name) and 0<st.st_size<=MAX_SIZE)
        ref=hashlib.sha256(approval_ref.encode()).hexdigest()
        key=secrets.token_hex(16)
        folder=self.root/key
        folder.mkdir()
        dest=folder/src.name
        h=hashlib.sha256();n=0
        try:
            with src.open("rb") as fi,dest.open("xb") as fo:
                for data in iter(lambda:fi.read(1024*1024),b""):
                    n+=len(data);require(n<=MAX_SIZE);h.update(data);fo.write(data)
            require(n==st.st_size and src.stat().st_size==n and src.stat().st_mtime_ns==st.st_mtime_ns)
            now=time.time()
            with self.connect() as db:
                # Independent staging processes share this SQLite database. Acquire
                # the write lock before checking duplicates or capacity to keep
                # the check-and-insert atomic for both invariants.
                db.execute("BEGIN IMMEDIATE")
                row=db.execute("SELECT * FROM transfers WHERE principal=? AND approval=? AND sha256=?",(principal,ref,h.hexdigest())).fetchone()
                if row is not None:
                    # Identical payloads do not imply an identical selected file
                    # name. Never return an approval for a differently named file.
                    require(row["name"]==src.name and row["size"]==n)
                    dest.unlink();folder.rmdir()
                    return self.public(row)
                count=db.execute("SELECT count(*) FROM transfers WHERE principal=? AND state IN ('staged','queued','validating','sending') AND expires>?",(principal,now)).fetchone()[0]
                require(count<8)
                db.execute("INSERT INTO transfers VALUES(?,?,?,?,?,?,?,?,?,?,?)",(key,principal,ref,src.name,n,h.hexdigest(),"staged",now,now,now+TTL,""))
            return self.status(key,principal)
        except BaseException:
            if dest.exists():dest.unlink()
            if folder.exists():folder.rmdir()
            raise
    def row(self,key,principal):
        require(isinstance(key,str) and ID.fullmatch(key))
        with self.connect() as c:
            row=c.execute("SELECT * FROM transfers WHERE id=? AND principal=?",(key,principal)).fetchone()
        require(row is not None)
        return dict(row)
    def public(self,row):
        return dict(transfer_id=row["id"],file_name=row["name"],size_bytes=row["size"],status=row["state"],reason=row["reason"],expires_in_seconds=max(0,int(row["expires"]-time.time())) if row["state"]=="staged" else None)
    def update(self,key,principal,from_states,to,reason=""):
        require(to in VISIBLE_STATES)
        with self.connect() as c:
            marks=",".join("?" for _ in from_states)
            return c.execute("UPDATE transfers SET state=?,updated=?,reason=? WHERE id=? AND principal=? AND state IN ("+marks+")",(to,time.time(),reason,key,principal,*from_states)).rowcount==1
    def status(self,key,principal):
        r=self.row(key,principal)
        if r["state"] in ("staged","queued") and r["expires"]<=time.time():
            self.update(key,principal,("staged","queued"),"expired","staging TTL elapsed")
            r=self.row(key,principal)
        return self.public(r)
    def checked_file(self,row):
        require(ID.fullmatch(row["id"]) and name_ok(row["name"]))
        p=checked(self.root/row["id"]/row["name"])
        require(p.is_relative_to(self.root) and p.is_file() and p.stat().st_size==row["size"] and row["size"]<=MAX_SIZE and digest(p)==row["sha256"])
        return p
    def recover(self,principal):
        # Never resume an in-flight send after process replacement.
        with self.connect() as db:
            db.execute("UPDATE transfers SET state='uncertain',updated=?,reason='service restarted during upload' WHERE principal=? AND state='sending'",(time.time(),principal))
            db.execute("UPDATE transfers SET state='failed',updated=?,reason='service restarted before upload' WHERE principal=? AND state IN ('queued','validating')",(time.time(),principal))
    def cleanup(self,principal):
        now=time.time()
        with self.connect() as c:
            c.execute("UPDATE transfers SET state='expired',updated=?,reason='staging TTL elapsed' WHERE principal=? AND state IN ('staged','queued') AND expires<?",(now,principal,now))
            rows=c.execute("SELECT * FROM transfers WHERE principal=? AND state IN ('accepted','failed','uncertain','cancelled','expired') AND updated<?",(principal,now-3600)).fetchall()
            for r in rows:
                # Only the exact staged file/dir, not a traversal or recursive delete.
                try:
                    require(ID.fullmatch(r["id"]) and name_ok(r["name"]))
                    folder=checked(self.root/r["id"])
                    f=folder/r["name"]
                    if f.exists():checked(f).unlink()
                    if folder.exists():folder.rmdir()
                except (FileNotFoundError,OSError,ValueError):pass
            c.execute("DELETE FROM transfers WHERE principal=? AND state IN ('accepted','failed','uncertain','cancelled','expired') AND updated<?",(principal,now-RETENTION))
    def counts(self,principal):
        with self.connect() as db:
            return {r["state"]:r["n"] for r in db.execute("SELECT state,count(*) AS n FROM transfers WHERE principal=? GROUP BY state",(principal,))}

class OwnerFiles:
    def __init__(self,b,root=ROOT):
        self.b=b
        self.outbox=Outbox(root)
        self.outbox.recover(b.principal)
        self.lock=asyncio.Lock()
    async def call(self,name,args):
        key=args["transfer_id"];pr=self.b.principal
        s=self.outbox.status(key,pr)
        if name=="qq_file_status":return s
        if name=="qq_cancel_file":
            self.outbox.update(key,pr,("staged","queued"),"cancelled","cancelled before upload")
            return self.outbox.status(key,pr)
        # Claim once before starting a tracked background job. No duplicate upload.
        require(name in ("qq_reply_file","qq_reply_media"))
        media=args.get("media_type","file")
        suffix=Path(s["file_name"]).suffix.lower()
        types={"image":{".png",".jpg",".jpeg",".gif"},"record":{".wav",".mp3"},"video":{".mp4",".mov",".webm"}}
        require(media=="file" and name=="qq_reply_file" or media in types and suffix in types[media] and name=="qq_reply_media")
        if self.outbox.update(key,pr,("staged",),"queued"):
            task=asyncio.create_task(self.send(key,media))
            self.b.tasks.add(task);task.add_done_callback(self.b.tasks.discard)
            self.b.audit("owner_file","queued")
        return self.outbox.status(key,pr)
    async def send(self,key,media="file"):
        pr=self.b.principal
        stage="queued"
        try:
            async with self.lock:
                if not self.outbox.update(key,pr,("queued",),"validating"):return
                stage="validating"
                row=self.outbox.row(key,pr)
                require(row["expires"]>time.time())
                p=await asyncio.to_thread(self.outbox.checked_file,row)
                acc=await self.b.action(False,"get_login_info",{})
                require(str(acc["user_id"])==self.b.bot)
                require(self.outbox.update(key,pr,("validating",),"sending"))
                stage="sending"
                if media=="file":
                    res=await self.b.action(False,"upload_private_file",dict(user_id=int(self.b.owner),file=p.as_uri(),name=row["name"],upload_file=True))
                    require(receipt_id(res,"file_id") is not None)
                else:
                    res=await self.b.action(False,"send_private_msg",dict(user_id=int(self.b.owner),message=[dict(type=media,data=dict(file=p.as_uri()))]))
                    require(receipt_id(res) is not None)
                self.outbox.update(key,pr,("sending",),"accepted")
                self.b.audit("owner_file","accepted")
        except (Exception,asyncio.CancelledError) as e:
            if stage=="sending":
                self.outbox.update(key,pr,("sending",),"uncertain","upload did not return a confirmed file ID; no automatic retry")
                self.b.audit("owner_file","uncertain")
            else:
                self.outbox.update(key,pr,("queued","validating"),"failed","pre-upload validation or identity check failed")
                self.b.audit("owner_file","failed")
            if isinstance(e,asyncio.CancelledError):raise

