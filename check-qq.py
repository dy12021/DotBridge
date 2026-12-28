"""Verify both transports locally without sending messages or displaying identities."""

import asyncio
import os
from pathlib import Path

import aiohttp

from bridge import Bridge, load_config


async def main():
    os.chdir(Path(__file__).parent)
    b = Bridge(load_config(), ":memory:")
    if not b.qq:
        raise SystemExit("QQ disabled")
    stage = "HTTP"
    try:
        async with asyncio.timeout(15):
            connector = aiohttp.TCPConnector(
                resolver=aiohttp.resolver.ThreadedResolver()
            )
            async with aiohttp.ClientSession(connector=connector) as client:
                async with client.post(
                    b.c["http"] + "/get_login_info",
                    json={},
                    headers=b.auth("BOT_TOKEN"),
                    allow_redirects=False,
                ) as res:
                    res.raise_for_status()
                    data = await res.json(content_type=None)
                    if data.get("retcode") != 0:
                        raise SystemExit("HTTP action rejected")
                    if str(data["data"]["user_id"]) != b.bot:
                        raise SystemExit("HTTP wrong account")
                    print("HTTP bot verified")
                stage = "WebSocket"
                async with client.ws_connect(
                    b.c["ws"], headers=b.auth("BOT_WS_TOKEN")
                ) as ws:
                    await b.verify_ws(ws)
                    print("WebSocket bot verified")
    except aiohttp.ClientResponseError as err:
        raise SystemExit(f"{stage}: HTTP {err.status}")
    except ValueError:
        raise SystemExit(f"{stage}: unexpected account or invalid reply")
    except Exception as err:
        raise SystemExit(f"{stage}: {type(err).__name__}")
    finally:
        b.db.close()


if __name__ == "__main__":
    asyncio.run(main())
