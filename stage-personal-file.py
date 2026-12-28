"""Local personal media staging CLI; creates a draft candidate, not approval."""
import argparse,hashlib,json
from pathlib import Path
from owner_files import Outbox,require
from personal_sender import MEDIA_ROOT
def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--file",required=True)
    parser.add_argument("--approval-ref",required=True)
    args=parser.parse_args()
    cfg=json.loads(Path(__file__).with_name("config.json").read_text(encoding="utf-8-sig"))
    require(cfg.get("qq_enabled") is True)
    owner,bot=str(cfg["owner"]),str(cfg["bot"])
    require(owner!=bot and owner.isdecimal() and bot.isdecimal())
    principal=hashlib.sha256(f"{bot}:{owner}".encode()).hexdigest()
    print(json.dumps(Outbox(MEDIA_ROOT).stage(args.file,principal,args.approval_ref),ensure_ascii=False))
if __name__=="__main__":main()

