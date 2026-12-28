"""One batch owns one short-lived llama.cpp child. No persistent model service."""

import asyncio
from contextlib import asynccontextmanager
import os
from pathlib import Path
import secrets
import socket
import subprocess

import aiohttp
import psutil
import win32job
import win32api

ROOT = Path(__file__).resolve().parent
SERVER = Path(os.getenv("DOT_LLAMA_SERVER", str(ROOT / "runtime/llama/llama-server.exe")))
MODEL = Path(os.getenv("DOT_JUDGE_MODEL", str(ROOT / "runtime/Qwen3.5-0.8B-BF16.gguf")))
GPU_INDEX = os.getenv("DOT_JUDGE_NVIDIA_INDEX", "0")
DEVICE = os.getenv("DOT_JUDGE_VULKAN_DEVICE", "Vulkan0")
LOCK = asyncio.Lock()


def available():
    if not (MODEL.is_file() and SERVER.is_file()):
        return False
    result = subprocess.check_output(
        [
            "nvidia-smi",
            "-i",
            GPU_INDEX,
            "--query-gpu=memory.free,utilization.gpu",
            "--format=csv,noheader,nounits",
        ],
        timeout=4,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )
    free, busy = map(int, result.strip().split(b","))
    return free >= 4096 and busy < 85


@asynccontextmanager
async def on_demand():
    async with LOCK:
        for attempt in range(3):
            if await asyncio.to_thread(available):
                break
            if attempt < 2:
                await asyncio.sleep(5)
        else:
            raise RuntimeError("Judge unavailable")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        token = secrets.token_urlsafe(36)
        job = win32job.CreateJobObject(
            None, "Local\\DotBridge-" + secrets.token_hex(16)
        )
        flag = win32job.JobObjectExtendedLimitInformation
        info = win32job.QueryInformationJobObject(job, flag)
        info["BasicLimitInformation"]["LimitFlags"] |= (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        win32job.SetInformationJobObject(job, flag, info)
        proc = None
        try:
            env = {
                k: v
                for k, v in os.environ.items()
                if k.upper()
                in {
                    "PATH",
                    "SYSTEMROOT",
                    "WINDIR",
                    "TEMP",
                    "TMP",
                    "LOCALAPPDATA",
                    "USERPROFILE",
                    "PROGRAMDATA",
                    "APPDATA",
                }
            }
            env["LLAMA_API_KEY"] = token
            proc = subprocess.Popen(
                [
                    str(SERVER),
                    "-m",
                    str(MODEL),
                    "--alias",
                    "dotbridge-judge",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    str(port),
                    "--device",
                    DEVICE,
                    "-ngl",
                    "all",
                    "-c",
                    "2048",
                    "-np",
                    "1",
                    "-b",
                    "256",
                    "-ub",
                    "128",
                    "-t",
                    "3",
                    "--no-warmup",
                    "--no-webui",
                    "--no-slots",
                    "--no-mmproj",
                    "--log-disable",
                ],
                cwd=SERVER.parent,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
            handle = win32api.OpenProcess(0x0101, False, proc.pid)
            try:
                win32job.AssignProcessToJobObject(job, handle)
            finally:
                handle.Close()
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=1)
            ) as c:
                async with asyncio.timeout(35):
                    while True:
                        if proc.poll() is not None:
                            raise RuntimeError("Judge exited")
                        try:
                            async with c.get(
                                url + "/health", allow_redirects=False
                            ) as res:
                                if res.status == 200:
                                    break
                        except (aiohttp.ClientError, TimeoutError):
                            pass
                        await asyncio.sleep(0.15)
            # Never send a chat to another service that happened to bind the chosen port.
            listeners = await asyncio.to_thread(
                psutil.Process(proc.pid).net_connections, kind="tcp"
            )
            if not any(
                c.status == "LISTEN" and c.laddr == ("127.0.0.1", port)
                for c in listeners
            ):
                raise RuntimeError("unverified judge")
            yield url + "/v1", {"Authorization": "Bearer " + token}
        finally:
            if proc and proc.poll() is None:
                proc.kill()
            job.Close()
            if proc:
                await asyncio.to_thread(proc.wait, timeout=5)
