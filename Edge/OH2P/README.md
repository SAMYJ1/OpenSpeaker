# OH2P 1.62.2 音频状态检查

默认工具在 Mac 上核对已有备份，在获授权的 ARM Linux 环境中读取单次状态。另有[限时诊断构建](#限时状态诊断)，可在隔离实验中向配对的 Mac 发送状态变化。两种构建均不打开音频通道，不改设备配置，也不包含安装流程。

**快照始终返回 `capture_allowed=false`。** 能看到禁麦可以用来停听，没有看到禁麦不代表可以开麦。能观察到小爱活动可以用来让路，没看到这些活动不能判定原生会话已结束。

## 在 Mac 上离线复核

使用 Go 1.23 或更新版本，以及可信的 squashfs-tools。以下命令在本目录执行。构建不下载模型，不连接音箱。

~~~sh
go test -race ./...
go vet ./...
go build -trimpath -buildvcs=false -o /tmp/oh2p-inspect-mac .
/tmp/oh2p-inspect-mac --check-system0 "$LOCAL_SYSTEM0" "$EXPECTED_SHA256"
~~~

传入已验证的 40 MiB `system0` 常规文件和备份清单中对应的完整 SHA-256。请勿传入压缩包、磁盘设备或未经验证的镜像。程序从 PATH 选择绝对路径的 `unsquashfs`，以 `-cat` 读取限定的系统文件，不挂载、执行或导出厂商程序。它检查版本、架构、13 个已分析音频相关文件的指纹，并在结束时复核原文件校验值。相符时报告该版本的已知通道定义。它不能推断其他固件的布局，也不判断当前启动槽位。

### 零售系统能否直接通过 USB 运行工具

Mac 端会额外核对三份已知 USB 启动脚本。音频文件匹配与 USB 配置匹配分开报告。只有脚本和发行版本一致时，`usb_boot_profile.normal_startup` 和 `usb_service_restart` 才会显示 `uac2_audio_only`，缺失或不同则显示 `unknown`。离线检查不枚举实机，`live_enumerated` 与 `program_channel_verified` 始终为假。

在已核验的 OH2P 1.62.2 零售备份中，启动服务名称包含 adbd，镜像中也有对应程序。但正常启动路径按 release 标记选择 UAC2 音频功能。音频专用分支会输出一条同时提到 ADB 的通用成功消息，因此不能从文件名或日志推断调试接口已启用。USB 音频控制、USB 收放音和获授权的系统进程执行是不同的能力。可参考 [Linux USB gadget 配置说明](https://docs.kernel.org/usb/gadget_configfs.html) 与 [UAC2 功能文档](https://docs.kernel.org/usb/gadget-testing.html#uac2-function)。

ARM 快照程序需要正在运行的 Linux、原厂音频服务和本机消息总线。启动阶段的 USB 维护连接无法单独提供这些运行时状态。此工具不启用调试、不改启动选择、不传送或安装程序。只为尝试本工具而切换系统没有已验证的收益。

| 项目 | 1.62.2 静态依据 | 在运行中的含义 |
| --- | --- | --- |
| 禁麦 | `/etc/init.d/pns` 的 `mic_get` 查看 `/tmp/mipns/mute`。`microphone.status` 也使用这条路径 | 标记存在或 `info.status=1` 表示禁麦。会优先按禁止处理。标记缺失与 `status=0` 同时成立也只有软件报告打开的含义。 |
| 小爱接管 | 前端在唤醒和进入收音时创建或重写 `/tmp/mipns/player_wakeup`。`wakeup.sh` 配合播放器和灯效 | 文件可能一直存在。没有发现覆盖听、思考、播报和多轮追问的可靠空闲查询。 |
| 播报 | `mediaplayer.player_get_context` 的嵌套 `info` 中可出现 `is_tts=1`。闹钟有独立的 `is_alarm` | 播报只作为忙碌提示。该字段有条件地出现。缺失时保持未知。 |
| 音量 | `player_get_context` 的 `info.volume` 是播放器百分比，`get_media_volume` 的 `volume` 是映射后的刻度。`mysoftvol` 为媒体软音量，`notifyvol` 为提示音 | 解读实际输出优先核对当前左右声道控制值。音量表、临时压低和夜间设置会影响两种刻度的关系。 |
| 通道 | `/etc/asound.conf`、`mipns-xiaomi` 的录音及 VPM 初始化和 `/usr/share/mipns/vpm/json_segment/flexkws.json5` 一致 | `mico_record` 经 `Capture` 和 `dsnoop` 使用 `hw:0,3`，48 kHz、S32_LE、4 通道。0、1、2 为麦克风组，3 是播放参考。具体物理位置未确认。 |

## ARM 实验工具

~~~sh
CGO_ENABLED=0 GOOS=linux GOARCH=arm GOARM=7 go build -trimpath -buildvcs=false -ldflags='-s -w -buildid=' -o /tmp/oh2p-snapshot-armv7 .
~~~

只在已授权的目标系统本机使用。无参数不查询。Linux ARM 版先核对 OH2P、1.62.2、发行标记、目标架构和文件指纹。检测到其他版本或资料不完整时，查询前退出。此检查不替代启动槽位、运行时覆盖设置和硬件信号验证。

- `--local-snapshot` 查看限定的标记和四个只读接口。没有麦克风采样或任务控制。命令参数固定，分别是 `microphone status`、`led status`、`mediaplayer get_media_volume` 和 ALSA `cget name=mysoftvol`。
- `--local-snapshot-with-context` 额外查询一次 `mediaplayer player_get_context`。原厂播放器本身可能记录上下文，包含媒体标题等信息。因此默认跳过这一项。检查工具只提取百分比、播报和闹钟标志。两种模式都不能承诺原厂后台进程完全不记日志。
- 对 `info` 中嵌套的 JSON 再解码，拒绝缺失、非法类型、重复字段和越界值。不同来源冲突时优先停听，`unknown` 表示信息不足。已知灯效 7 提示禁麦，1、2、3、9、11、41 提示语音活动或转换。保存的灯效与当前灯效都可能有延迟，不能独立作为开麦依据。
- 快照是多次串行采样，`read_window_ms` 是查询跨度。它不具备原子性或固定实时延迟，禁止把它作为共享音频库的正向授权。后续可用按键边沿、目录变动、服务重启或采集异常来撤销授权。要恢复还需新鲜、独立、经实测的状态和一次新的明确启用。

## 独立 USB 启动记录（RC2 实验）

[USB 工作原理和查看器](usb/README.md)支持在网络建立前区分故障阶段。仅变更 1.62.2 离线副本中一个已知 USB 脚本，旧版核验器仍拒绝该变动。新卷核验要求匹配指定的原始脚本、固定变更后摘要和新增记录器的独立指纹。RC1 保留原有检查。Mac 接收器区分 TCP 到达、TLS 完成和设备认证，统计不包含对端地址。当前零售系统不提供这个 USB 日志接口。

## 限时状态诊断

普通构建只保留上述快照入口。带 `oh2p_trial` 标签的独立程序仅支持限时状态观察。用同一标签构建 [Transport](../Transport) 时，`--status-once` 进入同一段诊断代码，其他正常音频命令行入口沿用已有协议。合并构建让两个模式共用 TLS 等依赖。一次进程只运行一种模式。默认构建不受影响。

### 运行边界

1. [实验服务声明](trial_service)只声明一次固定的状态检查。不启动唤醒程序或音频库，不常驻重试。无配对基础包没有配对身份和授权文件。无授权时入口直接返回，手动调用诊断程序也不会查询或联网。仓库不提供向音箱安装此服务的工具。
2. 运行时必须同时确认 ARM、OH2P 1.62.2、发行配置、13 项文件指纹、明确的第 0 组系统名称、有效的本地短期授权和配对双方身份。支持明确系统名或多来源核实的数字 MTD 根设备。真实内核的启动参数仍待验证，无法确认和相互矛盾的提示均会让诊断退出。身份验证用 [TLS 1.3](https://pkg.go.dev/crypto/tls)，双方核对配对证书，协议为 `openspeaker-status/1`。存续时间依赖双方时钟。
3. 音箱端只向指定私网 IPv4 发起一次连接，等候一个固定的就绪字节。没有远程命令、文件传输、录音或远程开麦功能。接收端在设备断开、超时、字段异常或缺少结束记录时拒绝完整报告。每个接收进程最多接受一次已配对会话。授权最久 15 分钟，不提供跨重启的单次使用保证。
4. 观察窗口最多 90 秒。麦克风、灯效约每 500 毫秒查询一次，媒体及软音量约每两秒一次。查询不重叠。同时用 [inotify](https://man7.org/linux/man-pages/man7/inotify.7.html) 观察禁麦标记和原生唤醒文件的写入等变化，不发送文件名和内容。连续观察跳过播放器上下文，播报和闹钟字段保留为未知。没有读取原始按键事件。
5. [Mac 接收端](receive_trial.py)需要 Python 3.11 或更新版本。默认绑定回环，只在明确给出 `--accept-one` 和配对目录时启动。可选输出文件采用独占创建，拒绝覆盖现有记录。接收端最多接受 640 条记录。只允许固定事件名和有限数值、布尔字段，不含音频、文字转写、媒体标题或设备标识。原厂程序仍可能自行写日志。
6. 活动消失后连续四秒的中性采样只记为观察区间。状态缺失、采样间隔超出一秒、禁麦未解除、标记变化或再次唤醒都会打断观察。带事件的短暂禁麦即使未命中定时采样也会单独记录。`idle_proven`、`raw_mute_proven` 和 `capture_allowed` 始终为假。要判断小爱释放、原始通道静音和正确的恢复时机，仍需实机证据。

### 只给一次状态观察使用的临时配对

在仓库根目录使用 Python 3.11 或更新版本及项目已有的 `cryptography` 依赖。以下自检会临时创建两端身份，核对用途、证书期限、对方证书和本地文件权限，随后删除临时目录。它不会打开网络套接字，也不会连接音箱。

~~~sh
python3 -B -m Edge.OH2P.pair_trial --self-test
python3 -B -m unittest -v Edge.OH2P.test_pair_trial Edge.OH2P.test_session_volume
~~~

[限时配对工具](pair_trial.py)与常规语音配对使用独立的新身份。状态观察模式下，两端证书、临时签发证书和本地许可共用 900 秒有效期。每次重开都会产生新的身份。接收端只收一轮状态，不保存音频或调用模型。普通语音的 90 天配对策略保持不变。

- 只有显式选择 `--accept-one` 并通过 `--bind` 给出本机具体私网 IPv4，才会启动接收器。默认端口为 48527。不会自动选择网卡、绑定全部地址、开通公网服务或扫描设备。
- 创建接收器后才提示设备端临时目录。设备侧只需自己的五个文件，主机私钥始终应留在 Mac。密钥用临时目录和受限权限保存，正常结束、取消和超时会清理本机临时目录。强制终止或系统崩溃可能留下文件，已交给其他环境的副本不会被自动移除。到期后需要重新配对。
- 为给握手与 90 秒观察预留时间，Mac 会在有效期还剩 110 秒时停止接受新一轮。主机同时检查系统时间和单调时钟。设备侧还会核对系统时间、文件指纹和槽位。设备时钟异常、网络尚未就绪或状态来源不可信时，不能据此认为 Wi-Fi 芯片不兼容。
- 创建临时材料不等于把文件送到了设备。基础离线样本的授权目录是空的。配对工具没有通过 USB 写入、安装、启动、改变权限或更改槽位的功能。只有另行获准的受信实验环境可以在运行时提供设备端材料。不要公开或长期存放临时身份。
- 受限虚拟网络测试使用 ARM 测试进程、模拟时钟和状态服务，验证身份配对、断开与失效处理。只有底层状态程序在真实音箱完成验证后，才能判断物理按键与小爱会话状态。原厂内核配置、启动校验和硬件故障回退仍未确认。

### 限时副本和冷启动

[临时卷支持](session_volume.py)面向本地授权实验。无配对的诊断基础包可以长期保存。演练时在临时目录内验证两份独立指定哈希的常规文件，分别是原厂第 0 组备份和相同版本的未配对诊断包。核对其中的原厂条目、诊断程序指纹、固定启动声明和预留空间。程序只接受 128 KiB 普通 XZ 状态样本，不领用麦克风，不包含固件写入或 USB 控制逻辑。

- `rehearsal` 使用只在本机存在的测试身份，完成打包和二次解包验证后立即删除，不监听网络。`receive_volume` 适用于明确指定私网地址的单次受控实验。它在创建接收器前生成只读卷，绑定成功后才交给本地回调。
- 仅将设备侧固定的五个文件置入临时副本。移除无实际内容的容量占位，配对过程不再改变任何原厂条目。RC2 基础卷已有的 USB 脚本变化单独核对。Mac 私钥不进入副本。副本与设备目录都包含敏感材料。不要共享、提交、备份或留在同步目录。取消或正常退出仅清理所属进程的临时目录，不能删除用户已另存的副本。
- 配对有效期从签发开始，打包时间也在这 15 分钟内。新一轮诊断启动前须剩余超过 110 秒。冷启动最多等待 180 秒，以单调时间限制等待。只观察系统自行校准的时钟，不主动修改时间。就绪检查要求状态目录存在，本机有与接收端同子网的有效私网 IPv4。连续两次满足条件后重新检查授权和系统身份，仅发起一次连接。无法校时、无网络、过期或被取消均不会启用录音。
- 启动槽位可由明确的第 0 组系统名确认。若内核只给出数字 MTD 根设备，同时要求内核的 [MTD 分区信息](https://github.com/gregkh/linux/blob/v4.9.61/Documentation/ABI/testing/sysfs-class-mtd)、分区表和[挂载信息](https://man7.org/linux/man-pages/man5/proc_pid_mountinfo.5.html)一致，确认相同的 40 MiB 只读 system0。没有固定分区号。缺资料、名称冲突、设备号不一致或存在无法解释的槽位提示时均拒绝。没有声称覆盖该型号全部启动参数。
- 在隔离的上游 ARM64 Linux 4.9.61 虚拟机中，直接运行包内静态 ARM 程序测试延迟校时、缺时钟和无效启动条件。厂商文件只作只读数据。另用同源测试进程和模拟服务检查状态时序。实验没有验证原厂签名、实际启动或故障回退。临时卷不是小米官方更新包。

### 无硬件构建与复核

在本目录执行。下列操作只做单元测试和交叉编译，不安装软件到音箱、不开麦、不启动接收端。输出使用新建的本地临时目录。

~~~sh
out=$(mktemp -d)
go test -race -tags oh2p_trial ./...
go vet -tags oh2p_trial ./...
python3 -B -m unittest -v test_receiver
(cd ../Compact && python3 -B -m unittest -v test_check_lab)
(cd ../Transport && go test -race -tags oh2p_trial ./...)
CGO_ENABLED=0 GOOS=linux GOARCH=arm GOARM=7 go build -tags oh2p_trial \
  -trimpath -buildvcs=false -ldflags='-s -w -buildid=' -o "$out/audio-trial" .
(cd ../Transport && CGO_ENABLED=0 GOOS=linux GOARCH=arm GOARM=7 go build \
  -tags oh2p_trial -trimpath -buildvcs=false -ldflags='-s -w -buildid=' -o "$out/edge" .)
~~~

只读复核已持有的私有样本可使用 [文件树比对工具](../Compact/check_lab.py)。需可信的 `unsquashfs` 和两份文件各自的已知校验值。传入完整原始备份和单独的压缩文件系统，均须为本地常规文件，不接受设备或 ZIP。工具在临时目录比对全部条目，检查新增目录、服务声明、链接、权限和配置占位，计算候选文件长度和原系统末尾非填充字节的重叠量。不挂载或执行镜像内的程序。校验值用于确认输入文件一致，不能验证厂商签名。

~~~sh
python3 -B ../Compact/check_lab.py --base "$LOCAL_SYSTEM0" \
  --base-sha256 "$EXPECTED_SHA256" --candidate "$LOCAL_SQUASHFS" \
  --candidate-sha256 "$EXPECTED_CANDIDATE_SHA256" --plain-128
~~~

`--plain-128` 用于新的 128 KiB 普通 XZ 样本。它要求 128 KiB 数据块、128 KiB 数据字典、仅 LZMA2 的单块 XZ 流和 CRC32。原有的 256 KiB 或使用额外过滤器的归档不能通过这项检查。若仅需核对旧样本的文件树，可省略该选项。通过检查不能证明原厂引导接受改动。

## 核实范围

已在 Mac 上比对原机备份。在隔离 ARMv7 虚拟机里只读挂载实验文件系统，核对原厂指纹并直接检查未配对时的退出行为。另用同源采集代码、模拟服务和受限的本机网络，验证 90 秒限时传输、两次采样之间的短禁麦、重复唤醒、服务异常和断连。未启动原厂系统，未在真实 1.62.2 上调用音频服务。请勿把运行文件、原厂文件、备份或个人状态提交到代码仓库。

相关资料包括 [ubus 的方法结构](https://github.com/openwrt/ubus/blob/master/libubus.h)、[ALSA PCM 共享和软音量](https://www.alsa-project.org/alsa-doc/alsa-lib/pcm_plugins.html) 和 [Linux 输入事件](https://docs.kernel.org/input/event-codes.html)。[公开 OH2P MIoT 规格](https://miot-spec.org/miot-spec-v2/instance?type=urn:miot-spec-v2:device:speaker:0000A015:xiaomi-oh2p:2) 中的麦克风静音、扬声器静音、音量是不同的属性。属性定义不保证本地网络直连、更新延迟或原始语音访问。
