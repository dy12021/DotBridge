"""Panel regression. Without --live uses a synthetic, isolated database + mock SnowLuma.
Public regression is isolated; live use is not supported.
"""

import asyncio
from unittest.mock import patch, AsyncMock
from types import SimpleNamespace
from aiohttp import web
from aiohttp.test_utils import TestServer
from playwright.async_api import async_playwright
import sys
from bridge import Bridge
import service
from test_personal import CFG, sub, EVENT


async def verify(url, live, b=None):
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport=dict(width=1220, height=960))
        errors = []
        page.on("pageerror", lambda e: errors.append(type(e).__name__))
        page.on("dialog", lambda d: asyncio.create_task(d.accept()))
        await page.goto(url + "/#" + service.ticket())
        await page.locator("#content").wait_for(timeout=5000)
        await page.locator("#permissions").click()
        await (
            page.locator("#policyBadge")
            .get_by_text("未启用" if not live else "已授权")
            .wait_for(timeout=4500)
        )
        if live:
            raise RuntimeError("Use the isolated synthetic test for public verification")
        assert not await page.locator("#allowRead").is_checked()
        assert await page.locator(".entry").count() == 0
        await page.locator("#addRow").click()
        await page.get_by_label("会话类型").select_option("friend")
        await page.get_by_label("会话别名").fill("演示好友")
        await page.get_by_label("会话号码").fill("44444")
        await page.locator(".entry input[type=checkbox]").check()
        await page.locator("#keywords").fill("到期，改期")
        await page.locator("#allowWake").check()
        await page.locator("#judge").check()
        if not live:
            await page.locator("#draft").click()
            await (
                page.locator("#policyMsg")
                .get_by_text("草稿已加密保存")
                .wait_for(timeout=3000)
            )
            assert not b.reader.enabled()
            await page.locator("#allowRead").check()
            await page.locator("#applyScope").click()
            await (
                page.locator("#policyMsg").get_by_text("已应用").wait_for(timeout=3000)
            )
            assert b.reader.waking() and b.reader.settings["judge"]
            assert b.reader.settings["entries"][0]["kind"] == "friend"
            await page.locator("#revoke").click()
            await (
                page.locator("#policyMsg").get_by_text("已撤销").wait_for(timeout=3000)
            )
            assert not b.reader.enabled() and not b.reader.settings["entries"]
            assert [r[0] for r in b.db.execute("select name from subscriptions")] == [
                EVENT
            ]
            await page.locator("#allChats").check()
            await page.locator("#allowRead").check()
            assert not await page.locator("#keyLabel").is_visible()
            await page.locator("#applyScope").click()
            await (
                page.locator("#policyMsg").get_by_text("已应用").wait_for(timeout=3000)
            )
            assert (
                b.reader.all_mode()
                and b.reader.waking()
                and not b.reader.settings["entries"]
            )
            await page.locator("#revoke").click()
            await (
                page.locator("#policyMsg").get_by_text("已撤销").wait_for(timeout=3000)
            )
            assert not b.reader.enabled()
        await page.set_viewport_size(dict(width=390, height=820))
        assert await page.evaluate("document.body.scrollWidth<=innerWidth")
        await page.locator("#overview").click()
        await page.locator("#mcp").wait_for()
        assert not errors
        await browser.close()
        print(
            "live: view and discard only OK"
            if live
            else "synthetic panel: disabled draft, enable and revoke, owner retained OK"
        )


async def main():
    if "--live" in sys.argv:
        raise SystemExit("Use the synthetic mode, with no --live argument")
    b = Bridge(CFG.copy(), ":memory:")
    b._post = AsyncMock()
    await b.subscribe(sub(EVENT))
    try:
        fake = SimpleNamespace(
            b=b,
            runner=None,
            lock=asyncio.Lock(),
            sessions={},
            used={},
            started=0,
            status={},
        )

        async def handler(req):
            return await service.Service.panel(fake, req)

        app = web.Application()
        app.router.add_route("*", "/{path:.*}", handler)
        async with TestServer(app) as server:
            url = str(server.make_url("/")).rstrip("/")
            with (
                patch.object(service, "DASH", url),
                patch("personal.Transport", return_value=AsyncMock()),
            ):
                await verify(url, False, b)
    finally:
        b.db.close()


if __name__ == "__main__":
    asyncio.run(main())
