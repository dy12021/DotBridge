# Third-party components

DotBridge is distributed as source only. No upstream client binary, model, codec, SDK, imported screenshot or private dependency source is included. External components are not relicensed by DotBridge.

| Optional or required dependency | Source / upstream licence reference | Distribution |
|---|---|---|
| aiohttp | https://github.com/aio-libs/aiohttp/blob/master/LICENSE.txt | Installed independently via pip |
| pywin32 | https://github.com/mhammond/pywin32/blob/main/License.txt | Installed independently via pip |
| psutil | https://github.com/giampaolo/psutil/blob/master/LICENSE | Installed independently via pip |
| Playwright Python | https://github.com/microsoft/playwright-python/blob/main/LICENSE | Optional local synthetic test |
| faster-whisper | https://github.com/SYSTRAN/faster-whisper/blob/master/LICENSE | Optional local inference, weights separate |
| llama.cpp | https://github.com/ggml-org/llama.cpp/blob/master/LICENSE | Separate executable, model weights separate |
| Qwen3.5 model family and Whisper model weights | See the exact model publisher and checkpoint licence before acquisition/use | Not redistributed |
| OpenAI tunnel-client | https://github.com/openai/tunnel-client | Optional, separately obtained official client |
| QQ / SnowLuma-compatible adapter | See the corresponding provider's documentation and terms | Optional, separately installed/configured; no binary or copied cache |
| Android SDK / emulator / system images / JDK | See the applicable upstream license and terms | Optional, separately acquired |

This list describes direct dependencies and independent optional tools; their package managers may install other dependencies governed by their own licences. Check the exact version and applicable upstream terms before redistribution. Names are used descriptively; no claim of sponsorship or endorsement.
