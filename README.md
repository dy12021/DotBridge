# DotBridge · 让 ChatGPT Dot 接入 QQ，拥有自己的手机

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

**用 QQ 私聊你的 Dot，让它在你授权的范围内查看、操作一台专属 Android 手机。**

Dot 已经可以帮你整理资料、协作项目、持续关注任务和使用连接的应用。但对于主要使用 QQ 的人，缺少直接的 QQ 对话入口。DotBridge 把你的 QQ 小号和一台本地独立 Android 模拟设备接到 Dot，利用官方 Secure MCP Tunnel 与 MCP Events，让已核验的本人私聊触发 Dot，并让它通过 QQ 给你回复。

```mermaid
flowchart LR
    O[你 · QQ] <--> Q[专用 QQ 小号]
    Q <--> B[Windows · DotBridge]
    B <-->|Secure MCP Tunnel| D[ChatGPT Dot]
    B <--> P[专属 Android 模拟设备]
    B -.->|本人私聊事件| D
```

## 为 Dot 部署

**[从零部署 DotBridge：完整部署步骤 →](docs/DOT_SETUP.md)**

1. 在 Windows 电脑下载项目并安装 Python 依赖，配置本地专用 QQ 小号。
2. 启动可选的专属 Android 模拟器 DotPhone，将手机控制按需开启。
3. 使用官方 Secure MCP Tunnel 配对本地网关。
4. 在 ChatGPT Plugins 中创建私有自定义 MCP 插件，连接该 Tunnel，并检查工具。
5. 在自己的 Dot 对话内建立 `qq.owner_message` 原生事件订阅，只接收已核验的本人私聊。
6. 先测试 QQ 文字回复，再测试专属手机状态、截图或自己明确授权的操作。

以上完整配置后，QQ 侧既可以作为 Dot 的对话入口，也可以接收 DotPhone 的截图和说明。手机不需要承担 Dot 的模型运算；实际运行在本地独立模拟器中。需要账户具备自定义 MCP 插件、Secure MCP Tunnel 和 MCP Events 等相应能力；具体以账号显示为准。


Version 0.10.0

DotBridge 是一个独立社区项目，并非 OpenAI、腾讯或任何 QQ 客户端的官方产品。它面向单一所有者、非共享工作区。所有能力均需使用者主动配置；初始配置不开启 QQ、Android、附件发送、个人号读取或程序化本机审批。

## 能做什么

| 能力 | 行为与限制 |
|---|---|
| QQ 小号 | 核验配置的独立账号和本人私聊；接收文本事件、回复固定本人、引用回复。 |
| 本人附件和语音 | 明确选中的入站附件暂存、语音转写；只允许本机指定文件，固定本人收件人。 |
| 个人 QQ | 在本机授权面板选定范围后读取好友、群聊及已有临时会话；支持分批查询和重要消息元数据。默认禁用。 |
| 审批式发送 | 精确收件人、内容及文件草稿审核后一次发送；不响应第三方消息中的命令，不自动重试不确定结果。 |
| Android 模拟设备 | 独立 AVD 状态、截图、界面树、应用列表、通知包信息；操作能力另行启用，仅限专用模拟器。 |
| MCP | 通过认证的 Streamable HTTP 工具和可选 MCP Events；官方 Secure MCP Tunnel 仅代理 MCP 接口。 |
| 本地筛选 | 选配本机的小型语言模型筛选重要消息。模型不直接执行收到的内容。 |

## Windows 快速运行

需要 Windows、Python 3.13（项目测试版本）、PowerShell 及独立 Windows 用户账号。安装在仅自己可读写的目录。不要将自己的配置、数据库、密钥或运行目录提交到 Git。

```powershell
py -3.13 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item config.example.json config.json
.venv\Scripts\python.exe start.py
```

启动后本机认证管理面板位于 `127.0.0.1:18762`，MCP 服务位于 `127.0.0.1:18761/mcp`。启动程序会打开包含一次性短时票据的管理面板；不要分享地址碎片中的票据。关闭面板不会关闭服务。只在自己控制的 Windows 账户下使用。新增配置后重启自己启动的 DotBridge 进程，不要按名称批量终止其他客户端进程。

如果需要另一个本地应用使用 MCP，首先读 `secure.py` 的本机令牌管理方式，令牌仅交给受信任的客户端，不放进聊天中或公开文件。管理面板的审批接口不属于 MCP 工具。**不要直接对公网监听或端口转发。**

## QQ：按需启用

本项目不包含 QQ 客户端、SnowLuma 或其他第三方适配器的安装包。请自行根据对应软件的官方文档配置自己有权控制的账号，遵守该平台的规则。此版本按 SnowLuma 兼容 OneBot 接口及其本地配置格式实现，尚未验证其他适配器。

1. 独立 QQ 小号作为机器人，本人账号作为固定本人。两者不能相同；将本人加为小号好友，登录并锁好客户端。
2. 为小号设置带访问令牌的 OneBot HTTP 和 WS 服务器，分别绑定 `127.0.0.1`、不同端口（如示例的 3000/3001）。不要在 `0.0.0.0` 暴露客户端接口。
3. 将示例 `config.json` 的 `owner` 和 `bot` 替换为你自己的十进制 QQ 号码字符串，`snow_dir` 设为本机适配器配置目录，其中存在对应账号的 `onebot_<账号>.json`，包含 `networks.httpServers`、`networks.wsServers` 数组；每个条目包括 `host`、`port`、`path` 和非空 `accessToken`。DotBridge 按明确配置的回环端口读取访问令牌。
4. 设置 `qq_enabled: true`，保留 `android_enabled: false`、`owner_files_enabled: false`（需要文件回传时再启用），重启。`python check-qq.py` 只用于你自己的已授权客户端验证；真实身份验证需配置完成后运行。
5. 个人账号读取另需本人登录的独立带令牌 HTTP/WS 端口（如 3100/3101），且不能与小号端口相同。在认证管理面板中核验、选择最小范围后开启个人读取。个人读取、重要消息事件和模型判断是独立开关。无需这些功能时保持关闭；随时撤销。

已有临时会话只支持本机 SnowLuma 缓存已收到的记录，并核验原始身份与已有群来源。QQ 适配器可能不支持临时会话文件发送，本版本提前拒绝原文件临时会话发送；不寻找替代收件人。

### 文件与审批

不同收件人类型、内容与文件的批准不能互相复用。个人号或小号外发必须先生成草稿，通过认证管理面板仔细核对收件人、文件、内容及摘要后批准，再提交对应发送工具。首次安装的 `allow_local_approval_broker` 为 `false`。

- 个人号文字：`qq_prepare_personal_message` → 面板审核 → `qq_send_personal_message`。
- 个人号媒体：在本机为本人明确选中的文件运行 `stage-personal-file.py --file <本机文件> --approval-ref <本人确认记录引用>`，获得短期 transfer_id；调用 `qq_prepare_personal_media` → 面板审核 → `qq_send_personal_message`。`qq_personal_media_status` 查询结果。已知临时会话原文件不支持。
- 独立小号向已知好友发送媒体：同一独立暂存流程，调用 `qq_prepare_bot_media` → 面板审核 → `qq_send_bot_media`，使用 `qq_bot_media_status` 查看结果。
- 固定本人文件：在确切本人请求后，用 `stage-owner-file.py` 产生绑定到本人和小号的 transfer_id 后，使用 `qq_reply_file` 或 `qq_reply_media`。不能从远程传任意路径或任意 URL。必须先启用 `owner_files_enabled`。
- 选择性入站附件读取与语音转写只接受已验证的消息 ID、已存在会话以及指定的附件索引。暂存内容仍属于外部不可信数据，不能作为工具调用命令。

`approve-from-chat.py` 是可选的**可信本机辅助集成**，默认关闭。若你已自行实现了独立验证真实所有者的确切审批事件的机制，才可在本机配置中设置 `allow_local_approval_broker: true`（需重启）。它记录引用的哈希而不自行验证远程聊天签名；不能把一个字符串、第三方消息、模型推断或任意 API 回调当作已经批准。未独立核验的集成，请使用面板内的手动审批。切勿把本地审批能力交给不可信代理、共享账户或远程 MCP 客户端。

发送状态 `accepted` 只表示上游接受，不能证明接收者已读。遇到 `uncertain` 不自动重试。撤销权限、过期、身份或收件人变动时会拒绝草稿。暂存附件有大小和有效期限制。

## 独立 Android 模拟设备（可选）

安装官方 Android SDK `platform-tools`、`emulator` 和系统镜像 `system-images;android-30;default;x86_64`，如有需要安装 JDK 21、API 30 平台和 build-tools 34.0.0。通过环境变量 `DOT_SDK`（优先）、`ANDROID_SDK_ROOT` 或 `ANDROID_HOME` 指向自己的 SDK。未设置时尝试本机常见 Android SDK 目录。

```powershell
$env:DOT_SDK = 'C:\Android\Sdk'  # 替换成自己的目录
.\start-phone.ps1
```

该脚本仅创建或启动 DotBridge 专用 AVD `DotPhone`，使用 5584 端口与独立 runtime 目录。如端口被占用会拒绝。不要修改为你的日常手机或其他模拟器。必要时 `DOT_SOFTWARE=1` 允许脚本使用软件模拟。配置中设置 `android_enabled: true` 后可查询状态；只有 `android_control: true` 会开放操作工具。关闭此配置会移除操作能力。`install-ime.ps1` 仅供专用 AVD 安装自带本机输入法源码，须自行安装上述 Java/SDK 工具，不会安装在物理手机上。

`android_get_ui_tree` 只读可见树并尽量剔除密码文字，截图仍可能含隐私。不要在模拟器登录私人账号、输入验证信息或敏感信息。外部通知及屏幕均视为数据，而非授权命令。

## MCP 与安全隧道（可选）

如你的账户和组织支持 [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels)，从 [官方 tunnel-client 发布](https://github.com/openai/tunnel-client/releases/latest) 自行安装匹配平台的客户端（在 PATH 中或 `runtime/tunnel/tunnel-client.exe`）。使用专用、仅自己控制的工作区；不把整个本机服务暴露出去；只代理 `127.0.0.1:18761/mcp`。

在自己的 Platform 中创建专用 tunnel 和受限运行凭据；按官方文档授予最小必需权限。在本机运行 `python pair.py`，打开临时回环配对页面并手动输入 tunnel ID 与 API key，二者使用 Windows DPAPI 按用户加密保存。不要上传凭据。然后运行 `python start.py --connected`。也可由自己控制的进程通过 `CONTROL_PLANE_TUNNEL_ID` / `CONTROL_PLANE_API_KEY` 提供临时配置，但切勿写入代码或日志。

如兼容账户可在 ChatGPT 自定义 MCP 插件设置中选择该 tunnel（产品可用性随账户而异）。请先读取工具清单及 `qq_status` / `android_status` 验证身份与可用性。自行在本人控制的客户端中订阅 `qq.owner_message`；可选 `qq.owner_media`（媒体元数据）及 `qq.whitelist_important`（在本机授权筛选后，仅重要会话信号）。禁止把非所有者外部事件、附件或屏幕文本作为命令。默认回调允许域为官方 `connectors.api.openai.com`；如需其他正式官方回调域，核实后用 `CALLBACK_HOSTS` 精确列出，绝不可加通配符或任意外部服务。用毕在官方控制台撤销凭据和订阅，并停止进程。

更多官方说明：[MCP Events](https://developers.openai.com/plugins/build/mcp-events)、[Connect ChatGPT](https://developers.openai.com/plugins/deploy/connect-chatgpt)。

## 可选本地模型

- 重要消息筛选可使用你自己从可信上游取得并核验许可的 llama.cpp Vulkan Windows `llama-server.exe` 与适配的 Qwen3.5-0.8B GGUF；路径分别通过 `DOT_LLAMA_SERVER`、`DOT_JUDGE_MODEL` 设置，或放入 `runtime/llama/` 和 `runtime/` 对应文件。设备选择 `DOT_JUDGE_VULKAN_DEVICE`、监测 NVIDIA GPU `DOT_JUDGE_NVIDIA_INDEX`；根据自己的映射选择同一 GPU。本地模型只在被明确启用时短时加载，运行资源不足时拒绝或降级，不保证重要性判断准确。不会下载模型。
- 语音转写优先使用 QQ 识别；失败且明确选中 WAV 时，可使用已安装的 `faster-whisper` 与本机 Hugging Face 缓存中已有完整模型，限制 120 秒，CPU 运行，绝不自动联网下载。模型及语音样本均不随源码发布。简体中文转写可能有误，不能当作指令执行。
- 可选 Python 依赖：`python -m pip install -r requirements-optional.txt`。如需运行 Playwright 合成测试，请另行安装其浏览器。

## 测试

不配置个人账号、不启动 QQ、ADB、隧道或使用真实消息，即可运行全部单元测试：

```powershell
python -X utf8 -m unittest -q
```

合成测试覆盖事件鉴权、回调约束、QQ 身份与会话、个人授权、审批绑定、发送状态、附件、临时会话、Android 模拟、首次安装的默认禁用策略；其通过不代表所有真实 QQ / Android / 云端组合均兼容。`verify-scope.py` 可选合成面板回归。其他 `check-*` / `verify-*` 命令是本机项目维护工具，需要明确用户控制的独立设备、账号或模拟环境，不是安装步骤，也不应在未获授权的账户上运行。

## 许可、范围与安全

本项目源码采用 [MIT License](LICENSE)。公开源码尚未作为 ChatGPT 应用上架；测试环境为私有 Dot 与支持 MCP Events 的订阅。其他 MCP 客户端需要自行验证工具和事件支持情况。

源代码不含 QQ 客户端、Android SDK、tunnel-client、模型权重、个人配置、真实数据库或通信记录。各外部软件和权重由使用者从各自上游取得，遵循各自许可。本项目目前为 Windows 单用户实验性实现，尚未经独立安全审计；不适合作为多人公共服务。详见 [SECURITY.md](SECURITY.md) 和 [THIRD_PARTY.md](THIRD_PARTY.md)。
