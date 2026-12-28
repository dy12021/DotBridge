"""Synthetic only. Measures the real cold start and release, never connects to QQ."""

import asyncio
import time
import subprocess
import psutil
from judge import on_demand
from personal import local_judge, BLOCK, normalize


def memory():
    return subprocess.check_output(
        ["nvidia-smi", "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
        text=True,
        creationflags=subprocess.CREATE_NO_WINDOW,
    ).splitlines()


async def main():
    before = memory()
    start = time.monotonic()
    async with on_demand() as ep:
        print(
            "ready sec",
            round(time.monotonic() - start, 2),
            "before MiB",
            before,
            "loaded",
            memory(),
        )
        pid = next(
            p.pid for p in psutil.Process().children() if p.name() == "llama-server.exe"
        )
        for expected, text in [
            (False, "哈哈哈哈，笑死我了"),
            (True, "明天上午的答辩临时改到今天下午三点，请你马上确认能否参加。"),
            (False, "限时优惠，今晚八点前购买立减100元！"),
            (True, "你的报名表还没交，今天下午五点截止，请尽快补交。"),
            (False, "早上好，今天天气不错"),
            (False, "[图片]"),
            (True, "家里漏水了，快回来关一下水阀！"),
            (False, "今天中午吃了个面"),
        ]:
            ans = await local_judge(text, "incoming", ep)
            final = ans and not BLOCK.search(normalize(text))
            print("expected", expected, "model", ans, "filtered", final)
            assert final == expected
        print("after inference MiB", memory())
    assert not psutil.pid_exists(pid)
    print(
        "child exited, MiB", memory(), "total sec", round(time.monotonic() - start, 2)
    )


if __name__ == "__main__":
    asyncio.run(main())
