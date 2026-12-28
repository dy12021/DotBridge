"""Read-only readiness check, no QQ or Dot credentials needed."""

import asyncio
import subprocess

import phone


async def check():
    for n in range(30):
        try:
            status = await phone.call("android_status", {}, False)
            if status["ready"]:
                image = await phone.call("android_screenshot", {}, False)
                print(
                    "DotPhone ready. PNG screenshot received:",
                    len(image["data"]),
                    "base64 bytes",
                )
                return
        except (subprocess.SubprocessError, OSError) as e:
            if n % 5 == 0:
                print("Waiting for ADB:", type(e).__name__, flush=True)
        await asyncio.sleep(4)
    raise SystemExit(
        "DotPhone is not ready. Check runtime/start.log and runtime/error.log."
    )


if __name__ == "__main__":
    asyncio.run(check())
