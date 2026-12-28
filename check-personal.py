"""Identity only. Does not start the event listener or fetch conversations."""

import asyncio
from bridge import Bridge, load_config
from personal import DEFAULT, Transport


async def main():
    b = Bridge(load_config(), ":memory:")
    try:
        ports = DEFAULT | dict(entries=[dict(watch=True)])
        t = Transport(b, ports)
        print("Independent loopback endpoint configuration OK")
        for label in ("HTTP", "WS"):
            try:
                async with asyncio.timeout(9):
                    if label == "HTTP":
                        account = await t.http("get_login_info", {})
                        if str(account["user_id"]) != b.owner:
                            raise ValueError("wrong user")
                    else:
                        await t.stream(None)
                print(label, "owner identity verified")
            except Exception as error:
                print(label, "not verified", type(error).__name__)
    finally:
        b.db.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except Exception as error:
        raise SystemExit(type(error).__name__ + " configuration not ready")
