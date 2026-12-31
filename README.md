# OpenSpeaker · 开放音箱

A macOS voice bridge for smart speakers. Local wake words, a USB audio adapter, and two-way voice sessions through a ChatGPT-signed-in Codex client.

让现有音箱成为语音问答入口。第一版支持在 Apple 芯片 Mac 上，通过 USB 连接 Xiaomi 智能音箱 Pro（OH2P）。音箱保留原厂系统，唤醒词检测运行在 Mac。项目独立开发，与小米、OpenAI 及其他音箱厂商无隶属关系。

**当前状态**　0.1.0 实验版。已验证双唤醒词、USB 音频、订阅语音和上下文追问。仅提供语音问答，不开放终端操作、文件修改、智能家居控制或已有开发任务管理。其他音箱需要增加并验证适配器。

## 使用体验

1. 用能传数据的 USB-C 线连接 OH2P，音箱照常接电。确认系统声音设置里同时出现它的输入和输出。
2. 启动 OpenSpeaker。选择「连续对话」，点「开始监听」，按系统提示授权麦克风。
3. 显示「等待唤醒」后，说「小白小白」或「你好小白」。第一次连接需要几秒，等提示音或「请说话」再提问。
4. 试说「请记住数字二十七」。等音箱说完，听到下一轮准备就绪或看到「请说话」后，直接问「刚才的数字是多少？」
5. 说「结束对话」回到本地待机。要完全停止收音，使用「关闭麦克风」或退出应用。

| 选项 | 行为 |
| --- | --- |
| 连续对话 | 默认 45 秒追问时间，可选 30、45、60 秒。从每次播报结束后重新计时。 |
| 每句唤醒 | 一次播报后关闭该会话，下次重新喊名字。不同会话不保证共享上文。 |
| 自动判断 | 单喊名字进入连续对话。如果名字后很快检测到指令，按单次问答处理。判定依赖人声检测和停顿，属于实验功能。 |
| 自定义称呼 | 停止监听后输入 1–4 个词，以顿号或逗号隔开。每个词支持 2–10 个汉字，或发音词典覆盖的英文单词。多音字、近音词及短词需试听。 |
| 监听时长 | 2、15 或 60 分钟。单次语音会话上限 3 分钟，一次监听累计语音会话达到约 5 分钟会停止。 |

## 环境与构建

- Apple Silicon，macOS 14 或更高版本。已在 macOS 27 上检查。需 Swift 编译器、Clang、macOS SDK、Python 3 及 [uv](https://docs.astral.sh/uv/)。
- 安装 ChatGPT 桌面应用。使用随附 Codex CLI 的 ChatGPT 登录，且账号和工作区有可用订阅额度。当前从 `/Applications/ChatGPT.app` 定位内置 CLI。该接口是实验性的，客户端更新可能影响兼容性。
- 首次构建需联网获取 Python、运行库和本地关键词模型。模型与原生库按 [依赖清单](Resources/dependencies.json) 进行 SHA-256 校验。测试语音样本由系统自带中文声音生成，需要安装 Tingting 和 FFmpeg。
- 推荐预留 1.5 GiB 开发空间。发行应用随附本地模型和 Python 运行时，运行时不要求单独安装 Python 或 uv。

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
./build.sh --test-asr
./test.sh --speech
~~~

以上使用本地合成样本，检查唤醒词、普通话、原生小爱和结束口令。可选的测试识别模型只用于复核合成问答，不打进发行应用。普通运行不需要它。

只有在同意消耗 ChatGPT 订阅额度后才运行以下命令。该测试使用合成语音进行两轮问答，并本地识别返回的音频，不开麦克风。

~~~sh
./test.sh --subscription
~~~

## 数据流和费用

~~~text
USB 音箱 ⇄ Core Audio ⇄ 本地关键词和人声检测
                              ↓ 唤醒后
                  Codex App Server · stdio
                              ↓ WebRTC
                       ChatGPT 语音会话
~~~

- 登录和额度检查通过后才开始监听。待机时本地识别唤醒词，未创建实时语音通话。唤醒后才提交语音。会话中本地检测到的人声可能包括旁人和电视，请在合适的环境使用。
- 本应用不主动将麦克风音频保存到磁盘。字幕保留在窗口内，可清空。远端数据处理受账号、服务及工作区设置约束。清空窗口不会删除服务端数据。语音识别依赖网络。
- 本程序只使用 ChatGPT 登录，不提供 API Key 输入，也不将 API Key 环境变量传给 Codex。额度不可核验、已遇限或可见额度窗口使用率达到 95% 时保护性停止。**这不是免费或零费用保证**。订阅语音会消耗额度，账号自身的额外额度和计费设置由使用者管理。详见 [Codex 用量说明](https://learn.chatgpt.com/docs/pricing)。
- 每次通话使用独立临时线程和只读工作目录。程序使用 WebRTC 传递音频，不向局域网开放远程执行服务。客户端不会自动批准工具请求。使用自定义模型服务或端点的配置将被拒绝。
- 当前版本按轮次收放音。播放期间暂停上行，以减少回声误触发。回答时要立即停止请点界面上的「结束对话」或「关闭麦克风」。本地检测到「小爱同学」时会让出当前会话，但尚未实现固件级的双助手协调。
- 应用直接绑定匹配的一对 USB 音频端点，不调整系统默认输入、输出或系统音量。断开音箱即停止，不改用 Mac 麦克风。原厂实体禁麦键能否阻断 USB 输入需要按设备实测，停止监听请使用应用开关。

## 模块和扩展

| 文件 | 作用 |
| --- | --- |
| [Studio.swift](Sources/Studio.swift) | 原生界面、权限、时长和子进程生命周期 |
| [terminal.py](Sources/terminal.py) · [XiaoAIUSB.m](Sources/XiaoAIUSB.m) | 可替换终端接口和首个 USB 设备适配器 |
| [Voice.c](Sources/Voice.c) · [wakeword.py](Sources/wakeword.py) | 本地关键词、人声检测与中英文发音词表 |
| [bridge.py](Sources/bridge.py) | 会话状态、待机、追问计时、音频门控 |
| [session.py](Sources/session.py) | 订阅校验、临时线程、WebRTC 语音 |
| [Tests](Tests) | 离线测试和需显式启用的在线合成对话测试 |

接入其他设备时实现 `Terminal`，提供 16 kHz 单声道 PCM16 输入和 48 kHz 单声道 PCM16 播放，并补充设备选择、断开和隐私测试。后续可把终端与主机之间的传输替换为经过认证的局域网通道。现版本仍需 USB 连接。

## 依赖和报告问题

音频推理使用 [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)、[Silero VAD](https://github.com/snakers4/silero-vad) 和 [ONNX Runtime](https://github.com/microsoft/onnxruntime)。语音传输使用 [aiortc](https://github.com/aiortc/aiortc) 与 [PyAV](https://github.com/PyAV-Org/PyAV)。中文发音使用 [pypinyin](https://github.com/mozillazg/python-pinyin)。运行时依赖版本见 [requirements.txt](Resources/requirements.txt)。第三方依赖及模型适用各自使用条款，仓库不包含厂商固件、音频录音或预编译模型。

反馈时提供系统版本、客户端版本、音箱型号和错误现象即可。请勿上传账号文件、密钥、设备序列号、私人语音或未脱敏的诊断日志。
