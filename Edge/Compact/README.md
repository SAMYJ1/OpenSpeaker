# ARMv7 轻量语音终端

本目录把一个麦克风的唤醒检测和双向音频传输编译为两个独立程序，加一份可换的词表。构建在 Mac 上完成。它使用设备原有的网络，不配置 Wi-Fi，不接管小米服务，也没有开机脚本。日常使用的 USB 应用不需要安装这些工具。

## 设备与主机怎么分工

- **待机**　终端在本地检测名字。模型可以同时使用一到四个自定义称呼，另外保留原生唤醒和结束口令。两次相隔较久的发音不应拼成一次唤醒。检测路径遇到连续 14 个空白帧时丢弃未完成的匹配。
- **唤醒**　检测到名字后清空声学状态，才用 TLS 1.3 连接已配对的 Mac。触发帧和更早的数据都不会上传。传输程序默认没有目标、没有身份，不会监听网络端口。
- **通话**　终端停用唤醒推理，收发音频。Mac 做回声消除、原生唤醒与结束口令检测、对话、插话、任务管理和语音合成。真实硬件上的禁麦、小爱接管和试验槽位确认仍须在终端本地生效。缺少这些信号时不能启用实际收音。
- **结束**　原生助手忙碌、禁麦、状态失效、主机关闭或链路断开时，终端关掉连接并通知本地适配器清空播放。失效后必须重新唤醒。详见[音频帧和配对接口](../README.md)。

这是一套在合成语音与模拟机上验证的用户态程序。[共享音频库](../Shared/README.md)已完成虚拟声卡验证。真实硬件的状态来源和音频路由尚待单独确认。要保持原生功能，还需验证共享音频通道、实体禁麦、系统负载和启动兼容性。请勿把终端包交给设备升级工具。

## 构建

从仓库根目录执行。先按[主项目说明](../../README.md)准备 Apple 芯片 Mac 的构建环境。这里沿用主项目的模型文件。额外需要 Go、Zig、Clang 和用于转换的 Python 依赖。已验证 Go 1.26.2、Zig 0.14.1、Python 3.13。依赖只装到构建目录。

~~~sh
./build.sh
export OPEN_SPEAKER_BUILD="${OPEN_SPEAKER_BUILD:-$PWD/build}"
B="$OPEN_SPEAKER_BUILD"
PY="$B/portable/cpython-3.13.14-macos-aarch64-none/bin/python3.13"
uv pip install --python "$PY" --target "$B/compilerPackages" -r Edge/Compact/requirements.txt
export PYTHONPATH="$PWD/Sources:$PWD/Tests:$B/compilerPackages:$B/offlinePackages"
"$PY" -B Edge/Compact/build.py --model "$B/assets/kws" --target armv7 --out "$B/compact-arm"
"$PY" -B Edge/Compact/build.py --model "$B/assets/kws" --target mac --out "$B/compact-mac"
~~~

构建需要新的输出目录。构建器检查输入模型的 SHA-256，逐一核对嵌入权重、最终文件清单与 ARM ELF 静态链接属性。两个目标的目录结构一致。

| 文件 | 用途 |
| --- | --- |
| `bin/edge` | 终端状态、16 kHz 单声道输入或 48 kHz 四通道格式转换、加密双向语音 |
| `bin/spot-lite` | 固定计算图、声学权重、特征提取与关键词搜索 |
| `kws/profile.bin` | 当前称呼的语音单元和必要解码向量，不含录音和配对密钥 |

### 改名

用 Mac 新生成一份配置，保留原文件。两端测试用的同一份二进制词表可独立替换，程序和模型不必重新编译。工具不会把设置发到任何音箱。当前也不会自动同步桌面应用内的 USB 唤醒词。

~~~sh
"$PY" -B Edge/Compact/wake_profile.py --model "$B/assets/kws" \
  --wake "星河星河、你好月亮" --out "$B/alternate-profile.bin"
~~~

沿用原项目的发音词典。每个别名必须能映射成 2 至 32 个已知语音单元。程序会拒绝与原生小爱或退出口令冲突的名字。不同发音、语速及声学环境需要分别验收。

## 复测

以下测试不会使用真实麦克风、扬声器或付费 API。Mac 的合成语音用作测试输入，需要 FFmpeg 和系统中的中文语音。网络回放只用本机回环和一次性配对身份。

~~~sh
(cd Edge/Transport && go vet ./... && go test -race ./...)
"$PY" -B Edge/Compact/check.py --model "$B/assets/kws" --bundle "$B/compact-mac"
"$PY" -B Edge/Tools/replay.py --compact "$B/compact-mac"
~~~

[离线体积核验程序](measure.py)还需要同一套 squashfs-tools 的 `mksquashfs` 和 `unsquashfs`。只使用自己设备上已经校验过的第 0 组系统备份及原始清单里的 SHA-256。程序只接受本地常规文件。请勿提交任何设备备份、配置或测试密钥。

~~~sh
"$PY" -B Edge/Compact/measure.py --base "$LOCAL_SYSTEM_COPY" \
  --sha256 "$VERIFIED_SYSTEM_SHA256" --bundle "$B/compact-arm"
~~~

在临时目录分别生成原厂对照组和加入组件的测试组，采用相同的 128 KiB 块、XZ 压缩和对齐方式。程序预留 16 KiB 不易压缩的模拟配置，严格解包，检查原有路径、类型、属主、权限、时间、链接目标、设备号和文件字节。输出 JSON 后清理临时副本，无需挂载或写入设备。容量以实际对齐后的长度计算。40 MiB 仅适用于本次核验的系统区，报告不能证明实机可启动。

### OH2P 压缩格式

体积核验默认使用 128 KiB 块和普通 XZ，不使用 ARM 或 ARM-Thumb 指令过滤器。上游 4.9.61 的[解码器开关](https://github.com/gregkh/linux/blob/v4.9.61/lib/xz/Kconfig#L24-L32)可分别配置。只检查能否挂载会错过部分文件不可读的情况。核验工具会检查压缩流并比对原始文件和元数据。更早使用额外过滤器测出的体积不能直接与新结果比较。

已有本地样本可按 [OH2P 离线复核说明](../OH2P/README.md)使用 `check_lab.py --plain-128`。此检查限定本项目的已知单块 XZ 格式。它不通用于所有 SquashFS 实现，不验证厂商签名。

## 模型和实现

- [compile_net.py](compile_net.py) 在 Mac 上固定单通道输入尺寸、处理常量、合并重复的激活运算并分配可重用的工作区。[neural.c](neural.c) 实现这套模型用到的算子，包括 ARM NEON 整数乘加。定点卷积、查表和不同平台的浮点舍入会造成数值差异。
- [wake_profile.py](wake_profile.py) 预计算词表需要的双单元解码上下文。[frontend.c](frontend.c) 和 [spot_lite.c](spot_lite.c) 处理流式特征和关键词匹配。端上没有 Python、ONNX Runtime、通用推理库、完整发音词典、语音转写或语音合成模型。
- 复用[项目模型清单](../../Resources/dependencies.json)中的 [k2-fsa 中英文关键词模型](https://k2-fsa.github.io/sherpa/onnx/kws/index.html)。模型转换仅适配该版本。仓库只提供源代码和构建方法。预训练权重和派生文件的使用与再分发条件请另行查验，参考[上游讨论](https://github.com/k2-fsa/sherpa-onnx/issues/3802)。

在体积核验命令中追加 `--shared /path/to/libopenspeaker-alsa.so` 可以把共享音频库一起计入。程序要求提供正常的 ARM 硬浮点动态库，只检查新增库的文件格式及体积，不加载或运行它。
