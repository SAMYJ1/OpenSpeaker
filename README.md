# OpenSpeaker · 开放音箱

A macOS voice bridge for smart speakers. Local wake words, a USB audio adapter, and two-way voice sessions through a ChatGPT-signed-in Codex client.

让现有音箱成为语音问答入口。第一版支持在 Apple 芯片 Mac 上，通过 USB 连接 Xiaomi 智能音箱 Pro（OH2P）。音箱保留原厂系统，唤醒词检测运行在 Mac。项目独立开发，与小米、OpenAI 及其他音箱厂商无隶属关系。

**0.4.0 · 原生全双工与多 Agent**　用唤醒词打开语音会话，边聊边查任务、创建任务或补充要求。回答声音和任务执行者可以分别选择。现阶段日常入口是 Mac 上的 USB 音频，另有[局域网与 ARM 实验终端](Edge/README.md)。

**轻量终端**　[ARMv7 构建和离线验收](Edge/Compact/README.md)只在终端保留本地唤醒和加密音频传输，其他语音处理在 Mac 进行。此版本供模拟和验证使用，未在原厂音箱上部署。

## 先试这几句话

1. 给音箱正常供电，用 USB-C 数据线接入 Mac。系统声音设置里要同时有音箱的输入和输出。
2. 打开 OpenSpeaker。右侧「刷新」只读查看当前账号在这台 Mac 上的任务，无需开麦。
3. 在「回答声音」中选择 Codex 或本机语音。勾选「管理任务」，选择「连续对话」，点击「开始监听」并允许麦克风。长任务建议把「监听」设为 15 分钟。身边有人时可关闭「读出进展摘要」，音箱仍会读出任务短标题和状态。
4. 看到「等待唤醒」后说「小白小白」或「你好小白」。听到提示后提问。GPT-Live 模式下可边听边说。本机语音模式可单独开关「智能插话」。

| 说法 | 行为 |
| --- | --- |
| 「现在有哪些任务在跑？」 | 按现场任务生成编号。新任务或界面刷新不会悄悄改变原编号对应的线程。 |
| 「这些任务进展怎么样？」 | 汇报运行状态及已有的进展摘要，完整列表见窗口。 |
| 「第一个任务进度怎么样了？」 | 重新核对目标和轮次，读取公开进展。没有可核实百分比时不猜测完成度。 |
| 「新建任务，列出十条上海旅行建议。」 | 先显示和复述草稿。核对后说「确认创建」，启动真实、独立的 Codex 线程。 |
| 「给刚才那个任务追加要求，每条写上预算。」 | 若是本应用仍在执行的任务，核对后说「确认追加」。原轮次已结束时不改投其他任务。 |
| 「给第二个任务追加要求，补充回归测试。」 | 若属于其他客户端，需在 Mac 核对目标后点「确认排队」。消息排进对应线程，通常由下一轮接收。 |
| 「取消」 | 撤销尚未确认的请求。已运行的工作不受影响。 |
| 「结束对话」 | 结束本次收音窗口，回到本地唤醒。关闭麦克风也不取消已提交的任务。 |

先只说「新建任务」或「给第一个任务追加要求」也可以，助手会再问一句内容。语音复述会截短，完整草稿请在面板核对。前一次播报的序号保留到你重新要求列举任务或清除编号。提交确认有效期是 55 秒，语音窗口结束会撤销尚未确认的语音草稿。出现待确认提示时，请明确说「确认创建」或「确认追加」。不自动重试状态不明的提交。

如果普通话里的「新建」转写成了近音字，程序只会在句首有明确的任务句式时尝试生成待确认草稿。它不会用谐音确认提交或改写任务内容。听到模型说「收到」时，仍需核对窗口里的目标、草稿和执行回执。没出现草稿时可改说「创建一个任务，整理露营清单」。

## 设置任务执行者

在麦克风关闭、没有待确认操作时，点右侧「配置」。连接测试会创建临时连接并核验服务，无需发送任务。更改默认执行者只影响新建任务。

| 选项 | 支持的工作 | 需要注意 |
| --- | --- | --- |
| Codex | 查看同一账号的本机主任务，创建独立只读任务，向运行中的工作提交要求 | 本应用创建的任务可当轮追加。其他进程持有的任务需要在 Mac 确认排队。 |
| Antigravity | 用 [agy acp](https://antigravity.google/docs/ide/extensions/acp/) 连接，创建文本任务，查询状态，追加同一会话的下一轮 | 需要在本机登录 Google Antigravity。启用终端沙箱和计划模式。只显示通过本应用创建的 ACP 任务。 |
| 自定义 ACP | 按 [ACP 1](https://agentclientprotocol.com/protocol/session-setup) 通过标准输入输出连接其他本机 Agent | 在设置中选择可执行程序及 JSON 字符串数组形式的启动参数。程序须已登录。优先采用其计划模式。 |

第三方任务必须在 Mac 上核对目标和要求之后提交。运行中的 ACP 任务允许保留一条待发送补充，当前轮正常完成后在同一会话发送。不会自动改投 Codex。打开「最近任务」可查看本次运行中完成的 ACP 任务的最新文字回复，最多显示 12,000 字。退出应用会清除本机内存中的引用内容，第三方客户端仍可能保留自己的历史。

在 GPT-Live 连续对话中，用语音起草、在面板上确认或取消时，处理结果会回到发起草稿的那次对话。关麦、结束或重新唤醒后，不再转发上一轮的回执。单独在面板输入的要求不会因此送入语音。听到新建或追加的句式时，中间转写只能触发一条固定的草稿提示，提醒 GPT-Live 听完并等待本机核对。该提示使用当前 [Codex V3 的上下文通道](https://github.com/openai/codex/blob/rust-v0.180.0-alpha.5.1/codex-rs/codex-api/src/endpoint/realtime_websocket/protocol.rs)，不携带草稿或账号信息。语音模型仍可能提前复述示例答案，实际提交和完成情况请核对右侧状态。

ACP 子进程使用独立的临时工作目录。桥接程序不给它提供主机文件、终端或权限批准，也不向它传递 API Key 环境变量。自定义可执行文件仍以当前用户身份启动，能够使用自己的客户端功能。只选可信的本机程序，参数保存在 Mac，请勿填写凭据。第三方服务使用自己的登录和额度。

## 联系 Dot

- 「配置」中可以修改单独的联系口令，默认是「呼叫点点」。先唤醒，然后单独说这句。程序只匹配完整口令，识别到后先关闭 OpenSpeaker 的收音和语音会话，再打开 [ChatGPT 的 Dot 页面](https://chatgpt.com/dots)。按需登录，打开 Dot 对话，点电话按钮。
- 通话由 ChatGPT 客户端处理，其音频设备配置独立于 OpenSpeaker。应用不代替你点击拨号，不会把本机任务详情附在链接上。若已有能在 Mac 上运行的 Dot 快捷指令，可选择用[系统快捷指令](https://support.apple.com/en-euro/guide/shortcuts-mac/apd624386f42/mac)交接，运行前会要求确认。
- [Dot 官方说明](https://learn.chatgpt.com/docs/dots/channels)描述了用户发起通话、iOS 快捷指令以及主动来电的规划。当前没有接通 Dot 主动来电的能力，也不能把 GPT-Live 的语音冒充 Dot。

### Codex 任务范围

- **本应用创建的 Codex 任务** 使用独立的 Codex App Server 进程，采用临时语音会话之外的持久线程。默认工作目录是本机应用支持目录下的 OpenSpeaker/Tasks。新任务限定为只读的问答、规划和写作，禁用电脑操控、联网工具、插件及文件修改。声音不能批准提升权限。退出整个应用可能打断该进程中的工作。
- **同一执行进程的运行中任务** 使用 [Codex App Server](https://developers.openai.com/codex/app-server/) 的 `turn/steer`，提交时绑定线程与当前轮次。若任务停止、变更轮次或无法复核，就拒绝提交。
- **其他客户端持有的任务** 通过当前 ChatGPT 账号可见的本机任务目录和本机进程打开的 Codex 会话记录进行交叉判断。仅在可核对运行状态时提供排队补充。使用 [Codex 队列](https://learn.chatgpt.com/docs/cli/reference#codex-queue) 的 App Server 接口。排队不代表已经执行，实际处理时间和权限由原客户端决定。不自动接管正在运行的其他桌面线程。
- **进度证据** 只在本机读取任务开始、结束、公开进度与完成记录。其他进程的运行状态属于推断，崩溃、挂起、版本或存储格式变化都可能造成漏报。仅列本机可见的主任务，不含云端、其他主机或隐藏子任务。任务名和摘要有基础脱敏，不能保证隐藏所有敏感内容。
- **仅问答** 关闭「管理任务」后，语音不再提交任务操作。联系 Dot 可以在配置中单独关闭。语音、任务和会话历史的生命周期彼此独立。
- **停止与隐私** 关闭麦克风后任务面板仍能刷新。退出应用才关闭任务服务。程序不会修改设备固件、默认音频设备或系统音量。要避免家庭中其他人触发命令，请关闭监听。唤醒词不验证声纹。

| 选项 | 行为 |
| --- | --- |
| 连续对话 | 默认 45 秒追问时间，可选 30、45、60 秒。从每次播报结束后重新计时。 |
| 每句唤醒 | 一次播报后关闭该会话，下次重新喊名字。不同会话不保证共享上文。 |
| 自动判断 | 单喊名字进入连续对话。如果名字后很快检测到指令，按单次问答处理。判定依赖人声检测和停顿，属于实验功能。 |
| 自定义称呼 | 停止监听后输入 1–4 个词，以顿号或逗号隔开。每个词支持 2–10 个汉字，或发音词典覆盖的英文单词。多音字、近音词及短词需试听。 |
| 监听时长 | 2、15 或 60 分钟。单次语音会话上限 3 分钟，一次监听中 GPT-Live 连接累计约 5 分钟后停止。 |

## 对话之间的连续性

- 先说「列出任务」，结束语音、重新唤醒后，可直接问「第一个进展怎么样」。正在进行的工作按新状态回答，已完成则报告结果。若原任务已经不可见，保留原编号，不把它重新分配给别的任务。
- 列出任务后，直接说编号或已显示的任务标题就能追问。出现多个有冲突的编号或同名任务时，会请你重新说一个编号。这里只读查询，不能通过模糊指代批准提交。
- 任务编号与最近指向按 ChatGPT 账号隔离，保存在应用支持目录的 `OpenSpeaker/TaskIndex` 下。索引只存线程与轮次标识和顺序，不存音频、任务正文、标题或摘要。账号身份不可核实时仅在进程内保留。说「清除任务编号」，或点击任务面板上方的编号按钮即可忘记指向。这不会删除实际任务。
- 普通问答使用临时语音会话。结束问答后不持久保存闲聊上下文。保留的是用于定位任务的引用，不能拿上个会话的口头确认批准下个会话的新操作。

## 两种回答声音

| 选择 | 谁决定何时停顿 | 送给服务的内容 |
| --- | --- | --- |
| GPT-Live（默认） | [GPT-Live](https://developers.openai.com/api/training/gpt-live/1-meet-gpt-live) 原生处理对话、插话和附和。说话时继续收音。 | 从唤醒后到结束或超时，持续通过 WebRTC 发送语音，包括说话重叠的片段。模型同时接收核对后的任务播报文字。 |
| 本机 · MeloTTS | 本地转写和语义分类器边听边判断，MeloTTS 负责合成。可关闭智能插话。 | 本地处理任务查询和播报。普通问题的文字仍通过 ChatGPT 登录的 Codex 请求答案。 |

两种模式都需 ChatGPT 登录。程序不会把系统朗读作为故障回退。语音处理可能受网络、房间声学和辨识误差影响。状态和提交结果以右侧任务面板、原客户端的实际回执为准。

### GPT-Live 原生语音

唤醒词只在本地识别。唤醒后使用桌面 Codex 的 V3 WebRTC 会话，指定 `gpt-live-1.1-codex`，与[已测试客户端默认值](https://github.com/openai/codex/blob/rust-v0.180.0-alpha.5.1/codex-rs/core/src/realtime_conversation.rs#L2049-L2057)一致。Mac 做回声消除，识别结束口令和原生小爱，控制时长，并核对任务与权限。GPT-Live 模式不加载 SenseVoice 或 BGE 来决定何时打断，也不把正在播放的声音强制截断。控制台的「重叠说话」表示交谈有交叠，不等于模型一定停止了回答。

唤醒词和问题可以连着说。建立连接期间会保留问题开头。收发速度相同时，这段缓存会让后续插话也产生延迟。程序会在队列完全由至少 240 毫秒的低电平、无人声片段构成的时候缩短积压，保留最近的音频并维持连续发送。持续噪声下可能需要更久。模型何时接话还受网络和语义影响。参考 [GPT-Live 的对话和委派说明](https://developers.openai.com/api/docs/guides/live-prompting)。

**退出与插话是两件事。** 在通话中，Mac 用同一关键词模型、两个相差 80 毫秒的分析窗口检测「结束对话」和「小爱同学」。有本地人声依据的完整用户转写匹配这两个独立口令时，也会结束语音连接。看到「等待唤醒」代表回到本机检测。要彻底关闭收音，请点「关闭麦克风」并核对界面。普通插话由 GPT-Live 自己判断。

任务管理使用独立的处理队列。只接受有本地人声依据、带唯一标识的完整用户轮次。模型回答、未结束的转写、重复事件和委派通知不能批准任务。执行任务前会检查目标、轮次、时效及确认身份。语音确认需要在提示结束后重新开口，播放中说出的确认不会直接提交。任务服务即使在查状态或等待执行回执，双向音频仍会继续。任务短标题、可选进展摘要、待确认内容短预览和提交结果经基本过滤后作为播报文本返回同一条语音会话，模型可能改述。

### 本机语音

在本地模式开启「智能插话」，Mac 会使用 [SenseVoice](https://github.com/FunAudioLLM/SenseVoice) 和 [BGE-small-zh-v1.5](https://huggingface.co/BAAI/bge-small-zh-v1.5) 的[量化模型](https://huggingface.co/Xenova/bge-small-zh-v1.5/tree/main/onnx)，边播放边估计是否应继续、暂停、切换或延后回答。应用只包含模型与从[合成样本](Training/turns.txt)中[拟合的参数](Training/fit.py)，不会用你的对话训练。播放和收音处理仍在 Mac 上进行。

可以试着说「记住二十七」，再问「有哪些任务在跑」，播到一半说「我更关心第一项」，最后问「刚才那个数字是多少」。一次唤醒中会保留问答上下文，下一次唤醒保留用来查任务的编号。

## 环境与构建

- Apple Silicon，macOS 14 或更高版本。已在 macOS 27 上检查。需 Swift 编译器、Clang、macOS SDK、Python 3 及 [uv](https://docs.astral.sh/uv/)。
- 安装 ChatGPT 桌面应用。使用随附 Codex CLI 的 ChatGPT 登录，且账号和工作区有可用订阅额度。当前从 `/Applications/ChatGPT.app` 定位内置 CLI。该接口是实验性的，客户端更新可能影响兼容性。
- 首次构建需联网获取 Python、运行库和本地关键词模型。模型与原生库按 [依赖清单](Resources/dependencies.json) 进行 SHA-256 校验。合成语音回归测试还需要 FFmpeg。
- 推荐预留 3 GiB 开发空间。发行应用随附本地模型和 Python 运行时，运行时不要求单独安装 Python 或 uv。

~~~sh
git clone https://github.com/SAMYJ1/OpenSpeaker.git
cd OpenSpeaker
./build.sh
./test.sh
open dist/OpenSpeaker.app
~~~

默认构建仅在本地临时签名，没有 Apple 公证。自定义输出位置可设置 `OPEN_SPEAKER_BUILD` 与 `OPEN_SPEAKER_DIST`。构建不会操控设备固件。

### 换到另一台 Apple 芯片 Mac

1. 先关闭麦克风。在窗口顶部选「迁移 → 导出语音设置」，将 JSON 文件和自己构建的完整应用拷贝到新 Mac。
2. 新 Mac 需要单独登录 ChatGPT 和需要的任务客户端。打开应用，选择「迁移 → 导入语音设置」，核对预览再导入。该操作不会自动开启监听。
3. 文件只含唤醒词、声音、对话模式、追问和监听时间、提示音、应用增益、本机智能插话开关。任务权限、进展播报、Dot 入口、Agent 程序、账户、对话、任务编号和配对身份都留在各自的 Mac。新机器首次监听前请核对这些设置。
4. 保持原 Mac 停听，连接 USB 音箱并试一次问答和一次只读任务查询。只有同一台 Mac 上可见的任务会列出。在途任务仍由原客户端负责，先等其完成再退出。局域网实验接收端不随导入启动。

### 测试

~~~sh
./test.sh --speech
~~~

默认测试和 `--speech` 不开麦、不连语音服务、不提交任务。后者还检查唤醒、原生小爱让路、结束口令、8 条任务语句和 45 组本机模式的回声及插话场景。文本分类回归属于开发测试，不能转换为真人远场识别率。

下列命令均使用合成输入和现有 ChatGPT 订阅额度。任务列表是虚构的。只有最后一项接触 USB 音箱的物理输出，该测试沿用生产播放缓冲和回调，双重置零，不打开输入设备。不会调整系统默认设备和音量。

~~~sh
./test.sh --subscription          # 两轮实时语音
./test.sh --conversation          # 原生全双工，交谈中插入任务查询
./test.sh --local-conversation    # 本机语音和订阅文字问答
./test.sh --early-stop            # 语音中途换话题
./test.sh --usb-silent            # 真实 USB 输出，强制静音
~~~

## 数据流和费用

~~~text
USB 音箱 ⇄ 本地唤醒与回声消除
           ├─ GPT-Live ⇄ 唤醒后双向音频 ⇄ 完整用户转写
           └─ 本机语音 ⇄ 本地识别与播放 ⇄ 文字问答
                                         ↓
                         核对与确认 → Codex 或 ACP 任务
~~~

- 唤醒前不建立实时通话，麦克风录音不主动写入文件。清空窗口只清除字幕，已提交的内容仍可能保存在原服务的历史中。过滤不会覆盖所有敏感信息。不要口述密码或机密。
- ChatGPT 连接只使用订阅登录，额度不可核验、已遇限或可见额度窗口使用率达到 95% 时会停止相关操作。参见 [Codex 用量](https://learn.chatgpt.com/docs/pricing)。此保护不能代替账户端消费设置。第三方 Agent 的额度另行计算。
- 需要立即停止时点「结束对话」或「关闭麦克风」。实体禁麦键是否同时阻断 USB 输入，需要在具体硬件上单独验证。拔线不会切换到 Mac 内置麦克风。

## 模块和扩展

| 文件 | 作用 |
| --- | --- |
| [Studio.swift](Sources/Studio.swift) | 原生界面、权限、时长和子进程生命周期 |
| [terminal.py](Sources/terminal.py) · [XiaoAIUSB.m](Sources/XiaoAIUSB.m) | 可替换终端接口和首个 USB 设备适配器 |
| [Voice.c](Sources/Voice.c) · [wakeword.py](Sources/wakeword.py) | 本地关键词、人声检测与中英文发音词表 |
| [朗读清理](Sources/narration.py) · [任务索引](Sources/references.py) | 筛选可播报消息，跨会话找回上一次任务编号 |
| [语义模型](Sources/semantic.py) · [插话处理](Sources/overlap.py) | 按正在形成的语义判断是否停播，等待完整问题再提交 |
| [原生会话与任务队列](Sources/live_tasks.py) | GPT-Live 持续传输、用户轮次校验与任务回执 |
| [服务配置](Sources/Connections.swift) · [ACP](Sources/agents.py) · [Dot](Sources/handoff.py) | 选择任务执行者和通话入口 |
| [语音设置](Sources/VoiceProfile.swift) | 跨 Mac 迁移唤醒词和声音偏好，校验可导入的字段和取值范围 |
| [局域网](Sources/paired.py) · [ARM 终端](Edge/README.md) | 双向认证、边缘唤醒和媒体帧 |
| [通话回声](Sources/echo.py) | 分析正在播放的音频和麦克风信号，识别用户插话 |
| [任务管理](Sources/tasks.py) · [活动判断](Sources/activity.py) | 列表、状态核验、单次确认、同轮追加及跨进程排队 |
| [语音路由](Sources/router.py) · [指令识别](Sources/task_intent.py) | 本地中文识别、任务口令和短答播报 |
| [任务面板](Sources/TaskPanel.swift) · [后台进程](Sources/hub.py) | 任务运行与监听开关分离 |
| [bridge.py](Sources/bridge.py) | 会话状态、待机、追问计时、音频门控 |
| [本地合成](Sources/local_voice.py) · [订阅文字问答](Sources/text_chat.py) | 选择 MeloTTS 时的本机输出和连续问答 |
| [session.py](Sources/session.py) | 订阅校验、临时线程、WebRTC 语音 |
| [Tests](Tests) | 离线测试和需显式启用的在线合成对话测试 |

接入其他设备时实现 `Terminal`，提供 16 kHz 单声道 PCM16 输入和 48 kHz 单声道 PCM16 播放，并补充设备选择、断开和隐私测试。实验性局域网通道单独运行，图形控制台仍以 USB 为输入。

## 依赖和报告问题

音频推理使用 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)、[Silero VAD](https://github.com/snakers4/silero-vad)、[SenseVoice](https://github.com/FunAudioLLM/SenseVoice) 和 [ONNX Runtime](https://github.com/microsoft/onnxruntime)。本机语音使用 [MeloTTS](https://github.com/myshell-ai/MeloTTS) 的 [sherpa-onnx 双语模型](https://k2-fsa.github.io/sherpa/onnx/tts/pretrained_models/vits.html)。模型许可随本地构建的应用分发。英文词表覆盖和多音字发音有限。回声消除使用 [pywebrtc-audio](https://pypi.org/project/pywebrtc-audio/)。语音传输使用 [aiortc](https://github.com/aiortc/aiortc) 与 [PyAV](https://github.com/PyAV-Org/PyAV)。中文发音使用 [pypinyin](https://github.com/mozillazg/python-pinyin)。运行时依赖版本见 [requirements.txt](Resources/requirements.txt)。第三方依赖及模型适用各自使用条款，仓库不包含厂商固件、音频录音或预编译模型。

反馈时提供系统版本、客户端版本、音箱型号和错误现象即可。请勿上传账号文件、密钥、设备序列号、私人语音或未脱敏的诊断日志。
