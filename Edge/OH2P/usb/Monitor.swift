import AppKit
import Foundation
import SwiftUI

struct Capture: Decodable, Identifiable {
  var id: String
  let title: String
  let packets: [[UInt8]]
  var timeline: Timeline? {
    var state = Timeline()
    guard !packets.isEmpty, packets.count <= 120 else { return nil }
    for frame in packets {
      guard let p = Report(frame), state.accept(p) else { return nil }
    }
    return state.fresh && state.complete ? state : nil
  }
  static func load(_ url: URL) throws -> [Capture] {
    let data = try Data(contentsOf: url)
    guard data.count < 512 * 1024 else { throw CocoaError(.fileReadCorruptFile) }
    return try JSONDecoder().decode([Capture].self, from: data)
  }
}

enum Mode: Int { case live, demo }

@MainActor
final class Monitor: ObservableObject {
  @Published var mode: Mode = .live
  @Published var sample = 0
  @Published var timeline = Timeline()
  @Published var status = 0
  @Published var copied = false
  @Published var paused = false
  let demos: [Capture]
  private let queue = DispatchQueue(label: "OpenSpeaker.bootUSB")
  private var epoch = 0
  private var lastAdvance = 0.0
  private var exposed = false
  private var inactiveReads = 0

  init() {
    if let url = Bundle.main.url(forResource: "DiagnosticsDemo", withExtension: "json"),
      let values = try? Capture.load(url)
    {
      demos = values.filter { $0.timeline != nil }
    } else {
      demos = []
    }
  }
  var showingDemo: Bool { mode == .demo }
  func select(_ newMode: Mode) {
    epoch += 1
    mode = newMode
    paused = false
    timeline = Timeline()
    lastAdvance = 0
    exposed = false
    inactiveReads = 0
    queue.async { osb_close() }
    if newMode == .demo {
      status = 64
      if demos.indices.contains(sample) { timeline = demos[sample].timeline ?? Timeline() }
    } else {
      status = -1
      poll(epoch)
    }
  }
  func pause() {
    if paused {
      select(.live)
      return
    }
    paused = true
    epoch += 1
    queue.async { osb_close() }
  }
  private func poll(_ ticket: Int) {
    guard epoch == ticket, mode == .live, !paused else { return }
    queue.async { [weak self] in
      var frame = [UInt8](repeating: 0, count: 64)
      let code = Int(osb_next(&frame))
      let data = frame
      DispatchQueue.main.async {
        guard let self, self.epoch == ticket else { return }
        self.consume(code, data)
        let delay = code == 64 ? 0.075 : code == 5 ? 0.12 : 1.2
        DispatchQueue.main.asyncAfter(deadline: .now() + delay) { [weak self] in self?.poll(ticket)
        }
      }
    }
  }
  func consume(_ code: Int, _ data: [UInt8]) {
    let now = ProcessInfo.processInfo.systemUptime
    if code == 64 {
      guard let page = Report(data) else {
        status = 8
        return
      }
      if [0, 1, 3, 4, 6, 7].contains(status) || inactiveReads >= 2 {
        timeline = Timeline()
        exposed = false
      }
      inactiveReads = 0
      let previous = timeline.second
      guard timeline.accept(page) else {
        status = 8
        return
      }
      if previous != page.second { lastAdvance = now }
      if now - lastAdvance > 3 {
        status = 5
        inactiveReads = 2
      } else {
        status = timeline.fresh ? 64 : 2
      }
      exposed = exposed || timeline.fresh
    } else {
      if code == 5 { inactiveReads += 1 }
      if code == 5 && inactiveReads == 1 && status == 64 { return }
      status = code
    }
  }
  var heading: String {
    if paused { return "已暂停读取" }
    if showingDemo { return demos.indices.contains(sample) ? demos[sample].title : "没有可用样本" }
    switch status {
    case 0: return "等待连接音箱"
    case 1: return "只检测到 USB 音频"
    case 2: return "正在确认新数据"
    case 3: return "检测到多个同型号设备"
    case 4: return "USB 接口布局不匹配"
    case 5: return "暂未收到新的启动记录"
    case 6: return "无法打开诊断接口"
    case 7: return "USB 诊断已断开"
    case 8: return "收到不完整或无效的记录"
    case 64:
      if !timeline.complete { return "正在收齐分段记录" }
      if timeline.complete && timeline.rows.count == 1 { return "USB 已就绪，等待状态服务" }
      if timeline.complete && timeline.rows.last?.code == 2 { return "状态服务已运行，等待主程序" }
      return timeline.diagnosis?.label ?? "已连接"
    default: return "正在检查 USB 接口"
    }
  }
  var subtitle: String {
    if paused { return "保留已显示的记录。继续时将重新核对接口。" }
    if !showingDemo && status != 64 {
      switch status {
      case 0: return "仅查找 OH2P。未连接时也可以用离线回放查看示例。"
      case 1: return "原厂系统和 RC1 都没有日志接口。诊断版回退到音频模式时也会显示此状态。"
      case 2: return "检测到专用接口。等设备时间推进后，再显示本轮记录。"
      case 3: return "为避免读错设备，已停止打开接口。"
      case 4: return "未找到预期的单向接口。未占用音频设备。"
      case 5: return "日志可能已到 6 分钟上限。无新数据不能用来判断 Wi-Fi 是否连通。"
      case 6: return "检查配件接入授权和其他查看器。不会强制接管或重置设备。"
      case 7: return "已停止读取。重新连接后将核对新设备与记录。"
      case 8: return "该帧未通过格式或校验检查，已忽略。"
      default: return "不使用网络、麦克风或系统调试终端。"
      }
    }
    if !timeline.complete { return "长记录会分成多页。收齐后才判断进度或中断原因。" }
    let key = timeline.diagnosis?.code
    let caption: String
    switch key {
    case 1: caption = "只看到 USB 准备记录。若持续没有 S99，检查启动服务是否被调度。"
    case 2: caption = "看到 S99 入口，尚未看到主程序进入。优先检查程序加载与进程启动。"
    case 94, 100, 101, 102, 105:
      caption = "正在交叉核对实际只读状态。单看挂载点或目录标志不能判断能否写入。"
    case 95, 96, 97, 98, 99, 103, 104:
      caption = "有效只读证据不足。请保留当前记录，不要调整挂载选项或关闭检查。"
    case 106, 107, 110, 111:
      caption = "还须完成分区、设备和版本核验。步骤 10 表示确认第 0 组。"
    case 108, 109:
      caption = "块设备类型或来源不满足分区身份条件。没有猜测设备编号。"
    case 134:
      caption = "音频工作程序、内置库或唤醒词表未通过核对，已停用新增音频。"
    case 135:
      caption = "组件核对通过。只有配对后在 Mac 手动开始，才会尝试共享收音。"
    case 136:
      caption = "受控连接已建立。请以 Mac 控制台显示的收音和禁麦状态为准。"
    case 137:
      caption = "会话中断，收发已撤销。请保留当前结果，不要重复断电。"
    case 138:
      caption = "本轮已结束。请在 Mac 确认实测结果，等待回切。"
    case 151:
      caption = "本次启动的系统升级脚本和夜间任务与家庭版一致。第 1 组仍保留原厂策略。"
    case 152:
      caption = "没有确认预期的更新策略。请勿把设备留在无人值守状态。"
    case 153:
      caption = "等待家庭版应用。无需输入口令，也无需按音箱按键。"
    case 154:
      caption = "音箱已与 Mac 自动连接。请用唤醒词直接对话。"
    case 139:
      caption = "本机等待中。先在 Mac 发起本次配对，再按面板提示操作。无需重启音箱。"
    case 140:
      caption = "请核对首次登记用的设备身份和音箱时钟。更换临时邀请无法修复设备身份。"
    case 141:
      caption = "本轮网络入口未能打开，已停止配对。请保留记录，不要反复断电。"
    case 142:
      caption = "邀请匹配，等待双向认证。仍未允许收音。"
    case 143:
      caption = "这是开机后首次连接记录。请在配对面板确认实时禁麦状态和收发计数。"
    case 144, 145, 146:
      caption = "USB 只记录各步骤首次出现。再次连接取决于新邀请和新按键，实时状态以配对面板为准。"
    case 147:
      caption = "未取得连续一致的禁麦读数。保持关麦，等灯灭且小爱空闲后，按面板提示重新配对。"
    case 148:
      caption = "临时等待最多 90 秒。确认 Mac 已发起邀请，先保持禁麦灯亮。"
    case 149, 150:
      caption = "请从 Mac 重新发起配对。若广播不可用，可填写米家显示的音箱地址。"
    case 112, 113:
      caption = "正在核对本轮身份是否保持一致。证据变化会停止本次观察。"
    case 114, 115, 116, 117:
      caption = "只适配 OH2P 原厂 1.62.2 的已核对文件。文件或版本不一致会停止。"
    case 118:
      caption = "状态采样目录尚未就绪。目录类型不符时不会开始采样。"
    case 119, 120, 121, 122, 123, 124, 133:
      caption = "检查限时材料与本轮证书是否配套，不能重复使用上一次的身份。"
    case 125, 126, 127:
      caption = "TCP 已建立，TLS 未通过。请对照 Mac 的握手与认证计数。"
    case 128, 129, 130, 131:
      caption = "状态采样未完整结束，不能据此判断禁麦或小爱已经释放。"
    case 132:
      caption = "状态读取不完整。保持禁止收音，等待核对 Mac 接收结果。"
    case 70:
      caption = "只能接受完整只读系统。子目录挂载不能作为第 0 组的证明。"
    case 71, 72, 73, 74, 75, 76:
      caption = "底层必须是只读 SquashFS。即使两个标志都为只读，文件系统类型不符也会停止。"
    case 77, 78, 79, 80, 87:
      caption = "尚未取得完整的只读证据。请勿修改挂载标志。"
    case 81, 82:
      caption = "无法唯一关联当前根目录和底层系统。不会从多条记录中任意选择一条。"
    case 83, 84, 85, 86, 89:
      caption = "无法用实际打开的目录印证挂载记录，检查已停止。未输出原始路径和设备编号。"
    case 4, 5, 6, 7, 8, 61, 62, 64, 65, 66, 67, 68, 69, 88, 90, 91, 92, 93:
      caption = "正在核对只读挂载、分区表和设备信息。步骤 10 表示第 0 组已确认。"
    case 9, 19, 49:
      caption = "停止使用未识别或格式异常的启动参数。只记录类别，不显示实际参数。"
    case 11, 12, 13, 14:
      caption = "没有足够的一致证据确认第 0 组。请保留保护检查，先核对启动记录。"
    case 50, 51, 52:
      caption = "需要唯一的只读系统挂载。使用覆盖层时，须确认它对应的只读系统。"
    case 53, 60:
      caption = "启动参数、挂载设备和内核块设备编号必须指向同一分区。"
    case 54, 55, 56:
      caption = "请核对分区表中的唯一 system0 和实际挂载对象。不会改用其他系统。"
    case 57, 58, 59:
      caption = "内核必须确认名称是 system0，容量为 40 MiB，且设备信息完整。"
    case 63:
      caption = "复核期间挂载对象发生变化，诊断已停止。请勿反复重启。"
    case 10:
      caption = "已通过分区检查。接下来核验版本、原厂文件与临时许可。"
    case 32, 36, 38, 40, 42:
      caption = "网络阶段已经开始。请同时核对 Mac 的 TCP、TLS 和配对计数。"
    case 15: caption = "版本或原厂文件指纹不一致。该构建仅适配 OH2P 1.62.2。"
    case 17, 21, 27, 30, 45: caption = "复核本轮许可、证书期限和设备系统日期。仅能正确报时不足以确认日期。"
    case 20, 22, 23, 24, 26, 29, 46: caption = "检查最后一条等待记录，区分校时、音频目录、私网地址和网段。"
    case 33, 34, 35, 47: caption = "已尝试 TCP 连接。核对接收端、监听地址和设备之间的网络隔离。"
    case 37: caption = "TCP 已建立。检查双方时钟、临时身份和协议是否属于同一轮。"
    case 39, 41, 43: caption = "核对 Mac 就绪记录及状态服务。中断会话不会生成完整报告。"
    case 44:
      caption =
        timeline.incompleteSensors
        ? "传输已结束。部分音频状态未知，仍禁止收音，请核对 Mac 的采样结果。" : "设备已结束状态观察。是否收齐数据需另看 Mac 的配对接收结果。"
    default: caption = "事件按开机后的相对时间排序。不会读取设备内的通用系统日志。"
    }
    return caption
  }
  var color: Color {
    if paused { return .secondary }
    if showingDemo || status == 64 {
      if timeline.diagnosis?.fault == true { return .orange }
      return .teal
    }
    return [3, 4, 6, 8].contains(status) ? .orange : .secondary
  }
  var marker: String {
    if showingDemo { return "模拟数据 · 非真机" }
    if paused { return "已暂停" }
    if status == 64 { return "实时 USB" }
    return exposed ? "上次记录" : "未收到记录"
  }
  func copyLog() {
    let title = showingDemo ? "模拟回放，非真实设备" : "USB 状态记录"
    let text = "OpenSpeaker · OH2P · " + title + "\n" + heading + "\n" + timeline.text
    let pb = NSPasteboard.general
    pb.clearContents()
    pb.setString(text, forType: .string)
    copied = true
    DispatchQueue.main.asyncAfter(deadline: .now() + 1.5) { [weak self] in self?.copied = false }
  }
}
