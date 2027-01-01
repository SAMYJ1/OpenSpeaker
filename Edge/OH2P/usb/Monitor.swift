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
      case 1: return "原厂系统和 RC1 都没有日志接口。RC2 若回退到音频模式也会显示此状态。"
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
    let key = timeline.diagnosis?.code
    let caption: String
    switch key {
    case 1: caption = "只看到 USB 准备记录。若持续没有 S99，检查启动服务是否被调度。"
    case 2: caption = "看到 S99 入口，尚未看到主程序进入。优先检查程序加载与进程启动。"
    case 11, 12, 13, 14: caption = "未确认正在使用第 0 组，设备没有继续向 Mac 发起连接。"
    case 15: caption = "版本或原厂文件指纹不一致。该构建仅适配 OH2P 1.62.2。"
    case 17, 21, 27, 30, 45: caption = "复核本轮许可、证书期限和设备系统日期。仅能正确报时不足以确认日期。"
    case 20, 22, 23, 24, 26, 29, 46: caption = "检查最后一条等待记录，区分校时、音频目录、私网地址和网段。"
    case 33, 34, 35, 47: caption = "已尝试 TCP 连接。核对接收端、监听地址和设备之间的网络隔离。"
    case 37: caption = "TCP 已建立。检查双方时钟、临时身份和协议是否属于同一轮。"
    case 39, 41, 43: caption = "核对 Mac 就绪记录及状态服务。中断会话不会生成完整报告。"
    case 44: caption = "设备已结束状态观察。是否收齐数据需另看 Mac 的配对接收结果。"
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
