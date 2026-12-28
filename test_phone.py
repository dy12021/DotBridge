import unittest
from unittest.mock import patch

from bridge import Bridge


class PhoneTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.b = Bridge(dict(qq_enabled=False, android_enabled=True), ":memory:")
        self.addCleanup(self.b.db.close)

    def test_isolated(self):
        self.assertEqual(
            [t["name"] for t in self.b.tools()],
            [
                "android_status",
                "android_screenshot",
                "android_get_ui_tree",
                "android_list_apps",
                "android_notifications",
                "android_wait",
            ],
        )

    async def test_readonly(self):
        with self.assertRaises(ValueError):
            await self.b.call("android_home", {})

    async def test_wrong_device(self):
        with patch("phone.adb", return_value=b"ShoppingLab\nOK") as adb:
            with self.assertRaises(ValueError):
                await self.b.call("android_screenshot", {})
            self.assertEqual(adb.await_count, 1)

    async def test_screen(self):
        with patch(
            "phone.adb", side_effect=[b"DotPhone\nOK", b"1", b"\x89PNG\r\n\x1a\n"]
        ):
            result = await self.b.call("android_screenshot", {})
            self.assertEqual(result["mimeType"], "image/png")

    async def test_tap(self):
        self.b.c["android_control"] = True
        with patch(
            "phone.adb", side_effect=[b"DotPhone\nOK", b"1", b"cur=720x1280", b""]
        ) as adb:
            await self.b.call("android_tap", dict(x=4, y=8))
            adb.assert_awaited_with("shell", "input", "tap", "4", "8")

    async def test_invalid(self):
        self.b.c["android_control"] = True
        for op, args in [
            ("input", dict(text="bad\x00")),
            ("tap", dict(x=16384, y=0)),
            ("open", dict(package="com.x && x")),
        ]:
            with self.assertRaises(ValueError):
                await self.b.call("android_" + op, args)
