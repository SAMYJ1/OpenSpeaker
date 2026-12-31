# OpenSpeaker · 开放音箱

A macOS voice bridge for smart speakers. Local wake words, a USB audio adapter, and two-way voice sessions through a ChatGPT-signed-in Codex client.

让现有音箱成为语音问答入口。第一版支持在 Apple 芯片 Mac 上，通过 USB 连接 Xiaomi 智能音箱 Pro（OH2P）。音箱保留原厂系统，唤醒词检测运行在 Mac。项目独立开发，与小米、OpenAI 及其他音箱厂商无隶属关系。

**0.2.0 · 任务与对话**　用语音列出本机正在执行的 Codex 任务，听取最近进展，创建独立任务或追加要求。普通问答沿用 ChatGPT 登录的 Codex 实时语音。任务口令先在本地识别。首个适配器为 OH2P 原厂 USB 音频，其他音箱仍需适配。

## 先试这几句话

1. 给音箱正常供电，用 USB-C 数据线接入 Mac。系统声音设置里要同时有音箱的输入和输出。
2. 打开 OpenSpeaker。右侧「刷新」只读查看当前账号在这台 Mac 上的任务，无需开麦。
3. 勾选「识别任务口令」，选择「连续对话」，点击「开始监听」并允许麦克风。身边有人时可关闭「读出进展摘要」，音箱仍会读出任务短标题和状态。
4. 看到「等待唤醒」后说「小白小白」或「你好小白」。听到提示后提问。等播报结束、窗口显示「请说话」再追问。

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

先只说「新建任务」或「给第一个任务追加要求」也可以，助手会再问一句内容。语音复述会截短，完整草稿请在面板核对。序号与最近一次引用的有效期是 150 秒，提交确认有效期是 55 秒，语音窗口结束也会撤销尚未确认的语音草稿。出现待确认提示时，请明确说「确认创建」或「确认追加」。不自动重试状态不明的提交。

### 能做什么，不能做什么

- **本应用创建的任务** 使用独立的 Codex App Server 进程，采用临时语音会话之外的持久线程。默认工作目录是本机应用支持目录下的 OpenSpeaker/Tasks。新任务限定为只读的问答、规划和写作，禁用电脑操控、联网工具、插件及文件修改。声音不能批准提升权限。退出整个应用可能打断该进程中的工作。
- **同一执行进程的运行中任务** 使用 [Codex App Server](https://developers.openai.com/codex/app-server/) 的 `turn/steer`，提交时绑定线程与当前轮次。若任务停止、变更轮次或无法复核，就拒绝提交。
- **其他客户端持有的任务** 通过当前 ChatGPT 账号可见的本机任务目录和本机进程打开的 Codex 会话记录进行交叉判断。仅在可核对运行状态时提供排队补充。使用 [Codex 队列](https://learn.chatgpt.com/docs/cli/reference#codex-queue) 的 App Server 接口。排队不代表已经执行，实际处理时间和权限由原客户端决定。不自动接管正在运行的其他桌面线程。
- **进度证据** 只在本机读取任务开始、结束、公开进度与完成记录。其他进程的运行状态属于推断，崩溃、挂起、版本或存储格式变化都可能造成漏报。仅列本机可见的主任务，不含云端、其他主机或隐藏子任务。任务名和摘要有基础脱敏，不能保证隐藏所有敏感内容。
- **兼容模式** 关闭「识别任务口令」即可使用原有直接语音问答模式。任务模式下的普通问答要先经过本地断句，长句首答可能变慢。语音、任务和会话历史的生命周期彼此独立。
- **停止与隐私** 关闭麦克风后任务面板仍能刷新。退出应用才关闭任务服务。程序不会修改设备固件、默认音频设备或系统音量。要避免家庭中其他人触发命令，请关闭监听。唤醒词不验证声纹。

| 选项 | 行为 |
| --- | --- |
| 连续对话 | 默认 45 秒追问时间，可选 30、45、60 秒。从每次播报结束后重新计时。 |
| 每句唤醒 | 一次播报后关闭该会话，下次重新喊名字。不同会话不保证共享上文。 |
| 自动判断 | 单喊名字进入连续对话。如果名字后很快检测到指令，按单次问答处理。判定依赖人声检测和停顿，属于实验功能。 |
| 自定义称呼 | 停止监听后输入 1–4 个词，以顿号或逗号隔开。每个词支持 2–10 个汉字，或发音词典覆盖的英文单词。多音字、近音词及短词需试听。 |
| 监听时长 | 2、15 或 60 分钟。单次语音会话上限 3 分钟，一次监听累计语音会话达到约 5 分钟会停止。 |

## 环境与构建

- Apple Silicon，macOS 14 或更高版本。已在 macOS 27 上检查。任务模式另外使用 macOS 的普通话 Tingting 声音。需 Swift 编译器、Clang、macOS SDK、Python 3 及 [uv](https://docs.astral.sh/uv/)。
- 安装 ChatGPT 桌面应用。使用随附 Codex CLI 的 ChatGPT 登录，且账号和工作区有可用订阅额度。当前从 `/Applications/ChatGPT.app` 定位内置 CLI。该接口是实验性的，客户端更新可能影响兼容性。
- 首次构建需联网获取 Python、运行库和本地关键词模型。模型与原生库按 [依赖清单](Resources/dependencies.json) 进行 SHA-256 校验。合成语音回归测试还需要 FFmpeg。
- 推荐预留 2 GiB 开发空间。发行应用随附本地模型和 Python 运行时，运行时不要求单独安装 Python 或 uv。

~~~sh
git clone https://github.com/SAMYJ1/OpenSpeaker.git
cd OpenSpeaker
./build.sh
./test.sh
open dist/OpenSpeaker.app
~~~

默认构建仅在本地临时签名，没有 Apple 公证。自定义输出位置可设置 `OPEN_SPEAKER_BUILD` 与 `OPEN_SPEAKER_DIST`。构建不会操控设备固件。

### 测试

~~~sh
./test.sh --speech
~~~

以上使用本地合成样本检查唤醒、原生小爱让路、停止口令及 8 条任务语句。打包的 SenseVoice 负责本地命令识别，也可独立复核订阅语音测试返回的音频。离线测试不打开麦克风，也不向 Codex 提交任务。

只有在同意消耗 ChatGPT 订阅额度后才运行以下命令。该测试使用合成语音进行两轮问答，并本地识别返回的音频，不开麦克风。

~~~sh
./test.sh --subscription
~~~

## 数据流和费用

~~~text
USB 音箱 ⇄ Core Audio ⇄ 本地关键词与人声检测
                        ├─ 任务口令 → 本地识别 → 核对与确认 → 独立 Codex 任务服务
                        │                                    ↓
                        │                      macOS 本地合成短答
                        └─ 普通对话 → ChatGPT 登录的 Codex 实时语音
~~~

- 订阅校验通过后才能开始监听。未唤醒时不创建实时通话。任务管理模式下，唤醒后先由本地语音模型识别整句。任务查询在本机处理，确认创建和追加后向 Codex 提交文字。普通问答会向 ChatGPT 传送唤醒后的语音。本地识别存在误判，切勿口述密码或机密内容。
- 麦克风录音不主动写入文件。任务播报用系统语音在私有临时目录生成短音频，读取后清理。清空窗口只清除当前显示的字幕。新任务、追加内容及结果仍可能保存在 Codex 历史中。
- 只使用 ChatGPT 登录，不读取 API Key。额度不可核验、已遇限或可见额度窗口使用率达到 95% 时保护性停止相关操作。订阅语音与任务会使用账号额度，详见 [Codex 用量说明](https://learn.chatgpt.com/docs/pricing)。此保护不能代替账户端消费设置。
- 目前按轮次收放音，回答时暂停上行。需要立即停止时请点「结束对话」或「关闭麦克风」。原厂实体禁麦键能否阻断 USB 输入需单独验证。拔线不会切换到 Mac 内置麦克风。

## 模块和扩展

| 文件 | 作用 |
| --- | --- |
| [Studio.swift](Sources/Studio.swift) | 原生界面、权限、时长和子进程生命周期 |
| [terminal.py](Sources/terminal.py) · [XiaoAIUSB.m](Sources/XiaoAIUSB.m) | 可替换终端接口和首个 USB 设备适配器 |
| [Voice.c](Sources/Voice.c) · [wakeword.py](Sources/wakeword.py) | 本地关键词、人声检测与中英文发音词表 |
| [任务管理](Sources/tasks.py) · [活动判断](Sources/activity.py) | 列表、状态核验、单次确认、同轮追加及跨进程排队 |
| [语音路由](Sources/router.py) · [指令识别](Sources/task_intent.py) | 本地中文识别、任务口令和短答播报 |
| [任务面板](Sources/TaskPanel.swift) · [后台进程](Sources/hub.py) | 任务运行与监听开关分离 |
| [bridge.py](Sources/bridge.py) | 会话状态、待机、追问计时、音频门控 |
| [session.py](Sources/session.py) | 订阅校验、临时线程、WebRTC 语音 |
| [Tests](Tests) | 离线测试和需显式启用的在线合成对话测试 |

接入其他设备时实现 `Terminal`，提供 16 kHz 单声道 PCM16 输入和 48 kHz 单声道 PCM16 播放，并补充设备选择、断开和隐私测试。后续可把终端与主机之间的传输替换为经过认证的局域网通道。现版本仍需 USB 连接。

## 依赖和报告问题

音频推理使用 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)、[Silero VAD](https://github.com/snakers4/silero-vad)、[SenseVoice](https://github.com/FunAudioLLM/SenseVoice) 和 [ONNX Runtime](https://github.com/microsoft/onnxruntime)。语音传输使用 [aiortc](https://github.com/aiortc/aiortc) 与 [PyAV](https://github.com/PyAV-Org/PyAV)。中文发音使用 [pypinyin](https://github.com/mozillazg/python-pinyin)。运行时依赖版本见 [requirements.txt](Resources/requirements.txt)。第三方依赖及模型适用各自使用条款，仓库不包含厂商固件、音频录音或预编译模型。

反馈时提供系统版本、客户端版本、音箱型号和错误现象即可。请勿上传账号文件、密钥、设备序列号、私人语音或未脱敏的诊断日志。
