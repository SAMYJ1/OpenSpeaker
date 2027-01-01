# OH2P 1.62.2 音频状态检查

这个独立工具解决两个问题。Mac 可以用已校验的原厂备份复核已知音频配置。若将来具备授权的 OH2P 本机执行环境，ARM 版可以做一次受限的状态查询。工具没有安装流程、录音、按键监听、局域网监听或写入设备配置的功能。它不随 [轻量终端](../Compact/README.md) 打包，也不会启动 [共享音频库](../Shared/README.md)。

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

## 核实范围

已在 Mac 上比对原机备份的音频文件。在无网络、无 USB 的 ARMv7 虚拟机里，用合成状态和测试服务验证解析、拒绝意外版本以及隐私过滤。未在原机 1.62.2 上实际调用这些服务。请勿把运行文件、原厂文件、备份或个人状态提交到代码仓库。

相关资料包括 [ubus 的方法结构](https://github.com/openwrt/ubus/blob/master/libubus.h)、[ALSA PCM 共享和软音量](https://www.alsa-project.org/alsa-doc/alsa-lib/pcm_plugins.html) 和 [Linux 输入事件](https://docs.kernel.org/input/event-codes.html)。[公开 OH2P MIoT 规格](https://miot-spec.org/miot-spec-v2/instance?type=urn:miot-spec-v2:device:speaker:0000A015:xiaomi-oh2p:2) 中的麦克风静音、扬声器静音、音量是不同的属性。属性定义不保证本地网络直连、更新延迟或原始语音访问。
