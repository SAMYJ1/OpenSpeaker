import AVFoundation
import AppKit
import Foundation
import SwiftUI

struct Utterance: Identifiable {
  let id = UUID()
  let who: String
  let text: String
}

@MainActor
final class Studio: ObservableObject {
  @Published var phase = "off"
  @Published var inputName = ""
  @Published var account = ""
  @Published var message = ""
  @Published var peak: Double = 0
  @Published var seconds = 0
  @Published var history: [Utterance] = []
  @Published var busy = false
  @Published var stopping = false
  private var partial = Data()
  private var token = UUID()
  private var child: Process?
  private var reader: FileHandle?
  private var writer: FileHandle?
  var listening: Bool { ["listening", "waiting", "connecting", "speaking"].contains(phase) }
  var label: String {
    if stopping { return "正在停止" }
    switch phase {
    case "permission": return "请允许使用麦克风"
    case "preparing": return "加载本地模型"
    case "checking": return "核验 ChatGPT 订阅"
    case "standby": return "等待唤醒"
    case "connecting": return "已唤醒，连接 Codex"
    case "listening": return "请说话"
    case "waiting": return "等待回答"
    case "speaking": return "正在回答"
    default: return "麦克风已关闭"
    }
  }
  func refresh() {
    if let name = mb_device() { inputName = String(cString: name) } else { inputName = "" }
  }
  func start(_ config: [String: Any]) {
    if busy { return }
    refresh()
    guard !inputName.isEmpty else {
      message = "请用 USB 数据线连接小爱音箱 Pro，然后点刷新。"
      return
    }
    guard let name = config["name"] as? String, !name.trimmingCharacters(in: .whitespaces).isEmpty
    else {
      message = "请先填入唤醒词。"
      return
    }
    message = ""
    busy = true
    stopping = false
    phase = "permission"
    token = UUID()
    let id = token
    Task {
      let allowed = await AVCaptureDevice.requestAccess(for: .audio)
      guard id == self.token, self.busy, !self.stopping else { return }
      guard allowed else {
        self.message = "麦克风未授权。可在系统设置的「隐私与安全性 → 麦克风」中开启。"
        self.finish()
        return
      }
      self.launch(config, id)
    }
  }
  private func launch(_ config: [String: Any], _ id: UUID) {
    guard let root = Bundle.main.resourceURL else {
      message = "缺少应用资源。"
      finish()
      return
    }
    let proc = Process()
    let input = Pipe()
    let output = Pipe()
    proc.executableURL = root.appendingPathComponent("runtime/bin/python3.13")
    proc.arguments = ["-I", "-B", "-u", root.appendingPathComponent("boot.py").path]
    proc.currentDirectoryURL = root
    let home = FileManager.default.homeDirectoryForCurrentUser.path
    proc.environment = [
      "HOME": home, "USER": NSUserName(), "LOGNAME": NSUserName(), "TMPDIR": NSTemporaryDirectory(),
      "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin", "LANG": "en_US.UTF-8",
    ]
    proc.standardInput = input
    proc.standardOutput = output
    proc.standardError = FileHandle.nullDevice
    writer = input.fileHandleForWriting
    reader = output.fileHandleForReading
    partial = Data()
    phase = "preparing"
    account = ""
    seconds = 0
    reader?.readabilityHandler = { [weak self] handle in
      let buffer = handle.availableData
      if buffer.isEmpty {
        handle.readabilityHandler = nil
        return
      }
      DispatchQueue.main.async { [weak self] in
        guard let self = self, self.token == id else { return }
        self.ingest(buffer)
      }
    }
    proc.terminationHandler = { [weak self] p in
      DispatchQueue.main.asyncAfter(deadline: .now() + 0.12) { [weak self] in
        guard let self = self, self.token == id else { return }
        if p.terminationStatus != 0 && !self.stopping && self.message.isEmpty {
          self.message = "语音服务已停止。请检查音箱连接和 ChatGPT 登录。"
        }
        self.finish()
      }
    }
    do {
      var data = try JSONSerialization.data(withJSONObject: config)
      data.append(10)
      child = proc
      try proc.run()
      try writer?.write(contentsOf: data)
    } catch {
      if proc.isRunning { proc.terminate() }
      message = "无法启动随附的语音服务。"
      finish()
    }
  }
  func ingest(_ data: Data) {
    partial.append(data)
    while let i = partial.firstIndex(of: 10) {
      let line = partial.prefix(upTo: i)
      defer { partial.removeSubrange(...i) }
      guard let o = try? JSONSerialization.jsonObject(with: line) as? [String: Any],
        let k = o["event"] as? String
      else { continue }
      let text = o["value"] as? String ?? ""
      switch k {
      case "state":
        if text != phase { seconds = 0 }
        phase = text
      case "account": account = text
      case "level": peak = min(1, (o["value"] as? Double ?? 0) * 4)
      case "remaining": seconds = o["value"] as? Int ?? 0
      case "error": message = text
      case "user", "assistant":
        history.append(.init(who: k == "user" ? "你" : "Codex", text: text))
        if history.count > 28 { history.removeFirst() }
      default: break
      }
    }
    if partial.count > 256 * 1024 { stop() }
  }
  func finish() {
    reader?.readabilityHandler = nil
    try? writer?.close()
    child = nil
    reader = nil
    writer = nil
    phase = "off"
    busy = false
    peak = 0
    stopping = false
    seconds = 0
  }
  func endTurn() {
    if child?.isRunning == true { try? writer?.write(contentsOf: Data("end\n".utf8)) }
  }
  func stop() {
    if !busy { return }
    stopping = true
    guard let p = child, p.isRunning else {
      token = UUID()
      finish()
      return
    }
    try? writer?.write(contentsOf: Data("stop\n".utf8))
    let current = token
    DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
      if self?.token == current && p.isRunning { p.terminate() }
    }
  }
  func shutdown() {
    if let p = child, p.isRunning { p.terminate() }
    try? writer?.close()
  }
}
struct Pulse: View {
  let active: Bool
  let peak: Double
  let color: Color
  @Environment(\.accessibilityReduceMotion) private var reduceMotion
  var body: some View {
    HStack(spacing: 4) {
      ForEach(0..<23, id: \.self) { i in
        let a = Double(i)
        let band = 0.27 + 0.73 * abs(sin(a * 1.38 + .pi / 4))
        let t = 1 - abs(11 - a) / 15
        Capsule().fill(active ? color.opacity(0.5 + t / 2) : Color.secondary.opacity(0.26))
          .frame(width: 4, height: (active ? 5 + band * t * (12 + peak * 43) : 5 + band * t * 11))
      }
    }.frame(height: 60).animation(reduceMotion ? nil : .linear(duration: 0.14), value: peak)
      .accessibilityElement().accessibilityLabel(active ? "麦克风工作中" : "麦克风已关闭")
  }
}

struct MainView: View {
  @ObservedObject var model: Studio
  @AppStorage("wake-v2") private var wake = "小白小白、你好小白"
  @AppStorage("mode-v1") private var mode = "chat"
  @AppStorage("window-v1") private var window = 45
  @AppStorage("volume-v1") private var volume = 0.33
  @AppStorage("cue-v1") private var cue = true
  @AppStorage("limit-v1") private var limit = 900
  let accent = Color(red: 0.02, green: 0.50, blue: 0.46)
  var firstName: String {
    wake.split(whereSeparator: { "、，,/;；".contains($0) }).first.map(String.init) ?? "小白小白"
  }
  var statusColor: Color { model.listening ? .blue : accent }
  var guide: String {
    switch model.phase {
    case "standby": return "本地识别中 · 说「" + firstName + "」或其他已设称呼"
    case "connecting": return "开口内容会在连接后发送。也可以等提示音再说。"
    case "listening":
      return model.seconds > 0 ? "可直接追问 · " + String(model.seconds) + " 秒后回到待机" : "连续说话时无需重复名字"
    case "waiting": return "已使用订阅语音 · 不转用 API Key"
    case "speaking": return "请在回答播完后继续"
    case "checking", "preparing", "permission": return "仅使用已配对的 USB 输入和输出"
    default: return "待机在本地检测 · 唤醒后语音传给 ChatGPT"
    }
  }
  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      HStack(spacing: 10) {
        Image(systemName: "hifispeaker.2.fill").font(.title2).foregroundStyle(accent)
        VStack(alignment: .leading, spacing: 3) {
          Text("OpenSpeaker").font(.title3.weight(.semibold))
          Text(model.inputName.isEmpty ? "未找到 USB 音箱" : model.inputName + " · USB").font(.callout)
            .foregroundStyle(.secondary)
        }
        Spacer()
        Label(
          model.account.isEmpty ? "ChatGPT 登录" : "ChatGPT " + model.account.capitalized,
          systemImage: "person.crop.circle"
        )
        .font(.callout).foregroundStyle(.secondary)
        Button {
          model.refresh()
        } label: {
          Image(systemName: "arrow.clockwise")
        }.disabled(model.busy).help("刷新 USB 设备")
      }
      VStack(spacing: 7) {
        Pulse(active: model.busy, peak: model.peak, color: statusColor)
        Text(model.label).font(.title2.weight(.semibold))
        Text(guide).font(.callout).foregroundStyle(.secondary).multilineTextAlignment(.center)
        HStack {
          if model.listening { Button("结束对话") { model.endTurn() }.controlSize(.large) }
          Button {
            if model.busy {
              model.stop()
            } else {
              model.start([
                "name": wake, "mode": mode, "seconds": window, "cue": cue, "volume": volume,
                "limit": limit,
              ])
            }
          } label: {
            Label(model.busy ? "关闭麦克风" : "开始监听", systemImage: model.busy ? "stop.fill" : "mic.fill")
              .frame(minWidth: 116)
          }.disabled(model.stopping || (!model.busy && model.inputName.isEmpty))
            .controlSize(.large).buttonStyle(.borderedProminent).tint(model.busy ? .red : accent)
        }.padding(.top, 5)
      }.frame(maxWidth: .infinity).padding(.vertical, 14)
        .background(statusColor.opacity(0.075), in: RoundedRectangle(cornerRadius: 18))
      if !model.message.isEmpty {
        Label(model.message, systemImage: "exclamationmark.circle").foregroundStyle(.red).font(
          .callout
        ).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
      }
      Grid(alignment: .leading, horizontalSpacing: 14, verticalSpacing: 11) {
        GridRow {
          Text("唤醒词").help("可以同时设 1 到 4 个唤醒词，用逗号或顿号隔开")
          TextField("例如，小白小白、你好小白", text: $wake).textFieldStyle(.roundedBorder).onChange(of: wake) {
            _, w in if w.count > 96 { wake = String(w.prefix(96)) }
          }
          Toggle("提示音", isOn: $cue).toggleStyle(.switch)
        }
        GridRow {
          Text("会话模式")
          Picker("", selection: $mode) {
            Text("连续对话").tag("chat")
            Text("每句唤醒").tag("each")
            Text("自动判断").tag("auto")
          }.pickerStyle(.segmented).labelsHidden().gridCellColumns(2)
        }
        GridRow {
          Text("追问窗口")
          Picker("", selection: $window) {
            ForEach([30, 45, 60], id: \.self) { t in Text("\(t) 秒").tag(t) }
          }.pickerStyle(.segmented).labelsHidden().disabled(mode == "each")
          Picker("监听", selection: $limit) {
            Text("2 分钟").tag(120)
            Text("15 分钟").tag(900)
            Text("60 分钟").tag(3600)
          }.fixedSize()
        }
        GridRow {
          Text("播放音量")
          Slider(value: $volume, in: 0.04...0.65).tint(accent)
          Text("应用增益 \(Int(volume*100))%").font(.callout).foregroundStyle(.secondary)
            .monospacedDigit()
        }
      }.disabled(model.busy)
      Divider()
      HStack {
        Text("本次对话").font(.headline)
        Text("仅问答 · 不执行电脑操作").font(.caption).foregroundStyle(.secondary)
        Spacer()
        Button("清空") { model.history = [] }.disabled(model.history.isEmpty)
      }
      ScrollViewReader { proxy in
        ScrollView {
          VStack(alignment: .leading, spacing: 9) {
            if model.history.isEmpty {
              Text("试着说「\(firstName)，记住一个数字，二十七。」\n等回答结束，接着问「刚才的数字是多少？」")
                .foregroundStyle(.secondary).lineSpacing(3).frame(
                  maxWidth: .infinity, alignment: .leading)
            }
            ForEach(model.history) { u in
              HStack(alignment: .top, spacing: 12) {
                Text(u.who).font(.callout.weight(.medium)).foregroundStyle(
                  u.who == "你" ? accent : Color.blue
                ).frame(width: 48, alignment: .leading)
                Text(u.text).textSelection(.enabled).fixedSize(horizontal: false, vertical: true)
              }.id(u.id)
            }
          }.frame(maxWidth: .infinity, alignment: .leading)
        }.onChange(of: model.history.last?.id) { _, id in
          if let id = id { proxy.scrollTo(id, anchor: .bottom) }
        }
      }.frame(minHeight: 82)
      Text("使用订阅额度 · 单次会话至多 3 分钟 · 说「结束对话」回到待机")
        .font(.caption).foregroundStyle(.secondary)
    }.padding(22).frame(
      minWidth: 485, idealWidth: 535, maxWidth: 750, minHeight: 618, idealHeight: 665
    )
    .onAppear { model.refresh() }
  }
}
@MainActor
class Delegate: NSObject, NSApplicationDelegate {
  var studio = Studio()
  var window: NSWindow!
  func applicationDidFinishLaunching(_ n: Notification) {
    NSApp.setActivationPolicy(.regular)
    let w = NSWindow(
      contentRect: NSRect(x: 0, y: 0, width: 540, height: 675),
      styleMask: [.titled, .closable, .miniaturizable, .resizable], backing: .buffered, defer: false
    )
    w.isReleasedWhenClosed = false
    w.title = "OpenSpeaker · USB 语音"
    w.contentView = NSHostingView(rootView: MainView(model: studio))
    w.setContentSize(NSSize(width: 540, height: 675))
    w.contentMinSize = NSSize(width: 492, height: 630)
    w.center()
    w.makeKeyAndOrderFront(nil)
    window = w
    let menu = NSMenu()
    let a = NSMenuItem()
    menu.addItem(a)
    let app = NSMenu()
    a.submenu = app
    app.addItem(withTitle: "退出", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
    let edit = NSMenuItem()
    menu.addItem(edit)
    edit.submenu = NSMenu(title: "编辑")
    for (text, k, action) in [
      ("剪切", "x", "cut:"), ("拷贝", "c", "copy:"), ("粘贴", "v", "paste:"), ("全选", "a", "selectAll:"),
    ] { edit.submenu?.addItem(withTitle: text, action: Selector(action), keyEquivalent: k) }
    NSApp.mainMenu = menu
    NSApp.activate(ignoringOtherApps: true)
  }
  func applicationWillTerminate(_ n: Notification) { studio.shutdown() }
  func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool { true }
}
@main struct AppEntry {
  @MainActor static func main() {
    signal(SIGPIPE, SIG_IGN)
    let app = NSApplication.shared
    let controller = Delegate()
    app.delegate = controller
    withExtendedLifetime(controller) { app.run() }
  }
}
