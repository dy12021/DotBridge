"""Run against a dedicated empty DotPhone. No QQ writes."""

import asyncio

from bridge import Bridge


async def main():
    b = Bridge(
        dict(qq_enabled=False, android_enabled=True, android_control=True), ":memory:"
    )

    async def call(action, **args):
        return await b.call("android_" + action, args)

    try:
        status = await call("status")
        assert status["ready"] and status["width"] == 720
        assert "com.android.settings" in (await call("list_apps"))["packages"]
        await call("notifications")
        await call("home")
        await call("open_app", package="com.android.settings")
        await call("wait", ms=950)
        nodes = (await call("get_ui_tree"))["untrusted_nodes"]
        if not any("EditText" in n.get("class", "") for n in nodes):
            await call("tap", x=300, y=86)
        await call("wait", ms=850)
        await call("input", text="云桥中文42")
        nodes = (await call("get_ui_tree"))["untrusted_nodes"]
        assert any("云桥中文42" in n.get("text", "") for n in nodes)
        assert (await call("screenshot"))["mimeType"] == "image/png"
        await call("back")
        await call("swipe", x=395, y=970, end_x=395, end_y=320, ms=380)
        print(
            "DotPhone live checks OK: settings, Chinese tree roundtrip, PNG, swipe, app list and navigation"
        )
    finally:
        await call("home")
        b.db.close()


if __name__ == "__main__":
    asyncio.run(main())
