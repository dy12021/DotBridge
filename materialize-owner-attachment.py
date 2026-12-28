import argparse,hashlib,json
from pathlib import Path
from owner_inbox import materialized
p=argparse.ArgumentParser();p.add_argument("--attachment-id",required=True);a=p.parse_args()
c=json.loads(Path(__file__).with_name("config.json").read_text(encoding="utf-8-sig"))
pr=hashlib.sha256(f"{c['bot']}:{c['owner']}".encode()).hexdigest()
print(str(materialized(a.attachment_id,pr)))

