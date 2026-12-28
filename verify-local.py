"""Local MCP and optional dashboard smoke test. No messages are sent."""

import base64
import json
import os
import sys
import urllib.error
import urllib.request

from secure import token
from service import DASH, ticket

opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def rpc(method, params=None):
    obj = {"jsonrpc": "2.0", "id": 8, "method": method, "params": params or {}}
    req = urllib.request.Request(
        "http://127.0.0.1:18761/mcp",
        data=json.dumps(obj).encode(),
        headers={
            "Content-Type": "application/json",
            "Authorization": "Bearer " + (os.getenv("MCP_TOKEN") or token("mcp")),
        },
    )
    return json.load(opener.open(req, timeout=25))["result"]


for url in (DASH + "/state", "http://127.0.0.1:18761/mcp"):
    try:
        opener.open(
            urllib.request.Request(
                url, data=b"{}", headers={"Content-Type": "application/json"}
            )
        )
    except urllib.error.HTTPError as e:
        assert e.code == 401
    else:
        raise AssertionError()
print("unauthorized requests denied")
print(rpc("initialize", {"protocolVersion": "2025-11-25"})["serverInfo"])
print([x["name"] for x in rpc("events/list")["events"]])
print("tools:", len(rpc("tools/list")["tools"]))
for name in [
    "qq_status",
    "android_status",
    "android_screenshot",
    "android_get_ui_tree",
]:
    out = rpc("tools/call", dict(name=name, arguments={}))
    if out.get("isError"):
        print(name, "not available (device disabled, offline or unauthorized)")
        continue
    content = out["content"][0]
    if name.endswith("status"):
        print(name, json.loads(content["text"]))
    if name.endswith("screenshot"):
        assert (
            base64.b64decode(content["data"]).startswith(b"\x89PNG")
            and "capture_id" in out["content"][1]["text"]
        )
        print("screen PNG and id OK")
if "--panel" in sys.argv:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1260, "height": 880})
        errors = []
        page.on("pageerror", lambda e: errors.append(type(e).__name__))
        page.goto(DASH)
        page.locator("#err").wait_for(timeout=4000)
        page.goto(DASH + "/#" + ticket())
        page.reload()
        page.locator("#content").wait_for(timeout=5500)
        page.locator("#live").click()
        page.locator("img").wait_for(timeout=5000)
        page.locator("#live").click()
        page.set_viewport_size({"width": 390, "height": 820})
        assert page.evaluate("document.body.scrollWidth<=innerWidth")
        page.set_viewport_size({"width": 1260, "height": 880})
        page.screenshot(path="work/panel.png")
        assert not errors
        browser.close()
        print("Dashboard: locked state, session, preview, mobile width OK")
