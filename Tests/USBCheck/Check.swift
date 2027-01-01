import AVFoundation
import AppKit
import SwiftUI

struct Reading: Codable {
  let step: Int
  let frames, left, right, overlap, zeroTail, faults: UInt64
  let maxLevel, rendered, dropped: UInt32
  let custom, stock: Bool
  let firstMute, lastMute: Int
  let reason: String
  var silent: Bool { frames >= 192_000 && left == 0 && right == 0 && faults == 0 }
  var result: String {
    if reason == "blocked" && maxLevel == 0 { return "USB 还没有声音，已关麦" }
    if step == 4 {
      if reason == "blocked" && custom && rendered > 0 {
        if lastMute > 0 { return "USB 静音，已关麦" }
        if zeroTail >= 11_000 { return "双声道全零，已关麦" }
        return "输入异常，已关麦"
      }
      return "未验证到通话中禁麦"
    }
    if reason == "error" || faults > 0 || frames < 48000 { return "数据不足，请重测" }
    if step == 3 {
      if stock && custom && rendered > 0 && overlap > 0 && dropped > 0 { return "检测到小爱，已停播" }
      if stock { return "识别到小爱" }
      if custom && rendered > 0 { return "已播报，待核对小爱" }
      if reason == "blocked" { return "输入受阻，已停止" }
      return "未识别到自定义词"
    }
    if silent { return "两个声道均为零" }
    if maxLevel > 180 { return "有明显输入" }
    return "仍有非零采样"
  }
  var caption: String {
    let peak =
      maxLevel == 0 ? "全零" : String(format: "%.1f dBFS", 20 * log10(Double(maxLevel) / 32768))
    return "\(frames) 帧  ·  峰值 \(peak)"
  }
}

@MainActor
final class Check: ObservableObject {
  @Published var step = 1
  @Published var running = false
  @Published var playing = false
  @Published var title = "准备检查 USB 音箱"
  @Published var note = ""
  @Published var level = 0.0
  @Published var remaining = 0
  @Published var rows: [Int: Reading] = [:]
  @Published var inError = false
  private var worker: Task<Void, Never>?
  private var prompt: [Int16] = []
  private var round = UUID()
  private var firstMute = -1
  private var pos = 0
  var action: String {
    switch step {
    case 1: return "开始正常收音测试"
    case 2: return "禁麦灯已亮，开始检测"
    case 3: return "禁麦灯已灭，开始共存测试"
    case 4: return "禁麦灯已灭，开始按键测试"
    default: return "重新检测"
    }
  }
  func refresh() {
    guard !running else { return }
    inError = probe_online() == 0
    title = inError ? "未找到配对的 USB 音箱" : "小米智能音箱 Pro 已连接"
    note = inError ? "请检查连接后重试。" : "请先保持禁麦灯熄灭。开始后对着音箱说两遍「一二三四五」。"
  }
  func select(_ n: Int) {
    guard !running else { return }
    if n == 1 { rows.removeAll() }
    step = n
    playing = false
    inError = false
    switch step {
    case 1: refresh()
    case 2:
      title = "短按一次禁麦键，等禁麦灯亮起"
      note = "不要长按。点击下方按钮后，像上次一样说「一二三四五」，再说「小爱同学」。观察它是否应答。"
    case 3:
      title = "确保禁麦灯熄灭。若仍亮着，短按一次恢复"
      note = "点下面的按钮，看到提示后说「小白小白」。听到测试播报，马上插话「小爱同学，现在几点了？」"
    case 4:
      title = "补测播放中禁麦，先确认禁麦灯熄灭"
      note = "点击后说「小白小白」。听到播报时短按一次禁麦键，确认灯亮。等窗口显示关麦后再短按恢复。"
    default:
      title = "检测结束，麦克风已关闭"
      if let extra = rows[4] {
        note = extra.result + "。若禁麦灯仍亮，短按一次恢复。请核对播报是否停止。"
      } else if rows[2]?.silent == true && (rows[1]?.maxLevel ?? 0) > 180
        && (rows[3]?.maxLevel ?? 0) > 180
      {
        note = "本轮禁麦期间 USB 输入全零。请核对小爱是否答了时间、两段声音是否重叠。"
      } else if rows[2] == nil, let third = rows[3] {
        note = third.result + "。请核对小爱是否回答，以及两段声音是否重叠。"
      } else {
        note = "还不能确认实体禁麦同时切断 USB。请保持 OpenSpeaker 停听，核对三项结果。"
      }
    }
  }
  func run() {
    guard !running else { return }
    if step == 5 {
      select(1)
      return
    }
    inError = false
    title = "准备本地检测"
    note = "如系统提示，请允许此检测工具使用麦克风。"
    running = true
    let id = UUID()
    round = id
    worker = Task {
      let ok = await AVCaptureDevice.requestAccess(for: .audio)
      guard id == round, running else { return }
      if !ok {
        fail("麦克风未授权，未开始检测。")
        return
      }
      let clip = step == 4 ? "mute.pcm" : "prompt.pcm"
      guard let root = Bundle.main.resourceURL,
        let key = try? String(contentsOf: root.appendingPathComponent("key.txt"), encoding: .utf8),
        let b = try? Data(contentsOf: root.appendingPathComponent(clip))
      else {
        fail("检测资源不完整。")
        return
      }
      prompt = b.withUnsafeBytes { Array($0.bindMemory(to: Int16.self)) }
      firstMute = Int(probe_initial_mute())
      let result = probe_begin(Int32(step), root.appendingPathComponent("kws").path, key)
      if result != 0 {
        fail(
          result == -3
            ? "USB 音箱正在使用。请先关闭其他监听或播放。"
            : result == -5 ? "USB 输入正在静音，请确认已解除。" : "没有打开目标 USB 音箱（\(result)）。")
        return
      }
      pos = 0
      playing = false
      title = step >= 3 ? "现在说「小白小白」" : "请说「一二三四五」"
      note =
        step == 3
        ? "听到播报后，在它说话时喊「小爱同学，现在几点了？」"
        : step == 2 ? "保持禁麦灯亮。再说「小爱同学」，留意是否有应答。" : "平时的距离和音量即可。两路电平都在本机检查。"
      if step == 4 { note = "听到播报再短按一次禁麦键。请勿长按。" }
      var warming = step >= 3
      if warming {
        title = "等待 USB 收音就绪"
        note = "看到「现在说」后再喊小白。"
      }
      var deadline = ProcessInfo.processInfo.systemUptime + (step >= 3 ? 18.0 : 6.5)
      var last = 0.0
      var frames: UInt64 = 0
      var seen = ProcessInfo.processInfo.systemUptime
      while id == round && running && !Task.isCancelled {
        let now = ProcessInfo.processInfo.systemUptime
        if now >= deadline {
          finish("timeout")
          return
        }
        let event = probe_tick()
        if warming && probe_signal() == 1 {
          warming = false
          title = "现在说「小白小白」"
          note = step == 4 ? "听到播报后把禁麦键短按一次，等显示关麦再恢复。" : "听到播报后，马上插话「小爱同学，现在几点了？」"
        }
        if event < 0 {
          if event == -5 { finish("blocked") } else { fail("音频中断，已停止。") }
          return
        }
        if event == 8 {
          finish("stock")
          return
        }
        if event == 4 {
          finish("end")
          return
        }
        if event == 2 {
          playing = true
          title = "正在播放，请叫小爱"
          note = "现在说「小爱同学，现在几点了？」观察本地声音是否让路。"
          if step == 4 {
            title = "现在短按一次禁麦键"
            note = "灯亮后先不要再按。观察播报是否停止，等检测结束再恢复。"
          }
          deadline = now + 12
        }
        if playing && pos < prompt.count {
          let n = prompt.withUnsafeBufferPointer { ptr in
            probe_output(ptr.baseAddress!.advanced(by: pos), Int32(min(prompt.count - pos, 1920)))
          }
          if n == -5 {
            finish("blocked")
            return
          }
          if n < 0 {
            fail("播放已中断，已关闭输入。")
            return
          }
          pos += Int(n)
        }
        if now - last > 0.12 {
          let a = probe_stats()
          if a.frames != frames {
            frames = a.frames
            seen = now
          }
          if now - seen > (frames > 0 ? 0.5 : 1.8) {
            finish("lost")
            return
          }
          if probe_open() == 0 || probe_online() == 0 {
            fail("USB 已断开。")
            return
          }
          level = min(1.0, Double(a.recent) / 4300)
          remaining = Int(ceil(deadline - now))
          last = now
        }
        try? await Task.sleep(nanoseconds: 8_000_000)
      }
    }
  }
  private func fail(_ s: String) {
    cancel()
    title = "检测已停止"
    note = s
    inError = true
  }
  func cancel() {
    round = UUID()
    worker?.cancel()
    worker = nil
    probe_stop()
    running = false
    level = 0
    remaining = 0
    playing = false
  }
  func finish(_ why: String) {
    let s = step
    let h = probe_stats()
    cancel()
    let r = Reading(
      step: s, frames: h.frames, left: h.left, right: h.right, overlap: h.simultaneous,
      zeroTail: h.silentRun, faults: h.inputFaults, maxLevel: h.peak, rendered: h.rendered,
      dropped: h.queuedAtYield, custom: h.wake > 0, stock: h.native > 0, firstMute: firstMute,
      lastMute: Int(h.halMute), reason: why)
    rows[s] = r
    // Only anonymous counters in a private temporary file. Never write PCM, names or utterances.
    let target = FileManager.default.temporaryDirectory.appendingPathComponent(
      "OpenSpeaker-USB-Check-" + UUID().uuidString + "-" + String(s) + ".json")
    if let data = try? JSONEncoder().encode(r) {
      try? data.write(to: target, options: [.withoutOverwriting])
    }
    if h.frames < 48000 && why != "blocked" {
      title = "音箱没有返回足够的采样"
      note = "本轮已经停止，可重试。"
      inError = true
      return
    }
    if why == "lost" {
      title = "USB 采样中断，麦克风已关闭"
      note = "没有足够证据判断禁麦是否生效。请先检查禁麦灯和 USB 连接。"
      inError = true
      return
    }
    select(s >= 3 ? 5 : s + 1)
  }
}

struct Page: View {
  @ObservedObject var c: Check
  let teal = Color(red: 0.01, green: 0.45, blue: 0.41)
  var body: some View {
    VStack(alignment: .leading, spacing: 17) {
      HStack {
        Image(systemName: "hifispeaker.2.fill").foregroundStyle(teal).font(.title)
        VStack(alignment: .leading, spacing: 3) {
          Text("双助手共存检测").font(.title2.weight(.semibold))
          Text("OpenSpeaker   /   USB").foregroundStyle(.secondary).font(.callout)
        }
        Spacer()
        Label(
          c.running ? "检测中  \(c.remaining) 秒" : "麦克风已关闭",
          systemImage: c.running ? "mic.fill" : "mic.slash"
        )
        .foregroundStyle(c.running ? .orange : .secondary).font(.subheadline.weight(.medium))
      }
      VStack(alignment: .leading, spacing: 12) {
        Text(c.title).font(.title3.weight(.semibold)).foregroundStyle(c.inError ? .red : .primary)
        Text(c.note).font(.body).fixedSize(horizontal: false, vertical: true).lineSpacing(3)
        ProgressView(value: c.level).tint(teal)
        HStack {
          if c.running {
            Button("停止并关麦") {
              let n = c.step
              c.cancel()
              c.select(n)
            }.controlSize(.large).tint(Color.red).buttonStyle(.borderedProminent)
          } else {
            Button(c.action) { c.run() }.controlSize(.large).tint(teal).buttonStyle(
              .borderedProminent)
            if c.step > 1 && c.step < 5 { Button("回到第一步") { c.select(1) } }
            if c.step == 5 || c.step == 1 {
              Button("单测让路") { c.select(3) }
              Button("补测播放中禁麦") { c.select(4) }
            }
          }
          Spacer()
          if c.step <= 3 && (c.step != 1 || c.running) {
            Text("第 \(c.step) 步，共 3 步").foregroundStyle(.secondary)
          }
        }
      }.frame(maxWidth: .infinity, alignment: .leading).padding(18).background(
        teal.opacity(0.09), in: RoundedRectangle(cornerRadius: 14))
      ForEach(1...(c.rows[4] == nil && c.step != 4 ? 3 : 4), id: \.self) { i in
        HStack(spacing: 13) {
          Image(systemName: c.rows[i] != nil ? "checkmark.circle.fill" : "\(i).circle").font(
            .title2
          ).foregroundStyle(c.step == i ? teal : .secondary)
          Text(["正常收音", "实体禁麦", "恢复与让路", "播放中禁麦"][i - 1]).font(.headline)
          Spacer()
          if let v = c.rows[i] {
            VStack(alignment: .trailing, spacing: 3) {
              Text(v.result).font(.body).foregroundStyle(i == 2 && !v.silent ? Color.orange : teal)
              Text(v.caption).foregroundStyle(.secondary).font(.caption).monospacedDigit()
            }
          } else {
            Text(i == c.step ? "当前步骤" : "待检测").foregroundStyle(.secondary)
          }
        }.frame(minHeight: 37)
      }
      Divider()
      Text("只使用小米 USB 音箱。每步结束自动关麦。检测工具不联网、不保存语音，只临时保留电平与事件统计。原生小爱仍按小米设置处理唤醒请求。").font(.callout)
        .foregroundStyle(.secondary).lineSpacing(3).fixedSize(horizontal: false, vertical: true)
    }.padding(24).frame(width: 560).onAppear { c.refresh() }
  }
}
@MainActor class Delegate: NSObject, NSApplicationDelegate {
  var win: NSWindow!
  let c = Check()
  func applicationDidFinishLaunching(_ n: Notification) {
    NSApp.setActivationPolicy(.regular)
    let w = NSWindow(
      contentRect: NSRect(x: 0, y: 0, width: 560, height: 514),
      styleMask: [.titled, .closable, .miniaturizable], backing: .buffered, defer: false)
    let host = NSHostingView(rootView: Page(c: c))
    w.contentView = host
    w.setContentSize(NSSize(width: 560, height: max(590, host.fittingSize.height + 96)))
    w.isReleasedWhenClosed = false
    w.title = "OpenSpeaker · USB 共存检测"
    w.center()
    w.makeKeyAndOrderFront(nil)
    win = w
    NSApp.activate(ignoringOtherApps: true)
  }
  func applicationShouldTerminateAfterLastWindowClosed(_ app: NSApplication) -> Bool { true }
  func applicationWillTerminate(_ n: Notification) { c.cancel() }
}
@main struct Launcher {
  @MainActor static func main() {
    umask(0o077)
    if CommandLine.arguments.contains("--self-test") { exit(probe_selftest() == 0 ? 0 : 2) }
    let app = NSApplication.shared
    let delegate = Delegate()
    app.delegate = delegate
    withExtendedLifetime(delegate) { app.run() }
  }
}
