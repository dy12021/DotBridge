"""OpenAI private tunnel. Only use with an exclusively owner-controlled workspace."""

import getpass
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from secure import token, unseal
import json

ROOT = Path(__file__).resolve().parent


def command(action, port=18761):
    exe = ROOT / "runtime/tunnel/tunnel-client.exe"
    return [
        str(exe) if exe.exists() else shutil.which("tunnel-client") or "tunnel-client",
        action,
        "--mcp.server-url",
        f"url=http://127.0.0.1:{port}/mcp,channel=main",
        "--mcp.extra-headers",
        "Authorization: env:DOT_MCP_HEADER",
        "--mcp.oauth-discovery",
        "disabled",
        "--health.listen-addr",
        "127.0.0.1:18764",
    ]


def main():
    env = {
        k: v
        for k, v in os.environ.items()
        if k.upper()
        in (
            "SYSTEMROOT",
            "WINDIR",
            "PATH",
            "USERPROFILE",
            "TMP",
            "TEMP",
            "APPDATA",
            "LOCALAPPDATA",
        )
    }
    if "--local-check" in sys.argv:
        env.update(
            CONTROL_PLANE_TUNNEL_ID="tunnel_" + "0" * 32,
            CONTROL_PLANE_API_KEY="local-check-only",
            CONTROL_PLANE_BASE_URL="http://127.0.0.1:18763",
        )
    elif (ROOT / "runtime/tunnel.dpapi").exists() and not os.getenv(
        "CONTROL_PLANE_TUNNEL_ID"
    ):
        tid, key = json.loads(unseal((ROOT / "runtime/tunnel.dpapi").read_bytes()))
        env.update(CONTROL_PLANE_TUNNEL_ID=tid, CONTROL_PLANE_API_KEY=key)
    else:
        tid = (
            os.getenv("CONTROL_PLANE_TUNNEL_ID")
            or input("个人专用 Tunnel ID > ").strip()
        )
        if not re.fullmatch(r"tunnel_[A-Za-z0-9_-]{8,128}", tid):
            raise SystemExit("隧道 ID 格式错误")
        key = (
            os.getenv("CONTROL_PLANE_API_KEY")
            or getpass.getpass(
                "仅有 Tunnels Read + Use 的运行密钥（隐藏输入）> "
            ).strip()
        )
        if not key or not key.isascii():
            raise SystemExit("缺少有效的运行密钥")
        env.update(CONTROL_PLANE_TUNNEL_ID=tid, CONTROL_PLANE_API_KEY=key)
    env["DOT_MCP_HEADER"] = "Bearer " + (os.getenv("MCP_TOKEN") or token("mcp"))
    proc = subprocess.run(
        command("doctor") + ["--explain"], env=env, capture_output=True
    )
    for line in proc.stdout.decode(errors="ignore").splitlines():
        parts = line.split()
        if len(parts) >= 3 and parts[0] == "CHECK":
            print(parts[1], parts[2])
    if proc.returncode:
        raise SystemExit("本机预检失败，请检查网关、端口或配置。")
    if "--local-check" in sys.argv:
        print("Local only. No OpenAI connectivity or identity verified.")
        return
    print("检查 http://127.0.0.1:18764/readyz 并在 ChatGPT 进行真实调用，Ctrl+C 退出。")
    subprocess.run(
        command("run") + ["--log.level", "warn", "--log.format", "json"],
        env=env,
        check=True,
    )


if __name__ == "__main__":
    main()
